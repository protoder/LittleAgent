"""Журнал обмена с ИИ: всё, что отправлено модели и получено от неё. Только в памяти; ключи и токены сюда не попадают."""
from __future__ import annotations

import datetime as dt
import threading
from collections import deque
from dataclasses import dataclass

LIMIT = 1000
WAITING = "ждём ответ"


@dataclass
class Entry:
    n: int
    time: str
    model: str
    request: str
    response: str = ""
    status: str = WAITING
    seconds: float | None = None
    tokens: int | None = None


class ExchangeLog:
    """Потокобезопасен: запросы серий идут из нескольких потоков. version растёт при каждом изменении."""

    def __init__(self, limit: int = LIMIT):
        self._lock = threading.Lock()
        self._items: deque[Entry] = deque(maxlen=limit)
        self._n = 0
        self.version = 0
        self.on_tokens = None  # счётчик токенов подключает Services

    def start(self, model: str, request: str) -> Entry:
        with self._lock:
            self._n += 1
            self.version += 1
            e = Entry(self._n, dt.datetime.now().strftime("%H:%M:%S"), model, request)
            self._items.append(e)
            return e

    def finish(self, entry: Entry, response: str, status: str, seconds: float, tokens: int | None = None) -> None:
        with self._lock:
            entry.response, entry.status, entry.seconds, entry.tokens = response, status, seconds, tokens
            self.version += 1
        if self.on_tokens:
            self.on_tokens(tokens)

    def items(self) -> list[Entry]:
        with self._lock:
            return list(self._items)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self.version += 1


def format_entry(e: Entry) -> str:
    time = f", {e.seconds:.1f} с" if e.seconds is not None else ""
    tok = f", токенов: {e.tokens}" if e.tokens is not None else ""
    return (f"№{e.n}  {e.time}  {e.model}  —  {e.status}{time}{tok}\n\n→ ОТПРАВЛЕНО\n{e.request}\n\n"
            f"← ПОЛУЧЕНО\n{e.response or '—'}")


LOG = ExchangeLog()
