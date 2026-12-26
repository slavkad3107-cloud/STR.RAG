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
    latest, added = {}, set()
    for event in history:
        pos = event.get("position") if isinstance(event, dict) else None
        if (type(pos) is not int or not 0 <= pos < len(sources)
                or not isinstance(event.get("previous"), dict)
                or not isinstance(event.get("replacement"), dict)
                or (pos in latest and latest[pos] != event["previous"])):
            raise ValueError(damaged)
        if event.get("action") == "add_found":
            found = event.get("found_ordinal")
            if (pos in latest or type(found) is not int or found < 0
                    or not str(event.get("note") or "").strip() or not event.get("at")
                    or event["replacement"].get("attribution") != "specialist"):
                raise ValueError(damaged)
            original, _, _ = reference(answer, found, found=True)
            replacement = event["replacement"]
            if (original != event["previous"]
                    or original.get("file") != replacement.get("file")
                    or original.get("loc") != replacement.get("loc")
                    or (original.get("snippet") or original.get("text")) != replacement.get("snippet")
                    or event.get("old_text") != replacement.get("snippet")
                    or event.get("old_loc") != original.get("loc")
                    or event.get("new_loc") != replacement.get("loc")
                    or any(original.get(k) is not None and original.get(k) != replacement.get(k)
                           for k in ("doc_sha", "raw_sha", "chunk_id", "chunk_index", "page_number", "version")
                           if original.get(k) != "")):
                raise ValueError(damaged)
            added.add(pos)
        latest[pos] = event["replacement"]
    if added != _specialist_positions(answer):
        raise ValueError(damaged)
    if any(sources[pos] != replacement for pos, replacement in latest.items()):
        raise ValueError(damaged)
    # При самостоятельном выборе инженер берёт ответственность за весь
    # комплект оснований. Проверяем также ранее выбранные фрагменты.
    if added:
        if not sources or not all(isinstance(s, dict) for s in sources):
            raise ValueError(damaged)
        return sources
    return list(latest.values())


def _specialist_positions(answer):
    return {i for i, s in enumerate(answer.get("sources") or [])
            if isinstance(s, dict) and s.get("attribution") == "specialist"}


def current_source_problems(project: str, answers: list[dict]) -> dict[str, str]:
    """Сверить последние замены за один проход по индексу. Проблемы относятся к своим номерам."""
    from ..pipeline.source_context import current_issues
    from ..pipeline.source_scope import has_segment
    rows, problems = [], {}
    for answer in answers:
        if issues := current_issues(answer):
            number = str(answer.get("number", ""))
            problems[number] = (f"№{number}. Не все ссылки подтверждают ответ. {issues[0]} "
                                "Откройте «Ответы» → «Сверить источники». Проверьте текст или замените выдержку.")
            continue
        explicit = has_segment(answer)
        if "source_history" not in answer and not _specialist_positions(answer):
            if explicit:
                rows.append(dict(answer, number=str(answer.get("number", ""))))
            continue
        number = str(answer.get("number", ""))
        try:
            latest = _latest_sources(answer, number)
            rows.append(dict(answer, number=number, sources=answer["sources"] if explicit else latest))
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


def reference(answer, ordinal, *, found=False):
    """Порядок такой же, как при заполнении карточки GUI, включая найденное без атрибуции."""
    used = answer.get("sources") or []
    fallback = found or not used
    refs = answer.get("retrieved_sources") if fallback else used
    if not isinstance(refs, list) or type(ordinal) is not int or ordinal < 0:
        raise ValueError(STALE)
    positions = [i for i, item in enumerate(refs) if isinstance(item, dict)]
    if ordinal >= len(positions) or (fallback and not found and ordinal >= 4):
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


def _choices(document, source, item, *, add_found=False):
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
        if add_found:
            selectable = bool(selectable and item["verified"] and not different and
                              (source.get("chunk_index") is None or source["chunk_index"] == pl["chunk_index"])
                              and (not source.get("chunk_id") or source["chunk_id"] == cid)
                              and fragment == item["text"])
        if selectable and (add_found or item.get("hint") or item["verified"] and different):
            # Уточнение адреса не разрешает менять документ, раздел и редакцию.
            proposal = dict(source, loc=loc, snippet=fragment, chunk_index=pl["chunk_index"],
                            chunk_id=cid, doc_sha=doc_sha)
            proposal.pop("text", None)
            if add_found:
                proposal["attribution"] = "specialist"
                if pl.get("section"):
                    proposal["section"] = pl["section"]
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
                option["key"] = _digest(["add_found", proposal]) if add_found else _digest(proposal)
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


