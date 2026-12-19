"""Каталог практических заданий курса: загрузка courses/<id>/tasks.json, номера «Урок N.M, задание K», расчётные задания."""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..errors import AgentError

DEFAULT_COURSE = "308835"


def courses_dir() -> Path:
    for base in (paths.base_dir(), Path(__file__).resolve().parents[2]):
        d = base / "courses"
        if d.is_dir():
            return d
    return paths.base_dir() / "courses"


def lesson_label(t: dict) -> str:
    return f"Урок {t['chapter']}.{t['lesson']}. {t['lesson_title']}"


def task_label(t: dict) -> str:
    n = str(t["number"])
    return f"задание {n}" if n.isdigit() else "практика внутри урока"


KIND_TITLES = {"experiment": "эксперимент с моделью", "calc": "расчёт", "vibe": "вайбкодинг"}


@dataclass
class Catalog:
    course: dict
    tasks: list[dict]

    def get(self, task_id: str) -> dict:
        for t in self.tasks:
            if t["id"] == task_id:
                return t
        raise KeyError(task_id)

    def grouped(self) -> list[tuple[int, list[tuple[int, str, list[dict]]]]]:
        """[(глава, [(номер урока, название, [задания])])] в порядке курса."""
        out: dict[int, dict[int, tuple[str, list[dict]]]] = {}
        for t in self.tasks:
            out.setdefault(t["chapter"], {}).setdefault(t["lesson"], (t["lesson_title"], []))[1].append(t)
        return [(ch, [(ln, title, ts) for ln, (title, ts) in sorted(lessons.items())]) for ch, lessons in sorted(out.items())]


def load_catalog(course_id: str = DEFAULT_COURSE, root: Path | None = None) -> Catalog:
    f = (root or courses_dir()) / course_id / "tasks.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise AgentError(f"Не удалось загрузить каталог заданий курса ({f}): {e}") from e
    tasks = sorted(data["tasks"], key=lambda t: (t["chapter"], t["lesson"], str(t["number"]).zfill(3)))
    return Catalog(data["course"], tasks)


def fmt_number(x: float) -> str:
    return str(int(x)) if float(x) == int(x) else f"{x:.6g}"


def run_calc(task: dict) -> str:
    c = task["calc"]
    if c["type"] == "cost":
        return fmt_number(c["tokens"] / 1000 * c["price_per_1000"])
    if c["type"] == "utf8_bytes":
        return fmt_number(len(c["word"].encode("utf-8")))
    if c["type"] == "median":
        return fmt_number(statistics.median(c["values"]))
    raise AgentError(f"Неизвестный тип расчёта: {c['type']}")
