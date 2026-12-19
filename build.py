"""Сборка LittleAgent в exe (PyInstaller). Запускать на Windows:  python build.py [--with-python] [--clean]

Результат — готовый рабочий каталог  dist/LittleAgent/ :
    LittleAgent.exe          лаунчер (onefile, без GUI и зависимостей)
    app/LittleAgent.exe     основная программа (onedir) + app/python/ (встроенный Python, если --with-python)
    start/ prompts/ cache/ads/ data/ tools/ certs/
Скрипт проверяет собранную программу командой  app/LittleAgent.exe --selftest.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
OUT = ROOT / "dist" / "LittleAgent"
PBS_API = "https://api.github.com/repos/astral-sh/python-build-standalone/releases/latest"


def run(cmd: list[str], **kw) -> None:
    print("$", " ".join(map(str, cmd)))
    subprocess.run(cmd, check=True, **kw)


def pyinstaller(*args: str) -> None:
    run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--workpath", str(BUILD / "work"), "--specpath", str(BUILD / "spec"), *args])


def check_env() -> None:
    if sys.platform != "win32":
        print("ВНИМАНИЕ: сборка предназначена для Windows; на этой ОС получится не Windows-exe.", file=sys.stderr)
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        sys.exit("Не установлен PyInstaller: pip install -r requirements-dev.txt")
    sys.path.insert(0, str(ROOT))
    from launcher import pubkey
    if pubkey.public_key() is None:
        print("ВНИМАНИЕ: в launcher/pubkey.py не задан публичный ключ — автообновление с подписью работать не будет.\n"
              "          Создайте ключ: python tools/make_update.py keygen", file=sys.stderr)


def build_launcher() -> Path:
    pyinstaller("--onefile", "--noconsole", "--name", "LittleAgent", "--distpath", str(BUILD / "launcher"),
                "--paths", str(ROOT), "--exclude-module", "tkinter", "--exclude-module", "unittest", str(ROOT / "launcher_entry.py"))
    exe = BUILD / "launcher" / "LittleAgent.exe"
    if not exe.exists():
        sys.exit("Лаунчер не собрался.")
    return exe


def build_app() -> Path:
    pyinstaller("--onedir", "--noconsole", "--name", "LittleAgent", "--distpath", str(BUILD / "app"),
                "--paths", str(ROOT), "--collect-submodules", "littleagent", "--collect-submodules", "launcher",
                "--hidden-import", "PIL._tkinter_finder", "--hidden-import", "version", str(ROOT / "main.py"))
    folder = BUILD / "app" / "LittleAgent"
    if not (folder / "LittleAgent.exe").exists():
        sys.exit("Основная программа не собралась.")
    return folder


def fetch_python_runtime(dest: Path, url: str | None) -> None:
    """Встроенный Python со стандартной библиотекой, venv и pip (python-build-standalone, Windows x64).
    Нужен, чтобы вкладка «Python» и скрипты-оценщики работали на машине без установленного Python."""
    if url is None:
        req = urllib.request.Request(PBS_API, headers={"Accept": "application/vnd.github+json", "User-Agent": "LittleAgent-build"})
        assets = json.load(urllib.request.urlopen(req, timeout=60))["assets"]
        for ver in ("3.12", "3.11", "3.13"):
            pat = re.compile(rf"^cpython-{re.escape(ver)}\.\d+\+\d+-x86_64-pc-windows-msvc-install_only\.tar\.gz$")
            hit = next((a["browser_download_url"] for a in assets if pat.match(a["name"])), None)
            if hit:
                url = hit
                break
        if url is None:
            sys.exit("Не найден архив Python для Windows. Укажите --python-runtime-url.")
    print("Скачивание Python:", url)
    archive = BUILD / "python_runtime.tar.gz"
    archive.parent.mkdir(parents=True, exist_ok=True)
    urllib.request.urlretrieve(url, archive)
    tmp = BUILD / "python_unpack"
    shutil.rmtree(tmp, ignore_errors=True)
    with tarfile.open(archive) as t:
        t.extractall(tmp)
    src = tmp / "python"
    if not (src / "python.exe").exists():
        sys.exit("В архиве нет python/python.exe.")
    shutil.copytree(src, dest, dirs_exist_ok=True)


def assemble(launcher: Path, app: Path, python_url: str | None, with_python: bool) -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    shutil.copy2(launcher, OUT / "LittleAgent.exe")
    shutil.copytree(app, OUT / "app")
    for d in ("start", "cache/ads", "data", "tools", "models_ext"):
        (OUT / d).mkdir(parents=True, exist_ok=True)
    shutil.copytree(ROOT / "prompts", OUT / "prompts")
    shutil.copytree(ROOT / "certs", OUT / "certs")
    shutil.copytree(ROOT / "courses", OUT / "courses")   # каталог заданий курса и эталонные решения
    shutil.copy2(ROOT / "README.md", OUT / "README.md")
    if with_python:
        fetch_python_runtime(OUT / "app" / "python", python_url)


def selftest() -> None:
    exe = OUT / "app" / "LittleAgent.exe"
    if sys.platform != "win32":
        print("Самопроверка exe пропущена (не Windows).")
        return
    r = subprocess.run([str(exe), "--selftest"], timeout=180)
    res = (OUT / "data" / "selftest.txt").read_text(encoding="utf-8") if (OUT / "data" / "selftest.txt").exists() else ""
    if r.returncode != 0 or not res.startswith("OK"):
        sys.exit("Самопроверка не пройдена:\n" + res)
    print("Самопроверка:", res)
    (OUT / "data" / "selftest.txt").unlink(missing_ok=True)


def main() -> None:
    ap = argparse.ArgumentParser(description="Сборка LittleAgent")
    ap.add_argument("--clean", action="store_true", help="удалить build/ и dist/ перед сборкой")
    ap.add_argument("--with-python", action="store_true", help="положить в app/python/ встроенный Python (скачивается)")
    ap.add_argument("--python-runtime-url", help="адрес архива python-build-standalone install_only.tar.gz")
    a = ap.parse_args()
    check_env()
    if a.clean:
        shutil.rmtree(BUILD, ignore_errors=True)
        shutil.rmtree(ROOT / "dist", ignore_errors=True)
    launcher = build_launcher()
    app = build_app()
    assemble(launcher, app, a.python_runtime_url, a.with_python)
    selftest()
    print(f"\nГотово: {OUT}")


if __name__ == "__main__":
    main()
