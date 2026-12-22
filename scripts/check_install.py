"""Проверка локального окружения без сети, установки пакетов или открытия проекта."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as metadata
import importlib.util
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TORCH = "torch==2.6.0"
IMPORT_NAMES = {
    "pymupdf": "fitz", "python-docx": "docx", "python-dotenv": "dotenv",
    "pyyaml": "yaml", "pillow": "PIL", "google-generativeai": "google",
}


def package_specs(path: Path) -> list[str]:
    lines = (line.split("#", 1)[0].strip() for line in path.read_text(encoding="utf-8-sig").splitlines())
    return [TORCH] + [line for line in lines if line]


def requirements_digest(path: Path) -> str:
    """Состав окружения не зависит от комментариев, порядка строк и выбора CRLF/LF."""
    return hashlib.sha256("\n".join(sorted(package_specs(path))).encode("utf-8")).hexdigest()


def python_error() -> str:
    if not (3, 10) <= sys.version_info[:2] <= (3, 12) or struct.calcsize("P") != 8:
        return "Требуется 64-разрядный Python 3.10–3.12. Сейчас используется " + sys.version.split()[0]
    return ""


def dependency_errors(path: Path) -> list[str]:
    try:
        from packaging.requirements import Requirement
    except ImportError:
        try:
            from pip._vendor.packaging.requirements import Requirement
        except ImportError:
            return ["не установлен модуль проверки версий packaging"]
    errors = []
    for spec in package_specs(path):
        req = Requirement(spec)
        try:
            value = metadata.version(req.name)
        except metadata.PackageNotFoundError:
            errors.append(f"{req.name} не установлен")
            continue
        if not req.specifier.contains(value, prereleases=True):
            errors.append(f"требуется {req}, установлено {value}")
            continue
        module = IMPORT_NAMES.get(req.name.lower(), req.name.replace("-", "_"))
        if importlib.util.find_spec(module) is None:
            errors.append(f"библиотека {req.name} повреждена, модуль {module} не найден")
    return errors


def release_errors(root: Path) -> list[str]:
    """В рабочих деревьях манифеста нет. Для собранного выпуска сверяем поставленные файлы."""
    manifest = root / "MANIFEST.sha256"
    if not manifest.exists():
        return []
    checked = set()
    errors = []
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, sep, rel = line.partition("  ")
        if not sep or not rel or len(digest) != 64 or ".." in Path(rel).parts or Path(rel).anchor:
            return ["повреждён список файлов MANIFEST.sha256"]
        path = root / rel
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            errors.append(f"нет файла или изменилось содержимое: {rel}")
        checked.add(rel)
    if not {"requirements.txt", "app/gui/server.py", "app/gui/index.html", "pmoos/__init__.py"} <= checked:
        errors.append("неполный список файлов MANIFEST.sha256")
    return errors


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--hash", action="store_true", help="отпечаток состава библиотек")
    mode.add_argument("--launch", action="store_true", help="проверить готовность перед запуском")
    mode.add_argument("--python", action="store_true", help="только версия Python")
    args = ap.parse_args(argv)
    path = ROOT / "requirements.txt"
    try:
        if args.hash:
            print(requirements_digest(path))
            return 0
        error = python_error()
        if error:
            print(error)
            return 1
        if args.python:
            return 0
        if args.launch:
            integrity = release_errors(ROOT)
            if integrity:
                print("Файлы выпуска не прошли проверку. Распакуйте выпуск заново в отдельную папку.")
                print("\n".join(integrity[:10]))
                return 1
        errors = dependency_errors(path)
        if errors:
            print("Окружение STR.RAG неполное или устарело. Запустите install.bat из этой папки.")
            print("\n".join("  " + e for e in errors))
            return 1
        return 0
    except (OSError, ValueError) as e:
        print(f"Не удалось проверить установку STR.RAG: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
