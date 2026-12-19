"""Разбор курса (docx -> markdown через pandoc) на главы, уроки, задания. Используется build_course_catalog.py."""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

_ESC = re.compile(r"\\([\\`*_{}\[\]()#+\-.!<>|~$&])")


def unescape(s: str) -> str:
    """Убирает экранирование markdown (pandoc ставит \\ перед спецсимволами: \\\\ansicpg1251 -> \\ansicpg1251)."""
    return _ESC.sub(r"\1", s)


def docx_to_markdown(docx: Path) -> str:
    out = subprocess.run(["pandoc", str(docx), "-t", "gfm", "--wrap=none"], capture_output=True, check=True).stdout
    return out.decode("utf-8")


@dataclass
class Item:
    chapter: int
    chapter_title: str
    lesson_title: str
    kind: str            # task | answer
    number: int
    text: str


@dataclass
class Course:
    lines: list[str]
    items: list[Item] = field(default_factory=list)
    lessons: dict[int, list[str]] = field(default_factory=dict)   # глава -> названия уроков по порядку

    def task(self, chapter: int, lesson: str, number: int) -> str:
        for it in self.items:
            if it.kind == "task" and it.chapter == chapter and it.lesson_title.startswith(lesson) and it.number == number:
                return it.text
        raise KeyError((chapter, lesson, number))

    def lesson_no(self, chapter: int, lesson: str) -> int:
        for i, t in enumerate(self.lessons[chapter], 1):
            if t.startswith(lesson):
                return i
        raise KeyError((chapter, lesson))

    def lesson_text(self, chapter: int, title: str) -> str:
        """Весь текст урока (от заголовка ## до следующего ##)."""
        out, on, ch = [], False, 0
        for line in self.lines:
            m = re.match(r"^(#{1,2})\s+(.*)", line)
            if m:
                if len(m.group(1)) == 1:
                    mm = re.match(r"Глава (\d+)\.", m.group(2))
                    ch = int(mm.group(1)) if mm else 0
                    if on:
                        break
                elif ch == chapter:
                    if on:
                        break
                    on = m.group(2).strip().startswith(title)
                    continue
            if on:
                out.append(line)
        return "\n".join(out)

    def body_between(self, start_marker: str, end_marker: str) -> str:
        """Текст урока между двумя маркерами (для промптов, вставленных в тело урока)."""
        txt = "\n".join(self.lines)
        a = txt.index(start_marker)
        b = txt.index(end_marker, a)
        return txt[a:b]


def parse(md: str) -> Course:
    c = Course(md.split("\n"))
    chap, chap_title, lesson, sec, cur = 0, "", None, None, None
    buf: list[str] = []

    def flush():
        nonlocal cur, buf
        if cur is not None:
            cur.text = "\n".join(buf).strip()
            c.items.append(cur)
        cur, buf = None, []

    for line in c.lines:
        m = re.match(r"^(#{1,6})\s+(.*)", line)
        if m:
            lvl, t = len(m.group(1)), m.group(2).strip()
            if lvl == 1:
                flush()
                mm = re.match(r"Глава (\d+)\.", t)
                if mm:
                    chap, chap_title, lesson, sec = int(mm.group(1)), t, None, None
                else:
                    chap = 0  # заголовки внутри встроенных промптов
                continue
            if chap and lvl == 2:
                flush()
                lesson, sec = t, None
                c.lessons.setdefault(chap, []).append(t)
                continue
            if chap and lvl == 3:
                flush()
                sec = "task" if t.startswith("Задания") else ("answer" if t.startswith("Ответы") else None)
                continue
            if chap and lvl == 4 and t.startswith("Задание") and sec:
                flush()
                cur = Item(chap, chap_title, lesson or "", sec, int(re.sub(r"\D", "", t) or 0), "")
                continue
        if cur is not None:
            buf.append(line)
    flush()
    return c


def clean(s: str) -> str:
    s = unescape(s).replace("\u00a0", " ")
    s = re.sub(r"\\\\(?=[A-Za-z])", lambda m: "\\", s)  # в курсе RTF-коды с двойным слэшем: \\\\ansicpg1251 -> \\ansicpg1251
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    if s.startswith("*") and s.endswith("*") and not s.startswith("**"):
        s = s.strip("*").strip()  # курсив вокруг всего промпта
    return s


def grab(text: str, label: str, until: str = r"\n\s*\*\*") -> str:
    """Текст после жирной метки (**Промпт 1**, **Запрос A**…) до следующей жирной метки."""
    m = re.search(r"\*\*\s*" + label + r"[^*\n]*\*\*\s*:?\s*", text)
    if not m:
        raise KeyError(label)
    rest = text[m.end():]
    n = re.search(until, rest)
    return clean(rest[:n.start()] if n else rest)
