@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
set "PYTHONUTF8=1"
cd /d "%~dp0" || exit /b 1
set "PY=%STRRAG_PYTHON%"
if defined PY goto start
if defined PMOOS_DATA_DIR set "PY=%PMOOS_DATA_DIR%\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\.pmoos-rag\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
:start
echo Перед переносом закройте СтройРАГ.
if not "%~2"=="" goto invalid
if "%~1"=="" goto auto
"%PY%" -m pmoos.core.transfer out "%~1\."
set "rc=%ERRORLEVEL%"
goto done
:auto
"%PY%" -m pmoos.core.transfer out
set "rc=%ERRORLEVEL%"
goto done
:invalid
echo Укажите один путь в кавычках.
set "rc=1"
:done
if not defined STRRAG_NO_PAUSE pause
exit /b %rc%
