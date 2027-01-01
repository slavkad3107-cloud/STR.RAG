"""Подготовка общего окружения Windows с возвратом прежнего при ошибке установки."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pmoos.core.filelock import file_lock
from pmoos.paths import check_directory, data_root
from scripts.check_install import python_error, release_errors


def _saved_path(root: Path, label: str) -> Path:
    directory = root / "_runtime_history"
    check_directory(directory)
    directory.mkdir(exist_ok=True)
    return directory / f"{label}_{datetime.now():%Y%m%d_%H%M%S_%f}"


_IMPORTS = "import yaml, docx, fitz, openpyxl, torch, qdrant_client, sentence_transformers, rank_bm25"


def _environment_ok(venv: Path) -> bool:
    python = venv / "Scripts" / "python.exe"
    try:
        for args in (["scripts/check_install.py"], ["-m", "pip", "check"],
                     ["-c", _IMPORTS]):
            if subprocess.run([str(python), "-B", *args], cwd=ROOT, timeout=180, capture_output=True).returncode:
                return False
        return True
    except (OSError, subprocess.TimeoutExpired):
        return False


def _run_worker(reuse: bool, offline: bool, *, wheels: Path | None, packages_only: bool) -> int:
    env = dict(os.environ, STRRAG_REUSE=str(int(reuse)), STRRAG_OFFLINE_INSTALL=str(int(offline)),
               STRRAG_WHEELHOUSE=str(wheels or ""), STRRAG_PACKAGES_ONLY=str(int(packages_only)))
    if offline:
        # Не унаследовать сетевые индексы/зеркала и пользовательские параметры pip.
        env = {k: v for k, v in env.items() if not k.startswith("PIP_")}
        env.update(PIP_CONFIG_FILE=os.devnull, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
                   HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    return subprocess.run(["cmd.exe", "/d", "/c", "install.bat", "--worker"], env=env, cwd=ROOT).returncode


def update(root: Path, *, offline: bool = False, wheels: Path | None = None, packages_only: bool = False) -> int:
    current = root / "venv"
    check_directory(current)
    previous = None
    if current.exists():
        if not (current / "pyvenv.cfg").is_file():
            raise RuntimeError(f"В {current} нет pyvenv.cfg. Проверьте содержимое папки перед установкой.")
        if _environment_ok(current):
            print("Зависимости проверены. Установка пакетов не требуется.", flush=True)
            return _run_worker(True, offline, wheels=None, packages_only=packages_only)
    if offline:
        if wheels is None:
            wheels = next((p for p in (root / "wheelhouse", ROOT / "wheelhouse") if p.is_dir()), None)
        if wheels is None or not wheels.is_dir() or not any(wheels.glob("*.whl")):
            raise RuntimeError("В автономном режиме нужны проверенное окружение или папка wheelhouse "
                               "с библиотеками для этой версии Python. Укажите её через --wheelhouse ПАПКА.")
        wheels = wheels.resolve()
        if wheels.is_relative_to(current.resolve()):
            raise RuntimeError("Храните wheelhouse отдельно от заменяемой папки venv.")
    if current.exists():
        previous = _saved_path(root, "previous")
        current.rename(previous)
        print(f"Прежнее окружение сохранено в {previous}", flush=True)
    ok = False
    try:
        result = _run_worker(False, offline, wheels=wheels, packages_only=packages_only)
        ok = result == 0
        return result
    finally:
        if not ok:
            # Не оставить обрыв создания (ещё нет pyvenv.cfg), блокирующий все следующие попытки.
            if current.exists() and (previous is not None or not (current / "pyvenv.cfg").is_file()):
                current.rename(_saved_path(root, "incomplete"))
            if previous is not None:
                previous.rename(current)
                print("Установка прервана. Прежнее окружение восстановлено.", flush=True)


def _check_previous(previous: Path) -> None:
    """Старый выпуск может требовать другие версии. Проверяем запуск и основные модули."""
    scripts = previous / "Scripts"
    check_directory(scripts)
    python = scripts / "python.exe"
    failure = ("Откат отменён. В предыдущем окружении не запускается Python или не загружаются "
               "основные библиотеки. Текущее окружение сохранено. "
               "Для восстановления откройте install.bat в папке нужного выпуска.")
    if not python.is_file() or python.is_symlink() or (previous / "pyvenv.cfg").is_symlink():
        raise RuntimeError(failure)
    try:
        # Наличие файла не гарантирует импорт подмодулей и двоичных зависимостей.
        # Не сравниваем версии со списком нового выпуска и не загружаем модели.
        check = f"import sys; {_IMPORTS}; sys.exit(int(sys.prefix == sys.base_prefix))"
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
        probe = subprocess.run([str(python), "-I", "-B", "-c", check], env=env, cwd=ROOT,
                               timeout=180, capture_output=True)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(failure) from exc
    if probe.returncode:
        raise RuntimeError(failure)


def rollback(root: Path) -> None:
    """Возвращает только библиотеки. Данные, модели и ключи остаются на месте."""
    history = root / "_runtime_history"
    check_directory(history)
    previous = max(history.glob("previous_*"), default=None)
    if previous is None or not (previous / "pyvenv.cfg").is_file():
        raise RuntimeError("Предыдущее окружение не найдено.")
    current = root / "venv"
    check_directory(previous)
    check_directory(current)
    _check_previous(previous)
    saved = None
    if current.exists():
        if not (current / "pyvenv.cfg").is_file():
            raise RuntimeError(f"Каталог {current} не похож на окружение Python.")
        saved = _saved_path(root, "replaced")
        current.rename(saved)
    try:
        previous.rename(current)
    except OSError:
        if saved is not None:
            saved.rename(current)
        raise
    print("Прежние библиотеки восстановлены. Запустите прежнюю папку выпуска.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--rollback", action="store_true", help="восстановить предыдущее окружение")
    mode.add_argument("--offline", action="store_true", help="установить из wheelhouse или проверить готовое без сети")
    parser.add_argument("--wheelhouse", type=Path, help="папка с локальными пакетами .whl для --offline")
    parser.add_argument("--packages-only", action="store_true", help="только библиотеки, без загрузки и запуска моделей")
    args = parser.parse_args(argv)
    if args.wheelhouse is not None and not args.offline:
        parser.error("--wheelhouse применяется вместе с --offline")
    if args.rollback and args.packages_only:
        parser.error("--packages-only не применяется с --rollback")
    try:
        errors = release_errors(ROOT)
        if python_error() or errors:
            raise RuntimeError(python_error() or "\n".join(errors[:10]))
        root = data_root()
        with file_lock(root / "install.lock", timeout=1, what="окружение STR.RAG"):
            if args.rollback:
                rollback(root)
                return 0
            return update(root, offline=args.offline, wheels=args.wheelhouse, packages_only=args.packages_only)
    except (OSError, ValueError, RuntimeError) as e:
        print(f"Установка не завершена. Закройте STR.RAG и повторите. Ошибка: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
