"""Предметная сверка одной ссылки из ответа. Текст и адрес берём только из локальной редакции."""
from __future__ import annotations

import re
from datetime import datetime

from ..versioning.versions import inactive_files
from . import issue_sources as corpus
from .manual_review import _digest

STALE = "Ссылка, ответ или база изменились. Откройте карточку заново."


def _latest_sources(answer: dict, number: str) -> list[dict]:
    if answer.get("flags_stale") or answer.get("checks_failed"):
        raise ValueError(f"№{number}. После правки не завершена проверка. "
                         "Нажмите «Проверить размещение правок» и сверьте ответ.")
    history, sources = answer.get("source_history"), answer.get("sources")
    damaged = f"№{number}. История замен не соответствует источникам. Сверьте ответ и журнал ссылок."
    if not isinstance(history, list) or not history or not isinstance(sources, list):
        raise ValueError(damaged)
    latest = {}
    for event in history:
        pos = event.get("position") if isinstance(event, dict) else None
        if (type(pos) is not int or not 0 <= pos < len(sources)
                or not isinstance(event.get("previous"), dict)
                or not isinstance(event.get("replacement"), dict)
                or (pos in latest and latest[pos] != event["previous"])):
            raise ValueError(damaged)
        latest[pos] = event["replacement"]
    if any(sources[pos] != replacement for pos, replacement in latest.items()):
        raise ValueError(damaged)
    return list(latest.values())


def current_source_problems(project: str, answers: list[dict]) -> dict[str, str]:
    """Сверить последние замены за один проход по индексу. Проблемы относятся к своим номерам."""
    rows, problems = [], {}
    for answer in answers:
        if answer.get("source_issues"):
            number = str(answer.get("number", ""))
            problems[number] = (f"№{number}. Не все ссылки подтверждают ответ. "
                                "Сверьте замечания в карточке и сохраните исправления.")
            continue
        if "source_history" not in answer:
            continue
        number = str(answer.get("number", ""))
        try:
            rows.append(dict(number=number, sources=_latest_sources(answer, number)))
        except ValueError as exc:
            problems.setdefault(number, str(exc))
    if not rows:
        return problems
    try:
        index = corpus._read_json(corpus._root(project) / "index_state.json")
        results = corpus.inspect_sources(project, rows, index, inactive_files(project))
    except Exception:
        for row in rows:
            number = row["number"]
            problems.setdefault(number, f"№{number}. Не удалось проверить изменённые ссылки. "
                                "Проверьте доступность базы и повторите проверку.")
        return problems
    for row in rows:
        number = row["number"]
        checked = results.get(number, [])
        if len(checked) != len(row["sources"]):
            problems.setdefault(number, f"№{number}. Не все изменённые ссылки проверены. Сверьте источники.")
            continue
        for item in checked:
            if item.get("verified") is not True:
                reason = item.get("reason") or "Сверьте источник заново."
                problems.setdefault(number, f"№{number}. Изменённая ссылка не подтверждена. {reason}")
                break
    return problems


def require_current_sources(project: str, answers: list[dict]) -> None:
    """Вызывающий выбирает согласуемые строки. Наличие иных ссылок с замечаниями
    не отменяет прежний порядок их отдельного рассмотрения специалистом.
    """
    problems = current_source_problems(project, answers)
    if problems:
        raise ValueError(next(iter(problems.values())))


def reference(answer, ordinal):
    """Порядок такой же, как при заполнении карточки GUI, включая найденное без атрибуции."""
    used = answer.get("sources") or []
    fallback = not used
    refs = answer.get("retrieved_sources") if fallback else used
    if not isinstance(refs, list) or type(ordinal) is not int or ordinal < 0:
        raise ValueError(STALE)
    positions = [i for i, item in enumerate(refs) if isinstance(item, dict)]
    if ordinal >= len(positions) or (fallback and ordinal >= 4):
        raise ValueError(STALE)
    pos = positions[ordinal]
    return refs[pos], pos, fallback


def _page(location):
    found = re.match(r"(?i)^\s*(?:стр(?:аница)?\.?|с\.|page|p\.)\s*([1-9]\d{0,6})\b", location)
    return int(found[1]) if found else None


def _whole(text, quote):
    """Вернуть непрерывную цитату с полными словами и числами или отказаться."""
    start = text.find(quote)
    if start < 0 or text.find(quote, start + 1) >= 0:
        return ""
    end = start + len(quote)
    while start and (not text[start-1].isspace() or corpus._numeric_break(text, start)):
        start -= 1
    while end < len(text) and (not text[end].isspace() or corpus._numeric_break(text, end)):
        end += 1
    return text[start:end] if end - start <= 1000 else ""


