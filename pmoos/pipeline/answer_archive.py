"""Архив ответов. Возврат проверенных полей в текущую карточку без согласования."""
from __future__ import annotations

from ..paths import project_paths
from .legacy_destination import effective
from .remark_review import _digest
from .volnum import standalone_numbers

_TITLES = {"answer": "Ответ", "edit_location": "Где править", "edit_shall": "Стало",
           "correction": "Корректировка", "missing_data": "Не хватает", "edit_was": "Было",
           "attachments": "Приложения", "calc_task": "Задание расчётчику"}
_STALE = "Данные изменились. Откройте архив заново и сравните карточки."


def _text(a, field):
    value = a.get(field)
    if field == "calc_task":
        from .calc_text import display
        return display(value)
    if field == "answer" and str(a.get("user_answer") or "").strip():
        value = a["user_answer"]
    if isinstance(value, list):
        return "\n".join(map(str, value))
    return str(value or "")


def _key(a):
    return str(a.get("number") or "")


def _same(s, t):
    return s.split() == t.split()


def _targets(a):
    primary = set(effective(a))
    return sorted(primary or {str(k).strip() for k in a.get("volume_edits") or {} if str(k).strip()})


def _choice(a):
    chosen = a.get("destination_choice") or {}
    return (chosen.get("section") or "", chosen.get("files") or {},
            sorted(chosen.get("targets") or []))


def _problem(old, active, data):
    if not active:
        return "Этого номера сейчас нет в ведомости. Архив доступен для чтения."
    if len(active) != 1 or not _key(old).strip() or _key(old) != _key(old).strip():
        return "Не удалось однозначно определить номер замечания."
    a = active[0]
    if not _text(old, "remark").strip() or not _same(_text(old, "remark"), _text(a, "remark")):
        return "Текст замечания изменился. Один и тот же номер не подтверждает совпадение."
    if _choice(old)[0] != _choice(a)[0]:
        return "Не совпадает раздел проекта. Автоматический возврат недоступен."
    if _choice(old)[1:] != _choice(a)[1:]:
        return "Изменились адресаты или редакции исходных файлов. Сверьте тексты вручную."
    if (_targets(old) != _targets(a) or any(
            not set(v.get("volume_edits") or {}).issubset(_targets(v)) for v in (old, a))
            or sorted(old.get("review_volumes") or []) != sorted(a.get("review_volumes") or [])):
        return "Тома или перечень проверки различаются. Сравните адреса перед ручной правкой."
    if data.get("partial"):
        return "Ведомость обработана не полностью. Сначала завершите поиск."
    return ""


def _cards(data):
    grouped = {}
    for a in data.get("answers", []):
        grouped.setdefault(_key(a), []).append(a)
    return grouped


def _variants(a):
    return [dict(volume=str(v), before=_text(edit, "edit_was"),
                 after=_text(edit, "edit_shall"), location=_text(edit, "edit_location"))
            for v, edit in (a.get("volume_edits") or {}).items() if isinstance(edit, dict)]


def _summary(a):
    section, files, _ = _choice(a)
    return dict(number=_key(a), remark=_text(a, "remark"), status=_text(a, "status"),
                section=section, files=[f"{k} · {v[0]} · {str(v[1])[:12]}" for k,v in files.items()
                                        if isinstance(v, (list, tuple)) and len(v) == 2],
                targets=_targets(a), edited=_text(a, "edited_at"), variants=_variants(a),
                sources=len(a.get("sources") or []), placed=bool(a.get("placements")))


def _released_quotes(current):
    """Показать последствие снятия места без правок в базе."""
    from copy import deepcopy
    from ..output.source_review import clear_approvals
    result = deepcopy(current)
    clear_approvals(result)
    pairs = [("", current, result)]
    for vol, edit in (current.get("volume_edits") or {}).items():
        if isinstance(edit, dict):
            pairs.append((vol, edit, result["volume_edits"][vol]))
    return [dict(volume=vol, before=_text(old, "edit_was"), after=_text(new, "edit_was"))
            for vol, old, new in pairs if _text(old, "edit_was") != _text(new, "edit_was")]


