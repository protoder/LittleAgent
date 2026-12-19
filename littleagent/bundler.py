"""Сборка файлов в один текст и разборка обратно (раздел 9 ТЗ).

Формат:  !!!путь!!!<необязательный текст до конца строки>
         содержимое файла (со следующей строки до следующего заголовка)
Путь — относительный (от исходной папки сборки: !!!config.py!!!, !!!sub/main.py!!!; разделитель «/» или «\\») либо
полный (C:\\dir\\f.txt, /home/f.txt — так писали прежние версии; они разбираются по-прежнему).

Для точного (побайтового) возврата файлов без завершающего перевода строки сборщик дописывает в
«хвост» заголовка служебную метку [no-eol:lf] или [no-eol:crlf]; разборщик по ней убирает добавленный
перевод строки. Любой другой текст в хвосте игнорируется, как требует ТЗ.
"""
from __future__ import annotations

import logging
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Iterable

from . import textenc
from .bom import iter_files, parse_masks
from .errors import AgentError, CancelledError

log = logging.getLogger("littleagent.bundler")
_ABS = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|/)")
_MARK = re.compile(rb"\[no-eol:(crlf|lf)\]")
_REL_BAD = re.compile(r'[<>:"|?*\x00-\x1f]')   # в относительном пути такие символы не бывают: это защита от строк вида «!!! Важно: !!!» в тексте


# ------------------------------------------------------------------ заголовки
def is_absolute(path: str) -> bool:
    return bool(_ABS.match(path))


def _valid_relative(path: str) -> bool:
    if not path or path != path.strip() or len(path) > 260 or _REL_BAD.search(path):
        return False
    return all(re.split(r"[\\/]", path))   # без пустых частей: «a//b», «/a», «a/» — не относительный путь


def parse_header(line: bytes) -> tuple[str, bytes] | None:
    """Если строка — заголовок, возвращает (путь, хвост), иначе None. Путь может быть относительным или полным."""
    body = line.rstrip(b"\r\n")
    if not body.startswith(b"!!!"):
        return None
    rest = body[3:]
    idx = rest.find(b"!!!")
    if idx <= 0:
        return None
    try:
        path = rest[:idx].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not is_absolute(path) and not _valid_relative(path):
        return None
    return path, rest[idx + 3:]


def make_header(path: str, data: bytes) -> bytes:
    tail = b""
    if data and not data.endswith((b"\n", b"\r")):
        tail = b" [no-eol:crlf]" if b"\r\n" in data else b" [no-eol:lf]"
    return b"!!!" + path.encode("utf-8") + b"!!!" + tail + b"\n"


# ------------------------------------------------------------------ сборка
@dataclass
class AssembleReport:
    parts: list[Path] = field(default_factory=list)
    files: int = 0
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def part_path(out_path: Path, index: int) -> Path:
    """Часть 0 — имя.ext, часть N — имя.N.ext."""
    return out_path if index == 0 else out_path.with_name(f"{out_path.stem}.{index}{out_path.suffix}")


def collect_files(sources: Iterable[Path | str], masks: str | Iterable[str], exclude: Iterable[Path] = ()) -> list[Path]:
    ms = parse_masks(masks) or ["*"]
    skip = {Path(e).resolve() for e in exclude}
    result: list[Path] = []
    seen: set[Path] = set()
    for src in sources:
        src = Path(src)
        found = [src] if src.is_file() else list(iter_files([src], ms))
        for f in found:
            r = f.resolve()
            if r not in seen and r not in skip:
                seen.add(r)
                result.append(r)
    return result


def _utf8_bytes(data: bytes) -> tuple[bytes, str | None]:
    """Возвращает байты в UTF-8 и название исходной кодировки, если пришлось перекодировать."""
    try:
        data.decode("utf-8")
        return data, None
    except UnicodeDecodeError:
        pass
    best = textenc.detect_best(data)
    return textenc.decode_bytes(data, best.encoding).encode("utf-8"), best.label


