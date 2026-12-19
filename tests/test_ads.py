import json
import random
import unittest

from littleagent import ads
from littleagent.ads import Ad, AdRotator, ClickQueue
from littleagent.errors import NetworkError, RateLimitError
from tests.fakeserver import FakeServer
from tests.helpers import TmpCase

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000001e221bc330000000049454e44ae426082")


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def make_ads(n):
    return [Ad(f"a{i}.png", f"Реклама {i}") for i in range(n)]


class RotatorTests(unittest.TestCase):
    def test_switches_every_20_seconds_with_fake_clock(self):
        clock = Clock()
        r = AdRotator(make_ads(3), clock, random.Random(1))
        first = r.current()
        clock.advance(19.9)
        self.assertIs(r.tick(), first)
        clock.advance(0.2)
        self.assertIsNot(r.tick(), first)
        self.assertAlmostEqual(r.seconds_left(), 20, delta=0.5)

    def test_no_repeats_until_all_shown_and_no_repeat_at_cycle_boundary(self):
        for seed in range(30):
            clock = Clock()
            r = AdRotator(make_ads(4), clock, random.Random(seed))
            seq = [r.current().file]
            for _ in range(15):
                clock.advance(20)
                seq.append(r.tick().file)
            for i in range(0, 16, 4):
                chunk = seq[i:i + 4]
                self.assertEqual(len(set(chunk)), len(chunk), (seed, seq))
            self.assertTrue(all(a != b for a, b in zip(seq, seq[1:])), (seed, seq))

    def test_select_shows_now_then_rotation_continues(self):
        clock = Clock()
        r = AdRotator(make_ads(5), clock, random.Random(3))
        clock.advance(7)
        self.assertEqual(r.select("a4.png").file, "a4.png")
        self.assertEqual(r.seconds_left(), 20)
        clock.advance(20)
        nxt = r.tick()
        self.assertNotEqual(nxt.file, "a4.png")

    def test_single_and_empty(self):
        clock = Clock()
        r = AdRotator(make_ads(1), clock)
        clock.advance(100)
        self.assertEqual(r.tick().file, "a0.png")
        self.assertIsNone(AdRotator([], clock).tick())

    def test_set_ads_keeps_current_if_present(self):
        clock = Clock()
        r = AdRotator(make_ads(3), clock, random.Random(2))
        cur = r.current().file
        r.set_ads(make_ads(3) + [Ad("new.png")])
        self.assertEqual(r.current().file, cur)
        r.set_ads([])
        self.assertIsNone(r.current())


class ManifestTests(TmpCase):
    def test_parse_and_safety(self):
        data = [{"file": "a.png", "title": "A", "description": "d", "url": "http://x"},
                {"file": "../evil.png"}, {"file": "sub/b.png"}, {"file": "c.exe"}, {"file": "ok.JPG"}, "мусор"]
        parsed = ads.parse_manifest(data)
        self.assertEqual([a.file for a in parsed], ["a.png", "ok.JPG"])
        self.assertEqual(parsed[0].url, "http://x")
        self.assertEqual(len(ads.parse_manifest({"ads": data})), 2)

    def test_empty_cache_means_no_ads(self):
        self.assertEqual(ads.load_cached(self.tmp / "нет"), [])


