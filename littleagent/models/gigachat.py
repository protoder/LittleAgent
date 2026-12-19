"""GigaChat (Сбер). OAuth по ключу авторизации, автообновление токена, сертификат НУЦ Минцифры.

Эндпоинты (сверены с developers.sber.ru, 12.2026):
  токен:  POST https://ngw.devices.sberbank.ru:9443/api/v2/oauth  (Basic <ключ>, RqUID, scope=...)
  чат:    POST https://api.giga.chat/v1/chat/completions  (с 17.07.2026 основной адрес;
          прежний https://gigachat.devices.sberbank.ru/api/v1 ещё работает — используется как запасной)
Токен живёт 30 минут.
"""
from __future__ import annotations

import threading
import time
import uuid
from typing import Callable

from .. import netio as http
from ..errors import ApiError, AuthError, CertificateError, NetworkError
from ._stream import consume_openai_stream
from .base import BaseModel, ChatResult

CERT_HELP = (
    "Не удалось проверить сертификат сервера GigaChat. Положите корневой сертификат НУЦ Минцифры "
    "(russian_trusted_root_ca.pem/.cer, https://www.gosuslugi.ru/tls) в папку certs/ или установите его в Windows. "
    "Как крайняя мера — отключите проверку в настройках (небезопасно)."
)


class GigaChatModel(BaseModel):
    provider_id = "gigachat"
    title = "GigaChat (Сбер)"
    key_label = "Ключ авторизации GigaChat (Authorization Key)"
    known_models = ["GigaChat-Pro", "GigaChat-Max", "GigaChat-2", "GigaChat-2-Pro", "GigaChat-2-Max", "GigaChat-3-Ultra"]
    default_model = "GigaChat-2"
    supports_streaming = True

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        o = self.options
        self.scope = o.get("scope", "GIGACHAT_API_PERS")
        self.oauth_url = o.get("oauth_url", "https://ngw.devices.sberbank.ru:9443/api/v2/oauth")
        bases = [o.get("base_url", "https://api.giga.chat/v1"), o.get("legacy_base_url")]
        self.bases = [b.rstrip("/") for b in bases if b]
        self._ctx = o.get("ssl_context")
        if self._ctx is None:
            self._ctx = http.build_ssl_context(o.get("verify", "auto") != "off", o.get("ca_files") or [])
        self._lock = threading.Lock()
        self._token = ""
        self._expires = 0.0
        self._base_ix = 0

    # --- токен
    def _fetch_token(self) -> None:
        resp = http.request(
            "POST", self.oauth_url, timeout=self.timeout, context=self._ctx, cancel=self.cancel,
            headers={"Authorization": f"Basic {self.api_key}", "RqUID": str(uuid.uuid4()),
                     "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            data=f"scope={self.scope}".encode("ascii"))
        if resp.status in (400, 401, 403):
            raise AuthError("GigaChat отклонил ключ авторизации. Проверьте ключ и тариф (scope): "
                            + http.error_message(resp))
        http.raise_for_status(resp, "GigaChat (получение токена)")
        d = resp.json()
        self._token = d["access_token"]
        exp = float(d.get("expires_at", 0))
        exp = exp / 1000 if exp > 1e11 else exp  # API отдаёт миллисекунды
        self._expires = exp if exp else time.time() + 25 * 60

    def _get_token(self, force: bool = False) -> str:
        with self._lock:
            if force or not self._token or time.time() > self._expires - 60:
                try:
                    self._fetch_token()
                except CertificateError as e:
                    raise CertificateError(CERT_HELP) from e
            return self._token

    # --- чат
    def _post_chat(self, body: dict, token: str, stream: bool = False):
        """Обычный запрос -> Response; stream=True -> StreamResponse. Основной адрес API, при сетевом сбое — запасной."""
        last_exc: Exception | None = None
        n = len(self.bases)
        for k in range(n):
            ix = (self._base_ix + k) % n
            url = self.bases[ix] + "/chat/completions"
            try:
                if stream:
                    resp = http.post_json_stream(url, body, timeout=self.timeout, context=self._ctx, cancel=self.cancel,
                                                 headers={"Authorization": f"Bearer {token}"})
                else:
                    resp = http.post_json(url, body, timeout=self.timeout, context=self._ctx, cancel=self.cancel,
                                          headers={"Authorization": f"Bearer {token}"})
                self._base_ix = ix
                return resp
            except CertificateError as e:
                raise CertificateError(CERT_HELP) from e
            except NetworkError as e:  # пробуем запасной адрес
                last_exc = e
        raise last_exc or NetworkError("Нет соединения с GigaChat.")

    def _body(self, system: str, user: str, temperature: float, max_tokens: int) -> dict:
        messages = []
        if system.strip():
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        return {"model": self.model, "messages": messages, "temperature": float(temperature),
                "max_tokens": int(max_tokens)}

    def chat(self, system: str, user: str, temperature: float, max_tokens: int) -> ChatResult:
        body = self._body(system, user, temperature, max_tokens)
        self._check_cancel()
        resp = self._post_chat(body, self._get_token())
        if resp.status == 401:  # токен мог истечь раньше срока
            resp = self._post_chat(body, self._get_token(force=True))
        http.raise_for_status(resp, "GigaChat")
        data = resp.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise ApiError("GigaChat вернул ответ неожиданного формата.", body=resp.text()[:500]) from e
        return ChatResult(text=text, tokens=(data.get("usage") or {}).get("total_tokens"))

    def chat_stream(self, system: str, user: str, temperature: float, max_tokens: int,
                    on_chunk: Callable[[str], None]) -> ChatResult:
        body = self._body(system, user, temperature, max_tokens)
        body["stream"] = True
        self._check_cancel()
        sr = self._post_chat(body, self._get_token(), stream=True)
        if sr.status == 401:
            sr.close()
            sr = self._post_chat(body, self._get_token(force=True), stream=True)
        if sr.status >= 400:
            http.raise_for_status(sr.error_response(), "GigaChat")
        return consume_openai_stream(sr, on_chunk, self.cancel, "GigaChat")