def assemble(sources: Iterable[Path | str], masks: str | Iterable[str], out_path: Path | str,
             split_kb: int = 0, cancel: threading.Event | None = None,
             progress: Callable[[int, int, str], None] | None = None, root: Path | str | None = None) -> AssembleReport:
    """root — исходная папка: пути в заголовках пишутся относительно неё, а относительные источники ищутся внутри неё
    (пустой список источников — вся папка). Без root в заголовки попадают полные пути (как в прежних версиях)."""
    out_path = Path(out_path)
    rep = AssembleReport()
    base: Path | None = None
    srcs = [Path(x) for x in sources]
    if root is not None:
        base = Path(root).resolve()
        if not base.is_dir():
            raise AgentError(f"Исходная папка не найдена: {base}")
        srcs = [x if x.is_absolute() else base / x for x in srcs] or [base]
        for x in srcs:
            try:
                x.resolve().relative_to(base)
            except ValueError:
                raise AgentError(f"«{x}» находится вне исходной папки {base}.") from None
    files = collect_files(srcs, masks, exclude=[part_path(out_path, i) for i in range(50)])
    limit = max(0, int(split_kb)) * 1024
    out_path.parent.mkdir(parents=True, exist_ok=True)
    handle = None
    size = 0
    index = 0
    try:
        for n, f in enumerate(files, 1):
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            if progress:
                progress(n - 1, len(files), f.name)
            try:
                raw = f.read_bytes()
            except OSError as e:
                rep.skipped.append((f, f"не прочитан: {e}"))
                rep.warnings.append(f"Пропущен {f}: {e}")
                continue
            if textenc.looks_binary(raw):
                rep.skipped.append((f, "двоичный файл"))
                rep.warnings.append(f"Пропущен двоичный файл: {f}")
                continue
            data, converted = _utf8_bytes(raw)
            if converted:
                rep.warnings.append(f"{f}: перекодирован из {converted} в UTF-8")
            if any(parse_header(line) for line in data.splitlines()):
                rep.warnings.append(f"{f}: внутри есть строки, похожие на заголовок (!!!путь!!!) — при разборке они будут восприняты как заголовки")
            shown = f.relative_to(base).as_posix() if base is not None else str(f)
            header = make_header(shown, data)
            if (parse_header(header) or ("",))[0] != shown:  # например, имя с пробелом в конце или с символом «:»
                rep.skipped.append((f, "имя нельзя записать в заголовок"))
                rep.warnings.append(f"Пропущен {f}: имя «{shown}» нельзя записать в заголовок сборки")
                continue
            if handle is None:
                part = part_path(out_path, index)
                handle = open(part, "wb")
                rep.parts.append(part)
                size = 0
            block = header + data
            if data and not data.endswith((b"\n", b"\r")):
                block += b"\r\n" if b"\r\n" in data else b"\n"
            handle.write(block)
            size += len(block)
            rep.files += 1
            if limit and size >= limit:  # закрываем часть только после целого файла
                handle.close()
                handle = None
                index += 1
        if progress:
            progress(len(files), len(files), "")
    finally:
        if handle is not None:
            handle.close()
    return rep


# ------------------------------------------------------------------ разборка
@dataclass
class Entry:
    path: str
    data: bytes


def find_parts(first: Path | str) -> list[Path]:
    first = Path(first)
    m = re.match(r"^(.*)\.0$", first.stem)
    base = m.group(1) if m else first.stem
    parts = [first]
    k = 1
    while True:
        nxt = first.with_name(f"{base}.{k}{first.suffix}")
        if not nxt.exists():
            return parts
        parts.append(nxt)
        k += 1


def parse_bundle(first_part: Path | str, warnings: list[str] | None = None) -> list[Entry]:
    warnings = warnings if warnings is not None else []
    entries: list[Entry] = []
    for part in find_parts(first_part):
        buf = Path(part).read_bytes()
        cur_path: str | None = None
        cur_tail = b""
        chunks: list[bytes] = []

        def finish() -> None:
            if cur_path is None:
                return
            data = b"".join(chunks)
            m = _MARK.search(cur_tail)
            if m:
                eol = b"\r\n" if m.group(1) == b"crlf" else b"\n"
                if data.endswith(eol):
                    data = data[:-len(eol)]
                else:
                    warnings.append(f"{cur_path}: метка конца строки не совпала с содержимым")
            entries.append(Entry(cur_path, data))

        for line in buf.splitlines(keepends=True):
            hdr = parse_header(line)
            if hdr:
                finish()
                cur_path, cur_tail = hdr
                chunks = []
            elif cur_path is not None:
                chunks.append(line)
            elif line.strip():
                warnings.append(f"{Path(part).name}: текст до первого заголовка проигнорирован")
        finish()
    return entries


@dataclass
class PlannedFile:
    source_path: str
    target: Path | None
    data: bytes
    exists: bool = False
    error: str | None = None


def _split_path(p: str) -> tuple[str, list[str], bool]:
    """-> (ключ диска, компоненты каталога+имя, это windows-путь)."""
    if re.match(r"^[A-Za-z]:[\\/]", p) or p.startswith("\\\\"):
        pw = PureWindowsPath(p)
        drive = pw.drive.replace(":", "").replace("\\", "_").strip("_")
        return drive, list(pw.parts[1:]), True
    return "", list(PurePosixPath(p).parts[1:]), False


