"""Правка промптов заданий Практикума. Каталог курса (courses/<id>/tasks.json) не меняется: правки хранятся отдельным файлом
data/practicum/prompt_edits.json и накладываются на задания при загрузке. Вернуть исходный текст можно в любой момент."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator

from ..errors import AgentError

FILE_NAME = "prompt_edits.json"


def fields(task: dict) -> Iterator[tuple[str, dict, str]]:
    """Все редактируемые тексты задания: (ключ, словарь, поле). Ключи: «этап/вариант/prompt», «этап/вариант/system», «vibe/task_text»."""
    for stage in task.get("stages", []):
        for arm in stage.get("arms", []):
            yield f"{stage['id']}/{arm['id']}/prompt", arm, "prompt"
            if arm.get("system"):
                yield f"{stage['id']}/{arm['id']}/system", arm, "system"
    if task.get("vibe", {}).get("task_text") is not None:
        yield "vibe/task_text", task["vibe"], "task_text"


class PromptEdits:
    """Исходные тексты, правки пользователя и сохранение. Правка сразу применяется к заданию (его словарю), поэтому движок
    и отчёт работают с отредактированным текстом без дополнительных усилий."""

    def __init__(self, path: Path, tasks: list[dict]):
        self.path = Path(path)
        self.tasks = {t["id"]: t for t in tasks}
        self.original = {t["id"]: {key: holder[field] for key, holder, field in fields(t)} for t in tasks}
        self.edits: dict[str, dict[str, str]] = {}
        self._load()
        for tid, per_task in list(self.edits.items()):
            task = self.tasks.get(tid)
            if task is None:
                continue
            holders = {key: (holder, field) for key, holder, field in fields(task)}
            for key, text in per_task.items():
                if key in holders and isinstance(text, str):
                    holder, field = holders[key]
                    holder[field] = text

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.edits = {str(k): {str(a): b for a, b in v.items() if isinstance(b, str)} for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            self.edits = {}  # нет файла или он испорчен: работаем с исходными текстами

    def _save(self) -> None:
        data = {tid: v for tid, v in self.edits.items() if v}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as e:
            raise AgentError(f"Не удалось сохранить правки промптов ({self.path}): {e}") from e

    def get(self, task_id: str, key: str) -> str:
        task = self.tasks[task_id]
        for k, holder, field in fields(task):
            if k == key:
                return holder[field]
        raise KeyError(key)

    def original_of(self, task_id: str, key: str) -> str:
        return self.original[task_id][key]

    def is_modified(self, task_id: str, key: str) -> bool:
        return key in self.edits.get(task_id, {})

    def modified_keys(self, task_id: str) -> list[str]:
        return list(self.edits.get(task_id, {}))

    def set(self, task_id: str, key: str, text: str) -> bool:
        """Запоминает текст. Совпадающий с исходным — не правка (запись удаляется). Возвращает, отличается ли текст от исходного."""
        task = self.tasks[task_id]
        holder, field = next((h, f) for k, h, f in fields(task) if k == key)
        holder[field] = text
        per_task = self.edits.setdefault(task_id, {})
        changed = text != self.original[task_id][key]
        if changed:
            per_task[key] = text
        else:
            per_task.pop(key, None)
        self._save()
        return changed

    def reset(self, task_id: str, key: str) -> str:
        """Возвращает исходный текст курса и возвращает его."""
        orig = self.original[task_id][key]
        self.set(task_id, key, orig)
        return orig
