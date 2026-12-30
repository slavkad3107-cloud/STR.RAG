"""Повторный поиск по адресной дозагрузке или выбору замечаний. Варианты хранятся отдельно."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from copy import deepcopy
from datetime import datetime

from ..paths import project_paths, check_directory, is_link_like
from ..output.docx_writer import _atomic_save, _file_key
from . import block1_answers as B
from .supplement_index import verified_files

STALE = "Карточка, документы или предложение изменились. Обновите список и сверьте их ещё раз."


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def revision(answer, files):
    return _digest([answer, sorted(files)])


def _folder(project):
    folder = project_paths(project)["root"] / "Повторный поиск"
    check_directory(folder)
    return folder


def _path(project, job):
    if not isinstance(job, str) or not re.fullmatch(r"[a-f0-9]{32}", job):
        raise ValueError("Неизвестный повторный запрос.")
    path = _folder(project) / (job + ".json")
    if path.is_symlink() or (path.exists() and is_link_like(path.lstat())):
        raise ValueError("Файл повторного запроса недоступен.")
    return path


def _save(project, job):
    path = _path(project, job["id"])
    path.parent.mkdir(exist_ok=True)
    raw = json.dumps(job, ensure_ascii=False, indent=1, allow_nan=False)
    _atomic_save(path, lambda p: p.write_text(raw, "utf-8"))


def _read(project, key):
    try:
        job = json.loads(_path(project, key).read_text("utf-8-sig"))
        if (job["id"] == key and job["project"] == project and isinstance(job["items"], dict)
                and isinstance(job["at"], str) and all(isinstance(v, dict) for v in job["items"].values())):
            return job
    except (OSError, KeyError, TypeError, ValueError) as exc:
        raise ValueError("Не удалось прочитать предложение. Проверьте копию проекта.") from exc
    raise ValueError("Проверьте принадлежность файла повторного поиска объекту.")


def _context(project, data):
    root = project_paths(project)["root"]
    evidence = {}
    for name in ("index_state.json", "content_sigs.json", "versions.json", "pk_scheme.json"):
        path = root / name
        if path.is_file():
            evidence[name] = _file_key(path)
    source = data.get("remarks_file")
    if source and isinstance(source, dict) and source.get("sha256"):
        name = source.get("name")
        folder = project_paths(project)["remarks_dir"]
        if not isinstance(name, str) or not name or (folder / name).name != name:
            raise ValueError("Проверьте имя файла замечаний.")
        path = folder / name
        if not path.is_file() or path.is_symlink() or is_link_like(path.lstat()) or _file_key(path) != source["sha256"]:
            raise ValueError("Файл замечаний изменился или недоступен. Сверьте его с текущими ответами.")
    return _digest([evidence, source, data.get("reset_at"), data.get("object_type")])


def _answer(data, number):
    try:
        row = B.answer_by_number(data, number)
    except KeyError as exc:
        raise ValueError(f"Замечание №{number} отсутствует.") from exc
    if not str(row.get("remark") or "").strip():
        raise ValueError(f"Замечание №{number} не содержит текста.")
    return row


def _content_stamp(row):
    """Результаты служебной проверки не являются новой правкой специалиста."""
    keys = (*B.REVERIFY_KEEP_KEYS, "number", "remark", "target_volumes", "reask_from",
            "destination_choice", "destination_history", "review_volumes", "source_target_files",
            "reask_previous", "edited_at", "restored_from")
    values = {key: row.get(key) for key in keys}
    checks = {"was_verified", "edit_was_unverified", "was_score", "edit_was_candidates", "edit_was_src"}
    if isinstance(values["volume_edits"], dict):
        values["volume_edits"] = {
            volume: {k: v for k, v in edit.items() if k not in checks} if isinstance(edit, dict) else edit
            for volume, edit in values["volume_edits"].items()
        }
    return _digest(values)


def start(project, body, object_type):
    from ..projects import require_no_leftover
    from .supplement_index import inventory
    require_no_leftover(project)
    nums, revisions = body.get("numbers"), body.get("revisions")
    if (not isinstance(nums, list) or not nums or not all(isinstance(n, str) and n.strip() for n in nums)
            or len(set(nums)) != len(nums) or not isinstance(revisions, dict)):
        raise ValueError("Обновите список и выберите замечания для повторного поиска.")
    if B.answers_running(project):
        raise ValueError("Сейчас уже идёт поиск ответов.")
    if body.get("mode") not in (None, "project") or ("selection" in body and not body.get("mode")):
        raise ValueError(STALE)
    chosen = body.get("mode") == "project"
    if chosen:
        from . import project_search
        data = B.load_answers(project) or {}
        if project_search.selection(project, data) != body.get("selection"):
            raise ValueError(STALE)
    else:
        # Прежний режим создаёт схему по титулам до привязки запроса.
        from .volumes import use_project
        use_project(project)
    data = B.load_answers(project) or {}
    files = inventory(project)
    job = dict(project=project, id=uuid.uuid4().hex, at=datetime.now().astimezone().isoformat(),
               items={}, context=_context(project, data), object_type=object_type)
    if chosen:
        job["selection"] = body["selection"]
    for n in nums:
        current = _answer(data, n)
        if revision(current, files.get(n, [])) != revisions.get(n):
            raise ValueError(STALE)
        docs = verified_files(project, n, allow_empty=True) if chosen else verified_files(project, n)
        if not docs and not chosen:
            raise ValueError(f"Нет проиндексированных документов для №{n}.")
        job["items"][n] = dict(before=current, docs=docs, state="pending")
    if chosen:
        project_search.Corpus(project, data, job["selection"])
    _save(project, job)
    try:
        task = {"task_revision": body["task_revision"]} if "task_revision" in body else {}
        pid = B.start_answers_background(project, object_type=object_type, reask=job["id"], **task)
        if not pid:
            raise RuntimeError("Поиск не запущен. Проверьте состояние на вкладке «Ответы».")
    except Exception:
        for item in job["items"].values():
            item.update(state="failed", message="Не удалось запустить повторный поиск. Текущий ответ сохранён.")
        _save(project, job)
        raise
    return dict(ok=True, marked=len(nums), job=job["id"], pid=pid)


def _check(project, job, number, item, data, *, restoring=False, corpus=None):
    current = _answer(data, number)
    if restoring:
        # Возвращаем именно сохранённую ручную редакцию как непроверенный черновик.
        # Изменившийся индекс не должен отрезать доступ к собственному тексту.
        if (current.get("reask_from") != job["id"] or current.get("status") != "draft"
                or current.get("reask_previous") != _digest(item["before"])
                or item["before"] not in data.get("superseded_answers", [])):
            raise ValueError(STALE)
        return current
    if _context(project, data) != job["context"] or current != item["before"]:
        raise ValueError(STALE)
    if "selection" in job:
        from . import project_search
        if corpus is None:
            project_search.Corpus(project, data, job["selection"])
        else:
            corpus.check(data)
        docs = verified_files(project, number, allow_empty=True)
    else:
        docs = verified_files(project, number)
    if docs != item["docs"]:
        raise ValueError(STALE)
    return current


def _validate(number, item, candidate):
    old = item["before"]
    if (str(candidate.get("number")) != number or
            str(candidate.get("remark", "")).split() != old["remark"].split()):
        raise ValueError("ИИ вернул ответ на другое замечание.")
    from ..answer_fields import answer_value
    from .volume_assignment import mismatch
    if (old.get("destination_choice") and candidate.get("target_volumes")
            and set(candidate["target_volumes"]) != set(old.get("target_volumes") or [])):
        raise ValueError("Повторный ответ подготовлен для других томов. Сохранён выбор специалиста.")
    if issue := mismatch(candidate):
        raise ValueError("Для повторного ответа нужно " + issue + ".")
    if candidate.get("needs_ai") or candidate.get("ai_error") or not answer_value({"answer": candidate.get("answer")}):
        raise ValueError("ИИ не подготовил ответ. Повторите запрос после проверки связи с моделью.")
    missing = set(item["docs"]) - set(candidate.get("supplement_files") or [])
    if missing:
        raise ValueError("В запрос не попали фрагменты документов " + ", ".join(sorted(missing)) +
                         ". Проверьте индекс и наличие текста.")

def run(project, key, *, engine=B, cfg=None):
    """Отдельный путь без слияния с answers.json, в том числе при остановке и ошибке."""
    from .volumes import use_project, temporary_pk_scheme
    from ..projects import require_no_leftover
    require_no_leftover(project)
    job = _read(project, key)
    if "selection" in job:
        with temporary_pk_scheme():
            return _generate(project, job, engine, cfg)
    use_project(project)
    return _generate(project, job, engine, cfg)


def _generate(project, job, engine, cfg):
    cfg = cfg or engine.load_config()
    obj = job["object_type"]
    codes = engine.source_section_codes(obj, cfg.get("target_section", "OOS") or "OOS")
    total = len(job["items"])
    if not total or any(item["state"] != "pending" for item in job["items"].values()):
        raise ValueError("Этот повторный поиск уже выполнялся.")
    complete = done = 0
    corpus = None
    place = "«Ответы» → «Поиск по выбранным»" if "selection" in job else "«Загрузка»"
    for number, item in job["items"].items():
        if engine._ans_stop_requested(project):
            engine._ans_progress(project, total, done, "Повторный поиск остановлен. Готовые варианты "
                                 f"сохранены в {place}. Текущие ответы не изменились.", "paused")
            return
        engine._ans_progress(project, total, done, f"Повторный поиск по замечанию №{number}…")
        try:
            data = engine.load_answers(project) or {}
            options = {}
            if "selection" in job:
                from . import project_search
                if corpus is None:
                    corpus = project_search.Corpus(project, data, job["selection"])
                    from . import volumes
                    volumes.pk_scheme(project, title_pages=corpus.titles)
                    volumes.use_project(project)

                def check_before_send():
                    _check(project, job, number, item, engine.load_answers(project) or {}, corpus=corpus)

                options = dict(checked_corpus=corpus, before_send=check_before_send)
            old = _check(project, job, number, item, data, corpus=corpus)
            remark = engine.Remark(number, old["remark"], old.get("category") or "", old.get("source_hint") or "")
            result = engine._answer_pack(project, cfg, obj, [remark], codes, None,
                                         required_supplements=set(item["docs"]), **options)
            if len(result) != 1:
                raise ValueError("Не получен однозначный ответ на замечание.")
            candidate = result[0]
            _validate(number, item, candidate)
            _check(project, job, number, item, engine.load_answers(project) or {}, corpus=corpus)
            item.update(state="ready", candidate=candidate)
            complete += 1
        except ValueError as exc:
            item.update(state="failed", message=str(exc)[:500])
        except Exception as exc:
            print(f"[block1] Повторный поиск №{number} прерван ({type(exc).__name__}).", flush=True)
            item.update(state="failed", message="Ошибка при повторном поиске. Проверьте индекс и подключение к ИИ.")
        _save(project, job)
        done += 1
    engine._ans_progress(project, total, done, f"Готово вариантов {complete} из {total}. Откройте {place} "
                         "для сравнения и выбора вручную.", "done" if complete == total else "partial")


def latest(project, data):
    """По одному последнему результату на карточку, в том числе после перезапуска."""
    folder = _folder(project)
    found, warnings = {}, []
    active = {str(a.get("number")): a for a in data.get("answers", [])}
    running = B.answers_running(project)
    for path in folder.glob("*.json"):
        try:
            job = _read(project, path.stem)
            for n, item in job["items"].items():
                if n not in active or job["at"] <= found.get(n, {}).get("at", ""):
                    continue
                a = active[n]
                if a.get("remark") != item["before"].get("remark"):
                    continue
                state = item["state"]
                message = item.get("message", "")
                if a.get("reask_from") == job["id"]:
                    state = "chosen"
                elif a.get("restored_from") == job["id"]:
                    state = "restored"
                elif a != item["before"]:
                    state = "stale"
                elif state == "pending" and not running:
                    state = "stopped"
                found[n] = dict(job=job["id"], at=job["at"], state=state, message=message)
        except (ValueError, KeyError, TypeError, AttributeError):
            warnings.append(f"Не удалось прочитать {path.name}. Проверьте резервную копию.")
    return found, warnings


def _summary(a):
    from ..answer_fields import answer_value
    from .source_context import current_issues
    from ..output.answers_table import mark_text
    from ..output.gaps import work_for_answer
    from .calc_tasks import history
    fields = ("edit_location", "edit_was", "edit_shall", "volume_edits", "correction", "sources",
              "missing_data", "attachments", "status", "context_gaps", "ai_model")
    return dict({k: a.get(k) for k in fields}, answer=answer_value(a),
                attachment_labels=[mark_text(str(x), a) for x in a.get("attachments") or []],
                work=work_for_answer(a), source_issues=current_issues(a),
                calc_manual="calc_task" in (a.get("expert_fields") or ()),
                calc_option=next((r["text"] for r in reversed(history(a)) if r["proposal"]), ""))


def _draft(item, restoring):
    """Одно и то же содержание для предварительного просмотра и сохранения."""
    from ..output.source_review import clear_approvals
    from .source_context import refresh
    old = item["before"]
    new = deepcopy(old if restoring else item["candidate"])
    clear_approvals(new)
    if restoring and old.get("edit_was") != new.get("edit_was"):
        # Для единственного адресата сохраняем текст, но снимаем признак проверки.
        volumes = set(old.get("target_volumes") or []) | set(old.get("volume_edits") or {})
        volumes.update(v for v in old.get("placements") or {} if not v.startswith("_"))
        if len(volumes) == 1:
            new["edit_was"] = old["edit_was"]
    for field in ("reask_from", "reask_stamp", "reask_previous", "restored_from"):
        new.pop(field, None)
    if not restoring:
        new.pop("user_answer", None)
        from ..answer_fields import answer_value
        from .volume_assignment import mismatch
        if mismatch(new) or new.get("needs_ai") or not answer_value(new):
            raise ValueError("Проверьте назначение томов и текст. Запросите новый вариант ответа.")
        new.pop("expert_fields", None)
        from .calc_tasks import keep_after_search
        keep_after_search(old, new)
        if old.get("destination_choice"):
            # Новый ответ модели не отменяет выбор специалиста. Его прежний
            # вариант доступен для восстановления через reask_previous.
            for key in ("destination_choice", "destination_history", "review_volumes",
                        "source_target_files", "target_volumes", "oos_volume"):
                new[key] = deepcopy(old.get(key))
            own = new.get("volume_edits") or {}
            targets = new["target_volumes"]
            new["volume_edits"] = {v: own.get(v) or {} for v in targets
                                   if v in own or len(targets) > 1}
            new["was_verified"] = False
            for part in new["volume_edits"].values():
                part["was_verified"] = False
    else:
        new["was_verified"] = False
        for edit in (new.get("volume_edits") or {}).values():
            if isinstance(edit, dict):
                edit["was_verified"] = False
    new.update(status="draft", flags_stale=True, needs_ai=bool(restoring and new.get("needs_ai")))
    refresh(new)
    return new


def review(project, body):
    """Чтение и выбор под замком ответов. Один атомарный переход на новый черновик."""
    job = _read(project, body.get("job"))
    number = str(body.get("number") or "")
    item = job["items"].get(number)
    if not item or item.get("state") != "ready":
        raise ValueError("Предложение не готово. Обновите список.")
    data = B.load_answers(project) or {}
    active = _answer(data, number)
    restoring = active.get("reask_from") == job["id"]
    candidate = item["candidate"]
    _validate(number, item, candidate)
    latest_job = latest(project, data)[0].get(number, {})
    if not restoring and latest_job.get("job") != job["id"]:
        raise ValueError(STALE)
    new = _draft(item, restoring)
    from .input_recovery import scope
    stamp = _digest([scope(project), job["id"], number, item, active])
    try:
        _check(project, job, number, item, data, restoring=restoring)
        if not restoring:
            from .volume_assignment import availability
            if issue := availability(project, [new], data.get("target")).get(number):
                raise ValueError("Сначала нужно " + issue + ".")
        if restoring and active.get("reask_stamp") != _content_stamp(active):
            raise ValueError(STALE)
        problem = ""
    except ValueError as exc:
        problem = str(exc)
    if body.get("action") == "inspect":
        return dict(number=number, remark=active["remark"], current=_summary(active), files=sorted(item["docs"]),
                    option=_summary(new), restore=restoring,
                    problem=problem, revision=stamp)
    if problem or stamp != body.get("revision") or body.get("action") != ("restore" if restoring else "choose"):
        raise ValueError(problem or STALE)
    if B.answers_running(project):
        raise ValueError("Дождитесь окончания поиска.")
    new["restored_from" if restoring else "reask_from"] = job["id"]
    new["edited_at"] = datetime.now().astimezone().isoformat()
    if not restoring:
        new["reask_previous"] = _digest(item["before"])
    elif (item["before"].get("reask_from") and
          item["before"].get("reask_stamp") == _content_stamp(item["before"])):
        # Возврат на один шаг не должен отрезать путь к первому ручному варианту.
        new["reask_from"] = item["before"]["reask_from"]
        new["reask_previous"] = item["before"]["reask_previous"]
    from ..answer_fields import request_text
    if B._edit_lines(request_text(active.get("missing_data"))) != B._edit_lines(request_text(new.get("missing_data"))):
        from .request_history import remember
        new["request_revision"] = remember(project, data, active)
    if new.get("reask_from"):
        new["reask_stamp"] = _content_stamp(new)
    data.setdefault("superseded_answers", []).append(deepcopy(active))
    active.clear()
    active.update(new)
    B._save(project, data)
    return dict(number=number, status="draft", restored=restoring)
