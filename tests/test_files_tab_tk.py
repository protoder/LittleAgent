"""Вкладка «Файлы» на настоящем tkinter: сборка от исходной папки (относительные пути) и разборка сборок с относительными путями.
Нужен tkinter и дисплей, иначе тесты пропускаются."""
import os
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import tkinter as tk
except ImportError:  # pragma: no cover
    tk = None

from littleagent import bundler
from tests.helpers import TmpCase, destroy_tk

PROJECT = '!!!config.py!!!\n"""Конфиг."""\nA = 1\n!!!main_window.py!!!\nimport config\n\n\n!!!sub/TASK.md!!!\n# Задача\nтекст без перевода строки в конце'


@unittest.skipIf(tk is None, "нет tkinter")
class FilesTabTkTests(TmpCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        try:
            from littleagent.gui.app import App
            from littleagent.gui.tab_text import FilesTab
            self.app = App()
            self.tab = FilesTab(self.app.nb, self.app.ctx)
        except tk.TclError:
            self.skipTest("нет дисплея")
        self.addCleanup(destroy_tk, self.app)
        self.boxes = {}
        for name in ("showinfo", "showerror", "showwarning", "askyesno"):
            m = mock.patch(f"tkinter.messagebox.{name}", return_value=True)
            self.boxes[name] = m.start()
            self.addCleanup(m.stop)
        self.project = self.tmp / "project"
        for rel, text in {"config.py": "A = 1\n", "main.py": "import config\n", "pkg/mod.py": "x = 1\n", "pkg/deep/z.py": "z = 3\n",
                          "notes.md": "заметки"}.items():
            f = self.project / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")

    def pump(self, cond, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            self.app.update()
            self.app.ui._poll()
            if cond():
                return True
            time.sleep(0.02)
        return False

    def headers(self, path):
        return [bundler.parse_header(l)[0] for l in path.read_bytes().splitlines(keepends=True) if bundler.parse_header(l)]

    # --- сборка
    def test_assemble_whole_root_with_relative_paths(self):
        t = self.tab
        t.root_var.set(str(self.project))
        t.masks.set("*.py")
        t.out.set(str(self.tmp / "out" / "bundle.txt"))
        t.assemble()
        self.assertTrue(self.pump(lambda: "Файлов собрано: 4" in t.asm_log.get("1.0", "end")))
        self.assertEqual(sorted(self.headers(self.tmp / "out" / "bundle.txt")), ["config.py", "main.py", "pkg/deep/z.py", "pkg/mod.py"])
        self.assertIn(f"Исходная папка: {self.project}", t.asm_log.get("1.0", "end"))

    def test_sources_are_chosen_inside_root_and_shown_as_relative(self):
        t = self.tab
        with mock.patch.object(t.ctx, "ask_dir", return_value=str(self.project / "pkg")) as ask:
            t._add_src(True)                                                     # корень не задан
            self.assertEqual(ask.call_count, 0)
            self.assertEqual(self.boxes["showinfo"].call_count, 1)
            t.root_var.set(str(self.project))
            t._add_src(True)
            self.assertEqual(ask.call_args.kwargs["initial"], str(self.project))  # диалог открывается в исходной папке
        with mock.patch.object(t.ctx, "open_files", return_value=[str(self.project / "config.py"), str(self.project / "pkg" / "deep" / "z.py")]):
            t._add_src(False)
        self.assertEqual(list(t.src.get(0, "end")), ["pkg", "config.py", "pkg/deep/z.py"])
        with mock.patch.object(t.ctx, "ask_dir", return_value=str(self.project / "pkg")):
            t._add_src(True)
        self.assertEqual(t.src.size(), 3)                                        # повтор не добавляется
        t.masks.set("*.*")
        t.out.set(str(self.tmp / "b.txt"))
        t.assemble()
        self.assertTrue(self.pump(lambda: "Файлов собрано" in t.asm_log.get("1.0", "end")))
        self.assertEqual(sorted(self.headers(self.tmp / "b.txt")), ["config.py", "pkg/deep/z.py", "pkg/mod.py"])

    def test_items_outside_root_and_root_itself_are_refused(self):
        t = self.tab
        t.root_var.set(str(self.project))
        other = self.tmp / "other"
        other.mkdir()
        for bad in (str(other), str(self.tmp), str(self.project)):
            with mock.patch.object(t.ctx, "ask_dir", return_value=bad):
                t._add_src(True)
        self.assertEqual(t.src.size(), 0)
        self.assertEqual(self.boxes["showerror"].call_count, 3)
        self.assertIsNone(t.rel_to_root(str(other / "x.txt")))
        self.assertEqual(t.rel_to_root(str(self.project / "pkg" / "mod.py")), "pkg/mod.py")

    def test_assemble_needs_root_and_result(self):
        t = self.tab
        t.assemble()
        t.root_var.set(str(self.project))
        t.assemble()
        self.assertEqual(self.boxes["showinfo"].call_count, 2)
        t.root_var.set(str(self.tmp / "нет такой"))
        t.out.set(str(self.tmp / "b.txt"))
        t.assemble()
        self.assertEqual(self.boxes["showinfo"].call_count, 3)

    # --- разборка
    def make_bundle(self, text=PROJECT, name="Project.txt"):
        p = self.tmp / name
        p.write_text(text, encoding="utf-8")
        return p

    def test_project_style_bundle_with_relative_names_is_unpacked(self):
        t = self.tab
        t.first.set(str(self.make_bundle()))
        t.dest.set(str(self.tmp / "unpacked"))
        t.preview()
        rows = [t.tree.item(i, "values") for i in t.tree.get_children()]
        dest = (self.tmp / "unpacked").resolve()
        self.assertEqual([(Path(r[0]).relative_to(dest).as_posix(), r[1]) for r in rows],
                         [("config.py", "новый"), ("main_window.py", "новый"), ("sub/TASK.md", "новый")])
        self.assertEqual(str(t.write_btn.cget("state")), "normal")
        t.write()
        self.assertEqual((self.tmp / "unpacked" / "config.py").read_text(encoding="utf-8"), '"""Конфиг."""\nA = 1\n')
        self.assertEqual((self.tmp / "unpacked" / "sub" / "TASK.md").read_text(encoding="utf-8"), "# Задача\nтекст без перевода строки в конце")
        self.assertIn("относительные пути", t.dis_hint.cget("text"))

    def test_relative_bundle_needs_a_folder_in_any_mode(self):
        t = self.tab
        t.first.set(str(self.make_bundle()))
        for mode in ("folder", "original"):
            t.mode.set(mode)
            t.preview()
            self.assertEqual(t.plan, [])
            self.assertEqual(str(t.write_btn.cget("state")), "disabled")
        self.assertEqual(self.boxes["showinfo"].call_count, 2)
        self.assertIn("пути относительные", self.boxes["showinfo"].call_args[0][1])
        t.dest.set(str(self.tmp / "d"))
        t.mode.set("original")                                                    # «по исходным путям» с относительными путями — тоже в папку
        t.preview()
        self.assertEqual(len(t.plan), 3)
        self.assertTrue(all(pf.error is None for pf in t.plan))

    def test_file_without_headers_explains_the_format(self):
        t = self.tab
        t.first.set(str(self.make_bundle("просто текст\nбез заголовков\n", "plain.txt")))
        t.dest.set(str(self.tmp / "d"))
        t.preview()
        self.assertEqual(self.boxes["showinfo"].call_count, 1)
        self.assertIn("!!!config.py!!!", self.boxes["showinfo"].call_args[0][1])
        self.assertEqual(t.plan, [])

    def test_existing_files_ask_before_overwrite_and_old_absolute_bundles_still_work(self):
        t = self.tab
        t.first.set(str(self.make_bundle()))
        t.dest.set(str(self.tmp / "u"))
        t.preview()
        t.write()
        t.preview()
        self.assertTrue(all("перезапись" in t.tree.item(i, "values")[1] for i in t.tree.get_children()))
        absolute = (self.tmp / "abs" / "q.txt").resolve()
        t.first.set(str(self.make_bundle(f"!!!{absolute}!!!\nабсолютный\n", "old.txt")))
        t.mode.set("original")
        t.dest.set("")
        t.preview()                                                               # полный путь: папка не нужна
        self.assertEqual([pf.target for pf in t.plan], [absolute])
        self.assertIn("полные пути", t.dis_hint.cget("text"))

    def test_assemble_then_unpack_elsewhere_gives_identical_tree(self):
        t = self.tab
        t.root_var.set(str(self.project))
        t.masks.set("*.*")
        t.out.set(str(self.tmp / "all.txt"))
        t.assemble()
        self.assertTrue(self.pump(lambda: "Файлов собрано: 5" in t.asm_log.get("1.0", "end")))
        t.first.set(str(self.tmp / "all.txt"))
        t.dest.set(str(self.tmp / "copy"))
        t.mode.set("folder")
        t.preview()
        t.write()
        for f in self.project.rglob("*"):
            if f.is_file():
                self.assertEqual((self.tmp / "copy" / f.relative_to(self.project)).read_bytes(), f.read_bytes(), f.name)


if __name__ == "__main__":
    unittest.main()
