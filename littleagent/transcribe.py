"""Аудио/видео -> текст (раздел 5 ТЗ). Распознавание — за интерфейсом Transcriber."""
from __future__ import annotations

import logging
import shutil
import tempfile
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Callable

from . import exchange, netio, pyrunner, tools_dl
from .errors import AgentError, ApiError, CancelledError

log = logging.getLogger("littleagent.transcribe")
BITRATE_KBPS = 32                     # моно 16 кГц mp3: ~4 КБ/с
BYTES_PER_SEC = BITRATE_KBPS * 1000 // 8
Progress = Callable[[int, int, str], None]


class Transcriber(ABC):
    max_bytes: int = 24_000_000  # ограничение API на размер одного файла

    @abstractmethod
    def transcribe(self, audio_path: Path, language: str | None = None, cancel: threading.Event | None = None) -> str:
        """Один аудиофрагмент (в пределах max_bytes) -> текст."""


class ProxyApiWhisper(Transcriber):
    """Распознавание речи ProxyAPI: POST {base}/audio/transcriptions (multipart: file, model[, language]); ответ {"text": …}."""

    max_bytes = 24_000_000

    def __init__(self, api_key: str, model: str = "openai/gpt-4o-mini-transcribe", base_url: str = "https://api.proxyapi.ru/v1",
                 timeout: float = 600, ssl_context=None):
        self.api_key, self.model, self.timeout = api_key.strip(), model, timeout
        self.base_url = base_url.rstrip("/")
        self.ssl_context = ssl_context

    def transcribe(self, audio_path: Path, language: str | None = None, cancel: threading.Event | None = None) -> str:
        audio_path = Path(audio_path)
        fields = {"model": self.model}
        if language:
            fields["language"] = language
        body, ctype = netio.encode_multipart(fields, {"file": (audio_path.name, audio_path.read_bytes())})
        entry = exchange.LOG.start(f"ProxyAPI / {self.model}", f"Распознавание речи\n\nФайл: {audio_path.name}, {len(body)} байт")
        try:
            text = self._send(body, ctype, cancel)
        except BaseException as e:
            exchange.LOG.finish(entry, f"ОШИБКА: {e}", "ошибка", 0.0)
            raise
        exchange.LOG.finish(entry, text, "получен", 0.0)
        return text

    def _send(self, body: bytes, ctype: str, cancel) -> str:
        resp = netio.request("POST", self.base_url + "/audio/transcriptions", data=body, timeout=self.timeout,
                             headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": ctype},
                             context=self.ssl_context, cancel=cancel)
        netio.raise_for_status(resp, "ProxyAPI (распознавание)")
        try:
            return str(resp.json()["text"]).strip()
        except (ValueError, KeyError, TypeError):
            return resp.text().strip()


def _run(cmd: list[str], cancel: threading.Event | None, what: str) -> None:
    lines: list[str] = []
    rc = pyrunner.run_streaming(cmd, Path.cwd(), lines.append, cancel)
    if cancel is not None and cancel.is_set():
        raise CancelledError()
    if rc != 0:
        raise AgentError(f"ffmpeg не смог {what}: " + " | ".join(lines[-3:]))


def prepare_audio(media: Path, ffmpeg: Path, out_dir: Path, cancel=None) -> Path:
    """Извлекает звук и сжимает: моно, 16 кГц, mp3 32 кбит/с."""
    out = out_dir / "audio.mp3"
    _run([str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(media), "-vn", "-ac", "1", "-ar", "16000",
          "-b:a", f"{BITRATE_KBPS}k", str(out)], cancel, "извлечь звук")
    if not out.exists() or out.stat().st_size == 0:
        raise AgentError("В файле не найдена звуковая дорожка.")
    return out


def split_audio(audio: Path, ffmpeg: Path, max_bytes: int, out_dir: Path, cancel=None) -> list[Path]:
    """Нарезает на фрагменты не больше max_bytes (по времени, с запасом 10%)."""
    if audio.stat().st_size <= max_bytes:
        return [audio]
    seconds = max(1, int(max_bytes * 0.9) // BYTES_PER_SEC)
    pattern = out_dir / "chunk_%04d.mp3"
    _run([str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(audio), "-f", "segment",
          "-segment_time", str(seconds), "-c", "copy", str(pattern)], cancel, "нарезать звук")
    chunks = sorted(out_dir.glob("chunk_*.mp3"))
    if not chunks:
        raise AgentError("Не удалось нарезать звук на фрагменты.")
    return chunks


def transcribe_media(media: Path | str, transcriber: Transcriber, language: str | None = None,
                     cancel: threading.Event | None = None, progress: Progress | None = None,
                     ffmpeg: Path | None = None) -> str:
    media = Path(media)
    if not media.is_file():
        raise AgentError(f"Файл не найден: {media}")
    ff = ffmpeg or tools_dl.require_tool("ffmpeg")
    work = Path(tempfile.mkdtemp(prefix="la_audio_"))
    try:
        if progress:
            progress(0, 1, "Извлечение звука…")
        audio = prepare_audio(media, ff, work, cancel)
        chunks = split_audio(audio, ff, transcriber.max_bytes, work, cancel)
        parts = []
        for i, ch in enumerate(chunks, 1):
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            if progress:
                progress(i - 1, len(chunks), f"Распознавание: фрагмент {i} из {len(chunks)}")
            parts.append(transcriber.transcribe(ch, language, cancel))
        if progress:
            progress(len(chunks), len(chunks), "Готово")
        return "\n".join(p for p in parts if p)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def save_text(text: str, path: Path | str) -> Path:
    p = Path(path)
    p.write_text(text, encoding="utf-8")
    return p
