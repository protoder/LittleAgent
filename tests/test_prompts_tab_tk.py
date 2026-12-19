"""Вкладка «Промпты» на настоящем tkinter: после подстановки значений шаблон остаётся редактируемым.
Нужен tkinter и дисплей, иначе тесты пропускаются."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest import mock

try:
    import tkinter as tk
except ImportError:  # pragma: no cover
    tk = None

from tests.helpers import TmpCase, destroy_tk


@unittest.skipIf(tk is None, "нет tkinter")
class PromptsTabRealTkTests(TmpCase):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        d = self.tmp / "prompts" / "Раздел"
        d.mkdir(parents=True)
        (d / "П.txt").write_text("Город {{city|string|Название}}. Конец.", encoding="utf-8")
        (d / "С.txt").write_text("Столица?", encoding="utf-8")
        (d / "С.check.py").write_text("def evaluate(answers):\n    return 'ок'\n", encoding="utf-8")
        try:
            from littleagent.gui.app import App
            self.app = App()
        except tk.TclError:
            self.skipTest("нет дисплея")
        self.addCleanup(destroy_tk, self.app)
        from littleagent.gui.tab_prompts import PromptsTab
        self.pt = PromptsTab(self.app.nb, self.app.ctx)
        self.pt.tree.selection_set(next(i for i, p in self.pt.nodes.items() if p.name == "П"))
        self.pt._on_select()
        self.app.update()

    def test_template_stays_editable_after_substitution(self):
        pt = self.pt
        pt.var_widgets["city"]["text"].insert("1.0", "Париж")
        pt.build_previews()
        self.app.update()
        edit = pt.editors[None]
        self.assertEqual(str(edit.cget("state")), "normal")             # шаблон не заблокирован
        self.assertEqual(pt.previews[None].get("1.0", "end-1c"), "Город Париж. Конец.")
        self.assertEqual(str(pt.previews[None].cget("state")), "disabled")  # результат — только просмотр
        self.assertEqual(len(pt.panes[None].panes()), 2)                # шаблон и результат видны вместе
        # правка шаблона после подстановки: текст меняется, результат обновляется сам
        edit.insert("end", " Добавка.")
        self.app.update()
        self.assertEqual(pt.changed_versions(), [None])
        self.assertEqual(pt.previews[None].get("1.0", "end-1c"), "Город Париж. Конец. Добавка.")
        # серия берёт текущий текст шаблона с теми же значениями
        self.assertEqual(pt._values(), {"city": "Париж"})

    def test_substitution_does_not_ask_to_save_and_can_be_hidden(self):
        pt = self.pt
        pt.editors[None].insert("end", " Правка.")
        with mock.patch("tkinter.messagebox.askyesnocancel", side_effect=AssertionError("диалога быть не должно")):
            pt.build_previews()
        self.assertIn("Правка.", pt.previews[None].get("1.0", "end-1c"))
        self.assertEqual(pt.changed_versions(), [None])                 # шаблон не сохранялся
        pt.hide_previews()
        self.assertEqual(len(pt.panes[None].panes()), 1)
        self.assertFalse(pt.preview_mode)

    def select(self, name):
        self.pt.tree.selection_set(next(i for i, p in self.pt.nodes.items() if p.name == name))
        self.pt._on_select()
        self.app.update()

    def test_evaluation_field_only_with_check_script(self):
        pt = self.pt
        # у «П» скрипта нет: поля оценки нет, вместо него подсказка о такой возможности
        self.assertEqual(pt.eval_box.winfo_manager(), "")
        self.assertEqual(pt.eval_info.winfo_manager(), "pack")
        self.assertIn(".check.py", str(pt.eval_info_label.cget("text")))
        self.select("С")  # у «С» скрипт есть: поле оценки показано, подсказки нет
        self.assertEqual(pt.eval_box.winfo_manager(), "pack")
        self.assertEqual(pt.eval_info.winfo_manager(), "")
        self.select("П")
        self.assertEqual(pt.eval_box.winfo_manager(), "")
        self.assertEqual(pt.eval_info.winfo_manager(), "pack")


class FakeDialog:
    """Вместо модальных окон: show() сразу «нажимает ОК» с заранее заданными значениями, как это делает пользователь."""
    answer = None  # (имя,) для NameDialog, (имя, папка) для NewItemDialog; None — «Отмена»
    last = None

    def __init__(self, parent, title, *args, **kw):
        FakeDialog.last = SimpleNamespace(title=title, args=args, kw=kw)
        self.kw = kw

    def show(self):
        return None if FakeDialog.answer is None else self.kw["action"](*FakeDialog.answer)


@unittest.skipIf(tk is None, "нет tkinter")
class CatalogManagementTkTests(TmpCase):
    """Кнопки с картинками и выпадающее меню: создание, переименование и удаление разделов, тем и промптов."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        self.root = self.tmp / "prompts"
        self.theme = self.root / "Раздел" / "Тема"
        self.theme.mkdir(parents=True)
        (self.theme / "Т.txt").write_text("текст {{x}}", encoding="utf-8")
        (self.theme / "Т.2.txt").write_text("вторая", encoding="utf-8")
        (self.theme / "Т.check.py").write_text("def evaluate(a): return 'ок'", encoding="utf-8")
        (self.theme / "Другой.txt").write_text("другой", encoding="utf-8")
        (self.root / "Раздел" / "Прямо в разделе.txt").write_text("прямо", encoding="utf-8")
        try:
            from littleagent.gui.app import App
            self.app = App()
        except tk.TclError:
            self.skipTest("нет дисплея")
        self.addCleanup(destroy_tk, self.app)
        self.pt = self.app.prompts_tab
        self.dialogs = [mock.patch("littleagent.gui.tab_prompts.NameDialog", FakeDialog),
                        mock.patch("littleagent.gui.tab_prompts.NewItemDialog", FakeDialog)]
        for d in self.dialogs:
            d.start()
            self.addCleanup(d.stop)
        FakeDialog.answer = FakeDialog.last = None
        self.yes = mock.patch("tkinter.messagebox.askyesno", return_value=True)
        self.ask = self.yes.start()
        self.addCleanup(self.yes.stop)
        for name in ("showinfo", "showerror", "showwarning"):
            m = mock.patch(f"tkinter.messagebox.{name}")
            setattr(self, name, m.start())
            self.addCleanup(m.stop)
        self.app.update()

    # --- помощники
    def sel_prompt(self, name, folder=None):
        iid = next(i for i, p in self.pt.nodes.items() if p.name == name and (folder is None or p.folder == folder))
        self.pt.tree.selection_set(iid)
        self.pt._on_select()
        self.app.update()

    def sel_folder(self, name):
        iid = next(i for i, f in self.pt.folder_nodes.items() if f.name == name)
        self.pt.tree.selection_set(iid)
        self.pt._on_select()
        self.app.update()

    def clear_sel(self):
        self.pt.tree.selection_set(())
        self.pt._on_select()

    def enabled(self):
        return {k: not b.instate(["disabled"]) for k, b in self.pt.buttons.items()}

    def tree_names(self):
        return sorted([f.name for f in self.pt.folder_nodes.values()] + [p.name for p in self.pt.nodes.values()])

    # --- кнопки и меню
    def test_buttons_are_images_with_grey_variant_and_follow_selection(self):
        pt = self.pt
        for key, btn in pt.buttons.items():
            self.assertEqual(len(btn.cget("image")), 3, key)             # (обычная, "disabled", серая)
            self.assertEqual(str(btn.cget("text")), "", key)             # только картинка
        self.clear_sel()
        self.assertEqual(self.enabled(), {"new_folder": True, "new_prompt": True, "rename": False, "delete": False})
        self.sel_prompt("Другой")
        self.assertEqual(self.enabled(), {"new_folder": True, "new_prompt": True, "rename": True, "delete": True})
        self.sel_folder("Тема")
        self.assertTrue(self.enabled()["rename"] and self.enabled()["delete"])
        self.assertEqual(pt.title_label.cget("text"), "Тема «Тема»: 2 промпта")   # Т (две версии) и Другой

    def test_menu_has_same_actions_as_buttons_with_same_states(self):
        pt = self.pt
        for selector in (self.clear_sel, lambda: self.sel_prompt("Другой"), lambda: self.sel_folder("Раздел")):
            selector()
            pt._fill_menu(pt.menu)
            entries = {pt.menu.entrycget(i, "label"): pt.menu.entrycget(i, "state")
                       for i in range(pt.menu.index("end") + 1) if pt.menu.type(i) == "command"}
            self.assertEqual(list(entries), ["Новая папка…", "Новый промпт…", "Переименовать…", "Удалить…",
                                             "Открыть папку удалённых", "Обновить каталог"])
            by_label = {"new_folder": "Новая папка…", "new_prompt": "Новый промпт…", "rename": "Переименовать…", "delete": "Удалить…"}
            for key, on in self.enabled().items():
                self.assertEqual(entries[by_label[key]], "normal" if on else "disabled", key)

    def test_menu_button_and_right_click_open_the_same_menu(self):
        pt = self.pt
        with mock.patch.object(tk.Menu, "tk_popup") as popup:
            pt._post_menu_below_button()
            self.assertEqual(popup.call_count, 1)
            iid = next(i for i, p in pt.nodes.items() if p.name == "Другой")
            with mock.patch.object(pt.tree, "identify_row", return_value=iid):   # строка под курсором
                pt._on_tree_right_click(SimpleNamespace(x=5, y=5, x_root=10, y_root=10))
            self.assertEqual(popup.call_count, 2)
        self.assertEqual(pt.current.name, "Другой")                       # правая кнопка выделила элемент

    def test_tree_pane_is_never_collapsed(self):
        self.app.geometry("1150x780+0+0")
        self.app.nb.select(self.pt)
        self.app.update()
        self.app.update()
        pw = next(w for w in self.pt.winfo_children() if w.winfo_class() == "TPanedwindow")
        self.assertGreaterEqual(self.pt.tree.winfo_width(), 200)
        self.assertGreaterEqual(pw.sashpos(0), 250)

    def test_f2_and_delete_keys_are_bound(self):
        self.assertTrue(self.pt.tree.bind("<F2>"))
        self.assertTrue(self.pt.tree.bind("<Delete>"))

    # --- создание
    def test_new_section_theme_and_prompt(self):
        pt = self.pt
        self.clear_sel()
        FakeDialog.answer = ("Новый раздел", self.root)
        pt.new_folder()
        self.assertTrue((self.root / "Новый раздел").is_dir())
        self.assertIn("Новый раздел", self.tree_names())                  # пустая папка видна в дереве
        self.assertEqual(pt.title_label.cget("text"), "Раздел «Новый раздел»: 0 промптов")
        self.assertEqual(FakeDialog.last.args[3], self.root)              # ничего не было выделено: по умолчанию — раздел верхнего уровня
        # тема в выделенном разделе: место по умолчанию — этот раздел
        FakeDialog.answer = ("Новая тема", self.root / "Новый раздел")
        pt.new_folder()
        self.assertEqual(FakeDialog.last.args[3], self.root / "Новый раздел")
        self.assertTrue((self.root / "Новый раздел" / "Новая тема").is_dir())
        # промпт в выделенной теме
        FakeDialog.answer = ("Мой промпт", self.root / "Новый раздел" / "Новая тема")
        pt.new_prompt()
        self.assertEqual(FakeDialog.last.args[3], self.root / "Новый раздел" / "Новая тема")
        self.assertTrue((self.root / "Новый раздел" / "Новая тема" / "Мой промпт.txt").is_file())
        self.assertEqual(pt.current.name, "Мой промпт")                   # сразу открыт для ввода текста
        self.assertEqual(pt.title_label.cget("text"), "Мой промпт")
        self.assertEqual(pt.editors[None].get("1.0", "end-1c"), "")
        pt.editors[None].insert("1.0", "Привет")
        self.assertEqual(pt.changed_versions(), [None])                   # «Сохранить» доступно как у любого промпта
        pt._write()
        self.assertEqual((self.root / "Новый раздел" / "Новая тема" / "Мой промпт.txt").read_text(encoding="utf-8"), "Привет")

    def test_dialog_locations_levels(self):
        pt = self.pt
        deep = self.theme / "Глубже"
        deep.mkdir()
        (deep / "Х.txt").write_text("х", encoding="utf-8")
        pt.reload()
        self.clear_sel()
        pt.new_folder()
        labels = [l for l, _p in FakeDialog.last.args[2]]
        self.assertEqual(labels, ["Каталог — новый раздел", "Раздел «Раздел» — новая тема"])
        pt.new_prompt()
        labels = [l for l, _p in FakeDialog.last.args[2]]
        self.assertEqual(labels, ["Раздел", "Раздел / Тема"])             # третий уровень в список не попадает
        self.sel_folder("Глубже")
        self.assertFalse(self.enabled()["rename"] or self.enabled()["delete"])   # папки третьего уровня не правятся

    def test_new_prompt_without_folders_explains_what_to_do(self):
        import shutil
        shutil.rmtree(self.root)
        self.root.mkdir()
        self.pt.reload()
        self.assertFalse(self.enabled()["new_prompt"])
        self.pt.new_prompt()
        self.assertEqual(self.showinfo.call_count, 1)
        self.assertIn("Новая папка", self.showinfo.call_args[0][1])

    def test_cancel_in_dialog_changes_nothing(self):
        before = self.tree_names()
        FakeDialog.answer = None
        self.pt.new_folder()
        self.pt.new_prompt()
        self.sel_prompt("Другой")
        self.pt.rename()
        self.assertEqual(self.tree_names(), before)

    def test_duplicate_name_is_rejected_by_the_action_given_to_the_dialog(self):
        from littleagent.errors import AgentError
        FakeDialog.answer = ("Другой", self.theme)                        # такой промпт уже есть
        with self.assertRaises(AgentError):                               # настоящий диалог ловит это и показывает окно, оставаясь открытым
            self.pt.new_prompt()

    # --- настоящие диалоги
    def test_real_name_dialog_stays_open_on_error_and_returns_result(self):
        from littleagent.errors import AgentError
        from littleagent.gui.dialogs import NameDialog
        calls = []

        def action(name):
            calls.append(name)
            if len(calls) == 1:
                raise AgentError("Такое имя занято.")
            return name.strip().upper()

        dlg = NameDialog(self.app, "Переименовать", "Новое имя:", "старое", action=action, ok_text="Переименовать")
        self.app.update()
        self.assertEqual(dlg.var.get(), "старое")
        dlg.var.set("первое")
        dlg.ok()
        self.assertTrue(dlg.winfo_exists())                               # окно не закрылось
        self.assertEqual(self.showerror.call_args[0][1], "Такое имя занято.")
        dlg.var.set(" второе ")
        dlg.ok()
        self.assertEqual(dlg.result, "ВТОРОЕ")
        self.assertEqual(calls, ["первое", " второе "])

    def test_real_new_item_dialog_default_location_and_result(self):
        from littleagent.gui.dialogs import NewItemDialog
        locs = [("A", self.root), ("B", self.root / "Раздел"), ("C", self.theme)]
        dlg = NewItemDialog(self.app, "Новый промпт", "Имя:", "Куда:", locs, default=self.theme,
                            action=lambda name, where: (name, where))
        self.app.update()
        self.assertEqual(dlg.combo.current(), 2)
        dlg.var.set("имя")
        dlg.combo.current(1)
        dlg.ok()
        self.assertEqual(dlg.result, ("имя", self.root / "Раздел"))

    # --- переименование
    def test_rename_prompt_renames_all_versions_and_keeps_it_open(self):
        pt = self.pt
        self.sel_prompt("Т")
        FakeDialog.answer = ("Новое имя",)
        pt.rename()
        self.assertEqual(FakeDialog.last.args[1], "Т")                    # в поле ввода стоит прежнее имя
        self.assertEqual(sorted(f.name for f in self.theme.iterdir()),
                         ["Другой.txt", "Новое имя.2.txt", "Новое имя.check.py", "Новое имя.txt"])
        self.assertEqual(pt.current.name, "Новое имя")
        self.assertEqual(pt.current.version_keys(), [None, 2])
        self.assertTrue(pt.current.check_script.name.startswith("Новое имя"))
        self.assertIn("(есть скрипт оценки)", pt.title_label.cget("text"))

    def test_rename_prompt_with_unsaved_edits_asks_to_save_first(self):
        pt = self.pt
        self.sel_prompt("Другой")
        pt.editors[None].insert("end", " ПРАВКА")
        FakeDialog.answer = ("Новое",)
        self.ask.return_value = False                                      # «Сохранять не буду» — переименование отменяется
        pt.rename()
        self.assertTrue((self.theme / "Другой.txt").is_file())
        self.assertEqual(pt.changed_versions(), [None])                    # правка не потеряна
        self.ask.return_value = True
        pt.rename()
        self.assertFalse((self.theme / "Другой.txt").exists())
        self.assertEqual((self.theme / "Новое.txt").read_text(encoding="utf-8"), "другой ПРАВКА")
        self.assertEqual(pt.editors[None].get("1.0", "end-1c"), "другой ПРАВКА")
        self.assertEqual(pt.changed_versions(), [])

    def test_rename_theme_and_section(self):
        pt = self.pt
        self.sel_folder("Тема")
        FakeDialog.answer = ("Тема 2",)
        pt.rename()
        self.assertTrue((self.root / "Раздел" / "Тема 2" / "Т.txt").is_file())
        self.assertIn("Тема 2", self.tree_names())
        self.assertNotIn("Тема", self.tree_names())
        self.assertEqual(pt.title_label.cget("text"), "Тема «Тема 2»: 2 промпта")
        self.sel_folder("Раздел")
        FakeDialog.answer = ("Раздел X",)
        pt.rename()
        self.assertTrue((self.root / "Раздел X" / "Тема 2" / "Другой.txt").is_file())
        self.assertEqual(pt.title_label.cget("text"), "Раздел «Раздел X»: 3 промпта")

    def test_rename_collision_is_reported_and_nothing_changes(self):
        from littleagent.errors import AgentError
        self.sel_prompt("Другой")
        FakeDialog.answer = ("т",)                                         # «Т» уже существует (регистр не важен)
        with self.assertRaises(AgentError):
            self.pt.rename()
        self.assertTrue((self.theme / "Другой.txt").is_file())

    # --- удаление
    def test_delete_prompt_copies_to_deleted_folder(self):
        pt = self.pt
        self.sel_prompt("Т")
        pt.delete()
        text = self.ask.call_args[0][1]
        self.assertIn("Т.txt, Т.2.txt, Т.check.py", text)
        self.assertIn(str(self.tmp / "deleted_prompts"), text)            # пользователь видит, куда уйдёт копия
        self.assertEqual(sorted(f.name for f in self.theme.iterdir()), ["Другой.txt"])
        copies = [c for c in (self.tmp / "deleted_prompts").rglob("Т*") if c.is_file()]
        self.assertEqual(sorted(c.name for c in copies), ["Т.2.txt", "Т.check.py", "Т.txt"])
        self.assertEqual(next(c for c in copies if c.name == "Т.2.txt").read_text(encoding="utf-8"), "вторая")
        self.assertIsNone(pt.current)                                      # редактор очищен
        self.assertEqual(pt.title_label.cget("text"), "Тема «Тема»: 1 промпт")   # выделена тема, где он лежал
        self.assertIn("Копия сохранена", self.pt.ctx.status_var.get())

    def test_delete_declined_deletes_nothing(self):
        self.sel_prompt("Другой")
        self.ask.return_value = False
        self.pt.delete()
        self.assertTrue((self.theme / "Другой.txt").is_file())
        self.assertFalse((self.tmp / "deleted_prompts").exists())

    def test_delete_section_with_everything_inside(self):
        pt = self.pt
        self.sel_folder("Раздел")
        pt.delete()
        text = self.ask.call_args[0][1]
        self.assertIn("3 промпта", text)
        self.assertIn("файлов: 5", text)
        self.assertFalse((self.root / "Раздел").exists())
        self.assertEqual(self.tree_names(), [])
        copy = next((self.tmp / "deleted_prompts").rglob("Т.2.txt"))
        self.assertEqual(copy.read_text(encoding="utf-8"), "вторая")
        self.assertEqual(copy.parent.parts[-2:], ("Раздел", "Тема"))      # структура сохранена

    def test_delete_warns_about_unsaved_edits_of_open_prompt(self):
        pt = self.pt
        self.sel_prompt("Другой")
        pt.editors[None].insert("end", " ПРАВКА")
        pt.delete()
        self.assertIn("Несохранённые правки", self.ask.call_args[0][1])
        self.assertIsNone(pt.current)
        copy = next((self.tmp / "deleted_prompts").rglob("Другой.txt"))
        self.assertEqual(copy.read_text(encoding="utf-8"), "другой")      # копия — то, что было на диске

    def test_creating_folder_keeps_open_prompt_and_its_edits(self):
        pt = self.pt
        self.sel_prompt("Другой")
        pt.editors[None].insert("end", " ПРАВКА")
        FakeDialog.answer = ("Раздел 2", self.root)
        with mock.patch("tkinter.messagebox.askyesnocancel", return_value=None):   # «Отмена»: остаться на промпте
            pt.new_folder()
        self.assertEqual(pt.current.name, "Другой")
        self.assertEqual(pt.editors[None].get("1.0", "end-1c"), "другой ПРАВКА")
        self.assertIn("Раздел 2", self.tree_names())                      # папка создана, правка цела
        self.assertIs(pt.nodes[pt.tree.selection()[0]], pt.current)       # выделение вернулось на открытый промпт

    # --- удалённые, подсказки
    def test_open_deleted_folder(self):
        pt = self.pt
        pt.open_deleted()
        self.assertEqual(self.showinfo.call_count, 1)                     # ничего не удалялось: объяснение
        (self.tmp / "deleted_prompts").mkdir()
        with mock.patch("littleagent.gui.tab_prompts.open_in_explorer") as opener:
            pt.open_deleted()
        opener.assert_called_once_with(self.tmp / "deleted_prompts")

    def test_tooltips_appear_and_disappear(self):
        btn = self.pt.buttons["delete"]
        from littleagent.gui.common import Tooltip
        tip = Tooltip(btn, "Удалить", delay=1)
        tip._show()
        self.app.update()
        self.assertIsNotNone(tip._tip)
        tip.hide()
        self.assertIsNone(tip._tip)

    def test_reload_button_still_works_and_keeps_selection(self):
        self.sel_prompt("Другой")
        (self.theme / "Подброшенный.txt").write_text("снаружи", encoding="utf-8")
        self.pt.reload()
        self.assertIn("Подброшенный", self.tree_names())
        self.assertEqual(self.pt.current.name, "Другой")


