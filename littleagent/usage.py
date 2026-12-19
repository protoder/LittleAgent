"""Счётчик потраченных токенов: за сеанс (в памяти) и за всё время (data/usage.json, можно сбросить)."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path


class Usage:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.session = 0
        try:
            self.total = max(0, int(json.loads(self.path.read_text(encoding="utf-8"))["total"]))
        except (OSError, ValueError, KeyError, TypeError):
            self.total = 0

    def add(self, tokens: int | None) -> None:
        if not tokens or tokens < 0:
            return
        with self._lock:
            self.session += tokens
            self.total += tokens
            self._save()

    def reset_total(self) -> None:
        with self._lock:
            self.total = 0
            self._save()

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"total": self.total}), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass  # счётчик не должен мешать запросам
