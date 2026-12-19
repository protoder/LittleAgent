"""Реестр моделей с автообнаружением классов (pkgutil) и внешней папкой models_ext/."""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import logging
import pkgutil
from pathlib import Path

from .base import BaseModel, ChatResult

log = logging.getLogger("littleagent.models")
__all__ = ["BaseModel", "ChatResult", "discover"]


def _subclasses(cls):
    for sub in cls.__subclasses__():
        yield sub
        yield from _subclasses(sub)


def discover(extra_dirs: list[Path] | None = None) -> dict[str, type[BaseModel]]:
    """Импортирует все модули пакета (и *.py из extra_dirs) и возвращает {provider_id: класс}."""
    for m in pkgutil.iter_modules(__path__):
        if m.name == "base" or m.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"{__name__}.{m.name}")
        except Exception:  # noqa: BLE001 — сломанный плагин не должен ронять остальные
            log.exception("Не удалось загрузить модель %s", m.name)
    for d in extra_dirs or []:
        if not Path(d).is_dir():
            continue
        for f in sorted(Path(d).glob("*.py")):
            try:
                spec = importlib.util.spec_from_file_location(f"littleagent_ext_{f.stem}", f)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
            except Exception:  # noqa: BLE001
                log.exception("Не удалось загрузить внешнюю модель %s", f)
    found: dict[str, type[BaseModel]] = {}
    for cls in _subclasses(BaseModel):
        if inspect.isabstract(cls) or not cls.provider_id:
            continue
        found[cls.provider_id] = cls
    return dict(sorted(found.items()))
