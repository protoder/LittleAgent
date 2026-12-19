import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from launcher import apply as applier
from launcher import ed25519, launcher as launcher_mod
from launcher import manifest as mf
from littleagent import updater
from littleagent.errors import AgentError, CancelledError
from tests.fakeserver import FakeServer
from tests.helpers import TmpCase

SEED = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
PUB = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")


class Ed25519Tests(unittest.TestCase):
    def test_rfc8032_vectors(self):
        self.assertEqual(ed25519.publickey(SEED), PUB)
        sig = ed25519.sign(b"", SEED)
        self.assertEqual(sig.hex(), "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertTrue(ed25519.verify(sig, b"", PUB))
        seed2 = bytes.fromhex("4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb")
        sig2 = ed25519.sign(b"\x72", seed2)
        self.assertEqual(sig2.hex(), "92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")

    def test_rejects_tampering(self):
        sig = ed25519.sign(b"msg", SEED)
        self.assertTrue(ed25519.verify(sig, b"msg", PUB))
        self.assertFalse(ed25519.verify(sig, b"msg2", PUB))
        bad = bytearray(sig)
        bad[5] ^= 1
        self.assertFalse(ed25519.verify(bytes(bad), b"msg", PUB))
        self.assertFalse(ed25519.verify(sig[:-1], b"msg", PUB))
        self.assertFalse(ed25519.verify(sig, b"msg", b"\x00" * 32))

    def test_matches_cryptography_library(self):
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
            from cryptography.hazmat.primitives import serialization
        except ImportError:
            self.skipTest("нет cryptography")
        seed = os.urandom(32)
        key = Ed25519PrivateKey.from_private_bytes(seed)
        pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.assertEqual(ed25519.publickey(seed), pub)
        self.assertEqual(ed25519.sign(b"hello", seed), key.sign(b"hello"))


class ManifestTests(unittest.TestCase):
    def test_sign_verify_and_canonical_independent_of_key_order(self):
        m1 = {"version": "1.0", "files": [{"path": "a", "sha256": "x"}], "base_url": "u"}
        m2 = {"base_url": "u", "files": [{"sha256": "x", "path": "a"}], "version": "1.0"}
        sig = mf.sign_manifest(m1, SEED)
        self.assertTrue(mf.verify_manifest(m2, sig, PUB))
        self.assertFalse(mf.verify_manifest({**m1, "version": "9"}, sig, PUB))
        self.assertFalse(mf.verify_manifest(m1, "не-base64!!", PUB))
        self.assertFalse(mf.verify_manifest(m1, sig, None))

    def test_versions(self):
        self.assertTrue(mf.is_newer("1.10.0", "1.9.9"))
        self.assertTrue(mf.is_newer("1.0.1", "1.0"))
        self.assertFalse(mf.is_newer("1.0", "1.0.0"))
        self.assertFalse(mf.is_newer("0.9", "1.0"))

    def test_safe_relpath(self):
        for bad in ("../x", "/abs", "C:/x", "a/../b", "", "..\\x"):
            self.assertIsNone(mf.safe_relpath(bad), bad)
        self.assertEqual(mf.safe_relpath("a\\b/c.dll"), "a/b/c.dll")


def make_manifest(files: dict, version="2.0.0", base_url="http://x/"):
    import hashlib
    return {"version": version, "base_url": base_url,
            "files": [{"path": p, "sha256": hashlib.sha256(d).hexdigest(), "size": len(d)} for p, d in files.items()]}


class ApplyTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.start, self.app, self.backup = self.tmp / "start", self.tmp / "app", self.tmp / "data" / "backup"
        self.start.mkdir()
        self.app.mkdir()
        (self.app / "old.txt").write_bytes(b"old-1")
        (self.app / "keep.txt").write_bytes(b"keep")

    def put_signed(self, files, **kw):
        for p, d in files.items():
            f = self.start / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(d)
        man = make_manifest(files, **kw)
        (self.start / "update.json").write_text(json.dumps({"manifest": man, "signature": mf.sign_manifest(man, SEED)}), encoding="utf-8")

    def apply(self):
        return applier.apply_start_dir(self.start, self.app, self.backup, PUB)

    def test_signed_update_applied_backup_made_start_cleared(self):
        self.put_signed({"old.txt": b"new-1", "sub/new.bin": b"\x00\x01"})
        res = self.apply()
        self.assertIsNone(res.error)
        self.assertTrue(res.signed)
        self.assertEqual(res.version, "2.0.0")
        self.assertEqual((self.app / "old.txt").read_bytes(), b"new-1")
        self.assertEqual((self.app / "sub" / "new.bin").read_bytes(), b"\x00\x01")
        self.assertEqual((self.app / "keep.txt").read_bytes(), b"keep")
        self.assertEqual(list(self.start.iterdir()), [])
        backups = list(self.backup.iterdir())
        self.assertEqual((backups[0] / "old.txt").read_bytes(), b"old-1")

    def test_rollback_on_failure_restores_everything(self):
        self.put_signed({"old.txt": b"new-1", "b.txt": b"b", "c.txt": b"c"})
        real = os.replace
        calls = {"n": 0}

        def flaky(src, dst):
            if str(dst).endswith("c.txt"):
                raise PermissionError("файл занят")
            return real(src, dst)
        with mock.patch("launcher.apply.os.replace", side_effect=flaky):
            res = self.apply()
        self.assertTrue(res.rolled_back)
        self.assertIn("не удалось", res.error)
        self.assertEqual((self.app / "old.txt").read_bytes(), b"old-1")  # восстановлен из копии
        self.assertFalse((self.app / "b.txt").exists())                 # созданное удалено
        self.assertFalse((self.app / "c.txt").exists())
        self.assertEqual(list(self.start.iterdir()), [])

    def test_bad_signature_rejected_and_nothing_changes(self):
        self.put_signed({"old.txt": b"evil"})
        doc = json.loads((self.start / "update.json").read_text())
        doc["manifest"]["version"] = "9.9.9"  # подмена после подписи
        (self.start / "update.json").write_text(json.dumps(doc))
        res = self.apply()
        self.assertIn("подпись", res.error)
        self.assertEqual((self.app / "old.txt").read_bytes(), b"old-1")

    def test_tampered_file_rejected(self):
        self.put_signed({"old.txt": b"new-1"})
        (self.start / "old.txt").write_bytes(b"new-X")  # тот же размер, другое содержимое
        res = self.apply()
        self.assertIn("SHA-256", res.error)
        self.assertEqual((self.app / "old.txt").read_bytes(), b"old-1")

    def test_path_traversal_in_manifest_rejected(self):
        self.put_signed({"old.txt": b"x"})
        man = make_manifest({"old.txt": b"x"})
        man["files"][0]["path"] = "../outside.txt"
        (self.start / "update.json").write_text(json.dumps({"manifest": man, "signature": mf.sign_manifest(man, SEED)}))
        res = self.apply()
        self.assertTrue(res.error)
        self.assertFalse((self.tmp / "outside.txt").exists())

    def test_manual_drop_without_marker_is_applied(self):
        (self.start / "d").mkdir()
        (self.start / "d" / "x.txt").write_bytes(b"manual")
        (self.start / "old.txt").write_bytes(b"manual-old")
        res = self.apply()
        self.assertIsNone(res.error)
        self.assertFalse(res.signed)
        self.assertEqual((self.app / "d" / "x.txt").read_bytes(), b"manual")
        self.assertEqual((self.app / "old.txt").read_bytes(), b"manual-old")
        self.assertEqual(list(self.start.iterdir()), [])

    def test_partial_download_is_not_applied(self):
        (self.start / ".download").mkdir()
        (self.start / ".download" / "old.txt").write_bytes(b"half")
        res = self.apply()
        self.assertEqual(res.applied, [])
        self.assertEqual((self.app / "old.txt").read_bytes(), b"old-1")
        self.assertFalse((self.start / ".download").exists())

    def test_empty_start_does_nothing(self):
        self.assertEqual(self.apply().applied, [])

    def test_old_backups_pruned(self):
        for i in range(5):
            (self.backup / f"2020010{i}-000000").mkdir(parents=True)
        self.put_signed({"old.txt": b"n"})
        self.apply()
        self.assertLessEqual(len(list(self.backup.iterdir())), 3)


class LauncherMainTests(TmpCase):
    @unittest.skipIf(os.name == "nt", "скрипт-заглушка для POSIX")
    def test_applies_update_then_starts_app(self):
        base = self.tmp
        (base / "app").mkdir()
        (base / "start").mkdir()
        exe = base / "app" / "LittleAgent"
        exe.write_text("#!/bin/sh\ncp \"$(dirname \"$0\")/payload.txt\" \"$LITTLEAGENT_HOME/ran.txt\"\n")
        exe.chmod(0o755)
        (base / "app" / "payload.txt").write_text("v1")
        (base / "start" / "payload.txt").write_text("v2")  # ручное обновление
        with mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(base)}):
            self.assertEqual(launcher_mod.main([]), 0)
        for _ in range(50):
            if (base / "ran.txt").exists():
                break
            import time; time.sleep(0.1)
        self.assertEqual((base / "ran.txt").read_text(), "v2")  # обновление применено ДО запуска
        self.assertEqual(list((base / "start").iterdir()), [])

    def test_launcher_has_only_stdlib_imports(self):
        import ast, pathlib
        std = set(sys.stdlib_module_names)
        for f in pathlib.Path("launcher").glob("*.py"):
            for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
                mods = []
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    mods = [node.module.split(".")[0]]
                for m in mods:
                    self.assertTrue(m in std or m in ("apply", "pubkey", "manifest", "ed25519", "launcher"), (f.name, m))


