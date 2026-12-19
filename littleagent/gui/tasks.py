"""Фоновые задачи: интерфейс не подвисает; прогресс и отмена; безопасная доставка результата в UI-поток."""
from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from .. import tools_dl
from ..errors import CancelledError
from .common import AppContext

log = logging.getLogger("littleagent.tasks")


class UiBridge:
    """Рабочие потоки кладут вызовы в очередь; главный поток разбирает её по таймеру.
    (Вызывать root.after из чужих потоков небезопасно.)"""

    def __init__(self, root: tk.Misc):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self._poll()

    def post(self, fn: Callable, *args, **kwargs) -> None:
        self.q.put((fn, args, kwargs))

    def _poll(self) -> None:
        try:
            for _ in range(200):
                fn, a, k = self.q.get_nowait()
                try:
                    fn(*a, **k)
                except Exception:  # noqa: BLE001
                    log.exception("Ошибка в обработчике UI")
        except queue.Empty:
            pass
        try:
            self.root.after(40, self._poll)
        except tk.TclError:
            pass  # окно закрыто


class BackgroundTask:
    def __init__(self, ui: UiBridge, func: Callable, on_done=None, on_error=None, on_progress=None, on_cancel=None):
        self.ui, self.func = ui, func
        self.on_done, self.on_error, self.on_progress, self.on_cancel = on_done, on_error, on_progress, on_cancel
        self.cancel_event = threading.Event()
        self.running = False

    def start(self) -> None:
        self.running = True
        threading.Thread(target=self._run, name="task", daemon=True).start()

    def cancel(self) -> None:
        self.cancel_event.set()

    def _progress(self, done: int, total: int, msg: str = "") -> None:
        if self.on_progress:
            self.ui.post(self.on_progress, done, total, msg)

    def _run(self) -> None:
        try:
            res = self.func(self.cancel_event, self._progress)
        except CancelledError:
            self.ui.post(self._finish, self.on_cancel, ())
        except BaseException as e:  # noqa: BLE001
            self.ui.post(self._finish, self.on_error, (e,))
        else:
            self.ui.post(self._finish, self.on_done, (res,))

    def _finish(self, cb, args) -> None:
        self.running = False
        if cb:
            cb(*args)


class TaskBar(ttk.Frame):
    """Индикатор прогресса + кнопка «Отмена». run() блокирует переданные кнопки на время работы."""

    def __init__(self, parent: tk.Misc, ctx: AppContext):
        super().__init__(parent)
        self.ctx = ctx
        self.task: BackgroundTask | None = None
        self._lock: list = []
        self.bar = ttk.Progressbar(self, mode="determinate", maximum=100)
        self.bar.pack(side="left", fill="x", expand=True)
        self.label = ttk.Label(self, text="", width=34, anchor="w")
        self.label.pack(side="left", padx=6)
        self.cancel_btn = ttk.Button(self, text="Отмена", command=self.cancel, state="disabled")
        self.cancel_btn.pack(side="left")

    @property
    def running(self) -> bool:
        return bool(self.task and self.task.running)

    def cancel(self) -> None:
        if self.task:
            self.task.cancel()
            self.label.configure(text="Отмена…")

    def _progress(self, done: int, total: int, msg: str) -> None:
        if total:
            if str(self.bar.cget("mode")) != "determinate":
                self.bar.stop()
                self.bar.configure(mode="determinate")
            self.bar.configure(value=100.0 * done / total)
        if msg:
            self.label.configure(text=msg)

    def _end(self, text: str = "") -> None:
        self.bar.stop()
        self.bar.configure(mode="determinate", value=0)
        self.cancel_btn.configure(state="disabled")
        self.label.configure(text=text)
        for w in self._lock:
            w.configure(state="normal")

    def run(self, func: Callable, on_done: Callable, *, lock=(), indeterminate: bool = False, on_error=None,
            on_cancel=None, message: str = "") -> bool:
        if self.running:
            return False
        self._lock = list(lock)
        for w in self._lock:
            w.configure(state="disabled")
        self.cancel_btn.configure(state="normal")
        self.label.configure(text=message)
        if indeterminate:
            self.bar.configure(mode="indeterminate")
            self.bar.start(15)
        else:
            self.bar.configure(mode="determinate", value=0)

        def done(res):
            self._end("")
            on_done(res)

        def err(exc):
            self._end("")
            (on_error or self.ctx.error)(exc)

        def canc():
            self._end("Отменено")
            if on_cancel:
                on_cancel()

        self.task = BackgroundTask(self.ctx.ui, func, done, err, self._progress, canc)
        self.task.start()
        return True

    def offer_download(self, exc: Exception, retry: Callable[[], None]) -> bool:
        """Если не найдена утилита (ffmpeg/pandoc) — предложить скачать в tools/ и повторить действие."""
        if not isinstance(exc, tools_dl.ToolMissing):
            return False
        if not messagebox.askyesno("Не найдена утилита", f"{exc}\n\nСкачать {exc.tool} в папку tools/ сейчас?",
                                   parent=self.ctx.root):
            return True
        name = exc.tool

        def work(cancel, progress):
            return tools_dl.download_tool(name, cancel=cancel, progress=lambda d, t: progress(d, t, f"Скачивание {name}…"))

        self.run(work, lambda p: (self.ctx.set_status(f"{name} скачан: {p}"), retry()), message=f"Скачивание {name}…")
        return True
