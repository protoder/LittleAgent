"""Главное окно LittleAgent."""
from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk

from version import APP_NAME, __version__

from .. import bom, geometry, paths, updater
from ..services import Services
from . import common
from .banner import AdBanner
from .dialogs import AboutDialog, SettingsDialog
from .. import exchange
from .exchange_window import ExchangeWindow
from .tab_media import AudioTab, MarkdownTab
from .tab_practicum import PracticumTab
from .tab_prompts import PromptsTab
from .tab_python import PythonTab
from .tab_request import RequestTab
from .tab_text import BomTab, EncodingTab, FilesTab
from .tasks import UiBridge

log = logging.getLogger("littleagent.app")
DEFAULT_SIZE = (1150, 780)


def install_exception_handlers(root: tk.Tk) -> None:
    """Любое необработанное исключение — понятное окно, а не крах."""
    shown = {"busy": False}

    def report(exc: BaseException) -> None:
        log.error("Необработанное исключение", exc_info=exc)
        if shown["busy"]:
            return
        shown["busy"] = True
        try:
            messagebox.showerror("Непредвиденная ошибка", f"Произошла ошибка:\n{exc}\n\nПодробности в data/log.txt.\n"
                                 "Программа продолжит работу.", parent=root)
        finally:
            shown["busy"] = False

    root.report_callback_exception = lambda et, ev, tb: report(ev)
    sys.excepthook = lambda et, ev, tb: report(ev)

    def thread_hook(args):
        if args.exc_value is not None:
            root.after(0, report, args.exc_value)

    threading.excepthook = thread_hook


