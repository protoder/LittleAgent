"""tools/set_pubkey.py и сами .bat-файлы сборки (статическая проверка: на Linux cmd.exe не запустить)."""
import re
import subprocess
import sys
import unittest
from pathlib import Path

from tests.helpers import TmpCase

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import set_pubkey  # noqa: E402

TEMPLATE = '"""doc"""\nimport os\n\nPUBLIC_KEY_HEX = ""\n\n\ndef public_key():\n    return None\n'


class SetPubkeyTests(TmpCase):
    def setUp(self):
        super().setUp()
        self.target = self.tmp / "pubkey.py"
        self.target.write_text(TEMPLATE, encoding="utf-8", newline="")
        self.key = self.tmp / "update_signing_key.txt"
        self.key.write_text("ab" * 32, encoding="ascii")

    def test_writes_public_key_matching_the_private_one(self):
        from launcher import ed25519
        pub = set_pubkey.set_pubkey(self.key, self.target)
        self.assertEqual(pub, ed25519.publickey(bytes.fromhex("ab" * 32)).hex())
        text = self.target.read_text(encoding="utf-8")
        self.assertIn(f'PUBLIC_KEY_HEX = "{pub}"', text)
        self.assertEqual(text.count("PUBLIC_KEY_HEX"), 1)
        self.assertTrue(text.endswith("return None\n"))                       # остальной файл не тронут

    def test_rewrite_is_idempotent_and_replaces_old_value(self):
        set_pubkey.set_pubkey(self.key, self.target)
        first = self.target.read_text(encoding="utf-8")
        set_pubkey.set_pubkey(self.key, self.target)
        self.assertEqual(self.target.read_text(encoding="utf-8"), first)
        self.key.write_text("cd" * 32, encoding="ascii")
        new = set_pubkey.set_pubkey(self.key, self.target)
        self.assertIn(new, self.target.read_text(encoding="utf-8"))
        self.assertEqual(self.target.read_text(encoding="utf-8").count("PUBLIC_KEY_HEX"), 1)

    def test_real_pubkey_module_accepts_the_result(self):
        pub = set_pubkey.set_pubkey(self.key, self.target)
        ns: dict = {}
        exec(compile(self.target.read_text(encoding="utf-8").replace("return None", f"return bytes.fromhex({pub!r})"), "p", "exec"), ns)
        self.assertEqual(len(ns["public_key"]()), 32)

    def test_bad_inputs_fail_cleanly(self):
        for content in ("zz", "ab" * 31, ""):
            self.key.write_text(content, encoding="ascii")
            with self.assertRaises(ValueError):
                set_pubkey.set_pubkey(self.key, self.target)
        self.key.write_text("ab" * 32, encoding="ascii")
        self.target.write_text("x = 1\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            set_pubkey.set_pubkey(self.key, self.target)
        with self.assertRaises(OSError):
            set_pubkey.set_pubkey(self.tmp / "нет_файла.txt", self.target)

    def test_command_line_exit_codes(self):
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "set_pubkey.py"), str(self.tmp / "нет.txt")], capture_output=True)
        self.assertEqual(r.returncode, 1)

    def test_keygen_then_set_pubkey_end_to_end_on_a_copy(self):
        key = self.tmp / "k.txt"
        r = subprocess.run([sys.executable, str(ROOT / "tools" / "make_update.py"), "keygen", "--out", str(key)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        pub = set_pubkey.set_pubkey(key, self.target)
        self.assertIn(pub, r.stdout)                                           # тот же ключ, что напечатал keygen


class BatFilesTests(unittest.TestCase):
    """Статическая проверка .bat: кодировка cp866 и CRLF (как у install.bat), все метки существуют, нет скобочных блоков."""
    FILES = ("build_exe.bat", "make_keys.bat", "make_update.bat")

    def read(self, name):
        raw = (ROOT / name).read_bytes()
        return raw, raw.decode("cp866")

    def test_encoding_and_line_endings(self):
        for name in self.FILES:
            raw, text = self.read(name)
            self.assertFalse(raw.startswith(b"\xef\xbb\xbf"), name)
            self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), f"{name}: есть строки с LF без CR")
            self.assertTrue(text.startswith("@echo off\r\nchcp 866 >nul"), name)

    def test_all_goto_and_call_targets_exist(self):
        for name in self.FILES:
            _raw, text = self.read(name)
            labels = {m.group(1).lower() for m in re.finditer(r"^:(\w+)", text, re.M)}
            refs = {m.group(1).lower() for m in re.finditer(r"(?:goto|call)\s+:(\w+)", text, re.I)}
            self.assertEqual(refs - labels, set(), name)
            self.assertEqual(len(re.findall(r"^:(\w+)", text, re.M)), len(labels), f"{name}: повторяющаяся метка")
            self.assertNotIn("goto :eof", text.lower().replace("exit /b", ""))

    def test_no_parenthesized_blocks_or_unquoted_specials(self):
        for name in self.FILES:
            _raw, text = self.read(name)
            for n, line in enumerate(text.splitlines(), 1):
                s = line.strip()
                self.assertFalse(s.endswith("(") and not s.lower().startswith(("rem", "echo", "choice")), f"{name}:{n} скобочный блок: {line}")
                self.assertFalse(s.startswith(")"), f"{name}:{n}: {line}")
                if s.lower().startswith("echo ") and "%" not in s:
                    self.assertNotRegex(s[5:], r"[&|<>^]", f"{name}:{n} спецсимвол в echo: {line}")

    def test_commands_point_to_existing_files(self):
        _raw, build = self.read("build_exe.bat")
        _raw, keys = self.read("make_keys.bat")
        for path in ("build.py", "requirements-dev.txt", "launcher/pubkey.py", "tools/make_update.py", "tools/set_pubkey.py"):
            self.assertTrue((ROOT / path).exists(), path)
        for token in ("build.py --clean", "requirements-dev.txt", "dist\\LittleAgent\\LittleAgent.exe", "--with-python", "--python-runtime-url"):
            self.assertIn(token, build)
        for token in ("tools\\make_update.py keygen", "tools\\set_pubkey.py", "update_signing_key.txt"):
            self.assertIn(token, keys)
        _raw, upd = self.read("make_update.bat")
        for token in ("tools\\make_update.py build", "--archive", "--key update_signing_key.txt", "LittleAgent.exe", "LittleAgent.zip"):
            self.assertIn(token, upd)
        self.assertIn("update_signing_key.txt", (ROOT / ".gitignore").read_text(encoding="utf-8"))

    def test_build_py_flags_used_by_the_bat_exist(self):
        r = subprocess.run([sys.executable, str(ROOT / "build.py"), "--help"], capture_output=True, text=True, encoding="utf-8")
        for flag in ("--clean", "--with-python", "--python-runtime-url"):
            self.assertIn(flag, r.stdout)


if __name__ == "__main__":
    unittest.main()
