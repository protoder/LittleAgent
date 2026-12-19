"""Клиент автообновления (раздел 12 ТЗ): проверка сервера, скачивание в start/, проверка SHA-256 и подписи.

Формат ответа сервера (update.json):
  {"manifest": {"version": "1.2.0", "base_url": "https://host/files/",
                "files": [{"path": "относительный/путь/внутри/app", "sha256": "...", "size": 123}]},
   "signature": "<base64 Ed25519 по каноническому JSON манифеста>"}
Файлы скачиваются в start/.download/, и только после полной проверки переносятся в start/;
маркер start/update.json пишется последним — лаунчер применяет только «готовые» обновления.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import urllib.parse
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from launcher import apply as applier
from launcher import manifest as mf
from launcher import pubkey

from . import netio
from .errors import AgentError, CancelledError

log = logging.getLogger("littleagent.updater")


@dataclass
class UpdateInfo:
    version: str
    manifest: dict
    signature: str
    base_url: str

    @property
    def files(self) -> list[dict]:
        return self.manifest["files"]


def check(update_url: str, current_version: str, public_key: bytes | None = None, timeout: float = 20,
          request=netio.request, cancel: threading.Event | None = None) -> UpdateInfo | None:
    """Возвращает UpdateInfo, если на сервере версия новее, иначе None."""
    key = public_key if public_key is not None else pubkey.public_key()
    if not key:
        raise AgentError("В программе не задан публичный ключ проверки обновлений (launcher/pubkey.py).")
    resp = request("GET", update_url, timeout=timeout, cancel=cancel)
    netio.raise_for_status(resp, "сервера обновлений")
    try:
        doc = resp.json()
        man, sig = doc["manifest"], doc["signature"]
        version = str(man["version"])
    except (ValueError, KeyError, TypeError) as e:
        raise AgentError("Ответ сервера обновлений имеет неверный формат.") from e
    if not mf.verify_manifest(man, sig, key):
        raise AgentError("Подпись обновления недействительна — обновление отклонено.")
    if not mf.is_newer(version, current_version):
        return None
    for f in man.get("files", []):
        if mf.safe_relpath(f.get("path", "")) is None:
            raise AgentError(f"В манифесте недопустимый путь: {f.get('path')!r}")
    return UpdateInfo(version, man, sig, str(man.get("base_url") or update_url.split("?", 1)[0].rsplit("/", 1)[0] + "/"))


def pending_version(start_dir: Path) -> str | None:
    """Версия уже скачанного и ожидающего применения обновления."""
    try:
        return str(json.loads((Path(start_dir) / applier.MARKER).read_text(encoding="utf-8-sig"))["manifest"]["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def download(info: UpdateInfo, start_dir: Path | str, progress: Callable[[int, int, str], None] | None = None,
             cancel: threading.Event | None = None, timeout: float = 120, request=netio.request) -> Path:
    start = Path(start_dir)
    tmp = start / ".download"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    files = info.files
    base = info.base_url if info.base_url.endswith("/") else info.base_url + "/"
    try:
        for n, f in enumerate(files):
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            rel = mf.safe_relpath(f["path"])
            if progress:
                progress(n, len(files), rel)
            resp = request("GET", urllib.parse.urljoin(base, urllib.parse.quote(rel)), timeout=timeout, cancel=cancel)
            netio.raise_for_status(resp, "сервера обновлений")
            dst = tmp / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(resp.body)
        _commit(info, start, tmp)
        if progress:
            progress(len(files), len(files), "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("Обновление %s скачано в %s", info.version, start)
    return start / applier.MARKER


def _commit(info: UpdateInfo, start: Path, tmp: Path) -> None:
    """Файлы лежат в tmp: проверить SHA-256, заменить содержимое start/ и последним записать маркер update.json."""
    files = info.files
    problems = mf.check_files(tmp, info.manifest)
    if problems:
        raise AgentError("Проверка скачанных файлов не пройдена: " + "; ".join(problems[:3]))
    for child in start.iterdir():
        if child.name != ".download":
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    for f in files:
        rel = mf.safe_relpath(f["path"])
        dst = start / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        netio.replace_with_retry(tmp / rel, dst)
    marker_tmp = start / ".update.json.tmp"
    marker_tmp.write_text(json.dumps({"manifest": info.manifest, "signature": info.signature},
                                     ensure_ascii=False, indent=1), encoding="utf-8")
    netio.replace_with_retry(marker_tmp, start / applier.MARKER)


def check_and_download(update_url: str, current_version: str, start_dir: Path, progress=None, cancel=None,
                       **kw) -> UpdateInfo | None:
    """Целиком: проверить и, если есть новее (и ещё не скачано), скачать."""
    info = check(update_url, current_version, cancel=cancel, **{k: v for k, v in kw.items() if k in ("public_key", "request", "timeout")})
    if info is None:
        return None
    pend = pending_version(start_dir)
    if pend and not mf.is_newer(info.version, pend):
        return info  # уже ждёт применения
    download(info, start_dir, progress, cancel)
    return info


# ------------------------------------------------------------------ обновление одним архивом
ARCHIVE_MANIFEST = "update.json"
MAX_ARCHIVE_BYTES = 1 << 30  # 1 ГБ


def _validators(url: str, request, timeout: float, cancel) -> str:
    """ETag / Last-Modified / Content-Length архива (HEAD) — чтобы не качать архив зря. Пусто, если сервер не сказал."""
    try:
        resp = request("HEAD", url, timeout=timeout, cancel=cancel)
    except CancelledError:
        raise
    except AgentError:
        return ""
    if resp.status >= 400:
        return ""
    vals = [netio.header(resp, h) or "" for h in ("ETag", "Last-Modified", "Content-Length")]
    return "|".join(vals) if any(vals) else ""


def _state_read(path: Path | None) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8-sig")) if path else {}
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _state_write(path: Path | None, url: str, version: str, validators: str) -> None:
    if not path or not validators:
        return
    d = _state_read(path)
    d[url] = {"version": version, "validators": validators}
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(d, indent=1), encoding="utf-8")
    except OSError:
        pass


def _find_manifest_member(zf: zipfile.ZipFile) -> str | None:
    """update.json в корне архива или в единственной папке верхнего уровня."""
    names = [n for n in zf.namelist() if n.endswith(ARCHIVE_MANIFEST) and (n == ARCHIVE_MANIFEST or n.endswith("/" + ARCHIVE_MANIFEST))]
    names = [n for n in names if n.count("/") <= 1]
    return min(names, key=lambda n: n.count("/")) if names else None


def check_and_download_archive(url: str, current_version: str, start_dir: Path, progress=None, cancel=None,
                               public_key: bytes | None = None, timeout: float = 120, request=netio.request,
                               state_file: Path | None = None, download_file=netio.download_file) -> UpdateInfo | None:
    """По адресу лежит zip-архив: в нём update.json (подписанный манифест) и файлы из него (в т. ч. AgentManager.exe).
    Архив скачивается целиком, но в start/ попадает только то, что перечислено в манифесте и прошло проверку подписи
    и SHA-256; ничего не распаковывается «как есть». Возвращает UpdateInfo, если версия новее, иначе None."""
    key = public_key if public_key is not None else pubkey.public_key()
    if not key:
        raise AgentError("В программе не задан публичный ключ проверки обновлений (launcher/pubkey.py).")
    start = Path(start_dir)
    validators = _validators(url, request, min(timeout, 20), cancel)
    seen = _state_read(state_file).get(url) or {}
    if validators and seen.get("validators") == validators and seen.get("version") == current_version:
        return None  # архив не менялся с прошлой проверки, и в нём не было ничего новее
    work = start / ".download-arch"
    tmp = start / ".download"
    shutil.rmtree(work, ignore_errors=True)
    shutil.rmtree(tmp, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    tmp.mkdir(parents=True, exist_ok=True)
    archive = work / "update.zip"
    try:
        def dl_progress(done, total):
            if progress and total:
                progress(0, 1, f"архив {done * 100 // total}%")
            if done > MAX_ARCHIVE_BYTES:
                raise AgentError("Архив обновления слишком большой.")
        download_file(url, archive, timeout=timeout, cancel=cancel, progress=dl_progress)
        try:
            zf = zipfile.ZipFile(archive)
        except zipfile.BadZipFile as e:
            raise AgentError("По адресу обновления лежит не zip-архив.") from e
        with zf:
            member = _find_manifest_member(zf)
            if member is None:
                raise AgentError("В архиве обновления нет update.json.")
            prefix = member[: -len(ARCHIVE_MANIFEST)]
            try:
                doc = json.loads(zf.read(member).decode("utf-8-sig"))
                man, sig, version = doc["manifest"], doc["signature"], str(doc["manifest"]["version"])
                files = list(man["files"])
            except (ValueError, KeyError, TypeError) as e:
                raise AgentError("update.json в архиве имеет неверный формат.") from e
            if not mf.verify_manifest(man, sig, key):
                raise AgentError("Подпись обновления недействительна — обновление отклонено.")
            if not mf.is_newer(version, current_version):
                _state_write(state_file, url, current_version, validators)
                return None
            info = UpdateInfo(version, man, sig, "")
            for n, f in enumerate(files):
                if cancel is not None and cancel.is_set():
                    raise CancelledError()
                rel = mf.safe_relpath(f.get("path", ""))
                if rel is None:
                    raise AgentError(f"В манифесте недопустимый путь: {f.get('path')!r}")
                try:
                    zi = zf.getinfo(prefix + rel)
                except KeyError as e:
                    raise AgentError(f"В архиве нет файла {rel}.") from e
                if zi.file_size != f.get("size", zi.file_size):
                    raise AgentError(f"Размер {rel} в архиве не совпадает с манифестом.")
                if progress:
                    progress(n, len(files), rel)
                dst = tmp / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(zi) as src, open(dst, "wb") as out:
                    shutil.copyfileobj(src, out)
        _commit(info, start, tmp)
        if progress:
            progress(len(files), len(files), "")
    except zipfile.BadZipFile as e:  # повреждённый или подменённый файл внутри архива (не сошлась CRC)
        raise AgentError(f"Архив обновления повреждён: {e}") from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("Обновление %s из архива %s скачано в %s", info.version, url, start)
    return info


def check_and_download_any(urls: list[str], current_version: str, start_dir: Path, progress=None, cancel=None,
                           **kw) -> UpdateInfo | None:
    """Адрес — архив (zip с update.json и файлами) или, если оканчивается на .json, прежний манифест.
    Источники пробуются по порядку (основной, затем запасной). Первый, что ответил исправно, решает:
    есть обновление (скачано) или версия последняя. Если не ответил ни один — ошибка со списком причин."""
    urls = [u.strip() for u in urls if u and u.strip()]
    if not urls:
        raise AgentError("Адрес сервера обновлений не задан (Файл → Настройки).")
    errors: list[str] = []
    for u in urls:
        try:
            if urllib.parse.urlsplit(u).path.lower().endswith(".json"):  # прежний режим: манифест и файлы отдельно
                return check_and_download(u, current_version, start_dir, progress, cancel, **kw)
            return check_and_download_archive(u, current_version, Path(start_dir), progress, cancel, **kw)
        except CancelledError:
            raise
        except AgentError as e:
            log.info("Источник обновлений %s недоступен: %s", u, e)
            errors.append(f"{u}: {e}")
    raise AgentError("Не удалось получить обновление ни с одного адреса:\n" + "\n".join(errors))