class App(tk.Tk):
    def __init__(self, svc: Services | None = None):
        common.enable_high_dpi()
        super().__init__()
        common.install_context_menus(self)  # меню правой кнопки во всех текстовых полях
        self.svc = svc or Services()
        self.withdraw()  # показываем только после выбора положения — без «прыжка» окна
        self.title(f"{APP_NAME} {__version__}")
        common.apply_scaling(self)
        common.apply_theme(self)
        install_exception_handlers(self)
        self.ui = UiBridge(self)
        self.ctx = common.AppContext(self, self.svc, self.ui)
        self._normal_geom = ""

        self._build_menu()
        bottom = ttk.Frame(self)  # нижняя область: баннер над строкой состояния (баннер сам скрывается, если рекламы нет)
        bottom.pack(side="bottom", fill="x")
        line = ttk.Frame(bottom)
        line.pack(side="bottom", fill="x")
        ttk.Button(line, text="Обмен с ИИ", command=self.show_exchange).pack(side="right")
        ttk.Label(line, textvariable=self.ctx.status_var, anchor="w", relief="sunken").pack(side="left", fill="both", expand=True)
        self.exchange_window = None
        meter = ttk.Frame(bottom)
        meter.pack(side="bottom", fill="x")
        self.model_label = ttk.Label(meter, text="", anchor="w")
        self.model_label.pack(side="left", fill="x", expand=True, padx=4)
        self.reset_total_btn = ttk.Button(meter, text="⟲", width=2, command=self.reset_tokens)
        self.reset_total_btn.pack(side="right")
        self.tokens_label = ttk.Label(meter, text="")
        self.tokens_label.pack(side="right", padx=4)
        self.after(300, self._tick)
        self.banner = AdBanner(bottom, self.ctx)
        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=6, pady=6)

        self.watcher = bom.BomWatcher(self.svc.bom_config, lambda rep: self.ui.post(self._bom_report, rep))
        self.request_tab = RequestTab(self.nb, self.ctx)
        self.ctx.request_tab = self.request_tab
        self.bom_tab = BomTab(self.nb, self.ctx, self.watcher)
        self.prompts_tab = PromptsTab(self.nb, self.ctx)
        self.encoding_tab = EncodingTab(self.nb, self.ctx)
        self.ctx.open_in_encoding = self.open_in_encoding
        self.practicum_tab = PracticumTab(self.nb, self.ctx)
        for tab, name in ((self.request_tab, "Запрос"), (self.prompts_tab, "Промпты"), (self.practicum_tab, "Практикум"),
                          (AudioTab(self.nb, self.ctx), "Аудио/видео → текст"), (MarkdownTab(self.nb, self.ctx), "Markdown"),
                          (self.encoding_tab, "Кодировки"), (self.bom_tab, "BOM"),
                          (FilesTab(self.nb, self.ctx), "Файлы"), (PythonTab(self.nb, self.ctx), "Python")):
            self.nb.add(tab, text=name)
        try:
            self.nb.select(int(self.svc.settings.get("tab", 0)))
        except (tk.TclError, ValueError):
            pass

        self.minsize(720, 480)
        self._place_window()
        self.bind("<Configure>", self._remember_geometry)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.watcher.start()  # проверка BOM при старте (если включено), далее по таймеру
        self.after(6000, self._check_updates)
        self.after(500, self._show_pending_update_error)

    # ---------------------------------------------------------------- окно
    def _place_window(self) -> None:
        """По центру экрана при первом запуске; далее — как было при выходе (размер, положение, «развёрнуто»)."""
        s = self.svc.settings
        self.update_idletasks()
        geom = geometry.fit_geometry(s.get("window_geometry", ""), DEFAULT_SIZE, common.desktop_area(self))
        self.geometry(geom)
        self._normal_geom = geom
        self.deiconify()
        if s.get("window_zoomed"):
            try:
                self.state("zoomed")
            except tk.TclError:
                pass

    def _remember_geometry(self, event) -> None:
        if event.widget is self and self.state() == "normal":
            self._normal_geom = self.geometry()

    def _meter(self) -> None:
        """Модель и расход токенов внизу окна."""
        u = self.svc.usage

        def num(n: int) -> str:
            return f"{n:,}".replace(",", " ")
        self.tokens_label.configure(text=f"Токены за сеанс: {num(u.session)}   за всё время: {num(u.total)}")
        rt = self.ctx.request_tab
        try:
            p = rt.get_params()
            cls = self.svc.registry[p["provider"]]
            chosen = f"{cls.title} / {p['model'] or cls.default_model}"
        except Exception:  # noqa: BLE001 — поле на вкладке «Запрос» заполняют прямо сейчас
            chosen = "—"
        items = exchange.LOG.items()
        last = f"    Последний запрос: {items[-1].model}" if items else ""
        self.model_label.configure(text=f"Выбрана модель: {chosen}{last}")

    def _tick(self) -> None:
        self._meter()
        self.after(700, self._tick)

    def reset_tokens(self) -> None:
        if messagebox.askyesno("Счётчик токенов", "Обнулить счётчик «за всё время»?", parent=self):
            self.svc.usage.reset_total()
            self._meter()

    def show_exchange(self) -> None:
        """Одно окно: повторный вызов поднимает уже открытое."""
        w = self.exchange_window
        if w is not None and w.winfo_exists():
            w.deiconify()
            w.lift()
            return
        self.exchange_window = ExchangeWindow(self, self.ctx)

    def open_in_encoding(self, path) -> None:
        """Открыть файл на вкладке «Кодировки» и перейти на неё."""
        self.encoding_tab.load_file(path)
        self.nb.select(self.encoding_tab)

    def on_close(self) -> None:
        if not self.prompts_tab.confirm_discard():
            return
        s = self.svc.settings
        s.set("window_geometry", self._normal_geom or self.geometry())
        s.set("window_zoomed", self.state() == "zoomed")
        try:
            s.set("tab", self.nb.index(self.nb.select()))
        except tk.TclError:
            pass
        self.watcher.stop()
        self.ctx.save_settings()
        self.destroy()

    # ---------------------------------------------------------------- меню
    def _build_menu(self) -> None:
        m = tk.Menu(self)
        f = tk.Menu(m, tearoff=0)
        f.add_command(label="Настройки…", command=lambda: SettingsDialog(self, self.ctx).show())
        f.add_separator()
        f.add_command(label="Выход", command=self.on_close)
        m.add_cascade(label="Файл", menu=f)
        h = tk.Menu(m, tearoff=0)
        h.add_command(label="Проверить обновления", command=lambda: self._check_updates(manual=True))
        h.add_command(label="О программе", command=lambda: AboutDialog(self).show())
        m.add_command(label="Обмен с ИИ", command=self.show_exchange)
        m.add_cascade(label="Справка", menu=h)
        self.configure(menu=m)

    def _bom_report(self, rep: bom.BomReport) -> None:
        self.bom_tab.log_report(rep)

    # ---------------------------------------------------------------- обновления
    def _check_updates(self, manual: bool = False) -> None:
        s = self.svc.settings
        urls = [u for u in (s.get("update_url", ""), s.get("update_url2", "")) if str(u).strip()]
        hours = max(0.1, float(s.get("update_interval_hours", 6)))
        self.after(int(hours * 3600 * 1000), self._check_updates)  # следующая периодическая проверка
        if not urls:
            if manual:
                messagebox.showinfo("Обновления", "Адрес сервера обновлений не задан (Файл → Настройки).", parent=self)
            return

        def work():
            try:
                info = updater.check_and_download_any(urls, __version__, paths.start_dir(),
                                                     state_file=paths.data_dir() / "update_state.json")
                msg = (f"Обновление {info.version} скачано и будет применено при следующем запуске."
                       if info else "Установлена последняя версия.")
                self.ui.post(self._update_done, msg, manual)
            except Exception as e:  # noqa: BLE001
                log.info("Проверка обновлений: %s", e)
                if manual:
                    self.ui.post(self.ctx.error, e)

        threading.Thread(target=work, daemon=True, name="updater").start()

    def _update_done(self, msg: str, manual: bool) -> None:
        self.ctx.set_status(msg)
        if manual:
            messagebox.showinfo("Обновления", msg, parent=self)

    def _show_pending_update_error(self) -> None:
        f = paths.data_dir() / "update_error.txt"
        if f.exists():
            try:
                text = f.read_text(encoding="utf-8")
                f.unlink()
                messagebox.showwarning("Обновление не применено", text, parent=self)
            except OSError:
                pass
