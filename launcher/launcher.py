"""LittleAgent.exe — лаунчер. Минимальный, без GUI и внешних зависимостей, меняется крайне редко.

1) применяет обновление из start/ в app/ (с резервной копией и откатом);
2) запускает app/LittleAgent.exe и завершается.
"""
import os
import subprocess
import sys
from pathlib import Path

from . import apply as applier, pubkey


def base_dir() -> Path:
    env = os.environ.get("LITTLEAGENT_HOME")
    if env:
        return Path(env).resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _log(base: Path, msg: str) -> None:
    try:
        (base / "data").mkdir(exist_ok=True)
        with open(base / "data" / "launcher.log", "a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except OSError:
        pass


def _message_box(text: str) -> None:
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, text, "LittleAgent", 0x10)
        except Exception:  # noqa: BLE001
            pass
    else:
        print(text, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    base = base_dir()
    start, app, data = base / "start", base / "app", base / "data"
    try:
        res = applier.apply_start_dir(start, app, data / "backup", pubkey.public_key(), lambda m: _log(base, m))
        if res.error:
            _log(base, "ОБНОВЛЕНИЕ: " + res.error)
            data.mkdir(exist_ok=True)
            (data / "update_error.txt").write_text(res.error, encoding="utf-8")
        elif res.applied:
            _log(base, f"ОБНОВЛЕНИЕ применено: версия {res.version or '?'}, файлов {len(res.applied)}")
    except Exception as e:  # noqa: BLE001 — запуск основной программы важнее обновления
        _log(base, f"ОБНОВЛЕНИЕ: непредвиденная ошибка {e!r}")

    exe = app / ("LittleAgent.exe" if os.name == "nt" else "LittleAgent")
    if exe.exists():
        cmd = [str(exe)] + argv
        cwd = str(app)
    elif not getattr(sys, "frozen", False) and (base / "main.py").exists():
        cmd = [sys.executable, str(base / "main.py")] + argv  # режим разработки
        cwd = str(base)
    else:
        msg = f"Не найдена основная программа:\n{exe}"
        _log(base, msg)
        _message_box(msg)
        return 2
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        subprocess.Popen(cmd, cwd=cwd, close_fds=True, **kwargs)
    except OSError as e:
        _log(base, f"Не удалось запустить: {e}")
        _message_box(f"Не удалось запустить основную программу:\n{e}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
