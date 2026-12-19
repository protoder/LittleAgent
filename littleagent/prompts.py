"""Каталог промптов (раздел 3 ТЗ): дерево папок, переменные {{имя|тип|описание}}, версии, скрипт-оценщик."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import pyrunner, textenc
from .errors import AgentError

VAR_TYPES = ("string", "file", "path")  # любой другой тип (в т. ч. старые number, memo, file_or_string) — string
VAR_RE = re.compile(r"\{\{([^|{}\n]+?)(?:\|([^|{}\n]*?)(?:\|([^\n]*?))?)?\}\}")
_TXT_RE = re.compile(r"^(?P<name>.+?)(?:\.(?P<ver>\d+))?\.txt$", re.I)
_CHECK_RE = re.compile(r"^(?P<name>.+)\.check\.py$", re.I)


@dataclass
class Variable:
    name: str
    type: str = "string"
    description: str = ""

    @property
    def caption(self) -> str:
        return f"{self.name} — {self.description}" if self.description else self.name


def parse_variables(text: str) -> list[Variable]:
    """Уникальные переменные в порядке появления. Типов три: string, file, path; всё остальное — string."""
    seen: dict[str, Variable] = {}
    for m in VAR_RE.finditer(text):
        name = m.group(1).strip()
        typ = (m.group(2) or "string").strip().lower() or "string"
        desc = (m.group(3) or "").strip()
        if name in seen:
            continue
        if typ not in VAR_TYPES:
            typ = "string"
        seen[name] = Variable(name, typ, desc)
    return list(seen.values())


def render(text: str, values: dict[str, str], strict: bool = False) -> str:
    def sub(m: re.Match) -> str:
        name = m.group(1).strip()
        if name not in values:
            if strict:
                raise AgentError(f"Не заполнена переменная «{name}».")
            return ""
        return values[name]

    return VAR_RE.sub(sub, text)


def resolve_value(var: Variable, value: str) -> str:
    """Превращает введённое пользователем значение в текст для подстановки.
    string — как есть (в т. ч. многострочный); file — содержимое файла; path — путь к существующей папке."""
    value = value if value is not None else ""
    if var.type == "file":
        p = Path(value.strip().strip('"'))
        if not p.is_file():
            raise AgentError(f"«{var.name}»: файл не найден: {p}")
        return textenc.read_text_auto(p)[0]
    if var.type == "path":
        p = Path(value.strip().strip('"'))
        if not value.strip() or not p.is_dir():
            raise AgentError(f"«{var.name}»: папка не найдена: {p}")
        return str(p)
    return value


# ------------------------------------------------------------------ каталог
@dataclass
class Prompt:
    name: str
    folder: Path
    versions: dict[int | None, Path] = field(default_factory=dict)
    check_script: Path | None = None

    def version_keys(self) -> list[int | None]:
        return sorted(self.versions, key=lambda v: -1 if v is None else v)

    def read(self, version: int | None) -> str:
        data = self.versions[version].read_bytes()
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:  # промпты должны быть в UTF-8, но не падаем на других кодировках
            return textenc.decode_bytes(data, textenc.detect_best(data).encoding)

    def save(self, version: int | None, text: str) -> None:
        """Записать шаблон (UTF-8). BOM и переводы строк CRLF сохраняются; запись атомарная."""
        path = self.versions[version]
        old = path.read_bytes()
        text = text.replace("\r\n", "\n")
        if b"\r\n" in old:
            text = text.replace("\n", "\r\n")
        data = text.encode("utf-8")
        if old.startswith(b"\xef\xbb\xbf"):
            data = b"\xef\xbb\xbf" + data
        tmp = path.with_name(f".{path.name}.tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)

    def version_label(self, version: int | None) -> str:
        return "основная" if version is None else f"версия {version}"

    def files(self) -> list[Path]:
        """Все файлы промпта: версии (по порядку) и скрипт-оценщик."""
        out = [self.versions[k] for k in self.version_keys()]
        if self.check_script:
            out.append(self.check_script)
        return out


@dataclass
class Folder:
    name: str
    path: Path
    folders: list["Folder"] = field(default_factory=list)
    prompts: list[Prompt] = field(default_factory=list)


def load_catalog(root: Path | str, show_empty: bool = False) -> Folder:
    """Дерево каталога. Пустые папки по умолчанию скрыты; интерфейс просит их показать (show_empty=True),
    чтобы только что созданный раздел или тема не пропадали из дерева, пока в них нет промптов."""
    root = Path(root)

    def scan(path: Path, name: str) -> Folder:
        node = Folder(name, path)
        by_name: dict[str, Prompt] = {}
        checks: dict[str, Path] = {}
        try:
            entries = sorted(path.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return node
        for e in entries:
            if e.is_dir() and not e.name.startswith("."):
                sub = scan(e, e.name)
                if show_empty or sub.folders or sub.prompts:
                    node.folders.append(sub)
            elif e.is_file():
                mc = _CHECK_RE.match(e.name)
                if mc:
                    checks[mc.group("name")] = e
                    continue
                mt = _TXT_RE.match(e.name)
                if mt:
                    p = by_name.setdefault(mt.group("name"), Prompt(mt.group("name"), path))
                    ver = int(mt.group("ver")) if mt.group("ver") is not None else None
                    p.versions[ver] = e
        for n, p in by_name.items():
            p.check_script = checks.get(n)
            node.prompts.append(p)
        node.prompts.sort(key=lambda p: p.name.lower())
        return node

    return scan(root, root.name) if root.is_dir() else Folder(root.name, root)


def find_prompt(folder: Path | str, name: str) -> Prompt | None:
    """Свежие сведения о промпте прямо с диска (версии и скрипт-оценщик могли измениться после построения дерева)."""
    for p in load_catalog(folder).prompts:
        if p.name == name:
            return p
    return None


# ------------------------------------------------------------------ управление каталогом
# Каталог: prompts/<Раздел>/<Тема>/<Промпт>. Папки создаются, переименовываются и удаляются только на двух верхних
# уровнях (раздел и тема); промпты можно добавлять в раздел или в тему. Удаляемое сначала копируется в deleted_prompts/.
MAX_FOLDER_LEVEL = 2
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
_VERSION_TAIL = re.compile(r"\.\d+$")


def validate_name(name: str, what: str = "Имя", prompt: bool = False) -> str:
    """Проверяет имя папки или промпта (имя станет именем файла в Windows) и возвращает его без лишних пробелов."""
    name = (name or "").strip()
    if not name:
        raise AgentError(f"{what} не может быть пустым.")
    if len(name) > 80:
        raise AgentError(f"{what} слишком длинное (не больше 80 символов).")
    bad = _BAD_CHARS.search(name)
    if bad:
        raise AgentError(f"{what} не может содержать символ «{bad.group()}» "
                         "(нельзя: \\ / : * ? \" < > |).")
    if name.startswith("."):
        raise AgentError(f"{what} не может начинаться с точки: такие папки каталог не показывает.")
    if name.endswith("."):
        raise AgentError(f"{what} не может оканчиваться точкой.")
    if name.split(".")[0].strip().lower() in _RESERVED:
        raise AgentError(f"«{name}» — служебное имя Windows, выберите другое.")
    if prompt and _VERSION_TAIL.search(name):
        raise AgentError(f"{what} не должно оканчиваться на точку и число: так обозначаются версии промпта "
                         f"(например, «{name}» — это версия {name.rsplit('.', 1)[1]}).")
    return name


def folder_level(root: Path | str, path: Path | str) -> int:
    """Глубина папки: каталог — 0, раздел — 1, тема — 2. Папка вне каталога — AgentError."""
    root, path = Path(root).resolve(), Path(path).resolve()
    try:
        return len(path.relative_to(root).parts)
    except ValueError:
        raise AgentError(f"Папка «{path}» находится вне каталога промптов.") from None


def _taken(folder: Path, name: str, ignore: Path | None = None) -> bool:
    """Есть ли в папке элемент с таким именем (без учёта регистра, как в Windows)."""
    low = name.lower()
    try:
        for e in folder.iterdir():
            if e.name.lower() == low and not (ignore and e.resolve() == ignore.resolve()):
                return True
    except OSError:
        pass
    return False


def _prompt_names(folder: Path) -> set[str]:
    out = set()
    try:
        for e in folder.iterdir():
            m = _TXT_RE.match(e.name) if e.is_file() else None
            if m:
                out.add(m.group("name").lower())
    except OSError:
        pass
    return out


def create_folder(root: Path | str, parent: Path | str, name: str) -> Path:
    """Новый раздел (parent — каталог) или новая тема (parent — раздел)."""
    root, parent = Path(root), Path(parent)
    name = validate_name(name, "Имя папки")
    if folder_level(root, parent) >= MAX_FOLDER_LEVEL:
        raise AgentError("Папки создаются только двух верхних уровней: раздел и тема. В теме лежат промпты.")
    if not parent.is_dir():
        raise AgentError(f"Папка «{parent}» не найдена.")
    if _taken(parent, name):
        raise AgentError(f"В «{parent.name}» уже есть «{name}».")
    target = parent / name
    try:
        target.mkdir()
    except OSError as e:
        raise AgentError(f"Не удалось создать папку: {e}") from e
    return target


def rename_folder(root: Path | str, path: Path | str, new_name: str) -> Path:
    root, path = Path(root), Path(path)
    new_name = validate_name(new_name, "Имя папки")
    if not 1 <= folder_level(root, path) <= MAX_FOLDER_LEVEL:
        raise AgentError("Переименовать можно только раздел или тему.")
    if not path.is_dir():
        raise AgentError(f"Папка «{path}» не найдена.")
    if new_name == path.name:
        return path
    if _taken(path.parent, new_name, ignore=path):
        raise AgentError(f"В «{path.parent.name}» уже есть «{new_name}».")
    target = path.with_name(new_name)
    try:
        path.rename(target)
    except OSError as e:
        raise AgentError(f"Не удалось переименовать папку (возможно, файл из неё открыт в другой программе): {e}") from e
    return target


def create_prompt(root: Path | str, folder: Path | str, name: str, text: str = "") -> Path:
    """Новый промпт «Имя.txt» (UTF-8) в разделе или теме. Возвращает путь к файлу."""
    root, folder = Path(root), Path(folder)
    name = validate_name(name, "Имя промпта", prompt=True)
    if not 1 <= folder_level(root, folder) <= MAX_FOLDER_LEVEL:
        raise AgentError("Промпт добавляется в раздел или в тему.")
    if not folder.is_dir():
        raise AgentError(f"Папка «{folder}» не найдена.")
    if name.lower() in _prompt_names(folder) or _taken(folder, name + ".txt"):
        raise AgentError(f"В «{folder.name}» уже есть промпт «{name}».")
    target = folder / f"{name}.txt"
    try:
        target.write_text(text, encoding="utf-8")
    except OSError as e:
        raise AgentError(f"Не удалось создать промпт: {e}") from e
    return target


def _renamed_file(path: Path, old: str, new: str) -> Path:
    """Файл промпта с новым именем: «Старое.txt» → «Новое.txt», «Старое.2.txt» → «Новое.2.txt», «Старое.check.py» → «Новое.check.py»."""
    return path.with_name(new + path.name[len(old):])


def rename_prompt(prompt: Prompt, new_name: str) -> Prompt:
    """Переименовывает промпт целиком: все версии и скрипт-оценщик. При сбое всё возвращается как было."""
    new_name = validate_name(new_name, "Имя промпта", prompt=True)
    old = prompt.name
    if new_name == old:
        return prompt
    folder = prompt.folder
    others = _prompt_names(folder) - {old.lower()}
    if new_name.lower() in others or any(_taken(folder, _renamed_file(f, old, new_name).name, ignore=f)
                                          for f in prompt.files()):
        raise AgentError(f"В «{folder.name}» уже есть промпт «{new_name}».")
    done: list[tuple[Path, Path]] = []
    try:
        for f in prompt.files():
            t = _renamed_file(f, old, new_name)
            f.rename(t)
            done.append((f, t))
    except OSError as e:
        for f, t in reversed(done):  # откат: промпт не должен остаться «разорванным» на два имени
            try:
                t.rename(f)
            except OSError:
                pass
        raise AgentError(f"Не удалось переименовать промпт (возможно, файл открыт в другой программе): {e}") from e
    new = Prompt(new_name, folder, {k: _renamed_file(v, old, new_name) for k, v in prompt.versions.items()},
                 _renamed_file(prompt.check_script, old, new_name) if prompt.check_script else None)
    return new


def _trash_dir(trash_root: Path, root: Path, parent: Path, names: list[str]) -> Path:
    """Папка в корзине для копий элементов `names`, лежащих в `parent`: deleted_prompts/<дата_время>/<путь внутри каталога>.
    Если такие имена там уже есть (два удаления за одну секунду), берётся соседняя папка «…_2», «…_3»: старые копии не затираются."""
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    rel = Path(parent).resolve().relative_to(root.resolve())
    for n in range(1, 1000):
        d = trash_root / (stamp if n == 1 else f"{stamp}_{n}") / rel
        if not any((d / name).exists() for name in names):
            return d
    raise AgentError("Не удалось подобрать имя в папке удалённых промптов.")


def count_folder(path: Path | str) -> tuple[int, int]:
    """(промптов, файлов) внутри папки — для текста подтверждения удаления."""
    files = [f for f in Path(path).rglob("*") if f.is_file()]
    names = {(f.parent, _TXT_RE.match(f.name).group("name").lower()) for f in files if _TXT_RE.match(f.name)}
    return len(names), len(files)


def delete_folder(root: Path | str, path: Path | str, trash_root: Path | str) -> Path:
    """Копирует раздел или тему со всем содержимым в trash_root и только после этого удаляет из каталога.
    Возвращает путь к копии."""
    root, path, trash_root = Path(root), Path(path), Path(trash_root)
    if not 1 <= folder_level(root, path) <= MAX_FOLDER_LEVEL:
        raise AgentError("Удалить можно только раздел или тему.")
    if not path.is_dir():
        raise AgentError(f"Папка «{path}» не найдена.")
    copy = _trash_dir(trash_root, root, path.parent, [path.name]) / path.name
    try:
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(path, copy)
    except OSError as e:
        shutil.rmtree(copy, ignore_errors=True)
        raise AgentError(f"Копия не создана, папка не удалена: {e}") from e
    try:
        shutil.rmtree(path)
    except OSError as e:
        raise AgentError(f"Копия сохранена в «{copy}», но папку удалить не удалось (возможно, файл из неё открыт в другой "
                         f"программе): {e}") from e
    return copy


def delete_prompt(root: Path | str, prompt: Prompt, trash_root: Path | str) -> Path:
    """Копирует все файлы промпта (версии и скрипт-оценщик) в trash_root, затем удаляет их из каталога.
    Возвращает папку, в которую легли копии."""
    root, trash_root = Path(root), Path(trash_root)
    folder_level(root, prompt.folder)  # промпт должен лежать внутри каталога
    files = prompt.files()
    dest_dir = _trash_dir(trash_root, root, prompt.folder, [f.name for f in files])
    copies: list[Path] = []
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        for f in files:
            shutil.copy2(f, dest_dir / f.name)
            copies.append(dest_dir / f.name)
    except OSError as e:
        for c in copies:
            c.unlink(missing_ok=True)
        raise AgentError(f"Копия не создана, промпт не удалён: {e}") from e
    failed = []
    for f in files:
        try:
            f.unlink()
        except OSError as e:
            failed.append(f"{f.name}: {e}")
    if failed:
        raise AgentError(f"Копия сохранена в «{dest_dir}», но не все файлы удалены (возможно, открыты в другой программе):\n"
                         + "\n".join(failed))
    return dest_dir


# ------------------------------------------------------------------ скрипт-оценщик
_RUNNER = r"""
import sys, json, runpy
script = sys.argv[1]
answers = json.loads(sys.stdin.buffer.read().decode("utf-8"))
ns = runpy.run_path(script, run_name="check_script")
fn = ns.get("evaluate")
if not callable(fn):
    sys.stderr.write("В скрипте нет функции evaluate(answers)\n")
    sys.exit(3)
