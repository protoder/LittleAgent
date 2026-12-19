"""Точка входа для PyInstaller: LittleAgent.exe (лаунчер). Только стандартная библиотека."""
import sys

from launcher.launcher import main

if __name__ == "__main__":
    sys.exit(main())
