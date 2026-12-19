"""Точка входа основной программы LittleAgent (app/LittleAgent.exe)."""
import sys
import traceback


def selftest() -> int:
    """Проверка собранного exe без GUI: все модули импортируются, модели находятся. Результат — data/selftest.txt."""
    import importlib
    import pkgutil
    out = "OK"
    code = 0
    try:
        import littleagent
        from littleagent import models, paths
        for m in pkgutil.walk_packages(littleagent.__path__, "littleagent."):
            if ".gui" not in m.name:
                importlib.import_module(m.name)
        import launcher.manifest, launcher.apply, version  # noqa: F401
        import tkinter, ssl  # noqa: F401
        found = sorted(models.discover())
        out = "OK models=" + ",".join(found)
        if not {"gigachat", "proxyapi"} <= set(found):
            raise RuntimeError("модели не найдены: " + out)
    except Exception:  # noqa: BLE001
        out, code = traceback.format_exc(), 1
    try:
        from littleagent import paths
        paths.data_dir().mkdir(parents=True, exist_ok=True)
        (paths.data_dir() / "selftest.txt").write_text(out, encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return code


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    try:
        from littleagent.gui.app import App
        App().mainloop()
        return 0
    except Exception:  # noqa: BLE001 — даже ошибка запуска показывается окном, а не крашем
        text = traceback.format_exc()
        try:
            from littleagent import paths
            paths.data_dir().mkdir(parents=True, exist_ok=True)
            (paths.data_dir() / "crash.txt").write_text(text, encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
        try:
            import tkinter as tk
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showerror("LittleAgent: ошибка запуска", text[-1500:])
        except Exception:  # noqa: BLE001
            print(text, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
