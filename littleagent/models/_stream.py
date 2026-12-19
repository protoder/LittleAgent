"""Разбор потока SSE в формате OpenAI/GigaChat (общий для провайдеров; имя с «_» — реестр моделей его пропускает)."""
from __future__ import annotations

import itertools
import json
from threading import Event
from typing import Callable, Iterator

from .. import netio
from ..errors import ApiError
from .base import ChatResult


def iter_sse(lines) -> Iterator[str]:
    """Из строк потока достаёт данные событий: «data: …». Комментарии и «event:» пропускаются."""
    for line in lines:
        if line.startswith(b"data:"):
            yield line[5:].strip().decode("utf-8", errors="replace")


def _err_text(err) -> str:
    if isinstance(err, dict):
        return str(err.get("message") or err)
    return str(err)


def consume_openai_stream(sr: netio.StreamResponse, on_chunk: Callable[[str], None], cancel: Event | None,
                          who: str) -> ChatResult:
    """Читает поток чата, отдаёт куски текста в on_chunk, возвращает полный текст и число токенов (если сервер прислал)."""
    lines = sr.iter_lines(cancel)
    first = next((ln for ln in lines if ln.strip()), None)
    if first is None:
        return ChatResult("", None)
    if not first.startswith((b"data:", b":", b"event:", b"id:", b"retry:")):
        # сервер проигнорировал stream=true и прислал обычный JSON-ответ — разбираем его целиком
        raw = b"\n".join([first, *lines])
        try:
            d = json.loads(raw.decode("utf-8-sig"))
            text = d["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise ApiError(f"{who} вернул ответ неожиданного формата.", body=raw.decode("utf-8", "replace")[:500]) from e
        if text:
            on_chunk(text)
        return ChatResult(text, (d.get("usage") or {}).get("total_tokens"))
    parts: list[str] = []
    tokens: int | None = None
    for payload in iter_sse(itertools.chain([first], lines)):
        if payload == "[DONE]":
            break
        try:
            d = json.loads(payload)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        if d.get("error"):
            raise ApiError(f"Ошибка {who} во время получения ответа: {_err_text(d['error'])}")
        usage = d.get("usage")
        if isinstance(usage, dict) and usage.get("total_tokens") is not None:
            tokens = usage["total_tokens"]
        for ch in d.get("choices") or []:
            text = (ch.get("delta") or {}).get("content") if isinstance(ch, dict) else None
            if text:
                parts.append(text)
                on_chunk(text)
    return ChatResult("".join(parts), tokens)
