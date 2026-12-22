@echo off
setlocal
chcp 866 >nul
cd /d "%~dp0"
set "PYTHONIOENCODING=cp866:replace"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PMOOS_DATA=%PMOOS_DATA_DIR%"
if "%PMOOS_DATA%"=="" set "PMOOS_DATA=%USERPROFILE%\.pmoos-rag"
set "PYC=%PMOOS_DATA%\venv\Scripts\python.exe"
if defined STRRAG_PYTHON set "PYC=%STRRAG_PYTHON%"
if exist "%PYC%" goto RUN
if defined STRRAG_PYTHON goto BROKEN
set "PYC=.venv\Scripts\python.exe"
if exist "%PYC%" goto RUN
echo [ОШИБКА] Окружение программы не найдено. Сначала запустите install.bat - он в этой же папке.
:FAIL
pause
exit /b 1
:RUN
"%PYC%" -c "import sys" >nul
if errorlevel 1 goto BROKEN
"%PYC%" -B scripts\check_install.py --launch
if errorlevel 1 goto FAIL
set "PYTHONIOENCODING=utf-8"
rem -- server v OTDELNOM svyornutom okne; on SAM otkroet brauzer kogda
rem -- budet gotov. Eto okno bat srazu zakryvaetsya.
start "STROY.RAG" /min "%PYC%" app\gui\server.py
exit /b 0
:BROKEN
echo.
echo [ОШИБКА] Python окружения программы не запускается:
echo     "%PYC%"
echo Обычно так бывает после удаления или обновления Python.
echo Запустите install.bat. Прежнее окружение сохранится отдельно.
goto FAIL
