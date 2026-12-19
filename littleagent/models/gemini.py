"""Google Gemini через совместимый с OpenAI адрес (ai.google.dev/gemini-api/docs/openai).

Можно задать до 20 аккаунтов (ключей): запросы идут по очереди — первый к первому, второй ко второму и так по кругу.
Лимиты Google считает на проект, а не на ключ: ключи одного проекта общий лимит не увеличивают."""
from __future__ import annotations

import threading

from .. import netio as http
from ..errors import AgentError
from .proxyapi import ProxyApiModel

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai"


class KeyPool:
    """Очередь аккаунтов по кругу. Потокобезопасна; одна на всё время работы программы."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._count = 0

    def take(self, accounts: list[tuple[int, str]]) -> tuple[int, str]:
        with self._lock:
            item = accounts[self._count % len(accounts)]
            self._count += 1
            return item


class GeminiModel(ProxyApiModel):
    provider_id = "gemini"
    title = "Google Gemini"
    key_label = "Ключ Gemini API"
    who = "Google Gemini"
    max_keys = 20
    known_models = ["gemini-3.8-flash", "gemini-3.5-flash"]  # полный список — кнопка «↻»
    default_model = "gemini-3.8-flash"

    def __init__(self, api_key: str, model: str, **kw):
        super().__init__(api_key, model, **kw)
        self.accounts: list[tuple[int, str]] = self.options.get("accounts") or [(1, self.api_key)]
        self.pool: KeyPool = self.options.get("key_pool") or KeyPool()
        self._local = threading.local()

    def base_url(self) -> str:
        return (self.options.get("base_url") or GEMINI_URL).rstrip("/")

    def prepare(self) -> str:
        self._local.number, self._local.key = self.pool.take(self.accounts)
        return f" (аккаунт {self._local.number})" if len(self.accounts) > 1 else ""

    def key(self) -> str:
        return getattr(self._local, "key", None) or self.api_key

    def list_models(self) -> list[str]:
        return sorted({m.removeprefix("models/") for m in super().list_models()})

    def _send(self, *args):
        if not getattr(self._local, "key", None):  # прямой вызов chat() без chat_retry
            self.prepare()
        try:
            return super()._send(*args)
        except AgentError as e:
            if len(self.accounts) > 1 and e.args:  # чтобы было видно, какой ключ не работает
                e.args = (f"Аккаунт {self._local.number}: {e.args[0]}", *e.args[1:])
            raise
        finally:
            self._local.key = None
