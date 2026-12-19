"""Определение кодировки русского текста (эвристика по частоте букв, а не только chardet).

Кандидаты: UTF-8, UTF-8 с BOM, Windows-1251, KOI8-R, CP866, MacCyrillic, UTF-16 (с BOM и без).
Оценка = доля «допустимых» символов x близость частот букв к русскому языку x штраф за заглавные
буквы внутри слов (признак неверной кодировки, у которой регистр «перевёрнут»).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

# частоты букв русского языка, %
_FREQ = dict(zip("оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё",
                 [10.97, 8.45, 8.01, 7.35, 6.70, 6.26, 5.47, 4.73, 4.54, 4.34, 3.49, 3.21, 2.98, 2.81, 2.62,
                  2.01, 1.90, 1.74, 1.69, 1.64, 1.59, 1.45, 1.21, 0.97, 0.94, 0.72, 0.64, 0.48, 0.36, 0.33,
                  0.26, 0.04, 0.04]))
_NORM = math.sqrt(sum(v * v for v in _FREQ.values()))
_PRIOR = {"mac_cyrillic": 0.9, "koi8-r": 0.97, "cp866": 0.97}  # при равенстве предпочитаем частые кодировки
_PUNCT = set("«»—–…№°±•“”„‘’‹›−\u00a0")

ENCODINGS = [  # (python codec, подпись для интерфейса)
    ("utf-8", "UTF-8"),
    ("utf-8-sig", "UTF-8 с BOM"),
    ("cp1251", "Windows-1251"),
    ("koi8-r", "KOI8-R"),
    ("cp866", "CP866 (DOS)"),
    ("mac_cyrillic", "MacCyrillic"),
    ("utf-16", "UTF-16 (с BOM)"),
    ("utf-16-le", "UTF-16 LE"),
    ("utf-16-be", "UTF-16 BE"),
]
LABELS = dict(ENCODINGS)
SAVE_TARGETS = [("utf-8-sig", "UTF-8 с BOM"), ("utf-8", "UTF-8 без BOM"), ("cp1251", "Windows-1251")]


@dataclass
class Candidate:
    encoding: str
    label: str
    score: float          # 0..1, «сырая» оценка
    probability: float    # доля среди кандидатов, 0..1
    preview: str


def _is_basic_cyr(ch: str) -> bool:
    return "\u0410" <= ch <= "\u044f" or ch in "Ёё"


def _quality(text: str) -> float:
    """Оценка текста как русского (0..1)."""
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    cyr_letters: list[str] = []
    ok = 0
    mid_upper = 0
    prev = ""
    for c in text:
        if _is_basic_cyr(c):
            cyr_letters.append(c)
            ok += 1
            if c.isupper() and prev.islower():
                mid_upper += 1
        elif c.isspace():
            pass
        elif c < "\x80" and c.isprintable():
            ok += 1
        elif c in _PUNCT or "\u2010" <= c <= "\u2027":
            ok += 1
        prev = c
    quality = ok / len(chars)
    n_cyr = len(cyr_letters)
    if n_cyr == 0:
        return quality * 0.2
    freq: dict[str, int] = {}
    for c in cyr_letters:
        c = c.lower()
        freq[c] = freq.get(c, 0) + 1
    dot = sum(cnt * _FREQ.get(ch, 0.0) for ch, cnt in freq.items())
    norm = math.sqrt(sum(v * v for v in freq.values())) * _NORM
    cosine = dot / norm if norm else 0.0
    weight = min(1.0, n_cyr / 40)               # для коротких текстов частотам доверяем меньше
    freq_factor = (1 - weight) * 0.8 + weight * cosine
    mid_factor = max(0.0, 1 - 4 * mid_upper / n_cyr)
    return quality * freq_factor * mid_factor


def _try_decode(data: bytes, enc: str) -> str | None:
    try:
        return data.decode(enc)
    except (UnicodeDecodeError, ValueError):
        return None


def _utf16_hints(head: bytes) -> list[str]:
    if len(head) < 4:
        return []
    even, odd = head[0::2], head[1::2]
    hints = []
    if (odd.count(0) + odd.count(4)) / len(odd) > 0.6:
        hints.append("utf-16-le")
    if (even.count(0) + even.count(4)) / len(even) > 0.6:
        hints.append("utf-16-be")
    return hints


def detect_candidates(data: bytes, sample: int = 200_000, preview_chars: int = 160) -> list[Candidate]:
    """Возвращает список вероятных кодировок по убыванию вероятности (с превью текста)."""
    head = data[:sample]
    # границу выборки не должна резать многобайтовый символ: для UTF-8 отбрасываем хвост из недописанного
    scored: list[tuple[str, float, str]] = []

    if head.startswith(b"\xef\xbb\xbf"):
        text = _try_decode(head, "utf-8-sig")
        if text is None:
            text = head[3:].decode("utf-8", errors="ignore")
        scored.append(("utf-8-sig", 1.0 if _quality(text) > 0.3 or text.isascii() else 0.5, text))
    elif head.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = _try_decode(head, "utf-16")
        if text is not None:
            scored.append(("utf-16", 1.0, text))
    else:
        if head.isascii() and b"\x00" not in head:
            return [Candidate("utf-8", LABELS["utf-8"], 1.0, 1.0, head.decode("ascii")[:preview_chars])]
        text = _try_decode(head, "utf-8")
        if text is None and len(data) > sample:  # возможно, выборка оборвала символ
            text = head[:-3].decode("utf-8", errors="ignore") if _try_decode(head[:-3], "utf-8") is not None else None
        if text is not None:
            scored.append(("utf-8", _quality(text), text))
        hints = _utf16_hints(head)
        if hints:  # UTF-16 без BOM: кириллица даёт старший байт 0x04, латиница — 0x00
            for enc in hints:
                t = _try_decode(head if len(head) % 2 == 0 else head[:-1], enc)
                if t is not None:
                    scored.append((enc, _quality(t), t))
        else:
            for enc in ("cp1251", "koi8-r", "cp866", "mac_cyrillic"):
                t = _try_decode(head, enc)
                if t is not None:
                    scored.append((enc, _quality(t) * _PRIOR.get(enc, 1.0), t))

    scored = [s for s in scored if s[1] > 0.02] or scored[:1]
    total = sum(s[1] for s in scored) or 1.0
    scored.sort(key=lambda s: s[1], reverse=True)
    out = []
    for enc, sc, text in scored:
        out.append(Candidate(enc, LABELS.get(enc, enc), sc, sc / total, text[:preview_chars].replace("\x00", "")))
    return out


def detect_best(data: bytes) -> Candidate:
    cands = detect_candidates(data)
    if not cands:
        return Candidate("utf-8", LABELS["utf-8"], 0.0, 0.0, "")
    return cands[0]


def decode_bytes(data: bytes, encoding: str) -> str:
    """Декодирование с выбранной кодировкой; BOM не попадает в текст."""
    if encoding == "utf-8":
        return data.decode("utf-8-sig") if data.startswith(b"\xef\xbb\xbf") else data.decode("utf-8")
    return data.decode(encoding, errors="replace")


def read_text_auto(path: Path | str) -> tuple[str, str]:
    """Читает файл с автоопределением кодировки -> (текст, кодировка)."""
    data = Path(path).read_bytes()
    best = detect_best(data)
    return decode_bytes(data, best.encoding), best.encoding


def encode_text(text: str, target: str) -> bytes:
    """Кодирует текст: utf-8-sig | utf-8 | cp1251 (недопустимые символы -> ошибка с пояснением)."""
    try:
        return text.encode(target)
    except UnicodeEncodeError as e:
        bad = text[e.start:e.end]
        raise ValueError(f"Символ «{bad}» нельзя записать в кодировке {LABELS.get(target, target)}.") from e


def looks_binary(data: bytes) -> bool:
    """Двоичный файл: есть NUL-байты (кроме UTF-16 с BOM) или текст совсем не похож на текст."""
    head = data[:8192]
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return False
    if b"\x00" in head:
        return True
    if not head or head.isascii():
        return False
    return detect_best(data).score < 0.25


@dataclass
class ClipCandidate:
    label: str
    text: str
    score: float


def clipboard_candidates(text: str, limit: int = 6) -> list[ClipCandidate]:
    """Текст из буфера обмена уже Unicode. Если это «кракозябры», пробуем обратить типичные ошибки:
    считать символы байтами кодировки W (cp1251/cp866/koi8-r/…) и перечитать их верной кодировкой."""
    out = [ClipCandidate("как есть", text, _quality(text))]
    for wrong in ("cp1251", "cp866", "koi8-r", "mac_cyrillic", "latin-1", "cp1252"):
        try:
            raw = text.encode(wrong)
        except UnicodeEncodeError:
            continue
        for c in detect_candidates(raw):
            if c.encoding == wrong or c.score < 0.3:
                continue
            fixed = decode_bytes(raw, c.encoding)
            if fixed != text:
                out.append(ClipCandidate(f"{c.label}, прочитанная как {LABELS.get(wrong, wrong)}", fixed, c.score))
    out.sort(key=lambda c: c.score, reverse=True)
    seen, uniq = set(), []
    for c in out:
        if c.text not in seen:
            seen.add(c.text)
            uniq.append(c)
    return uniq[:limit]
