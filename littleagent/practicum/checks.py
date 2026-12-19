"""Автоматические проверки ответов модели. Тип проверки задаётся в каталоге заданий (поле type)."""
from __future__ import annotations

import csv
import io
import re
import statistics
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlparse

from . import text_tools as tt


@dataclass
class CheckResult:
    id: str
    label: str
    type: str
    passed: bool | None      # None — проверка ничего не утверждает (только измерение) или не выполнена
    value: Any = None        # число / метка / None
    note: str = ""
    group: str = ""


Outcome = tuple  # (passed, value, note)


def fmt(v: Any) -> str:
    """Число без лишнего «.0»: 3.0 → 3."""
    return str(int(v)) if isinstance(v, float) and v == int(v) else str(v)


def describe(c: CheckResult) -> str:
    """Одна строка диагностики для экрана и отчётов.
    ✔ Требование                                   — выполнено
    ✘ Требование, получено X / ✘ Требование: что не так — не выполнено (в подписи — само требование, например «Число букв «о» должно быть 2»)
    • Измерение: значение                           — проверка только измеряет"""
    if c.passed is True:
        return f"✔ {c.label}"
    if c.passed is False:
        note = c.note
        if not note and c.value is not None:
            note = f"получено {fmt(c.value)}"
        if not note:
            return f"✘ {c.label}"
        return f"✘ {c.label}{', ' if note.startswith('получено') else ': '}{note}"
    shown = fmt(c.value) if c.value is not None else c.note
    return f"• {c.label}" + (f": {shown}" if shown else "")


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.casefold())


def _rx(spec: dict) -> int:
    return re.I | re.S


# ------------------------------------------------------------------ реализации
def c_words(spec, text, ctx) -> Outcome:
    n = tt.count_words(text)
    ok = True
    if spec.get("max") is not None:
        ok = ok and n <= spec["max"]
    if spec.get("min") is not None:
        ok = ok and n >= spec["min"]
    has_limit = spec.get("max") is not None or spec.get("min") is not None
    return (ok if has_limit else None), n, (f"получено {n}" if has_limit else "")


_GREETING = re.compile(r"^\W*(здравствуйте|добрый день)(?![\w])[^.!?\n]{0,60}[.!?…\W]*$", re.I)


def _first_phrase(text: str) -> str:
    """Первая фраза; если это только приветствие («Добрый день, Иван!»), то вместе со следующей."""
    parts = [p for line in text.strip().split("\n") for p in tt.sentences(line)]
    if not parts:
        return ""
    return " ".join(parts[:2]) if _GREETING.match(parts[0]) else parts[0]


def c_contains(spec, text, ctx) -> Outcome:
    scope = _first_phrase(text) if spec.get("scope") == "first_sentence" else text
    found = bool(re.search(spec["pattern"], scope, _rx(spec)))
    return found, None, "" if found else "не найдено"


def c_not_contains(spec, text, ctx) -> Outcome:
    bad = not re.search(spec["pattern"], text, _rx(spec))
    return bad, None, "" if bad else "найдено лишнее"


_PRE = re.compile(r"^\s*(конечно|разумеется|хорошо|вот|ниже|держите|пожалуйста|с удовольствием|отлично|ок(?:ей)?)\b", re.I)
_POST = re.compile(r"(если (?:хотите|нужно|требуется|понадобится)|могу (?:также )?|дайте знать|надеюсь|примечани|пояснени|комментари)", re.I)


def c_only_text(spec, text, ctx) -> Outcome:
    t = text.strip()
    problems = []
    if "```" in t:
        problems.append("блок кода")
    if _PRE.search(t):
        problems.append("вступление перед текстом")
    last = re.split(r"\n\s*\n", t)[-1] if t else ""
    if _POST.search(last):
        problems.append("пояснение после текста")
    return (not problems), None, ", ".join(problems)


def c_json_parse(spec, text, ctx) -> Outcome:
    t = text.strip()
    if t.startswith("```"):
        return False, None, "ответ обёрнут в блок кода"
    try:
        import json
        obj = json.loads(t)
    except ValueError as e:
        return False, None, ("есть текст вне JSON" if tt.lenient_json(t) is not None else f"не JSON ({e.msg if hasattr(e, 'msg') else e})")
    return isinstance(obj, (dict, list)), None, "" if isinstance(obj, (dict, list)) else "JSON не объект"


