"""Рекламный баннер (раздел 11 ТЗ): загрузка в кэш, ротатор показа, очередь кликов с подтверждением."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import random
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import netio
from .errors import AgentError, CancelledError, NetworkError

log = logging.getLogger("littleagent.ads")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
MAX_IMAGE_BYTES = 10 * 1024 * 1024


@dataclass
class Ad:
    file: str
    title: str = ""
    description: str = ""
    url: str | None = None


def safe_name(name: str) -> bool:
    """Имя файла — только имя (без путей) и с разрешённым расширением картинки."""
    return bool(name) and name == os.path.basename(name.replace("\\", "/")) and not name.startswith(".") \
        and Path(name).suffix.lower() in IMAGE_EXT


def parse_manifest(data) -> list[Ad]:
    items = data.get("ads", []) if isinstance(data, dict) else data
    ads: list[Ad] = []
    for it in items if isinstance(items, list) else []:
        if not isinstance(it, dict) or not safe_name(str(it.get("file", ""))):
            continue
        ads.append(Ad(str(it["file"]), str(it.get("title") or it["file"]), str(it.get("description") or ""),
                      str(it["url"]) if it.get("url") else None))
    return ads


def load_cached(cache_dir: Path | str) -> list[Ad]:
    """Реклама из кэша (без интернета). Если кэш пуст — пустой список (баннер скрыт)."""
    cache = Path(cache_dir)
    try:
        data = json.loads((cache / "ads.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return []
    return [a for a in parse_manifest(data) if (cache / a.file).is_file()]


@dataclass
class SyncReport:
    ads: list[Ad] = field(default_factory=list)
    downloaded: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def sync_ads(source_url: str, cache_dir: Path | str, cancel: threading.Event | None = None,
             timeout: float = 30, request=netio.request) -> SyncReport:
    """Скачивает ads.json и все картинки из него в cache/ads (файлы с одинаковыми именами перезаписываются)."""
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    rep = SyncReport()
    manifest_url = source_url if source_url.lower().endswith(".json") else source_url.rstrip("/") + "/ads.json"
    base = manifest_url.rsplit("/", 1)[0] + "/"
    resp = request("GET", manifest_url, timeout=timeout, cancel=cancel)
    netio.raise_for_status(resp, "сервера рекламы")
    try:
        ads = parse_manifest(resp.json())
    except ValueError as e:
        raise AgentError("Манифест рекламы ads.json повреждён.") from e
    for ad in ads:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        try:
            r = request("GET", urllib.parse.urljoin(base, urllib.parse.quote(ad.file)), timeout=timeout, cancel=cancel)
            netio.raise_for_status(r, "сервера рекламы")
            if len(r.body) > MAX_IMAGE_BYTES:
                raise AgentError("файл слишком большой")
            _atomic_write(cache / ad.file, r.body)
            rep.downloaded.append(ad.file)
        except AgentError as e:
            if isinstance(e, CancelledError):
                raise
            rep.errors.append(f"{ad.file}: {e}")
            log.warning("Реклама: не загружен %s: %s", ad.file, e)
    _atomic_write(cache / "ads.json", resp.body)
    rep.ads = load_cached(cache)
    return rep


# ------------------------------------------------------------------ ротатор
class AdRotator:
    """Каждая реклама показывается `interval` секунд; порядок случайный, без повторов подряд,
    пока не показаны все. Время берётся из clock (подменяется в тестах)."""

    def __init__(self, ads: list[Ad] | None = None, clock: Callable[[], float] = time.monotonic,
                 rng: random.Random | None = None, interval: float = 20.0):
        self.clock = clock
        self.rng = rng or random.Random()
        self.interval = float(interval)
        self.ads: list[Ad] = []
        self._bag: list[Ad] = []
        self._current: Ad | None = None
        self._shown_at = 0.0
        self.set_ads(ads or [])

    def set_ads(self, ads: list[Ad]) -> None:
        cur_name = self._current.file if self._current else None
        self.ads = list(ads)
        self._current = next((a for a in self.ads if a.file == cur_name), None)
        self._bag = [a for a in self.ads if a is not self._current and (not self._current or a.file != cur_name)]
        self.rng.shuffle(self._bag)
        if self._current is None and self.ads:
            self._advance()

    def _advance(self) -> None:
        if not self.ads:
            self._current = None
            return
        if not self._bag:
            self._bag = list(self.ads)
            self.rng.shuffle(self._bag)
            if len(self._bag) > 1 and self._current and self._bag[-1].file == self._current.file:
                self._bag[0], self._bag[-1] = self._bag[-1], self._bag[0]  # pop() берёт с конца
        self._current = self._bag.pop()
        self._shown_at = self.clock()

    def current(self) -> Ad | None:
        return self._current

    def tick(self) -> Ad | None:
        """Вызывается часто (раз в секунду); при необходимости переключает рекламу."""
        if self._current is not None and self.clock() - self._shown_at >= self.interval:
            self._advance()
        return self._current

    def select(self, file: str) -> Ad | None:
        """Показать выбранную рекламу сразу; затем случайная ротация продолжается."""
        ad = next((a for a in self.ads if a.file == file), None)
        if ad is None:
            return self._current
        self._bag = [a for a in self._bag if a.file != file]
        self._current = ad
        self._shown_at = self.clock()
        return ad

    def seconds_left(self) -> float:
        return max(0.0, self.interval - (self.clock() - self._shown_at)) if self._current else 0.0


# ------------------------------------------------------------------ клики
@dataclass
class FlushReport:
    confirmed: int = 0
    failed: int = 0
    offline: bool = False


class ClickQueue:
    """Клики хранятся в data/clicks.json. Клик удаляется ТОЛЬКО после подтверждения сервером его id;
    без подтверждения остаётся и отправляется снова (id идемпотентен — сервер не должен создавать дубль)."""

    def __init__(self, path: Path | str, clock: Callable[[], float] = time.time,
                 id_factory: Callable[[], str] = lambda: uuid.uuid4().hex):
        self.path = Path(path)
        self.clock = clock
        self.id_factory = id_factory
        self._lock = threading.RLock()

    def _read(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
            return [c for c in data if isinstance(c, dict) and "id" in c] if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except (OSError, ValueError):
            try:
                os.replace(self.path, self.path.with_suffix(".bad"))
            except OSError:
                pass
            return []

    def _write(self, clicks: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(self.path, json.dumps(clicks, ensure_ascii=False, indent=1).encode("utf-8"))

    def add(self, ad_name: str) -> dict:
        with self._lock:
            click = {"id": self.id_factory(), "ad": ad_name,
                     "time": dt.datetime.fromtimestamp(self.clock(), dt.timezone.utc).isoformat()}
            clicks = self._read()
            clicks.append(click)
            self._write(clicks)
            return click

    def pending(self) -> list[dict]:
        with self._lock:
            return self._read()

    def flush(self, sender: Callable[[dict], dict]) -> FlushReport:
        """sender(click) -> ответ сервера (dict с полем id) или исключение. Подтверждением считается
        ответ, в котором id совпадает с отправленным."""
        rep = FlushReport()
        for click in self.pending():
            try:
                reply = sender(click)
            except NetworkError:
                rep.offline = True
                break
            except AgentError as e:
                rep.failed += 1
                log.warning("Клик %s не подтверждён: %s", click["id"], e)
                continue
            if isinstance(reply, dict) and reply.get("id") == click["id"] and reply.get("ok", True):
                with self._lock:
                    self._write([c for c in self._read() if c["id"] != click["id"]])
                rep.confirmed += 1
            else:
                rep.failed += 1  # нет подтверждения именно этого id — оставляем
        return rep


def http_sender(click_url: str, timeout: float = 15, request=netio.request) -> Callable[[dict], dict]:
    def send(click: dict) -> dict:
        resp = netio.post_json(click_url, click, timeout=timeout) if request is netio.request else \
            request("POST", click_url, headers={"Content-Type": "application/json"},
                    data=json.dumps(click).encode("utf-8"), timeout=timeout)
        netio.raise_for_status(resp, "сервера рекламы")
        try:
            return resp.json()
        except ValueError:
            return {}
    return send


def default_click_url(ads_url: str) -> str:
    base = ads_url if not ads_url.lower().endswith(".json") else ads_url.rsplit("/", 1)[0]
    return base.rstrip("/") + "/click"
