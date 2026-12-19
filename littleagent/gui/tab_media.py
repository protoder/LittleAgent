"""Вкладки «Аудио/видео → текст» и «Markdown → DOCX/PDF»."""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import convert, transcribe
from ..errors import AgentError
from .common import AppContext, append_text, get_text, make_text, open_in_explorer, path_row, set_text
from .tasks import TaskBar

MEDIA_TYPES = (("Аудио и видео", "*.mp3 *.wav *.m4a *.aac *.ogg *.flac *.mp4 *.mkv *.avi *.mov *.webm"), ("Все файлы", "*.*"))


class AudioTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=8)
        self.ctx = ctx
        self.path = tk.StringVar()
        self.lang = tk.StringVar(value="ru")
        path_row(self, ctx, self.path, "Файл:", lambda: ctx.open_file("media", "Аудио или видео", MEDIA_TYPES)).pack(fill="x")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=8)
        ttk.Label(row, text="Язык (ISO, например ru; пусто — автоопределение):").pack(side="left")
        ttk.Entry(row, textvariable=self.lang, width=6).pack(side="left", padx=6)
        self.start_btn = ttk.Button(row, text="Распознать", command=self.start)
        self.start_btn.pack(side="left", padx=12)
        self.save_btn = ttk.Button(row, text="Сохранить в txt…", command=self.save)
        self.save_btn.pack(side="left")
        self.task = TaskBar(self, ctx)
        self.task.pack(fill="x", pady=4)
        ttk.Label(self, text="Результат. Речь распознаётся на сервере ProxyAPI: звук отправляется туда, поэтому нужен ключ. На компьютере он только извлекается из файла.",
                  foreground="gray").pack(anchor="w")
        f, self.text = make_text(self, height=20)
        f.pack(fill="both", expand=True)

    def start(self) -> None:
        p = self.path.get().strip().strip('"')
        if not p:
            messagebox.showinfo("Аудио", "Выберите файл.", parent=self.ctx.root)
            return
        svc, lang = self.ctx.svc, self.lang.get().strip() or None

        def work(cancel, progress):
            tr = svc.make_transcriber()
            return transcribe.transcribe_media(p, tr, lang, cancel, progress)

        def done(text):
            set_text(self.text, text)
            self.ctx.set_status(f"Распознано символов: {len(text)}")

        def err(exc):
            if not self.task.offer_download(exc, self.start):
                self.ctx.error(exc)

        self.task.run(work, done, lock=[self.start_btn], on_error=err, message="Запуск…")

    def save(self) -> None:
        text = get_text(self.text)
        if not text.strip():
            return
        src = Path(self.path.get()) if self.path.get() else None
        out = self.ctx.save_file("media_out", "Сохранить текст", default=(src.stem + ".txt") if src else "text.txt",
                                 types=(("Текст", "*.txt"),), ext=".txt")
        if out:
            try:
                transcribe.save_text(text, out)
                self.ctx.set_status(f"Сохранено: {out}")
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))


class MarkdownTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=8)
        self.ctx = ctx
        self.path = tk.StringVar()
        path_row(self, ctx, self.path, "Файл Markdown:", lambda: ctx.open_file("md", "Markdown", (("Markdown", "*.md *.markdown *.txt"), ("Все файлы", "*.*")))).pack(fill="x")
        row = ttk.Frame(self)
        row.pack(fill="x", pady=8)
        self.docx_btn = ttk.Button(row, text="В DOCX", command=lambda: self.convert("docx"))
        self.docx_btn.pack(side="left")
        self.pdf_btn = ttk.Button(row, text="В PDF", command=lambda: self.convert("pdf"))
        self.pdf_btn.pack(side="left", padx=8)
        ttk.Label(row, text="Формулы $…$ и $$…$$ станут формулами Word. PDF — через Word (COM) или LibreOffice.", foreground="gray").pack(side="left", padx=8)
        self.task = TaskBar(self, ctx)
        self.task.pack(fill="x", pady=4)
        f, self.log = make_text(self, height=18, readonly=True)
        f.pack(fill="both", expand=True)

    def convert(self, kind: str) -> None:
        p = self.path.get().strip().strip('"')
        if not p:
            messagebox.showinfo("Markdown", "Выберите файл.", parent=self.ctx.root)
            return

        def work(cancel, progress):
            progress(0, 1, "Преобразование…")
            return convert.md_to_docx(p, cancel=cancel) if kind == "docx" else convert.md_to_pdf(p, cancel=cancel)

        def done(out):
            append_text(self.log, f"Готово: {out}\n")
            self.ctx.set_status(f"Создан {Path(out).name}")
            if messagebox.askyesno("Готово", f"Создан файл:\n{out}\n\nОткрыть папку?", parent=self.ctx.root):
                open_in_explorer(out)

        def err(exc):
            append_text(self.log, f"ОШИБКА: {exc}\n")
            if not self.task.offer_download(exc, lambda: self.convert(kind)):
                self.ctx.error(exc)

        self.task.run(work, done, lock=[self.docx_btn, self.pdf_btn], on_error=err, indeterminate=True, message="Преобразование…")