class UpdaterClientTests(TmpCase):
    def run_case(self, files, **kw):
        holder = {}

        def handler(method, path, headers, body):
            return holder["h"](method, path, headers, body)
        srv = FakeServer(handler)
        man = make_manifest(files, kw.get("version", "2.0.0"), srv.url + "/files/")
        sig = mf.sign_manifest(man, kw.get("seed", SEED))

        def h(method, path, headers, body):
            if path == "/update.json":
                return 200, {"manifest": man, "signature": sig}
            rel = path[len("/files/"):]
            if rel in files:
                return 200, files[rel] + (b"!" if kw.get("tamper") == rel else b"")
            return 404, "нет"
        holder["h"] = h
        return srv

    def test_full_cycle_check_download_apply(self):
        files = {"LittleAgent.exe": b"EXE" * 1000, "lib/x.dll": "данные".encode()}
        srv = self.run_case(files)
        start, app = self.tmp / "start", self.tmp / "app"
        (app / "lib").mkdir(parents=True)
        (app / "lib" / "x.dll").write_bytes(b"old")
        progress = []
        with srv:
            info = updater.check_and_download(srv.url + "/update.json", "1.0.0", start, lambda *a: progress.append(a),
                                              public_key=PUB)
        self.assertEqual(info.version, "2.0.0")
        self.assertEqual(updater.pending_version(start), "2.0.0")
        self.assertTrue((start / "update.json").exists())
        self.assertFalse((start / ".download").exists())
        self.assertTrue(progress)
        res = applier.apply_start_dir(start, app, self.tmp / "data" / "backup", PUB)
        self.assertIsNone(res.error)
        self.assertEqual((app / "LittleAgent.exe").read_bytes(), b"EXE" * 1000)
        self.assertEqual((app / "lib" / "x.dll").read_bytes(), "данные".encode())

    def test_no_update_when_not_newer(self):
        srv = self.run_case({"a": b"1"}, version="1.0.0")
        with srv:
            self.assertIsNone(updater.check(srv.url + "/update.json", "1.0.0", PUB))

    def test_wrong_signature_rejected(self):
        srv = self.run_case({"a": b"1"}, seed=bytes(range(32)))
        with srv, self.assertRaises(AgentError) as cm:
            updater.check(srv.url + "/update.json", "1.0.0", PUB)
        self.assertIn("подпись", str(cm.exception).lower())

    def test_hash_mismatch_leaves_start_untouched(self):
        srv = self.run_case({"a.bin": b"1234", "b.bin": b"5678"}, tamper="b.bin")
        start = self.tmp / "start"
        with srv, self.assertRaises(AgentError):
            updater.check_and_download(srv.url + "/update.json", "1.0.0", start, public_key=PUB)
        self.assertEqual(list(start.iterdir()) if start.exists() else [], [])

    def test_cancel_during_download(self):
        import threading
        srv = self.run_case({"a.bin": b"1", "b.bin": b"2"})
        ev = threading.Event()
        start = self.tmp / "start"

        def progress(n, total, name):
            if n == 1:
                ev.set()
        with srv, self.assertRaises(CancelledError):
            updater.check_and_download(srv.url + "/update.json", "1.0.0", start, progress, ev, public_key=PUB)
        self.assertFalse((start / "update.json").exists())

    def test_no_public_key_configured(self):
        with mock.patch.dict(os.environ, {"LITTLEAGENT_PUBKEY_HEX": ""}), self.assertRaises(AgentError):
            updater.check("http://127.0.0.1:9/u.json", "1.0.0")


