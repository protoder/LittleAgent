"""Контекстное меню текстовых полей (правая кнопка мыши). Нужен настоящий tkinter и дисплей, иначе тесты пропускаются."""
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:  # pragma: no cover
    tk = None


@unittest.skipIf(tk is None, "нет tkinter")
class ContextMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("нет дисплея")
        from littleagent.gui import common
        cls.common = common
        common.install_context_menus(cls.root)

    @classmethod
    def tearDownClass(cls):
        from tests.helpers import destroy_tk
        destroy_tk(cls.root)

    def states(self, w):
        return {a: en for _l, a, en in self.common.context_menu_items(w) if a}

    def test_editable_text_items_follow_selection(self):
        t = tk.Text(self.root)
        t.insert("1.0", "привет")
        s = self.states(t)
        self.assertEqual(list(s), ["undo", "redo", "cut", "copy", "paste", "delete", "select_all"])
        self.assertFalse(s["cut"] or s["copy"] or s["delete"])  # выделения нет
        t.tag_add("sel", "1.0", "end-1c")
        s = self.states(t)
        self.assertTrue(s["cut"] and s["copy"] and s["delete"])

    def test_readonly_text_only_copy_and_select_all(self):
        t = tk.Text(self.root, state="disabled")
        self.assertEqual(list(self.states(t)), ["copy", "select_all"])

    def test_entry_has_no_undo_and_password_cannot_be_copied(self):
        e = ttk.Entry(self.root)
        self.assertNotIn("undo", self.states(e))
        p = ttk.Entry(self.root, show="•")
        p.insert(0, "секрет")
        p.selection_range(0, "end")
        s = self.states(p)
        self.assertFalse(s["cut"] or s["copy"])
        self.assertTrue(s["paste"] in (True, False))

    def test_actions_copy_cut_paste_delete_select_all(self):
        run = self.common.run_menu_action
        t = tk.Text(self.root)
        t.insert("1.0", "один два")
        run(t, "select_all")
        run(t, "copy")
        self.assertEqual(self.root.clipboard_get(), "один два")
        run(t, "cut")
        self.assertEqual(t.get("1.0", "end-1c"), "")
        run(t, "paste")
        self.assertEqual(t.get("1.0", "end-1c"), "один два")
        t.tag_remove("sel", "1.0", "end")
        t.tag_add("sel", "1.0", "1.4")
        run(t, "delete")
        self.assertEqual(t.get("1.0", "end-1c"), " два")
        e = ttk.Entry(self.root)
        e.insert(0, "строка")
        run(e, "select_all")
        run(e, "copy")
        self.assertEqual(self.root.clipboard_get(), "строка")
        run(e, "delete")
        self.assertEqual(e.get(), "")

    def test_undo_redo_in_text(self):
        run = self.common.run_menu_action
        t = tk.Text(self.root, undo=True)
        t.insert("1.0", "abc")
        t.edit_separator()
        t.insert("end", "def")
        t.edit_separator()
        run(t, "undo")
        self.assertEqual(t.get("1.0", "end-1c"), "abc")
        run(t, "redo")
        self.assertEqual(t.get("1.0", "end-1c"), "abcdef")

    def test_menu_is_built_with_enabled_and_disabled_entries(self):
        t = tk.Text(self.root)
        t.insert("1.0", "x")
        menu = tk.Menu(self.root, tearoff=False)
        self.common.build_context_menu(menu, t)
        labels = [menu.entrycget(i, "label") for i in range(menu.index("end") + 1) if menu.type(i) == "command"]
        self.assertEqual(labels, ["Отменить", "Повторить", "Вырезать", "Копировать", "Вставить", "Удалить", "Выделить всё"])
        states = {menu.entrycget(i, "label"): str(menu.entrycget(i, "state")) for i in range(menu.index("end") + 1)
                  if menu.type(i) == "command"}
        self.assertEqual(states["Копировать"], "disabled")
        self.assertEqual(states["Выделить всё"], "normal")

    def test_handlers_registered_for_all_text_classes(self):
        for cls in ("Text", "Entry", "TEntry", "TCombobox", "TSpinbox"):
            self.assertTrue(self.root.bind_class(cls, "<Button-3>"), cls)

    def test_russian_layout_hotkeys_on_windows(self):
        _popup, ctrl_key = self.root._la_context_handlers
        t = tk.Text(self.root, undo=True)
        t.insert("1.0", "текст")
        ev = lambda code, sym, w=t: SimpleNamespace(widget=w, keycode=code, keysym=sym)
        with mock.patch.object(self.common.sys, "platform", "win32"):
            self.assertEqual(ctrl_key(ev(65, "Cyrillic_ef")), "break")      # Ctrl+Ф = выделить всё
            self.assertEqual(t.tag_ranges("sel") != (), True)
            self.assertEqual(ctrl_key(ev(67, "Cyrillic_es")), "break")      # Ctrl+С = копировать
            self.assertEqual(self.root.clipboard_get(), "текст")
            self.assertEqual(ctrl_key(ev(88, "Cyrillic_che")), "break")     # Ctrl+Ч = вырезать
            self.assertEqual(t.get("1.0", "end-1c"), "")
            self.assertEqual(ctrl_key(ev(86, "Cyrillic_em")), "break")      # Ctrl+М = вставить
            self.assertEqual(t.get("1.0", "end-1c"), "текст")
            self.assertIsNone(ctrl_key(ev(67, "c")))                        # латиница: работают стандартные привязки Tk
            ro = tk.Text(self.root, state="disabled")
            self.assertEqual(ctrl_key(ev(86, "Cyrillic_em", ro)), "break")  # в поле только для чтения вставки нет
        with mock.patch.object(self.common.sys, "platform", "linux"):
            self.assertIsNone(ctrl_key(ev(86, "Cyrillic_em")))


if __name__ == "__main__":
    unittest.main()