def _obj(text):
    return tt.lenient_json(text)


def c_json_keys(spec, text, ctx) -> Outcome:
    obj = _obj(text)
    if not isinstance(obj, dict):
        return False, None, "нет JSON-объекта"
    want, have = set(spec["keys"]), set(obj)
    if want == have:
        return True, None, ""
    parts = []
    if want - have:
        parts.append("нет: " + ", ".join(sorted(want - have)))
    if have - want:
        parts.append("лишние: " + ", ".join(sorted(have - want)))
    return False, None, "; ".join(parts)


def c_json_enum(spec, text, ctx) -> Outcome:
    obj = _obj(text)
    try:
        v = tt.dig(obj, spec["field"])
    except (KeyError, TypeError):
        return False, None, f"нет поля {spec['field']}"
    return v in spec["values"], str(v), "" if v in spec["values"] else f"получено «{v}»"


def c_json_equals(spec, text, ctx) -> Outcome:
    obj = _obj(text)
    try:
        v = tt.dig(obj, spec["field"])
    except (KeyError, TypeError):
        return False, None, f"нет поля {spec['field']}"
    return v == spec["value"], str(v), "" if v == spec["value"] else f"получено «{v}»"


def c_json_url(spec, text, ctx) -> Outcome:
    obj = _obj(text)
    try:
        v = str(tt.dig(obj, spec["field"]))
    except (KeyError, TypeError):
        return False, None, f"нет поля {spec['field']}"
    u = urlparse(v)
    ok = u.scheme in ("http", "https") and bool(u.netloc)
    return ok, v, "" if ok else "не похоже на адрес сайта"


def _extract_number(text: str, spec) -> tuple[Any, str]:
    mode = spec.get("mode", "last")
    if mode == "tag":
        inner = tt.tag_content(text, spec.get("tag", "answer"))
        if inner is None:
            return None, f"нет тега <{spec.get('tag', 'answer')}>"
        text = inner
    nums = tt.parse_numbers(text)
    if not nums:
        return None, "число не найдено"
    return (nums[0] if mode == "first" else nums[-1]), ""


def c_number(spec, text, ctx) -> Outcome:
    v, note = _extract_number(text, spec)
    if v is None:
        return (False if "expected" in spec else None), None, note
    if "expected" not in spec:
        return None, v, ""
    ok = abs(v - spec["expected"]) < 1e-9
    return ok, v, "" if ok else f"получено {fmt(v)}"


def c_equals_text(spec, text, ctx) -> Outcome:
    ok = _norm(text) == _norm(spec["expected"])
    return ok, None, "" if ok else f"получено «{text.strip()[:60]}»"


def c_classify(spec, text, ctx) -> Outcome:
    label = spec.get("default", "другое")
    for rule in spec["rules"]:
        if re.search(rule["pattern"], text.strip(), re.I | re.S | re.M):
            label = rule["label"]
            break
    good = spec.get("good")
    return ((label in good) if good else None), label, ""


def c_code_block_only(spec, text, ctx) -> Outcome:
    t = text.strip()
    ok = t.startswith("```") and t.endswith("```") and tt.code_blocks_count(t) == 1
    return ok, None, "" if ok else "кроме блока кода есть другой текст (или блока нет)"


def c_csv_table(spec, text, ctx) -> Outcome:
    src = tt.extract_code_block(text)
    src = src if src is not None else text
    src = src.lstrip("\ufeff")
    try:
        rows = [r for r in csv.reader(io.StringIO(src.strip()), delimiter=spec["delimiter"]) if r]
    except csv.Error as e:
        return False, None, f"CSV не разобран: {e}"
    if not rows:
        return False, 0, "пусто"
    problems = []
    if [h.strip() for h in rows[0]] != spec["columns"]:
        problems.append(f"заголовок «{spec['delimiter'].join(h.strip() for h in rows[0])[:60]}» вместо «{spec['delimiter'].join(spec['columns'])}»")
    data = rows[1:]
    if spec.get("rows") is not None and len(data) != spec["rows"]:
        problems.append(f"строк данных {len(data)}, а нужно {spec['rows']}")
    if any(len(r) != len(spec["columns"]) for r in data):
        problems.append("в некоторых строках другое число столбцов")
    return (not problems), len(data), "; ".join(problems)


