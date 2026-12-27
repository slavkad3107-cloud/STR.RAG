"""Предварительная сверка ведомости. Чтение до отдельного выбора специалиста."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ..config import load_config
from ..ingest.remark_files import current_file, save_version
from ..ingest.remarks import NeedsExtraction, load_remarks, unique_numbers
from ..paths import project_paths, valid_component

_STALE = ("С момента сверки изменился файл, объект или ответы. "
          "Откройте сверку заново. Поиск не запущен.")


def _digest(*items):
    raw = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _file_id(path):
    if path:
        return {"name": path.name, "sha256": _sha(path.read_bytes())}
    return None


def manual(a):
    return bool((a.get("user_answer") or "").strip() or a.get("expert_fields") or
                (a.get("status") == "draft" and any(a.get(k) for k in (
                    "source_history", "reask_from", "restored_from"))))


def reuse(a, text):
    """Одно правило для показа и запуска. Ручное пересматривают отдельно."""
    if not a or (a.get("remark") or "").split() != text.split():
        return False
    return bool(manual(a) or a.get("status") in ("accepted", "edited") or (
        a.get("status") != "rejected" and not a.get("needs_ai")
        and (a.get("answer") or "").strip()))


def _index(data):
    old = {}
    for a in data.get("answers", []):
        key = str(a.get("number") or "").strip()
        if not key or key in old or key != str(a["number"]):
            raise ValueError("Проверьте прежние номера замечаний. Возможны пропуски, "
                             "повторы или пробелы по краям номера.")
        old[key] = a
    return old


def differences(remarks, data):
    old = _index(data)
    rows = []

    def add(number, text, a, action):
        rows.append(dict(number=number, text=text, before=a.get("remark") or "",
                         answer=a.get("user_answer") or a.get("answer") or "",
                         status=a.get("status") or "", manual=manual(a), action=action))

    for r in remarks:
        a = old.pop(r.number, None)
        if not a:
            action = "new"
        elif reuse(a, r.text):
            action = "keep"
        elif (a.get("remark") or "").split() != r.text.split():
            action = "change"
        elif a.get("status") == "rejected" or a.get("source_history"):
            action = "replace"
        else:
            action = "retry"
        add(r.number, r.text, a or {}, action)
    for n, a in old.items():
        add(n, "", a, "remove")
    return rows


def _plan(remarks):
    return [(v.number, v.text) for v in remarks]


def launch_id(project, source, data, plan):
    return _digest(project, source, data, plan)


def check_source(project, source):
    if not source or _file_id(current_file(project_paths(project)["remarks_dir"])) != source:
        raise ValueError("Во время обработки изменилась ведомость. Проверьте файл и повторите сверку.")


def validate_launch(project, token, source, data, remarks):
    """Фоновый процесс заново прочитал исходник с диска."""
    if not token:
        return
    check_source(project, source)
    expected = launch_id(project, source, data, _plan(remarks))
    if token != expected:
        # Единственное исключение — явно выбранное извлечение из произвольного
        # текста в новом объекте. Модель ещё не вызывалась при сверке.
        if data.get("answers") or token != launch_id(project, source, data, None):
            raise ValueError(_STALE)


def review(project, name="", content=b"", *, selected="", stamp="", allow_archive=False,
           allow_extract=False):
    """Без stamp — только просмотр. Повторно проверяем те же байты и решения."""
    from . import block1_answers as b
    directory = project_paths(project)["remarks_dir"]
    current = current_file(directory, selected)
    previous = _file_id(current)
    incoming = bool(name)
    if incoming:
        if not valid_component(name) or name.startswith("~$") or not content:
            raise ValueError("Проверьте имя и содержимое файла замечаний.")
    else:
        if content or not current:
            raise ValueError("Сначала выберите файл замечаний.")
        name, content = current.name, current.read_bytes()
    source = {"name": name, "sha256": _sha(content)}
    if not incoming and source != previous:
        raise ValueError(_STALE)
    data = b.load_answers(project) or {}
    cfg = load_config()
    needs_ai = False
    with TemporaryDirectory() as temp:
        file = Path(temp) / name
        file.write_bytes(content)
        try:
            remarks = unique_numbers(load_remarks(file, cfg, allow_ai=False))
        except NeedsExtraction:
            if data.get("answers"):
                raise ValueError("Не удалось сверить номера с действующими ответами без ИИ. "
                                 "Подготовьте ведомость с графами «№» и «Замечание».") from None
            remarks = []
            needs_ai = True
    if not remarks and not needs_ai:
        raise ValueError("Не найдено ни одного замечания. Проверьте файл.")
    rows = differences(remarks, data)
    counts = dict(Counter(r["action"] for r in rows))
    risk = any(r["action"] in ("remove", "change", "replace") for r in rows)
    plan = None if needs_ai else _plan(remarks)
    digest = _digest(project, source, previous, data, plan, incoming)
    if not stamp:
        return dict(project=project, source=source, previous=previous, active=data.get("remarks_file"),
                    same=source == previous, stamp=digest, needs_ai=needs_ai, rows=rows,
                    counts=counts, total=len(remarks), archive=risk)
    if stamp != digest:
        raise ValueError(_STALE)
    if risk and not allow_archive:
        raise ValueError("Сначала проверьте, какие карточки перейдут в архив.")
    if needs_ai and not allow_extract:
        raise ValueError("Для разбора произвольного текста требуется отдельный выбор.")
    with b._ANSWERS_LOCK:
        if b.answers_running(project):
            raise ValueError("Уже идёт поиск ответов. Дождитесь окончания и повторите сверку.")
        if data != (b.load_answers(project) or {}) or previous != _file_id(current_file(directory)):
            raise ValueError(_STALE)
        active = current
        if source != previous:
            active = save_version(directory, name, content)
        actual = _file_id(current_file(directory, active))
        if not actual or actual["sha256"] != source["sha256"]:
            raise ValueError(_STALE)
        return dict(name=active.name, path=str(active), launch=launch_id(project, actual, data, plan))