class UpdateSourcesTests(TmpCase):
    MYTH = "https://myth.alexvr.ru/updates/LittleAgent.zip"
    GH = "https://github.com/AlexeyVereshchagin/LittleAgent/releases/latest/download/LittleAgent.zip"

    def test_defaults_are_the_two_given_addresses_and_ads_folder(self):
        from littleagent.settings import DEFAULTS
        self.assertEqual((DEFAULTS["update_url"], DEFAULTS["update_url2"]), (self.MYTH, self.GH))
        self.assertEqual(DEFAULTS["ads_url"], "https://myth.alexvr.ru/advert")

    def test_removed_gigachat_model_in_old_settings_is_replaced(self):
        from littleagent.settings import Settings
        f = self.tmp / "settings.json"
        f.write_text(json.dumps({"models": {"gigachat": "GigaChat", "proxyapi": "x"}}), encoding="utf-8")
        self.assertEqual(Settings(f).get_model("gigachat"), "GigaChat-2")
        self.assertEqual(Settings(f).get_model("proxyapi"), "x")

    def test_obsolete_default_urls_are_replaced(self):
        from littleagent.settings import Settings, DEFAULT_UPDATE_URLS
        f = self.tmp / "settings.json"
        f.write_text(json.dumps({"update_url": "https://myth.alexvr.ru/updates/AgentManager.zip",
                                 "update_url2": "https://github.com/AlexeyVereshchagin/AgentManager/releases/latest/download/LittleAgent.zip"}),
                     encoding="utf-8")
        s = Settings(f)
        self.assertEqual((s.get("update_url"), s.get("update_url2")), DEFAULT_UPDATE_URLS)

    def test_empty_urls_in_old_settings_file_fall_back_to_defaults(self):
        from littleagent.settings import Settings
        f = self.tmp / "settings.json"
        f.write_text(json.dumps({"update_url": "", "ads_url": "", "update_url2": "https://x/y.exe"}), encoding="utf-8")
        s = Settings(f)
        self.assertEqual(s.get("update_url"), self.MYTH)
        self.assertEqual(s.get("ads_url"), "https://myth.alexvr.ru/advert")
        self.assertEqual(s.get("update_url2"), "https://x/y.exe")

    def make_zip(self, files, version="2.0.0", seed=SEED, extra=None, prefix=""):
        import io, zipfile
        man = make_manifest(files, version)
        del man["base_url"]
        doc = json.dumps({"manifest": man, "signature": mf.sign_manifest(man, seed)})
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(prefix + "update.json", doc)
            for k, v in files.items():
                z.writestr(prefix + k, v)
            for k, v in (extra or {}).items():
                z.writestr(k, v)
        return buf.getvalue()

    def serve(self, data, counter=None):
        def h(method, path, headers, body):
            return 200, data, {"ETag": '"v1"'}
        return FakeServer(h)

    def test_archive_full_cycle_and_apply(self):
        files = {"LittleAgent.exe": b"EXE" * 100, "lib/x.dll": b"dll"}
        srv = self.serve(self.make_zip(files))
        start, app = self.tmp / "start", self.tmp / "app"
        with srv:
            info = updater.check_and_download_any([srv.url + "/LittleAgent.zip"], "1.0.0", start, public_key=PUB)
        self.assertEqual(info.version, "2.0.0")
        self.assertEqual(updater.pending_version(start), "2.0.0")
        self.assertEqual(sorted(p.name for p in start.iterdir()), ["LittleAgent.exe", "lib", "update.json"])
        res = applier.apply_start_dir(start, app, self.tmp / "bk", PUB)
        self.assertIsNone(res.error)
        self.assertEqual((app / "LittleAgent.exe").read_bytes(), b"EXE" * 100)

    def test_archive_with_top_folder(self):
        srv = self.serve(self.make_zip({"LittleAgent.exe": b"E"}, prefix="AgentManager/"))
        with srv:
            info = updater.check_and_download_any([srv.url + "/a.zip"], "1.0.0", self.tmp / "start", public_key=PUB)
        self.assertEqual(info.version, "2.0.0")

    def test_archive_not_newer_and_state_skips_download(self):
        srv = self.serve(self.make_zip({"a": b"1"}, version="1.0.0"))
        state = self.tmp / "state.json"
        with srv:
            for _ in range(2):
                self.assertIsNone(updater.check_and_download_any([srv.url + "/a.zip"], "1.0.0", self.tmp / "start",
                                                                 public_key=PUB, state_file=state))
        self.assertEqual([r[0] for r in srv.requests], ["HEAD", "GET", "HEAD"])  # второй раз архив не качали

    def test_archive_bad_signature_and_extra_files_ignored(self):
        srv = self.serve(self.make_zip({"a": b"1"}, seed=bytes(range(32))))
        with srv, self.assertRaises(AgentError) as cm:
            updater.check_and_download_any([srv.url + "/a.zip"], "1.0.0", self.tmp / "start", public_key=PUB)
        self.assertIn("подпись", str(cm.exception).lower())
        srv2 = self.serve(self.make_zip({"a": b"1"}, extra={"evil.exe": b"X", "../../x": b"Y"}))
        start = self.tmp / "start2"
        with srv2:
            updater.check_and_download_any([srv2.url + "/a.zip"], "1.0.0", start, public_key=PUB)
        self.assertEqual(sorted(p.name for p in start.iterdir()), ["a", "update.json"])

    def test_archive_hash_mismatch_and_not_a_zip(self):
        import io, zipfile
        data = self.make_zip({"a": b"1234"})
        bad = data.replace(b"1234", b"9999")  # хранится без сжатия -> содержимое подменено, подпись манифеста цела
        start = self.tmp / "start"
        with self.serve(bad) as srv, self.assertRaises(AgentError):
            updater.check_and_download_any([srv.url + "/a.zip"], "1.0.0", start, public_key=PUB)
        self.assertEqual(list(start.iterdir()) if start.exists() else [], [])
        with self.serve(b"MZ not a zip") as srv, self.assertRaises(AgentError) as cm:
            updater.check_and_download_any([srv.url + "/LittleAgent.zip"], "1.0.0", start, public_key=PUB)
        self.assertIn("zip", str(cm.exception))

    def test_falls_back_to_second_source(self):
        srv = self.serve(self.make_zip({"LittleAgent.exe": b"E" * 10}))
        start = self.tmp / "start"
        with srv:
            info = updater.check_and_download_any(["http://127.0.0.1:9/LittleAgent.zip", srv.url + "/LittleAgent.zip"],
                                                  "1.0.0", start, public_key=PUB)
        self.assertEqual(info.version, "2.0.0")
        self.assertEqual((start / "LittleAgent.exe").read_bytes(), b"E" * 10)

    def test_first_working_source_wins(self):
        a = self.serve(self.make_zip({"x": b"1"}, version="1.0.0"))
        b = self.serve(self.make_zip({"x": b"2"}, version="9.0.0"))
        with a, b:
            self.assertIsNone(updater.check_and_download_any([a.url + "/a.zip", b.url + "/a.zip"], "1.0.0",
                                                             self.tmp / "start", public_key=PUB))
        self.assertEqual(b.requests, [])

    def test_download_survives_file_briefly_locked_by_antivirus(self):
        import os
        from unittest import mock
        real, calls = os.replace, []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 30:  # дольше прежних 10 секунд: ждём без ограничения
                e = PermissionError(13, "Процесс не может получить доступ к файлу")
                e.winerror = 32
                raise e
            return real(src, dst)
        srv = self.serve(self.make_zip({"LittleAgent.exe": b"E"}))
        with srv, mock.patch("os.replace", flaky), mock.patch("time.sleep"):
            info = updater.check_and_download_any([srv.url + "/LittleAgent.zip"], "1.0.0", self.tmp / "start", public_key=PUB)
        self.assertEqual(info.version, "2.0.0")
        self.assertGreaterEqual(len(calls), 30)

    def test_all_sources_fail(self):
        with self.assertRaises(AgentError) as cm:
            updater.check_and_download_any(["http://127.0.0.1:9/a/LittleAgent.zip", "http://127.0.0.1:9/b/LittleAgent.zip"],
                                           "1.0.0", self.tmp / "start", public_key=PUB)
        self.assertIn("a/LittleAgent.zip", str(cm.exception))
        self.assertIn("b/LittleAgent.zip", str(cm.exception))

    def test_json_address_keeps_old_manifest_mode(self):
        srv = UpdaterClientTests.run_case(self, {"LittleAgent.exe": b"E"})
        with srv:
            info = updater.check_and_download_any([srv.url + "/update.json"], "1.0.0", self.tmp / "start", public_key=PUB)
        self.assertEqual(info.version, "2.0.0")


if __name__ == "__main__":
    unittest.main()
