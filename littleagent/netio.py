"""Тонкая обёртка над urllib: запросы, multipart, TLS-контекст, понятные ошибки."""
from __future__ import annotations

import http.client
import json
import mimetypes
import socket
import ssl
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event

from .errors import (ApiError, AuthError, CancelledError, CertificateError, NetworkError,
                     PaymentError, RateLimitError, TimeoutError_)

USER_AGENT = "LittleAgent/0.1"


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict[str, str] = field(default_factory=dict)

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.body.decode("utf-8-sig"))


# ---------------------------------------------------------------- TLS
def load_ca_file(ctx: ssl.SSLContext, path: Path) -> None:
    """Добавить сертификат в контекст. Поддерживаются PEM и DER (.cer)."""
    data = Path(path).read_bytes()
    if b"-----BEGIN CERTIFICATE-----" in data:
        ctx.load_verify_locations(cadata=data.decode("ascii", errors="ignore"))
    else:
        ctx.load_verify_locations(cadata=ssl.DER_cert_to_PEM_cert(data))


def find_ca_files(certs_dir: Path) -> list[Path]:
    if not certs_dir.is_dir():
        return []
    return sorted(p for p in certs_dir.iterdir() if p.suffix.lower() in (".pem", ".crt", ".cer"))


def build_ssl_context(verify: bool = True, extra_ca: list[Path] | None = None) -> ssl.SSLContext:
    """Системное хранилище (на Windows — Windows cert store) + дополнительные сертификаты."""
    if not verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    ctx = ssl.create_default_context()
    for p in extra_ca or []:
        try:
            load_ca_file(ctx, p)
        except (OSError, ssl.SSLError, ValueError):
            continue  # битый файл сертификата не должен ломать остальное
    return ctx


# ---------------------------------------------------------------- запросы
def request(method: str, url: str, *, headers: dict[str, str] | None = None, data: bytes | None = None,
            timeout: float = 60, context: ssl.SSLContext | None = None, cancel: Event | None = None) -> Response:
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=context) as r:
            return Response(r.status, r.read(), dict(r.headers.items()))
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:  # noqa: BLE001
            body = b""
        return Response(e.code, body, dict(e.headers.items()) if e.headers else {})
    except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError, ConnectionError, OSError) as e:
        raise translate_net_error(e) from e


def translate_net_error(e: BaseException) -> AgentError:
    """Сетевое исключение -> понятная ошибка программы."""
    reason = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(reason, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
        return CertificateError("Не удалось проверить сертификат сервера.")
    if isinstance(reason, (socket.timeout, TimeoutError)):
        return TimeoutError_("Сервер не ответил вовремя (таймаут).")
    if isinstance(reason, ssl.SSLError):
        # сертификат тут ни при чём (он разобран выше): соединение оборвано или испорчено по пути. Это можно повторить.
        return NetworkError(f"Ошибка TLS при соединении с сервером. Причина: {reason}. "
                            "Проверьте VPN, прокси и проверку HTTPS в антивирусе.")
    return NetworkError("Нет соединения с сервером. Проверьте интернет.")


# ---------------------------------------------------------------- потоковый ответ (SSE)
class StreamResponse:
    """Открытый ответ, читаемый построчно по мере поступления. Закрывается сам по окончании чтения."""

    def __init__(self, status: int, headers: dict[str, str], raw, body: bytes = b""):
        self.status, self.headers, self.raw, self.body = status, headers, raw, body

    def close(self) -> None:
        if self.raw is not None:
            try:
                self.raw.close()
            except Exception:  # noqa: BLE001
                pass

    def error_response(self) -> Response:
        """Для кода >= 400: тело ошибки как обычный Response (для raise_for_status)."""
        body = self.body
        if not body and self.raw is not None:
            try:
                body = self.raw.read()
            except Exception:  # noqa: BLE001
                body = b""
        self.close()
        return Response(self.status, body, self.headers)

    def _abort(self) -> None:
        """Оборвать чтение немедленно: закрыть сокет, чтобы заблокированный recv вернулся."""
        try:
            self.raw.fp.raw._sock.shutdown(socket.SHUT_RDWR)
        except Exception:  # noqa: BLE001
            pass
        self.close()

    def iter_lines(self, cancel: Event | None = None):
        """Строки ответа без перевода строки. «Отмена» обрывает чтение сразу (CancelledError)."""
        import threading
        done = threading.Event()
        if cancel is not None:
            def watch() -> None:
                while not done.is_set():
                    if cancel.wait(0.1):
                        if not done.is_set():
                            self._abort()
                        return
            threading.Thread(target=watch, daemon=True, name="stream-cancel").start()
        try:
            while True:
                try:
                    line = self.raw.readline()
                except (OSError, ValueError, AttributeError, http.client.HTTPException) as e:
                    if cancel is not None and cancel.is_set():
                        raise CancelledError() from e
                    if isinstance(e, (socket.timeout, TimeoutError)):
                        raise TimeoutError_("Сервер долго не присылал данные (таймаут).") from e
                    raise NetworkError("Соединение прервано во время получения ответа.") from e
                if not line:
                    if cancel is not None and cancel.is_set():
                        raise CancelledError()
                    return
                yield line.rstrip(b"\r\n")
        finally:
            done.set()
            self.close()


def open_stream(method: str, url: str, *, headers: dict[str, str] | None = None, data: bytes | None = None,
                timeout: float = 60, context: ssl.SSLContext | None = None, cancel: Event | None = None) -> StreamResponse:
    """Открывает соединение и возвращает ответ, не дочитывая тело. timeout — пауза между порциями данных."""
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        r = urllib.request.urlopen(req, timeout=timeout, context=context)
        return StreamResponse(r.status, dict(r.headers.items()), r)
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:  # noqa: BLE001
            body = b""
        return StreamResponse(e.code, dict(e.headers.items()) if e.headers else {}, None, body)
    except (urllib.error.URLError, socket.timeout, TimeoutError, ssl.SSLError, ConnectionError, OSError) as e:
        raise translate_net_error(e) from e


def post_json_stream(url: str, payload: dict, *, headers: dict[str, str] | None = None, **kw) -> StreamResponse:
    h = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    h.update(headers or {})
    return open_stream("POST", url, headers=h, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), **kw)


