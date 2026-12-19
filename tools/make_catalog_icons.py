"""Рисует значки кнопок управления каталогом и вписывает их в littleagent/gui/icons.py (PNG в base64).

Запуск (нужна Pillow, только для разработки):  python tools/make_catalog_icons.py [--preview preview.png]
Для каждого значка получается 4 строки: <ИМЯ>_18, <ИМЯ>_28 (обычный вид) и <ИМЯ>_OFF_18, <ИМЯ>_OFF_28 (серый, для
недоступной кнопки). Всё, что ниже строки-маркера в icons.py, перезаписывается; значок «Обновить» не трогается.
"""
from __future__ import annotations

import argparse
import base64
import io
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "littleagent" / "gui" / "icons.py"
MARKER = "# ---- значки управления каталогом (создаются tools/make_catalog_icons.py, вручную не править) ----"
SIZES = (18, 28)
SS = 16  # во сколько раз рисуем крупнее, чтобы края получились гладкими

INK = (70, 78, 90, 255)
GREEN = (46, 158, 79, 255)
WHITE = (255, 255, 255, 255)


class Canvas:
    """Рисование в условных координатах 0..100, независимо от итогового размера."""

    def __init__(self, px: int):
        self.k = px / 100.0
        self.im = Image.new("RGBA", (px, px), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def pt(self, p):
        return (p[0] * self.k, p[1] * self.k)

    def poly(self, pts, fill=None, outline=None, width=0):
        pts = [self.pt(p) for p in pts]
        if fill:
            self.d.polygon(pts, fill=fill)
        if outline and width:  # контур по краям многоугольника с закруглёнными стыками
            w = width * self.k
            for a, b in zip(pts, pts[1:] + pts[:1]):
                self.d.line([a, b], fill=outline, width=round(w))
                self.d.ellipse([a[0] - w / 2, a[1] - w / 2, a[0] + w / 2, a[1] + w / 2], fill=outline)

    def rect(self, x0, y0, x1, y1, fill=None, outline=None, width=0, r=0):
        box = [x0 * self.k, y0 * self.k, x1 * self.k, y1 * self.k]
        self.d.rounded_rectangle(box, radius=r * self.k, fill=fill, outline=outline, width=round(width * self.k))

    def line(self, a, b, fill, width):
        w = width * self.k
        a, b = self.pt(a), self.pt(b)
        self.d.line([a, b], fill=fill, width=round(w))
        for p in (a, b):
            self.d.ellipse([p[0] - w / 2, p[1] - w / 2, p[0] + w / 2, p[1] + w / 2], fill=fill)

    def circle(self, c, r, fill=None, outline=None, width=0):
        x, y, rr = c[0] * self.k, c[1] * self.k, r * self.k
        self.d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=fill, outline=outline, width=round(width * self.k))


def plus_badge(c: Canvas, cx=73, cy=71, r=24):
    c.circle((cx, cy), r, fill=GREEN, outline=WHITE, width=5)
    c.line((cx - 12, cy), (cx + 12, cy), WHITE, 8)
    c.line((cx, cy - 12), (cx, cy + 12), WHITE, 8)


def draw_folder_add(c: Canvas):
    back = (224, 154, 28, 255)
    front = (255, 203, 87, 255)
    edge = (150, 98, 14, 255)
    c.poly([(6, 82), (6, 18), (38, 18), (46, 29), (92, 29), (92, 82)], fill=back, outline=edge, width=5)
    c.poly([(6, 82), (6, 40), (92, 40), (92, 82)], fill=front, outline=edge, width=5)
    plus_badge(c)


def draw_prompt_add(c: Canvas):
    c.poly([(18, 6), (56, 6), (78, 28), (78, 94), (18, 94)], fill=WHITE, outline=INK, width=6)
    c.poly([(56, 6), (56, 28), (78, 28)], fill=(205, 212, 222, 255), outline=INK, width=5)
    for y in (42, 56, 70):
        c.line((29, y), (66, y), (120, 150, 200, 255), 6)
    plus_badge(c, 73, 74, 23)


