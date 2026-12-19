"""Встроенный Python для запуска программ из выбранной папки (раздел 10 ТЗ): venv, запуск, тесты.

Интерпретатор ищется так: 1) встроенный <app|base>/python/python.exe (кладёт build.py);
2) в режиме разработки — sys.executable; 3) лаунчер «py -3»; 4) python/python3 из PATH.
В замороженном exe sys.executable — это сама LittleAgent.exe, её для запуска скриптов использовать НЕЛЬЗЯ.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import paths
from .errors import AgentError

IS_WIN = os.name == "nt"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def bundled_python() -> Path | None:
    for root in (paths.app_dir(), paths.base_dir()):
        p = root / "python" / ("python.exe" if IS_WIN else "bin/python3")
        if p.exists():
            return p
    return None


def _works(cmd: list[str]) -> bool:
    try:
        r = subprocess.run(cmd + ["--version"], capture_output=True, timeout=15, creationflags=_NO_WINDOW)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def find_python() -> list[str] | None:
    candidates: list[list[str]] = []
    b = bundled_python()
    if b:
        candidates.append([str(b)])
    if not paths.is_frozen():
        candidates.append([sys.executable])
    if shutil.which("py"):
        candidates.append(["py", "-3"])
    for name in ("python", "python3"):
        w = shutil.which(name)
        if w:
            candidates.append([w])
    for c in candidates:
        if _works(c):
            return c
    return None


def require_python() -> list[str]:
    py = find_python()
    if not py:
        raise AgentError("Не найден Python. Установите Python 3.11+ или соберите программу с встроенным Python (build.py --with-python).")
    return py


def venv_python(project: Path) -> Path:
    return project / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")


def project_python(project: Path) -> list[str]:
    v = venv_python(project)
    return [str(v)] if v.exists() else require_python()


def find_main(project: Path) -> Path | None:
    for name in ("main.py", "__main__.py"):
        p = project / name
        if p.exists():
            return p
    return None


# ------------------------------------------------------------------ процессы
def kill_tree(proc: subprocess.Popen) -> None:
    try:
        if IS_WIN:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                           creationflags=_NO_WINDOW, timeout=15)
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (OSError, subprocess.SubprocessError, ProcessLookupError):
        try:
            proc.kill()
        except OSError:
            pass


def run_streaming(cmd: list[str], cwd: Path | str, on_line: Callable[[str], None],
                  stop: threading.Event | None = None, extra_env: dict | None = None,
                  timeout: float | None = None) -> int:
    """Запускает процесс, построчно отдаёт вывод (stdout+stderr). Возвращает код возврата (-1 — остановлен, -2 — истёк timeout)."""
    env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8", **(extra_env or {}))
    kwargs: dict = {}
    if IS_WIN:
        kwargs["creationflags"] = _NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                env=env, **kwargs)
    except OSError as e:
        raise AgentError(f"Не удалось запустить процесс: {e}") from e
    done = threading.Event()
    flags = {"stopped": False, "timeout": False}
    t0 = time.monotonic()

    def watcher() -> None:
        while not done.wait(0.1):
            if stop is not None and stop.is_set():
                flags["stopped"] = True
                kill_tree(proc)
                return
            if timeout is not None and time.monotonic() - t0 > timeout:
                flags["timeout"] = True
                kill_tree(proc)
                return

    threading.Thread(target=watcher, daemon=True).start()
    try:
        assert proc.stdout is not None
        for raw in iter(proc.stdout.readline, b""):
            on_line(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        proc.wait()
    finally:
        done.set()
        if proc.stdout:
            proc.stdout.close()
    return -1 if flags["stopped"] else (-2 if flags["timeout"] else proc.returncode)


# ------------------------------------------------------------------ операции над проектом
def create_venv(project: Path, on_line, stop=None) -> int:
    on_line(f"$ создание виртуального окружения {project / '.venv'}")
    return run_streaming(require_python() + ["-m", "venv", ".venv"], project, on_line, stop)


def install_deps(project: Path, on_line, stop=None) -> int:
    """.venv + pip install -r requirements.txt (или pip install -e . для pyproject.toml)."""
    req, pyproj = project / "requirements.txt", project / "pyproject.toml"
    if not req.exists() and not pyproj.exists():
        raise AgentError("В папке нет ни requirements.txt, ни pyproject.toml.")
    if not venv_python(project).exists():
        rc = create_venv(project, on_line, stop)
        if rc != 0:
            return rc
    py = str(venv_python(project))
    args = ["-m", "pip", "install", "-r", "requirements.txt"] if req.exists() else ["-m", "pip", "install", "-e", "."]
    on_line("$ pip " + " ".join(args[2:]))
    return run_streaming([py] + args, project, on_line, stop)


def run_main(project: Path, on_line, stop=None) -> int:
    main = find_main(project)
    if main is None:
        raise AgentError("В папке нет main.py или __main__.py.")
    cmd = project_python(project) + [str(main)]
    on_line("$ " + " ".join(cmd))
    return run_streaming(cmd, project, on_line, stop)


@dataclass
class TestSummary:
    runner: str = ""
    passed: int = 0
    failed: int = 0
    skipped: int = 0
    returncode: int = 0
    output: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and self.failed == 0

    def text(self) -> str:
        return f"Тесты ({self.runner}): прошло {self.passed}, упало {self.failed}, пропущено {self.skipped}"


def parse_test_output(lines: list[str], runner: str) -> TestSummary:
    s = TestSummary(runner=runner, output=lines)
    text = "\n".join(lines)
    if runner == "pytest":
        for line in reversed(lines):
            if re.search(r"\d+ (passed|failed|error|errors|skipped)", line) and " in " in line:
                for n, kind in re.findall(r"(\d+) (passed|failed|errors?|skipped)", line):
                    n = int(n)
                    if kind == "passed":
                        s.passed += n
                    elif kind == "skipped":
                        s.skipped += n
                    else:
                        s.failed += n
                break
    else:
        m = re.search(r"Ran (\d+) tests?", text)
        total = int(m.group(1)) if m else 0
        fails = sum(int(x) for x in re.findall(r"(?:failures|errors)=(\d+)", text))
        skipped = sum(int(x) for x in re.findall(r"skipped=(\d+)", text))
        s.failed, s.skipped = fails, skipped
        s.passed = max(0, total - fails - skipped)
    return s


def run_tests(project: Path, on_line, stop=None) -> TestSummary:
    py = project_python(project)
    has_pytest = _works(py + ["-c", "import pytest"]) if False else subprocess.run(
        py + ["-c", "import pytest"], capture_output=True, creationflags=_NO_WINDOW).returncode == 0
    runner, cmd = ("pytest", py + ["-m", "pytest", "-q"]) if has_pytest else ("unittest", py + ["-m", "unittest", "discover", "-v"])
    on_line("$ " + " ".join(cmd))
    lines: list[str] = []

    def collect(line: str) -> None:
        lines.append(line)
        on_line(line)

    rc = run_streaming(cmd, project, collect, stop)
    summary = parse_test_output(lines, runner)
    summary.returncode = rc
    return summary