def header(resp: Response, name: str) -> str | None:
    low = name.lower()
    for k, v in resp.headers.items():
        if k.lower() == low:
            return v
    return None


def retry_after_seconds(resp: Response) -> float | None:
    v = header(resp, "Retry-After")
    try:
        return max(0.0, float(v)) if v is not None else None
    except ValueError:
        return None  # дата в формате HTTP не разбираем — используем обычную паузу


def replace_with_retry(src: Path, dst: Path, cancel: Event | None = None) -> None:
    """os.replace, который терпеливо ждёт освобождения файла. На Windows только что записанный файл занят антивирусом
    или индексатором (WinError 32/33 «файл занят другим процессом»). Пока файл занят, попытки повторяются с растущей
    паузой (0,25 с → до 5 с) без ограничения по времени — до успеха или отмены (cancel). Любая другая ошибка доступа
    (настоящий запрет) после 10 попыток пробрасывается."""
    import os
    import time
    delay, other_errors = 0.25, 0
    while True:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        try:
            os.replace(src, dst)
            return
        except PermissionError as e:
            if getattr(e, "winerror", None) not in (32, 33):
                other_errors += 1
                if other_errors >= 10:
                    raise
            time.sleep(delay)
            delay = min(delay * 1.5, 5.0)


def download_file(url: str, dest: Path, *, timeout: float = 60, context: ssl.SSLContext | None = None,
                  cancel: Event | None = None, progress=None, headers: dict[str, str] | None = None) -> None:
    """Потоковая загрузка большого файла на диск (во временный файл, затем замена)."""
    import os
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    h = {"User-Agent": USER_AGENT}
    h.update(headers or {})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout, context=context) as r, \
                open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while chunk := r.read(1 << 16):
                if cancel is not None and cancel.is_set():
                    raise CancelledError()
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
        replace_with_retry(tmp, dest, cancel)
    except urllib.error.HTTPError as e:
        raise_for_status(Response(e.code, b""), "сервера загрузки")
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise TimeoutError_("Сервер не ответил вовремя (таймаут).") from e
        raise NetworkError("Нет соединения с сервером. Проверьте интернет.") from e
    except (socket.timeout, TimeoutError) as e:
        raise TimeoutError_("Сервер не ответил вовремя (таймаут).") from e
    except OSError as e:
        raise NetworkError(f"Ошибка загрузки: {e}") from e
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def post_json(url: str, payload: dict, *, headers: dict[str, str] | None = None, **kw) -> Response:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    h.update(headers or {})
    return request("POST", url, headers=h, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), **kw)


def encode_multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes]]) -> tuple[bytes, str]:
    boundary = "----LittleAgent" + uuid.uuid4().hex
    parts: list[bytes] = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8"))
    for k, (fname, content) in files.items():
        ctype = mimetypes.guess_type(fname)[0] or "application/octet-stream"
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
                      f"Content-Type: {ctype}\r\n\r\n").encode("utf-8") + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def error_message(resp: Response) -> str:
    """Достаёт текст ошибки из тела ответа (форматы OpenAI/GigaChat)."""
    try:
        d = resp.json()
        if isinstance(d, list) and d and isinstance(d[0], dict):  # Google присылает ошибку списком
            d = d[0]
        if isinstance(d, dict):
            err = d.get("error")
            if isinstance(err, dict) and err.get("message"):
                return str(err["message"])
            if isinstance(err, str):
                return err
            for k in ("message", "detail"):
                if d.get(k):
                    return str(d[k])
    except ValueError:
        pass
    return resp.text()[:300]


def raise_for_status(resp: Response, who: str = "сервера") -> None:
    if resp.status < 400:
        return
    detail = error_message(resp)
    s = resp.status
    if s in (401, 403):
        raise AuthError(f"Неверный или просроченный ключ API ({who}). {detail}".strip())
    if s == 402:
        raise PaymentError(f"Недостаточно средств, не оплачен тариф или исчерпан бюджет ключа ({who}). {detail} "
                           "Если баланс не пуст — уменьшите max_tokens: стоимость оценивается с запасом на самый длинный ответ.".strip())
    if s == 429:
        err = RateLimitError(f"Превышен лимит запросов ({who}). Уменьшите число потоков или подождите. {detail}".strip())
        err.retry_after = retry_after_seconds(resp)
        raise err
    if s in (408, 504):
        raise TimeoutError_(f"Сервер {who} не ответил вовремя (код {s}).")
    if s in (502, 503):
        err2 = ApiError(f"Сервис {who} временно недоступен (код {s}). Повторите запрос позже. {detail}".strip(), status=s, body=resp.text())
        err2.retry_after = retry_after_seconds(resp)
        raise err2
    raise ApiError(f"Ошибка {who}: код {s}. {detail}".strip(), status=s, body=resp.text())