def _fields(old, current):
    expert = old.get("expert_fields") or []
    if not isinstance(expert, list):
        expert = []
    fields = []
    for key, title in _TITLES.items():
        before, now = _text(old, key), _text(current, key)
        if not (before or now):
            continue
        reason = ""
        if key in {"edit_was", "attachments"}:
            reason = "Проверьте по текущим документам."
        elif key not in expert:
            reason = "Нет отметки о ручной правке этого поля."
        elif not before.strip():
            reason = "Прежнее поле пусто."
        elif _same(before, now):
            reason = "Совпадает с текущим текстом."
        elif key == "edit_location" and (
                not set(standalone_numbers(before, location=True)).issubset(_targets(current))):
            reason = "Адрес в прежнем тексте не совпадает с текущими томами."
        elif key in ("edit_location", "edit_shall") and (old.get("volume_edits")
                                                          or current.get("volume_edits")):
            reason = "Проверьте правки для каждого тома отдельно."
        fields.append(dict(key=key, title=title, before=before, now=now,
                           marked=key in expert, reason=reason))
    return fields


def archive(project, body, card_revision):
    """Вызывать под замком ответов. Клиент передаёт ключи полей, а не новый текст."""
    from . import block1_answers as b
    from ..output.issue_package import _check_requirements
    from ..ingest.remark_files import current_file
    from .remark_review import _file_id
    data = b.load_answers(project) or {}
    history = data.get("superseded_answers") or []
    if not isinstance(history, list) or not all(isinstance(a, dict) for a in history):
        raise ValueError("Архив повреждён. Текущие ответы не изменены.")
    grouped = _cards(data)
    action = body.get("action")
    if action == "list":
        items = []
        for pos, entry in reversed(list(enumerate(history))):
            active = grouped.get(_key(entry), [])
            items.append(dict(key=_digest(project, pos, entry), number=_key(entry),
                              remark=_text(entry, "remark"), position=pos+1,
                              status=_text(entry, "status"), edited=_text(entry, "edited_at"),
                              missing=not active, manual=bool(entry.get("expert_fields")),
                              different=bool(active and not _same(
                                  _text(entry, "remark"), _text(active[0], "remark")))))
        return {"items": items}

    if action not in ("inspect", "restore"):
        raise ValueError("Выберите просмотр или возврат текста.")
    old = next((v for i, v in enumerate(history)
                if _digest(project, i, v) == body.get("key")), None)
    if old is None:
        raise ValueError(_STALE)
    number = _key(old)
    matches = grouped.get(number, [])
    current = matches[0] if len(matches) == 1 else {}
    problem = _problem(old, matches, data)
    fields = _fields(old, current)
    paths = project_paths(project)
    identity = None
    if not problem:
        try:
            _check_requirements(paths, data)
            identity = _file_id(current_file(paths["remarks_dir"]))
        except (OSError, ValueError) as exc:
            problem = f"Сначала сверьте текущую ведомость. {exc}"
    if not problem and not any(not f["reason"] for f in fields):
        problem = "Нет отличающихся полей с отметкой ручной правки, доступных для возврата."
    stamp = ""
    if not problem:
        stamp = _digest(project, body["key"], data, identity, card_revision(current, data))
    if action == "inspect":
        return dict(previous=_summary(old), current=_summary(current) if current else None,
                    fields=fields, problem=problem, revision=stamp,
                    released=_released_quotes(current) if not problem else [])
    if problem or not stamp or stamp != body.get("revision"):
        raise ValueError(problem or _STALE)
    if b.answers_running(project):
        raise ValueError("Дождитесь окончания обработки ведомости.")
    chosen = body.get("fields")
    allowed = {f["key"]: f["before"] for f in fields if not f["reason"]}
    if (not isinstance(chosen, list) or not chosen or not all(isinstance(k, str) and k in allowed
                                                              for k in chosen)
            or len(set(chosen)) != len(chosen)):
        raise ValueError("Выберите доступные текстовые поля из предыдущей редакции.")
    if body.get("confirm") is not True:
        raise ValueError("Подтвердите возврат в черновик со снятием прежнего согласования.")
    result = b._edit_answer(project, number, {k: allowed[k] for k in chosen},
                            renew_approval=True, archive_return=(body["key"], data))
    return dict(number=number, status=result["status"], warnings=result.get("warnings", []))
