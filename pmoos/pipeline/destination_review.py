"""Назначение томов специалистом. Основание, старые решения и текущий выбор в одной карточке."""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import datetime
import re

from .legacy_destination import effective
from .volnum import standalone_numbers, volume_numbers
from .volumes import volume_token

STALE = "Состав томов или карточка изменились. Откройте «Выбрать тома» заново."
_MISSING = "Для выбора томов нужен актуальный индекс целевого раздела. Проверьте раздел и индексацию."
_FIELDS = ("missing_basis_volumes", "volume_problem", "missing_volumes", "required_volumes", "oos_volume", "target_volumes", "review_volumes", "source_target_files", "destination_choice",
           "volume_edits", "edit_location", "edit_was", "edit_shall", "was_verified", "edit_was_src",
           "expert_fields", "status", "placements", "force_apply", "confirmed_requisites")


def _catalog(project, section):
    """Только однозначные действующие редакции. Файлы с ошибками не замещаем соседними."""
    from ..output import issue_sources as files
    from ..output.docx_writer import _named_sections
    from ..versioning.versions import inactive_files
    root = files._root(project)
    index = files._read_json(root / "index_state.json")
    if index.get("status") != "done" or index.get("error") or not isinstance(index.get("files"), dict):
        raise ValueError(_MISSING)
    excluded = files._editions(root, inactive_files(project), index["files"], project=project)
    items, names = defaultdict(list), []
    for path, info in sorted(index["files"].items()):
        if not isinstance(info, dict):
            raise ValueError(_MISSING)
        name = files._relative(path)
        base = name.rsplit("/", 1)[-1]
        if name.casefold() in excluded or base.casefold() in excluded or info.get("section") != section:
            continue
        token = volume_token(base)
        names.append(name)
        if not token:
            continue
        sha = files._sha(info.get("raw_sha"))
        chunks = info.get("chunks")
        numbers = set(volume_numbers(base.replace("_", " ")))
        codes = _named_sections(base.rsplit(".", 1)[0])
        reason = ""
        if (numbers and numbers != {token}) or (codes and codes != {section}):
            reason = "Название не подтверждает единственный том выбранного раздела. Сверьте титул и имя файла."
        elif not (info.get("status") == "done" and not info.get("error") and sha
                  and type(chunks) is int and chunks > 0):
            reason = "Индексация не завершена. Проверьте файл и его редакцию."
        for value in {token} | numbers:
            items[value].append((name, sha, reason))
    choices = []
    for token, candidates in items.items():
        name, sha, reason = candidates[0]
        if len(candidates) != 1:
            reason = "Несколько активных файлов. Сначала выберите одну редакцию в «Загрузке»."
        choices.append(dict(volume=token, file=" · ".join(row[0] for row in candidates),
                            sha=sha, eligible=not reason, reason=reason))
    return sorted(choices, key=lambda row: row["volume"]), names


def inspect(project, answer, section, revision):
    from ..output.manual_review import _digest
    items, _ = _catalog(project, section)
    if not items:
        raise ValueError(_MISSING)
    stamp = _digest([project, section, revision, items])
    from .volume_assignment import roles, mismatch, availability, display
    details = {}
    issues = availability(project, [answer], section, details=details)
    valid = [item["volume"] for item in items if item["eligible"]]
    direct = answer.get("required_volumes") or roles(answer.get("remark"), valid, section)[0]
    absent = [v for v in direct if v not in valid] if not answer.get("destination_choice") else []
    prior_missing = [v for v in effective(answer) if v not in valid and v not in absent]
    return dict(items=items, section=section, stamp=stamp, targets=effective(answer),
                missing=absent, prior_missing=prior_missing, conflict=mismatch(display(answer, issues, details)),
                review=answer.get("review_volumes") or [], prior=summary(answer))


def summary(answer):
    history = answer.get("destination_history") or []
    return [dict(at=ev.get("at", ""), note=ev.get("note", ""), targets=ev.get("targets", []),
                 review=ev.get("review", []), previous=ev.get("previous", []),
                 old_location=(ev.get("before") or {}).get("edit_location") or "")
            for ev in history if isinstance(ev, dict) and isinstance(ev.get("before"), dict)]


