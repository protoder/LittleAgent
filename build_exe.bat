@echo off
chcp 866 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title LittleAgent - сборка exe

rem Сборка LittleAgent в exe одним запуском. Результат: dist\LittleAgent\LittleAgent.exe
rem Параметры (необязательные):  /py - встроить Python без вопроса,  /nopy - не встраивать,  /nopause - не ждать клавишу в конце.
rem Если GitHub недоступен, перед запуском задайте адрес архива Python:  set PY_RUNTIME_URL=https://...install_only.tar.gz

set "WITH_PY="
set "NOPAUSE="
:args
if "%~1"=="" goto :args_done
if /i "%~1"=="/py" set "WITH_PY=1"
if /i "%~1"=="/nopy" set "WITH_PY=0"
if /i "%~1"=="/nopause" set "NOPAUSE=1"
shift
goto :args
:args_done

echo.
echo ================================================
echo   Сборка LittleAgent в exe
echo ================================================
echo.

rem ---------- 1. Поиск Python 3.11 или новее ----------
set "PY="
for %%C in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do call :try_python "%%~C"
if not defined PY goto :no_python
echo [1/5] Найден Python: %PY%

%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 goto :no_tk
%PY% -c "import struct,sys; sys.exit(0 if struct.calcsize('P')==8 else 1)" >nul 2>nul
if errorlevel 1 echo       Внимание: Python 32-разрядный, exe получится 32-разрядным. Лучше установить 64-разрядный Python.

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

rem ---------- 3. Зависимости для сборки ----------
echo [3/5] Устанавливаю зависимости (requirements-dev.txt, в нём PyInstaller) ...
"%VPY%" -m pip install --upgrade pip >nul 2>nul
"%VPY%" -m pip install -r requirements-dev.txt
if errorlevel 1 goto :fail_pip

rem ---------- 4. Ключ обновлений и встроенный Python ----------
"%VPY%" -c "import sys; sys.path.insert(0,'.'); from launcher import pubkey; sys.exit(0 if pubkey.public_key() else 1)" >nul 2>nul
if not errorlevel 1 goto :key_ok
echo.
echo Внимание: в launcher\pubkey.py нет ключа подписи обновлений.
echo Сборка получится рабочей, но автообновление не будет принимать обновления.
echo Чтобы включить его, создайте ключ запуском make_keys.bat и соберите программу заново.
echo.
choice /c YN /m "Продолжить сборку без ключа"
if errorlevel 2 goto :stop_for_key
:key_ok

if defined WITH_PY goto :py_decided
echo.
choice /c YN /m "Встроить Python для вкладки Python и скриптов оценки (скачивается с GitHub, около 40 МБ)"
if errorlevel 2 goto :py_no
set "WITH_PY=1"
goto :py_decided
:py_no
set "WITH_PY=0"
:py_decided

rem ---------- 5. Сборка ----------
echo.
echo [4/5] Собираю программу. Это займёт несколько минут, окно не закрывайте ...
echo.
if "%WITH_PY%"=="1" goto :build_py
"%VPY%" build.py --clean
goto :built
:build_py
if defined PY_RUNTIME_URL goto :build_py_url
"%VPY%" build.py --clean --with-python
goto :built
:build_py_url
"%VPY%" build.py --clean --with-python --python-runtime-url "%PY_RUNTIME_URL%"
:built
if errorlevel 1 goto :fail_build
if not exist "dist\LittleAgent\LittleAgent.exe" goto :fail_nofile

echo.
echo ================================================
echo   [5/5] Готово
echo ================================================
echo.
echo Программа: %CD%\dist\LittleAgent\LittleAgent.exe
echo Для переноса на другой компьютер копируйте папку dist\LittleAgent целиком.
echo Размер папки, МБ:
powershell -NoProfile -Command "[math]::Round((Get-ChildItem 'dist\LittleAgent' -Recurse -File | Measure-Object Length -Sum).Sum/1MB)"
echo.
choice /c YN /m "Открыть папку dist\LittleAgent"
if errorlevel 2 goto :done
start "" explorer "%CD%\dist\LittleAgent"
:done
echo.
if not defined NOPAUSE pause
exit /b 0

rem ---------- Подпрограммы и ошибки ----------
:try_python
if defined PY exit /b 0
%~1 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0

:no_python
echo Python 3.11 или новее не найден.
echo Скачайте и установите Python 3.12 (64-разрядный): https://www.python.org/downloads/windows/
echo При установке отметьте "Add python.exe to PATH" и оставьте включённым "tcl/tk and IDLE".
echo После установки запустите build_exe.bat заново.
echo.
if not defined NOPAUSE pause
exit /b 1

:no_tk
echo В найденном Python нет tkinter, а без него программа не соберётся и не запустится.
echo Переустановите Python и оставьте включённым пункт "tcl/tk and IDLE",
echo затем запустите build_exe.bat заново.
echo.
if not defined NOPAUSE pause
exit /b 1

:fail_venv
echo Не удалось создать виртуальное окружение. Закройте программы, которые могут держать папку .venv, и повторите.
echo.
if not defined NOPAUSE pause
exit /b 1

:fail_pip
echo Не удалось установить зависимости. Проверьте подключение к интернету и повторите.
echo.
if not defined NOPAUSE pause
exit /b 1

:stop_for_key
echo.
echo Сборка остановлена. Запустите make_keys.bat, затем build_exe.bat.
echo.
if not defined NOPAUSE pause
exit /b 2

:fail_build
echo.
echo Сборка не удалась. Текст ошибки выше. Частые причины:
echo   - антивирус заблокировал PyInstaller или удалил файл: добавьте папку проекта в исключения и повторите;
echo   - не скачался встроенный Python (нужен доступ к GitHub): запустите build_exe.bat /nopy
echo     или задайте адрес архива: set PY_RUNTIME_URL=...
echo   - самопроверка собранной программы не пройдена: пришлите текст ошибки разработчику.
echo.
if not defined NOPAUSE pause
exit /b 1

:fail_nofile
echo Сборка завершилась без ошибок, но файл dist\LittleAgent\LittleAgent.exe не найден.
echo.
if not defined NOPAUSE pause
exit /b 1
