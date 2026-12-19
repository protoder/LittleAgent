"""Настройки программы (data/settings.json). Потокобезопасно, запись атомарная."""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any

DEFAULT_ADS_URL = "https://myth.alexvr.ru/advert"
DEFAULT_UPDATE_URLS = (
    "https://myth.alexvr.ru/updates/LittleAgent.zip",
    "https://github.com/AlexeyVereshchagin/LittleAgent/releases/latest/download/LittleAgent.zip",
)
URL_DEFAULTS = ("ads_url", "update_url", "update_url2")
# адреса, которые раньше были значениями по умолчанию: если они сохранились в settings.json, заменяются на текущие
OBSOLETE_URLS = {
    "https://myth.alexvr.ru/updates/AgentManager.exe", "https://myth.alexvr.ru/updates/AgentManager.zip",
    "https://github.com/AlexeyVereshchagin/AgentManager/releases/latest/download/AgentManager.exe",
    "https://github.com/AlexeyVereshchagin/AgentManager/releases/latest/download/AgentManager.zip",
    "https://github.com/AlexeyVereshchagin/AgentManager/releases/latest/download/LittleAgent.zip",
}

DEFAULTS: dict[str, Any] = {
    # --- модели ---
    "provider": "gigachat",
    "models": {"gigachat": "GigaChat-2", "proxyapi": "openai/gpt-5.4-mini"},
    "max_tokens": 1024,
    "temperature": 0.0,
    "system": "",
    "threads": 3,
    "series_runs": 3,
    "request_timeout": 120,
    "retries": 3,               # автоповторов при 429/502/503/504 и сбоях сети (0 — выключить)
    "retry_delay": 2.0,         # пауза перед первым повтором, далее удваивается (Retry-After сервера важнее)
    "rate_limit_retries": 6,    # повторов при 429 «слишком много запросов»
    "rate_limit_delay": 10.0,   # первая пауза при 429, далее удваивается (не больше 60 с)
    "markdown": True,           # показывать ответы с разметкой Markdown
    "stream_responses": True,   # показывать ответ по мере генерации
    "gigachat_scope": "GIGACHAT_API_PERS",
    "gigachat_base_url": "https://api.giga.chat/v1",
    "gigachat_legacy_base_url": "https://gigachat.devices.sberbank.ru/api/v1",
    "gigachat_oauth_url": "https://ngw.devices.sberbank.ru:9443/api/v2/oauth",
    # False: соединение с GigaChat без проверки сертификата сервера, сертификат Минцифры не нужен (по умолчанию).
    # True: сертификат проверяется по системному хранилищу Windows и файлам из certs/ (корневой НУЦ Минцифры).
    "use_russian_ca": False,
    "proxyapi_path": "unified",  # unified | openai | openrouter (последние два — прежние эндпоинты)
    # --- доступ к интернету (программа сама ищет и читает страницы, модель получает текст) ---
    "web_on": False,             # галочка «Доступ к интернету» на вкладке «Запрос»
    "web_system_prompt": "",     # пусто — исходный системный промпт режима (webagent.DEFAULT_SYSTEM_PROMPT)
    "web_max_steps": 4,          # сколько раз модель может обратиться к интернету за один ответ
    "web_results": 5,            # результатов поиска на запрос
    "web_page_chars": 6000,      # сколько знаков открытой страницы получает модель
    # --- реклама ---
    "ads_url": DEFAULT_ADS_URL,
    "ads_click_url": "",
    "ads_height": 90,
    "ads_interval": 20,
    # --- обновления ---
    # два источника обновления (exe лежит по этим адресам; update.json — рядом с ним); пробуются по очереди
    "update_url": DEFAULT_UPDATE_URLS[0],
    "update_url2": DEFAULT_UPDATE_URLS[1],
    "update_interval_hours": 6,
    # --- BOM ---
    "bom_enabled": False,
    "bom_folders": [],
    "bom_masks": "*.csv;*.txt",
    "bom_interval_min": 10,
    # --- окно ---
    "window_geometry": "",
    "last_dirs": {},
    "tab": 0,
}


class Settings:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, Any] = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8-sig"))
                if not isinstance(loaded, dict):
                    raise ValueError("корень не объект")
            except (OSError, ValueError):
                # повреждённый файл не должен ронять программу: сохраняем копию и начинаем с умолчаний
                try:
                    os.replace(self.path, self.path.with_suffix(".bad"))
                except OSError:
                    pass
                return
            self._data.update(loaded)
            models = self._data.get("models")
            if isinstance(models, dict) and models.get("gigachat") == "GigaChat":  # модель убрана из списка
                models["gigachat"] = DEFAULTS["models"]["gigachat"]
            for key in URL_DEFAULTS:  # пустое значение в старом файле настроек — это «не задано», а не «отключить»
                if not str(self._data.get(key) or "").strip() or str(self._data.get(key)).strip() in OBSOLETE_URLS:
                    self._data[key] = DEFAULTS[key]

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            if key in self._data:
                return copy.deepcopy(self._data[key])
            return default

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = copy.deepcopy(value)

    def get_model(self, provider: str, fallback: str = "") -> str:
        return self.get("models", {}).get(provider, fallback)

    def set_model(self, provider: str, model: str) -> None:
        with self._lock:
            self._data.setdefault("models", {})[provider] = model

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
