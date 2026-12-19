@echo off
chcp 866 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title LittleAgent - создание обновления

rem Делает архив обновления release\<версия>\LittleAgent.zip (внутри update.json с подписью и файлы программы).
rem Запускать ПОСЛЕ build_exe.bat. Нужен update_signing_key.txt (make_keys.bat) и version.py с поднятой версией.
rem Необязательный параметр: папка с собранной программой, по умолчанию dist\LittleAgent\app.

echo.
echo ================================================
echo   Создание обновления LittleAgent
echo ================================================
echo.

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if defined PY goto :have_python
for %%C in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do call :try_python "%%~C"
if not defined PY goto :no_python
:have_python

if exist "update_signing_key.txt" goto :key_ok
echo Не найден update_signing_key.txt. Сначала запустите make_keys.bat и пересоберите программу build_exe.bat.
goto :fail_quiet
:key_ok

%PY% -c "import sys; from launcher import pubkey; sys.exit(0 if pubkey.public_key() else 1)" >nul 2>nul
if not errorlevel 1 goto :pubkey_ok
echo В launcher\pubkey.py не вписан публичный ключ: уже установленные программы не примут обновление.
echo Запустите make_keys.bat, затем build_exe.bat, и только потом создавайте обновление.
goto :fail_quiet
:pubkey_ok

set "SRC=dist\LittleAgent\app"
if not "%~1"=="" set "SRC=%~1"
if exist "%SRC%\LittleAgent.exe" goto :src_ok
echo Не найдена собранная программа: %SRC%\LittleAgent.exe
echo Сначала запустите build_exe.bat.
goto :fail_quiet
:src_ok
for %%I in ("%SRC%") do set "SRCABS=%%~fI"

set "VER="
for /f "usebackq delims=" %%V in (`%PY% -c "import version; print(version.__version__)"`) do set "VER=%%V"
if not defined VER goto :fail
echo Версия в version.py: %VER%
echo Версия обновления должна совпадать с версией собранной программы и быть выше, чем у установленной.
set "ANS="
set /p "ANS=Версия обновления [Enter - %VER%]: "
if defined ANS set "VER=%ANS%"

echo.
echo Встроенный Python (папка python) обычно не меняется и сильно увеличивает архив.
choice /c NY /m "Включить встроенный Python в обновление"
set "WITHPY=0"
if errorlevel 2 set "WITHPY=1"

set "OUT=release\%VER%"
set "STAGE=release\stage"
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%"
if errorlevel 1 goto :fail
mkdir "%OUT%" 2>nul

echo.
echo Копирую файлы программы...
if "%WITHPY%"=="1" goto :copy_all
robocopy "%SRCABS%" "%STAGE%" /E /NFL /NDL /NJH /NJS /NP /XD "%SRCABS%\python"
goto :copy_done
:copy_all
robocopy "%SRCABS%" "%STAGE%" /E /NFL /NDL /NJH /NJS /NP
:copy_done
if errorlevel 8 goto :fail

echo Подписываю и упаковываю...
%PY% tools\make_update.py build "%STAGE%" --version "%VER%" --key update_signing_key.txt --out "%OUT%\update.json" --archive "%OUT%\LittleAgent.zip"
if errorlevel 1 goto :fail
rmdir /s /q "%STAGE%"

echo.
echo ================================================
echo Готово: %OUT%\LittleAgent.zip
echo ================================================
echo Выложите ЭТОТ ЖЕ файл в оба места, под одним именем LittleAgent.zip:
echo   1. сайт: https://myth.alexvr.ru/updates/LittleAgent.zip
echo   2. GitHub: новый релиз (не черновик) AlexeyVereshchagin/LittleAgent, вложение LittleAgent.zip
echo Файл update.json отдельно выкладывать не нужно - он уже внутри архива.
echo Выкладывайте на оба адреса сразу: если на сайте останется старая версия, программы возьмут её.
echo.
start "" explorer "%OUT%"
pause
exit /b 0

:try_python
if defined PY exit /b 0
%~1 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0

:no_python
echo Python 3.11 или новее не найден. Установите его (https://www.python.org/downloads/windows/) и запустите файл заново.
goto :fail_quiet

:fail
echo.
echo Не удалось создать обновление. Текст ошибки выше.
:fail_quiet
echo.
pause
exit /b 1