def _selection(value, valid):
    if (not isinstance(value, list) or not value
            or any(not isinstance(v, str) or v not in valid for v in value)
            or len(set(value)) != len(value)):
        raise ValueError("Выберите неповторяющиеся номера из доступных томов.")
    return [v for v in valid if v in value]


def _snapshot(items, review):
    return {i["volume"]: [i["file"], i["sha"]] for i in items if i["eligible"] and i["volume"] in review}


def require_current(project, answer, catalog=None):
    """Отказ, если выбранный том отключили, заменили или появился действующий дубль."""
    from ..output import issue_sources as files
    decision = answer.get("destination_choice")
    if not decision:
        return
    if not isinstance(decision, dict) or not decision.get("section"):
        raise ValueError(STALE)
    cache = {} if catalog is None else catalog
    key = decision["section"]
    if key not in cache:
        cache[key] = _catalog(project, key)[0]
    review = answer.get("review_volumes") or []
    current = _snapshot(cache[key], review)
    if (not current or len(current) != len(review) or current != decision.get("files")
            or decision.get("targets") != answer.get("target_volumes")
            or not decision.get("targets") or not set(decision["targets"]) <= set(current)):
        raise ValueError(STALE)
    from ..output.source_page import _inspect
    root = files._root(project)
    for name, sha in current.values():
        for folder in ("tmp_uploads", "corr_sources/_orig"):
            relative = f"{folder}/{name}"
            stamp = _inspect(root, relative)
            if stamp is None or (relative, sha, stamp) in cache:
                continue
            if files._hash(root / relative) != sha or _inspect(root, relative) != stamp:
                raise ValueError("Файл изменился после индексации. Проверьте редакцию и обновите базу.")
            cache[relative, sha, stamp] = True


def issue_stamp(project, answers):
    """При выдаче сверяем также тома без прямой ссылки в тексте ответа."""
    catalog, choices = {}, []
    for a in answers:
        if not a.get("destination_choice") or a.get("status") == "rejected" or a.get("no_change"):
            continue
        try:
            require_current(project, a, catalog)
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
            raise ValueError(f"№{a.get('number')}. Проверьте редакции томов для сверки и правки. {STALE}") from exc
        choices.append((str(a.get("number")), a["destination_choice"]["files"]))
    if choices:
        # Присутствие файла также важно. Удаление временной копии требует повторной сверки.
        return [choices, sorted((k[0], k[1]) for k in catalog if isinstance(k, tuple))]


def problem(a):
    """Проверка текстов и расположения. Сам выбор номера не означает согласования."""
    from .volumes import _TOP_REF_RX, shall_parts
    from ..output.docx_writer import _META_RX, _named_sections
    targets = a.get("target_volumes") or []
    chosen = a.get("destination_choice")
    if not isinstance(chosen, dict) or not targets or chosen.get("targets") != targets:
        return "заново выбрать тома для правки"
    parts = a.get("volume_edits") or {}
    texts = {v: s for v, s, _ in shall_parts(a)}
    separate = len(targets) > 1
    for token in targets:
        part = parts.get(token) or {}
        text = texts.get(token, "")
        if separate and (not text or _TOP_REF_RX.search(text)):
            return f"внести отдельный текст «Стало» для тома {token}. Общий текст не копируется"
        # При пустом индивидуальном «Стало» в запись идёт общий текст с общим адресом.
        # Метауказания вместо текста могут менять выбор адреса при подготовке Word.
        if (not text and not texts.get("")) or _META_RX.search(str(part.get("edit_shall") or "")):
            return f"уточнить текст «Стало» для тома {token} без служебных указаний"
        individual = part.get("edit_location") if text else ""
        location = str(individual or ("" if separate else a.get("edit_location") or ""))
        address = re.split(r"\b(?:см\.|согласно\b|по данным\b|сверить с\b|источник\b)", location, 1, re.I)[0].strip()
        numbers = set(standalone_numbers(address, location=True))
        codes = _named_sections(address)
        if (not address or (numbers and numbers != {token}) or (not numbers and not separate)
                or (codes and chosen.get("section") and codes != {chosen["section"]})
                or (not numbers and volume_numbers(address))):
            return f"уточнить «Где править» для тома {token}. Укажите том и место в подлиннике"
    return ""


