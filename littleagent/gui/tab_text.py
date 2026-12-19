"""Вкладки «Кодировки», «BOM» и «Файлы» (сборка/разборка)."""
from __future__ import annotations

import os
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import bom, bundler, textenc
from ..errors import AgentError
from .common import AppContext, append_text, get_text, make_text, path_row, set_text
from .tasks import TaskBar


class EncodingTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=8)
        self.ctx = ctx
        self.data: bytes | None = None
        self.source_path: Path | None = None
        self.cands: dict[str, object] = {}  # iid -> Candidate | ClipCandidate
        self.from_clipboard = False
        row = ttk.Frame(self)
        row.pack(fill="x")
        ttk.Button(row, text="Выбрать файл…", command=self.pick_file).pack(side="left")
        ttk.Button(row, text="Вставить из буфера обмена", command=self.paste).pack(side="left", padx=8)
        ttk.Label(row, text="Перекодировать в:").pack(side="left", padx=(8, 4))
        self.target = tk.StringVar(value=dict(textenc.SAVE_TARGETS)["cp1251"])
        combo = ttk.Combobox(row, textvariable=self.target, values=[t[1] for t in textenc.SAVE_TARGETS], state="readonly", width=18)
        combo.pack(side="left")
        combo.bind("<<ComboboxSelected>>", lambda _e: self._target_changed())
        ttk.Button(row, text="Перекодировать и сохранить…", command=self.recode).pack(side="left", padx=8)
        self.src_label = ttk.Label(self, text="источник не выбран", foreground="gray")
        self.src_label.pack(anchor="w", pady=(6, 0))
        self.tree = ttk.Treeview(self, columns=("enc", "fix", "prob", "preview"), show="headings", height=7, selectmode="browse")
        for c, t, w in (("enc", "Определено", 260), ("fix", "Исправлено в", 130), ("prob", "Вероятность", 90), ("preview", "Превью текста", 500)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="x", pady=8)
        self.tree.bind("<<TreeviewSelect>>", lambda _e: self.show())
        f, self.out = make_text(self, height=16, readonly=True)
        f.pack(fill="both", expand=True)

    def _target_changed(self) -> None:
        for iid in self.cands:
            self.tree.set(iid, "fix", self.target.get())

    def _fill(self, items: list[tuple[str, str, str, object]]) -> None:
        self.tree.delete(*self.tree.get_children())
        self.cands.clear()
        for i, (label, prob, preview, obj) in enumerate(items):
            iid = self.tree.insert("", "end", iid=str(i), values=(label, self.target.get(), prob, preview.replace("\n", " ⏎ ")))
            self.cands[iid] = obj
        if items:
            self.tree.selection_set("0")
            self.show()
        else:
            set_text(self.out, "")

    def pick_file(self) -> None:
        p = self.ctx.open_file("enc", "Файл с текстом")
        if p:
            self.load_file(p)

    def load_file(self, p) -> None:
        try:
            self.data = Path(p).read_bytes()
        except OSError as e:
            self.ctx.error(AgentError(f"Не удалось прочитать файл: {e}"))
            return
        self.source_path, self.from_clipboard = Path(p), False
        dirs = self.ctx.svc.settings.get("last_dirs", {})
        dirs["enc_out"] = str(self.source_path.parent)  # исправленный файл предлагаем сохранить рядом
        self.ctx.svc.settings.set("last_dirs", dirs)
        self.src_label.configure(text=str(p))
        cs = textenc.detect_candidates(self.data)
        self._fill([(c.label, f"{c.probability * 100:.0f}%", c.preview, c) for c in cs])

    def paste(self) -> None:
        try:
            text = self.ctx.root.clipboard_get()
        except tk.TclError:
            messagebox.showinfo("Буфер обмена", "В буфере обмена нет текста.", parent=self.ctx.root)
            return
        self.from_clipboard, self.source_path, self.data = True, None, None
        self.src_label.configure(text="буфер обмена")
        cs = textenc.clipboard_candidates(text)
        self._fill([(c.label, f"{c.score * 100:.0f}%", c.text[:160], c) for c in cs])

    def _selected_text(self) -> str | None:
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Кодировки", "Выберите кодировку в списке.", parent=self.ctx.root)
            return None
        c = self.cands[sel[0]]
        if self.from_clipboard:
            return c.text
        return textenc.decode_bytes(self.data, c.encoding)

    def show(self) -> None:
        if self.tree.selection():
            set_text(self.out, self._selected_text())

    def recode(self) -> None:
        t = self._selected_text()
        if t is None:
            return
        enc = next(k for k, label in textenc.SAVE_TARGETS if label == self.target.get())
        try:
            raw = textenc.encode_text(t, enc)
        except ValueError as e:
            self.ctx.error(AgentError(str(e)))
            return
        default = (self.source_path.stem + "_" + enc.replace("-", "") + self.source_path.suffix) if self.source_path else "text.txt"
        out = self.ctx.save_file("enc_out", "Сохранить перекодированный файл", default=default)
        if not out:
            return
        try:
            Path(out).write_bytes(raw)
        except OSError as e:
            self.ctx.error(AgentError(f"Не удалось сохранить: {e}"))
            return
        set_text(self.out, t)  # результат перекодировки — на экран
        self.ctx.set_status(f"Сохранено ({self.target.get()}): {out}")


class BomTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext, watcher: bom.BomWatcher):
        super().__init__(parent, padding=8)
        self.ctx, self.watcher = ctx, watcher
        s = ctx.svc.settings
        self.enabled = tk.BooleanVar(value=bool(s.get("bom_enabled")))
        ttk.Checkbutton(self, text="Автодобавление BOM включено (по умолчанию выключено)", variable=self.enabled,
                        command=self._changed).pack(anchor="w")
        ttk.Label(self, text="Папки для проверки:").pack(anchor="w", pady=(8, 0))
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.lb = tk.Listbox(row, height=6, selectmode="extended")
        self.lb.pack(side="left", fill="both", expand=True)
        for f in s.get("bom_folders", []):
            self.lb.insert("end", f)
        col = ttk.Frame(row)
        col.pack(side="left", padx=6)
        ttk.Button(col, text="Добавить…", command=self.add).pack(fill="x")
        ttk.Button(col, text="Удалить", command=self.remove).pack(fill="x", pady=4)
        r2 = ttk.Frame(self)
        r2.pack(fill="x", pady=8)
        ttk.Label(r2, text="Маски файлов:").pack(side="left")
        self.masks = tk.StringVar(value=s.get("bom_masks", "*.csv;*.txt"))
        e = ttk.Entry(r2, textvariable=self.masks, width=30)
        e.pack(side="left", padx=6)
        e.bind("<FocusOut>", lambda ev: self._changed())
        ttk.Label(r2, text="Интервал, мин:").pack(side="left", padx=(12, 0))
        self.interval = tk.DoubleVar(value=float(s.get("bom_interval_min", 10)))
        ttk.Spinbox(r2, from_=1, to=1440, increment=1, textvariable=self.interval, width=6, command=self._changed).pack(side="left", padx=6)
        self.check_btn = ttk.Button(r2, text="Проверить сейчас", command=self.check_now)
        self.check_btn.pack(side="left", padx=12)
        self.task = TaskBar(self, ctx)
        self.task.pack(fill="x")
        f, self.log = make_text(self, height=14, readonly=True)
        f.pack(fill="both", expand=True, pady=(6, 0))

    def _changed(self) -> None:
        s = self.ctx.svc.settings
        s.set("bom_enabled", bool(self.enabled.get()))
        s.set("bom_folders", list(self.lb.get(0, "end")))
        s.set("bom_masks", self.masks.get())
        try:
            s.set("bom_interval_min", max(1.0, float(self.interval.get())))
        except (tk.TclError, ValueError):
            pass
        self.ctx.save_settings()
        self.watcher.wake()

    def add(self) -> None:
        d = self.ctx.ask_dir("bom", "Папка для автодобавления BOM")
        if d and d not in self.lb.get(0, "end"):
            self.lb.insert("end", d)
            self._changed()

    def remove(self) -> None:
        for i in reversed(self.lb.curselection()):
            self.lb.delete(i)
        self._changed()

    def log_report(self, rep: bom.BomReport) -> None:
        """Вызывается из UI-потока (через UiBridge) после проверки."""
        append_text(self.log, rep.summary() + "\n")
        for p in rep.added:
            append_text(self.log, f"  + {p}\n")
        for p, st in rep.skipped:
            if st in (bom.BomStatus.NOT_UTF8, bom.BomStatus.LOCKED, bom.BomStatus.ERROR):
                append_text(self.log, f"  ! {p}: {st.value}\n")

    def check_now(self) -> None:
        self._changed()
        cfg = self.ctx.svc.bom_config()
        folders, masks = cfg["folders"], cfg["masks"]
        if not folders:
            messagebox.showinfo("BOM", "Добавьте хотя бы одну папку.", parent=self.ctx.root)
            return
        self.task.run(lambda cancel, progress: bom.run_once(folders, masks, cancel), self.log_report,
                      lock=[self.check_btn], indeterminate=True, message="Проверка…")


