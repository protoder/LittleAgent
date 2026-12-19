"""Результат задания по программированию в виде блокнота Jupyter (.ipynb), без внешних библиотек."""
from __future__ import annotations

import json
from pathlib import Path

FILE_NAME = "main.ipynb"
_COMMANDS = {"merge_texts": '!python main.py "путь_к_папке"', "cut_pauses": '!python main.py "вход.mp4" "выход.mp4"'}


def _cell(kind: str, text: str) -> dict:
    cell = {"cell_type": kind, "metadata": {}, "source": text.rstrip("\n").splitlines(keepends=True)}
    if kind == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


def build(task: dict, code: str, ok: bool, message: str) -> dict:
    spec = task["vibe"]
    head = (f"# {task['title']}\n\n**Задача.** {spec['task_text']}\n\n{spec.get('contract', '')}\n\n"
            f"**Автопроверка:** {'пройдена' if ok else 'не пройдена'}. {message}")
    cells = [_cell("markdown", head),
             _cell("markdown", "Первая ячейка сохраняет программу в файл main.py, вторая запускает её. Замените пути на свои."),
             _cell("code", "%%writefile main.py\n" + code),
             _cell("code", _COMMANDS.get(spec.get("verifier"), "!python main.py"))]
    return {"cells": cells, "nbformat": 4, "nbformat_minor": 4,
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}}}


def write(path: Path, task: dict, code: str, ok: bool, message: str) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(build(task, code, ok, message), ensure_ascii=False, indent=1), encoding="utf-8")
    return path
