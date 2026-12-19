import os
import time
import unittest
from unittest import mock

from littleagent import bom
from littleagent.bom import BomStatus
from tests.helpers import TmpCase

RU = "Привет, мир\n".encode("utf-8")


class AddBomTests(TmpCase):
    def test_adds_bom_atomically(self):
        f = self.tmp / "a.csv"
        f.write_bytes(RU)
        self.assertIs(bom.add_bom(f), BomStatus.ADDED)
        self.assertEqual(f.read_bytes(), bom.BOM + RU)
        self.assertEqual(list(self.tmp.iterdir()), [f])  # временных файлов не осталось

    def test_idempotent(self):
        f = self.tmp / "a.csv"
        f.write_bytes(bom.BOM + RU)
        self.assertIs(bom.add_bom(f), BomStatus.HAS_BOM)
        self.assertEqual(f.read_bytes(), bom.BOM + RU)

    def test_non_utf8_skipped(self):
        f = self.tmp / "a.txt"
        data = "Привет".encode("cp1251")
        f.write_bytes(data)
        self.assertIs(bom.add_bom(f), BomStatus.NOT_UTF8)
        self.assertEqual(f.read_bytes(), data)

    def test_truncated_utf8_is_not_valid(self):
        f = self.tmp / "a.txt"
        f.write_bytes(RU[:-1] + b"\xd0")  # обрыв многобайтового символа в конце
        self.assertIs(bom.add_bom(f), BomStatus.NOT_UTF8)

    def test_empty_skipped(self):
        f = self.tmp / "a.txt"
        f.write_bytes(b"")
        self.assertIs(bom.add_bom(f), BomStatus.EMPTY)

    def test_locked_file_skipped_and_untouched(self):
        f = self.tmp / "a.txt"
        f.write_bytes(RU)
        with mock.patch("littleagent.bom.os.replace", side_effect=PermissionError("locked")):
            self.assertIs(bom.add_bom(f), BomStatus.LOCKED)
        self.assertEqual(f.read_bytes(), RU)
        self.assertEqual(list(self.tmp.iterdir()), [f])

    def test_ascii_file_gets_bom(self):
        f = self.tmp / "a.csv"
        f.write_bytes(b"a;b\n1;2\n")
        self.assertIs(bom.add_bom(f), BomStatus.ADDED)


class ScanTests(TmpCase):
    def test_masks_and_recursion(self):
        (self.tmp / "sub").mkdir()
        for name in ("a.csv", "b.TXT", "c.log", "sub/d.csv"):
            (self.tmp / name).write_bytes(RU)
        rep = bom.run_once([self.tmp], "*.csv;*.txt")
        self.assertEqual(sorted(p.name for p in rep.added), ["a.csv", "b.TXT", "d.csv"])
        self.assertEqual((self.tmp / "c.log").read_bytes(), RU)
        rep2 = bom.run_once([self.tmp], "*.csv;*.txt")
        self.assertEqual(rep2.added, [])
        self.assertEqual(rep2.checked, 3)

    def test_missing_folder_ignored(self):
        self.assertEqual(bom.run_once([self.tmp / "нет"], "*.txt").checked, 0)

    def test_parse_masks(self):
        self.assertEqual(bom.parse_masks("*.csv; *.txt,*.md"), ["*.csv", "*.txt", "*.md"])


class WatcherTests(TmpCase):
    def _wait(self, cond, timeout=5.0):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_disabled_by_default_does_nothing(self):
        f = self.tmp / "a.txt"
        f.write_bytes(RU)
        w = bom.BomWatcher(lambda: {"enabled": False, "folders": [str(self.tmp)], "masks": "*.txt", "interval_min": 0.01})
        w.start()
        time.sleep(0.4)
        w.stop()
        self.assertEqual(f.read_bytes(), RU)

    def test_enabled_adds_bom(self):
        f = self.tmp / "a.txt"
        f.write_bytes(RU)
        w = bom.BomWatcher(lambda: {"enabled": True, "folders": [str(self.tmp)], "masks": "*.txt", "interval_min": 0.01})
        w.start()
        try:
            self.assertTrue(self._wait(lambda: f.read_bytes().startswith(bom.BOM)))
        finally:
            w.stop()


if __name__ == "__main__":
    unittest.main()
