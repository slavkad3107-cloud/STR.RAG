"""Наблюдения по ДЭС. Хранятся с проектом отдельно от решений и источников ответа."""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..paths import check_directory, data_root, project_paths
from . import source_page

_FOLDER = "diesel_checks"
_METHOD = "diesel-1"
_MAX = 128 * 1024
_LIMIT = 20
_BAD_ENTRY = (OSError, ValueError, KeyError, TypeError, RecursionError, AttributeError, OverflowError)
STALE = "Изменилась карточка, ведомость или сверка тома. Откройте расход ДЭС заново."


def _encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def _digest(obj):
    return hashlib.sha256(_encode(obj)).hexdigest()


def _number(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Укажите номер замечания.")
    return value


def _prefix(number):
    return _digest(_number(number))[:16] + "-"


def _filename(entry):
    return _prefix(entry["number"]) + _digest([entry["basis"], entry["note"]])[:32] + ".json"


def note_text(value):
    if (not isinstance(value, str) or len(value) > 1000 or
            any(not ch.isprintable() and ch not in "\t\r\n\xa0\u202f\u2009" for ch in value)):
        raise ValueError("Заметка должна содержать до 1000 знаков без управляющих символов.")
    return value.strip()


def basis(project, data, answer, result):
    """Переносимая привязка. Служебные даты, путь профиля и PNG не влияют."""
    from .docx_writer import _answers_key
    from .issue_package import _check_requirements, _remark_files
    from ..pipeline.remark_review import _file_id

    paths = project_paths(project)
    files = _remark_files(paths)
    if not files or not data.get("remarks_file"):
        raise ValueError("Для записи привяжите ведомость на вкладке «Ответы» через сверку замечаний. "
                         "Просмотр доступен и без привязки.")
    _check_requirements(paths, data, for_decision=True)
    sheet = _file_id(files[0])
    if data["remarks_file"] != sheet:
        raise ValueError(STALE)
    report = {k: result[k] for k in ("file", "sha256", "number", "volume", "pages", "sources",
                                      "title", "calc", "rows", "notes")}
    report["sheets"] = [{"role": h["role"], "page": h["page"]} for h in result["hits"]]
    report["stamp"] = result["hits"][2]["lines"]
    return dict(method=_METHOD, card=_answers_key([answer])[1], form=sheet,
                remark=answer["remark"], report=report)


def token(revision, current):
    # Редакция окна привязана к проекту и конкретным файлам, в историю не входит.
    return _digest([revision, current])


def input_stamp(project, current, *, check_bytes=False):
    """Проверяется и появление файла в загрузках с приоритетом над _orig."""
    from .issue_package import _remark_files

    paths = project_paths(project)
    name = current["report"]["file"]
    files = _remark_files(paths)
    if not files or files[0].name != current["form"]["name"]:
        raise ValueError(STALE)
    root = paths["root"]
    pdfs = ("tmp_uploads/" + name, "corr_sources/_orig/" + name)
    stamps = tuple(source_page._inspect(root, rel) for rel in (
        *pdfs, "remarks/" + files[0].name, "answers.json", "versions.json", "index_state.json"))
    if not check_bytes:
        return stamps
    for rel, stamp in zip(pdfs, stamps):
        if stamp is not None:
            source_page.check_size(stamp[2])
            if hashlib.sha256(source_page._read(root, rel, stamp)).hexdigest() != current["report"]["sha256"]:
                raise ValueError(STALE)
            return stamps
    raise ValueError(STALE)


def verify_pdf(project, current):
    """Между разбором PDF и блокировкой могли сменить активный файл, оставив то же имя."""
    r = current["report"]
    name = r["file"]
    before = source_page._index_entry(project, name, registered=True)
    root, _, digest = before
    if digest != r["sha256"]:
        raise ValueError(STALE)
    for folder in ("tmp_uploads", "corr_sources/_orig"):
        rel = folder + "/" + name
        stamp = source_page._inspect(root, rel)
        if stamp is None:
            continue
        source_page.check_size(stamp[2])
        if (hashlib.sha256(source_page._read(root, rel, stamp)).hexdigest() != digest
                or source_page._index_entry(project, name, registered=True) != before):
            raise ValueError(STALE)
        return
    raise ValueError(STALE)


def _change(old, current):
    if not current:
        return "Архивная запись. Текущие документы не сверены."
    changes = []
    if old["method"] != current["method"]:
        changes.append("метод проверки")
    if old["remark"] != current["remark"]:
        changes.append("текст замечания")
    elif old["card"] != current["card"]:
        changes.append("карточка ответа")
    if old["form"] != current["form"]:
        changes.append("ведомость")
    left, right = old["report"], current["report"]
    if any(left[k] != right[k] for k in ("file", "sha256", "title", "volume")):
        changes.append("том")
    elif left != right:
        changes.append("результат сверки")
    if changes:
        return "Отличия от открытой сверки — " + ", ".join(changes) + "."
    if old != current:
        return "Другая редакция сверки."
    return ""


def _read(folder, name):
    stamp = source_page._inspect(folder, name)
    if not stamp or not 0 < stamp[2] <= _MAX:
        raise ValueError("Недоступная запись")
    blob = source_page._read(folder, name, stamp)
    entry = json.loads(blob.decode("utf-8"), object_pairs_hook=source_page._unique)
    checksum = entry.pop("checksum")
    if _digest(entry) != checksum or _filename(entry) != name:
        raise ValueError("Нарушена целостность записи")
    r = entry["basis"]["report"]
    if (entry["number"] != r["number"] or not isinstance(r["rows"], list)
            or not isinstance(r["sheets"], list) or not isinstance(r["notes"], list)
            or not isinstance(r["stamp"], list) or not isinstance(r["calc"], dict)
            or not isinstance(r["title"], dict) or not isinstance(entry["basis"]["form"], dict)
            or len(r["sheets"]) != 5 or not r["rows"]
            or not all(isinstance(v, dict) for v in r["rows"] + r["sheets"])
            or note_text(entry["note"]) != entry["note"]):
        raise ValueError("Неполная запись")
    if datetime.fromisoformat(entry["time"]).tzinfo is None:
        raise ValueError("Неполная дата")
    return entry


def history(project, number=None, *, current=None, offset=0, focus_note=None):
    """Даже при удалённом PDF запись можно прочитать, но не подтвердить по индексу."""
    prefix = "" if number is None else _prefix(number)
    if type(offset) is not int or offset < 0:
        raise ValueError("Откройте историю заново.")
    folder = project_paths(project)["root"] / _FOLDER
    check_directory(folder)
    names, errors = [], 0
    if folder.exists():
        for path in folder.iterdir():
            if path.name.startswith(prefix) and path.suffix == ".json":
                try:
                    # После распаковки архива или переноса mtime не отражает порядок записей.
                    item = _read(folder, path.name)
                    names.append((datetime.fromisoformat(item["time"]), path.name))
                except _BAD_ENTRY:
                    errors += 1
    names.sort(reverse=True)
    if focus_note is not None and current is not None:
        # При повторе давней заметки показываем страницу с её первой записью.
        selected = _filename(dict(number=number, basis=current, note=focus_note))
        for i, (_, name) in enumerate(names):
            if name == selected:
                offset = (i // _LIMIT) * _LIMIT
                break
    result = []
    for _, name in names[offset:offset+_LIMIT]:
        try:
            e = _read(folder, name)
            if number is not None and e["number"] != number:
                raise ValueError("Другой номер замечания")
            change = _change(e["basis"], current)
            result.append(dict(e, current=not change, reason=change))
        except _BAD_ENTRY:
            errors += 1
    warning = f"Повреждено или недоступно записей — {errors}." if errors else ""
    return dict(history=result, total=len(names), offset=offset, more=len(names) > offset+_LIMIT,
                warning=warning, limit=_LIMIT)


def save(project, current, note, *, before_publish):
    """Вызов под блокировкой записи. Тот же протокол с той же заметкой сохраняется один раз."""
    from .. import __version__

    entry = dict(project=project, number=current["report"]["number"], basis=current,
                 time=datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                 version=__version__, note=note_text(note))
    folder = project_paths(project)["root"] / _FOLDER
    check_directory(folder)
    folder.mkdir(exist_ok=True)
    check_directory(folder)
    name = _filename(entry)
    raw = _encode(dict(entry, checksum=_digest(entry)))
    if len(raw) > _MAX:
        raise ValueError("Сверка слишком велика для записи. Сохраните копию исходных материалов.")
    # Временный файл вне проекта не попадёт в ZIP. Публикуем только целый файл без замены.
    with NamedTemporaryFile(dir=data_root(), prefix="diesel-", delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            handle.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        check_directory(folder)
        before_publish()
        try:
            if os.name == "nt":
                temp.rename(folder / name)
            else:
                os.link(temp, folder / name)
        except FileExistsError:
            try:
                old = _read(folder, name)
                if old["basis"] == current and old["note"] == entry["note"]:
                    return False
            except _BAD_ENTRY:
                pass
            raise ValueError("Прежняя запись повреждена или недоступна. Она не заменена.") from None
    finally:
        temp.unlink(missing_ok=True)
    return True
