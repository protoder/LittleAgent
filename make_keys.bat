@echo off
chcp 866 >nul
setlocal EnableExtensions
cd /d "%~dp0"
title LittleAgent - ключ подписи обновлений

rem Создаёт ключ подписи обновлений и вписывает публичный ключ в launcher\pubkey.py. Нужно один раз ДО сборки (build_exe.bat).
rem Закрытый ключ: update_signing_key.txt рядом с этим файлом. Храните его в секрете и не теряйте:
rem без него нельзя выпустить обновление, которое примут уже установленные программы.

echo.
echo ================================================
echo   Ключ подписи обновлений LittleAgent
echo ================================================
echo.

set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if defined PY goto :have_python
for %%C in ("py -3.13" "py -3.12" "py -3.11" "py -3" "python" "python3") do call :try_python "%%~C"
if not defined PY goto :no_python
:have_python

if not exist "update_signing_key.txt" goto :make
echo Файл update_signing_key.txt уже есть.
echo Если создать НОВЫЙ ключ, программы, собранные со старым публичным ключом,
echo перестанут принимать ваши обновления. Старый ключ будет сохранён как update_signing_key.backup.txt.
echo.
choice /c YN /m "Создать новый ключ вместо существующего"
if errorlevel 2 goto :only_set
copy /y "update_signing_key.txt" "update_signing_key.backup.txt" >nul
if errorlevel 1 goto :fail_backup

:make
%PY% tools\make_update.py keygen
if errorlevel 1 goto :fail

:only_set
%PY% tools\set_pubkey.py
if errorlevel 1 goto :fail
echo.
echo Готово. Теперь запустите build_exe.bat - ключ попадёт в лаунчер.
echo Не публикуйте и не отправляйте update_signing_key.txt (он указан в .gitignore).
echo.
pause
exit /b 0

:try_python
if defined PY exit /b 0
%~1 -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=%~1"
exit /b 0

:no_python
echo Python 3.11 или новее не найден. Установите его (https://www.python.org/downloads/windows/) и запустите файл заново.
echo.
pause
exit /b 1

:fail_backup
echo Не удалось сохранить копию старого ключа. Ключ не изменён.
echo.
pause
exit /b 1

:fail
echo.
echo Не удалось создать или записать ключ. Текст ошибки выше.
echo.
pause
exit /b 1