def already_used(answer, source):
    """Исключить повторное добавление того же текста по тому же адресу."""
    def key(ref):
        snippet = (ref.get("snippet") or ref.get("text") or "")
        return (str(ref.get("file") or "").replace("\\", "/").casefold(),
                corpus._plain(ref.get("loc")), corpus._plain(snippet).strip("…").strip())
    return any(isinstance(s, dict) and key(s) == key(source) for s in answer.get("sources") or [])


def inspect(project, answer, ordinal, *, found=False):
    source, pos, fallback = reference(answer, ordinal, found=found)
    root = corpus._root(project)
    index = corpus._read_json(root / "index_state.json")
    excluded = inactive_files(project)
    result = corpus.inspect_sources(project, [dict(number="1", sources=[source])], index, excluded)["1"][0]
    view = dict(result, fallback=fallback, found=found, page=_page(result["loc"]), options=[], history=[])
    for ev in answer.get("source_history") or []:
        if isinstance(ev, dict) and ev.get("position") == pos and not fallback:
            view["history"].append({k: ev.get(k) for k in ("old_loc", "new_loc", "note", "at", "old_text", "action")})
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
        view["options"], choices = _choices(document, source, result, add_found=found)
        from ..pipeline.source_scope import has_segment, with_context
        if found or source.get("attribution") == "specialist" or has_segment(answer):
            for option in view["options"]:
                candidate = choices.get(option["key"])
                if candidate and (message := with_context(answer, candidate, document)):
                    choices.pop(option["key"])
                    option.update(key="", kind=message)
                    if found:
                        view["warning"] = message
            if not found and result["verified"] and (message := with_context(answer, source, document)):
                view["warning"] = message
    if found:
        if already_used(answer, source):
            view["warning"] = "Этот фрагмент уже есть в источниках ответа."
        elif not result["verified"]:
            view["warning"] = "По указанному адресу текст не подтверждён. Выберите другой результат поиска."
        elif answer.get("status") not in ("draft", "proposed", "edited", "accepted"):
            view["warning"] = "Сначала верните ответ на рассмотрение."
        elif not choices:
            view["warning"] = view.get("warning") or "Нет подходящего фрагмента по этому адресу."
    if ((fallback and not found) or (found and view.get("warning"))
            or answer.get("status") not in ("draft", "proposed", "edited", "accepted")):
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
    adding = body.get("action") == "add_found"
    if bool(view.get("found")) != adding:
        raise ValueError(STALE)
    current, pos, fallback = reference(answer, body["ordinal"], found=adding)
    if fallback and not adding:
        raise ValueError(STALE)
    proposed = choices[key]
    sources = answer.setdefault("sources", [])
    if not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources):
        raise ValueError("Нарушена структура списка источников. Проверьте копию объекта.")
    if adding:
        if (not view.get("verified") or already_used(answer, proposed)
                or proposed.get("attribution") != "specialist"):
            raise ValueError(STALE)
        pos = len(sources)
    event = dict(position=pos, old_loc=view["loc"], new_loc=proposed["loc"], old_text=view["text"],
                 note=note.strip(), at=datetime.now().astimezone().isoformat(timespec="seconds"),
                 previous=current, replacement=proposed, status=answer.get("status"))
    history = answer.setdefault("source_history", [])
    if not isinstance(history, list):
        raise ValueError("Журнал источников повреждён. Проверьте копию объекта.")
    if adding:
        event.update(action="add_found", found_ordinal=body["ordinal"],
                     source_selection_issues=list(answer.get("source_selection_issues") or []),
                     source_issues=list(answer.get("source_issues") or []))
        # Это новый выбор специалиста. Ошибки выбора модели остаются в истории.
        # Величины действующего ответа перепроверяются и требуют согласования.
        answer["source_selection_issues"] = []
        sources.append(proposed)
    else:
        sources[pos] = proposed
    history.append(event)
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
