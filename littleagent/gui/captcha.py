"""Окно ручной проверки «вы не робот»: открыть адрес в браузере и повторить запрос или вставить текст выдачи."""
from __future__ import annotations

import tkinter as tk
import webbrowser
from tkinter import ttk
from typing import Callable

from .common import copy_to_clipboard, get_text, make_text


class CaptchaWindow(tk.Toplevel):
    """done(None) — пропустить, done("") — повторить запрос, done(текст) — использовать вставленную выдачу."""

    def __init__(self, parent: tk.Misc, engine: str, url: str, done: Callable[["str | None"], None]):
        super().__init__(parent)
        self.title("Проверка «вы не робот»")
        self._done = done
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, wraplength=640, justify="left", text=(
            f"{engine} просит подтвердить, что вы не робот.\n1. Откройте адрес в браузере и пройдите проверку.\n"
            "2. Нажмите «Повторить запрос». Если программа снова получит проверку (она не видит cookie браузера), "
            "выделите всё на странице результатов (Ctrl+A), скопируйте (Ctrl+C), вставьте ниже и нажмите «Взять текст».")).pack(anchor="w")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=6)
        entry = ttk.Entry(row)
        entry.insert(0, url)
        entry.configure(state="readonly")
        entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Открыть в браузере", command=lambda: webbrowser.open(url)).pack(side="left", padx=4)
        ttk.Button(row, text="Копировать", command=lambda: copy_to_clipboard(parent, url)).pack(side="left")
        frame, self.text = make_text(body, height=10)
        frame.pack(fill="both", expand=True)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Повторить запрос", command=lambda: self.finish("")).pack(side="left")
        ttk.Button(buttons, text="Взять текст", command=lambda: self.finish(get_text(self.text).strip() or None)).pack(side="left", padx=6)
        ttk.Button(buttons, text="Пропустить", command=lambda: self.finish(None)).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", lambda: self.finish(None))
        self.lift()

    def finish(self, answer: "str | None") -> None:
        done, self._done = self._done, None
        if done:
            done(answer)
            self.destroy()
