import sys
import threading
import time
import unittest

from littleagent import pyrunner
from tests.helpers import TmpCase


class ParseTests(unittest.TestCase):
    def test_pytest_summary(self):
        s = pyrunner.parse_test_output(["....F", "=== 1 failed, 3 passed, 2 skipped in 0.12s ==="], "pytest")
        self.assertEqual((s.passed, s.failed, s.skipped), (3, 1, 2))
        s = pyrunner.parse_test_output(["5 passed in 0.01s"], "pytest")
        self.assertEqual((s.passed, s.failed), (5, 0))

    def test_unittest_summary(self):
        out = ["Ran 7 tests in 0.002s", "", "FAILED (failures=2, errors=1, skipped=1)"]
        s = pyrunner.parse_test_output(out, "unittest")
        self.assertEqual((s.passed, s.failed, s.skipped), (3, 3, 1))
        s = pyrunner.parse_test_output(["Ran 4 tests in 0.1s", "OK"], "unittest")
        self.assertEqual((s.passed, s.failed), (4, 0))


class ProjectTests(TmpCase):
    def test_find_main(self):
        self.assertIsNone(pyrunner.find_main(self.tmp))
        (self.tmp / "__main__.py").write_text("print(1)")
        self.assertEqual(pyrunner.find_main(self.tmp).name, "__main__.py")
        (self.tmp / "main.py").write_text("print(1)")
        self.assertEqual(pyrunner.find_main(self.tmp).name, "main.py")

    def test_run_main_streams_output(self):
        (self.tmp / "main.py").write_text("print('привет из программы')\nimport sys; sys.exit(3)", encoding="utf-8")
        lines = []
        rc = pyrunner.run_main(self.tmp, lines.append)
        self.assertEqual(rc, 3)
        self.assertIn("привет из программы", lines)

    def test_stop_kills_process_quickly(self):
        (self.tmp / "main.py").write_text("import time\nprint('start', flush=True)\ntime.sleep(60)", encoding="utf-8")
        stop = threading.Event()
        lines = []

        def on_line(l):
            lines.append(l)
            if l == "start":
                stop.set()

        t0 = time.time()
        rc = pyrunner.run_main(self.tmp, on_line, stop)
        self.assertEqual(rc, -1)
        self.assertLess(time.time() - t0, 10)

    def test_run_tests_unittest_pass_and_fail(self):
        (self.tmp / "test_a.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n"
            "    def test_bad(self): self.assertEqual(1, 2)\n", encoding="utf-8")
        s = pyrunner.run_tests(self.tmp, lambda l: None)
        self.assertEqual(s.runner in ("unittest", "pytest"), True)
        self.assertEqual((s.passed, s.failed), (1, 1))
        self.assertFalse(s.ok)
        self.assertIn("прошло 1, упало 1", s.text())

    def test_run_tests_all_green(self):
        (self.tmp / "test_a.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n", encoding="utf-8")
        s = pyrunner.run_tests(self.tmp, lambda l: None)
        self.assertTrue(s.ok)

    @unittest.skipIf(sys.platform == "win32", "долго; проверяется вручную на Windows")
    def test_create_venv(self):
        lines = []
        rc = pyrunner.create_venv(self.tmp, lines.append)
        self.assertEqual(rc, 0, lines)
        self.assertTrue(pyrunner.venv_python(self.tmp).exists())

    def test_install_requires_requirements(self):
        from littleagent.errors import AgentError
        with self.assertRaises(AgentError):
            pyrunner.install_deps(self.tmp, lambda l: None)


if __name__ == "__main__":
    unittest.main()
