"""Базовый класс модели. Новая модель = новый файл в пакете models/ с наследником BaseModel.

Автору новой модели достаточно реализовать chat(). Остальное уже есть в базовом классе:
  chat_stream()  — стриминг (по умолчанию отдаёт весь ответ одним куском; настоящий стриминг — переопределить);
  chat_retry()   — chat/chat_stream с автоповторами при временных ошибках (429, 502/503/504, сбои сети, таймаут).
Программа вызывает именно chat_retry().
"""
from __future__ import annotations

import logging
import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from threading import Event
from typing import Callable

from .. import exchange
from ..errors import (AgentError, ApiError, CancelledError, NetworkError, RateLimitError, TimeoutError_)

log = logging.getLogger("littleagent.models")
RETRY_STATUSES = {502, 503, 504}


@dataclass
class ChatResult:
    text: str
    tokens: int | None = None
    web_log: str = ""   # что программа искала и открывала для этого ответа (режим «Доступ к интернету»)


def is_retryable(exc: BaseException) -> bool:
    """Временные ошибки, которые имеет смысл повторить. Неверный ключ, оплата, сертификат, 400 — нет."""
    if isinstance(exc, (RateLimitError, NetworkError, TimeoutError_)):
        return True
    return isinstance(exc, ApiError) and exc.status in RETRY_STATUSES


class BaseModel(ABC):
    """Объект потокобезопасен: серия запусков вызывает chat() из нескольких потоков."""

    provider_id: str = ""            # короткий идентификатор (сохраняется в настройках)
    title: str = ""                  # название для интерфейса
    key_label: str = "Ключ API"
    known_models: list[str] = []
    default_model: str = ""
    supports_streaming: bool = False  # True, если chat_stream() переопределён настоящим потоком
    max_keys: int = 1                 # сколько аккаунтов (ключей) можно задать

    def __init__(self, api_key: str, model: str, *, options: dict | None = None, cancel: Event | None = None):
        self.api_key = (api_key or "").strip()
        self.model = (model or self.default_model).strip()
        self.options = dict(options or {})
        self.cancel = cancel
        self.timeout = float(self.options.get("timeout", 120))
        self.retries = max(0, int(self.options.get("retries", 3)))        # повторов после первой попытки
        self.retry_delay = float(self.options.get("retry_delay", 2.0))    # пауза перед 1-м повтором, далее ×2
        self.retry_jitter = float(self.options.get("retry_jitter", 0.25)) # случайная добавка до 25% (чтобы потоки не бились в унисон)
        self.max_retry_delay = float(self.options.get("max_retry_delay", 60.0))
        # «слишком много запросов» (429): своё число попыток и своя, более длинная пауза
        self.rate_retries = max(0, int(self.options.get("rate_limit_retries", self.retries)))
        self.rate_delay = self.options.get("rate_limit_delay")

    def _check_cancel(self) -> None:
        if self.cancel is not None and self.cancel.is_set():
            raise CancelledError()

    def list_models(self) -> list[str]:
        """Актуальный список моделей у провайдера. По умолчанию — встроенный список known_models."""
        return list(self.known_models)

    def prepare(self) -> str:
        """Вызывается перед каждой попыткой запроса; возвращает пометку для журнала обмена (например, номер аккаунта)."""
        return ""

    @abstractmethod
    def chat(self, system: str, user: str, temperature: float, max_tokens: int) -> ChatResult:
        """Один запрос в чистом контексте -> ответ и число токенов."""

    def chat_stream(self, system: str, user: str, temperature: float, max_tokens: int,
                    on_chunk: Callable[[str], None]) -> ChatResult:
        """Как chat(), но куски текста передаются в on_chunk по мере генерации.
        Базовая реализация — без настоящего стриминга: весь ответ одним куском."""
        r = self.chat(system, user, temperature, max_tokens)
        if r.text:
            on_chunk(r.text)
        return r

    # ------------------------------------------------------------------ автоповторы
    def _sleep(self, seconds: float) -> None:
        """Пауза, прерываемая «Отменой» (переопределяется в тестах)."""
        if self.cancel is not None:
            if self.cancel.wait(seconds):
                raise CancelledError()
        else:
            time.sleep(seconds)

    def _delay_for(self, attempt: int, exc: BaseException) -> float:
        """attempt — номер повтора с 1. Retry-After сервера главнее обычной экспоненты."""
        ra = getattr(exc, "retry_after", None)
        base = ra if ra is not None else self.retry_delay * (2 ** (attempt - 1))
        if isinstance(exc, RateLimitError) and self.rate_delay is not None:  # не короче своей паузы, даже если сервер просит меньше
            base = max(ra or 0.0, float(self.rate_delay) * (2 ** (attempt - 1)))
        delay = min(base, self.max_retry_delay)
        if ra is None and self.retry_jitter > 0:
            delay += random.uniform(0, delay * self.retry_jitter)
        return delay

    def chat_retry(self, system: str, user: str, temperature: float, max_tokens: int, *,
                   on_chunk: Callable[[str], None] | None = None,
                   on_retry: Callable[[int, int, float, BaseException], None] | None = None) -> ChatResult:
        """Запрос с автоповторами. При стриминге повтор возможен только пока не пришёл ни один кусок текста
        (иначе в окне задвоится начало ответа) — после этого ошибка показывается как есть.
        on_retry(номер_повтора, всего_повторов, пауза_сек, ошибка) вызывается перед ожиданием."""
        emitted = False

        def piece(text: str) -> None:
            nonlocal emitted
            emitted = True
            on_chunk(text)  # type: ignore[misc]

        attempt = 0
        while True:
            self._check_cancel()
            entry = exchange.LOG.start(f"{self.title or self.provider_id} / {self.model}{self.prepare()}",
                                       f"Температура: {temperature}; max_tokens: {max_tokens}\n\n"
                                       + (f"[система]\n{system}\n\n[пользователь]\n" if system.strip() else "") + user)
            started, parts = time.monotonic(), []
            try:
                if on_chunk is not None:
                    def keep(text: str) -> None:
                        parts.append(text)
                        piece(text)
                    result = self.chat_stream(system, user, temperature, max_tokens, keep)
                else:
                    result = self.chat(system, user, temperature, max_tokens)
                exchange.LOG.finish(entry, result.text, "получен", time.monotonic() - started, result.tokens)
                return result
            except BaseException as e:
                got = "".join(parts)
                cancelled = isinstance(e, CancelledError)
                exchange.LOG.finish(entry, got + ("" if cancelled else ("\n\n" if got else "") + f"ОШИБКА: {e}"),
                                    "отменён" if cancelled else "ошибка", time.monotonic() - started)
                if not isinstance(e, AgentError):
                    raise
                limit = self.rate_retries if isinstance(e, RateLimitError) else self.retries
                if isinstance(e, CancelledError) or emitted or attempt >= limit or not is_retryable(e):
                    raise
                attempt += 1
                delay = self._delay_for(attempt, e)
                log.info("Повтор %d из %d через %.1f с: %s", attempt, limit, delay, e)
                if on_retry:
                    on_retry(attempt, limit, delay, e)
                self._sleep(delay)
