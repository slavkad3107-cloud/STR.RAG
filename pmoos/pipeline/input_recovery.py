"""Несохранённые поля редактора. Не являются ответами и не входят в экспорт объекта."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from ..core.filelock import file_lock
from ..ingest.remark_files import current_file
from ..paths import check_directory, data_root, is_link_like, project_paths
from .remark_review import _file_id

TEXT = {"answer", "correction", "attachments", "missing_data", "edit_location", "edit_was", "edit_shall", "calc_task"}
PER_VOLUME = {"edit_location", "edit_was", "edit_shall"}
LIMIT = 2 * 1024 * 1024
CONFLICT = "Копия ввода изменилась в другом окне. Обновите список."
STALE = "Изменилась редакция ответа, источников или ведомости. Доступен только просмотр."
DAMAGED = "Копия ввода повреждена или недоступна."


def _encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _digest(data):
    return hashlib.sha256(_encode(data)).hexdigest()


def generation(root):
    """Метка именно этой загрузки базы. Выгрузка и перезапуск её не меняют."""
    folder = root / "_answer_input"
    check_directory(folder)
    path = folder / "generation"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "0" * 16
    if not stat.S_ISREG(info.st_mode) or is_link_like(info) or info.st_nlink != 1 or info.st_size > 64:
        raise ValueError(DAMAGED)
    key = path.read_text("ascii")
    if not re.fullmatch("[0-9a-f]{16}", key):
        raise ValueError(DAMAGED)
    return key


def new_generation(root, key=None):
    """Отвязать ввод от замещаемой базы до зеркалирования, даже если операция оборвётся."""
    folder = root / "_answer_input"
    check_directory(folder)
    folder.mkdir(exist_ok=True)
    _write_bytes(folder / "generation", (key or os.urandom(8).hex()).encode("ascii"))


def has_input(root):
    prefix = generation(root)
    return any((root / "_answer_input").glob(prefix + "*/*.json"))


def scope(project):
    root = project_paths(project)["root"]
    info = root.stat()
    if not info.st_ino:
        raise ValueError("Не удалось отличить экземпляр проекта. Сохраните правку кнопкой.")
    born = getattr(info, "st_birthtime_ns", info.st_ctime_ns if os.name == "nt" else None)
    return generation(data_root()) + _digest([project, str(root), info.st_dev, info.st_ino, born])[:48]


def _folder(key):
    root = data_root() / "_answer_input"
    check_directory(root)
    check_directory(root / key)
    return root / key


def _text(x):
    return isinstance(x, str) and "\0" not in x


def _check(item):
    if (not isinstance(item, dict) or set(item) != {"number", "revision", "sheet", "remark", "fields"}
            or not all(_text(item[k]) and item[k].strip() for k in ("number", "revision", "sheet", "remark"))
            or not all(re.fullmatch("[0-9a-f]{64}", item[k]) for k in ("revision", "sheet"))):
        raise ValueError("Проверьте номер и редакцию черновика.")
    fields = item["fields"]
    if not isinstance(fields, dict) or not fields or set(fields) - TEXT - {"volume_edits"}:
        raise ValueError("Разрешены только изменённые текстовые поля.")
    for key, text in fields.items():
        if key == "volume_edits":
            if not isinstance(text, dict) or not text:
                raise ValueError("Нет полей по томам.")
            for token, row in text.items():
                if (not _text(token) or not token.strip() or not isinstance(row, dict) or not row
                        or set(row) - PER_VOLUME or not all(map(_text, row.values()))):
                    raise ValueError("Проверьте текст правок по томам.")
        elif not _text(text):
            raise ValueError("Проверьте текст правки.")


def _path(folder, key):
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        raise ValueError("Неверный номер копии ввода.")
    return folder / (key + ".json")


def _read(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or is_link_like(info) or info.st_nlink != 1 or info.st_size > LIMIT:
        raise ValueError(DAMAGED)
    obj = json.loads(path.read_bytes())
    if (not isinstance(obj, dict) or obj.get("scope") != path.parent.name
            or obj.get("key") != path.stem or not _text(obj.get("date"))
            or obj.get("etag") != _digest({k: v for k, v in obj.items() if k != "etag"})):
        raise ValueError(DAMAGED)
    _check(obj.get("item"))
    return obj


def _sheet(project, data):
    actual = _file_id(current_file(project_paths(project)["remarks_dir"]))
    expected = data.get("remarks_file")
    return _digest([expected, actual]), bool(not expected or expected == actual)


def overview(project, data):
    key = scope(project)
    folder = _folder(key)
    items = []
    bad = 0
    for p in (folder.glob("*.json") if folder.is_dir() else ()):
        try:
            record = _read(_path(folder, p.stem))
            items.append(dict(key=p.stem, etag=record["etag"], date=record["date"],
                              number=record["item"]["number"]))
        except (OSError, ValueError, RecursionError):
            bad += 1
    items.sort(key=lambda i: i["date"], reverse=True)
    sheet, _ = _sheet(project, data)
    return dict(scope=key, items=items, damaged=bad, sheet=sheet)


def verify_editor(project, data, body):
    sheet, ok = _sheet(project, data)
    if (not body.get("revision") or not ok or body.get("scope") != scope(project)
            or body.get("sheet") != sheet):
        raise ValueError("Изменился объект или ведомость. Скопируйте ввод и откройте сверку заново.")


def _write_bytes(path, raw):
    if len(raw) > LIMIT:
        raise ValueError("Текст превышает 2 МБ. Сохраните правку отдельно.")
    temp = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False, suffix=".tmp") as f:
            temp = Path(f.name)
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def handle(body, current):
    """Под замком ответов. current возвращает действующую карточку с редакцией."""
    project = body["project"]
    context = scope(project)
    if body.get("scope") != context:
        raise ValueError("Другой экземпляр проекта. Откройте «Ответы» заново.")
    folder = _folder(context)
    path = _path(folder, body.get("key"))
    action = body.get("action")
    if action not in ("save", "view", "restore", "discard"):
        raise ValueError("Выберите действие с копией ввода.")
    if action == "save":
        _check(body.get("item"))
        folder.mkdir(parents=True, exist_ok=True)
        _folder(context)
    if not folder.is_dir():
        raise ValueError(CONFLICT)
    with file_lock(folder / "input.lock", timeout=2, what="несохранённый ввод"):
        try:
            old = _read(path)
        except FileNotFoundError:
            old = None
        if scope(project) != context:
            raise ValueError(CONFLICT)
        if action == "save":
            item = body["item"]
            if old and item == old["item"]:
                return dict(key=path.stem, etag=old["etag"], date=old["date"])
            if ((old["etag"] if old else "") != body.get("etag", "") or
                    old and any(old["item"][k] != item[k] for k in ("number", "revision", "remark", "sheet"))):
                raise ValueError(CONFLICT)
            # Даже после замены карточки текст не пропадает. Возврат требует свежей проверки.
            obj = dict(scope=context, key=path.stem, item=item,
                       date=datetime.now().astimezone().isoformat(timespec="microseconds"))
            obj["etag"] = _digest(obj)
            _write_bytes(path, _encode(obj))
            return dict(key=path.stem, etag=obj["etag"], date=obj["date"])
        if not old or old["etag"] != body.get("etag"):
            raise ValueError(CONFLICT)
        if action == "discard":
            path.unlink()
            return dict(discarded=True)
        item = old["item"]
        valid = False
        note = STALE
        try:
            data, answer, revision = current(project, item["number"])
            from ..output.issue_package import _check_requirements
            sheet, ok = _sheet(project, data)
            unchanged = (ok and sheet == item["sheet"] and revision == item["revision"]
                         and item["remark"] == answer.get("remark")
                         and set(item["fields"].get("volume_edits", {})) <= set(answer.get("volume_edits") or {}))
            if unchanged:
                note = ("Не удалось сверить карточки с ведомостью. Сравните текст вручную. "
                        "Автоматическая подстановка недоступна.")
                if not data.get("remarks_file") and current_file(project_paths(project)["remarks_dir"]):
                    note = ("У старого списка нет привязки к файлу замечаний. Сверьте номер и вопрос "
                            "с оригиналом. До сверки доступно только копирование текста.")
                _check_requirements(project_paths(project), data, for_decision=True)
                valid = True
        except (ValueError, KeyError, OSError):
            pass
        from ..answer_fields import has_failure_note, request_view
        if has_failure_note(item["fields"].get("answer")):
            # В старой аварийной копии мог оказаться весь ответ службы.
            # Оригинал на диске не меняем. Разрешаем только ручную сверку.
            fields = dict(item["fields"])
            fields["answer"] = request_view({"answer": fields["answer"]}).get("recovery_note", "")
            item = dict(item, fields=fields)
            valid = False
            note = ("Старая памятка ИИ скрыта. Сверьте сохранившийся текст вручную. "
                    "Исходная копия ввода осталась на диске.")
        if action == "restore" and (not valid or body.get("revision") != item["revision"]
                                    or body.get("number") != item["number"]):
            raise ValueError(STALE)
        return dict(item=item, current=valid, note="" if valid else note)
