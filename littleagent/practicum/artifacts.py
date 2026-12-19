"""Файлы-результаты заданий (CSV, RTF, текст) и разбор «как это откроется в Excel/Word»."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path

from .. import textenc
from . import text_tools as tt
from .engine import TaskRun


def _cp1251_rtf(text: str) -> bytes:
    """RTF в Windows-1251; символы вне кодовой страницы записываются как \\uN? (Unicode-экранирование)."""
    out = []
    for ch in text:
        try:
            ch.encode("cp1251")
            out.append(ch)
        except UnicodeEncodeError:
            code = ord(ch)
            out.append(f"\\u{code - 65536 if code > 32767 else code}?")
    return "".join(out).encode("cp1251")


def pick_content(text: str, mode: str) -> str:
    if mode == "text":
        return text
    blk = tt.extract_code_block(text)
    if mode == "code_block":
        if blk is None:
            raise ValueError("в ответе нет блока кода")
        return blk
    if mode == "code_block_or_text":
        return blk if blk is not None else text
    if mode == "rtf_or_text":
        if blk is not None and blk.lstrip().startswith("{\\rtf"):
            return blk
        return text
    return text


def save_artifacts(task: dict, run: TaskRun, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for spec in task.get("artifacts", []):
        stage = spec.get("stage") or next(s["id"] for s in task["stages"] if any(a["id"] == spec["arm"] for a in s["arms"]))
        ans = run.first_ok(stage, spec["arm"])
        if ans is None:
            continue
        content = pick_content(ans.text, spec["extract"])
        base = Path(spec["file"])
        for i, enc in enumerate(spec["encodings"]):
            name = base.name if i == 0 else f"{base.stem}.{enc}{base.suffix}"
            if enc == "cp1251":
                data = _cp1251_rtf(content) if base.suffix.lower() == ".rtf" else content.encode("cp1251", errors="replace")
            elif enc == "utf-8-sig":
                data = content.lstrip("\ufeff").encode("utf-8-sig")
            else:
                data = content.encode(enc)
            (out_dir / name).write_bytes(data)
            written.append(out_dir / name)
    return written


def analyze_file(path: Path) -> list[str]:
    data = path.read_bytes()
    suf = path.suffix.lower()
    if suf == ".csv":
        return analyze_csv_bytes(data)
    if suf == ".rtf":
        return analyze_rtf_bytes(data)
    return [f"Кодировка: {textenc.detect_best(data).label}"]


def analyze_csv_bytes(data: bytes) -> list[str]:
    """Прогноз открытия двойным щелчком в Excel русской Windows (эвристика, проверьте вручную)."""
    notes = []
    has_bom = data.startswith(b"\xef\xbb\xbf")
    best = textenc.detect_best(data)
    notes.append(f"Кодировка файла: {best.label}" + (", есть сигнатура (BOM)" if has_bom else ", сигнатуры (BOM) нет"))
    if not data.isascii():
        if has_bom:
            notes.append("Прогноз: сигнатура есть — Excel определит UTF-8, русские буквы отобразятся верно.")
        elif best.encoding in ("utf-8", "utf-8-sig"):
            notes.append("Прогноз: без сигнатуры Excel прочитает файл как ANSI (Windows-1251) — русские буквы, вероятно, превратятся в «кракозябры».")
    text = textenc.decode_bytes(data, best.encoding) if data else ""
    first = text.split("\n", 1)[0] if text else ""
    sep = ";" if first.count(";") >= first.count(",") and ";" in first else ("," if "," in first else "")
    if sep == ",":
        notes.append("Разделитель «,»: в русской локали Excel ожидает «;» — при двойном щелчке таблица, вероятно, откроется одним столбцом; "
                     "используйте «Данные → Из текста» и выберите запятую.")
    elif sep == ";":
        notes.append("Разделитель «;» совпадает с настройкой русской Windows — столбцы должны разбиться.")
    try:
        rows = [r for r in csv.reader(io.StringIO(text.lstrip("\ufeff")), delimiter=sep or ",") if r]
        notes.append(f"Таблица: столбцов {len(rows[0]) if rows else 0}, строк данных {max(0, len(rows) - 1)}.")
    except csv.Error:
        pass
    return notes


def analyze_rtf_bytes(data: bytes) -> list[str]:
    notes = []
    head = data[:600].decode("latin-1")
    has_cp = "\\ansicpg1251" in head
    has_cs = "\\fcharset204" in data.decode("latin-1")
    notes.append(f"Заголовок: \\ansicpg1251 — {'есть' if has_cp else 'НЕТ'}; \\fcharset204 — {'есть' if has_cs else 'НЕТ'}.")
    high = any(b > 127 for b in data)
    if not high:
        notes.append("Файл целиком ASCII: русские буквы закодированы escape-последовательностями (\\'xx или \\uN) — надёжный вариант.")
    else:
        try:
            data.decode("utf-8")
            notes.append("Файл записан в UTF-8, а заголовок объявляет Windows-1251: Word покажет русские буквы искажёнными. "
                         "Сравните с вариантом hello.rtf (записан в Windows-1251).")
        except UnicodeDecodeError:
            notes.append("Файл в однобайтовой кодировке (Windows-1251) — соответствует заголовку.")
    text = tt.rtf_to_text(data.decode("cp1251", errors="replace"))
    notes.append("Текст внутри (разбор программой): " + (text[:120].replace("\n", " ⏎ ") or "—"))
    return notes