res = fn(answers)
sys.stdout.flush()
sys.stdout.buffer.write(b"\n@@LA_RESULT@@" + json.dumps({"result": str(res)}, ensure_ascii=False).encode("utf-8"))
"""
_MARK = "@@LA_RESULT@@"


@dataclass
class CheckResult:
    ok: bool
    text: str = ""
    error: str = ""
    log: str = ""


def run_check(script: Path | str, answers: list[dict], timeout: float = 60) -> CheckResult:
    """Запускает evaluate(answers) в отдельном процессе с таймаутом."""
    script = Path(script)
    try:
        py = pyrunner.require_python()
    except AgentError as e:
        return CheckResult(False, error=str(e))
    payload = json.dumps(answers, ensure_ascii=False).encode("utf-8")
    try:
        p = subprocess.run(py + ["-X", "utf8", "-c", _RUNNER, str(script)], input=payload, capture_output=True,
                           timeout=timeout, cwd=str(script.parent), creationflags=pyrunner._NO_WINDOW)
    except subprocess.TimeoutExpired:
        return CheckResult(False, error=f"Скрипт оценки не уложился в {timeout:g} с и был остановлен.")
    except OSError as e:
        return CheckResult(False, error=f"Не удалось запустить скрипт оценки: {e}")
    out = p.stdout.decode("utf-8", errors="replace")
    err = p.stderr.decode("utf-8", errors="replace").strip()
    if p.returncode != 0:
        return CheckResult(False, error=err or f"Скрипт оценки завершился с кодом {p.returncode}.", log=out)
    if _MARK not in out:
        return CheckResult(False, error="Скрипт оценки не вернул результат.", log=out)
    log, _, tail = out.rpartition(_MARK)
    try:
        return CheckResult(True, text=json.loads(tail)["result"], log=log.strip())
    except (ValueError, KeyError):
        return CheckResult(False, error="Результат скрипта оценки не удалось прочитать.", log=out)
