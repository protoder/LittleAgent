"""Поиск внешних утилит (ffmpeg, pandoc) в tools/ и PATH; скачивание в tools/ по запросу пользователя."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Callable

from . import netio, paths
from .errors import AgentError

log = logging.getLogger("littleagent.tools")
EXE = ".exe" if os.name == "nt" else ""

# Адреса загрузки (Windows x64). Не проверялись из среды разработки без сети — см. docs/PROGRESS.md.
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
PANDOC_RELEASES_API = "https://api.github.com/repos/jgm/pandoc/releases/latest"


class ToolMissing(AgentError):
    """Нужная утилита не найдена; GUI может предложить скачать её в tools/."""

    def __init__(self, tool: str, message: str | None = None):
        super().__init__(message or f"Не найден {tool}. Положите его в папку tools/ или нажмите «Скачать».")
        self.tool = tool


def find_tool(name: str, tools_dir: Path | None = None) -> Path | None:
    tdir = tools_dir or paths.tools_dir()
    candidates = [tdir / (name + EXE), tdir / "bin" / (name + EXE)]
    if tdir.is_dir():
        candidates += sorted(tdir.glob(f"*/{name}{EXE}")) + sorted(tdir.glob(f"*/bin/{name}{EXE}"))
    for c in candidates:
        if c.is_file():
            return c
    w = shutil.which(name)
    return Path(w) if w else None


def require_tool(name: str, tools_dir: Path | None = None) -> Path:
    p = find_tool(name, tools_dir)
    if p is None:
        raise ToolMissing(name)
    return p


def extract_from_zip(zip_path: Path, wanted: list[str], dest: Path) -> list[Path]:
    """Достаёт из архива файлы с указанными именами (без вложенных папок) в dest."""
    out = []
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            base = os.path.basename(info.filename)
            if base.lower() in [w.lower() for w in wanted] and not info.is_dir():
                target = dest / base
                with z.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                out.append(target)
    return out


def download_tool(name: str, tools_dir: Path | None = None, progress: Callable[[int, int], None] | None = None,
                  cancel: threading.Event | None = None, url: str | None = None) -> Path:
    """Скачивает ffmpeg или pandoc в tools/. url можно подменить (тесты, зеркало)."""
    tdir = tools_dir or paths.tools_dir()
    tdir.mkdir(parents=True, exist_ok=True)
    if name == "ffmpeg":
        url = url or FFMPEG_URL
        wanted = ["ffmpeg.exe", "ffprobe.exe"]
    elif name == "pandoc":
        if url is None:
            resp = netio.request("GET", PANDOC_RELEASES_API, headers={"Accept": "application/vnd.github+json"}, cancel=cancel)
            netio.raise_for_status(resp, "GitHub")
            assets = resp.json().get("assets", [])
            hit = next((a["browser_download_url"] for a in assets if re.search(r"windows-x86_64\.zip$", a.get("name", ""))), None)
            if not hit:
                raise AgentError("Не удалось найти архив pandoc для Windows в последнем релизе.")
            url = hit
        wanted = ["pandoc.exe"]
    else:
        raise AgentError(f"Неизвестная утилита: {name}")
    zip_path = tdir / f"_{name}_download.zip"
    try:
        netio.download_file(url, zip_path, cancel=cancel, progress=progress, timeout=120)
        found = extract_from_zip(zip_path, wanted, tdir)
    finally:
        try:
            zip_path.unlink()
        except OSError:
            pass
    if not found:
        raise AgentError(f"В скачанном архиве нет {wanted[0]}.")
    log.info("Скачано в tools/: %s", [p.name for p in found])
    return next(p for p in found if p.name.lower().startswith(name))
