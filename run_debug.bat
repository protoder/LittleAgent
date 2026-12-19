@echo off
chcp 866 >nul
setlocal
cd /d "%~dp0"
title LittleAgent - отладочный запуск

if exist ".venv\Scripts\python.exe" goto :go
echo Окружение не установлено. Сначала запустите install.bat
echo.
pause
exit /b 1

:go
echo Запуск LittleAgent с выводом в это окно. Закройте окно программы, чтобы увидеть итог.
echo.
".venv\Scripts\python.exe" main.py %*
echo.
echo Программа завершилась, код возврата: %ERRORLEVEL%
echo.
if exist "data\crash.txt" echo --- data\crash.txt ---
if exist "data\crash.txt" type "data\crash.txt"
echo.
echo --- последние строки журнала data\log.txt ---
powershell -NoProfile -Command "if (Test-Path 'data\log.txt') { Get-Content -Tail 25 -Encoding UTF8 'data\log.txt' } else { 'журнала пока нет' }"
echo.
pause
exit /b 0
