"""ProxyAPI (https://api.proxyapi.ru): OpenAI-совместимый формат chat/completions, обычный режим и стриминг (SSE).

Единый API (документация proxyapi.ru/docs/api-overview, 12.2026): один адрес https://api.proxyapi.ru/v1,
идентификатор модели с вендором («openai/gpt-5.4-mini», «anthropic/claude-haiku-5-5», «google/gemini-3.8-flash»).
Прежние адреса /openai/v1 и /openrouter/v1 ещё поддерживаются как «прежние эндпоинты» — оставлены в настройках.
"""
from __future__ import annotations

import json
import re
from typing import Callable

from .. import netio as http
from ..errors import ApiError
from ._stream import consume_openai_stream
from .base import BaseModel, ChatResult

PATHS = {
    "unified": "https://api.proxyapi.ru/v1",
    "openai": "https://api.proxyapi.ru/openai/v1",          # прежний эндпоинт
    "openrouter": "https://api.proxyapi.ru/openrouter/v1",  # прежний эндпоинт (не сверялся с документацией)
}
# модели, которым нужен max_completion_tokens вместо max_tokens
_NEW_STYLE = re.compile(r"^(?:openai/)?(?:o\d|gpt-5)", re.I)


class ProxyApiModel(BaseModel):
    provider_id = "proxyapi"
    title = "ProxyAPI (OpenAI-совместимый)"
    key_label = "Ключ ProxyAPI"
    # идентификаторы из документации ProxyAPI; актуальный список — кнопка «↻» (GET /v1/models)
    known_models = ["openai/gpt-5.4-mini", "anthropic/claude-haiku-5-5", "anthropic/claude-haiku-4-5", "google/gemini-3.8-flash"]
    default_model = "openai/gpt-5.4-mini"
    supports_streaming = True
    who = "ProxyAPI"                 # имя сервиса в сообщениях об ошибках

    def key(self) -> str:
        return self.api_key

    def base_url(self) -> str:
        custom = self.options.get("base_url")
        return (custom or PATHS.get(self.options.get("path", "unified"), PATHS["unified"])).rstrip("/")

    def list_models(self) -> list[str]:
        resp = http.request("GET", self.base_url() + "/models", timeout=self.timeout, cancel=self.cancel,
                            headers={"Authorization": f"Bearer {self.key()}"}, context=self.options.get("ssl_context"))
        http.raise_for_status(resp, self.who)
        ids = [m["id"] for m in resp.json().get("data", []) if isinstance(m, dict) and m.get("id")]
        return sorted(ids) or list(self.known_models)

    # ------------------------------------------------------------------ запрос
    def _send(self, system: str, user: str, temperature: float, max_tokens: int,
              on_chunk: Callable[[str], None] | None) -> ChatResult:
        messages = []
        if system.strip():
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        use_new = bool(_NEW_STYLE.match(self.model))
        include_temp = include_usage = True
        last = None
        url = self.base_url() + "/chat/completions"
        headers = {"Authorization": f"Bearer {self.key()}"}
        for _ in range(4):  # первичный запрос + до трёх исправлений параметров по тексту ошибки 400
            self._check_cancel()
            body: dict = {"model": self.model, "messages": messages}
            body["max_completion_tokens" if use_new else "max_tokens"] = int(max_tokens)
            if include_temp:
                body["temperature"] = float(temperature)
            if on_chunk is not None:
                body["stream"] = True
                if include_usage:
                    body["stream_options"] = {"include_usage": True}  # число токенов в последнем куске
                sr = http.post_json_stream(url, body, headers=headers, timeout=self.timeout,
                                           context=self.options.get("ssl_context"), cancel=self.cancel)
                if sr.status < 400:
                    return consume_openai_stream(sr, on_chunk, self.cancel, self.who)
                resp = sr.error_response()
            else:
                resp = http.post_json(url, body, timeout=self.timeout, headers=headers,
                                      context=self.options.get("ssl_context"), cancel=self.cancel)
            if resp.status == 400:
                msg = http.error_message(resp).lower()
                if "max_tokens" in msg and "max_completion_tokens" in msg:
                    use_new = not use_new
                    last = resp
                    continue
                if "temperature" in msg and ("support" in msg or "only" in msg):
                    include_temp = False
                    last = resp
                    continue
                if "stream_options" in msg and include_usage:
                    include_usage = False
                    last = resp
                    continue
            http.raise_for_status(resp, self.who)
            data = resp.json()
            try:
                text = data["choices"][0]["message"]["content"] or ""
            except (KeyError, IndexError, TypeError) as e:
                raise ApiError(f"{self.who} вернул ответ неожиданного формата.", body=resp.text()[:500]) from e
            return ChatResult(text=text, tokens=(data.get("usage") or {}).get("total_tokens"))
        http.raise_for_status(last, self.who)
        raise ApiError("Не удалось подобрать параметры запроса для этой модели.")

    def chat(self, system: str, user: str, temperature: float, max_tokens: int) -> ChatResult:
        return self._send(system, user, temperature, max_tokens, None)

    def chat_stream(self, system: str, user: str, temperature: float, max_tokens: int,
                    on_chunk: Callable[[str], None]) -> ChatResult:
        return self._send(system, user, temperature, max_tokens, on_chunk)
