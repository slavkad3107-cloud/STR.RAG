"""Проверка локального окружения без сети, установки пакетов или открытия проекта."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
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


STAMP = "RELEASE.json"
MANIFEST = "MANIFEST.sha256"
_NAME = re.compile(r"STR\.RAG-v(\d+\.\d+\.\d+)", re.I)
_PROGRAM = ("pmoos", "scripts", "app", "modules", "tests", "data")
_REQUIRED = {"requirements.txt", "app/gui/server.py", "app/gui/index.html",
             "pmoos/__init__.py", "scripts/check_install.py", "scripts/install_runtime.py",
             "pmoos/output/source_outline.py", "СТРОЙРАГ.bat", "install.bat"}


def _program_files(root: Path):
    # Не заходим в профиль, окружение или папку других выпусков.
    for folder in (root, *(root / d for d in _PROGRAM)):
        if not folder.is_dir():
            continue
        paths = folder.iterdir() if folder == root else folder.rglob("*")
        for p in paths:
            if "__pycache__" in p.parts or not p.is_file():
                continue
            if (p.suffix.lower() in {".py", ".pyw", ".pyd", ".html", ".js", ".css", ".bat", ".cmd"}
                    or (folder.name == "data" and p.suffix.lower() in {".yaml", ".yml"})
                    or p.name.lower().startswith(("requirements", "readme", "manifest.", "manifest-", "release.", "release-"))):
                yield p.relative_to(root).as_posix()


def conflict_errors(root: Path) -> list[str]:
    # Обычный дефис в имени файла допустим. Отдельно проверяем копии OneDrive
    # с произвольным именем ПК рядом с одноимённым исходным модулем.
    errors = []
    for rel in _program_files(root):
        p = root / rel
        stem = p.stem
        if (re.search(r"-(?:desktop|laptop)-[a-z0-9-]+$| \(\d+\)$|conflicted copy", stem, re.I)
                or (p.suffix.lower() in {".py", ".html"} and "-" in stem
                    and p.with_name(stem.partition("-")[0] + p.suffix).is_file())):
            errors.append(f"Возможная конфликтная копия OneDrive: {rel}")
    return errors


def receipt(version: str, manifest: bytes) -> bytes:
    """Привязка описи к выпуску, в том числе после переименования его папки."""
    return (json.dumps({"version": version, "files": len(manifest.splitlines()),
                        "sha256": hashlib.sha256(manifest).hexdigest()}, sort_keys=True) + "\n").encode()


def _verify(root: Path) -> list[str]:
    manifest = root / MANIFEST
    stamp = root / STAMP
    named = _NAME.fullmatch(root.name)
    if not manifest.is_file() and not stamp.is_file():
        if not named and not re.match(r"str\.rag-v\d+\.", root.name, re.I) and root.parent.name.lower() != "releases":
            return conflict_errors(root)  # исходники без реквизитов выпуска
    if not manifest.is_file() or not stamp.is_file():
        return ["Выпуск неполный. Нужны оба файла MANIFEST.sha256 и RELEASE.json."]
    raw = manifest.read_bytes()
    checked = set()
    base = root.resolve()
    errors = []
    for line in raw.decode("utf-8").splitlines():
        digest, sep, rel = line.partition("  ")
        if (not sep or not rel or not re.fullmatch("[0-9a-f]{64}", digest)
                or any(c in rel for c in "\\:\0") or Path(rel).anchor
                or any(part in {"", ".", ".."} or part.endswith((" ", ".")) for part in rel.split("/"))
                or rel.casefold() in checked or rel in {STAMP, MANIFEST}):
            return ["Повреждён список файлов MANIFEST.sha256 или повторяется путь."]
        path = root / rel
        checked.add(rel.casefold())
        if (not path.resolve().is_relative_to(base) or path.is_symlink() or not path.is_file()
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            errors.append(f"нет файла или изменилось содержимое: {rel}")
    if not {x.casefold() for x in _REQUIRED} <= checked:
        errors.append("Неполный список файлов MANIFEST.sha256.")
    version = re.search(r'(?m)^__version__\s*=\s*["\'](\d+\.\d+\.\d+)["\']\s*$',
                        (root / "pmoos/__init__.py").read_text("utf-8"))
    if not version or stamp.read_bytes() != receipt(version[1], raw):
        errors.append("Версия программы или список файлов не совпадает с RELEASE.json.")
    if root.name.lower().startswith("str.rag-v") and (not named or not version or named[1] != version[1]):
        errors.append("Имя папки выпуска не совпадает с версией программы.")
    errors.extend(conflict_errors(root))
    for rel in _program_files(root):
        if rel not in {STAMP, MANIFEST} and rel.casefold() not in checked:
            errors.append(f"Файл из другой сборки вне описи: {rel}")
    return errors


def release_errors(root: Path) -> list[str]:
    """Доступность и целостность проверяются до инициализации профиля."""
    try:
        return _verify(root)
    except (OSError, ValueError, RuntimeError) as exc:
        return [f"Не удалось прочитать выпуск. Проверьте доступ к папке с файлами программы. {exc}"]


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
