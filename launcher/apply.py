"""Применение обновления: start/ -> app/ с резервной копией и откатом. Только stdlib."""
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import manifest as mf

MARKER = "update.json"


@dataclass
class ApplyResult:
    applied: list = field(default_factory=list)
    version: str | None = None
    error: str | None = None
    rolled_back: bool = False
    signed: bool = False


def _payload_files(start: Path) -> list[str]:
    out = []
    for dirpath, dirnames, filenames in os.walk(start):
        rel_dir = Path(dirpath).relative_to(start)
        if rel_dir == Path("."):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for name in filenames:
            if rel_dir == Path(".") and (name == MARKER or name.startswith(".")):
                continue
            out.append((rel_dir / name).as_posix())
    return sorted(out)


def clear_dir(start: Path) -> None:
    if not start.is_dir():
        return
    for child in start.iterdir():
        try:
            shutil.rmtree(child) if child.is_dir() else child.unlink()
        except OSError:
            pass


def _replace_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(f".{dst.name}.new")
    shutil.copy2(src, tmp)
    os.replace(tmp, dst)


def apply_start_dir(start: Path, app: Path, backup_root: Path, public_key: bytes | None, log=lambda m: None,
                    keep_backups: int = 3) -> ApplyResult:
    res = ApplyResult()
    start, app, backup_root = Path(start), Path(app), Path(backup_root)
    if not start.is_dir():
        return res
    shutil.rmtree(start / ".download", ignore_errors=True)  # недокачанное — не применяем
    marker = start / MARKER
    if marker.exists():
        try:
            doc = json.loads(marker.read_text(encoding="utf-8-sig"))
            man, sig = doc["manifest"], doc["signature"]
        except (OSError, ValueError, KeyError, TypeError):
            res.error = "update.json повреждён; обновление отброшено"
            clear_dir(start)
            return res
        if not mf.verify_manifest(man, sig, public_key):
            res.error = "подпись обновления недействительна; обновление отброшено"
            clear_dir(start)
            return res
        problems = mf.check_files(start, man)
        if problems:
            res.error = "проверка файлов обновления не пройдена: " + "; ".join(problems[:3])
            clear_dir(start)
            return res
        files = sorted(mf.safe_relpath(f["path"]) for f in man["files"])
        res.version, res.signed = str(man.get("version", "")) or None, True
    else:
        files = _payload_files(start)  # файлы, положенные вручную (без update.json)
    if not files:
        clear_dir(start)
        return res

    backup = backup_root / time.strftime("%Y%m%d-%H%M%S")
    done: list[tuple[Path, bool]] = []  # (цель, существовала ли раньше)
    try:
        app_root = app.resolve()
        for rel in files:
            target = (app / rel).resolve()
            if app_root != target and app_root not in target.parents:
                raise OSError(f"путь вне каталога программы: {rel}")
            existed = target.exists()
            if existed:
                (backup / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup / rel)
            done.append((target, existed))
            _replace_file(start / rel, target)
            res.applied.append(rel)
    except Exception as e:  # noqa: BLE001 — любая ошибка = откат
        res.error = f"не удалось применить обновление: {e}"
        res.applied = []
        res.rolled_back = True
        for target, existed in reversed(done):
            try:
                if existed:
                    _replace_file(backup / target.relative_to(app_root), target)
                elif target.exists():
                    target.unlink()
            except OSError:
                res.error += f" (не удалось откатить {target.name}!)"
        clear_dir(start)
        return res

    clear_dir(start)
    try:
        olds = sorted(p for p in backup_root.iterdir() if p.is_dir())
        for old in olds[:-keep_backups]:
            shutil.rmtree(old, ignore_errors=True)
    except OSError:
        pass
    return res
