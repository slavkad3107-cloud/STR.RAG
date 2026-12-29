"""Предыдущие запросы в той же ведомости. В строки ответов и журнал решений не входят."""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
import re

from ..answer_fields import request_text
from . import input_recovery
from .legacy_destination import effective

FIELD = "request_history"
LIMIT = 2 * 1024 * 1024  # на один вопрос, без вытеснения предыдущих редакций
DAMAGED = ("Не удалось проверить историю запроса. Скопируйте ввод отдельно "
           "и проверьте резервную копию ведомости.")


def _identity(project, data, a):
    try:
        scope = input_recovery.scope(project)
        sheet, ok = input_recovery._sheet(project, data)
    except (OSError, ValueError) as exc:
        raise ValueError("Не удалось проверить объект и ведомость для истории запроса. "
                         "Скопируйте ввод отдельно и проверьте доступность проекта.") from exc
    if not ok or data.get("project", project) != project:
        raise ValueError("Изменились объект или ведомость. Скопируйте ввод и проверьте редакцию замечаний.")
    # При первой регистрации ранее загруженного файла меняется служебное
    # поле, хотя проверенные имя и байты ведомости остались прежними.
    if data.get("remarks_file"):
        sheet = input_recovery._digest([None, data["remarks_file"]])
    details = set(a.get("volume_edits") or {})
    volumes = set(effective(a)) or details
    # При переносе копии базы или замене объекта требуется отдельная сверка.
    # Не подбираем редакции только по номеру, названию или совпадению текста.
    return input_recovery._digest([
        scope, sheet, data.get("review_copy_id"),
        str(a["number"]), a.get("remark"), a.get("oos_volume"),
        sorted(volumes), sorted(details - volumes),
    ])


def _encode(value):
    # Порядок в словарях старых запросов влияет на отображение строк.
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()


def _id(key, n, row):
    return hashlib.sha256(_encode([key, n, row["at"], row["present"], row["value"]])).hexdigest()


def _checked(data, key, answer):
    store = data.get(FIELD, {})
    if not isinstance(store, dict) or any(
            not isinstance(k, str) or not re.fullmatch(r"[a-f0-9]{64}", k)
            or not isinstance(v, list) or not v for k, v in store.items()):
        raise ValueError(DAMAGED)
    rows = store.get(key, [])
    # Корректный JSON мог потерять последний снимок при восстановлении из
    # неполной копии. Не выдавать предпоследнюю запись за последнюю.
    if "request_revision" in answer:
        ref = answer["request_revision"]
        if (not isinstance(ref, dict) or set(ref) != {"context", "last"}
                or not all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v)
                           for v in ref.values())):
            raise ValueError(DAMAGED)
        if (ref["context"] == key and
                (not rows or not isinstance(rows[-1], dict) or rows[-1].get("id") != ref["last"])):
            raise ValueError(DAMAGED)
    if len(_encode(rows)) > LIMIT:
        raise ValueError(DAMAGED)
    for i, row in enumerate(rows):
        if (not isinstance(row, dict) or set(row) != {"at", "id", "present", "value"}
                or not isinstance(row["at"], str) or type(row["present"]) is not bool
                or (not row["present"] and row["value"] is not None)
                or row["id"] != _id(key, i, row)):
            raise ValueError(DAMAGED)
    return rows


def remember(project, data, before):
    """Только в изменяемой копии данных под замком редактора, до её атомарной записи."""
    key = _identity(project, data, before)
    rows = _checked(data, key, before)
    row = dict(at=datetime.now().astimezone().isoformat(timespec="microseconds"),
               present="missing_data" in before, value=before.get("missing_data"))
    row["id"] = _id(key, len(rows), row)
    updated = [*rows, row]
    if len(_encode(updated)) > LIMIT:
        raise ValueError("История запроса превышает 2 МБ. Изменения не записаны. "
                         "Скопируйте ввод отдельно и сохраните резервную копию проекта.")
    data.setdefault(FIELD, {})[key] = updated
    # А → Б → А в пределах одной секунды тоже меняет редакцию карточки.
    return dict(context=key, last=row["id"])


def preview(project, data, a, selected=None):
    """Только чтение. В ответе один выбранный текст и перечень дат замены."""
    if not str(a.get("remark") or "").strip():
        raise ValueError("Для сравнения запросов нужен исходный текст замечания.")
    key = _identity(project, data, a)
    rows = _checked(data, key, a)
    choice = next((r for r in reversed(rows) if selected is None or selected == r["id"]), None)
    if selected is not None and not choice:
        raise ValueError("Выбранная запись недоступна. Откройте историю запроса заново.")
    items = [dict(id=r["id"], at=r["at"]) for r in reversed(rows)]
    result = dict(items=items, current=request_text(a.get("missing_data")))
    if choice:
        value = choice["value"]
        result["selected"] = dict(id=choice["id"], text=request_text(value),
                                  structured=isinstance(value, (list, dict)))
    return result
