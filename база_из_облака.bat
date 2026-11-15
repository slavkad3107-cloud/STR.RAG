@echo off
chcp 65001 >nul
set "PYTHONUTF8=1"
REM ============================================================
REM  STR.RAG: zagruzka bazy iz OneDrive (pered rabotoy).
REM  Tonkaya obertka nad pmoos.core.transfer.sync_in - vsya zaschita
REM  (manifest: nedokachannaya OneDrive-kopiya NE stavitsya; strahovochnaya
REM  kopiya + avtootkat; zamok bazy) realizovana TAM, kak v knopke Modulya 2.
REM  ETO ZAMENYAET lokalnuyu bazu oblachnoy - podtverdite nizhe.
REM ============================================================
cd /d "%~dp0"
set "PY=%PMOOS_DATA_DIR%\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\.pmoos-rag\venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
echo VNIMANIE: lokalnaya baza budet ZAMENENA oblachnoy kopiey.
echo Prilozhenie dolzhno byt ZAKRYTO.
echo.
REM D-13: the program shows what will come and which objects/changes will be lost, then asks Y/N
"%PY%" -m pmoos.core.transfer in
echo.
pause
