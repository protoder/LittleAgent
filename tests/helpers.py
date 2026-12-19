"""Общие помощники тестов."""
import shutil
import tempfile
import unittest
from pathlib import Path


class TmpCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="la_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


def destroy_tk(root) -> None:
    """Закрывает окно Tk и собирает мусор так, чтобы переменные Tk, удалённые уже после закрытия окна, не давали
    шумных «unraisable» TclError в выводе pytest."""
    import gc
    import sys
    import tkinter

    hook = sys.unraisablehook

    def quiet(args):
        if not isinstance(args.exc_value, tkinter.TclError):
            hook(args)

    sys.unraisablehook = quiet
    try:
        root.destroy()
        gc.collect()
    finally:
        sys.unraisablehook = hook
