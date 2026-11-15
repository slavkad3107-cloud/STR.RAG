"""Приём файлов проекта: сохранение, распаковка zip, копирование из папки.

Общий слой для GUI-сервера и CLI (архитектура как в ЭКО.DOC: тяжёлая работа —
обычные Python-модули, интерфейс — тонкая обёртка).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from ..paths import project_paths

_BAD = re.compile(r'[<>:"|?*]')


def _flat(parts: list[str]) -> str:
    """Сплющить путь в имя «подпапка__файл.pdf» (одноимённые файлы из разных
    подпапок не затирают друг друга) и вычистить запрещённые символы Windows."""
    return _BAD.sub("_", "__".join(p for p in parts if p))


def save_bytes(project: str, name: str, data: bytes) -> list[str]:
    """Сохранить один файл (или распаковать zip). Возвращает список имён (Saved: у него
    .skipped — что НЕ добавлено и почему, .notes — что переведено в .docx; D-06)."""
    from .loaders import SUPPORTED_EXT
    up = project_paths(project)["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    name = Path(str(name).replace("\\", "/")).name
    if name.lower().endswith(".zip"):
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _unpack_zip(zf, up)
    out = Saved()
    ext = Path(name).suffix.lower()
    if ext in SUPPORTED_EXT:
        (up / _BAD.sub("_", name)).write_bytes(data)
        out.append(name)
    elif ext in CONVERTIBLE:
        _convert_in(up, _BAD.sub("_", name), lambda dst: dst.write_bytes(data), out)
    else:
        out.skipped.append((name, _skip_reason(ext)))
    return out


def unpack_zip_path(project: str, zip_path: str | Path) -> list[str]:
    """Распаковать zip С ДИСКА без чтения архива в память (ревью: скачанный по
    ссылке том >1 ГБ читался целиком в RAM дважды). Возвращает Saved (D-06)."""
    up = project_paths(project)["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    import zipfile
    with zipfile.ZipFile(str(zip_path)) as zf:
        return _unpack_zip(zf, up)


def list_folder(folder: str | Path) -> list[dict]:
    """Что лежит в папке (с подпапками): относительный путь, размер, поддерживается
    ли формат. Для выбора файлов ПЕРЕД копированием (07.09.2026: «попадают не
    выбранные файлы, если загружаешь из папки»)."""
    from .loaders import SUPPORTED_EXT
    src = Path(str(folder).strip().strip('"'))
    if not src.is_dir():
        raise FileNotFoundError(f"папка не найдена: {src}")
    out = []
    for f in sorted(src.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(src)
        if any(part.startswith(".") or part == "__MACOSX" for part in rel.parts):
            continue
        out.append({"rel": str(rel).replace("\\", "/"),
                    "kb": f.stat().st_size // 1024,
                    "sub": len(rel.parts) > 1,
                    "ok": f.suffix.lower() in SUPPORTED_EXT})
    return out


def copy_folder(project: str, folder: str | Path,
                files: list[str] | None = None) -> int:
    """Скопировать поддерживаемые файлы из папки (с подпапками) в проект.
    files — относительные пути (как в list_folder): копируются ТОЛЬКО они."""
    from .loaders import SUPPORTED_EXT
    src = Path(str(folder).strip().strip('"'))
    if not src.is_dir():
        raise FileNotFoundError(f"папка не найдена: {src}")
    up = project_paths(project)["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    wanted = None
    if files is not None:
        wanted = {str(x).replace("\\", "/").strip("/") for x in files if str(x).strip()}
    n = 0
    for f in sorted(src.rglob("*")):
        if not (f.is_file() and f.suffix.lower() in SUPPORTED_EXT):
            continue
        rel_parts = list(f.relative_to(src).parts)
        if wanted is not None and "/".join(rel_parts) not in wanted:
            continue
        try:
            shutil.copy2(f, up / _flat(rel_parts))
            n += 1
        except OSError:
            continue
    return n


def list_uploads(project: str) -> list[dict]:
    up = project_paths(project)["uploads"]
    if not up.exists():
        return []
    return [{"name": p.name, "kb": p.stat().st_size // 1024}
            for p in sorted(up.iterdir()) if p.is_file()]


# ───────────── D-06 (v0.62): пропущенные файлы не теряются молча ─────────────
# Форматы, которые pmoos.ingest.convert.to_docx переводит в .docx (LibreOffice или Word 2010+) —
# как исходные тома во ВЫГРУЗКЕ. Таблицы .xls/.ods convert не переводит — просим пересохранить.
CONVERTIBLE = {".doc", ".rtf", ".odt", ".docm", ".dot", ".dotx"}
_RESAVE = {".xls": ".xlsx", ".xlsb": ".xlsx", ".ods": ".xlsx", ".wps": ".docx", ".wpd": ".docx"}
MAX_ZIP_ENTRY = 1_500_000_000


class Saved(list):
    """Список сохранённых имён (как раньше) + skipped — [(имя, причина)] того, что НЕ добавлено,
    notes — что переведено в .docx."""

    def __init__(self, *a):
        super().__init__(*a)
        self.skipped: list[tuple[str, str]] = []
        self.notes: list[str] = []


def _skip_reason(ext: str) -> str:
    if ext in _RESAVE:
        return f"формат {ext} программа не читает — сохраните файл как {_RESAVE[ext]} и загрузите снова"
    if ext in CONVERTIBLE:
        return f"формат {ext} — сохраните как .docx и загрузите снова"
    return f"формат «{ext or 'без расширения'}» не поддерживается (нужны pdf, docx, xlsx, txt, изображения)"


def _convert_in(up: Path, flat: str, write_src, out: Saved) -> None:
    """Исходник .doc/.rtf/.odt → временная папка → .docx в папку загрузок (D-06).
    Переведённый файл называется «<имя> (из doc).docx» — присланный рядом «<имя>.docx» не перезаписывается, а
    повторная загрузка того же .doc заменяет свой же перевод. Перевод — LibreOffice, не дольше CONVERT_TIMEOUT с
    (зависший снимается вместе со своими процессами); Word — только если его версия подходит (2010+, узнаётся один
    раз). Не удалось — в out.skipped понятная причина, подробности — в журнал сервера."""
    import tempfile
    from .convert import soffice_path, to_docx
    ext = Path(flat).suffix.lower()
    tmpd = Path(tempfile.mkdtemp(prefix="strrag_up_"))   # не в папке загрузок: индексатор обходит её целиком
    try:
        src = tmpd / flat
        write_src(src)
        res, why = None, ""
        if soffice_path():
            try:
                res = to_docx(src, tmpd / "docx", prefer=("soffice",), timeout=CONVERT_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                print(f"[upload] перевод {flat} через LibreOffice: {e}", flush=True)
                why = (f"LibreOffice не ответил за {CONVERT_TIMEOUT // 60} минуты — откройте файл в Word, сохраните "
                       f"как .docx и загрузите снова" if "не ответил за" in str(e) else
                       "LibreOffice не смог прочитать файл (возможно, он повреждён или защищён паролем) — откройте "
                       "его в Word, сохраните как .docx и загрузите снова")
        if res is None and not why.startswith("LibreOffice не ответил") and _word_ok():
            try:
                res = to_docx(src, tmpd / "docx", prefer=("word",), timeout=CONVERT_TIMEOUT)
            except Exception as e:  # noqa: BLE001
                print(f"[upload] перевод {flat} через Word: {e}", flush=True)
                why = "Word не смог перевести файл — откройте его в Word, сохраните как .docx и загрузите снова"
        if res is None:
            out.skipped.append((flat, why or (f"для перевода {ext} в .docx нужен LibreOffice (бесплатный) — "
                                              f"установите его или сохраните файл как .docx в Word и загрузите снова")))
            return
        dst = up / f"{Path(flat).stem} (из {ext.lstrip('.')}).docx"   # без точки: «X (из doc).docx» — ссылки целы
        shutil.copyfile(str(res["path"]), str(dst))
        out.append(dst.name)
        out.notes.append(f"{flat} → {dst.name} ({res.get('note') or res.get('method')})")
    except Exception as e:  # noqa: BLE001
        print(f"[upload] перевод {flat}: {e}", flush=True)
        out.skipped.append((flat, f"файл {ext} не удалось перевести в .docx — откройте его в Word, сохраните как "
                                  f".docx и загрузите снова"))
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


CONVERT_TIMEOUT = 120            # с на файл при загрузке (у томов — свой, 900 с: там PDF и OCR)
_WORD_OK: bool | None = None


def _word_ok() -> bool:
    """Word годится для перевода (2010+)? Узнаётся один раз за работу программы (запуск Word через COM — секунды)."""
    global _WORD_OK
    if _WORD_OK is None:
        try:
            from .convert import word_version
            _WORD_OK = word_version() >= 14
        except Exception:  # noqa: BLE001
            _WORD_OK = False
    return bool(_WORD_OK)


def _unpack_zip(zf, up: Path) -> Saved:
    """Общая распаковка (save_bytes / unpack_zip_path): поддерживаемое — как есть, .doc/.rtf/.odt —
    в .docx, остальное и слишком большое — в skipped с причиной (раньше выбрасывалось молча)."""
    from .loaders import SUPPORTED_EXT
    out = Saved()
    for zi in zf.infolist():
        if zi.is_dir():
            continue
        try:
            raw = zi.filename.encode("cp437").decode("cp866")
        except Exception:  # noqa: BLE001 — не-русский zip
            raw = zi.filename
        parts = raw.replace("\\", "/").strip("/").split("/")
        if "__MACOSX" in parts or parts[-1].startswith("._"):
            continue                                  # служебные файлы macOS — не документы
        flat = _flat(parts)
        if not flat:
            continue
        ext = Path(zi.filename).suffix.lower()
        if ext not in SUPPORTED_EXT and ext not in CONVERTIBLE:
            out.skipped.append((flat, _skip_reason(ext)))
            continue
        if zi.file_size > MAX_ZIP_ENTRY:              # защита от zip-бомбы
            out.skipped.append((flat, "файл больше 1,5 ГБ — загрузите его отдельно"))
            continue
        if ext in CONVERTIBLE:
            def _w(dst, _zi=zi):
                with zf.open(_zi) as src, open(dst, "wb") as f:
                    shutil.copyfileobj(src, f, 1 << 20)
            _convert_in(up, flat, _w, out)
            continue
        with zf.open(zi) as src, open(up / flat, "wb") as dst:
            shutil.copyfileobj(src, dst, 1 << 20)
        out.append(flat)
    return out


def adopt_file(project: str, path: str | Path) -> Saved:
    """Файл, уже лежащий в папке загрузок (скачан по ссылке): поддерживаемый — оставить,
    .doc/.rtf/.odt — перевести в .docx (исходник убрать), прочее — убрать и вернуть причину (D-06)."""
    from .loaders import SUPPORTED_EXT
    up = project_paths(project)["uploads"]
    p = Path(path)
    out = Saved()
    ext = p.suffix.lower()
    if ext in SUPPORTED_EXT:
        out.append(p.name)
        return out
    if ext in CONVERTIBLE:
        _convert_in(up, p.name, lambda dst: shutil.copyfile(str(p), str(dst)), out)
    else:
        out.skipped.append((p.name, _skip_reason(ext)))
    p.unlink(missing_ok=True)       # в папке загрузок не остаётся файла, который не попадёт в базу
    return out
