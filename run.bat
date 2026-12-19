@echo off
chcp 866 >nul
setlocal
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" goto :start
echo Окружение ещё не установлено. Запускаю install.bat ...
echo.
call "%~dp0install.bat"
if not exist ".venv\Scripts\pythonw.exe" exit /b 1

:start
start "" ".venv\Scripts\pythonw.exe" main.py %*
exit /b 0
