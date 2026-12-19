"""Диалоги: ключ API, настройки, «О программе», выбор рекламы."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from version import APP_NAME, __version__

from .. import webagent
from ..errors import AgentError
from .common import AppContext, Dialog, get_text, make_text, set_text


class KeyDialog(Dialog):
    def __init__(self, parent, ctx: AppContext, provider: str):
        self.ctx, self.provider = ctx, provider
        self.var = tk.StringVar()
        super().__init__(parent, "Ключ API")

    def build(self, body):
        cls = self.ctx.svc.registry[self.provider]
        has = bool(self.ctx.svc.get_key(self.provider))
        ttk.Label(body, text=cls.key_label + ":").pack(anchor="w")
        ttk.Entry(body, textvariable=self.var, show="•", width=60).pack(fill="x", pady=6)
        ttk.Label(body, foreground="gray", wraplength=420, justify="left",
                  text=("Ключ уже сохранён. Оставьте поле пустым, чтобы не менять его. " if has else "")
                  + "Ключ хранится в Windows Credential Manager, не в файлах и не в журнале.").pack(anchor="w")
        if has:
            ttk.Button(body, text="Удалить сохранённый ключ", command=self._delete).pack(anchor="w", pady=(8, 0))

    def _delete(self):
        self.ctx.svc.set_key(self.provider, "")
        self.result = "deleted"
        self.destroy()

    def apply(self):
        v = self.var.get().strip()
        if v:
            self.ctx.svc.set_key(self.provider, v)
            self.result = "saved"
        return True


class AccountsDialog(Dialog):
    """Несколько аккаунтов одного провайдера: по полю на ключ, запросы идут по ним по очереди."""

    def __init__(self, parent, ctx: AppContext, provider: str):
        self.ctx, self.provider = ctx, provider
        self.vars: dict[int, tk.StringVar] = {}
        self.remove: dict[int, tk.BooleanVar] = {}
        super().__init__(parent, "Аккаунты и ключи API")

    def build(self, body):
        svc = self.ctx.svc
        cls = svc.registry[self.provider]
        saved = {n for n, _k in svc.get_accounts(self.provider)}
        ttk.Label(body, wraplength=640, justify="left",
                  text=f"{cls.title}: до {cls.max_keys} ключей. Запросы идут по очереди: первый к первому аккаунту, второй ко второму "
                       "и так по кругу. Пустое поле оставляет сохранённый ключ без изменений.").pack(anchor="w")
        grid = ttk.Frame(body)
        grid.pack(fill="x", pady=6)
        half = (cls.max_keys + 1) // 2
        for n in range(1, cls.max_keys + 1):
            row, col = (n - 1) % half, (n - 1) // half * 3
            self.vars[n], self.remove[n] = tk.StringVar(), tk.BooleanVar()
            ttk.Label(grid, text=f"{n}{' ✔' if n in saved else ''}", width=4).grid(row=row, column=col, sticky="w", pady=1)
            ttk.Entry(grid, textvariable=self.vars[n], show="•", width=30).grid(row=row, column=col + 1, sticky="we")
            box = ttk.Checkbutton(grid, text="удалить", variable=self.remove[n])
            box.grid(row=row, column=col + 2, padx=(4, 14))
            if n not in saved:
                box.configure(state="disabled")
        ttk.Label(body, foreground="gray", wraplength=640, justify="left",
                  text="✔ — ключ сохранён. Ключи хранятся в Windows Credential Manager. Лимит Google считается на проект: "
                       "два ключа одного проекта его не увеличивают. Условия Google запрещают обходить лимиты.").pack(anchor="w")

    def apply(self):
        for n, var in self.vars.items():
            value = var.get().strip()
            if value or self.remove[n].get():
                self.ctx.svc.set_key(self.provider, value, n)
                self.result = "saved"
        return True


class SettingsDialog(Dialog):
    FIELDS = [
        ("request_timeout", "Таймаут запроса, с", int),
        ("retries", "Автоповторов при 429, 502 и сбоях сети (0 — выключить)", int),
        ("rate_limit_retries", "Повторов при «слишком много запросов» (429)", int),
        ("rate_limit_delay", "Первая пауза при 429, с (далее удваивается, до 60)", int),
        ("threads", "Потоков в серии (по умолчанию)", int),
        ("ads_url", "Адрес источника рекламы", str),
        ("ads_click_url", "Адрес отправки кликов (пусто — <источник>/click)", str),
        ("ads_height", "Высота баннера, px", int),
        ("update_url", "Обновление: основной адрес (архив с LittleAgent.exe и update.json)", str),
        ("update_url2", "Обновление: запасной адрес (архив)", str),
        ("update_interval_hours", "Проверять обновления каждые, ч", float),
        ("gigachat_scope", "GigaChat: scope", str),
        ("gigachat_base_url", "GigaChat: адрес API", str),
        ("gigachat_oauth_url", "GigaChat: адрес OAuth", str),
    ]

    def __init__(self, parent, ctx: AppContext):
        self.ctx = ctx
        self.vars: dict[str, tk.StringVar] = {}
        self.use_ca = tk.BooleanVar(value=bool(ctx.svc.settings.get("use_russian_ca", False)))
        self.path = tk.StringVar(value=ctx.svc.settings.get("proxyapi_path", "unified"))
        super().__init__(parent, "Настройки")

    def build(self, body):
        s = self.ctx.svc.settings
        for i, (key, label, _t) in enumerate(self.FIELDS):
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=2)
            v = tk.StringVar(value=str(s.get(key, "")))
            self.vars[key] = v
            ttk.Entry(body, textvariable=v, width=52).grid(row=i, column=1, sticky="ew", padx=(8, 0), pady=2)
        r = len(self.FIELDS)
        ttk.Label(body, text="ProxyAPI: адрес (unified — единый API)").grid(row=r, column=0, sticky="w", pady=2)
        ttk.Combobox(body, textvariable=self.path, values=["unified", "openai", "openrouter"], state="readonly", width=20).grid(
            row=r, column=1, sticky="w", padx=(8, 0))
        ttk.Checkbutton(body, text="Использовать сертификат НУЦ Минцифры (проверять сертификат GigaChat)", variable=self.use_ca).grid(
            row=r + 1, column=0, columnspan=2, sticky="w")
        ttk.Label(body, foreground="gray", wraplength=520, justify="left",
                  text="Галочка снята: сертификат не нужен, соединение с GigaChat идёт без проверки сертификата сервера. "
                       "Включите её, положив корневой сертификат НУЦ Минцифры в папку certs/ (.pem/.crt/.cer) "
                       "или установив его в Windows: тогда сервер будет проверяться.").grid(
            row=r + 2, column=0, columnspan=2, sticky="w")
        body.columnconfigure(1, weight=1)

    def apply(self):
        s = self.ctx.svc.settings
        for key, label, typ in self.FIELDS:
            raw = self.vars[key].get().strip()
            try:
                val = typ(raw) if typ is not str else raw
            except ValueError:
                messagebox.showerror("Настройки", f"Неверное значение: «{label}».", parent=self)
                return False
            s.set(key, val)
        s.set("use_russian_ca", bool(self.use_ca.get()))
        s.set("proxyapi_path", self.path.get())
        self.ctx.save_settings()
        self.result = True
        return True


class AboutDialog(Dialog):
    def __init__(self, parent):
        super().__init__(parent, "О программе", ok_text="Закрыть", cancel_text="")

    def build(self, body):
        ttk.Label(body, text=APP_NAME, font=("Segoe UI", 16, "bold")).pack()
        ttk.Label(body, text=f"Версия {__version__}").pack(pady=4)
        ttk.Label(body, text="Работа с языковыми моделями, промптами, текстами и файлами.", wraplength=320,
                  justify="center").pack()


class AdPickDialog(Dialog):
    def __init__(self, parent, ads):
        self.ads = ads
        super().__init__(parent, "Выбрать рекламу", ok_text="Показать")

    def build(self, body):
        self.tree = ttk.Treeview(body, columns=("title", "desc"), show="headings", height=10, selectmode="browse")
        self.tree.heading("title", text="Название")
        self.tree.heading("desc", text="Описание")
        self.tree.column("title", width=200)
        self.tree.column("desc", width=360)
        for a in self.ads:
            self.tree.insert("", "end", iid=a.file, values=(a.title, a.description))
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.ok())

    def apply(self):
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Выбрать рекламу", "Выберите рекламу в списке.", parent=self)
            return False
        self.result = sel[0]
        return True


class NameDialog(Dialog):
    """Одно поле — имя. Если задан action(имя), он выполняется по «ОК»; AgentError остаётся в окне сообщением,
    чтобы поправить имя, не вводя его заново. result — то, что вернул action (или само имя), либо None."""

    def __init__(self, parent, title: str, label: str, initial: str = "", action=None, ok_text: str = "OK", note: str = ""):
        self.label, self.action, self.note = label, action, note
        self.var = tk.StringVar(value=initial)
        super().__init__(parent, title, ok_text=ok_text)

    def build(self, body):
        ttk.Label(body, text=self.label).pack(anchor="w")
        self.entry = ttk.Entry(body, textvariable=self.var, width=56)
        self.entry.pack(fill="x", pady=6)
        self.entry.bind("<Return>", lambda _e: self.ok())
        if self.note:
            ttk.Label(body, text=self.note, foreground="gray", wraplength=420, justify="left").pack(anchor="w")
        self.after(20, self.focus_entry)  # Dialog в конце сам забирает фокус, поэтому переводим его на поле чуть позже

    def focus_entry(self) -> None:
        try:
            self.entry.focus_set()
            self.entry.selection_range(0, "end")
            self.entry.icursor("end")
        except tk.TclError:
            pass

    def apply(self):
        try:
            self.result = self.action(self.var.get()) if self.action else self.var.get().strip()
        except AgentError as e:
            self.result = None
            messagebox.showerror(self.title(), str(e), parent=self)
            self.focus_entry()
            return False
        return True


class NewItemDialog(NameDialog):
    """Имя и место: куда добавить (список вариантов [(подпись, путь)]). action(имя, путь) → результат."""

    def __init__(self, parent, title: str, name_label: str, where_label: str, locations: list[tuple[str, Path]],
                 default: Path | None = None, action=None, ok_text: str = "Создать", note: str = ""):
        self.where_label, self.locations = where_label, locations
        self.where = tk.StringVar()
        self.default_index = next((i for i, (_l, p) in enumerate(locations) if default is not None and p == default), 0)
        super().__init__(parent, title, name_label, "", action, ok_text, note)

    def build(self, body):
        ttk.Label(body, text=self.where_label).pack(anchor="w")
        self.combo = ttk.Combobox(body, textvariable=self.where, values=[lbl for lbl, _p in self.locations],
                                  state="readonly", width=56)
        self.combo.pack(fill="x", pady=(2, 10))
        if self.locations:
            self.combo.current(self.default_index)
        super().build(body)  # поле имени, подсказка и перевод фокуса

    def apply(self):
        i = self.combo.current()
        if i < 0:
            messagebox.showinfo(self.title(), "Выберите, куда добавить.", parent=self)
            return False
        try:
            self.result = self.action(self.var.get(), self.locations[i][1])
        except AgentError as e:
            self.result = None
            messagebox.showerror(self.title(), str(e), parent=self)
            self.focus_entry()
            return False
        return True


class WebDialog(Dialog):
    """Доступ к интернету: как это работает, системный промпт режима (виден и правится здесь), лимиты и проверка поиска."""

    def __init__(self, parent, ctx: AppContext):
        self.ctx = ctx
        o = ctx.svc.web_options()
        self.steps, self.results, self.chars = tk.IntVar(value=o["max_steps"]), tk.IntVar(value=o["results"]), tk.IntVar(value=o["page_chars"])
        self.check_label: ttk.Label | None = None
        super().__init__(parent, "Доступ к интернету", ok_text="Сохранить")

    def build(self, body):
        ttk.Label(body, wraplength=700, justify="left", foreground="gray", text=(
            "Как это работает. Программа сама ищет в интернете (DuckDuckGo, Bing, Mojeek, запасной вариант — Википедия) и читает страницы, поэтому режим "
            "подходит любой модели. Модель просит об этом текстом (<search>запрос</search> или <open>адрес</open>), программа присылает "
            "результаты, и модель отвечает. Правила, по которым она это делает, — системный промпт ниже: его можно менять. "
            "Он добавляется после вашей системной инструкции. {max_steps} заменяется числом обращений.")).pack(anchor="w")
        ttk.Label(body, text="Системный промпт режима «Доступ к интернету»:").pack(anchor="w", pady=(8, 0))
        f, self.text = make_text(body, height=17)
        set_text(self.text, self.ctx.svc.settings.get("web_system_prompt", "") or webagent.DEFAULT_SYSTEM_PROMPT)
        f.pack(fill="both", expand=True)
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(8, 0))
        for label, var, lo, hi in (("Обращений за ответ:", self.steps, 1, 8), ("Результатов поиска:", self.results, 1, 10),
                                   ("Знаков страницы:", self.chars, 500, 30000)):
            ttk.Label(row, text=label).pack(side="left", padx=(0, 4))
            ttk.Spinbox(row, from_=lo, to=hi, textvariable=var, width=7).pack(side="left", padx=(0, 14))
        row2 = ttk.Frame(body)
        row2.pack(fill="x", pady=(8, 0))
        ttk.Button(row2, text="Вернуть исходный промпт", command=lambda: set_text(self.text, webagent.DEFAULT_SYSTEM_PROMPT)).pack(side="left")
        ttk.Button(row2, text="Проверить поиск", command=self.check).pack(side="left", padx=8)
        self.check_label = ttk.Label(row2, text="", wraplength=380, justify="left")
        self.check_label.pack(side="left")

    def check(self) -> None:
        self.check_label.configure(text="Проверяю…", foreground="gray")
        svc, ui = self.ctx.svc, self.ctx.ui

        def work():
            try:
                hits, engine = svc.make_web_tools().search("Python programming language")
                msg, ok = f"Работает: {engine}, найдено {len(hits)}. Первый: {hits[0].title[:50]}", True
            except AgentError as e:
                msg, ok = f"Поиск не работает: {e}", False
            ui.post(self._show_check, msg, ok)

        threading.Thread(target=work, daemon=True).start()

    def _show_check(self, msg: str, ok: bool) -> None:
        try:
            self.check_label.configure(text=msg, foreground="#070" if ok else "#b00")
        except tk.TclError:
            pass  # окно уже закрыто

    def apply(self):
        try:
            steps, results, chars = int(self.steps.get()), int(self.results.get()), int(self.chars.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Доступ к интернету", "Числа в настройках должны быть целыми.", parent=self)
            return False
        text = get_text(self.text).strip()
        if not text:
            messagebox.showerror("Доступ к интернету", "Системный промпт не может быть пустым. Нажмите «Вернуть исходный промпт».", parent=self)
            return False
        s = self.ctx.svc.settings
        s.set("web_system_prompt", "" if text == webagent.DEFAULT_SYSTEM_PROMPT.strip() else text)
        s.set("web_max_steps", max(1, min(8, steps)))
        s.set("web_results", max(1, min(10, results)))
        s.set("web_page_chars", max(500, min(30000, chars)))
        self.ctx.save_settings()
        self.result = True
        return True
