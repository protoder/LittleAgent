"""Вкладка «Промпты»: каталог, переменные, версии, серии запусков, оценка, сохранение."""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import paths, prompts, series
from ..errors import AgentError
from . import icons
from . import markdown
from .common import markdown_switch, AppContext, SashGuard, Tooltip, get_text, make_text, open_in_explorer, path_row, set_text
from .dialogs import NameDialog, NewItemDialog
from .tasks import TaskBar


EVAL_HINT = ("Скрипт оценки: у этого промпта его нет. Это необязательная возможность — программа сама проверяет ответы серии. "
             "Положите рядом с промптом файл «Название.check.py» с функцией evaluate(answers): после серии она получит все ответы "
             "(с номерами версий и запусков) и вернёт текст оценки — например, число верных ответов, соблюдение лимита слов, "
             "валидность JSON или сравнение версий. Результат появится здесь. Пример — prompts/Примеры/Города/Столица.check.py, "
             "формат описан в README.")

LEVEL_NAMES = {1: "Раздел", 2: "Тема"}


def _plural(n: int, one: str, few: str, many: str) -> str:
    """1 промпт, 2 промпта, 5 промптов."""
    n10, n100 = n % 10, n % 100
    word = one if n10 == 1 and n100 != 11 else few if 2 <= n10 <= 4 and not 12 <= n100 <= 14 else many
    return f"{n} {word}"