class FilesTab(ttk.Frame):
    def __init__(self, parent, ctx: AppContext):
        super().__init__(parent, padding=6)
        self.ctx = ctx
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)
        self.asm = ttk.Frame(nb, padding=8)
        self.dis = ttk.Frame(nb, padding=8)
        nb.add(self.asm, text="Сборка в один текст")
        nb.add(self.dis, text="Разборка")
        self._build_asm()
        self._build_dis()

    # ---------------------------------------------------------------- сборка
    def _build_asm(self) -> None:
        p = self.asm
        self.root_var = tk.StringVar()
        path_row(p, self.ctx, self.root_var, "Исходная папка:", lambda: self.ctx.ask_dir("bundle_root", "Исходная папка сборки")).pack(fill="x")
        ttk.Label(p, foreground="gray", text="В сборку попадут файлы из этой папки; в заголовках будут пути от неё: !!!файл.py!!!, !!!подпапка/файл.py!!!").pack(anchor="w", pady=(2, 6))
        ttk.Label(p, text="Что собрать внутри неё (пусто — вся папка):").pack(anchor="w")
        row = ttk.Frame(p)
        row.pack(fill="x")
        self.src = tk.Listbox(row, height=5, selectmode="extended")
        self.src.pack(side="left", fill="both", expand=True)
        col = ttk.Frame(row)
        col.pack(side="left", padx=6)
        ttk.Button(col, text="Добавить папку…", command=lambda: self._add_src(True)).pack(fill="x")
        ttk.Button(col, text="Добавить файлы…", command=lambda: self._add_src(False)).pack(fill="x", pady=4)
        ttk.Button(col, text="Удалить", command=lambda: [self.src.delete(i) for i in reversed(self.src.curselection())]).pack(fill="x")
        r2 = ttk.Frame(p)
        r2.pack(fill="x", pady=6)
        ttk.Label(r2, text="Маски (для папок):").pack(side="left")
        self.masks = tk.StringVar(value="*.*")
        ttk.Entry(r2, textvariable=self.masks, width=28).pack(side="left", padx=6)
        ttk.Label(r2, text="Разбиение, КБ (0 — без разбиения):").pack(side="left", padx=(12, 0))
        self.split = tk.IntVar(value=0)
        ttk.Spinbox(r2, from_=0, to=10_000_000, textvariable=self.split, width=9).pack(side="left", padx=6)
        self.out = tk.StringVar()
        path_row(p, self.ctx, self.out, "Результат:", lambda: self.ctx.save_file("bundle", "Куда сохранить сборку", "сборка.txt")).pack(fill="x")
        r3 = ttk.Frame(p)
        r3.pack(fill="x", pady=6)
        self.asm_btn = ttk.Button(r3, text="Собрать", command=self.assemble)
        self.asm_btn.pack(side="left")
        self.asm_task = TaskBar(r3, self.ctx)
        self.asm_task.pack(side="left", fill="x", expand=True, padx=8)
        f, self.asm_log = make_text(p, height=10, readonly=True)
        f.pack(fill="both", expand=True)

    def rel_to_root(self, path: str) -> str | None:
        """Путь внутри исходной папки в виде «подпапка/файл» (или None, если он вне папки либо это сама папка)."""
        root = self.root_var.get().strip().strip('"')
        try:
            rel = os.path.relpath(path, root)
        except ValueError:  # другой диск
            return None
        if rel == "." or rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
            return None
        return Path(rel).as_posix()

    def _add_src(self, folder: bool) -> None:
        root = self.root_var.get().strip().strip('"')
        if not root or not os.path.isdir(root):
            messagebox.showinfo("Сборка", "Сначала укажите исходную папку.", parent=self.ctx.root)
            return
        items = [self.ctx.ask_dir("bundle_src", "Папка внутри исходной", initial=root)] if folder \
            else self.ctx.open_files("bundle_src", "Файлы внутри исходной папки", initial=root)
        for it in items:
            if not it:
                continue
            rel = self.rel_to_root(it)
            if rel is None:
                messagebox.showerror("Сборка", f"«{it}» находится не внутри исходной папки (или это она сама).\n"
                                     "Для сборки всей папки оставьте список пустым.", parent=self.ctx.root)
            elif rel not in self.src.get(0, "end"):
                self.src.insert("end", rel)

    def assemble(self) -> None:
        root, out = self.root_var.get().strip().strip('"'), self.out.get().strip()
        if not root or not os.path.isdir(root):
            messagebox.showinfo("Сборка", "Укажите существующую исходную папку.", parent=self.ctx.root)
            return
        if not out:
            messagebox.showinfo("Сборка", "Укажите файл результата.", parent=self.ctx.root)
            return
        sources = list(self.src.get(0, "end"))
        try:
            split, masks = int(self.split.get()), self.masks.get()
        except (tk.TclError, ValueError):
            messagebox.showerror("Сборка", "Размер разбиения должен быть целым числом.", parent=self.ctx.root)
            return

        def done(rep: bundler.AssembleReport) -> None:
            set_text(self.asm_log, "")
            append_text(self.asm_log, f"Исходная папка: {root}\nФайлов собрано: {rep.files}; частей: {len(rep.parts)}\n")
            for pth in rep.parts:
                append_text(self.asm_log, f"  → {pth}\n")
            for w in rep.warnings:
                append_text(self.asm_log, f"  ! {w}\n")
            self.ctx.set_status(f"Собрано файлов: {rep.files}")

        self.asm_task.run(lambda cancel, progress: bundler.assemble(sources, masks, out, split, cancel, progress, root=root), done,
                          lock=[self.asm_btn], message="Сборка…")

    # ---------------------------------------------------------------- разборка
    def _build_dis(self) -> None:
        p = self.dis
        self.first = tk.StringVar()
        path_row(p, self.ctx, self.first, "Первая часть:", lambda: self.ctx.open_file("bundle", "Первая часть сборки")).pack(fill="x")
        self.mode = tk.StringVar(value="folder")
        r = ttk.Frame(p)
        r.pack(fill="x", pady=6)
        ttk.Radiobutton(r, text="В выбранной папке (с сохранением структуры)", variable=self.mode, value="folder").pack(side="left")
        ttk.Radiobutton(r, text="По исходным путям (для сборок с полными путями)", variable=self.mode, value="original").pack(side="left", padx=12)
        self.dest = tk.StringVar()
        path_row(p, self.ctx, self.dest, "Папка, куда разобрать:", lambda: self.ctx.ask_dir("bundle_dest", "Папка назначения")).pack(fill="x")
        self.dis_hint = ttk.Label(p, text="Пути вида !!!файл.py!!! и !!!подпапка/файл.py!!! раскладываются внутри выбранной папки.", foreground="gray")
        self.dis_hint.pack(anchor="w", pady=(2, 0))
        r3 = ttk.Frame(p)
        r3.pack(fill="x", pady=6)
        ttk.Button(r3, text="Показать список файлов", command=self.preview).pack(side="left")
        self.write_btn = ttk.Button(r3, text="Записать…", command=self.write, state="disabled")
        self.write_btn.pack(side="left", padx=8)
        self.tree = ttk.Treeview(p, columns=("target", "state"), show="headings", height=12)
        self.tree.heading("target", text="Будет создан файл")
        self.tree.heading("state", text="Состояние")
        self.tree.column("target", width=620)
        self.tree.column("state", width=260)
        self.tree.pack(fill="both", expand=True)
        self.plan: list[bundler.PlannedFile] = []

    def preview(self) -> None:
        first = self.first.get().strip().strip('"')
        if not first or not Path(first).is_file():
            messagebox.showinfo("Разборка", "Укажите первую часть сборки.", parent=self.ctx.root)
            return
        warns: list[str] = []
        try:
            entries = bundler.parse_bundle(first, warns)
        except OSError as e:
            self.ctx.error(AgentError(f"Не удалось прочитать сборку: {e}"))
            return
        self.tree.delete(*self.tree.get_children())
        self.plan = []
        self.write_btn.configure(state="disabled")
        if not entries:
            messagebox.showinfo("Разборка", "В файле не найдено ни одного заголовка. Заголовок — строка, начинающаяся с !!!, затем путь к файлу "
                                "и снова !!!, например: !!!config.py!!! или !!!подпапка/main.py!!!", parent=self.ctx.root)
            return
        relative = any(not bundler.is_absolute(e.path) for e in entries)
        mode, dest = self.mode.get(), self.dest.get().strip().strip('"') or None
        self.dis_hint.configure(text=("В сборке относительные пути: файлы будут созданы внутри выбранной папки." if relative
                                      else "В сборке полные пути."))
        if (mode == "folder" or relative) and not dest:
            messagebox.showinfo("Разборка", "Выберите папку, в которую нужно разобрать сборку."
                                + (" В ней пути относительные, поэтому папка нужна в любом режиме." if relative else ""), parent=self.ctx.root)
            return
        try:
            self.plan = bundler.plan_extract(entries, mode, dest)
        except (OSError, ValueError) as e:
            self.ctx.error(AgentError(f"Не удалось подготовить список файлов: {e}"))
            return
        for pf in self.plan:
            state = pf.error or ("существует — потребуется перезапись" if pf.exists else "новый")
            self.tree.insert("", "end", values=(str(pf.target) if pf.target else pf.source_path, state))
        ok = sum(1 for pf in self.plan if not pf.error)
        self.write_btn.configure(state="normal" if ok else "disabled")
        self.ctx.set_status(f"Файлов в сборке: {len(self.plan)}, можно записать: {ok}" + (f"; предупреждений: {len(warns)}" if warns else ""))

    def write(self) -> None:
        ok = [pf for pf in self.plan if not pf.error]
        if not ok:
            return
        if not messagebox.askyesno("Подтверждение", f"Будет записано файлов: {len(ok)}. Продолжить?", parent=self.ctx.root):
            return
        existing = [pf for pf in ok if pf.exists]
        overwrite = False
        if existing:
            ans = messagebox.askyesnocancel("Перезапись", f"Уже существуют файлы с такими именами: {len(existing)}.\n\n"
                                            "Да — перезаписать, Нет — пропустить существующие, Отмена — не записывать ничего.",
                                            parent=self.ctx.root)
            if ans is None:
                return
            overwrite = ans
        rep = bundler.write_plan(self.plan, overwrite)
        msg = f"Записано: {len(rep.written)}; пропущено: {len(rep.skipped)}; ошибок: {len(rep.errors)}"
        self.ctx.set_status(msg)
        messagebox.showinfo("Разборка", msg + ("\n\n" + "\n".join(f"{a}: {b}" for a, b in rep.errors[:5]) if rep.errors else ""),
                            parent=self.ctx.root)
