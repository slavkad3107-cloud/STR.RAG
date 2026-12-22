# -*- coding: utf-8 -*-
"""Генерация запускных .bat (CP866, CRLF) БЕЗ backslash-эскейпов в путях.

Урок v0.42.0: «\\venv» в строке, прошедшей через слой эскейпов, превратился в
0x0B (вертикальная табуляция) — .bat уехал в релиз битым, запуск всегда падал
в «Environment not found». Здесь пути собираются через chr(92), а результат
проверяется на управляющие символы; тесты-страховки это тоже стерегут.

v0.44.2: bat запускает сервер в СВЁРНУТОМ окне и САМ открывает браузер после
готовности порта — раньше «чёрное окно висело» (окно сервера оставалось, а
браузер не открывался) и `pause` на предупреждении о зависимостях блокировал
запуск ожиданием клавиши. Теперь без единого pause на нормальном пути.
"""
from pathlib import Path

BS = chr(92)


def _p(*parts: str) -> str:
    return BS.join(parts)


def build() -> str:
    venv_py_con = f'%PMOOS_DATA%{_p("", "venv", "Scripts", "python.exe")}'
    srv = _p("app", "gui", "server.py")
    lines = [
        "@echo off",
        "setlocal",
        "chcp 866 >nul",
        'cd /d "%~dp0"',
        'set "PYTHONIOENCODING=cp866:replace"',
        'set "PYTHONHOME="',
        'set "PYTHONPATH="',
        'set "PYTHONNOUSERSITE=1"',
        'set "PYTHONDONTWRITEBYTECODE=1"',
        'set "PMOOS_DATA=%PMOOS_DATA_DIR%"',
        f'if "%PMOOS_DATA%"=="" set "PMOOS_DATA=%USERPROFILE%{_p("", ".pmoos-rag")}"',
        f'set "PYC={venv_py_con}"',
        'if defined STRRAG_PYTHON set "PYC=%STRRAG_PYTHON%"',
        f'if exist "%PYC%" goto RUN',
        'if defined STRRAG_PYTHON goto BROKEN',
        f'set "PYC={_p(".venv", "Scripts", "python.exe")}"',
        f'if exist "%PYC%" goto RUN',
        # v0.63, D-11: по-русски, как соседняя ветка BROKEN (было «[ERROR] Environment not found. Run install.bat first.»)
        "echo [ОШИБКА] Окружение программы не найдено. Сначала запустите install.bat - он в этой же папке.",
        ":FAIL",
        "pause",
        "exit /b 1",
        ":RUN",
        # D-11: питон окружения должен запускаться (битый venv после удаления/обновления
        # Python раньше давал мгновенно закрывшееся окно сервера без единого слова)
        '"%PYC%" -c "import sys" >nul',
        "if errorlevel 1 goto BROKEN",
        f'"%PYC%" -B {_p("scripts", "check_install.py")} --launch',
        'if errorlevel 1 goto FAIL',
        'set "PYTHONIOENCODING=utf-8"',
        "rem -- server v OTDELNOM svyornutom okne; on SAM otkroet brauzer kogda",
        "rem -- budet gotov. Eto okno bat srazu zakryvaetsya.",
        f'start "STROY.RAG" /min "%PYC%" {srv}',
        "exit /b 0",
        ":BROKEN",
        "echo.",
        "echo [ОШИБКА] Python окружения программы не запускается:",
        'echo     "%PYC%"',
        "echo Обычно так бывает после удаления или обновления Python.",
        "echo Запустите install.bat. Прежнее окружение сохранится отдельно.",
        "goto FAIL",
        "",
    ]
    text = "\r\n".join(lines)
    bad = [b for b in text.encode("cp866") if b < 32 and b not in (10, 13)]
    if bad:
        raise SystemExit(f"control chars in bat: {bad!r}")
    return text


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    text = build()
    # ЕДИНСТВЕННЫЙ вход — СТРОЙРАГ.bat (run.bat был его копией и путал)
    for name in ("СТРОЙРАГ.bat",):
        (root / name).write_bytes(text.encode("cp866"))
        print(f"записан {name} ({len(text)} байт, control-символов нет)")
    stale = root / "run.bat"
    if stale.exists():
        stale.unlink()
        print("удалён устаревший run.bat")


if __name__ == "__main__":
    main()
