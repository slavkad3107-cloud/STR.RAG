"""Состояние языковых файлов OCR. Проверка не запускает движки и ничего не устанавливает."""

from __future__ import annotations

from functools import lru_cache
import importlib.util
import os
from pathlib import Path
import re
import shutil
import stat
import sys


def _short_name(path: Path) -> str:
    import ctypes
    from ctypes import wintypes

    short = ctypes.WinDLL("kernel32", use_last_error=True).GetShortPathNameW
    short.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD)
    short.restype = wintypes.DWORD
    buf = ctypes.create_unicode_buffer(32768)
    size = short(str(path), buf, len(buf))
    return buf.value if 0 < size < len(buf) else ""


def embedded_path(folder: Path) -> Path:
    """PyMuPDF на Windows может не открыть данные по пути с кириллицей."""
    if sys.platform == "win32" and not str(folder).isascii():
        try:
            short = _short_name(folder)
            if short and short.isascii() and Path(short).is_absolute() and folder.samefile(short):
                return Path(short)
        except (OSError, ValueError, AttributeError):
            pass
    return folder


def _available(name: str) -> bool:
    if name in sys.modules:
        return sys.modules[name] is not None
    try:
        return importlib.util.find_spec(name) is not None
    except (OSError, ValueError, ImportError):
        return False


def _external() -> Path | None:
    if not (_available("pytesseract") and _available("PIL")):
        return None
    module = getattr(sys.modules.get("pytesseract"), "pytesseract", None)
    cmd = getattr(module, "tesseract_cmd", "tesseract")
    try:
        if str(cmd).startswith(("\\\\", "//")):
            return None
        paths = os.environ.get("PATH", os.defpath).split(os.pathsep)
        exe = shutil.which(cmd, path=os.pathsep.join(p for p in paths if not p.startswith(("\\\\", "//"))))
        return Path(exe) if exe else None
    except (OSError, TypeError, ValueError):
        return None


@lru_cache(maxsize=32)
def _digest(path: Path, signature: tuple) -> str:
    """Повторная выдача метаданных читает только свойства неизменившегося файла."""
    from setup_models import _file_hash

    return _file_hash(path)


def _language(folder: Path, lang: str) -> str:
    path = folder / (lang + ".traineddata")
    try:
        if str(folder).startswith(("\\\\", "//")):
            return "unknown"
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            return "missing"
        # Windows offline, recall-on-open или recall-on-data-access. Не будим облако.
        if getattr(info, "st_file_attributes", 0) & 0x441000:
            return "offline"
        if not info.st_size:
            return "empty"
        from setup_models import OCR_HASHES

        if lang not in OCR_HASHES or info.st_size > 32 * 1024 * 1024:
            return "custom"
        sig = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino, info.st_dev)
        return "verified" if _digest(path, sig) == OCR_HASHES[lang] else "custom"
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except (OSError, ValueError, ImportError):
        return "unknown"


def ocr_status(root: Path, cfg=None) -> dict:
    """Отражает выбор файлов в loaders._ocr_page, без пробного запуска распознавания."""
    cfg = cfg if cfg is not None else {}
    names = []

    def result(state, message):
        return {
            "ocr": state == "verified",
            "ocr_state": state,
            "ocr_message": message,
            "ocr_languages": names,
        }

    if not cfg.get("ocr.enabled", True):
        return result("disabled", "Распознавание сканов отключено для индексации")
    lang = cfg.get("ocr.lang", "rus+eng")
    if (
        not isinstance(lang, str)
        or len(lang) > 160
        or not re.fullmatch(r"[a-zA-Z0-9_]+(?:\+[a-zA-Z0-9_]+){0,15}", lang)
    ):
        return result("unknown", "Проверьте настройку языков OCR")
    names = list(dict.fromkeys(lang.split("+")))
    external = _external()
    folder = root / "models" / "tessdata"
    states = {name: _language(folder, name) for name in names}
    outside = external and "missing" in states.values()
    if outside:
        prefix = os.environ.get("TESSDATA_PREFIX")
        folder = Path(prefix) if prefix else external.parent / "tessdata"
        states = {name: _language(folder, name) for name in names}

    def group(*kinds):
        return ", ".join(name for name, state in states.items() if state in kinds)

    if unknown := group("offline", "unknown"):
        return result("unknown", "Проверьте доступность файлов OCR на этом компьютере — " + unknown)
    if empty := group("empty"):
        return result("empty", "Пустые файлы OCR. Восстановите языки " + empty)
    if missing := group("missing"):
        if outside:
            return result("unknown", "Tesseract найден. Проверьте языки OCR — " + missing)
        return result("missing", "Для распознавания сканов нужны языковые файлы OCR — " + missing)
    if not external:
        if not _available("fitz"):
            return result("engine", "Файлы OCR найдены. Проверьте установку PyMuPDF")
        if sys.platform == "win32" and not str(embedded_path(folder)).isascii():
            return result("path", "Файлы OCR найдены. Проверьте скан из-за кириллицы в пути")
    if custom := group("custom"):
        return result("custom", "Файлы OCR найдены. Проверьте на скане нестандартный набор " + custom)
    return result("verified", "Языковые файлы OCR проверены — " + ", ".join(names))
