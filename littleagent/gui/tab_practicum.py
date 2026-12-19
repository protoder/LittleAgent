"""Вкладка «Практикум»: практические задания курса — список «урок / задание», запуск, проверка, ручные шаги, отчёт."""
from __future__ import annotations

import os
import re
import sys
import tkinter as tk
import urllib.parse
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

from .. import paths, textenc, tools_dl
from ..errors import AgentError
from ..practicum import artifacts, catalog, engine, notebook, prompt_edits, report, runners, vibe
from ..practicum.checks import CheckResult, describe
from ..practicum import text_tools as tt
from . import markdown
from .dialogs import WebDialog
from .common import markdown_switch, AppContext, SashGuard, ScrollFrame, append_text, copy_to_clipboard, get_text, make_text, open_in_explorer, set_text
from .tasks import TaskBar

ICON = {"experiment": "🧪", "calc": "🧮", "vibe": "💻"}
MAX_CORPUS_CHARS = 100_000


def open_path(p: Path) -> None:
    try:
        if sys.platform == "win32":
            os.startfile(str(p))  # type: ignore[attr-defined]
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(p)])
    except OSError:
        pass


class PracticumTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=6)
        self.ctx = ctx
        self.root_dir = paths.data_dir() / "practicum"
        self.task: dict | None = None
        self.run: engine.TaskRun | None = None
        self.run_dir: Path | None = None
        self.manual_state: dict = {}
        self.manual_widgets: dict = {}
        self.input_widgets: dict = {}
        self.answer_rows: dict[str, engine.Answer] = {}
        self.row_jobs: dict[str, tuple] = {}              # строка таблицы → (этап, вариант, номер запуска)
        self.prompt_ui: dict[str, dict] = {}              # редакторы промптов открытого задания: ключ → виджеты
        self.prompt_tabs: dict[str, tuple[str, list[str]]] = {}   # страница вкладки → (название, ключи её текстов)
        self.prompt_task: dict | None = None
        self._commit_job = None
        try:
            self.catalog = catalog.load_catalog()
        except AgentError as e:
            ttk.Label(self, text=str(e), foreground="#b00").pack(anchor="w")
            self.catalog = catalog.Catalog({}, [])
            return
        self.edits = prompt_edits.PromptEdits(self.root_dir / prompt_edits.FILE_NAME, self.catalog.tasks)

        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True)
        self.sash = SashGuard(pw, fraction=0.34, lo=300, hi=460)
        left = ttk.Frame(pw)
        pw.add(left, weight=1)
        ttk.Label(left, text=f"Практические задания курса: {len(self.catalog.tasks)}").pack(anchor="w")
        ttk.Label(left, text="🧪 эксперимент  🧮 расчёт  💻 вайбкодинг  ✔ выполнялось", foreground="gray").pack(side="bottom", anchor="w")
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse")
        self.tree.column("#0", width=470, minwidth=470, stretch=False)   # названия заданий длинные: не обрезаем, а прокручиваем
        sb = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        xsb = ttk.Scrollbar(left, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=sb.set, xscrollcommand=xsb.set)
        xsb.pack(side="bottom", fill="x")
        sb.pack(side="right", fill="y")  # раньше дерева, иначе широкий столбец вытесняет полосу за край
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        right = ttk.Frame(pw)
        pw.add(right, weight=3)
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill="both", expand=True)
        self.page_task = ScrollFrame(self.nb)       # страница с прокруткой: задание с несколькими полями ввода не помещается целиком
        self.task_body = self.page_task.body
        self.page_res = ttk.Frame(self.nb, padding=6)
        self.page_manual = ttk.Frame(self.nb, padding=6)
        self.page_report = ttk.Frame(self.nb, padding=6)
        for p, t in ((self.page_task, "Задание"), (self.page_res, "Результаты"), (self.page_manual, "Ручные шаги"), (self.page_report, "Отчёт")):
            self.nb.add(p, text=t)
        self._build_results()
        self._build_report()
        self._fill_tree()
        self.nb.bind("<<NotebookTabChanged>>", lambda _e: self._tab_changed())

    def _tab_changed(self) -> None:
        """Число запусков могли изменить на «Задании»: список запросов строится заново."""
        if self.task and not self.task_bar_running() and str(self.nb.select()) == str(self.page_res):
            self._refresh_results()

    # ------------------------------------------------------------------ дерево
    def _mark(self, t: dict) -> str:
        return "✔ " if report.latest_run_dir(self.root_dir, t["id"]) else ""

    def _fill_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for chapter, lessons in self.catalog.grouped():
            cid = self.tree.insert("", "end", iid=f"ch{chapter}", text=f"Глава {chapter}", open=True)
            for ln, title, tasks in lessons:
                lid = self.tree.insert(cid, "end", iid=f"ls{chapter}.{ln}", text=f"Урок {chapter}.{ln}. {title}", open=True)
                for t in tasks:
                    self.tree.insert(lid, "end", iid=t["id"], text=f"{self._mark(t)}{ICON.get(t['kind'], '')} {catalog.task_label(t).capitalize()} — {t['title']}")

    def _refresh_mark(self) -> None:
        if self.task:
            try:
                self.tree.item(self.task["id"], text=f"{self._mark(self.task)}{ICON.get(self.task['kind'], '')} "
                                                      f"{catalog.task_label(self.task).capitalize()} — {self.task['title']}")
            except tk.TclError:
                pass

    def _on_select(self, _e=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        try:
            task = self.catalog.get(sel[0])
        except KeyError:
            return  # выбрана глава или урок
        if self.task and self.task_bar_running():
            if self.task is not task:
                messagebox.showinfo("Практикум", "Дождитесь окончания выполнения или нажмите «Отмена».", parent=self.ctx.root)
                self.tree.selection_set(self.task["id"])
            return
        self._commit_prompts()
        self.task = task
        self.run, self.run_dir, self.manual_state = None, None, {}
        last = report.latest_run_dir(self.root_dir, task["id"])
        if last:
            try:
                import json
                self.run = engine.TaskRun.from_dict(json.loads((last / "run.json").read_text(encoding="utf-8")))
                self.run_dir, self.manual_state = last, dict(self.run.manual)
            except (OSError, ValueError, TypeError, KeyError):
                self.run = None
        self._build_task_page()
        self._build_manual_page()
        self._refresh_results()
        self._refresh_report()
        self.nb.select(self.page_task)

    def task_bar_running(self) -> bool:
        return any(bool(getattr(self, n, None) and getattr(self, n).running) for n in ("bar", "res_bar"))

    # ------------------------------------------------------------------ страница «Задание»
    def _build_task_page(self) -> None:
        t = self.task
        for w in self.task_body.winfo_children():
            w.destroy()
        p = self.task_body
        ttk.Label(p, text=t["title"], font=("Segoe UI", 12, "bold"), wraplength=720, justify="left").pack(anchor="w")
        ttk.Label(p, text=f"{catalog.lesson_label(t)} · {catalog.task_label(t)} · {catalog.KIND_TITLES.get(t['kind'], t['kind'])}",
                  foreground="gray").pack(anchor="w", pady=(0, 6))
        f, box = make_text(p, height=7, readonly=True)
        lines = [("Цель: " + t["goal"]) if t["goal"] else ""]
        if t["hypothesis"]:
            lines.append("Что проверяется (по курсу): " + t["hypothesis"])
        if t["course_steps"]:
            lines.append("\nЧто нужно сделать (из курса):\n" + t["course_steps"])
        if t["note"]:
            lines.append("\nПримечание: " + t["note"])
        if t["manual"]:
            todo = [m for m in t["manual"] if m["type"] != "open_artifact" or not m.get("howto")]
            lines.append("\nПроверить вручную:\n" + "\n".join("• " + m["text"] for m in todo))
        set_text(box, "\n".join(x for x in lines if x))
        f.pack(fill="x")
        self._build_prompt_editor(p)
        self.input_widgets = {}
        for spec in t.get("inputs", []):
            self._input_field(p, spec)
        row = ttk.Frame(p)
        row.pack(fill="x", pady=6)
        self.runs_var, self.temp_var = tk.StringVar(), tk.StringVar()
        self.judge_var = tk.BooleanVar(value=False)
        self.attempts_var = tk.StringVar(value=str(t.get("vibe", {}).get("max_attempts", 6)))
        self.lock: list = []
        if t["kind"] == "experiment":
            st = t["settings"]
            ttk.Label(row, text=f"Запусков на вариант (по заданию — {st.get('runs')}):").pack(side="left")
            ttk.Spinbox(row, from_=1, to=st.get("max_runs", 100), textvariable=self.runs_var, width=5).pack(side="left", padx=4)
            ttk.Label(row, text=f"Температура (по заданию — {st.get('temperature')}):").pack(side="left", padx=(12, 0))
            ttk.Entry(row, textvariable=self.temp_var, width=5).pack(side="left", padx=4)
            if any(c["type"] == "judge" for s in t["stages"] for a in s["arms"] for c in a["checks"]):
                ttk.Checkbutton(row, text="Оценка моделью-судьёй", variable=self.judge_var).pack(side="left", padx=12)
            self.web_var = tk.BooleanVar(value=bool(st.get("web_default")))  # обычно выключено: курс сравнивает ответы без поиска
            if any(a.get("web") for s in t["stages"] for a in s["arms"]):
                wrow = ttk.Frame(p)
                wrow.pack(fill="x", pady=(0, 6))
                ttk.Checkbutton(wrow, text="Дать доступ к интернету промптам с пометкой 🌐", variable=self.web_var).pack(side="left")
                ttk.Button(wrow, text="Правила и настройки…", command=lambda: WebDialog(self, self.ctx).show()).pack(side="left", padx=8)
            self.exec_btn = ttk.Button(p, text="Выполнить задание", command=self.execute)
            self.exec_btn.pack(anchor="w")
            self.lock = [self.exec_btn]
        elif t["kind"] == "calc":
            self.exec_btn = ttk.Button(p, text="Вычислить", command=self.calc)
            self.exec_btn.pack(anchor="w")
        else:
            ttk.Label(row, text="Попыток цикла:").pack(side="left")
            ttk.Spinbox(row, from_=1, to=12, textvariable=self.attempts_var, width=4).pack(side="left", padx=4)
            btns = ttk.Frame(p)
            btns.pack(fill="x")
            self.exec_btn = ttk.Button(btns, text="Запустить цикл вайбкодинга", command=self.vibe_loop)
            self.exec_btn.pack(side="left")
            self.mine_btn = ttk.Button(btns, text="Проверить мою программу…", command=self.check_mine)
            self.mine_btn.pack(side="left", padx=6)
            self.ref_btn = ttk.Button(btns, text="Самопроверка (эталонное решение)", command=self.check_reference)
            self.ref_btn.pack(side="left")
            self.lock = [self.exec_btn, self.mine_btn, self.ref_btn]
        self.bar = TaskBar(p, self.ctx)
        self.bar.pack(fill="x", pady=6)
        self.status = ttk.Label(p, text="", foreground="gray", wraplength=720, justify="left")
        self.status.pack(anchor="w")
        if self.run:
            self.status.configure(text=f"Загружен предыдущий запуск от {self.run.started} (папка: {self.run_dir}).")

    # ------------------------------------------------------------------ промпты задания (правка)
    @staticmethod
    def _short(text: str, n: int = 26) -> str:
        return text if len(text) <= n else text[:n - 1].rstrip() + "…"

    def _build_prompt_editor(self, parent) -> None:
        """Закладка на каждый промпт задания: текст можно править, исходный текст курса возвращается кнопкой."""
        t = self.task
        self.prompt_ui, self.prompt_tabs, self.prompt_task = {}, {}, t
        arms = [(s, a) for s in t.get("stages", []) for a in s["arms"]]
        vibe_spec = t.get("vibe")
        if not arms and not vibe_spec:
            return
        box = ttk.LabelFrame(parent, text="Промпты задания (можно править; правки сохраняются)", padding=4)
        box.pack(fill="x", pady=4)
        nb = ttk.Notebook(box)
        nb.pack(fill="both", expand=True)
        self.prompt_nb = nb
        many_stages = len(t["stages"]) > 1
        for n, (stage, arm) in enumerate(arms, 1):
            page = ttk.Frame(nb, padding=4)
            keys = [f"{stage['id']}/{arm['id']}/prompt"] + ([f"{stage['id']}/{arm['id']}/system"] if arm.get("system") else [])
            title = (f"{n}. {self._short(arm['label'])}" if len(arms) > 1 else self._short(arm["label"])) + (" 🌐" if arm.get("web") else "")
            nb.add(page, text=title)
            self.prompt_tabs[str(page)] = (title, keys)
            head = arm["label"] + (f" · {stage['title']}" if many_stages and stage.get("title") else "")
            ttk.Label(page, text=head, font=("Segoe UI", 9, "bold"), wraplength=720, justify="left").pack(anchor="w")
            if len(keys) == 2:
                self._prompt_field(page, keys[1], "Системная инструкция", 3)
            self._prompt_field(page, keys[0], "Текст промпта", 9, expand=True)
            self._prompt_footer(page, keys)
        if vibe_spec:
            page = ttk.Frame(nb, padding=4)
            nb.add(page, text="Задача для модели")
            self.prompt_tabs[str(page)] = ("Задача для модели", ["vibe/task_text"])
            self._prompt_field(page, "vibe/task_text", "Задача (текст запроса к модели)", 4, expand=True)
            ttk.Label(page, text="К задаче программа добавляет контракт автоматической проверки (его менять нельзя):",
                      foreground="gray").pack(anchor="w", pady=(4, 0))
            f, ro = make_text(page, height=4, readonly=True)
            set_text(ro, vibe_spec.get("contract", ""))
            f.pack(fill="x")
            self._prompt_footer(page, ["vibe/task_text"])
        self._refresh_prompt_marks()

    def _prompt_field(self, page, key: str, caption: str, height: int, expand: bool = False) -> None:
        ttk.Label(page, text=caption + ":").pack(anchor="w", pady=(4, 0))
        f, txt = make_text(page, height=height)
        set_text(txt, self.edits.get(self.prompt_task["id"], key))
        f.pack(fill="both" if expand else "x", expand=expand)
        txt.bind("<KeyRelease>", lambda _e, k=key: self._prompt_typed(k))
        txt.bind("<FocusOut>", lambda _e: self._commit_prompts())
        self.prompt_ui[key] = {"text": txt}
        if "{{" in self.edits.original_of(self.prompt_task["id"], key):
            ttk.Label(page, text="Фрагменты вида {{…}} программа заменяет сама (поля ввода и ответы прошлых шагов) — не удаляйте их.",
                      foreground="gray", wraplength=720, justify="left").pack(anchor="w")

    def _prompt_footer(self, page, keys: list[str]) -> None:
        row = ttk.Frame(page)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Вернуть исходный текст курса", command=lambda: self._prompt_reset(keys)).pack(side="left")
        mark = ttk.Label(row, text="", foreground="#a60")
        mark.pack(side="left", padx=8)
        for k in keys:
            self.prompt_ui[k]["mark"] = mark

    def _prompt_typed(self, key: str) -> None:
        """Пока печатаем: помечаем изменение сразу, а сохраняем на диск чуть позже, чтобы не писать файл на каждую букву."""
        self._refresh_prompt_marks(live=True)
        if self._commit_job is not None:
            try:
                self.after_cancel(self._commit_job)
            except tk.TclError:
                pass
        self._commit_job = self.after(600, self._commit_prompts)

    def _refresh_prompt_marks(self, live: bool = False) -> None:
        if not self.prompt_ui or self.prompt_task is None:
            return
        tid = self.prompt_task["id"]
        for page, (title, keys) in self.prompt_tabs.items():
            if live:  # по тексту в окне, ещё не сохранённому
                changed = [k for k in keys if get_text(self.prompt_ui[k]["text"]) != self.edits.original_of(tid, k)]
            else:
                changed = [k for k in keys if self.edits.is_modified(tid, k)]
            try:
                self.prompt_nb.tab(page, text=title + (" ✎" if changed else ""))
            except tk.TclError:
                continue
            self.prompt_ui[keys[0]]["mark"].configure(text="изменён: отличается от исходного текста курса" if changed else "")

    def _commit_prompts(self) -> None:
        """Сохраняет все правки открытого задания (вызывается и перед запуском, и при смене задания)."""
        if self._commit_job is not None:
            try:
                self.after_cancel(self._commit_job)
            except tk.TclError:
                pass
            self._commit_job = None
        t = self.prompt_task
        if t is None or not self.prompt_ui:
            return
        for key, ui in self.prompt_ui.items():
            try:
                text = get_text(ui["text"])
            except tk.TclError:  # виджет уже уничтожен
                continue
            if text != self.edits.get(t["id"], key):
                try:
                    self.edits.set(t["id"], key, text)
                except AgentError as e:
                    self.ctx.error(e)
                    return
        self._refresh_prompt_marks()

    def _prompt_reset(self, keys: list[str]) -> None:
        tid = self.prompt_task["id"]
        for k in keys:
            if self.edits.is_modified(tid, k) or get_text(self.prompt_ui[k]["text"]) != self.edits.original_of(tid, k):
                set_text(self.prompt_ui[k]["text"], self.edits.reset(tid, k))
        self._refresh_prompt_marks()
        self.ctx.set_status("Возвращён исходный текст промпта курса")

    def _check_prompts_not_empty(self) -> None:
        for s in self.task.get("stages", []):
            for a in s["arms"]:
                if not a["prompt"].strip():
                    raise AgentError(f"Промпт «{a['label']}» пуст. Впишите текст или верните исходный (кнопка под полем).")
        if "vibe" in self.task and not self.task["vibe"].get("task_text", "").strip():
            raise AgentError("Текст задачи для модели пуст. Впишите текст или верните исходный (кнопка под полем).")

    def _previous_result(self, spec: dict) -> str:
        """Значение поля из результата другого задания (например, описание стиля из 9.1.5)."""
        src = spec.get("from_task")
        folder = self.root_dir / src["task"] if src else None
        if folder is None or not folder.is_dir():
            return ""
        for run_dir in sorted((p for p in folder.iterdir() if p.is_dir()), reverse=True):
            try:
                text = (run_dir / src["file"]).read_text(encoding="utf-8-sig")
            except OSError:
                continue
            return (tt.extract_section(text, src["section"]) or text).strip()
        return ""

    def _input_field(self, parent, spec: dict) -> None:
        found = self._previous_result(spec)
        title = spec["label"]
        if found:
            spec = dict(spec, default=found)
            title += f" — взято из результата задания {spec['from_task']['task']}"
        box = ttk.LabelFrame(parent, text=title, padding=4)
        box.pack(fill="x", pady=2)
        kind = spec["type"]
        w: dict = {"kind": kind}
        if kind in ("memo", "file_or_memo"):
            f, txt = make_text(box, height=5)
            txt.insert("1.0", spec.get("default", ""))
            f.pack(fill="x")
            w["text"] = txt
            if kind == "file_or_memo":
                ttk.Button(box, text="Загрузить из файла…", command=lambda: self._load_into(txt)).pack(anchor="w", pady=(4, 0))
        elif kind == "file":
            var = tk.StringVar(value=spec.get("default", ""))
            r = ttk.Frame(box)
            r.pack(fill="x")
            ttk.Entry(r, textvariable=var).pack(side="left", fill="x", expand=True)
            ttk.Button(r, text="Обзор…", command=lambda: var.set(self.ctx.open_file("practicum_in", "Файл с текстом") or var.get())).pack(side="left", padx=4)
            w["var"] = var
        else:
            var = tk.StringVar(value=spec.get("default", ""))
            ttk.Entry(box, textvariable=var).pack(fill="x")
            w["var"] = var
        self.input_widgets[spec["name"]] = w

    def _load_into(self, txt: tk.Text) -> None:
        p = self.ctx.open_file("practicum_in", "Файл с текстом")
        if p:
            try:
                set_text(txt, textenc.read_text_auto(p)[0][:MAX_CORPUS_CHARS])
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось прочитать файл: {e}"))

    def _inputs(self) -> dict[str, str]:
        vals = {}
        for name, w in self.input_widgets.items():
            if "text" in w:
                vals[name] = get_text(w["text"]).strip()
            elif w["kind"] == "file":
                p = w["var"].get().strip().strip('"')
                if not p:
                    vals[name] = ""
                    continue
                if not Path(p).is_file():
                    raise AgentError(f"Файл не найден: {p}")
                text = textenc.read_text_auto(p)[0]
                if len(text) > MAX_CORPUS_CHARS:
                    text = text[:MAX_CORPUS_CHARS]
                    self.ctx.set_status(f"Файл большой — в запрос взяты первые {MAX_CORPUS_CHARS} символов.")
                vals[name] = text
            else:
                vals[name] = w["var"].get().strip()
        return vals

    # ------------------------------------------------------------------ выполнение
    def _params(self) -> dict:
        rt = self.ctx.request_tab
        if rt is None:
            raise AgentError("Не найдена вкладка «Запрос» с настройками модели.")
        return rt.get_params()

    def _new_dir(self) -> Path:
        return report.new_run_dir(self.root_dir, self.task["id"])

    def _call_factory(self, params: dict, cancel, progress):
        svc = self.ctx.svc
        model = svc.make_model(params["provider"], params["model"] or None, cancel)

        def on_retry(n, total, delay, err):
            progress(0, 0, f"Повтор {n} из {total} через {delay:.0f} с: {str(err)[:40]}")

        def call(system, prompt, temp, max_tokens):
            return model.chat_retry(system, prompt, temp, max_tokens, on_retry=on_retry)
        return model, call

    def _finish(self, run: engine.TaskRun, run_dir: Path, note: str = "") -> None:
        self.run, self.run_dir = run, run_dir
        self._refresh_results()
        self._build_manual_page()
        self._refresh_report()
        self._refresh_mark()
        self.status.configure(text=(note + " " if note else "") + f"Результаты сохранены в {run_dir}")
        self.ctx.set_status(f"Задание {self.task['id']} выполнено")
        self.nb.select(self.page_res)

    def run_selected(self) -> None:
        jobs = {self.row_jobs[i] for i in self.res_tree.selection() if i in self.row_jobs}
        if not jobs:
            messagebox.showinfo("Практикум", "Выберите запрос в таблице.", parent=self.ctx.root)
            return
        self.execute(only=jobs)

    def run_missing(self) -> None:
        good = {(a.stage, a.arm, a.index) for a in self.run.answers if a.error is None} if self.run else set()
        jobs = set(engine.planned_jobs(self.task, self._runs())) - good
        if not jobs:
            messagebox.showinfo("Практикум", "Все запросы уже выполнены успешно.", parent=self.ctx.root)
            return
        self.execute(only=jobs)

    def execute(self, only: set | None = None) -> None:
        if self.task_bar_running():
            return
        t = self.task
        try:
            self._commit_prompts()
            self._check_prompts_not_empty()
            inputs, params = self._inputs(), self._params()
            runs = int(self.runs_var.get()) if self.runs_var.get().strip() else None
            temp = float(self.temp_var.get().replace(",", ".")) if self.temp_var.get().strip() else None
        except (AgentError, ValueError) as e:
            self.ctx.error(e if isinstance(e, AgentError) else AgentError("Число запусков и температура должны быть числами."))
            return
        workers, use_judge, ui = int(self.ctx.svc.settings.get("threads", 3)), bool(self.judge_var.get()), self.ctx.ui
        use_web = bool(self.web_var.get()) and any(a.get("web") for s in t["stages"] for a in s["arms"])
        base = self.run if only is not None else None
        run_dir = self.run_dir if base is not None and self.run_dir else self._new_dir()
        manual = dict(self.manual_state)
        if only is None:
            self._clear_rows()

        def work(cancel, progress):
            model, call = self._call_factory(params, cancel, progress)
            judge = engine.make_judge(call) if use_judge else None
            web_call = self.ctx.svc.make_web_agent(call, cancel, on_event=lambda m: progress(0, 0, m)) if use_web else None
            run = engine.execute(t, inputs, call, model_name=f"{self.ctx.svc.provider_title(params['provider'])} / {model.model}",
                                 runs=runs, temperature=temp, workers=workers, judge=judge, web_call=web_call,
                                 on_answer=lambda a: ui.post(self._add_answer, a), cancel=cancel, progress=progress,
                                 only=only, base=base, keep_failed=True)
            run.manual = manual
            note = ""
            try:
                artifacts.save_artifacts(t, run, run_dir)
            except (ValueError, OSError) as e:
                note = f"Файл-результат не создан: {e}."
            report.save_run(t, run, run_dir)
            return run, note

        bar = self.bar if only is None else self.res_bar  # индикатор и «Отмена» — там, где нажата кнопка
        lock = [*self.lock, self.one_btn, self.failed_btn]

        def done(r) -> None:
            run, note = r
            failed = [a.error for a in run.answers if a.error]
            if failed:
                note = f"{note} Не выполнено запросов: {len(failed)} ({failed[0][:80]}). Их можно повторить на закладке «Результаты».".strip()
            self._finish(run, run_dir, note)

        bar.run(work, done, lock=lock, message="Запуск…")

    def calc(self) -> None:
        run, run_dir = runners.calc_run(self.task), self._new_dir()
        run.manual = dict(self.manual_state)
        report.save_run(self.task, run, run_dir)
        self._finish(run, run_dir)
        c = run.answers[0].checks[0]
        messagebox.showinfo("Расчёт", f"Результат: {run.answers[0].text}\n{describe(c)}", parent=self.ctx.root)

    def vibe_loop(self) -> None:
        t = self.task
        try:
            self._commit_prompts()
            self._check_prompts_not_empty()
            params = self._params()
            spec = dict(t["vibe"], max_attempts=max(1, int(self.attempts_var.get())))
        except (AgentError, ValueError) as e:
            self.ctx.error(e if isinstance(e, AgentError) else AgentError("Число попыток должно быть целым."))
            return
        run_dir, manual, ui = self._new_dir(), dict(self.manual_state), self.ctx.ui
        self.res_tree.delete(*self.res_tree.get_children())
        self.answer_rows.clear()

        def work(cancel, progress):
            model, call = self._call_factory(params, cancel, progress)
            ff = tools_dl.require_tool("ffmpeg") if spec["verifier"] == "cut_pauses" else None
            result = vibe.run_vibe(spec, call, run_dir / "vibe", temperature=t["settings"].get("temperature", 0.2),
                                   max_tokens=t["settings"].get("max_tokens", 6000), tools_dir=ff.parent if ff else None,
                                   cancel=cancel, progress=progress,
                                   on_attempt=lambda a: ui.post(self._add_attempt, a))
            run = runners.vibe_run(t, result, f"{self.ctx.svc.provider_title(params['provider'])} / {model.model}")
            run.manual = manual
            if result.final:
                (run_dir / "main.py").write_text(result.final.code, encoding="utf-8")
                notebook.write(run_dir / notebook.FILE_NAME, t, result.final.code, result.final.ok, result.final.message)
            report.save_run(t, run, run_dir)
            return run

        def err(exc):
            if not self.bar.offer_download(exc, self.vibe_loop):
                self.ctx.error(exc)

        self.bar.run(work, lambda r: self._finish(r, run_dir, "Итоговая программа — main.ipynb (и main.py) в папке результатов."),
                     lock=self.lock, on_error=err, message="Цикл вайбкодинга…")

    def save_notebook(self) -> None:
        if not (self.task and self.run and self.run.answers):
            return
        last = self.run.answers[-1]
        out = self.ctx.save_file("practicum_nb", "Сохранить блокнот", default=f"задание_{self.task['id']}.ipynb",
                                 types=(("Блокнот Jupyter", "*.ipynb"),), ext=".ipynb")
        if out:
            try:
                notebook.write(Path(out), self.task, last.text, bool(last.checks[0].passed), last.checks[0].note)
                self.ctx.set_status(f"Блокнот сохранён: {out}")
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))

    def _verify_file(self, script: Path, label: str) -> None:
        t = self.task
        wd = self.root_dir / t["id"] / "checks" / script.stem

        def work(cancel, progress):
            ff = tools_dl.require_tool("ffmpeg") if t["vibe"]["verifier"] == "cut_pauses" else None
            return vibe.check_program(t["vibe"], script, wd, tools_dir=ff.parent if ff else None, stop=cancel)

        def done(res):
            ok, msg, log = res
            markdown.show(self.answer_view, "", f"{label}: {'ПРОШЛА' if ok else 'НЕ ПРОШЛА'} автоматическую проверку.\n{msg}\n\nВывод программы:\n{log[-2500:]}")
            self.nb.select(self.page_res)
            self.ctx.set_status(f"{label}: {'проверка пройдена' if ok else 'проверка не пройдена'}")

        def err(exc):
            if not self.bar.offer_download(exc, lambda: self._verify_file(script, label)):
                self.ctx.error(exc)

        self.bar.run(work, done, lock=self.lock, on_error=err, indeterminate=True, message="Проверка программы…")

    def check_mine(self) -> None:
        p = self.ctx.open_file("practicum_prog", "Ваша программа", (("Python", "*.py"), ("Все файлы", "*.*")))
        if p:
            self._verify_file(Path(p), "Ваша программа")

    def check_reference(self) -> None:
        ref = catalog.courses_dir() / self.catalog.course.get("id", "308835") / "reference" / vibe.REFERENCE[self.task["vibe"]["verifier"]]
        if not ref.exists():
            self.ctx.error(AgentError(f"Эталонное решение не найдено: {ref}"))
            return
        self._verify_file(ref, "Эталонное решение")

    # ------------------------------------------------------------------ результаты
    def _build_results(self) -> None:
        panes = ttk.PanedWindow(self.page_res, orient="vertical")  # границу между списком и ответом можно двигать
        panes.pack(fill="both", expand=True)
        p, low = ttk.Frame(panes), ttk.Frame(panes)
        panes.add(p, weight=1)
        panes.add(low, weight=1)
        self.stats_view_frame, self.stats_view = make_text(p, height=5, readonly=True)
        self.tree_box = ttk.Frame(p)
        self.res_tree = ttk.Treeview(self.tree_box, columns=("arm", "run", "checks", "tok"), show="headings", height=5, selectmode="extended")
        for c, t, w in (("arm", "Вариант", 240), ("run", "Запуск", 60), ("checks", "Проверки", 360), ("tok", "Токены", 60)):
            self.res_tree.heading(c, text=t)
            self.res_tree.column(c, width=w, anchor="w", stretch=False)
        ysb = ttk.Scrollbar(self.tree_box, orient="vertical", command=self.res_tree.yview)
        xsb = ttk.Scrollbar(self.tree_box, orient="horizontal", command=self.res_tree.xview)
        self.res_tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
        xsb.pack(side="bottom", fill="x")
        ysb.pack(side="right", fill="y")
        self.res_tree.pack(side="left", fill="both", expand=True)
        self.tree_box.pack(fill="both", expand=True)
        self.res_tree.bind("<<TreeviewSelect>>", self._show_answer)
        actions = ttk.Frame(p)
        actions.pack(fill="x", pady=(4, 0))
        self.one_btn = ttk.Button(actions, text="Выполнить выбранный запрос", command=self.run_selected)
        self.one_btn.pack(side="left")
        self.failed_btn = ttk.Button(actions, text="Выполнить неудачные и пропущенные", command=self.run_missing)
        self.failed_btn.pack(side="left", padx=6)
        self.ipynb_btn = ttk.Button(actions, text="Сохранить ipynb…", command=self.save_notebook)
        self.ipynb_btn.pack(side="left")
        self.res_bar = TaskBar(p, self.ctx)
        self.res_bar.pack(fill="x", pady=(4, 0))
        head = ttk.Frame(low)
        head.pack(fill="x", pady=(6, 0))
        ttk.Label(head, text="Ответ и подробности проверок:").pack(side="left")
        markdown_switch(head, self.ctx, lambda: [self.answer_view]).pack(side="right")
        f, self.answer_view = make_text(low, height=8, readonly=True, xscroll=True)
        f.pack(fill="both", expand=True)

    @staticmethod
    def _marks(checks) -> str:
        parts = []
        for c in checks:
            if c.passed is True:
                parts.append(f"✔ {c.label}" + (f" ({c.note})" if c.note.startswith("получено") else ""))
            elif c.passed is False:
                parts.append(f"✘ {c.label}" + (f" ({c.note})" if c.note.startswith("получено") else ""))
            elif c.value is not None:
                parts.append(f"{c.label}: {c.value}")
        return "; ".join(parts)

    def _arm_label(self, a: engine.Answer) -> str:
        if self.task:
            for s in self.task["stages"]:
                for arm in s["arms"]:
                    if s["id"] == a.stage and arm["id"] == a.arm:
                        return arm["label"]
        return {"loop": "Попытка цикла", "result": "Расчёт"}.get(a.arm, a.arm)

    def _add_answer(self, a: engine.Answer) -> None:
        values = (self._arm_label(a), a.index, self._marks(a.checks) if a.error is None else "ошибка API: " + (a.error or "")[:60],
                  "" if a.tokens is None else a.tokens)
        job = (a.stage, a.arm, a.index)
        iid = next((i for i, j in self.row_jobs.items() if j == job), None)
        if iid is None:
            iid = self.res_tree.insert("", "end", values=values)
            self.row_jobs[iid] = job
        else:
            self.res_tree.item(iid, values=values)
        self.answer_rows[iid] = a
        need = 12 + 8 * len(str(values[2]))  # длинные проверки читаются горизонтальной прокруткой
        if need > int(self.res_tree.column("checks", "width") or 0):
            self.res_tree.column("checks", width=need)

    def _add_attempt(self, att: vibe.Attempt) -> None:
        a = engine.Answer("vibe", "loop", att.n, "", att.code, checks=[CheckResult("verify", "Автопроверка", "vibe", att.ok, None, att.message)])
        self._add_answer(a)

    def _show_stats(self) -> None:
        lines = report.statistics_lines(self.task, self.run) if self.run else []
        if self.run and self.run.model:
            lines = [f"Модель: {self.run.model}"] + lines
        if lines:
            set_text(self.stats_view, "\n".join(lines))
            self.stats_view.configure(height=min(len(lines), 5))
            self.stats_view_frame.pack(fill="x", pady=(0, 6), before=self.tree_box)
        else:
            self.stats_view_frame.pack_forget()

    def _refresh_results(self) -> None:
        self._show_stats()
        self._clear_rows()
        markdown.show(self.answer_view, "")
        experiment = bool(self.task and self.task["kind"] == "experiment")
        done = {(a.stage, a.arm, a.index): a for a in self.run.answers} if self.run else {}
        jobs = engine.planned_jobs(self.task, self._runs()) if experiment else []
        for job in jobs:  # все запросы задания: любой можно выполнить отдельно
            if job in done:
                self._add_answer(done.pop(job))
            else:
                label = self._arm_label(engine.Answer(*job))
                iid = self.res_tree.insert("", "end", values=(label, job[2], "не выполнялся", ""))
                self.row_jobs[iid] = job
        for a in done.values():
            self._add_answer(a)
        first = next((i for i in self.res_tree.get_children() if i in self.answer_rows), None)
        if first:  # сразу показываем первый выполненный запрос
            self.res_tree.selection_set(first)
            self.res_tree.see(first)
            self._show_answer()
        for button, on in ((self.one_btn, experiment), (self.failed_btn, experiment),
                           (self.ipynb_btn, bool(self.run and self.task and self.task["kind"] == "vibe"))):
            button.configure(state="normal" if on else "disabled")

    def _clear_rows(self) -> None:
        self.res_tree.delete(*self.res_tree.get_children())
        self.answer_rows.clear()
        self.row_jobs.clear()

    def _runs(self) -> int | None:
        try:
            return max(1, int(self.runs_var.get()))
        except (AttributeError, ValueError):
            return None

    def _show_answer(self, _e=None) -> None:
        sel = self.res_tree.selection()
        a = self.answer_rows.get(sel[0]) if sel else None
        if not a:
            if sel and sel[0] in self.row_jobs:
                markdown.show(self.answer_view, "", "Этот запрос ещё не выполнялся. Нажмите «Выполнить выбранный запрос».")
            return
        head = f"[{self._arm_label(a)}, запуск {a.index}]\n"
        if a.error:
            markdown.show(self.answer_view, "", head + "ОШИБКА: " + a.error)
            return
        notes = "\n".join("  " + describe(c) + (f" ({c.note})" if c.passed and c.note.startswith("получено") else "") for c in a.checks)
        kind = "программа" if a.stage == "vibe" else "ответ"
        web = f"\n\n--- интернет ---\n{a.web}" if a.web else ""
        top = f"{head}\nПроверки:\n{notes or '  —'}\n\n--- {kind} ---\n"
        if kind == "программа":
            markdown.show(self.answer_view, "", top + a.text + web)
        else:
            markdown.show(self.answer_view, a.text, top, web)

    # ------------------------------------------------------------------ ручные шаги
    def _build_manual_page(self) -> None:
        p = self.page_manual
        for w in p.winfo_children():
            w.destroy()
        self.manual_widgets = {}
        if not self.task or not self.task["manual"]:
            ttk.Label(p, text="Ручных шагов у этого задания нет.", foreground="gray").pack(anchor="w")
            return
        files = [m for m in self.task["manual"] if m["type"] == "open_artifact"]
        for m in self.task["manual"]:
            if m["type"] == "open_artifact":
                self._file_row(p, m, many=len(files) > 1, first=m is files[0])
                continue
            box = ttk.LabelFrame(p, text=m["text"], padding=4)
            box.pack(fill="x", pady=3)
            self._manual_widget(box, m)
        if self.manual_widgets:
            ttk.Button(p, text="Сохранить ответы", command=self.save_manual).pack(anchor="w", pady=6)

    def _manual_widget(self, box, m: dict) -> None:
        saved = self.manual_state.get(m["id"])
        kind = m["type"]
        if kind == "text":
            f, t = make_text(box, height=3)
            t.insert("1.0", saved or "")
            f.pack(fill="x")
            t.bind("<FocusOut>", lambda e: self.save_manual(quiet=True))
            self.manual_widgets[m["id"]] = ("text", t)
        elif kind == "int":
            var = tk.StringVar(value="" if saved is None else str(saved))
            ttk.Spinbox(box, from_=m.get("min", 0), to=m.get("max", 100), textvariable=var, width=6).pack(anchor="w")
            self.manual_widgets[m["id"]] = ("var", var)
        elif kind == "choice":
            var = tk.StringVar(value=saved or "")
            ttk.Combobox(box, textvariable=var, values=m["options"], state="readonly", width=40).pack(anchor="w")
            self.manual_widgets[m["id"]] = ("var", var)
        elif kind == "check":
            var = tk.BooleanVar(value=bool(saved))
            ttk.Checkbutton(box, text="выполнено", variable=var).pack(anchor="w")
            self.manual_widgets[m["id"]] = ("bool", var)
        elif kind == "evaluate":
            ttk.Label(box, text="Исправленный текст:").pack(anchor="w")
            f, t = make_text(box, height=6)
            t.insert("1.0", (saved or {}).get("text", ""))
            f.pack(fill="x")
            self.eval_btn = ttk.Button(box, text=m.get("label", "Оценить в новом чате"), command=lambda: self._evaluate(m, t, ans))
            self.eval_btn.pack(anchor="w", pady=3)
            f2, ans = make_text(box, height=5, readonly=True)
            set_text(ans, (saved or {}).get("answer", ""))
            f2.pack(fill="x")
            self.manual_widgets[m["id"]] = ("eval", (t, ans))
        elif kind == "search_list":
            lb = tk.Listbox(box, height=6, selectmode="extended")
            lb.pack(fill="x")
            for item in self._list_items(m):
                lb.insert("end", item)
            r = ttk.Frame(box)
            r.pack(fill="x", pady=3)
            ttk.Button(r, text="Искать выбранные в Google Scholar", command=lambda: self._search_selected(lb, m, "https://scholar.google.com/scholar?q=")).pack(side="left")
            ttk.Button(r, text="В Яндексе", command=lambda: self._search_selected(lb, m, "https://yandex.ru/search/?text=")).pack(side="left", padx=6)
            ttk.Label(r, text=f"Выберите {m.get('count', 3)} записи").pack(side="left")
            self.manual_widgets[m["id"]] = ("list", lb)
        elif kind == "search":
            r = ttk.Frame(box)
            r.pack(fill="x")
            ttk.Button(r, text="Яндекс", command=lambda: self._search_text(m, "https://yandex.ru/search/?text=")).pack(side="left")
            ttk.Button(r, text="Google", command=lambda: self._search_text(m, "https://www.google.com/search?q=")).pack(side="left", padx=6)
            var = tk.BooleanVar(value=bool(saved))
            ttk.Checkbutton(r, text="проверено", variable=var).pack(side="left", padx=6)
            self.manual_widgets[m["id"]] = ("bool", var)

    def _file_row(self, parent, m: dict, many: bool, first: bool) -> None:
        """Файл-результат: пояснение (если есть) и кнопки."""
        if m.get("howto"):
            hint = ttk.Label(parent, text=m["howto"], wraplength=500, justify="left")
            hint.pack(fill="x", pady=(4, 2))
            hint.bind("<Configure>", lambda e, w=hint: w.configure(wraplength=max(200, e.width - 4)))
        r = ttk.Frame(parent)
        r.pack(fill="x", pady=(0, 6))
        ttk.Button(r, text=f"Открыть {m['file']}" if many else "Открыть файл",
                   command=lambda: self._open_artifact(m)).pack(side="left")
        if first:
            ttk.Button(r, text="Папка", command=lambda: self.run_dir and open_in_explorer(self.run_dir)).pack(side="left", padx=6)
        if m.get("fix_encoding"):
            ttk.Button(r, text="Исправить кодировку", command=lambda: self._fix_encoding(m)).pack(side="left", padx=6)

    def _fix_encoding(self, m: dict) -> None:
        p = self._artifact_path(m)
        if p is None:
            messagebox.showinfo("Файл", "Файл ещё не создан: выполните задание.", parent=self.ctx.root)
            return
        self.ctx.open_in_encoding(p)

    def _evaluate(self, m: dict, text_w: tk.Text, ans_w: tk.Text) -> None:
        text = get_text(text_w).strip()
        if not text:
            messagebox.showinfo("Оценка", "Вставьте исправленный текст.", parent=self.ctx.root)
            return
        try:
            params = self._params()
        except AgentError as e:
            self.ctx.error(e)
            return
        prompt = m["prompt"].replace("{{text}}", text)

        def work(cancel, progress):
            _, call = self._call_factory(params, cancel, progress)
            return call("", prompt, 0.0, 800).text

        def done(answer):
            set_text(ans_w, answer)
            self.save_manual(quiet=True)
            self.ctx.set_status("Повторная оценка получена")

        self.rbar.run(work, done, lock=[self.eval_btn], indeterminate=True, message="Оценка в новом чате…")

    def _answer_text(self, arm: str, source: str = "text") -> str:
        if not self.run:
            return ""
        for s in self.task["stages"]:
            if any(a["id"] == arm for a in s["arms"]):
                a = self.run.first_ok(s["id"], arm)
                if a:
                    if source == "rtf_text":
                        return tt.rtf_to_text(artifacts.pick_content(a.text, "rtf_or_text"))
                    return a.text
        return ""

    def _list_items(self, m: dict) -> list[str]:
        txt = self._answer_text(m["arm"])
        return [re.sub(r"^\s*(?:\d+[.)]|[-*•–—])\s+", "", ln).strip() for ln in txt.splitlines()
                if re.match(r"^\s*(?:\d+[.)]|[-*•–—])\s+\S", ln)]

    def _search_selected(self, lb: tk.Listbox, m: dict, base: str) -> None:
        items = [lb.get(i) for i in lb.curselection()]
        if not items:
            messagebox.showinfo("Поиск", "Сначала выберите записи в списке (список появляется после выполнения задания).", parent=self.ctx.root)
            return
        for it in items[: m.get("count", 3)]:
            webbrowser.open(base + urllib.parse.quote(it))

    def _search_text(self, m: dict, base: str) -> None:
        txt = self._answer_text(m["arm"], m.get("source", "text")).strip()
        if not txt:
            messagebox.showinfo("Поиск", "Ответа ещё нет — сначала выполните задание.", parent=self.ctx.root)
            return
        webbrowser.open(base + urllib.parse.quote(re.sub(r"\s+", " ", txt)[:200]))

    def _artifact_path(self, m: dict) -> Path | None:
        return (self.run_dir / m["file"]) if self.run_dir and (self.run_dir / m["file"]).exists() else None

    def _open_artifact(self, m: dict) -> None:
        p = self._artifact_path(m)
        if p is None:
            messagebox.showinfo("Файл", "Файл ещё не создан: выполните задание.", parent=self.ctx.root)
            return
        open_path(p)

    def save_manual(self, quiet: bool = False) -> None:
        for mid, (kind, w) in self.manual_widgets.items():
            if kind == "text":
                self.manual_state[mid] = get_text(w).strip()
            elif kind in ("var", "bool"):
                v = w.get()
                self.manual_state[mid] = v
            elif kind == "list":
                self.manual_state[mid] = [w.get(i) for i in w.curselection()]
            elif kind == "eval":
                self.manual_state[mid] = {"text": get_text(w[0]).strip(), "answer": get_text(w[1]).strip()}
        if self.run is not None and self.run_dir is not None:
            self.run.manual = dict(self.manual_state)
            self._store_conclusion()
            try:
                report.save_run(self.task, self.run, self.run_dir)
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))
                return
            self._refresh_report(reload_conclusion=False)
        if not quiet:
            self.ctx.set_status("Ответы на ручные шаги сохранены")

    # ------------------------------------------------------------------ отчёт
    def _build_report(self) -> None:
        p = self.page_report
        self.question_label = ttk.Label(p, text="", wraplength=760, justify="left")
        self.question_label.pack(anchor="w", pady=(0, 4))
        bar = ttk.Frame(p)
        bar.pack(fill="x")
        ttk.Button(bar, text="Обновить", command=self._refresh_report).pack(side="left")
        ttk.Button(bar, text="Копировать", command=lambda: copy_to_clipboard(self.ctx.root, self._full_report())).pack(side="left", padx=6)
        ttk.Button(bar, text="Сохранить как…", command=self.save_report_as).pack(side="left")
        ttk.Button(bar, text="Папка", command=lambda: self.run_dir and open_in_explorer(self.run_dir)).pack(side="left", padx=6)
        self.draft_btn = ttk.Button(bar, text="Предложить вывод", command=self.draft_conclusion)
        self.draft_btn.pack(side="left")
        self.rbar = TaskBar(p, self.ctx)
        self.rbar.pack(fill="x", pady=4)
        ttk.Label(p, text="Результаты эксперимента (заполнены автоматически):", foreground="gray").pack(anchor="w")
        f, self.report_text = make_text(p, height=14, readonly=True)
        f.pack(fill="both", expand=True)
        box = ttk.LabelFrame(p, text="Мой вывод — впишите сами", padding=4)
        box.pack(fill="x", pady=(6, 0))
        f2, self.conclusion_text = make_text(box, height=6)
        f2.pack(fill="x")
        self.conclusion_text.bind("<FocusOut>", lambda _e: self.save_manual(quiet=True))

    def _refresh_report(self, reload_conclusion: bool = True) -> None:
        q = (self.task or {}).get("report_prompt") or ""
        self.question_label.configure(text=f"Вопрос курса: {q}" if q else "")
        if self.task and self.run:
            set_text(self.report_text, report.render_results(self.task, self.run))
            self.conclusion_text.configure(state="normal")
            if reload_conclusion:
                set_text(self.conclusion_text, str(self.manual_state.get(report.CONCLUSION_KEY) or ""))
        else:
            set_text(self.report_text, "Результаты появятся после выполнения задания.")
            set_text(self.conclusion_text, "")
            self.conclusion_text.configure(state="disabled")

    def _store_conclusion(self) -> None:
        if self.run is not None and str(self.conclusion_text.cget("state")) == "normal":
            self.manual_state[report.CONCLUSION_KEY] = get_text(self.conclusion_text).strip()
            self.run.manual = dict(self.manual_state)

    def _full_report(self) -> str:
        """Отчёт целиком, как в файле report.txt: результаты и ваш вывод."""
        if not (self.task and self.run):
            return ""
        self._store_conclusion()
        return report.render_report(self.task, self.run)

    def save_report_as(self) -> None:
        text = self._full_report()
        if not self.task or not text.strip():
            return
        out = self.ctx.save_file("practicum_report", "Сохранить отчёт", default=f"отчёт_{self.task['id']}.txt", types=(("Текст", "*.txt"),), ext=".txt")
        if out:
            try:
                Path(out).write_text(text, encoding="utf-8")
                self.ctx.set_status(f"Отчёт сохранён: {out}")
            except OSError as e:
                self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))

    def draft_conclusion(self) -> None:
        if not (self.task and self.run):
            messagebox.showinfo("Вывод", "Сначала выполните задание.", parent=self.ctx.root)
            return
        params, base = self._params(), report.render_results(self.task, self.run)
        q = self.task.get("report_prompt") or "Сформулируйте вывод по результатам эксперимента."

        def work(cancel, progress):
            _, call = self._call_factory(params, cancel, progress)
            prompt = ("Ниже результаты учебного эксперимента с языковыми моделями. Помоги студенту сформулировать черновик ответа на вопрос: "
                      f"«{q}». Опирайся только на приведённые числа и наблюдения, не выдумывай данных; пиши кратко (до 150 слов), от первого лица, "
                      f"обычным текстом без разметки.\n\n{base}")
            return call("", prompt, 0.3, 700).text

        def done(text):
            old = get_text(self.conclusion_text).strip()
            set_text(self.conclusion_text, (old + "\n\n" if old else "") + text.strip() + "\n")
            self.save_manual(quiet=True)

        self.rbar.run(work, done, lock=[self.draft_btn], indeterminate=True, message="Модель пишет черновик…")
