"""Автодобавление BOM к UTF-8 файлам (раздел 8 ТЗ)."""
from __future__ import annotations

import codecs
import fnmatch
import logging
import os
import shutil
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Iterator

log = logging.getLogger("littleagent.bom")
BOM = b"\xef\xbb\xbf"
_CHUNK = 1 << 20


class BomStatus(Enum):
    ADDED = "добавлен BOM"
    HAS_BOM = "BOM уже есть"
    NOT_UTF8 = "не UTF-8, пропущен"
    EMPTY = "пустой файл, пропущен"
    LOCKED = "файл заблокирован, пропущен"
    ERROR = "ошибка"


def parse_masks(masks: str | Iterable[str]) -> list[str]:
    if isinstance(masks, str):
        masks = masks.replace(",", ";").split(";")
    return [m.strip() for m in masks if m.strip()]


def matches(name: str, masks: list[str]) -> bool:
    low = name.lower()
    return any(fnmatch.fnmatch(low, m.lower()) for m in masks)


def iter_files(folders: Iterable[Path | str], masks: list[str], recursive: bool = True) -> Iterator[Path]:
    seen: set[Path] = set()
    for folder in folders:
        root = Path(folder)
        if not root.is_dir():
            continue
        walker = os.walk(root) if recursive else [(str(root), [], [p.name for p in root.iterdir() if p.is_file()])]
        for dirpath, _dirs, files in walker:
            for name in sorted(files):
                p = Path(dirpath) / name
                if matches(name, masks) and p not in seen:
                    seen.add(p)
                    yield p


def _is_valid_utf8(path: Path) -> bool:
    dec = codecs.getincrementaldecoder("utf-8")()
    with open(path, "rb") as f:
        while chunk := f.read(_CHUNK):
            try:
                dec.decode(chunk)
            except UnicodeDecodeError:
                return False
    try:
        dec.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def add_bom(path: Path | str) -> BomStatus:
    """Добавляет BOM атомарно (временный файл + замена). Ничего не меняет в случае неудачи."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.bomtmp")
    try:
        with open(path, "rb") as f:
            head = f.read(3)
        if head == BOM:
            return BomStatus.HAS_BOM
        if path.stat().st_size == 0:
            return BomStatus.EMPTY
        if not _is_valid_utf8(path):
            return BomStatus.NOT_UTF8
        with open(path, "rb") as src, open(tmp, "wb") as dst:
            dst.write(BOM)
            shutil.copyfileobj(src, dst, _CHUNK)
            dst.flush()
            os.fsync(dst.fileno())
        try:
            shutil.copystat(path, tmp)
        except OSError:
            pass
        os.replace(tmp, path)
        return BomStatus.ADDED
    except PermissionError:
        return BomStatus.LOCKED
    except OSError as e:
        log.warning("BOM: ошибка файла %s: %s", path, e)
        return BomStatus.ERROR
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


@dataclass
class BomReport:
    added: list[Path] = field(default_factory=list)
    skipped: list[tuple[Path, BomStatus]] = field(default_factory=list)
    checked: int = 0

    def summary(self) -> str:
        return f"Проверено файлов: {self.checked}, добавлен BOM: {len(self.added)}, пропущено: {len(self.skipped)}"


def run_once(folders: Iterable[Path | str], masks: str | Iterable[str],
             cancel: threading.Event | None = None) -> BomReport:
    rep = BomReport()
    ms = parse_masks(masks)
    for p in iter_files(folders, ms):
        if cancel is not None and cancel.is_set():
            break
        rep.checked += 1
        st = add_bom(p)
        if st is BomStatus.ADDED:
            rep.added.append(p)
            log.info("BOM добавлен: %s", p)
        elif st is not BomStatus.HAS_BOM:
            rep.skipped.append((p, st))
            if st in (BomStatus.NOT_UTF8, BomStatus.LOCKED, BomStatus.ERROR):
                log.info("BOM пропуск (%s): %s", st.value, p)
    return rep


class BomWatcher:
    """Периодическая проверка в фоновом потоке. По умолчанию выключена (enabled=False)."""

    def __init__(self, get_config: Callable[[], dict], on_report: Callable[[BomReport], None] | None = None):
        self._get = get_config
        self._on = on_report
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._wake = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="bom-watcher", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        """Применить изменённые настройки немедленно (проверка и новый интервал)."""
        self._wake.set()

    def check_now(self) -> BomReport:
        cfg = self._get()
        rep = run_once(cfg.get("folders", []), cfg.get("masks", "*.csv;*.txt"), self._stop)
        if self._on:
            self._on(rep)
        return rep

    def _loop(self) -> None:
        while not self._stop.is_set():
            cfg = self._get()
            if cfg.get("enabled"):
                try:
                    self.check_now()
                except Exception:  # noqa: BLE001
                    log.exception("Ошибка проверки BOM")
            self._wake.wait(max(1.0, float(cfg.get("interval_min", 10)) * 60))
            self._wake.clear()