def draw_rename(c: Canvas):
    """Карандаш по диагонали: остриё внизу слева, под ним линия, по которой «пишут»."""
    cx, cy, ang = 50, 53, math.radians(135)

    def rot(x, y):  # из рисунка горизонтального карандаша (длина по x, центр 50,50) в повёрнутый
        x, y = x - 50, y - 50
        return (cx + x * math.cos(ang) - y * math.sin(ang), cy + x * math.sin(ang) + y * math.cos(ang))

    def part(x0, x1, fill, y0=38, y1=62):
        c.poly([rot(x0, y0), rot(x1, y0), rot(x1, y1), rot(x0, y1)], fill=fill)

    edge = (120, 88, 20, 255)
    part(2, 14, (232, 128, 128, 255))                       # ластик
    part(14, 22, (160, 170, 182, 255))                      # обечайка
    part(22, 72, (245, 194, 70, 255))                       # корпус
    c.poly([rot(72, 38), rot(92, 50), rot(72, 62)], fill=(236, 205, 160, 255))   # дерево
    c.poly([rot(86, 45), rot(98, 50), rot(86, 55)], fill=(55, 55, 60, 255))      # грифель
    c.poly([rot(2, 38), rot(72, 38), rot(92, 50), rot(72, 62), rot(2, 62)], outline=edge, width=4)
    c.line((8, 93), (60, 93), INK, 7)


def draw_delete(c: Canvas):
    red, edge = (217, 83, 79, 255), (150, 45, 42, 255)
    c.rect(40, 12, 60, 26, outline=INK, width=6, r=4)                                  # ручка крышки
    c.rect(14, 24, 86, 36, fill=(123, 133, 145, 255), outline=INK, width=4, r=4)       # крышка
    c.poly([(22, 40), (78, 40), (72, 92), (28, 92)], fill=red, outline=edge, width=5)  # корзина
    for x in (40, 50, 60):
        c.line((x, 50), (x, 82), WHITE, 6)


ICON_DRAWERS = {"FOLDER_ADD": draw_folder_add, "PROMPT_ADD": draw_prompt_add, "RENAME": draw_rename, "DELETE": draw_delete}


def render(drawer, size: int) -> Image.Image:
    c = Canvas(size * SS)
    drawer(c)
    return c.im.resize((size, size), Image.LANCZOS)


def disabled(im: Image.Image) -> Image.Image:
    """Серый полупрозрачный вариант для недоступной кнопки."""
    r, g, b, a = im.split()
    gray = Image.merge("RGB", (r, g, b)).convert("L").point(lambda v: 150 + v * 90 // 255)
    return Image.merge("RGBA", (gray, gray, gray, a.point(lambda v: v * 55 // 100)))


def to_b64(im: Image.Image) -> str:
    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def wrap(name: str, b64: str) -> str:
    lines = [b64[i:i + 76] for i in range(0, len(b64), 76)]
    body = "\n".join(f'    "{ln}"' for ln in lines)
    return f"{name} = (\n{body}\n)\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", help="сохранить картинку-превью (значки в 4 размерах на сером фоне) и ничего не писать в icons.py")
    args = ap.parse_args()
    if args.preview:
        pad, rows = 12, []
        sheet = Image.new("RGBA", (4 * 2 * 160 + pad, 2 * 160 + pad), (240, 240, 240, 255))
        x = pad
        for name, drawer in ICON_DRAWERS.items():
            for off in (False, True):
                big = render(drawer, 128)
                big = disabled(big) if off else big
                sheet.alpha_composite(big, (x, pad))
                for i, s in enumerate(SIZES):
                    small = render(drawer, s)
                    small = disabled(small) if off else small
                    z = small.resize((s * 3, s * 3), Image.NEAREST)  # увеличено в 3 раза, чтобы разглядеть пиксели
                    sheet.alpha_composite(z, (x + i * 84, pad + 140))
                x += 160
        sheet.convert("RGB").save(args.preview)
        return 0
    out = [MARKER, ""]
    for name, drawer in ICON_DRAWERS.items():
        for off in (False, True):
            for s in SIZES:
                im = render(drawer, s)
                out.append(wrap(f"{name}{'_OFF' if off else ''}_{s}", to_b64(disabled(im) if off else im)))
    text = ICONS.read_text(encoding="utf-8")
    head = text.split(MARKER)[0].rstrip("\n") + "\n\n\n"
    ICONS.write_text(head + "\n".join(out), encoding="utf-8")
    print(f"Записано в {ICONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