def apply(project, answer, section, body):
    from ..output.source_review import clear_approvals
    from .source_context import refresh
    if answer.get("status") == "rejected" or answer.get("no_change"):
        raise ValueError("Для отклонённого ответа или разъяснения без правки назначение недоступно.")
    note = body.get("note")
    if not isinstance(note, str) or not note.strip() or len(note) > 2000:
        raise ValueError("Укажите основание выбора томов, до 2000 знаков.")
    view = inspect(project, answer, section, body["revision"])
    if view["stamp"] != body.get("stamp"):
        raise ValueError(STALE)
    valid = [item["volume"] for item in view["items"] if item["eligible"]]
    if view["missing"]:
        raise ValueError("Сначала загрузите указанные в замечании тома " + ", ".join(view["missing"]) +
                         " и обновите индекс. Выбирать соседнюю книгу вместо отсутствующей нельзя.")
    targets = _selection(body.get("targets"), valid)
    review = _selection(body.get("review"), valid)
    from .volume_assignment import availability
    candidate = dict(answer, target_volumes=targets, destination_choice={"targets": targets})
    if issue := availability(project, [candidate], section).get(str(answer.get("number"))):
        raise ValueError("Перед изменением назначения нужно " + issue + ".")
    if not set(targets) <= set(review):
        raise ValueError("Каждый исправляемый том должен входить в список для сверки.")
    before = {k: deepcopy(answer[k]) for k in _FIELDS if k in answer}
    history = answer.setdefault("destination_history", [])
    if not isinstance(history, list):
        raise ValueError("Повреждён журнал назначения томов.")
    now = datetime.now().astimezone().isoformat(timespec="microseconds")
    history.append(dict(at=now, note=note.strip(), previous=effective(answer), before=before,
                        targets=targets, review=review))
    clear_approvals(answer)
    chosen = dict(section=section, files=_snapshot(view["items"], review), targets=targets,
                  note=note.strip(), at=now)
    for key in ("volume_problem", "missing_volumes", "missing_basis_volumes", "required_volumes"):
        answer.pop(key, None)
    answer.update(destination_choice=chosen, target_volumes=targets, review_volumes=review,
                  status="draft", flags_stale=True, edited_at=now,
                  oos_volume=chosen["files"][targets[0]][0] if len(targets) == 1 else "")
    require_current(project, answer)
    # Исходные данные по всем исправляемым книгам учитываются отдельно от независимых оснований.
    answer["source_target_files"] = list(dict.fromkeys([*(answer.get("source_target_files") or []),
                                                       *(chosen["files"][t][0] for t in targets)]))
    old = answer.get("volume_edits") or {}
    if not isinstance(old, dict):
        raise ValueError(STALE)
    edits = {v: deepcopy(old[v]) for v in targets if v in old and isinstance(old[v], dict)}
    if len(targets) > 1:
        for v in targets:
            edits.setdefault(v, {})
    answer["volume_edits"] = edits
    if "expert_fields" in answer:
        answer["expert_fields"] = [field for field in answer["expert_fields"]
                                   if not field.startswith("volume_edits.")
                                   or field.rsplit(".", 1)[0].removeprefix("volume_edits.") in targets]
    for part in [answer, *edits.values()]:
        for key in ("edit_was_src", "edit_was_unverified", "was_score", "edit_was_candidates"):
            part.pop(key, None)
        part["was_verified"] = False
    answer.setdefault("source_selection_issues", list(answer.get("source_issues") or []))
    refresh(answer)
    return dict(number=answer["number"], status=answer["status"], targets=targets, review=review)
