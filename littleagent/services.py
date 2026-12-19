"""Общие сервисы приложения (без GUI): настройки, ключи, реестр моделей, фабрики."""
from __future__ import annotations

import logging
from pathlib import Path
from threading import Event

from . import exchange, models, netio, paths
from .ads import ClickQueue
from .errors import AgentError
from .logsetup import setup_logging
from .models.base import BaseModel
from .models.gemini import KeyPool
from .models.proxyapi import PATHS as PROXYAPI_PATHS
from .usage import Usage
from .secrets import SecretStore
from .settings import Settings
from .transcribe import ProxyApiWhisper
from .web import WebTools
from .webagent import WebAgent

log = logging.getLogger("littleagent.services")


class Services:
    def __init__(self, secret_backend=None):
        paths.ensure_dirs()
        setup_logging(paths.data_dir())
        self.settings = Settings(paths.data_dir() / "settings.json")
        self.secrets = SecretStore(secret_backend)
        self.usage = Usage(paths.data_dir() / "usage.json")
        exchange.LOG.on_tokens = self.usage.add
        self.bad_engines: dict[str, float] = {}  # поисковики, недавно ответившие отказом
        self.key_pools: dict[str, KeyPool] = {}  # очередь аккаунтов живёт, пока открыта программа
        self.registry = models.discover([paths.base_dir() / "models_ext"])
        self.clicks = ClickQueue(paths.data_dir() / "clicks.json")

    # --- ключи
    @staticmethod
    def key_name(provider: str) -> str:
        return f"{provider}_api_key"

    def _slot(self, provider: str, number: int) -> str:
        return self.key_name(provider) + ("" if number == 1 else f"_{number}")

    def max_keys(self, provider: str) -> int:
        cls = self.registry.get(provider)
        return cls.max_keys if cls else 1

    def get_accounts(self, provider: str) -> list[tuple[int, str]]:
        """Заданные ключи вместе с номерами аккаунтов (пустые номера пропускаются)."""
        found = ((n, self.secrets.get(self._slot(provider, n))) for n in range(1, self.max_keys(provider) + 1))
        return [(n, k) for n, k in found if k]

    def get_key(self, provider: str) -> str:
        accounts = self.get_accounts(provider)
        return accounts[0][1] if accounts else ""

    def set_key(self, provider: str, value: str, number: int = 1) -> None:
        self.secrets.set(self._slot(provider, number), value.strip())

    # --- модели
    def provider_title(self, provider_id: str) -> str:
        return self.registry[provider_id].title or provider_id

    def ca_files(self) -> list:
        """Дополнительные сертификаты из certs/ (НУЦ Минцифры) — только если включено в настройках."""
        return netio.find_ca_files(paths.certs_dir()) if self.settings.get("use_russian_ca", False) else []

    def model_options(self, provider: str) -> dict:
        s = self.settings
        opts: dict = {"timeout": float(s.get("request_timeout", 120)), "retries": int(s.get("retries", 3)),
                      "retry_delay": float(s.get("retry_delay", 2.0)),
                      "rate_limit_delay": float(s.get("rate_limit_delay", 10.0))}
        opts["rate_limit_retries"] = int(s.get("rate_limit_retries", 6)) if opts["retries"] else 0  # 0 выключает все повторы
        if provider == "gigachat":
            opts.update(scope=s.get("gigachat_scope"), base_url=s.get("gigachat_base_url"),
                        legacy_base_url=s.get("gigachat_legacy_base_url"), oauth_url=s.get("gigachat_oauth_url"),
                        verify="auto" if s.get("use_russian_ca", False) else "off", ca_files=self.ca_files())
        elif provider == "proxyapi":
            opts["path"] = s.get("proxyapi_path", "unified")
        return opts

    def make_model(self, provider: str | None = None, model: str | None = None, cancel: Event | None = None) -> BaseModel:
        provider = provider or self.settings.get("provider")
        cls = self.registry.get(provider)
        if cls is None:
            raise AgentError(f"Неизвестный провайдер: {provider}")
        key = self.get_key(provider)
        if not key:
            raise AgentError(f"Не задан ключ API для «{cls.title}». Нажмите «Ключ API…».")
        name = model or self.settings.get_model(provider, cls.default_model)
        options = self.model_options(provider)
        if cls.max_keys > 1:
            options.update(accounts=self.get_accounts(provider), key_pool=self.key_pools.setdefault(provider, KeyPool()))
        return cls(key, name, options=options, cancel=cancel)

    def web_options(self) -> dict:
        st = self.settings
        steps = max(1, min(8, int(st.get("web_max_steps", 4))))
        return {"max_steps": steps, "results": max(1, min(10, int(st.get("web_results", 5)))),
                "page_chars": max(500, min(30000, int(st.get("web_page_chars", 6000)))),
                "system_prompt": str(st.get("web_system_prompt", "") or "")}

    def make_web_tools(self, cancel: Event | None = None) -> WebTools:
        o = self.web_options()
        ctx = netio.build_ssl_context(True, self.ca_files())
        return WebTools(context=ctx, timeout=min(30.0, float(self.settings.get("request_timeout", 120))), cancel=cancel,
                        max_results=o["results"], page_chars=o["page_chars"], bad=self.bad_engines)

    def make_web_agent(self, chat, cancel: Event | None = None, on_event=None) -> WebAgent:
        """Оборачивает вызов модели chat(system, prompt, temp, max_tokens): ответ может потребовать поиска или чтения страниц."""
        o = self.web_options()
        return WebAgent(chat, self.make_web_tools(cancel), system_prompt=o["system_prompt"], max_steps=o["max_steps"],
                        cancel=cancel, on_event=on_event)

    def make_transcriber(self) -> ProxyApiWhisper:
        key = self.get_key("proxyapi")
        if not key:
            raise AgentError("Для распознавания речи нужен ключ ProxyAPI (вкладка «Запрос» → «Ключ API…»).")
        return ProxyApiWhisper(key, base_url=PROXYAPI_PATHS["unified"],
                               timeout=float(self.settings.get("request_timeout", 120)) * 5)

    def bom_config(self) -> dict:
        s = self.settings
        return {"enabled": bool(s.get("bom_enabled")), "folders": s.get("bom_folders", []),
                "masks": s.get("bom_masks", "*.csv;*.txt"), "interval_min": float(s.get("bom_interval_min", 10))}
