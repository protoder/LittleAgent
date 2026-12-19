"""Окно «Обмен с ИИ»: список запросов и полный текст отправленного и полученного. Обновляется само."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .. import exchange
from ..errors import AgentError
from .common import AppContext, copy_to_clipboard, get_text, make_text, set_text


class ExchangeWindow(tk.Toplevel):
    def __init__(self, parent: tk.Misc, ctx: AppContext):
        super().__init__(parent)
        self.ctx = ctx
        self.title("Обмен с ИИ")
        self.geometry("900x640")
        bar = ttk.Frame(self, padding=(8, 8, 8, 0))
        bar.pack(fill="x")
        ttk.Button(bar, text="Копировать", command=lambda: copy_to_clipboard(ctx.root, get_text(self.detail))).pack(side="left")
        ttk.Button(bar, text="Сохранить всё…", command=self.save).pack(side="left", padx=6)
        ttk.Button(bar, text="Очистить", command=self.clear).pack(side="left")
        self.follow = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Показывать последний", variable=self.follow).pack(side="right")
        pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True, padx=8, pady=8)
        top = ttk.Frame(pw)
        pw.add(top, weight=1)
        self.tree = ttk.Treeview(top, columns=("n", "time", "model", "status", "start"), show="headings", height=8, selectmode="browse")
        for c, t, w in (("n", "№", 45), ("time", "Время", 75), ("model", "Модель", 190), ("status", "Статус", 110), ("start", "Начало запроса", 420)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        sb = ttk.Scrollbar(top, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.show())
        f, self.detail = make_text(pw, height=18, readonly=True)
        pw.add(f, weight=3)
        self.entries: dict[str, exchange.Entry] = {}
        self._seen = -1
        self._job = None
        self._poll()

    def refresh(self) -> None:
        self._seen = exchange.LOG.version
        items = exchange.LOG.items()
        keep = {str(e.n) for e in items}
        for iid in [i for i in self.entries if i not in keep]:
            self.tree.delete(iid)
            del self.entries[iid]
        for e in items:
            iid = str(e.n)
            start = " ".join(e.request.split("\n\n", 1)[-1].split())[:120]
            values = (e.n, e.time, e.model, e.status, start)
            if iid in self.entries:
                self.tree.item(iid, values=values)
            else:
                self.tree.insert("", "end", iid=iid, values=values)
                self.entries[iid] = e
        if items and self.follow.get():
            self.tree.selection_set(str(items[-1].n))
            self.tree.see(str(items[-1].n))
        self.show()

    def show(self) -> None:
        sel = self.tree.selection()
        e = self.entries.get(sel[0]) if sel else None
        text = exchange.format_entry(e) if e else "Здесь появятся сообщения, отправленные модели, и её ответы."
        if text != get_text(self.detail):
            set_text(self.detail, text)

    def _poll(self) -> None:
        if exchange.LOG.version != self._seen:
            self.refresh()
        self._job = self.after(700, self._poll)

    def clear(self) -> None:
        exchange.LOG.clear()
        self.refresh()

    def save(self) -> None:
        out = self.ctx.save_file("exchange", "Сохранить обмен с ИИ", default="обмен_с_ИИ.txt", types=(("Текст", "*.txt"),), ext=".txt")
        if out:
            try:
                Path(out).write_text(("\n\n" + "=" * 60 + "\n\n").join(map(exchange.format_entry, exchange.LOG.items())), encoding="utf-8")
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))

    def destroy(self) -> None:
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
        super().destroy()
