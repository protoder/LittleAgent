"""Мелкие функции разбора ответов модели: слова, предложения, числа, JSON, блоки кода, RTF."""
from __future__ import annotations

import json
import re

_WORD = re.compile(r"\w+(?:[-'’]\w+)*", re.U)
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.S)


def count_words(text: str) -> int:
    return len(_WORD.findall(text))


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s.strip()]


def first_sentence(text: str) -> str:
    s = sentences(text)
    return s[0] if s else ""


def extract_code_block(text: str) -> str | None:
    m = _FENCE.search(text)
    return m.group(1) if m else None


def code_blocks_count(text: str) -> int:
    return len(_FENCE.findall(text))


_NUM = re.compile(r"\d[\d \u00a0\u202f.,]*\d|\d")
_GROUPED = re.compile(r"^\d{1,3}(?:[ ,.\u00a0\u202f]\d{3})+$")


def parse_numbers(text: str) -> list[float | int]:
    out: list[float | int] = []
    for tok in _NUM.findall(text):
        tok = tok.strip(" ,.\u00a0\u202f")
        if _GROUPED.match(tok):
            out.append(int(re.sub(r"[ ,.\u00a0\u202f]", "", tok)))
            continue
        tok = re.sub(r"[ \u00a0\u202f]", "", tok).replace(",", ".")
        try:
            v = float(tok)
        except ValueError:
            continue
        out.append(int(v) if v == int(v) and "." not in tok else v)
    return out


def tag_content(text: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.S | re.I)
    return m.group(1) if m else None


def lenient_json(text: str):
    """JSON из ответа, даже если вокруг есть слова или блок кода. None, если JSON не найден."""
    t = text.strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    blk = extract_code_block(t)
    cands = [blk] if blk else []
    for o, c in (("{", "}"), ("[", "]")):
        i, j = t.find(o), t.rfind(c)
        if 0 <= i < j:
            cands.append(t[i:j + 1])
    for cand in cands:
        try:
            return json.loads(cand)
        except ValueError:
            continue
    return None


def dig(obj, path: str):
    """Значение по пути «params.url»; KeyError, если нет."""
    for part in path.split("."):
        obj = obj[part]
    return obj


def list_items(text: str) -> int:
    return len(re.findall(r"^\s*(?:\d+[.)]|[-*•–—])\s+\S", text, re.M))


def split_items(text: str) -> list[str]:
    """Записи списка без номеров и маркеров. Без разметки списка — строки, где есть год."""
    found = re.findall(r"^\s*(?:\d+[.)]|[-*•–—])\s+(\S.*?)\s*$", text, re.M)
    return found or [x.strip() for x in text.split("\n") if re.search(r"\b(19|20)\d\d\b", x)]


def extract_section(text: str, title: str) -> str | None:
    """Раздел ответа, начинающийся со строки с заголовком title (регистр не важен), до следующего заголовка."""
    lines = text.split("\n")
    start = next((i for i, l in enumerate(lines) if title.lower() in l.lower()), None)
    if start is None:
        return None
    head = re.compile(r"^\s*(?:#{1,6}\s+|\*\*)?(?:\d+[.)]\s*)?[«\"“]?[A-ZА-ЯЁ][A-ZА-ЯЁ0-9 ,.\-]{6,}[»\"”]?(?:\*\*)?:?\s*$")
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if head.match(lines[i]) or re.match(r"^\s*(?:#{1,6}\s+)", lines[i]):
            end = i
            break
    body = "\n".join(lines[start + 1:end]).strip()
    return body or None


def strip_metrics(text: str) -> str:
    """Убирает ведущие строки служебных метрик («Проход 2», «P_residual: 8», «Style-Match: 80») — остаётся сам текст."""
    lines = text.strip().split("\n")
    i = 0
    while i < len(lines) and (not lines[i].strip() or re.match(r"^\s*(?:\*\*)?(?:проход|pass|p[_ ]?residual|style[- ]?match)\b", lines[i], re.I)):
        i += 1
    return "\n".join(lines[i:]).strip()


def rtf_to_text(rtf: str, codepage: str = "cp1251") -> str:
    """Грубое, но достаточное извлечение текста из RTF: \\'hh (в кодовой странице), \\uN, \\par; служебные группы пропускаются."""
    out: list[str] = []
    i, n, depth, skip = 0, len(rtf), 0, None
    ignorable = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "generator", "header", "footer"}
    while i < n:
        ch = rtf[i]
        if ch == "{":
            depth += 1
            if rtf[i + 1:i + 3] == "\\*" and skip is None:
                skip = depth
            i += 1
        elif ch == "}":
            if skip is not None and depth <= skip:
                skip = None
            depth -= 1
            i += 1
        elif ch == "\\":
            nxt = rtf[i + 1:i + 2]
            if nxt in ("\\", "{", "}"):
                if skip is None:
                    out.append(nxt)
                i += 2
            elif nxt == "'":
                try:
                    b = bytes([int(rtf[i + 2:i + 4], 16)])
                    if skip is None:
                        out.append(b.decode(codepage, errors="replace"))
                except ValueError:
                    pass
                i += 4
            else:
                m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", rtf[i:])
                if not m:
                    i += 1
                    continue
                word, arg = m.group(1), m.group(2)
                i += len(m.group(0))
                if word in ignorable and skip is None:
                    skip = depth
                elif skip is None and word in ("par", "line"):
                    out.append("\n")
                elif skip is None and word == "u" and arg is not None:
                    code = int(arg) + (65536 if int(arg) < 0 else 0)
                    out.append(chr(code))
                    if i < n and rtf[i] not in "\\{}":
                        i += 1  # символ-замена после \uN
        else:
            if skip is None and ch not in "\r\n":
                out.append(ch)
            i += 1
    return re.sub(r"[ \t]+", " ", "".join(out)).strip()