def _same(a, b) -> bool:
    return Path(a) == Path(b) or os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class PromptsTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=6)
        self.ctx = ctx
        self.nodes: dict[str, prompts.Prompt] = {}
        self.folder_nodes: dict[str, Path] = {}             # папки дерева (раздел и тема) по номерам узлов
        self.selected_folder: Path | None = None            # выбрана папка, а не промпт
        self.current: prompts.Prompt | None = None
        self.version_vars: dict[int | None, tk.BooleanVar] = {}
        self.var_widgets: dict[str, dict] = {}
        self.editors: dict[int | None, tk.Text] = {}        # шаблоны, доступны для правки
        self.previews: dict[int | None, tk.Text] = {}       # результат подстановки, только просмотр
        self.saved: dict[int | None, str] = {}              # текст шаблона, как он лежит на диске
        self.pages: dict[int | None, tuple] = {}
        self.panes: dict[int | None, ttk.PanedWindow] = {}  # шаблон сверху, подставленный текст снизу
        self.last_values: dict[str, str] = {}               # значения, с которыми сделана последняя подстановка
        self.preview_mode = False
        self.results: dict[str, series.RunResult] = {}
        self.all_results: list[series.RunResult] = []
        self.evaluation: str | None = None

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left = ttk.Frame(pw)
        pw.add(left, weight=1)
        self.sash = SashGuard(pw)
        head = ttk.Frame(left)
        head.pack(fill="x")
        ttk.Label(head, text="Каталог промптов").pack(side="left")
        self.menu_btn = ttk.Button(head, text="Каталог ▾", command=self._post_menu_below_button)
        self.menu_btn.pack(side="right")
        self._build_toolbar(left)
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Button-3>", self._on_tree_right_click)
        self.tree.bind("<F2>", lambda _e: self.rename())
        self.tree.bind("<Delete>", lambda _e: self.delete())
        self.menu = tk.Menu(self, tearoff=False)

        right = ttk.Frame(pw)
        pw.add(right, weight=3)
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True)
        self.page_prep = ttk.Frame(self.nb, padding=6)
        self.page_res = ttk.Frame(self.nb, padding=6)
        self.nb.add(self.page_prep, text="Подготовка")
        self.nb.add(self.page_res, text="Серия и результаты")
        self._build_prep()
        self._build_results()
        self.reload()

    # ------------------------------------------------------------ подготовка
    def _build_prep(self) -> None:
        p = self.page_prep
        self.title_label = ttk.Label(p, text="Выберите промпт в дереве слева", font=("Segoe UI", 11, "bold"))
        self.title_label.pack(anchor="w")
        self.versions_box = ttk.Frame(p)  # показывается, только если у промпта есть версии
        ttk.Label(self.versions_box, text="Версии для запуска:").pack(anchor="w", pady=(6, 0))
        self.versions_frame = ttk.Frame(self.versions_box)
        self.versions_frame.pack(fill="x")
        self.vars_anchor = ttk.Frame(p)  # место для блоков версий и переменных
        self.vars_anchor.pack(fill="x")
        self.vars_box = ttk.Frame(p)  # показывается, только если есть переменные
        ttk.Label(self.vars_box, text="Переменные:").pack(anchor="w", pady=(6, 0))
        self.vars_frame = ttk.Frame(self.vars_box)
        self.vars_frame.pack(fill="x")
        self.subst_row = ttk.Frame(p)  # кнопки подстановки: только если есть переменные
        self.subst_btn = ttk.Button(self.subst_row, text="Подставить значения и показать текст", command=self.build_previews)
        self.subst_btn.pack(side="left")
        self.back_btn = ttk.Button(self.subst_row, text="Скрыть подставленный текст", command=self.hide_previews)
        self.head_row = ttk.Frame(p)
        self.head_row.pack(fill="x", pady=(6, 2))
        self.text_label = ttk.Label(self.head_row, text="Текст промпта:")
        self.text_label.pack(side="left")
        self.edit_bar = ttk.Frame(self.head_row)  # «Сохранить» и «Отменить»: только при изменениях
        ttk.Button(self.edit_bar, text="Сохранить", command=self.save_prompt).pack(side="left")
        ttk.Button(self.edit_bar, text="Отменить", command=self.revert_prompt).pack(side="left", padx=(6, 0))
        # распорка: высота строки не меняется при появлении кнопок
        ttk.Frame(self.head_row, width=1, height=ttk.Button(self.head_row).winfo_reqheight()).pack(side="right")
        self.preview_nb = ttk.Notebook(p)
        self.preview_nb.pack(fill="both", expand=True)

    def reload(self) -> None:
        if not self.confirm_discard():
            return
        self._rebuild(reload_current=True)

    def _rebuild(self, select=None, reload_current: bool = False) -> None:
        """Перестраивает дерево по диску (пустые папки видны). select — что выделить: путь папки или (папка, имя промпта).
        Открытый промпт остаётся открытым вместе с несохранёнными правками, если его файлы на месте; если их нет
        (удалён или переименован) — редактор очищается. reload_current=True — перечитать его с диска."""
        cur_key = (self.current.folder, self.current.name) if self.current else None
        self.tree.delete(*self.tree.get_children())
        self.nodes.clear()
        self.folder_nodes.clear()
        root = prompts.load_catalog(paths.prompts_dir(), show_empty=True)

        def add(parent_iid: str, folder: prompts.Folder) -> None:
            for sub in folder.folders:
                iid = self.tree.insert(parent_iid, "end", text=f"📁 {sub.name}", open=True)
                self.folder_nodes[iid] = sub.path
                add(iid, sub)
            for pr in folder.prompts:
                iid = self.tree.insert(parent_iid, "end", text=pr.name)
                self.nodes[iid] = pr
        add("", root)

        new_cur = None
        if cur_key:
            new_cur = next((pr for pr in self.nodes.values() if _same(pr.folder, cur_key[0]) and pr.name == cur_key[1]), None)
            if new_cur is None:
                self._clear_prompt()
            elif reload_current:
                self._load(new_cur)
            else:
                self.current = new_cur  # те же файлы, новый объект: правки в редакторе остаются
        iid = self._find_iid(select) if select is not None else None
        if iid is None and new_cur is not None:
            iid = next(i for i, pr in self.nodes.items() if pr is new_cur)
        if iid is None and self.selected_folder is not None:
            iid = self._find_iid(self.selected_folder)
        if iid is None:
            self.selected_folder = None
            self._update_actions()
            return
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self._on_select()

    def _find_iid(self, target) -> str | None:
        if isinstance(target, tuple):  # (папка, имя промпта)
            return next((i for i, pr in self.nodes.items() if _same(pr.folder, target[0]) and pr.name == target[1]), None)
        return next((i for i, f in self.folder_nodes.items() if _same(f, target)), None)

    def _on_select(self, _e=None) -> None:
        sel = self.tree.selection()
        iid = sel[0] if sel else None
        pr = self.nodes.get(iid)
        folder = self.folder_nodes.get(iid)
        if pr is not None and pr is not self.current:
            if not self.confirm_discard():  # остаёмся на прежнем промпте
                self._reselect_current()
                return
            self._load(pr)
        elif folder is not None and not (self.current is None and self.selected_folder is not None
                                         and _same(self.selected_folder, folder)):
            if not self.confirm_discard():
                self._reselect_current()
                return
            self._clear_prompt()
            self.selected_folder = folder
            self.title_label.configure(text=self._folder_caption(folder))
        self._update_actions()

    def _reselect_current(self) -> None:
        for iid, old in self.nodes.items():
            if old is self.current:
                self.tree.selection_set(iid)
                return

    def _folder_caption(self, folder: Path) -> str:
        level = prompts.folder_level(paths.prompts_dir(), folder)
        n, _files = prompts.count_folder(folder)
        return f"{LEVEL_NAMES.get(level, 'Папка')} «{folder.name}»: {_plural(n, 'промпт', 'промпта', 'промптов')}"

    def _clear_prompt(self) -> None:
        self.current = None
        self.selected_folder = None
        for tab in self.preview_nb.tabs():
            self.preview_nb.forget(tab)
        for w in self.versions_frame.winfo_children() + self.vars_frame.winfo_children():
            w.destroy()
        self.editors, self.previews, self.saved, self.pages, self.panes = {}, {}, {}, {}, {}
        self.version_vars, self.var_widgets = {}, {}
        self.preview_mode = False
        self.last_values = {}
        self.back_btn.pack_forget()
        self._show_eval_area(False)
        self.title_label.configure(text="Выберите промпт в дереве слева")
        self.versions_box.pack_forget()
        self.vars_box.pack_forget()
        self.subst_row.pack_forget()
        self.edit_bar.pack_forget()

    def _load(self, pr: prompts.Prompt) -> None:
        try:
            texts = {k: pr.read(k).replace("\r\n", "\n") for k in pr.version_keys()}
        except OSError as e:
            self.ctx.error(AgentError(f"Не удалось прочитать промпт: {e}"))
            return
        self._clear_prompt()
        self.current = pr
        self.selected_folder = None
        self.saved = texts
        self.title_label.configure(text=pr.name + ("   (есть скрипт оценки)" if pr.check_script else ""))
        self._show_eval_area(bool(pr.check_script))
        keys = pr.version_keys()
        has_versions = keys != [None]
        for k in keys:
            self.version_vars[k] = tk.BooleanVar(value=(k == keys[-1]))
            if has_versions:
                ttk.Checkbutton(self.versions_frame, text=pr.version_label(k), variable=self.version_vars[k]).pack(
                    side="left", padx=(0, 12))
        if has_versions:
            self.versions_box.pack(fill="x", before=self.vars_anchor)
        for k in keys:  # вкладки с текстом есть у всех версий, чтобы правки не терялись при смене галочек
            page = ttk.Frame(self.preview_nb)
            pane = ttk.PanedWindow(page, orient="vertical")
            pane.pack(fill="both", expand=True)
            edit_frame, edit = make_text(pane, height=10)  # шаблон остаётся редактируемым всегда
            pane.add(edit_frame, weight=3)
            view_box = ttk.Frame(pane)  # подставленный текст: добавляется в pane после «Подставить»
            ttk.Label(view_box, text="Текст с подставленными значениями (только просмотр):").pack(anchor="w", pady=(4, 0))
            view_text_frame, view = make_text(view_box, height=8, readonly=True)
            view_text_frame.pack(fill="both", expand=True)
            edit.insert("1.0", texts[k])
            edit.edit_reset()  # Ctrl+Z не должен стирать загруженный текст
            edit.edit_modified(False)
            edit.bind("<<Modified>>", self._on_modified)
            self.preview_nb.add(page, text=pr.version_label(k) if has_versions else "Шаблон")
            self.editors[k], self.previews[k] = edit, view
            self.pages[k] = (page, edit_frame, view_box)
            self.panes[k] = pane
        if has_versions:
            self.preview_nb.select(self.pages[keys[-1]][0])
        self._build_var_form()
        self._update_edit_bar()

    # ------------------------------------------------------------ управление каталогом
    # (ключ метода, значок, подсказка кнопки)
    TOOLBAR = (("new_folder", "FOLDER_ADD", "Новая папка: раздел или тема"),
               ("new_prompt", "PROMPT_ADD", "Новый промпт"),
               ("rename", "RENAME", "Переименовать (F2)"),
               ("delete", "DELETE", "Удалить (Delete)"))
    # то же самое и в выпадающем меню: (ключ метода, подпись, клавиша); None — разделитель
    MENU = (("new_folder", "Новая папка…", ""), ("new_prompt", "Новый промпт…", ""), None,
            ("rename", "Переименовать…", "F2"), ("delete", "Удалить…", "Delete"), None,
            ("open_deleted", "Открыть папку удалённых", ""), ("reload", "Обновить каталог", ""))

    def _build_toolbar(self, parent) -> None:
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=(4, 4))
        size = 28 if self.ctx.root.winfo_fpixels("1i") >= 130 else 18
        self._icons: list[tk.PhotoImage] = []  # картинки нужно держать, иначе Tk их выбросит
        self.buttons: dict[str, ttk.Button] = {}

        def photo(name: str) -> str:
            img = tk.PhotoImage(master=self.ctx.root, data=getattr(icons, f"{name}_{size}"))
            self._icons.append(img)
            return str(img)

        for key, icon, tip in self.TOOLBAR:  # третий элемент состояния: серая картинка у недоступной кнопки
            btn = ttk.Button(bar, image=(photo(icon), "disabled", photo(icon + "_OFF")), command=getattr(self, key))
            btn.pack(side="left", padx=(0, 3))
            Tooltip(btn, tip)
            self.buttons[key] = btn
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=4)
        self.refresh_icon = tk.PhotoImage(master=self.ctx.root, data=getattr(icons, f"REFRESH_{size}"))
        self.reload_btn = ttk.Button(bar, image=self.refresh_icon, command=self.reload)
        self.reload_btn.pack(side="left")
        Tooltip(self.reload_btn, "Обновить каталог")

    def _selection(self) -> tuple[str, object] | None:
        sel = self.tree.selection()
        iid = sel[0] if sel else None
        if iid in self.nodes:
            return "prompt", self.nodes[iid]
        if iid in self.folder_nodes:
            return "folder", self.folder_nodes[iid]
        return None

    def _level(self, folder: Path) -> int:
        try:
            return prompts.folder_level(paths.prompts_dir(), folder)
        except AgentError:
            return 99

    def _enabled(self) -> dict[str, bool]:
        sel = self._selection()
        editable = sel is not None and (sel[0] == "prompt" or 1 <= self._level(sel[1]) <= prompts.MAX_FOLDER_LEVEL)
        has_places = any(1 <= self._level(f) <= prompts.MAX_FOLDER_LEVEL for f in self.folder_nodes.values())
        return {"new_folder": True, "new_prompt": has_places, "rename": editable, "delete": editable}

    def _update_actions(self) -> None:
        for key, state in self._enabled().items():
            self.buttons[key].state(["!disabled"] if state else ["disabled"])

    def _fill_menu(self, menu: tk.Menu) -> None:
        menu.delete(0, "end")
        enabled = self._enabled()
        for item in self.MENU:
            if item is None:
                menu.add_separator()
                continue
            key, label, accel = item
            menu.add_command(label=label, accelerator=accel, command=getattr(self, key),
                             state="normal" if enabled.get(key, True) else "disabled")

    def _popup_menu(self, x: int, y: int) -> None:
        self._fill_menu(self.menu)
        try:
            self.menu.tk_popup(x, y)
        finally:
            self.menu.grab_release()

    def _post_menu_below_button(self) -> None:
        b = self.menu_btn
        self._popup_menu(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())

    def _on_tree_right_click(self, event) -> None:
        iid = self.tree.identify_row(event.y)
        if iid and iid not in self.tree.selection():  # как в проводнике: правая кнопка сначала выделяет элемент
            self.tree.selection_set(iid)
            self._on_select()
        self._popup_menu(event.x_root, event.y_root)

    # --- вспомогательное
    def _context_folder(self) -> Path | None:
        """Папка, к которой относится выделенное: сама папка или папка выделенного промпта."""
        sel = self._selection()
        if sel is None:
            return None
        return sel[1] if sel[0] == "folder" else sel[1].folder

    @staticmethod
    def _inside(child: Path, parent: Path) -> bool:
        try:
            Path(child).resolve().relative_to(Path(parent).resolve())
            return True
        except ValueError:
            return False

    def _require_saved(self, action: str) -> bool:
        """Перед переименованием открытого промпта правки должны лежать на диске. False — пользователь отказался."""
        if not self.changed_versions():
            return True
        if not messagebox.askyesno("Есть изменения", f"Промпт «{self.current.name}» изменён. Перед тем как {action}, "
                                   "его нужно сохранить. Сохранить изменения?", parent=self.ctx.root):
            return False
        return self._write()

    # --- действия
    def new_folder(self) -> None:
        root = paths.prompts_dir()
        root.mkdir(parents=True, exist_ok=True)
        sections = sorted((f for f in self.folder_nodes.values() if self._level(f) == 1), key=lambda f: f.name.lower())
        locations = [("Каталог — новый раздел", root)] + [(f"Раздел «{f.name}» — новая тема", f) for f in sections]
        ctx_folder = self._context_folder()
        default = root
        if ctx_folder is not None and self._level(ctx_folder) >= 1:  # рядом с выделенным: тема в его разделе
            default = root / Path(os.path.relpath(ctx_folder, root)).parts[0]
        dlg = NewItemDialog(
            self.ctx.root, "Новая папка", "Имя папки:", "Где создать:", locations, default, ok_text="Создать",
            action=lambda name, where: prompts.create_folder(root, where, name),
            note="Раздел — папка верхнего уровня, тема — папка внутри раздела. Промпты лежат в темах.")
        created = dlg.show()
        if created is None:
            return
        self.ctx.set_status(f"Создана папка «{created.name}»")
        self._rebuild(select=created)

    def new_prompt(self) -> None:
        root = paths.prompts_dir()
        folders = sorted((f for f in self.folder_nodes.values() if 1 <= self._level(f) <= prompts.MAX_FOLDER_LEVEL),
                         key=lambda f: [x.lower() for x in Path(os.path.relpath(f, root)).parts])
        if not folders:
            messagebox.showinfo("Новый промпт", "Сначала создайте раздел и тему: кнопка «Новая папка».", parent=self.ctx.root)
            return
        locations = [(" / ".join(Path(os.path.relpath(f, root)).parts), f) for f in folders]
        ctx_folder = self._context_folder()
        default = next((f for f in folders if ctx_folder is not None and _same(f, ctx_folder)), None)
        dlg = NewItemDialog(
            self.ctx.root, "Новый промпт", "Имя промпта:", "В какую папку:", locations, default, ok_text="Создать",
            action=lambda name, where: prompts.create_prompt(root, where, name),
            note="Создаётся пустой файл «Имя.txt». Текст можно ввести сразу и сохранить. Переменные пишутся как {{имя|тип|описание}}.")
        created = dlg.show()
        if created is None:
            return
        self.ctx.set_status(f"Создан промпт «{created.stem}»")
        self._rebuild(select=(created.parent, created.stem))
        if self.current is not None and self.current.name == created.stem and None in self.editors:
            self.editors[None].focus_set()

    def rename(self) -> None:
        sel = self._selection()
        if sel is None or not self._enabled()["rename"]:
            return
        root = paths.prompts_dir()
        kind, obj = sel
        if kind == "folder":
            what = LEVEL_NAMES[self._level(obj)].lower()
            affects = self.current is not None and self._inside(self.current.folder, obj)
            if affects and not self._require_saved(f"переименовать {what}"):
                return
            action = lambda name: prompts.rename_folder(root, obj, name)  # noqa: E731
            title, label = f"Переименовать {'раздел' if what == 'раздел' else 'тему'}", "Новое имя:"
        else:
            fresh = prompts.find_prompt(obj.folder, obj.name)
            if fresh is None:
                self.ctx.error(AgentError(f"Промпт «{obj.name}» не найден на диске. Обновите каталог."), "Переименование")
                self._rebuild()
                return
            obj, affects = fresh, sel[1] is self.current
            if affects and not self._require_saved("переименовать промпт"):
                return
            action = lambda name: prompts.rename_prompt(obj, name)  # noqa: E731
            title, label = "Переименовать промпт", "Новое имя:"
        note = ("Все версии и скрипт оценки промпта получат новое имя." if kind == "prompt"
                else "Промпты внутри останутся на месте.")
        new = NameDialog(self.ctx.root, title, label, obj.name, action=action, ok_text="Переименовать", note=note).show()
        if new is None:
            return
        if kind == "folder":
            select = new
            if affects:  # открытый промпт лежит внутри: после переименования открываем его на новом месте
                rel = Path(os.path.relpath(self.current.folder, obj))
                select = (new / rel, self.current.name)
        else:
            select = (new.folder, new.name)
        self.ctx.set_status(f"Переименовано: «{obj.name}» → «{new.name}»")
        self._rebuild(select=select, reload_current=affects)

    def delete(self) -> None:
        sel = self._selection()
        if sel is None or not self._enabled()["delete"]:
            return
        root, trash = paths.prompts_dir(), paths.deleted_prompts_dir()
        kind, obj = sel
        if kind == "folder":
            what = LEVEL_NAMES[self._level(obj)].lower()
            n, files = prompts.count_folder(obj)
            title = f"Удаление: {what}"
            text = (f"Удалить {what} «{obj.name}» вместе со всем содержимым?\n\n"
                    f"Внутри: {_plural(n, 'промпт', 'промпта', 'промптов')}, файлов: {files}.")
            affects = self.current is not None and self._inside(self.current.folder, obj)
        else:
            fresh = prompts.find_prompt(obj.folder, obj.name)
            if fresh is None:
                self.ctx.error(AgentError(f"Промпт «{obj.name}» не найден на диске. Обновите каталог."), "Удаление")
                self._rebuild()
                return
            obj = fresh
            title = "Удаление: промпт"
            text = f"Удалить промпт «{obj.name}»?\n\nФайлы: {', '.join(f.name for f in obj.files())}."
            affects = sel[1] is self.current
        text += f"\n\nПеред удалением копия будет сохранена в папке:\n{trash}"
        if affects and self.changed_versions():
            text += "\n\nНесохранённые правки открытого промпта пропадут."
        if not messagebox.askyesno(title, text, icon="warning", default="no", parent=self.ctx.root):
            return
        try:
            copy = prompts.delete_folder(root, obj, trash) if kind == "folder" else prompts.delete_prompt(root, obj, trash)
        except AgentError as e:
            self.ctx.error(e, "Удаление")
            self._rebuild()  # часть файлов могла уже исчезнуть
            return
        parent = obj.parent if kind == "folder" else obj.folder
        self.ctx.set_status(f"Удалено: «{obj.name}». Копия сохранена: {copy}")
        self._rebuild(select=None if _same(parent, root) else parent)

    def open_deleted(self) -> None:
        d = paths.deleted_prompts_dir()
        if d.is_dir():
            open_in_explorer(d)
        else:
            messagebox.showinfo("Удалённые промпты", f"Пока ничего не удалялось. Копии удалённого появятся в папке:\n{d}",
                                parent=self.ctx.root)

    # --- правка шаблона
    def changed_versions(self) -> list:
        return [k for k, t in self.editors.items() if get_text(t) != self.saved[k]]

    def _on_modified(self, event=None) -> None:
        if event is not None:
            if not event.widget.edit_modified():
                return
            event.widget.edit_modified(False)  # чтобы событие пришло и при следующей правке
        self._update_edit_bar()
        self._refresh_previews()  # подставленный текст следует за правкой шаблона
        names = [v.name + "|" + v.type for v in self._variables()]
        if names != [w["var"].name + "|" + w["var"].type for w in self.var_widgets.values()]:
            self._build_var_form()

    def _update_edit_bar(self) -> None:
        changed = self.changed_versions()
        if changed:
            self.edit_bar.pack(side="right")
        else:
            self.edit_bar.pack_forget()
        for k, (page, _e, _v) in self.pages.items():
            title = self.current.version_label(k) if list(self.pages) != [None] else "Шаблон"
            self.preview_nb.tab(page, text=title + (" *" if k in changed else ""))

    def save_prompt(self) -> None:
        if self.changed_versions() and messagebox.askyesno(
                "Сохранение", f"Сохранить изменения в промпте «{self.current.name}»?", parent=self.ctx.root):
            self._write()

    def _write(self) -> bool:
        for k in self.changed_versions():
            text = get_text(self.editors[k])
            try:
                self.current.save(k, text)
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить промпт: {e}"))
                return False
            self.saved[k] = text
        self._update_edit_bar()
        self.ctx.set_status(f"Промпт «{self.current.name}» сохранён")
        return True

    def revert_prompt(self) -> None:
        if not self.changed_versions() or not messagebox.askyesno(
                "Отмена изменений", "Отменить все несохранённые изменения?", parent=self.ctx.root):
            return
        self._discard()

    def _discard(self) -> None:
        for k in self.changed_versions():
            set_text(self.editors[k], self.saved[k])
            self.editors[k].edit_reset()
        self._update_edit_bar()
        self._build_var_form()

    def confirm_discard(self) -> bool:
        """Перед действием, при котором правки пропадут. False — пользователь передумал."""
        if not self.changed_versions():
            return True
        ans = messagebox.askyesnocancel(
            "Есть изменения", f"Промпт «{self.current.name}» изменён. Сохранить изменения?\n\n"
            "Да — сохранить, Нет — не сохранять, Отмена — вернуться к правке.", parent=self.ctx.root)
        if ans is None:
            return False
        if ans:
            return self._write()
        self._discard()
        return True

    # --- переменные и подстановка
    def _variables(self) -> list[prompts.Variable]:
        seen: dict[str, prompts.Variable] = {}
        for t in self.editors.values():  # переменные всех версий — единая форма
            for v in prompts.parse_variables(get_text(t)):
                seen.setdefault(v.name, v)
        return list(seen.values())

    def _build_var_form(self) -> None:
        old = {}
        for name, w in self.var_widgets.items():  # введённые значения не теряются при перестроении
            old[name] = {"text": get_text(w["text"]) if "text" in w else "",
                         "path": w["path"].get() if "path" in w else ""}
        for w in self.vars_frame.winfo_children():
            w.destroy()
        self.var_widgets = {}
        variables = self._variables()
        if variables:
            self.vars_box.pack(fill="x", before=self.head_row)
            self.subst_row.pack(fill="x", pady=(6, 0), before=self.head_row)
        else:
            self.vars_box.pack_forget()
            self.subst_row.pack_forget()
            self.hide_previews()
        for var in variables:
            box = ttk.LabelFrame(self.vars_frame, text=var.caption, padding=4)
            box.pack(fill="x", pady=2)
            prev = old.get(var.name, {})
            w: dict = {"var": var}
            if var.type in ("file", "path"):  # выбор файла или папки
                single = prev.get("text", "") if "\n" not in prev.get("text", "") else ""  # при смене типа переносим введённое
                w["path"] = tk.StringVar(value=prev.get("path") or single.strip())
                if var.type == "file":
                    chooser = lambda: self.ctx.open_file("prompt_file", "Выберите файл")
                else:
                    chooser = lambda: self.ctx.ask_dir("prompt_dir", "Выберите папку")
                path_row(box, self.ctx, w["path"], "", chooser).pack(fill="x")
            else:  # string: многострочный редактор
                f, t = make_text(box, height=4)
                t.insert("1.0", prev.get("text") or prev.get("path", ""))
                t.bind("<Tab>", self._focus_next)  # Tab переходит к следующему полю, а не вставляет табуляцию
                t.bind("<Shift-Tab>", self._focus_prev)
                f.pack(fill="x")
                w["text"] = t
            self.var_widgets[var.name] = w

    @staticmethod
    def _focus_next(event):
        event.widget.tk_focusNext().focus_set()
        return "break"

    @staticmethod
    def _focus_prev(event):
        event.widget.tk_focusPrev().focus_set()
        return "break"

    def _values(self) -> dict[str, str]:
        out = {}
        for name, w in self.var_widgets.items():
            raw = w["path"].get() if "path" in w else get_text(w["text"])
            out[name] = prompts.resolve_value(w["var"], raw)
        return out

    def _chosen(self) -> list:
        return [k for k, v in self.version_vars.items() if v.get()]

    def build_previews(self) -> None:
        """Подставляет значения в текущий текст шаблонов (даже несохранённый) и показывает результат под шаблоном.
        Шаблон при этом остаётся редактируемым."""
        if self.current is None:
            return
        try:
            self.last_values = self._values()
        except AgentError as e:
            self.ctx.error(e, "Переменные")
            return
        self.preview_mode = True
        self._refresh_previews()
        for k, (_page, _edit_frame, view_box) in self.pages.items():
            pane = self.panes[k]
            if not self._pane_has(pane, view_box):
                pane.add(view_box, weight=2)
        self.back_btn.pack(side="left", padx=6)

    @staticmethod
    def _pane_has(pane, widget) -> bool:
        return str(widget) in [str(x) for x in (pane.panes() or ())]

    def _refresh_previews(self) -> None:
        if not self.preview_mode:
            return
        for k, edit in self.editors.items():
            set_text(self.previews[k], prompts.render(get_text(edit), self.last_values))

    def hide_previews(self) -> None:
        for k, (_page, _edit_frame, view_box) in self.pages.items():
            pane = self.panes[k]
            if self._pane_has(pane, view_box):
                pane.forget(view_box)
        self.preview_mode = False
        self.back_btn.pack_forget()

    # ------------------------------------------------------------ серия и результаты
    def _build_results(self) -> None:
        p = self.page_res
        row = ttk.Frame(p)
        row.pack(fill="x")
        s = self.ctx.svc.settings
        ttk.Label(row, text="Запусков каждой версии:").pack(side="left")
        self.runs = tk.IntVar(value=int(s.get("series_runs", 3)))
        ttk.Spinbox(row, from_=1, to=500, textvariable=self.runs, width=5).pack(side="left", padx=6)
        ttk.Label(row, text="Потоков:").pack(side="left", padx=(12, 0))
        self.threads = tk.IntVar(value=int(s.get("threads", 3)))
        ttk.Spinbox(row, from_=1, to=32, textvariable=self.threads, width=4).pack(side="left", padx=6)
        self.run_btn = ttk.Button(row, text="Запустить серию", command=self.run_series)
        self.run_btn.pack(side="left", padx=12)
        self.save_btn = ttk.Button(row, text="Сохранить результаты…", command=self.save)
        self.save_btn.pack(side="left")
        again = ttk.Frame(p)
        again.pack(fill="x", pady=(4, 0))
        self.one_btn = ttk.Button(again, text="Повторить выбранный запрос", command=self.retry_selected)
        self.one_btn.pack(side="left")
        self.failed_btn = ttk.Button(again, text="Выполнить неудачные и пропущенные", command=self.retry_missing)
        self.failed_btn.pack(side="left", padx=6)
        self.last_series: dict | None = None
        self.params_label = ttk.Label(p, text="Модель, температура и инструкция берутся с вкладки «Запрос».", foreground="gray")
        self.params_label.pack(anchor="w", pady=(4, 0))
        self.task = TaskBar(p, self.ctx)
        self.task.pack(fill="x", pady=4)
        pw = ttk.PanedWindow(p, orient="vertical")
        pw.pack(fill="both", expand=True)
        top = ttk.Frame(pw)
        pw.add(top, weight=2)
        self.res_tree = ttk.Treeview(top, columns=("ver", "run", "tok", "state"), show="headings", height=8, selectmode="browse")
        for c, t, w in (("ver", "Версия", 90), ("run", "Запуск", 70), ("tok", "Токены", 80), ("state", "Статус", 260)):
            self.res_tree.heading(c, text=t)
            self.res_tree.column(c, width=w, anchor="w", stretch=False)
        sb = ttk.Scrollbar(top, orient="vertical", command=self.res_tree.yview)
        xsb = ttk.Scrollbar(top, orient="horizontal", command=self.res_tree.xview)
        self.res_tree.configure(yscrollcommand=sb.set, xscrollcommand=xsb.set)
        xsb.pack(side="bottom", fill="x")
        self.res_tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.res_tree.bind("<<TreeviewSelect>>", self._show_answer)
        mid = ttk.Frame(pw)
        pw.add(mid, weight=3)
        head = ttk.Frame(mid)
        head.pack(fill="x")
        ttk.Label(head, text="Ответ (версия и номер запуска указаны в строке выше):").pack(side="left")
        markdown_switch(head, self.ctx, lambda: [self.answer]).pack(side="right")
        f, self.answer = make_text(mid, height=8, readonly=True, xscroll=True)
        f.pack(fill="both", expand=True)
        bot = ttk.Frame(pw)
        pw.add(bot, weight=1)
        self.eval_box = ttk.Frame(bot)  # есть скрипт оценки: показываем его результат
        ttk.Label(self.eval_box, text="Оценка скрипта:").pack(anchor="w")
        f2, self.eval_text = make_text(self.eval_box, height=4, readonly=True)
        f2.pack(fill="both", expand=True)
        self.eval_info = ttk.Frame(bot)  # скрипта нет: рассказываем о такой возможности
        self.eval_info_label = ttk.Label(self.eval_info, text=EVAL_HINT, foreground="gray", justify="left")
        self.eval_info_label.pack(anchor="nw", fill="x", pady=(6, 0))
        self.eval_info.bind("<Configure>", lambda e: self.eval_info_label.configure(wraplength=max(200, e.width - 12)))
        self._show_eval_area(False)

    def _show_eval_area(self, has_script: bool) -> None:
        """Поле «Оценка скрипта» — только если у промпта есть скрипт оценки; иначе короткая подсказка о такой возможности."""
        shown, hidden = (self.eval_box, self.eval_info) if has_script else (self.eval_info, self.eval_box)
        hidden.pack_forget()
        shown.pack(fill="both", expand=True)

    def retry_selected(self) -> None:
        sel = self.res_tree.selection()
        r = self.results.get(sel[0]) if sel else None
        if r is None or self.last_series is None:
            messagebox.showinfo("Серия", "Выберите запрос в таблице результатов.", parent=self.ctx.root)
            return
        self.run_series(only=[(r.version, r.index)])

    def retry_missing(self) -> None:
        if self.last_series is None:
            messagebox.showinfo("Серия", "Сначала запустите серию.", parent=self.ctx.root)
            return
        good = {(r.version, r.index) for r in self.results.values() if r.ok}
        jobs = [(v, i) for i in range(1, self.last_series["runs"] + 1) for v in self.last_series["texts"] if (v, i) not in good]
        if not jobs:
            messagebox.showinfo("Серия", "Все запросы уже выполнены успешно.", parent=self.ctx.root)
            return
        self.run_series(only=jobs)

    def run_series(self, only: list | None = None) -> None:
        if self.task.running:
            return
        if only is not None:  # повтор: тот же текст и число запусков, что и в серии
            self._start_series(self.last_series, only)
            return
        chosen = self._chosen()
        if self.current is None or not chosen:
            messagebox.showinfo("Серия", "Выберите промпт и отметьте версии для запуска.", parent=self.ctx.root)
            return
        rt = self.ctx.request_tab
        params = rt.get_params() if rt else {"provider": self.ctx.svc.settings.get("provider"), "model": "",
                                              "temperature": 0.0, "max_tokens": 1024, "system": ""}
        try:
            values = self._values()
        except AgentError as e:
            self.ctx.error(e, "Переменные")
            return
        texts = {k: prompts.render(get_text(self.editors[k]), values) for k in chosen}  # то, что сейчас в редакторе
        try:
            runs, workers = max(1, int(self.runs.get())), max(1, int(self.threads.get()))
        except (tk.TclError, ValueError):
            messagebox.showerror("Серия", "Число запусков и потоков должно быть целым.", parent=self.ctx.root)
            return
        self.ctx.svc.settings.set("series_runs", runs)
        self.ctx.svc.settings.set("threads", workers)
        self.res_tree.delete(*self.res_tree.get_children())
        self.results.clear()
        markdown.show(self.answer, "")
        self.all_results = []
        self.last_series = {"texts": texts, "runs": runs, "workers": workers, "script": self.current.check_script}
        self.nb.select(self.page_res)
        self._start_series(self.last_series, None)

    def _start_series(self, last: dict, only: list | None) -> None:
        rt = self.ctx.request_tab
        params = rt.get_params() if rt else {"provider": self.ctx.svc.settings.get("provider"), "model": "",
                                             "temperature": 0.0, "max_tokens": 1024, "system": ""}
        texts, runs, workers, script = last["texts"], last["runs"], last["workers"], last["script"]
        set_text(self.eval_text, "")
        self.all_results, self.evaluation = [], None
        total = len(only) if only is not None else runs * len(texts)
        done_count = {"n": 0}
        svc, ui = self.ctx.svc, self.ctx.ui
        kept = [r for r in self.results.values() if only is not None and (r.version, r.index) not in only]

        def on_result(r: series.RunResult) -> None:
            ui.post(self._add_result, r)
            done_count["n"] += 1

        def work(cancel, progress):
            model = svc.make_model(params["provider"], params["model"] or None, cancel)

            def on_retry(n, total, delay, err):
                ui.post(self.ctx.set_status, f"Повтор {n} из {total} через {delay:.0f} с: {str(err)[:60]}")

            def call(text):  # временные ошибки (429/502/сеть) повторяются автоматически
                return model.chat_retry(params["system"], text, params["temperature"], params["max_tokens"], on_retry=on_retry)

            def res_cb(r):
                on_result(r)
                progress(done_count["n"], total, f"Получено ответов: {done_count['n']} из {total}")

            results = series.run_series(texts, runs, call, workers, res_cb, cancel, only)
            order = {v: i for i, v in enumerate(texts)}
            results = sorted(kept + results, key=lambda r: (order.get(r.version, 0), r.index))
            check = None
            if script and results and not cancel.is_set():
                progress(total, total, "Оценка скриптом…")
                check = series.evaluate(script, results)
            return results, check

        def done(res):
            results, check = res
            self.all_results = results
            if check is not None:
                if check.ok:
                    self.evaluation = check.text
                    set_text(self.eval_text, check.text)
                else:
                    set_text(self.eval_text, "ОШИБКА СКРИПТА ОЦЕНКИ:\n" + check.error)
                    messagebox.showerror("Скрипт оценки", check.error, parent=self.ctx.root)
            self.ctx.set_status(f"Серия завершена: {sum(r.ok for r in results)} из {runs * len(texts)} ответов")

        def cancelled():
            self.ctx.set_status("Серия отменена")

        self.task.run(work, done, lock=[self.run_btn, self.one_btn, self.failed_btn], on_cancel=cancelled, message=f"0 из {total}")

    def _add_result(self, r: series.RunResult) -> None:
        values = ("—" if r.version is None else r.version, r.index, "" if r.tokens is None else r.tokens,
                  "ok" if r.ok else "ошибка: " + (r.error or "")[:80])
        iid = next((i for i, old in self.results.items() if (old.version, old.index) == (r.version, r.index)), None)
        if iid is None:
            iid = self.res_tree.insert("", "end", values=values)
        else:
            self.res_tree.item(iid, values=values)
            if iid in self.res_tree.selection():
                markdown.show(self.answer, r.text if r.ok else "ОШИБКА: " + (r.error or ""), f"[{r.label()}]\n\n")
        self.results[iid] = r
        if len(self.results) == 1:
            self.res_tree.selection_set(iid)

    def _show_answer(self, _e=None) -> None:
        sel = self.res_tree.selection()
        r = self.results.get(sel[0]) if sel else None
        if r:
            markdown.show(self.answer, r.text if r.ok else "ОШИБКА: " + (r.error or ""), f"[{r.label()}]\n\n")

    def save(self) -> None:
        results = self.all_results or list(self.results.values())
        if not results:
            messagebox.showinfo("Сохранение", "Пока нечего сохранять.", parent=self.ctx.root)
            return
        path = self.ctx.save_file("results", "Сохранить результаты (CSV и отчёт)", default=(self.current.name if self.current else "results"),
                                  types=(("CSV", "*.csv"),), ext=".csv")
        if not path:
            return
        rt = self.ctx.request_tab
        info = {"Промпт": self.current.name if self.current else "", **({"Модель": rt.get_params()["model"],
                "Температура": rt.get_params()["temperature"]} if rt else {})}
        try:
            c, t = series.save_results(results, Path(path).with_suffix(""), self.evaluation, info)
        except OSError as e:
            self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))
            return
        self.ctx.set_status(f"Сохранено: {c.name} и {t.name}")