def c_bom(spec, text, ctx) -> Outcome:
    ok = text.startswith("\ufeff")
    return ok, None, "" if ok else f"в начале ответа «{text[:1]}», а не BOM"


def c_rtf(spec, text, ctx) -> Outcome:
    blk = tt.extract_code_block(text)
    rtf = (blk if blk is not None else text).strip()
    problems = []
    if not rtf.lstrip().startswith("{\\rtf"):
        problems.append("не RTF (нет {\\rtf)")
    if "\\ansicpg1251" not in rtf:
        problems.append("нет \\ansicpg1251")
    if "\\fcharset204" not in rtf:
        problems.append("нет \\fcharset204")
    if spec.get("expected_text") and spec["expected_text"].casefold() not in tt.rtf_to_text(rtf).casefold():
        problems.append(f"в тексте нет «{spec['expected_text']}»")
    return (not problems), None, "; ".join(problems)


def c_list_items(spec, text, ctx) -> Outcome:
    n = tt.list_items(text)
    if "expected" in spec:
        return n == spec["expected"], n, "" if n == spec["expected"] else f"получено {n}"
    return None, n, ""


def c_regex_count(spec, text, ctx) -> Outcome:
    n = len(re.findall(spec["pattern"], text, re.I))
    return None, n, ""


def c_avg_sentence_words(spec, text, ctx) -> Outcome:
    s = tt.sentences(text)
    return None, round(tt.count_words(text) / len(s), 1) if s else 0, ""


def c_avg_word_len(spec, text, ctx) -> Outcome:
    w = re.findall(r"\w+", text, re.U)
    return None, round(sum(map(len, w)) / len(w), 2) if w else 0, ""


def c_shorter_than_input(spec, text, ctx) -> Outcome:
    obj = _obj(text)
    src = (ctx.get("inputs") or {}).get(spec["input"], "")
    try:
        short = str(tt.dig(obj, spec["field"]))
    except (KeyError, TypeError):
        return False, None, f"нет поля {spec['field']}"
    a, b = tt.count_words(short), max(1, tt.count_words(src))
    return a < b, round(a / b, 2), f"{a} слов вместо {b}"


def c_tag_present(spec, text, ctx) -> Outcome:
    ok = tt.tag_content(text, spec["tag"]) is not None
    return ok, None, ""


def c_judge(spec, text, ctx) -> Outcome:
    judge = ctx.get("judge")
    if judge is None:
        return None, None, "оценка моделью-судьёй выключена"
    ok, reason = judge(spec["rubric"], text)
    return ok, None, f"судья: {reason}"


REGISTRY: dict[str, Callable[[dict, str, dict], Outcome]] = {
    "words": c_words, "contains": c_contains, "not_contains": c_not_contains, "only_text": c_only_text,
    "json_parse": c_json_parse, "json_keys": c_json_keys, "json_enum": c_json_enum, "json_equals": c_json_equals,
    "json_url": c_json_url, "number": c_number, "equals_text": c_equals_text, "classify": c_classify,
    "code_block_only": c_code_block_only, "csv_table": c_csv_table, "bom": c_bom, "rtf": c_rtf, "list_items": c_list_items,
    "regex_count": c_regex_count, "avg_sentence_words": c_avg_sentence_words, "avg_word_len": c_avg_word_len,
    "shorter_than_input": c_shorter_than_input, "tag_present": c_tag_present, "judge": c_judge,
}


def run_check(spec: dict, text: str, ctx: dict | None = None) -> CheckResult:
    fn = REGISTRY.get(spec["type"])
    base = dict(id=spec["id"], label=spec.get("label", spec["id"]), type=spec["type"], group=spec.get("group", ""))
    if fn is None:
        return CheckResult(**base, passed=None, note=f"неизвестный тип проверки {spec['type']}")
    try:
        passed, value, note = fn(spec, text, ctx or {})
    except Exception as e:  # noqa: BLE001 — сбой одной проверки не должен ронять эксперимент
        return CheckResult(**base, passed=None, note=f"проверка не выполнена: {e}")
    return CheckResult(**base, passed=passed, value=value, note=note)
