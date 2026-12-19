@echo off
chcp 866 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title LittleAgent - установка

echo.
echo ================================================
echo   Установка LittleAgent
echo ================================================
echo.

rem ---------- 1. Поиск Python 3.11 или новее ----------
set "PY="
for %%C in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do call :try_python "%%~C"
if not defined PY goto :no_python
echo [1/5] Найден Python: %PY%

%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 goto :no_tk

rem ---------- 2. Виртуальное окружение ----------
if exist ".venv\Scripts\python.exe" goto :have_venv
echo [2/5] Создаю виртуальное окружение .venv ...
%PY% -m venv .venv
if errorlevel 1 goto :fail_venv
goto :venv_ready
:have_venv
echo [2/5] Виртуальное окружение .venv уже есть.
:venv_ready
set "VPY=%CD%\.venv\Scripts\python.exe"

rem ---------- 3. Зависимости ----------
echo [3/5] Устанавливаю зависимости из requirements.txt ...
"%VPY%" -m pip install --upgrade pip >nul 2>nul
"%VPY%" -m pip install -r requirements.txt
if errorlevel 1 goto :fail_pip

rem ---------- 4. Самопроверка ----------
echo [4/5] Проверяю установку ...
if exist "data\selftest.txt" del "data\selftest.txt"
"%VPY%" main.py --selftest
if errorlevel 1 goto :fail_selftest
if exist "data\selftest.txt" type "data\selftest.txt"
if exist "data\selftest.txt" del "data\selftest.txt"
echo.

rem ---------- 5. Необязательное ----------
echo [5/5] Дополнительно.
echo.
choice /c YN /m "Скачать ffmpeg и pandoc в папку tools сейчас? Они нужны вкладкам Аудио/видео и Markdown"
if errorlevel 2 goto :skip_tools
echo Скачиваю ffmpeg, около 100 МБ, это может занять несколько минут ...
"%VPY%" -c "from littleagent import tools_dl; print(tools_dl.download_tool('ffmpeg'))"
if errorlevel 1 echo Не удалось скачать ffmpeg. Позже программа предложит скачать его сама.
echo Скачиваю pandoc ...
"%VPY%" -c "from littleagent import tools_dl; print(tools_dl.download_tool('pandoc'))"
if errorlevel 1 echo Не удалось скачать pandoc. Позже программа предложит скачать его сама.
:skip_tools
echo.
choice /c YN /m "Создать ярлык LittleAgent на рабочем столе"
if errorlevel 2 goto :skip_shortcut
powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object -ComObject WScript.Shell; $d=[Environment]::GetFolderPath('Desktop'); $s=$w.CreateShortcut((Join-Path $d 'LittleAgent.lnk')); $s.TargetPath='%CD%\.venv\Scripts\pythonw.exe'; $s.Arguments='main.py'; $s.WorkingDirectory='%CD%'; $s.Description='LittleAgent'; $s.Save()"
if errorlevel 1 (echo Ярлык создать не удалось.) else (echo Ярлык создан на рабочем столе.)
:skip_shortcut

echo.
echo ================================================
echo   Готово. Для запуска откройте run.bat
echo ================================================
echo.
echo Что сделать в первый раз:
echo   1. Вкладка "Запрос", кнопка "Ключ API...": вставьте ключ GigaChat или ProxyAPI.
echo   2. Для GigaChat положите корневой сертификат Минцифры в папку certs
echo      или установите его в Windows. Подробности в README.md.
echo.
pause
exit /b 0

rem ---------- Подпрограммы и ошибки ----------
:try_python
if defined PY exit /b 0
%~1 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0

:no_python
echo Python 3.11 или новее не найден.
echo.
where winget >nul 2>nul
if errorlevel 1 goto :manual_python
choice /c YN /m "Установить Python 3.12 через winget сейчас"
if errorlevel 2 goto :manual_python
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo.
echo Если установка прошла успешно, закройте это окно и запустите install.bat заново:
echo после установки Python нужно открыть новое окно, чтобы он появился в PATH.
echo.
pause
exit /b 1

:manual_python
echo Скачайте и установите Python 3.12 или новее: https://www.python.org/downloads/windows/
echo При установке отметьте "Add python.exe to PATH" и оставьте включённым "tcl/tk and IDLE".
echo После установки запустите install.bat заново.
echo.
pause
exit /b 1

:no_tk
echo В найденном Python нет tkinter, а без него окно программы не откроется.
echo Переустановите Python и оставьте включённым пункт "tcl/tk and IDLE",
echo затем запустите install.bat заново.
echo.
pause
exit /b 1

:fail_venv
echo Не удалось создать виртуальное окружение. Закройте программы, которые могут держать папку .venv, и повторите.
echo.
pause
exit /b 1

:fail_pip
echo Не удалось установить зависимости. Проверьте подключение к интернету и повторите install.bat.
echo.
pause
exit /b 1

:fail_selftest
echo Самопроверка не пройдена:
if exist "data\selftest.txt" type "data\selftest.txt"
echo.
pause
exit /b 1
