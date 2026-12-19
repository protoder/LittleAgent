"""Общие вещи интерфейса: DPI, тема, диалоги, контекст приложения, диалоги выбора файлов."""
from __future__ import annotations

import logging
import os
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import geometry
from . import markdown
from ..errors import AgentError, CancelledError

log = logging.getLogger("littleagent.gui")


def enable_high_dpi() -> None:
    """Вызывать ДО создания Tk(). Включает поддержку High DPI в Windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        log.debug("DPI awareness не включён", exc_info=True)


def apply_scaling(root: tk.Tk) -> None:
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except tk.TclError:
        pass


def apply_theme(root: tk.Tk) -> None:
    style = ttk.Style(root)
    for name in ("vista", "winnative"):
        if name in style.theme_names():
            style.theme_use(name)
            return


def desktop_area(win: tk.Misc) -> tuple[int, int, int, int]:
    return win.winfo_vrootx(), win.winfo_vrooty(), win.winfo_vrootwidth(), win.winfo_vrootheight()


def center_over(win: tk.Toplevel, parent: tk.Misc) -> None:
    """Все выпадающие формы центрируются по главному окну программы."""
    win.update_idletasks()
    parent = parent.winfo_toplevel()
    x, y = geometry.center_over((win.winfo_reqwidth(), win.winfo_reqheight()),
                                (parent.winfo_rootx(), parent.winfo_rooty(), parent.winfo_width(), parent.winfo_height()),
                                desktop_area(win))
    win.geometry(f"+{x}+{y}")


class Dialog(tk.Toplevel):
    """Модальная форма по центру главного окна. Наследники переопределяют build() и apply()."""

    def __init__(self, parent: tk.Misc, title: str, ok_text: str = "OK", cancel_text: str = "Отмена"):
        super().__init__(parent)
        self.withdraw()
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.result = None
        self.body = ttk.Frame(self, padding=12)
        self.body.pack(fill="both", expand=True)
        self.build(self.body)
        bar = ttk.Frame(self, padding=(12, 0, 12, 12))
        bar.pack(fill="x")
        if cancel_text:
            ttk.Button(bar, text=cancel_text, command=self.cancel).pack(side="right")
        ttk.Button(bar, text=ok_text, command=self.ok).pack(side="right", padx=(0, 6))
        self.bind("<Escape>", lambda e: self.cancel())
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        center_over(self, parent)
        self.deiconify()
        self.grab_set()
        self.focus_set()

    def build(self, body: ttk.Frame) -> None:  # pragma: no cover - переопределяется
        pass

    def apply(self) -> bool:
        return True

    def ok(self) -> None:
        if self.apply():
            self.destroy()

    def cancel(self) -> None:
        self.result = None
        self.destroy()

    def show(self):
        self.wait_window(self)
        return self.result


class AppContext:
    """Общий контекст: сервисы, мост в UI-поток, статусная строка, диалоги выбора файлов."""

    def __init__(self, root: tk.Tk, svc, ui):
        self.root, self.svc, self.ui = root, svc, ui
        self.status_var = tk.StringVar(value="Готово")
        self.request_tab = None

    def set_status(self, msg: str) -> None:
        self.status_var.set(msg)

    def error(self, exc: BaseException, title: str = "Ошибка") -> None:
        if isinstance(exc, CancelledError):
            self.set_status("Отменено")
            return
        if isinstance(exc, AgentError):
            msg = str(exc)
        else:
            log.error("Непредвиденная ошибка", exc_info=exc)
            msg = f"Непредвиденная ошибка: {exc}\n\nПодробности записаны в data/log.txt."
        self.set_status(msg.splitlines()[0][:120])
        messagebox.showerror(title, msg, parent=self.root)

    def save_settings(self) -> None:
        try:
            self.svc.settings.save()
        except OSError:
            log.exception("Не удалось сохранить настройки")

    # --- файловые диалоги с запоминанием папки
    def _dir(self, key: str) -> str | None:
        d = self.svc.settings.get("last_dirs", {}).get(key)
        return d if d and os.path.isdir(d) else None

    def _remember(self, key: str, path: str) -> None:
        if path:
            dirs = self.svc.settings.get("last_dirs", {})
            dirs[key] = path if os.path.isdir(path) else os.path.dirname(path)
            self.svc.settings.set("last_dirs", dirs)

    def open_file(self, key: str, title: str, types=(("Все файлы", "*.*"),)) -> str:
        p = filedialog.askopenfilename(parent=self.root, title=title, filetypes=types, initialdir=self._dir(key))
        self._remember(key, p)
        return p

    def open_files(self, key: str, title: str, initial: str | None = None) -> list[str]:
        ps = filedialog.askopenfilenames(parent=self.root, title=title, initialdir=initial or self._dir(key))
        if ps:
            self._remember(key, ps[0])
        return list(ps)

    def save_file(self, key: str, title: str, default: str = "", types=(("Все файлы", "*.*"),), ext: str = "") -> str:
        p = filedialog.asksaveasfilename(parent=self.root, title=title, filetypes=types, initialdir=self._dir(key),
                                         initialfile=default, defaultextension=ext)
        self._remember(key, p)
        return p

    def ask_dir(self, key: str, title: str, initial: str | None = None) -> str:
        p = filedialog.askdirectory(parent=self.root, title=title, initialdir=initial or self._dir(key))
        self._remember(key, p)
        return p


# ------------------------------------------------------------------ контекстное меню текстовых полей
_TEXT_CLASSES = ("Text", "Entry", "TEntry", "TCombobox", "TSpinbox")
# Windows: код клавиши не зависит от раскладки, поэтому Ctrl+C/V/X/A/Z работают и с русской раскладкой
_CTRL_KEYCODES = {65: "select_all", 67: "copy", 86: "paste", 88: "cut", 90: "undo"}


def _is_readonly(w) -> bool:
    try:
        return str(w.cget("state")) in ("disabled", "readonly")
    except tk.TclError:
        return False


def _is_secret(w) -> bool:
    """Поле пароля (show="•"): копировать и вырезать нельзя."""
    try:
        return bool(str(w.cget("show")))
    except tk.TclError:
        return False


def _has_selection(w) -> bool:
    try:
        return bool(w.tag_ranges("sel")) if isinstance(w, tk.Text) else bool(w.selection_present())
    except tk.TclError:
        return False


def _clipboard_has_text(w) -> bool:
    try:
        return bool(w.clipboard_get())
    except tk.TclError:
        return False


def context_menu_items(w) -> list[tuple[str, str, bool]]:
    """Пункты контекстного меню поля: (подпись, действие, доступно). Пустое действие — разделитель."""
    readonly, has_sel, secret = _is_readonly(w), _has_selection(w), _is_secret(w)
    items: list[tuple[str, str, bool]] = []
    if isinstance(w, tk.Text) and not readonly:  # у однострочных полей отмены нет
        items += [("Отменить", "undo", True), ("Повторить", "redo", True), ("", "", False)]
    if not readonly:
        items.append(("Вырезать", "cut", has_sel and not secret))
    items.append(("Копировать", "copy", has_sel and not secret))
    if not readonly:
        items += [("Вставить", "paste", _clipboard_has_text(w)), ("Удалить", "delete", has_sel)]
    items += [("", "", False), ("Выделить всё", "select_all", True)]
    return items


def run_menu_action(w, action: str) -> None:
    w.focus_set()
    if action in ("undo", "redo", "cut", "copy", "paste"):
        w.event_generate(f"<<{action.capitalize()}>>")
    elif action == "delete":
        w.delete("sel.first", "sel.last")
    elif action == "select_all":
        if isinstance(w, tk.Text):
            w.tag_add("sel", "1.0", "end-1c")
            w.mark_set("insert", "end-1c")
        else:
            w.selection_range(0, "end")
            w.icursor("end")


def build_context_menu(menu: tk.Menu, w) -> None:
    menu.delete(0, "end")
    for label, action, enabled in context_menu_items(w):
        if not action:
            menu.add_separator()
        else:
            menu.add_command(label=label, state="normal" if enabled else "disabled",
                             command=lambda a=action, w=w: run_menu_action(w, a))


def install_context_menus(root: tk.Misc) -> None:
    """Стандартное меню правой кнопки мыши (отменить, вырезать, копировать, вставить, удалить, выделить всё) для всех
    текстовых полей программы, включая диалоги. Плюс горячие клавиши, не зависящие от раскладки (Windows)."""
    menu = tk.Menu(root, tearoff=False)

    def popup(event) -> None:
        w = event.widget
        w.focus_set()
        if not _has_selection(w) and not _is_readonly(w):  # курсор туда, куда кликнули: например, для «Вставить»
            try:
                if isinstance(w, tk.Text):
                    w.mark_set("insert", f"@{event.x},{event.y}")
                else:
                    w.icursor(f"@{event.x}")
            except tk.TclError:
                pass
        build_context_menu(menu, w)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def ctrl_key(event):
        action = _CTRL_KEYCODES.get(event.keycode)
        if action is None or sys.platform != "win32":
            return None
        latin = event.keysym.lower() == chr(event.keycode).lower()
        if latin and action != "select_all":
            return None  # латинская раскладка: стандартные привязки Tk уже работают
        if _is_readonly(event.widget) and action in ("cut", "paste", "undo"):
            return "break"
        if _is_secret(event.widget) and action in ("cut", "copy"):
            return "break"
        run_menu_action(event.widget, action)
        return "break"

    for cls in _TEXT_CLASSES:
        root.bind_class(cls, "<Button-3>", popup, add="+")
        if sys.platform == "darwin":
            root.bind_class(cls, "<Button-2>", popup, add="+")
            root.bind_class(cls, "<Control-Button-1>", popup, add="+")
        root.bind_class(cls, "<Control-KeyPress>", ctrl_key, add="+")
    root._la_context_handlers = (popup, ctrl_key)  # для тестов


class ScrollFrame(ttk.Frame):
    """Страница с вертикальной прокруткой: всё содержимое кладётся в .body и не пропадает за краем маленького окна."""

    def __init__(self, parent: tk.Misc):
        super().__init__(parent)
        bg = ttk.Style().lookup("TFrame", "background") or None
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0, **({"background": bg} if bg else {}))
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.body = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.bind("<Enter>", lambda _e: self._wheel(True))
        self.bind("<Leave>", lambda _e: self._wheel(False))

    def _wheel(self, on: bool) -> None:
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            if on:
                self.bind_all(seq, self._on_wheel, add="+")
            else:
                try:
                    self.unbind_all(seq)
                except tk.TclError:
                    pass

    def _on_wheel(self, e) -> None:
        if e.widget.winfo_class() in ("Text", "Listbox", "Treeview", "TCombobox", "TSpinbox"):
            return  # эти поля прокручиваются сами
        step = -1 if (getattr(e, "num", 0) == 4 or getattr(e, "delta", 0) > 0) else 1
        first, last = self.canvas.yview()
        if (step < 0 and first > 0) or (step > 0 and last < 1):
            self.canvas.yview_scroll(step * 2, "units")


class SashGuard:
    """Разделитель между деревом и рабочей областью: дерево не схлопывается, а его ширина — доля окна (от lo до hi px).
    Если разделитель двигали мышью, больше его не трогаем."""

    def __init__(self, pw: ttk.PanedWindow, fraction: float = 0.25, lo: int = 260, hi: int = 380):
        self.pw, self.fraction, self.lo, self.hi = pw, fraction, lo, hi
        self.moved_by_user = False
        pw.bind("<ButtonRelease-1>", lambda _e: setattr(self, "moved_by_user", True), add="+")
        pw.bind("<Configure>", lambda _e: self.fix(), add="+")

    def fix(self) -> None:
        if self.moved_by_user:
            return
        width = self.pw.winfo_width()
        if width < 500:
            return
        want = max(self.lo, min(self.hi, int(width * self.fraction)))
        try:
            if abs(self.pw.sashpos(0) - want) > 2:
                self.pw.sashpos(0, want)
        except tk.TclError:
            pass


class Tooltip:
    """Всплывающая подсказка у кнопок без подписи (кнопки с картинками). Появляется через полсекунды после наведения."""

    def __init__(self, widget: tk.Misc, text: str, delay: int = 500):
        self.widget, self.text, self.delay = widget, text, delay
        self._after = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self.hide, add="+")
        widget.bind("<ButtonPress>", self.hide, add="+")

    def _schedule(self, _e=None) -> None:
        self.hide()
        self._after = self.widget.after(self.delay, self._show)

    def _show(self) -> None:
        self._after = None
        try:
            tip = tk.Toplevel(self.widget)
            tip.wm_overrideredirect(True)
            tip.wm_geometry(f"+{self.widget.winfo_rootx()}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
            tk.Label(tip, text=self.text, background="#ffffe1", foreground="black", relief="solid", borderwidth=1,
                     padx=5, pady=2).pack()
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def hide(self, _e=None) -> None:
        if self._after is not None:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


def make_text(parent: tk.Misc, height: int = 8, readonly: bool = False, wrap: str = "word",
              xscroll: bool = False) -> tuple[ttk.Frame, tk.Text]:
    frame = ttk.Frame(parent)
    text = tk.Text(frame, height=height, wrap=wrap, undo=not readonly)
    sb = ttk.Scrollbar(frame, orient="vertical", command=text.yview)
    text.configure(yscrollcommand=sb.set)
    if xscroll:  # для широких таблиц и кода, которые не переносятся
        xsb = ttk.Scrollbar(frame, orient="horizontal", command=text.xview)
        text.configure(xscrollcommand=xsb.set)
        xsb.pack(side="bottom", fill="x")
    sb.pack(side="right", fill="y")
    text.pack(side="left", fill="both", expand=True)
    if readonly:
        text.configure(state="disabled")
    return frame, text


def set_text(text: tk.Text, value: str) -> None:
    state = str(text.cget("state"))
    text.configure(state="normal")
    text.delete("1.0", "end")
    text.insert("1.0", value)
    text.configure(state=state)


def append_text(text: tk.Text, value: str) -> None:
    state = str(text.cget("state"))
    text.configure(state="normal")
    text.insert("end", value)
    text.see("end")
    text.configure(state=state)


def markdown_switch(parent: tk.Misc, ctx: "AppContext", widgets) -> ttk.Checkbutton:
    """Переключатель «Markdown» для окон ответа; widgets() -> список этих окон. Выбор запоминается."""
    var = tk.BooleanVar(value=bool(ctx.svc.settings.get("markdown", True)))

    def apply() -> None:
        ctx.svc.settings.set("markdown", bool(var.get()))
        for w in widgets():
            markdown.set_enabled(w, bool(var.get()))

    button = ttk.Checkbutton(parent, text="Markdown", variable=var, command=apply)
    button.after_idle(lambda: [markdown.set_enabled(w, bool(var.get())) for w in widgets()])
    return button


def get_text(text: tk.Text) -> str:
    return text.get("1.0", "end-1c")


def copy_to_clipboard(root: tk.Misc, value: str) -> None:
    root.clipboard_clear()
    root.clipboard_append(value)


def path_row(parent: tk.Misc, ctx: AppContext, var: tk.StringVar, label: str, chooser) -> ttk.Frame:
    """Строка «подпись — поле — Обзор…». chooser() -> str (выбранный путь или пусто)."""
    row = ttk.Frame(parent)
    ttk.Label(row, text=label).pack(side="left")
    ttk.Entry(row, textvariable=var).pack(side="left", fill="x", expand=True, padx=6)

    def pick() -> None:
        p = chooser()
        if p:
            var.set(p)
    ttk.Button(row, text="Обзор…", command=pick).pack(side="left")
    return row


def open_in_explorer(path: str | Path) -> None:
    p = Path(path)
    try:
        if sys.platform == "win32":
            os.startfile(str(p if p.is_dir() else p.parent))  # type: ignore[attr-defined]
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(p if p.is_dir() else p.parent)])
    except OSError:
        pass
