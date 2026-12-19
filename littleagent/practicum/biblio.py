"""Сверка записи из списка литературы с записью, найденной по названию. Сравнивает программа, а не модель."""
from __future__ import annotations

import difflib
import re

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d\d(?!\d)")
_EDGE = " \t,.;:—–-()[]«»\"“”„'"
_TRANSLIT = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
                     ["a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r", "s", "t", "u", "f",
                      "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))
_SKIP_NAMES = {"and", "др", "drugie", "etal", "соавт"}
_SKIP_WORDS = {"the", "of", "on", "in", "and", "proceedings", "journal", "conference", "труды", "журнал", "конференция"}


def parse_record(item: str) -> dict:
    """«"Название", авторы, год, где опубликована» -> поля. Чего нет в строке, то остаётся пустым."""
    text = re.sub(r"\*+|__|`", "", item).strip()
    m = re.match(r"^\s*[«\"“„](.+?)[»\"”“]\s*(?=[,.;:—–(-]|$)", text) or re.match(r"^(.*?)(?=,\s|\s[—–]\s|$)", text)
    title, rest = m.group(1).strip(_EDGE), text[m.end():]
    year = _YEAR.search(rest)
    return {"title": title,
            "authors": rest[:year.start()].strip(_EDGE) if year else rest.strip(_EDGE),
            "year": year.group(0) if year else "",
            "venue": rest[year.end():].strip(_EDGE) if year else ""}


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[0-9a-zа-я]+", str(text).lower().replace("ё", "е")))


def _latin(text: str) -> str:
    return "".join(_TRANSLIT.get(ch, ch) for ch in _norm(text))


def _close(a: str, b: str, limit: float) -> bool:
    return difflib.SequenceMatcher(None, a, b).ratio() >= limit


def same_title(a: str, b: str) -> bool:
    x, y = _norm(a), _norm(b)
    return bool(x and y) and (_close(x, y, 0.85) or (min(len(x), len(y)) >= 20 and (x in y or y in x)))


def _surnames(value) -> list[str]:
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value)
    text = re.sub(r"\bet\s+al\b\.?|\bи\s+др\b\.?", " ", text, flags=re.I)
    words = (_latin(w) for w in re.findall(r"[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё'’-]{2,}", text))
    return [w for w in words if w not in _SKIP_NAMES]


def same_authors(listed: str, found) -> bool:
    """Каждый названный в списке автор должен быть среди найденных (найденных может быть больше)."""
    have = _surnames(found)
    want = _surnames(listed)
    # имена в списке тоже пишут полностью, поэтому достаточно, чтобы на каждого автора совпала фамилия или имя
    people = [p for p in re.split(r"\s*(?:;|,|\bи\b|\band\b|&)\s*", str(listed)) if _surnames(p)]
    return bool(want and have) and all(any(_close(w, h, 0.75) for w in _surnames(p) for h in have) for p in people)


def same_venue(a: str, b: str) -> bool:
    x, y = _norm(a), _norm(b)
    if not x or not y:
        return False
    if x in y or y in x or _close(x, y, 0.85):
        return True
    words = lambda s: [w for w in s.split() if w not in _SKIP_WORDS]  # noqa: E731
    xs, ys = words(x), words(y)
    if xs and ys and len(set(xs) & set(ys)) / min(len(set(xs)), len(set(ys))) >= 0.6:
        return True
    def acronym(short: str, long: list[str]) -> bool:
        """NeurIPS ~ «Neural Information Processing Systems»: буквы-инициалы идут в аббревиатуре по порядку."""
        letters = iter(short.replace(" ", ""))
        initials = [w[0] for w in long if w not in {"advances", "annual"}]
        return len(initials) >= 3 and " " not in short and all(ch in letters for ch in initials)

    return acronym(x, ys) or acronym(y, xs)


def compare(record: dict, found: dict) -> tuple[list[str], list[str]]:
    """(расхождения, поля, которые сверить не удалось)."""
    if not same_title(record["title"], found.get("title", "")):
        return [f"название: в списке «{record['title']}», найдено «{found.get('title') or '—'}»"], []
    wrong, unknown = [], []
    for key, name, same in (("authors", "авторы", same_authors), ("year", "год", lambda a, b: str(a) == str(b).strip()),
                            ("venue", "где опубликовано", same_venue)):
        mine, theirs = record[key], found.get(key)
        if not mine or not theirs:
            unknown.append(name)
        elif not same(mine, theirs):
            shown = ", ".join(map(str, theirs)) if isinstance(theirs, list) else theirs
            wrong.append(f"{name}: в списке «{mine}», найдено «{shown}»")
    return wrong, unknown
