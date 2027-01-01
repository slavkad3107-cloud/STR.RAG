@echo off
setlocal DisableDelayedExpansion
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
set "PIP_DEFAULT_TIMEOUT=120"
if "%~1"=="--worker" goto WORKER
echo STR.RAG - установка и проверка
echo Перед обновлением закройте запущенную программу.
for %%F in (scripts\install_runtime.py scripts\check_install.py pmoos\paths.py pmoos\core\filelock.py) do if not exist "%%F" goto INCOMPLETE
rem Ищем установленный Python в PATH. Пропускаем пустые псевдонимы Microsoft Store.
for /f "delims=" %%P in ('%SystemRoot%\System32\where.exe "$PATH:python.exe" 2^>nul') do (
    if not "%%~zP"=="0" (
        "%%~fP" -I -B scripts\check_install.py --python >nul 2>nul
        if errorlevel 0 if not errorlevel 1 (
            set "STRRAG_INSTALL_PYTHON=%%~fP"
            goto FOUND
        )
    )
)
goto NOPY

:FOUND
echo Подходящий Python: "%STRRAG_INSTALL_PYTHON%"
"%STRRAG_INSTALL_PYTHON%" -B scripts\install_runtime.py %*
set "RESULT=%ERRORLEVEL%"
if not "%RESULT%"=="0" echo Установка не завершена. Проверьте сообщения выше.
pause
exit /b %RESULT%

:INCOMPLETE
echo Файлы установки СтройРАГ не найдены. Полностью распакуйте ZIP в новую папку.
echo Откройте install.bat из этой папки. Прежнюю папку и данные сохраните.
pause
exit /b 1

:NOPY
echo Не удалось запустить совместимый Python из PATH.
echo Установите 64-разрядный Python 3.10-3.12 с python.org и отметьте Add Python to PATH.
echo После установки заново откройте install.bat из папки СтройРАГ.
pause
exit /b 1

:WORKER
if not defined STRRAG_REUSE exit /b 1
set "PMOOS_DATA=%PMOOS_DATA_DIR%"
if "%PMOOS_DATA%"=="" set "PMOOS_DATA=%USERPROFILE%\.pmoos-rag"
set "VENV=%PMOOS_DATA%\venv"
set "PIP_CACHE_DIR=%PMOOS_DATA%\pip-cache"
set "VPY=%VENV%\Scripts\python.exe"
echo [1/5] Окружение STR.RAG в "%VENV%"
if "%STRRAG_REUSE%"=="1" goto MODELS
if not defined STRRAG_INSTALL_PYTHON set "STRRAG_INSTALL_PYTHON=python"
"%STRRAG_INSTALL_PYTHON%" -m venv "%VENV%"
if errorlevel 1 goto VENVFAIL
if not exist "%VPY%" goto VENVFAIL
"%VPY%" -c "import sys" >nul
if errorlevel 1 goto VENVFAIL
if "%STRRAG_OFFLINE_INSTALL%"=="1" goto LOCALPACKAGES
echo [2/5] Установка PyTorch
"%VPY%" -m pip install torch==2.6.0 --index-url https://download.pytorch.org/whl/cpu --timeout 180 --retries 3
if not errorlevel 1 goto TORCHOK
"%VPY%" -m pip install torch==2.6.0 --timeout 180 --retries 3
if errorlevel 1 goto PACKAGEFAIL
:TORCHOK
echo [3/5] Установка библиотек
"%VPY%" -m pip install --prefer-binary --timeout 60 --retries 2 -r requirements.txt
if not errorlevel 1 goto DEPSOK
echo Повтор с зеркала PyPI
"%VPY%" -m pip install --index-url https://pypi.tuna.tsinghua.edu.cn/simple --prefer-binary --timeout 120 --retries 3 -r requirements.txt
if errorlevel 1 goto PACKAGEFAIL
goto DEPSOK
:LOCALPACKAGES
if not defined STRRAG_WHEELHOUSE goto PACKAGEFAIL
echo [2-3/5] Установка только из локальных файлов "%STRRAG_WHEELHOUSE%"
"%VPY%" -m pip --disable-pip-version-check install --no-index --no-cache-dir --no-compile --only-binary=:all: --find-links "%STRRAG_WHEELHOUSE%" torch==2.6.0 -r requirements.txt
if errorlevel 1 goto LOCALFAIL
:DEPSOK
echo [4/5] Проверка состава, версий и совместимости библиотек
"%VPY%" -c "import torch, qdrant_client, fitz, docx, yaml, sentence_transformers, rank_bm25, openpyxl"
if errorlevel 1 goto DEPSFAIL
"%VPY%" -m pip check
if errorlevel 1 goto DEPSFAIL
"%VPY%" -B scripts\check_install.py
if errorlevel 1 goto DEPSFAIL
:MODELS
if "%STRRAG_PACKAGES_ONLY%"=="1" goto PACKAGESOK
echo [5/5] Проверка локальных моделей поиска и языков распознавания
"%VPY%" -B setup_models.py --with-ocr --skip-download
if not errorlevel 1 goto MODELSOK
if "%STRRAG_OFFLINE_INSTALL%"=="1" goto MODELFAIL
echo Для подготовки моделей потребуется интернет и несколько гигабайт на диске.
"%VPY%" -B setup_models.py --with-ocr
if errorlevel 1 goto MODELFAIL
goto MODELSOK
:LOCALFAIL
echo Установка из локальной папки не завершена. Проверьте комплект пакетов и версию Python.
exit /b 1

:PACKAGESOK
echo Библиотеки установлены и проверены. Модели не проверялись.
exit /b 0

:MODELSOK
if "%STRRAG_OFFLINE_INSTALL%"=="1" exit /b 0
if not exist "%PMOOS_DATA%\.env" if exist .env copy .env "%PMOOS_DATA%\.env" >nul
if not exist "%PMOOS_DATA%\.env" copy .env.example "%PMOOS_DATA%\.env" >nul
if not exist "%PMOOS_DATA%\.env" goto PACKAGEFAIL
set "REQHASH="
for /f "tokens=1" %%h in ('""%VPY%" -B scripts\check_install.py --hash"') do set "REQHASH=%%h"
if not defined REQHASH goto PACKAGEFAIL
if defined REQHASH >"%VENV%\requirements.sha256" echo %REQHASH%
if errorlevel 1 goto PACKAGEFAIL
chcp 866 >nul
echo ��⠭���� �����襭� - ��⮢�. ����� �ணࠬ��: ��������.bat
chcp 65001 >nul
exit /b 0

:VENVFAIL
chcp 866 >nul
echo [������] ���㦥��� Python �ணࠬ�� �� ᮧ������ ��� �� ����᪠����.
echo �஢���� ��⠭���� 64-ࠧ�來��� Python 3.10-3.12 � ᢮������ ����.
chcp 65001 >nul
exit /b 1
:PACKAGEFAIL
:DEPSFAIL
chcp 866 >nul
echo [������] ��⠭���� �� �����襭�. �஢���� ���� �� ��᪥, ��� � ᮮ�饭�� ���.
echo ������ ����� install.bat. ���� ��ꥪ⮢ �� ��������.
chcp 65001 >nul
exit /b 1
:MODELFAIL
chcp 866 >nul
echo [������] �஢�ઠ ������� ��� �몮� �� �ன����. ���������� � �� � ������ install.bat.
chcp 65001 >nul
exit /b 1
