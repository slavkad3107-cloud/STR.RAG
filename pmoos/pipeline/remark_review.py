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


def _same_upload(name, source, previous):
    """Версия, ранее сохранённая как «Файл (2)», остаётся текущей и при повторном выборе."""
    import re
    if source == previous:
        return True
    if not previous or source["sha256"] != previous["sha256"]:
        return False
    p = Path(name)
    return bool(re.fullmatch(re.escape(p.stem) + r" \(\d{1,5}\)" + re.escape(p.suffix),
                             previous["name"]))


def _recover_upload(project, data, path, source, identity):
    """Не трогаем чужую запись. Сохраняем неудавшуюся загрузку вне активного списка."""
    from tempfile import mkdtemp
    from . import block1_answers as b
    if ((b.load_answers(project) or {}) != data or current_file(path.parent) != path
            or not path.stat().st_ino or path.stat().st_ino != identity
            or _file_id(path) != source):
        return False
    location = Path(mkdtemp(prefix="Незавершённый импорт ", dir=path.parent))
    path.rename(location / path.name)
    return True


def manual(a):
    return bool((a.get("user_answer") or "").strip() or a.get("expert_fields") or
                (a.get("status") == "draft" and any(a.get(k) for k in (
                    "source_history", "reask_from", "restored_from"))))


def reuse(a, text):
    """Одно правило для показа и запуска. Ручное пересматривают отдельно."""
    if not a or (a.get("remark") or "").split() != text.split():
        return False
    from ..answer_fields import answer_value
    return bool(manual(a) or a.get("status") in ("accepted", "edited") or (
        a.get("status") != "rejected" and not a.get("needs_ai")
        and answer_value(a)))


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
    from ..answer_fields import answer_value
    old = _index(data)
    rows = []

    def add(number, text, a, action):
        rows.append(dict(number=number, text=text, before=a.get("remark") or "",
                         answer=answer_value(a),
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


def _drafts(project, data, rows, source, object_type):
    """Действующие карточки одного вопроса остаются как есть, включая отказы."""
    from datetime import datetime
    from .. import __version__
    from . import block1_answers as b
    old = _index(data)
    answers = []
    archived = list(data.get("superseded_answers") or [])
    created = []
    for row in rows:
        n = row["number"]
        action = row["action"]
        if action in ("remove", "change") and old[n] not in archived:
            archived.append(old[n])
        if action in ("new", "change"):
            created.append(n)
            answers.append(dict(number=n, remark=row["text"], answer="", status="draft",
                                manual_start=True, needs_ai=False, sources=[]))
        elif action != "remove":
            answers.append(old[n])
    out = dict(data, project=project, object_type=object_type, block=1,
               answers=answers, count=len(answers), remarks_count=len(answers),
               remarks_file=source, partial=False,
               manual_review={"at": datetime.now().astimezone().isoformat(),
                              "version": __version__, "created": created})
    out.pop("reset_at", None)
    if archived:
        out["superseded_answers"] = archived
    check_source(project, source)
    if b.answers_running(project) or data != (b.load_answers(project) or {}):
        raise ValueError(_STALE)
    b._save(project, out)
    return created


def review(project, name="", content=b"", *, selected="", stamp="", allow_archive=False,
           allow_extract=False, drafts=False, object_type=""):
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
    draft_stamp = _digest("drafts", digest, object_type) if remarks else ""
    same = _same_upload(name, source, previous)
    rebind = bool(rows and data.get("remarks_file") != (previous if same else source))
    if not stamp:
        return dict(project=project, source=source, previous=previous, active=data.get("remarks_file"),
                    same=same, stamp=digest, needs_ai=needs_ai, rows=rows,
                    counts=counts, total=len(remarks), archive=risk, draft_stamp=draft_stamp,
                    rebind=rebind)
    if stamp != (draft_stamp if drafts else digest):
        raise ValueError(_STALE)
    if drafts:
        from ..projects import require_no_leftover
        from ..index.indexer import is_running
        require_no_leftover(project)
        if is_running(project):
            raise ValueError("Дождитесь окончания индексации и повторите сверку.")
        if data.get("project") and data["project"] != project:
            raise ValueError("Ответы относятся к другому объекту. Проверьте проект.")
        risk = any(r["action"] in ("remove", "change") for r in rows)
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
        if not same:
            active = save_version(directory, name, content)
            identity = active.stat().st_ino
        actual = _file_id(current_file(directory, active))
        if not actual or actual["sha256"] != source["sha256"]:
            raise ValueError(_STALE)
        if drafts:
            if same and not rebind and all(r["action"] in ("keep", "retry", "replace")
                                             for r in rows) and list(_index(data)) == [r["number"] for r in rows]:
                return dict(name=active.name, path=str(active), created=[], total=len(remarks))
            try:
                created = _drafts(project, data, rows, actual, object_type)
            except Exception:
                if not same:
                    try:
                        recovered = _recover_upload(project, data, active, actual, identity)
                    except (OSError, ValueError):
                        recovered = False
                    if not recovered:
                        raise ValueError("Не удалось подтвердить запись карточек. Сверьте текущий файл "
                                         "замечаний и ответы перед продолжением.")
                raise
            return dict(name=active.name, path=str(active), created=created, total=len(remarks))
        return dict(name=active.name, path=str(active), launch=launch_id(project, actual, data, plan))
