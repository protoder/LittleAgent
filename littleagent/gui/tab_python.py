"""Вкладка «Python»: запуск программ из выбранной папки (venv, зависимости, запуск, тесты) вместо bat-файлов."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import pyrunner
from .common import AppContext, append_text, make_text, path_row, set_text
from .tasks import TaskBar


class PythonTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=8)
        self.ctx = ctx
        self.folder = tk.StringVar(value=ctx.svc.settings.get("py_folder", ""))
        path_row(self, ctx, self.folder, "Папка программы:", lambda: ctx.ask_dir("pyproj", "Папка с программой")).pack(fill="x")
        py = pyrunner.find_python()
        ttk.Label(self, foreground="gray", text="Python: " + (" ".join(py) if py else "не найден (установите Python или соберите с --with-python)")).pack(anchor="w", pady=(4, 0))
        row = ttk.Frame(self)
        row.pack(fill="x", pady=8)
        self.btns = []
        for text, cmd in (("Установить зависимости", self.install), ("Запустить", self.run), ("Тесты", self.tests)):
            b = ttk.Button(row, text=text, command=cmd)
            b.pack(side="left", padx=(0, 8))
            self.btns.append(b)
        self.stop_btn = ttk.Button(row, text="Остановить", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left")
        self.summary = ttk.Label(row, text="", font=("Segoe UI", 10, "bold"))
        self.summary.pack(side="left", padx=16)
        self.task = TaskBar(self, ctx)
        self.task.cancel_btn.pack_forget()  # «Остановить» — отдельная кнопка выше
        self.task.pack(fill="x")
        f, self.log = make_text(self, height=22, readonly=True, wrap="none")
        f.pack(fill="both", expand=True, pady=(6, 0))

    def _project(self) -> Path | None:
        p = Path(self.folder.get().strip().strip('"'))
        if not p.is_dir():
            messagebox.showinfo("Python", "Выберите существующую папку с программой.", parent=self.ctx.root)
            return None
        self.ctx.svc.settings.set("py_folder", str(p))
        return p

    def _start(self, func, done=None) -> None:
        proj = self._project()
        if proj is None:
            return
        set_text(self.log, "")
        self.summary.configure(text="")
        ui = self.ctx.ui

        def work(cancel, progress):
            return func(proj, lambda line: ui.post(append_text, self.log, line + "\n"), cancel)

        def finish(res):
            self.stop_btn.configure(state="disabled")
            if done:
                done(res)
            else:
                rc = res
                self.summary.configure(text="Завершено" if rc == 0 else ("Остановлено" if rc == -1 else f"Код возврата: {rc}"))

        def fail(exc):
            self.stop_btn.configure(state="disabled")
            self.ctx.error(exc)

        if self.task.run(work, finish, lock=self.btns, on_error=fail, on_cancel=lambda: self.stop_btn.configure(state="disabled"),
                         indeterminate=True, message="Выполняется…"):
            self.stop_btn.configure(state="normal")

    def install(self) -> None:
        self._start(pyrunner.install_deps)

    def run(self) -> None:
        self._start(pyrunner.run_main)

    def tests(self) -> None:
        def done(summary: pyrunner.TestSummary) -> None:
            self.summary.configure(text=summary.text(), foreground="#070" if summary.ok else "#b00")

        self._start(pyrunner.run_tests, done)

    def stop(self) -> None:
        self.task.cancel()
