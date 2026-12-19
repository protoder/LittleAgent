"""Показ ответов моделей с разметкой Markdown в tk.Text (без внешних библиотек).

Поддерживается: заголовки, **жирный**, *курсив*, `код`, блоки ```, списки, цитаты, таблицы, черта, ссылки.
Исходный текст ответа хранится при виджете: «Копировать» отдаёт именно его."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # tkinter нужен только для подсказок типов: разбор Markdown проверяется и без него
    import tkinter as tk

_INLINE = re.compile(r"(?P<code>`[^`\n]+`)"
                     r"|\*\*(?P<bold>(?=\S)[^\n]+?(?<=\S))\*\*"
                     r"|(?<!\w)__(?P<bold2>(?=\S)[^\n]+?(?<=\S))__(?!\w)"
                     r"|(?<![\w*])\*(?P<italic>(?=[^\s*])[^*\n]*?(?<=[^\s*]))\*(?![\w*])"
                     r"|\[(?P<ltext>[^\]\n]+)\]\((?P<url>https?://[^)\s]+)\)")


def _inline(line: str, tags: tuple) -> list[tuple[str, tuple]]:
    out, pos = [], 0
    for m in _INLINE.finditer(line):
        out.append((line[pos:m.start()], tags))
        if m["code"]:
            out.append((m["code"][1:-1], tags + ("md_code",)))
        elif m["bold"] or m["bold2"]:
            out += _inline(m["bold"] or m["bold2"], tags + ("md_bold",))
        elif m["italic"]:
            out.append((m["italic"], tags + ("md_italic",)))
        else:
            out.append((f"{m['ltext']} ({m['url']})", tags))
        pos = m.end()
    out.append((line[pos:], tags))
    return [(s, t) for s, t in out if s]


def _cells(line: str) -> list[str]:
    return [re.sub(r"\*\*|`", "", c.strip()) for c in line.strip().strip("|").split("|")]


def parse(source: str) -> list[tuple[str, tuple]]:
    """Текст Markdown -> куски (строка, теги)."""
    lines = source.replace("\r\n", "\n").split("\n")
    out: list[tuple[str, tuple]] = []
    i, code = 0, False
    while i < len(lines):
        line = lines[i]
        i += 1
        row: list[tuple[str, tuple]] = []
        if line.lstrip().startswith("```"):
            code = not code
            continue
        if code:
            row = [(line, ("md_block",))]
        elif line.lstrip().startswith("|") and i < len(lines) and re.match(r"^\s*\|?[\s:|-]*-[\s:|-]*$", lines[i]):
            table = [_cells(line)]
            i += 1
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                table.append(_cells(lines[i]))
                i += 1
            cols = max(map(len, table))
            table = [r + [""] * (cols - len(r)) for r in table]
            width = [max(len(r[c]) for r in table) for c in range(cols)]
            text = [" │ ".join(v.ljust(w) for v, w in zip(r, width)) for r in table]
            text.insert(1, "─┼─".join("─" * w for w in width))
            row = [("\n".join(text), ("md_block",))]
        elif m := re.match(r"^(#{1,6})\s+(.*?)\s*#*$", line):
            row = _inline(m[2], (f"md_h{min(len(m[1]), 3)}",))
        elif re.match(r"^\s*([-*_])(\s*\1){2,}\s*$", line):
            row = [("─" * 40, ())]
        elif m := re.match(r"^(\s*)[-*+]\s+(.*)$", line):
            row = [(m[1] + "  • ", ())] + _inline(m[2], ())
        elif m := re.match(r"^\s*>\s?(.*)$", line):
            row = _inline(m[1], ("md_quote",))
        else:
            row = _inline(line, ())
        if out:
            out.append(("\n", ()))
        out += row or [("", ())]
    return [(s, t) for s, t in out if s]


def _setup(text: tk.Text) -> None:
    if text.__dict__.get("_md_ready"):
        return
    text._md_ready = True
    try:
        from tkinter import font as tkfont
        base = tkfont.nametofont("TkDefaultFont", root=text).actual()
        mono = tkfont.nametofont("TkFixedFont", root=text).actual()
    except Exception:  # noqa: BLE001 — нет шрифтов (заглушка в тестах): остаётся обычный вид
        return
    fam, size = base["family"], abs(base["size"]) or 10
    text.tag_configure("md_body", font=(fam, size))
    text.tag_configure("md_h1", font=(fam, size + 5, "bold"), spacing1=6, spacing3=4)
    text.tag_configure("md_h2", font=(fam, size + 3, "bold"), spacing1=5, spacing3=3)
    text.tag_configure("md_h3", font=(fam, size + 1, "bold"), spacing1=4)
    text.tag_configure("md_bold", font=(fam, size, "bold"))
    text.tag_configure("md_italic", font=(fam, size, "italic"))
    text.tag_configure("md_quote", lmargin1=20, lmargin2=20, foreground="#555555")
    text.tag_configure("md_code", font=(mono["family"], abs(mono["size"]) or 10), background="#eeeeee")
    text.tag_configure("md_block", font=(mono["family"], abs(mono["size"]) or 10), background="#eeeeee", wrap="none")


def _draw(text: tk.Text) -> None:
    d = text.__dict__
    source, prefix, suffix = d.get("md_source") or "", d.get("md_prefix", ""), d.get("md_suffix", "")
    state = str(text.cget("state"))
    text.configure(state="normal")
    text.delete("1.0", "end")
    _setup(text)
    if prefix:
        text.insert("end", prefix)
    if d.get("md_on", True):
        for chunk, tags in parse(source):
            text.insert("end", chunk, tags or ("md_body",))
    elif source:
        text.insert("end", source)
    if suffix:
        text.insert("end", suffix)
    text.configure(state=state)


def show(text: tk.Text, source: str, prefix: str = "", suffix: str = "") -> None:
    """prefix и suffix — служебный текст программы, он выводится как есть."""
    text.md_source, text.md_prefix, text.md_suffix = source, prefix, suffix
    _draw(text)


def clear(text: tk.Text) -> None:
    """Очистить перед потоковой печатью: пока ответ идёт, источником служит сам текст окна."""
    show(text, "")
    text.md_source = None


def set_enabled(text: tk.Text, on: bool) -> None:
    text.md_on = on
    if text.__dict__.get("md_source") is not None:
        _draw(text)


def source_of(text: tk.Text) -> str:
    s = text.__dict__.get("md_source")
    return s if s is not None else text.get("1.0", "end-1c")