@unittest.skipIf(tk is None, "нет tkinter")
class PracticumPromptTabsTkTests(TmpCase):
    """Практикум: закладка на каждый промпт задания, правка, возврат исходного текста, отчёт с полем «Мой вывод»."""

    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        try:
            from littleagent.gui.app import App
            self.app = App()
        except tk.TclError:
            self.skipTest("нет дисплея")
        self.addCleanup(destroy_tk, self.app)
        self.pt = self.app.practicum_tab
        for name in ("showinfo", "showerror", "showwarning"):
            m = mock.patch(f"tkinter.messagebox.{name}")
            m.start()
            self.addCleanup(m.stop)

    def select(self, task_id):
        self.pt.tree.selection_set(task_id)
        self.pt._on_select()
        self.app.update()

    def tab_titles(self):
        nb = self.pt.prompt_nb
        return [nb.tab(i, "text") for i in range(nb.index("end"))]

    def test_one_tab_per_prompt_with_the_course_text(self):
        self.select("2.2.1")
        self.assertEqual(self.tab_titles(), ["1. Промпт 1 (разворот слова)", "2. Промпт 2 (число букв «о»)"])
        t1 = self.pt.prompt_ui["s1/p1/prompt"]["text"].get("1.0", "end-1c")
        self.assertIn("электроэнцефалография", t1)
        self.assertIn("задом наперёд", t1)
        self.select("6.3.1")
        self.assertEqual(len(self.tab_titles()), 7)

    def test_system_prompt_and_vibe_task_get_fields(self):
        self.select("9.2.1")
        self.assertIn("s2/gen/system", self.pt.prompt_ui)
        self.select("8.4.5")
        self.assertEqual(self.tab_titles(), ["Задача для модели"])
        self.assertIn("vibe/task_text", self.pt.prompt_ui)

    def test_editing_is_marked_saved_used_and_resettable(self):
        pt = self.pt
        self.select("2.2.1")
        w = pt.prompt_ui["s1/p2/prompt"]["text"]
        orig = w.get("1.0", "end-1c")
        w.insert("end", " Ответь одной цифрой.")
        pt._prompt_typed("s1/p2/prompt")
        self.assertEqual(self.tab_titles()[1], "2. Промпт 2 (число букв «о») ✎")        # пометка сразу, до сохранения
        pt._commit_prompts()
        self.assertEqual(pt.task["stages"][0]["arms"][1]["prompt"], orig + " Ответь одной цифрой.")   # его увидит движок
        saved = json.loads((self.tmp / "data" / "practicum" / "prompt_edits.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"2.2.1": {"s1/p2/prompt": orig + " Ответь одной цифрой."}})
        self.select("3.1.1")                                                             # смена задания не теряет правку
        self.select("2.2.1")
        self.assertEqual(pt.prompt_ui["s1/p2/prompt"]["text"].get("1.0", "end-1c"), orig + " Ответь одной цифрой.")
        self.assertTrue(self.tab_titles()[1].endswith("✎"))
        pt._prompt_reset(["s1/p2/prompt"])
        self.assertEqual(pt.prompt_ui["s1/p2/prompt"]["text"].get("1.0", "end-1c"), orig)
        self.assertEqual(self.tab_titles()[1], "2. Промпт 2 (число букв «о»)")
        self.assertEqual(json.loads((self.tmp / "data" / "practicum" / "prompt_edits.json").read_text(encoding="utf-8")), {})

    def test_empty_prompt_is_refused_before_running(self):
        from littleagent.errors import AgentError
        pt = self.pt
        self.select("2.2.1")
        pt.prompt_ui["s1/p1/prompt"]["text"].delete("1.0", "end")
        pt._commit_prompts()
        with self.assertRaises(AgentError):
            pt._check_prompts_not_empty()
        pt._prompt_reset(["s1/p1/prompt"])
        pt._check_prompts_not_empty()

    def test_report_has_question_results_and_manual_conclusion_that_persists(self):
        from littleagent.practicum import engine, report
        pt = self.pt
        self.select("2.2.1")
        self.assertIn("Опишите, правильно ли модель справилась", pt.question_label.cget("text"))
        self.assertEqual(str(pt.conclusion_text.cget("state")), "disabled")            # пока нет результатов — писать некуда
        run = engine.TaskRun("2.2.1", "тест", "2026-12-13T10:00:00")
        run_dir = pt._new_dir()
        pt.run, pt.run_dir = run, run_dir
        report.save_run(pt.task, run, run_dir)
        pt._refresh_report()
        self.assertEqual(str(pt.conclusion_text.cget("state")), "normal")
        pt.conclusion_text.insert("1.0", "Модель не справилась.")
        pt.save_manual(quiet=True)
        self.assertEqual(pt.conclusion_text.get("1.0", "end-1c"), "Модель не справилась.")   # обновление отчёта не затирает вывод
        self.assertTrue((run_dir / "report.txt").read_text(encoding="utf-8").rstrip().endswith("Мой вывод:\nМодель не справилась."))
        self.assertTrue(pt._full_report().rstrip().endswith("Мой вывод:\nМодель не справилась."))
        self.assertNotIn("Мой вывод", pt.report_text.get("1.0", "end"))               # в авто-части поля вывода нет


@unittest.skipIf(tk is None, "нет tkinter")
class WebAccessTkTests(TmpCase):
    """Доступ к интернету: вкладка «Запрос», задания Практикума и окно «Правила и настройки…» (поиск подменён, сети нет)."""

    def setUp(self):
        super().setUp()
        import time
        self.time = time
        p = mock.patch.dict(os.environ, {"LITTLEAGENT_HOME": str(self.tmp)})
        p.start()
        self.addCleanup(p.stop)
        from littleagent.models.base import BaseModel, ChatResult
        from littleagent.secrets import MemoryBackend
        from littleagent.services import Services
        from tests.test_web import FakeTools
        seen = self.seen = []

        class Scripted(BaseModel):
            provider_id, title, known_models, default_model = "fake", "Подделка", ["f1"], "f1"

            def chat(self, system, user, temperature, max_tokens):
                seen.append((system, user))
                if "Результаты ваших обращений" in user:
                    return ChatResult("900", 5)
                return ChatResult("<search>вес быка</search>", 5)

        self.svc = Services(MemoryBackend())
        self.svc.registry["fake"] = Scripted
        self.svc.set_key("fake", "K-123456")
        self.svc.settings.set("provider", "fake")
        self.tools = FakeTools()
        mk = mock.patch.object(Services, "make_web_tools", lambda _self, cancel=None: self.tools)
        mk.start()
        self.addCleanup(mk.stop)
        try:
            from littleagent.gui.app import App
            self.app = App(self.svc)
        except tk.TclError:
            self.skipTest("нет дисплея")
        self.addCleanup(destroy_tk, self.app)
        for name in ("showinfo", "showerror", "showwarning"):
            m = mock.patch(f"tkinter.messagebox.{name}")
            m.start()
            self.addCleanup(m.stop)

    def pump(self, cond, timeout=10):
        end = self.time.time() + timeout
        while self.time.time() < end:
            self.app.update()
            self.app.ui._poll()
            if cond():
                return True
            self.time.sleep(0.02)
        return False

    def request_tab(self):
        t = self.app.request_tab
        t.provider_var.set("Подделка")
        t.title_to_id["Подделка"] = "fake"
        t.model_var.set("f1")
        return t

    # --- вкладка «Запрос»
    def test_request_without_web_is_plain_and_log_box_is_hidden(self):
        t = self.request_tab()
        self.assertFalse(t.web_var.get())
        self.assertFalse(t.weblog_label.winfo_ismapped())
        t.user.insert("1.0", "Привет")
        t.send()
        self.assertTrue(self.pump(lambda: "<search>" in t.answer.get("1.0", "end")))   # без режима «<search>» — просто текст ответа модели
        self.assertEqual(self.tools.calls, [])

    def test_request_with_web_searches_and_shows_log_and_rules(self):
        t = self.request_tab()
        t.web_var.set(True)
        t._web_toggled()
        self.assertTrue(self.svc.settings.get("web_on"))                                # галочка запоминается
        self.app.update()
        self.assertTrue(t.weblog_label.winfo_ismapped())
        t.system.insert("1.0", "Отвечай по-русски.")
        t.user.insert("1.0", "Вес быка? Верни только число.")
        t.send()
        self.assertTrue(self.pump(lambda: t.answer.get("1.0", "end").strip() == "900"))
        self.assertEqual(self.tools.calls, [("search", "вес быка")])
        self.assertIn("Поиск «вес быка» (DuckDuckGo): найдено 1", t.weblog.get("1.0", "end"))
        self.assertIn("Токенов: 10", t.info.cget("text"))                                # токены обоих шагов
        system = self.seen[0][0]
        self.assertTrue(system.startswith("Отвечай по-русски."))                         # своя инструкция сохранена
        self.assertIn("<search>", system)                                                # правила режима добавлены
        self.assertIn("не более 4 раз", system)

    def test_edited_rules_reach_the_model(self):
        self.svc.settings.set("web_system_prompt", "МОИ ПРАВИЛА: ищи через <search>…</search>, раз {max_steps}.")
        t = self.request_tab()
        t.web_var.set(True)
        t._web_toggled()
        t.user.insert("1.0", "q")
        t.send()
        self.assertTrue(self.pump(lambda: t.answer.get("1.0", "end").strip() == "900"))
        self.assertIn("МОИ ПРАВИЛА: ищи через <search>…</search>, раз 4.", self.seen[0][0])
        self.assertNotIn("программа-посредник", self.seen[0][0])

    # --- окно правил
    def test_rules_dialog_shows_default_saves_edits_and_resets(self):
        from littleagent import webagent
        from littleagent.gui.dialogs import WebDialog
        dlg = WebDialog(self.app, self.app.ctx)
        self.assertEqual(dlg.text.get("1.0", "end-1c"), webagent.DEFAULT_SYSTEM_PROMPT)
        dlg.text.insert("end", "\n7. Пиши кратко.")
        dlg.steps.set(2)
        dlg.ok()
        self.assertTrue(self.svc.settings.get("web_system_prompt").endswith("7. Пиши кратко."))
        self.assertEqual(self.svc.settings.get("web_max_steps"), 2)
        dlg2 = WebDialog(self.app, self.app.ctx)
        self.assertTrue(dlg2.text.get("1.0", "end-1c").endswith("7. Пиши кратко."))     # правки видны при следующем открытии
        dlg2.text.delete("1.0", "end")
        dlg2.text.insert("1.0", webagent.DEFAULT_SYSTEM_PROMPT)                         # равен исходному — настройка очищается
        dlg2.ok()
        self.assertEqual(self.svc.settings.get("web_system_prompt"), "")
        dlg3 = WebDialog(self.app, self.app.ctx)
        dlg3.text.delete("1.0", "end")
        dlg3.ok()                                                                        # пустой промпт не принимается
        self.assertTrue(dlg3.winfo_exists())
        dlg3.text.insert("1.0", "x")
        dlg3.steps.set(3)
        dlg3.cancel()

    def test_rules_dialog_search_check_reports_result(self):
        from littleagent.gui.dialogs import WebDialog
        dlg = WebDialog(self.app, self.app.ctx)
        dlg.check()
        self.assertTrue(self.pump(lambda: "Работает" in dlg.check_label.cget("text")))
        self.assertIn("DuckDuckGo", dlg.check_label.cget("text"))
        dlg.destroy()

    # --- задания Практикума
    def practicum(self, task_id):
        pt = self.app.practicum_tab
        pt.tree.selection_set(task_id)
        pt._on_select()
        self.app.update()
        return pt

    def all_text(self, widget):
        out = [str(widget.cget("text"))] if "text" in widget.keys() else []
        for c in widget.winfo_children():
            out += self.all_text(c)
        return out

    def test_only_marked_tasks_offer_the_checkbox_and_tabs_get_a_globe(self):
        pt = self.practicum("2.2.1")
        self.assertFalse(any("доступ к интернету" in x.lower() for x in self.all_text(pt.task_body)))
        pt = self.practicum("7.2.1")
        self.assertTrue(any("доступ к интернету" in x.lower() for x in self.all_text(pt.task_body)))
        self.assertFalse(pt.web_var.get())                                              # выключено по умолчанию, как требует курс
        pt = self.practicum("3.1.1")
        nb = pt.prompt_nb
        titles = [nb.tab(i, "text") for i in range(nb.index("end"))]
        self.assertEqual(["🌐" in x for x in titles], [False, False, True, True])   # поиск только у двух добавленных проверок
        self.assertTrue(pt.web_var.get())                                            # и для них он включён сразу

    def test_task_runs_without_web_by_default_and_with_web_when_ticked(self):
        pt = self.practicum("7.2.1")
        pt.runs_var.set("2")
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running))
        self.assertEqual(self.tools.calls, [])
        self.assertTrue(all("<search>" in a.text and a.web == "" for a in pt.run.answers))
        self.assertNotIn("web", pt.run.settings)
        pt.web_var.set(True)
        pt.run = None
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running))
        self.assertEqual({a.text for a in pt.run.answers}, {"900"})
        self.assertTrue(all("Поиск «вес быка»" in a.web for a in pt.run.answers))
        self.assertTrue(pt.run.settings["web"])
        self.assertEqual([c.value for a in pt.run.answers for c in a.checks], [900, 900])   # ответ из интернета прошёл разбор числа
        pt.res_tree.selection_set(pt.res_tree.get_children()[0])
        pt._show_answer()
        self.assertIn("--- интернет ---", pt.answer_view.get("1.0", "end"))
        self.assertIn("доступ к интернету включён", __import__("littleagent.practicum.report", fromlist=["x"]).render_results(pt.task, pt.run))

    def test_web_is_used_only_by_marked_prompts_of_a_task(self):
        pt = self.practicum("3.1.1")
        pt.web_var.set(True)
        pt.runs_var.set("1")
        pt.execute()
        self.assertTrue(self.pump(lambda: pt.run is not None and not pt.bar.running))
        by_arm = {a.arm: a for a in pt.run.answers}
        self.assertEqual(by_arm["p1"].web, "")                                           # порождающий промпт — без интернета
        self.assertEqual(by_arm["p2"].web, "")                                           # проверка из памяти, как в уроке
        self.assertIn("Поиск", by_arm["p3"].web)                                         # добавленная проверка — с интернетом


if __name__ == "__main__":
    unittest.main()