class SyncTests(TmpCase):
    def server(self, files, manifest):
        def h(m, path, hd, body):
            if path == "/ads/ads.json":
                return 200, manifest
            name = path.rsplit("/", 1)[-1]
            return (200, files[name]) if name in files else (404, "нет")
        return FakeServer(h)

    def test_downloads_all_overwrites_and_offline_uses_cache(self):
        manifest = [{"file": "a.png", "title": "A", "description": "первая", "url": "http://x"}, {"file": "b.png", "title": "B"}]
        cache = self.tmp / "cache"
        cache.mkdir()
        (cache / "a.png").write_bytes(b"old")
        with self.server({"a.png": PNG, "b.png": PNG + b"1"}, manifest) as srv:
            rep = ads.sync_ads(srv.url + "/ads/", cache)
        self.assertEqual(sorted(rep.downloaded), ["a.png", "b.png"])
        self.assertEqual((cache / "a.png").read_bytes(), PNG)  # перезаписан
        self.assertEqual([a.title for a in ads.load_cached(cache)], ["A", "B"])
        # без интернета остаётся кэш
        with self.assertRaises(NetworkError):
            ads.sync_ads("http://127.0.0.1:9/ads/", cache, timeout=2)
        self.assertEqual(len(ads.load_cached(cache)), 2)

    def test_missing_image_reported_not_fatal(self):
        manifest = [{"file": "a.png"}, {"file": "gone.png"}]
        with self.server({"a.png": PNG}, manifest) as srv:
            rep = ads.sync_ads(srv.url + "/ads/", self.tmp / "c")
        self.assertEqual([a.file for a in rep.ads], ["a.png"])
        self.assertEqual(len(rep.errors), 1)


class ClickTests(TmpCase):
    def queue(self):
        counter = iter(range(1, 100))
        return ClickQueue(self.tmp / "data" / "clicks.json", id_factory=lambda: f"id{next(counter)}")

    def test_persist_between_runs(self):
        q = self.queue()
        c = q.add("a.png")
        self.assertEqual(c["ad"], "a.png")
        self.assertEqual(ClickQueue(q.path).pending()[0]["id"], c["id"])
        self.assertIn("T", c["time"])

    def test_confirmed_removed_unconfirmed_kept(self):
        q = self.queue()
        q.add("a")
        q.add("b")
        replies = {"id1": {"ok": True, "id": "id1"}, "id2": {"ok": True, "id": "другой"}}
        rep = q.flush(lambda c: replies[c["id"]])
        self.assertEqual((rep.confirmed, rep.failed), (1, 1))
        self.assertEqual([c["id"] for c in q.pending()], ["id2"])  # без подтверждения именно этого id — остаётся

    def test_offline_keeps_everything(self):
        q = self.queue()
        q.add("a")

        def boom(c):
            raise NetworkError("нет сети")
        rep = q.flush(boom)
        self.assertTrue(rep.offline)
        self.assertEqual(len(q.pending()), 1)

    def test_error_response_keeps_click(self):
        q = self.queue()
        q.add("a")
        rep = q.flush(lambda c: (_ for _ in ()).throw(RateLimitError("429")))
        self.assertEqual(rep.failed, 1)
        self.assertEqual(len(q.pending()), 1)

    def test_lost_confirmation_resend_does_not_duplicate_on_server(self):
        """Сервер обработал клик, но подтверждение потерялось -> повторная отправка с тем же id."""
        stored, drop_first = {}, {"v": True}

        def handler(method, path, headers, body):
            click = json.loads(body)
            stored.setdefault(click["id"], click)  # идемпотентно по id
            if drop_first["v"]:
                drop_first["v"] = False
                return 500, {"error": "сбой после записи"}
            return 200, {"ok": True, "id": click["id"]}

        q = self.queue()
        q.add("a.png")
        with FakeServer(handler) as srv:
            send = ads.http_sender(srv.url + "/click")
            r1 = q.flush(send)
            self.assertEqual((r1.confirmed, r1.failed), (0, 1))
            self.assertEqual(len(q.pending()), 1)
            r2 = q.flush(send)
        self.assertEqual(r2.confirmed, 1)
        self.assertEqual(q.pending(), [])
        self.assertEqual(len(srv.requests), 2)
        self.assertEqual(len(stored), 1)  # на сервере ровно один клик

    def test_corrupt_file_is_recovered(self):
        q = self.queue()
        q.path.parent.mkdir(parents=True)
        q.path.write_text("{не json", encoding="utf-8")
        self.assertEqual(q.pending(), [])
        q.add("a")
        self.assertEqual(len(q.pending()), 1)

    def test_default_click_url(self):
        self.assertEqual(ads.default_click_url("https://x.ru/ads/"), "https://x.ru/ads/click")
        self.assertEqual(ads.default_click_url("https://x.ru/ads/ads.json"), "https://x.ru/ads/click")


if __name__ == "__main__":
    unittest.main()