def _choices(document, source, item):
    """Ограниченный список точных совпадений. Части склейки можно только посмотреть."""
    places, info, doc_sha, _ = document
    snippet = item["text"]
    quote = corpus._plain(snippet.strip().removeprefix("…").removesuffix("…"))
    if not quote or not any(c.isalnum() for c in quote):
        return [], {}
    entries = sorted(((loc, *row) for loc, rows in places.items() for row in rows),
                     key=lambda r: r[3]["chunk_index"])
    display, candidates = [], {}

    def add(row, kind, fragment, selectable, at=None):
        loc, cid, text, pl = row
        if at is None:
            at = text.find(fragment)
        window = text[max(0, at-110):at+len(fragment)+110]
        option = dict(loc=loc, page=_page(loc), index=pl["chunk_index"], context=window[:1550],
                      kind=kind, snippet=fragment, key="")
        different = loc != item["loc"].strip() or (
            source.get("chunk_id") is not None and source["chunk_id"] != cid)
        if selectable and (item.get("hint") or item["verified"] and different):
            # Уточнение адреса не разрешает менять документ, раздел и редакцию.
            proposal = dict(source, loc=loc, snippet=fragment, chunk_index=pl["chunk_index"],
                            chunk_id=cid, doc_sha=doc_sha)
            proposal.pop("text", None)
            if info.get("raw_sha"):
                proposal["raw_sha"] = info["raw_sha"]
            if pl.get("page_number") is not None:
                proposal["page_number"] = pl["page_number"]
            else:
                proposal.pop("page_number", None)
            try:
                corpus._verify(proposal, dict(item, loc=loc, text=fragment, verified=False), document)
            except corpus._Unconfirmed:
                pass
            else:
                option["key"] = _digest(proposal)
                candidates[option["key"]] = proposal
        display.append(option)

    # Сначала указанный адрес. Не смешиваем таблицу с обычным текстом той же страницы.
    for row in sorted(entries, key=lambda x: x[0] != item["loc"].strip()):
        loc, _, text, pl = row
        if source.get("section") and source["section"] != pl.get("section"):
            continue
        if quote not in text:
            continue
        exact = next((i for i, risk in corpus._match_offsets(text, snippet) if not risk), None)
        if exact is not None:
            add(row, "Совпадение", snippet, True, at=exact)
        elif any(corpus._matches(text, snippet)):
            whole = _whole(text, quote) if len(snippet) == 300 else ""
            add(row, "Проверьте границы числа или обозначения", whole or quote, bool(whole))
        if len(display) >= 12:
            break
    if not display and quote.count("…") == 1:
        left, right = map(str.strip, quote.split("…"))
        if left and right:
            for a, b in zip(entries, entries[1:]):
                if a[2].endswith(left) and b[2].startswith(right):
                    add(a, "Начало составной выдержки", left, False, at=len(a[2])-len(left))
                    add(b, "Продолжение в другом фрагменте", right, False, at=0)
                    if len(display) >= 12:
                        break
    return display, candidates


def inspect(project, answer, ordinal):
    source, pos, fallback = reference(answer, ordinal)
    root = corpus._root(project)
    index = corpus._read_json(root / "index_state.json")
    excluded = inactive_files(project)
    result = corpus.inspect_sources(project, [dict(number="1", sources=[source])], index, excluded)["1"][0]
    view = dict(result, fallback=fallback, page=_page(result["loc"]), options=[], history=[])
    for ev in answer.get("source_history") or []:
        if isinstance(ev, dict) and ev.get("position") == pos and not fallback:
            view["history"].append({k: ev.get(k) for k in ("old_loc", "new_loc", "note", "at", "old_text")})
    name = corpus._relative(result["file"])
    choices = {}
    if not view["verified"] and not view.get("hint"):
        view["warning"] = view["reason"]
        view["stamp"] = _digest([project, answer.get("number"), ordinal, source, view])
        return view, choices
    try:
        # При недоступном или несогласованном корпусе подсказки не могут стать правкой.
        context = corpus._index(project, index, excluded)
        document = corpus._document(project, name, context)
    except corpus._Unconfirmed as exc:
        view["warning"] = str(exc)
    else:
        view["options"], choices = _choices(document, source, result)
    if fallback or answer.get("status") not in ("draft", "proposed", "edited", "accepted"):
        choices.clear()
        for row in view["options"]:
            row["key"] = ""
    view["stamp"] = _digest([project, answer.get("number"), ordinal, source, view])
    return view, choices


def apply(answer, body, view, choices):
    if not view["stamp"] or body.get("stamp") != view["stamp"]:
        raise ValueError(STALE)
    key, note = body.get("choice"), body.get("note")
    if not isinstance(key, str) or not key or key not in choices:
        raise ValueError("Выберите подтверждаемый фрагмент из текущей сверки.")
    if not isinstance(note, str) or not note.strip() or len(note) > 2000:
        raise ValueError("Опишите основание изменения источника, до 2000 знаков.")
    current, pos, fallback = reference(answer, body["ordinal"])
    if fallback:
        raise ValueError(STALE)
    proposed = choices[key]
    event = dict(position=pos, old_loc=view["loc"], new_loc=proposed["loc"], old_text=view["text"],
                 note=note.strip(), at=datetime.now().astimezone().isoformat(timespec="seconds"),
                 previous=current, replacement=proposed, status=answer.get("status"))
    history = answer.setdefault("source_history", [])
    if not isinstance(history, list):
        raise ValueError("Журнал источников повреждён. Проверьте копию объекта.")
    history.append(event)
    answer["sources"][pos] = proposed
    from ..pipeline.source_context import refresh
    refresh(answer)
    event.update(clear_approvals(answer))
    answer.update(status="draft", flags_stale=True, edited_at=event["at"])


def clear_approvals(answer):
    """Снять решения по прежней правке, вернуть их для журнала изменений."""
    event = {}
    places = answer.get("placements") or {}
    if isinstance(places, dict):
        for token, place in places.items():
            if not isinstance(place, dict) or not place.get("was"):
                continue
            # Принятое место одного тома могло заменить общее «было».
            # При снятии решения не распространяем его на остальные тома.
            if answer.get("edit_was") == place["was"]:
                answer.update(edit_was=places.get("_orig_was", ""), was_verified=False)
                event["edit_was_src"] = answer.pop("edit_was_src", None)
            edit = (answer.get("volume_edits") or {}).get(token)
            if isinstance(edit, dict) and edit.get("edit_was") == place["was"]:
                edit["was_verified"] = False
    # Меняется основание ответа. Текст, пользовательские поля и найденные фрагменты сохраняются.
    for field in ("confirmed_requisites", "force_apply", "placements"):
        if field in answer:
            event[field] = answer.pop(field)
    return event
