"""Сохранение/восстановление положения и размера окна (раздел 15 ТЗ). Без tkinter — чтобы тестировать."""
from __future__ import annotations

import re

_GEOM = re.compile(r"^(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)$")


def _coord(s: str) -> int:
    return int(s[1:] if s[0] == "+" else s)  # Tk отдаёт отрицательные координаты как «+-10»


def parse_geometry(geom: str) -> tuple[int, int, int, int] | None:
    m = _GEOM.match((geom or "").strip())
    if not m:
        return None
    w, h = int(m.group(1)), int(m.group(2))
    return w, h, _coord(m.group(3)), _coord(m.group(4))


def fmt_geometry(w: int, h: int, x: int, y: int) -> str:
    return f"{w}x{h}+{x}+{y}"  # «+-10» — корректная запись отрицательной координаты в Tk


def centered(w: int, h: int, area: tuple[int, int, int, int]) -> tuple[int, int]:
    ax, ay, aw, ah = area
    return ax + max(0, (aw - w) // 2), ay + max(0, (ah - h) // 2)


def fit_geometry(saved: str, default_size: tuple[int, int], area: tuple[int, int, int, int],
                 min_size: tuple[int, int] = (640, 420)) -> str:
    """Возвращает геометрию для окна: сохранённую (если она видима на экране) или по центру экрана.
    area = (x, y, ширина, высота) виртуального рабочего стола."""
    ax, ay, aw, ah = area
    p = parse_geometry(saved)
    if p is None:
        w, h = default_size
        w, h = min(w, aw), min(h, ah)
        x, y = centered(w, h, area)
        return fmt_geometry(w, h, x, y)
    w, h, x, y = p
    w, h = max(min_size[0], min(w, aw)), max(min_size[1], min(h, ah))
    # окно должно оставаться хотя бы частично видимым (монитор мог быть отключён)
    if x + w < ax + 100 or x > ax + aw - 100 or y + h < ay + 50 or y > ay + ah - 50:
        x, y = centered(w, h, area)
    return fmt_geometry(w, h, x, y)


def center_over(win_size: tuple[int, int], parent: tuple[int, int, int, int],
                area: tuple[int, int, int, int]) -> tuple[int, int]:
    """Положение дочернего окна по центру родителя (с поправкой, чтобы не выйти за экран)."""
    w, h = win_size
    px, py, pw, ph = parent
    ax, ay, aw, ah = area
    x = px + (pw - w) // 2
    y = py + (ph - h) // 2
    x = max(ax, min(x, ax + aw - w))
    y = max(ay, min(y, ay + ah - h))
    return x, y
