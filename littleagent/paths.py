"""Пути рабочего каталога программы.

Структура (раздел 1 ТЗ):
    <base>/LittleAgent.exe  — лаунчер
    <base>/start/           — сюда скачиваются обновления
    <base>/app/             — основная программа
    <base>/prompts, cache/ads, data, tools, certs
    <base>/deleted_prompts  — копии удалённых из каталога разделов, тем и промптов (создаётся при первом удалении)
Переменная окружения LITTLEAGENT_HOME переопределяет корень (нужно тестам и отладке).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def base_dir() -> Path:
    env = os.environ.get("LITTLEAGENT_HOME")
    if env:
        return Path(env).resolve()
    if is_frozen():
        exe_dir = Path(sys.executable).resolve().parent
        return exe_dir.parent if exe_dir.name.lower() == "app" else exe_dir
    return Path(__file__).resolve().parent.parent


def start_dir() -> Path:
    return base_dir() / "start"


def app_dir() -> Path:
    return base_dir() / "app"


def prompts_dir() -> Path:
    return base_dir() / "prompts"


def deleted_prompts_dir() -> Path:
    return base_dir() / "deleted_prompts"


def ads_cache_dir() -> Path:
    return base_dir() / "cache" / "ads"


def data_dir() -> Path:
    return base_dir() / "data"


def tools_dir() -> Path:
    return base_dir() / "tools"


def certs_dir() -> Path:
    return base_dir() / "certs"


def ensure_dirs() -> None:
    for d in (start_dir(), prompts_dir(), ads_cache_dir(), data_dir(), tools_dir(), certs_dir()):
        d.mkdir(parents=True, exist_ok=True)
