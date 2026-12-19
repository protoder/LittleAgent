import os
import unittest
from unittest import mock

from littleagent import geometry, textenc
from littleagent.errors import AgentError
from littleagent.secrets import MemoryBackend, SecretStore
from littleagent.services import Services
from tests.helpers import TmpCase


class ServicesTests(TmpCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        self.svc = Services(MemoryBackend())

    def test_dirs_and_registry(self):
        for d in ("start", "prompts", "cache/ads", "data", "tools", "certs"):
            self.assertTrue((self.tmp / d).is_dir(), d)
        self.assertIn("gigachat", self.svc.registry)

    def test_make_model_requires_key_and_uses_saved_choice(self):
        with self.assertRaises(AgentError):
            self.svc.make_model("proxyapi")
        self.svc.set_key("proxyapi", " sk-1234567 ")
        self.svc.settings.set_model("proxyapi", "gpt-4.1")
        m = self.svc.make_model("proxyapi")
        self.assertEqual((m.api_key, m.model), ("sk-1234567", "gpt-4.1"))

    def test_gigachat_options_from_settings(self):
        (self.tmp / "certs" / "ca.pem").write_text("x")
        o = self.svc.model_options("gigachat")
        self.assertEqual(o["verify"], "off")  # по умолчанию сертификат не нужен: проверка выключена
        self.assertEqual(o["ca_files"], [])
        self.svc.settings.set("use_russian_ca", True)
        o = self.svc.model_options("gigachat")
        self.assertEqual(o["verify"], "auto")
        self.assertEqual([p.name for p in o["ca_files"]], ["ca.pem"])

    def test_keys_never_written_to_settings_or_log(self):
        self.svc.set_key("gigachat", "SUPER-SECRET-KEY-123")
        self.svc.settings.save()
        import logging
        logging.getLogger("littleagent").error("ключ SUPER-SECRET-KEY-123 и Bearer abcdefghijkl123")
        for h in logging.getLogger("littleagent").handlers:
            h.flush()
        blob = (self.tmp / "data" / "settings.json").read_text(encoding="utf-8") + (self.tmp / "data" / "log.txt").read_text(encoding="utf-8")
        self.assertNotIn("SUPER-SECRET-KEY-123", blob)
        self.assertNotIn("abcdefghijkl123", blob)
        self.assertIn("***", blob)

    def test_bom_off_by_default(self):
        self.assertFalse(self.svc.bom_config()["enabled"])

    def test_settings_roundtrip_and_corrupt_file(self):
        self.svc.settings.set("temperature", 0.7)
        self.svc.settings.save()
        from littleagent.settings import Settings
        self.assertEqual(Settings(self.tmp / "data" / "settings.json").get("temperature"), 0.7)
        (self.tmp / "data" / "settings.json").write_text("{битый", encoding="utf-8")
        s = Settings(self.tmp / "data" / "settings.json")
        self.assertEqual(s.get("temperature"), 0.0)  # умолчание
        self.assertTrue((self.tmp / "data" / "settings.bad").exists())


class GeometryTests(unittest.TestCase):
    AREA = (0, 0, 1920, 1080)

    def test_first_start_is_centered(self):
        g = geometry.fit_geometry("", (1000, 700), self.AREA)
        self.assertEqual(g, "1000x700+460+190")

    def test_saved_geometry_restored(self):
        self.assertEqual(geometry.fit_geometry("900x600+100+50", (1000, 700), self.AREA), "900x600+100+50")

    def test_offscreen_window_is_recentered_and_oversize_clamped(self):
        g = geometry.fit_geometry("900x600+5000+50", (1000, 700), self.AREA)
        self.assertEqual(g, "900x600+510+240")
        g = geometry.fit_geometry("4000x3000+0+0", (1000, 700), self.AREA)
        self.assertEqual(geometry.parse_geometry(g)[:2], (1920, 1080))

    def test_multi_monitor_negative_coords_kept(self):
        area = (-1920, 0, 3840, 1080)
        self.assertEqual(geometry.fit_geometry("800x600+-1500+100", (1000, 700), area), "800x600+-1500+100")

    def test_parse(self):
        self.assertEqual(geometry.parse_geometry("800x600+-10+20"), (800, 600, -10, 20))
        self.assertIsNone(geometry.parse_geometry("мусор"))

    def test_dialog_centered_over_parent_and_kept_on_screen(self):
        self.assertEqual(geometry.center_over((400, 200), (100, 100, 1000, 600), self.AREA), (400, 300))
        x, y = geometry.center_over((400, 200), (1800, 1000, 100, 100), self.AREA)
        self.assertLessEqual(x + 400, 1920)
        self.assertLessEqual(y + 200, 1080)


class ClipboardTests(unittest.TestCase):
    def test_mojibake_is_repaired(self):
        original = "Привет, мир! Это проверка исправления кракозябр из буфера обмена."
        garbled = original.encode("utf-8").decode("cp1251", errors="ignore")
        self.assertNotEqual(garbled, original)
        cands = textenc.clipboard_candidates(garbled)
        self.assertIn(original, [c.text for c in cands])

    def test_clean_text_first(self):
        text = "Нормальный русский текст без проблем, всё читается."
        self.assertEqual(textenc.clipboard_candidates(text)[0].text, text)


if __name__ == "__main__":
    unittest.main()
