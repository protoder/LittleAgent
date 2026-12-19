"""Вкладка «Запрос»: отправка запроса модели."""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk

from . import markdown
from .common import markdown_switch, AppContext, append_text, copy_to_clipboard, get_text, make_text, set_text
from .dialogs import AccountsDialog, KeyDialog, WebDialog
from .tasks import TaskBar


class RequestTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=8)
        self.ctx = ctx
        s = ctx.svc.settings
        reg = ctx.svc.registry
        self.title_to_id = {cls.title or pid: pid for pid, cls in reg.items()}
        self.id_to_title = {v: k for k, v in self.title_to_id.items()}

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Провайдер:").grid(row=0, column=0, sticky="w")
        self.provider_var = tk.StringVar(value=self.id_to_title.get(s.get("provider"), next(iter(self.title_to_id), "")))
        self.provider_cb = ttk.Combobox(top, textvariable=self.provider_var, values=list(self.title_to_id), state="readonly", width=34)
        self.provider_cb.grid(row=0, column=1, padx=6, sticky="w")
        ttk.Label(top, text="Модель:").grid(row=0, column=2, padx=(12, 0))
        self.model_var = tk.StringVar()
        self.model_cb = ttk.Combobox(top, textvariable=self.model_var, width=30)  # редактируемый список
        self.model_cb.grid(row=0, column=3, padx=6, sticky="w")
        self.refresh_btn = ttk.Button(top, text="↻", width=3, command=self.refresh_models)
        self.refresh_btn.grid(row=0, column=4)
        ttk.Button(top, text="Ключ API…", command=self.edit_key).grid(row=0, column=5, padx=6)
        self.key_label = ttk.Label(top, text="", foreground="gray")
        self.key_label.grid(row=0, column=6, sticky="w")

        row2 = ttk.Frame(self)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Label(row2, text="max_tokens:").pack(side="left")
        self.max_tokens = tk.IntVar(value=int(s.get("max_tokens", 1024)))
        ttk.Spinbox(row2, from_=1, to=128000, textvariable=self.max_tokens, width=8, command=self._save_params).pack(side="left", padx=6)
        ttk.Label(row2, text="Температура:").pack(side="left", padx=(16, 0))
        self.temp = tk.DoubleVar(value=round(float(s.get("temperature", 0.0)), 1))
        self._temp_busy = False
        self.scale = ttk.Scale(row2, from_=0.0, to=2.0, orient="horizontal", length=260, variable=self.temp, command=self._on_scale)
        self.scale.pack(side="left", padx=6)
        self.temp_label = ttk.Label(row2, text=f"{self.temp.get():.1f}", width=4)
        self.temp_label.pack(side="left")

        webrow = ttk.Frame(self)
        webrow.pack(fill="x", pady=(8, 0))
        self.web_var = tk.BooleanVar(value=bool(s.get("web_on", False)))
        ttk.Checkbutton(webrow, text="Доступ к интернету", variable=self.web_var, command=self._web_toggled).pack(side="left")
        ttk.Button(webrow, text="Правила и настройки…", command=self.edit_web).pack(side="left", padx=8)
        self.web_hint = ttk.Label(webrow, text="", foreground="gray")
        self.web_hint.pack(side="left")

        ttk.Label(self, text="Системная инструкция:").pack(anchor="w", pady=(8, 0))
        f1, self.system = make_text(self, height=3)
        f1.pack(fill="x")
        self.system.insert("1.0", s.get("system", ""))
        ttk.Label(self, text="Текст запроса:").pack(anchor="w", pady=(8, 0))
        f2, self.user = make_text(self, height=7)
        f2.pack(fill="both", expand=True)

        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=8)
        self.send_btn = ttk.Button(bar, text="Отправить", command=self.send)
        self.send_btn.pack(side="left")
        self.stream_var = tk.BooleanVar(value=bool(s.get("stream_responses", True)))
        ttk.Checkbutton(bar, text="По мере генерации", variable=self.stream_var, command=self._save_params).pack(side="left", padx=(8, 0))
        self.task = TaskBar(bar, ctx)
        self.task.pack(side="left", fill="x", expand=True, padx=8)

        answer_head = ttk.Frame(self)
        answer_head.pack(fill="x")
        ttk.Label(answer_head, text="Ответ:").pack(side="left")
        markdown_switch(answer_head, ctx, lambda: [self.answer]).pack(side="right")
        f3, self.answer = make_text(self, height=10, readonly=True, xscroll=True)
        f3.pack(fill="both", expand=True)
        self.weblog_label = ttk.Label(self, text="Ход поиска в интернете:")
        f4, self.weblog = make_text(self, height=4, readonly=True)
        foot = ttk.Frame(self)
        foot.pack(fill="x", pady=(6, 0))
        self.info = ttk.Label(foot, text="")
        self.info.pack(side="left")
        ttk.Button(foot, text="Копировать ответ", command=lambda: copy_to_clipboard(ctx.root, markdown.source_of(self.answer))).pack(side="right")

        self.provider_cb.bind("<<ComboboxSelected>>", lambda e: self._provider_changed())
        self.model_cb.bind("<<ComboboxSelected>>", lambda e: self._model_changed())
        self.model_cb.bind("<FocusOut>", lambda e: self._model_changed())
        self.system.bind("<FocusOut>", lambda e: self._save_params())
        self._weblog_frame = f4
        self._web_toggled()
        self._refresh_models()

    # --- выбор провайдера и модели (запоминается)
    def provider_id(self) -> str:
        return self.title_to_id.get(self.provider_var.get(), "")

    def _refresh_models(self) -> None:
        pid = self.provider_id()
        cls = self.ctx.svc.registry.get(pid)
        if not cls:
            return
        self.model_cb.configure(values=cls.known_models)
        self.model_var.set(self.ctx.svc.settings.get_model(pid, cls.default_model))
        self._update_key_label()

    def refresh_models(self) -> None:
        """Запросить у провайдера актуальный список моделей (если провайдер это умеет)."""
        pid, svc = self.provider_id(), self.ctx.svc

        def work(cancel, progress):
            return svc.make_model(pid, None, cancel).list_models()

        def done(names):
            self.model_cb.configure(values=names)
            self.ctx.set_status(f"Список моделей обновлён: {len(names)}")

        self.task.run(work, done, lock=[self.refresh_btn], indeterminate=True, message="Запрос списка моделей…")

    def _provider_changed(self) -> None:
        self.ctx.svc.settings.set("provider", self.provider_id())
        self._refresh_models()
        self.ctx.save_settings()

    def _model_changed(self) -> None:
        pid = self.provider_id()
        if pid and self.model_var.get().strip():
            self.ctx.svc.settings.set_model(pid, self.model_var.get().strip())
            self.ctx.save_settings()

    def _update_key_label(self) -> None:
        pid = self.provider_id()
        count = len(self.ctx.svc.get_accounts(pid)) if pid else 0
        many = bool(pid) and self.ctx.svc.max_keys(pid) > 1
        self.key_label.configure(text=(f"аккаунтов: {count}" if many else "ключ задан") if count else "ключ не задан")

    def edit_key(self) -> None:
        if self.provider_id():
            dialog = AccountsDialog if self.ctx.svc.max_keys(self.provider_id()) > 1 else KeyDialog
            dialog(self, self.ctx, self.provider_id()).show()
            self._update_key_label()

    # --- температура: бегунок 0…2 с шагом 0,1, значение цифрой рядом
    def _on_scale(self, value) -> None:
        if self._temp_busy:
            return
        v = round(float(value) * 10) / 10
        self._temp_busy = True
        try:
            self.temp.set(v)
            self.temp_label.configure(text=f"{v:.1f}")
        finally:
            self._temp_busy = False
        self._save_params()

    def get_params(self) -> dict:
        try:
            mt = int(self.max_tokens.get())
        except (tk.TclError, ValueError):
            mt = 1024
        return {"provider": self.provider_id(), "model": self.model_var.get().strip(), "temperature": round(self.temp.get(), 1),
                "max_tokens": max(1, mt), "system": get_text(self.system)}

    def _save_params(self) -> None:
        p = self.get_params()
        s = self.ctx.svc.settings
        s.set("temperature", p["temperature"])
        s.set("max_tokens", p["max_tokens"])
        s.set("system", p["system"])
        s.set("stream_responses", bool(self.stream_var.get()))

    # --- доступ к интернету
    def _web_toggled(self) -> None:
        on = bool(self.web_var.get())
        self.ctx.svc.settings.set("web_on", on)
        self.web_hint.configure(text="модель сама просит поиск, программа ищет и читает страницы; ответ появится целиком" if on else "")
        if on:
            self.weblog_label.pack(anchor="w", before=self._weblog_anchor())
            self._weblog_frame.pack(fill="x", before=self._weblog_anchor())
        else:
            self.weblog_label.pack_forget()
            self._weblog_frame.pack_forget()

    def _weblog_anchor(self):
        return self.info.master  # строка с токенами и «Копировать ответ» — журнал поиска показывается над ней

    def edit_web(self) -> None:
        WebDialog(self, self.ctx).show()

    # --- отправка
    def send(self) -> None:
        p = self.get_params()
        user = get_text(self.user).strip()
        if not user:
            messagebox.showinfo("Запрос", "Введите текст запроса.", parent=self.ctx.root)
            return
        self._model_changed()
        self._save_params()
        svc, ui = self.ctx.svc, self.ctx.ui
        web = bool(self.web_var.get())
        stream = bool(self.stream_var.get()) and not web   # с интернетом ответ приходит целиком: сначала нужно закончить поиск
        markdown.clear(self.answer)
        set_text(self.weblog, "")
        self.info.configure(text="")

        def work(cancel, progress):
            t0 = time.monotonic()
            model = svc.make_model(p["provider"], p["model"], cancel)

            def on_retry(n, total, delay, err):  # 429/502/сеть: пауза и повтор, пользователь видит причину
                progress(0, 0, f"Повтор {n} из {total} через {delay:.0f} с: {str(err)[:48]}")

            if web:  # модель при необходимости просит поиск или страницу, программа выполняет и присылает текст
                agent = svc.make_web_agent(lambda s, u, t, m: model.chat_retry(s, u, t, m, on_retry=on_retry), cancel,
                                           on_event=lambda msg: progress(0, 0, msg))
                r = agent(p["system"], user, p["temperature"], p["max_tokens"])
            elif stream:  # куски текста попадают в окно по мере поступления
                r = model.chat_retry(p["system"], user, p["temperature"], p["max_tokens"], on_retry=on_retry,
                                     on_chunk=lambda piece: ui.post(append_text, self.answer, piece))
            else:
                r = model.chat_retry(p["system"], user, p["temperature"], p["max_tokens"], on_retry=on_retry)
            return r, time.monotonic() - t0

        def done(res):
            r, sec = res
            markdown.show(self.answer, r.text)
            if web:
                set_text(self.weblog, r.web_log or "Модель ответила сразу, обращений к интернету не было.")
            self.info.configure(text=f"Токенов: {r.tokens if r.tokens is not None else 'нет данных'}   Время: {sec:.1f} с")
            self.ctx.set_status("Ответ получен")

        def cancelled():  # уже полученная часть ответа остаётся на экране
            partial = get_text(self.answer)
            n = len(partial)
            markdown.show(self.answer, partial)
            self.ctx.set_status("Отменено" + (f", получено символов: {n}" if n else ""))

        self.task.run(work, done, lock=[self.send_btn], on_cancel=cancelled, indeterminate=True,
                      message="Ожидание ответа…")