def _clean(parts: list[str]) -> str | None:
    for x in parts:
        if x in ("", ".", "..") or "\x00" in x:
            return f"недопустимый компонент пути «{x}»"
    return None


def _rel_parts(p: str) -> list[str]:
    return [x for x in re.split(r"[\\/]+", p) if x not in ("", ".")]


def plan_extract(entries: list[Entry], mode: str = "original", dest: Path | str | None = None) -> list[PlannedFile]:
    """Относительные пути из сборки всегда раскладываются внутри папки dest. Полные пути: mode='original' — по исходным
    путям; mode='folder' — в папку dest с сохранением структуры (общее начало путей отбрасывается)."""
    plan: list[PlannedFile] = []
    used: set[str] = set()
    root = Path(dest).resolve() if dest else None
    if mode == "folder" and root is None:
        raise ValueError("Не выбрана папка назначения.")
    abs_ids = [i for i, e in enumerate(entries) if is_absolute(e.path)]
    split = {i: _split_path(entries[i].path) for i in abs_ids}
    drives = {split[i][0].lower() for i in abs_ids}
    common: dict[str, list[str]] = {}
    if mode == "folder":
        by_drive: dict[str, list[list[str]]] = {}
        for i in abs_ids:
            by_drive.setdefault(split[i][0].lower(), []).append(split[i][1][:-1])
        for drv, dirs in by_drive.items():
            pref = list(dirs[0])
            for d in dirs[1:]:
                k = 0
                while k < min(len(pref), len(d)) and pref[k].casefold() == d[k].casefold():
                    k += 1
                pref = pref[:k]
            common[drv] = pref
    for i, e in enumerate(entries):
        pf = PlannedFile(e.path, None, e.data)
        try:
            if i not in split:  # относительный путь
                parts = _rel_parts(e.path)
                if root is None:
                    pf.error = "путь в сборке относительный: выберите папку, в которую разобрать"
                elif not parts:
                    pf.error = "пустой путь"
                else:
                    pf.error = _clean(parts)
                    if not pf.error:
                        target = root.joinpath(*parts).resolve()
                        if root != target and root not in target.parents:
                            pf.error = "путь выходит за пределы выбранной папки"
                        else:
                            pf.target = target
            elif mode == "original":
                drv, parts, is_win = split[i]
                if is_win and os.name != "nt":
                    pf.error = "путь Windows нельзя восстановить в этой ОС — используйте режим «в папку»"
                else:
                    pf.error = _clean(parts)
                    if not pf.error:
                        pf.target = Path(e.path)
            else:
                drv, parts, _w = split[i]
                rel = parts[len(common[drv.lower()]):]
                pf.error = _clean(rel)
                if not pf.error:
                    sub = root / (drv if len(drives) > 1 and drv else "")
                    target = (sub.joinpath(*rel)).resolve()
                    if root != target and root not in target.parents:
                        pf.error = "путь выходит за пределы выбранной папки"
                    else:
                        pf.target = target
            if pf.target is not None:
                key = os.path.normcase(str(pf.target))
                if key in used:
                    pf.error, pf.target = "дубликат: файл с таким путём уже есть в сборке", None
                else:
                    used.add(key)
                    pf.exists = pf.target.exists()
        except (OSError, ValueError) as ex:
            pf.error, pf.target = str(ex), None
        plan.append(pf)
    return plan


@dataclass
class WriteReport:
    written: list[Path] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    errors: list[tuple[str, str]] = field(default_factory=list)


def write_plan(plan: list[PlannedFile], overwrite: bool | Callable[[Path], bool] = False,
               cancel: threading.Event | None = None) -> WriteReport:
    rep = WriteReport()
    for pf in plan:
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        if pf.error or pf.target is None:
            rep.skipped.append((pf.source_path, pf.error or "нет цели"))
            continue
        if pf.target.exists():
            allow = overwrite(pf.target) if callable(overwrite) else bool(overwrite)
            if not allow:
                rep.skipped.append((str(pf.target), "уже существует, перезапись не разрешена"))
                continue
        tmp = pf.target.with_name(f".{pf.target.name}.la_tmp")
        try:
            pf.target.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(pf.data)
            os.replace(tmp, pf.target)
            rep.written.append(pf.target)
        except OSError as ex:
            rep.errors.append((str(pf.target), str(ex)))
            try:
                tmp.unlink()
            except OSError:
                pass
    return rep
