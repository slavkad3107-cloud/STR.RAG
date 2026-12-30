"""Предметная сверка одной ссылки из ответа. Текст и адрес берём только из локальной редакции."""
from __future__ import annotations

import re
from datetime import datetime

from ..versioning.versions import inactive_files
from . import issue_sources as corpus
from .manual_review import _digest
from .source_labels import labels

STALE = "Ссылка, ответ или база изменились. Откройте карточку заново."


def _latest_sources(answer: dict, number: str) -> list[dict]:
    if answer.get("flags_stale") or answer.get("checks_failed"):
        raise ValueError(f"№{number}. После правки не завершена проверка. "
                         "Нажмите «Проверить размещение правок» и сверьте ответ.")
    from .source_ledger import read
    return read(answer).reviewed


def _specialist_positions(answer):
    return {i for i, s in enumerate(answer.get("sources") or [])
            if isinstance(s, dict) and s.get("attribution") == "specialist"}


def missing_basis(answer: dict, project: str = "") -> str:
    """Первичные карточки хранили подборку отдельно от использованных цитат.

    Самостоятельные старые записи и автономные примеры могут вообще
    не иметь полей поиска. Пустая подборка в ведомости — другой случай.
    """
    sources = corpus._sources(answer)
    if sources and any(not isinstance(s, dict) for s in sources):
        return "Неполная ссылка. Повреждён список источников ответа. Восстановите карточку из проверенной копии."
    if sources and all(isinstance(s, dict) and all(isinstance(v, str) and v.strip() for v in
                       (s.get("file"), s.get("loc"), s.get("snippet") or s.get("text"))) for s in sources):
        return ""
    # Ранние самостоятельные правки томов записывались с sources=[],
    # без поиска, сведений об ИИ и базы. Отдельная пара для памяти
    # тоже не является результатом поиска. Их прежний порядок сохраняем.
    ai = answer.get("ai_text")
    linked = ("retrieved_sources" in answer or "source_selection_issues" in answer
              or answer.get("sources_unverified") or answer.get("low_support")
              or answer.get("ai_model") or answer.get("basis_required")
              or (isinstance(ai, dict) and ai.get("answer") and not answer.get("user_answer"))
              or answer.get("category") == "Правка по источникам"
              or answer.get("manual_start") and any(answer.get(k) for k in (
                  "edit_shall", "volume_edits", "correction", "user_answer")))
    if sources:
        if linked:
            return ("Неполная ссылка. Проверьте документ, место и текст каждой выбранной выдержки. "
                    "До проверки сохраните ответ в черновике.")
        return ""
    if not linked:
        # Реестр выбранных томов и список присланных приложений бывают и у
        # самостоятельной правки без поиска. Следы корпуса указывают на базу.
        # При переносе могла потеряться вся подборка. Ручная правка поверх
        # сохранённого текста в базе не восстанавливает выбранную ссылку.
        prior = (isinstance(ai, dict) and any(ai.values())) or answer.get("ai_shall")
        if not project or ("sources" not in answer and not prior):
            return ""
        try:
            root = corpus._root(project)
            if not any(corpus._ordinary(root / k) for k in (corpus._CACHE, corpus._SIGS)):
                return ""
        except (OSError, ValueError, RuntimeError):
            return "Не удалось проверить наличие базы. Проверьте проект и его документы."
    if answer.get("retrieved_sources"):
        return ("Источник не выбран. Найденные фрагменты не подтверждают ответ автоматически. "
                "Сверьте документ, страницу и смысл выдержки, затем добавьте подходящую ссылку.")
    return ("Источник не выбран. Найдите основание в документах проекта. Если сведений нет, "
            "сохраните черновик и укажите, какие данные нужны.")


def _indexed(project, rows):
    """У старой самостоятельной ведомости может вообще не быть поисковой базы."""
    from ..paths import check_directory, data_root, project_slug
    try:
        root = data_root() / "projects" / project_slug(project)
        check_directory(root.parent)
        check_directory(root)
        if any(corpus._ordinary(root / name) for name in (
                "index_state.json", "versions.json", corpus._CACHE, corpus._SIGS)):
            return True
        # После неполного переноса проекта могут остаться только сами ссылки.
        return any(isinstance(s, dict) and any(s.get(k) not in (None, "") for k in (
            "chunk_id", "chunk_index", "doc_sha", "raw_sha", "sha256"))
            for row in rows for s in corpus._sources(row))
    except (OSError, ValueError):
        return True


def citation_report(project, answers):
    """По запросу специалиста сверить все выбранные цитаты, в том числе у старых решений."""
    rows = [a for a in answers if a.get("sources") and a.get("status") != "rejected"]
    total = sum(len(corpus._sources(a)) for a in rows)
    report = dict(available=_indexed(project, rows), total=total, matched=0, issues={})
    if not rows or not report["available"]:
        return report
    try:
        index = corpus._read_json(corpus._root(project) / "index_state.json")
        observed = corpus.inspect_sources(project, rows, index, inactive_files(project))
    except (OSError, ValueError, TypeError, AttributeError, RuntimeError) as exc:
        raise ValueError("Не удалось сверить цитаты. Проверьте индекс и выбранные редакции.") from exc
    for row in rows:
        number = str(row.get("number", ""))
        items = observed.get(number, [])
        if len(items) != len(corpus._sources(row)):
            raise ValueError(f"№{number}. Неоднозначный номер или состав ссылок. Сверьте ведомость.")
        for marker, item in zip(labels(corpus._sources(row)), items, strict=True):
            if item.get("verified") is True:
                report["matched"] += 1
                continue
            address = ", ".join(filter(None, (item.get("file"), item.get("loc"))))
            label = f"Источник {marker.caption}" + (f" · {address}" if address else "")
            message = item.get("reason") or "Сверьте источник заново."
            hint = item.get("hint") or ""
            report["issues"].setdefault(number, []).append(f"{label}. {message} {hint}".strip())
    return report


def current_source_problems(project: str, answers: list[dict], *, manual_plan=False) -> dict[str, str]:
    """Сверить все выбранные выдержки за один проход. Отказ относится к своему номеру."""
    from ..pipeline.source_context import current_issues
    from ..pipeline.source_scope import scope_required
    from ..versioning.selection import problems as edition_problems
    blocked = edition_problems(project, answers)
    indexed = any(a.get("sources") for a in answers) and _indexed(project, answers)
    from ..pipeline.volume_assignment import availability
    rows, problems, catalog = [], {}, {}
    missing = availability(project, answers, working=manual_plan)
    for answer in answers:
        from .source_ledger import read
        from ..pipeline.volume_assignment import mismatch
        if problem := missing.get(str(answer.get("number"))) or mismatch(answer):
            notes = current_issues(answer)
            problems[str(answer.get("number", ""))] = "Сначала нужно " + problem + "." + (
                " " + notes[0] if notes else "")
            continue
        if answer.get("destination_choice"):
            from ..pipeline.destination_review import require_current, STALE as changed
            try:
                require_current(project, answer, catalog)
            except (OSError, ValueError, TypeError, AttributeError, KeyError):
                problems[str(answer.get("number", ""))] = changed
                continue
        if "source_history" in answer or "source_journal" in answer or _specialist_positions(answer):
            try:
                read(answer)
            except ValueError as exc:
                problems[str(answer.get("number", ""))] = str(exc)
                continue
        if issues := current_issues(answer):
            number = str(answer.get("number", ""))
            problems[number] = (f"№{number}. Не все ссылки подтверждают ответ. {issues[0]} "
                                "Откройте «Ответы» → «Сверить источники». Проверьте текст или замените выдержку.")
            continue
        number = str(answer.get("number", ""))
        if number in blocked:
            prefix = "Не удалось проверить изменённые ссылки. " if "source_history" in answer else ""
            problems[number] = f"№{number}. {prefix}{blocked[number]}"
            continue
        from .mass_product import reason as product_reason
        if problem := product_reason(answer):
            problems[number] = f"№{number}. До согласования нужно {problem}"
            continue
        from .answer_topic import reason as topic_reason
        if reason := topic_reason(answer, project):
            problems[number] = f"№{number}. До согласования нужно {reason}"
            continue
        # Для прежних решений без выбора допускается лишь ручное задание
        # в рабочей копии. Внести этот текст планировщик не может.
        if not manual_plan and (why := missing_basis(answer, project)):
            problems[number] = f"№{number}. {why}"
            continue
        explicit = indexed or scope_required(answer) or bool(answer.get("destination_choice"))
        if "source_history" not in answer and not _specialist_positions(answer):
            if explicit and answer.get("sources"):
                rows.append(dict(answer, number=str(answer.get("number", ""))))
            continue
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
        for marker, item in zip(labels(row["sources"]), checked, strict=True):
            if item.get("verified") is not True:
                reason = item.get("reason") or "Сверьте источник заново."
                title = ("Изменённая ссылка не подтверждена." if "source_history" in row
                         else f"Не подтверждена ссылка {marker.caption}.")
                problems.setdefault(number, f"№{number}. {title} {reason}")
                break
    return problems


def require_current_sources(project: str, answers: list[dict], *, manual_plan=False) -> None:
    """Вызывающий выбирает согласуемые строки. Наличие иных ссылок с замечаниями
    не отменяет прежний порядок их отдельного рассмотрения специалистом.
    """
    problems = current_source_problems(project, answers, manual_plan=manual_plan)
    if problems:
        raise ValueError(next(iter(problems.values())))


def reference(answer, ordinal, *, found=False):
    """Порядок такой же, как при заполнении карточки GUI, включая найденное без атрибуции."""
    used = answer.get("sources") or []
    fallback = found or not used
    refs = answer.get("retrieved_sources") if fallback else used
    if not isinstance(refs, list) or type(ordinal) is not int or ordinal < 0:
        raise ValueError(STALE)
    # В старой поисковой выдаче встречаются пустые записи. Карточка их
    # пропускает, а журнал использованных цитат хранит точные позиции.
    if not fallback and not all(isinstance(item, dict) for item in refs):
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
            pair = 0
            for a, b in zip(entries, entries[1:]):
                if b[3]["chunk_index"] != a[3]["chunk_index"] + 1:
                    continue
                if source.get("section") and any(row[3].get("section") != source["section"] for row in (a, b)):
                    continue
                if a[2].endswith(left) and b[2].startswith(right):
                    pair += 1
                    add(a, "Начало составной выдержки", left, False, at=len(a[2])-len(left))
                    add(b, "Продолжение в другом фрагменте", right, False, at=0)
                    for part, option in enumerate(display[-2:], 1):
                        option.update(pair=pair, part=part)
                    if len(display) >= 12:
                        break
    return display, candidates


def _same_reference(left, right):
    """Исключить повторное добавление того же текста по тому же адресу."""
    def key(ref):
        snippet = (ref.get("snippet") or ref.get("text") or "")
        return (str(ref.get("file") or "").replace("\\", "/").casefold(),
                corpus._plain(ref.get("loc")), corpus._plain(snippet).strip("…").strip())
    for field in ("raw_sha", "doc_sha"):
        if left.get(field) and right.get(field):
            if left[field] != right[field]:
                return False
            break
    return key(left) == key(right)


def already_used(answer, source, *, skip=None):
    from ..versioning.selection import unusable
    for i, s in enumerate(answer.get("sources") or []):
        if i == skip or not isinstance(s, dict) or not _same_reference(s, source):
            continue
        # Разрешаем сначала добавить перепроверенный вариант, затем снять
        # старую ошибочную ссылку. Обе операции остаются в журнале специалиста.
        if unusable(s) and not unusable(source):
            continue
        if any(s.get(k) not in (None, "") and source.get(k) not in (None, "")
               and str(s[k]) != str(source[k]) for k in ("version", "section", "page_number")):
            continue
        return True
    return False


def _excluded(log, candidate):
    return any(_same_reference(event["previous"], candidate) for event in log.hidden.values())


def inspect(project, answer, ordinal, *, found=False):
    source, pos, fallback = reference(answer, ordinal, found=found)
    root = corpus._root(project)
    index = corpus._read_json(root / "index_state.json")
    excluded = inactive_files(project)
    result = corpus.inspect_sources(project, [dict(number="1", sources=[source])], index, excluded)["1"][0]
    view = dict(result, fallback=fallback, found=found, page=_page(result["loc"]), options=[], history=[])
    if fallback and not found:
        view["warning"] = "В ответе нет выбранных источников. Показан отдельный результат поиска."
    from .source_ledger import read
    log = read(answer)
    slot = log.slots[pos] if not fallback else None
    for ev in answer.get("source_history") or []:
        if isinstance(ev, dict) and ev.get("position") == slot and not fallback:
            view["history"].append({k: ev.get(k) for k in ("old_loc", "new_loc", "note", "at", "old_text", "action")})
    name = corpus._relative(result["file"])
    name = corpus.citation_paths(index).get(name, name)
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
        from ..pipeline.source_scope import destination_hashes, scope_required, target_copies, with_context
        # Результат мог остаться в архиве до проверки переименованных копий.
        if (name in target_copies(answer, context[1])
                or result.get("sha256") and result["sha256"] in destination_hashes(answer)):
            view["warning"] = "Это исправляемый том или его копия. Выберите независимый источник."
            view["verified"] = False
            choices.clear()
            for item in view["options"]:
                item["key"] = ""
        if found or source.get("attribution") == "specialist" or scope_required(answer):
            for option in view["options"]:
                candidate = choices.get(option["key"])
                if candidate and (message := with_context(answer, candidate, document)):
                    choices.pop(option["key"])
                    option.update(key="", kind=message)
                    if found:
                        view["warning"] = message
            if not found and result["verified"] and (message := with_context(answer, source, document)):
                view["warning"] = message
    restore = "Эту цитату уже исключили. Откройте «Исключённые цитаты» и нажмите «Вернуть на сверку»."
    for option in view["options"]:
        candidate = choices.get(option["key"])
        if candidate and _excluded(log, candidate):
            choices.pop(option["key"])
            option.update(key="", kind=restore)
        elif candidate and not fallback and already_used(answer, candidate, skip=pos):
            choices.pop(option["key"])
            option.update(key="", kind="Такая цитата уже есть в ответе. Проверьте и исключите лишнюю.")
    if found:
        if _excluded(log, source):
            view["warning"] = restore
        elif already_used(answer, source):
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
    from .source_ledger import read, seal
    log = read(answer)
    if _excluded(log, proposed):
        raise ValueError("Цитата исключена. Воспользуйтесь действием «Вернуть на сверку».")
    if not adding and already_used(answer, proposed, skip=pos):
        raise ValueError("Эта выдержка уже есть в ответе. Проверьте и исключите лишнюю.")
    if adding:
        if (not view.get("verified") or already_used(answer, proposed)
                or proposed.get("attribution") != "specialist"):
            raise ValueError(STALE)
        pos = len(log.slots) + len(log.hidden)
    else:
        pos = log.slots[pos]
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
        sources[log.slots.index(pos)] = proposed
    if "lookup" in body:
        event["lookup"] = view["lookup_mode"]
    history.append(event)
    event.update(clear_approvals(answer))
    if "source_journal" in answer:
        seal(answer)
    read(answer)
    from ..pipeline.source_context import refresh
    refresh(answer)
    answer.update(status="draft", flags_stale=True, edited_at=event["at"])


def restore_place(answer, token, place):
    """Вернуть исходную цитату только там, где хранится текст прежнего выбора."""
    event = {}
    if not isinstance(place, dict) or not place.get("was"):
        return event
    places = answer.get("placements") or {}
    if answer.get("edit_was") == place["was"]:
        answer.update(edit_was=places.get("_orig_was", ""), was_verified=False,
                      edit_was_unverified="", edit_was_candidates=[])
        event["edit_was_src"] = answer.pop("edit_was_src", None)
    edit = (answer.get("volume_edits") or {}).get(token)
    if isinstance(edit, dict) and edit.get("edit_was") == place["was"]:
        edit.update(edit_was=place.get("previous_was") or "", edit_was_unverified="",
                    edit_was_candidates=[], was_verified=False)
        edit.pop("edit_was_src", None)
    return event


def clear_approvals(answer):
    """Снять решения по прежней правке, вернуть их для журнала изменений."""
    event = {}
    places = answer.get("placements") or {}
    if isinstance(places, dict):
        for token, place in places.items():
            event.update(restore_place(answer, token, place))
    # Меняется основание ответа. Текст, пользовательские поля и найденные фрагменты сохраняются.
    for field in ("confirmed_requisites", "force_apply", "placements"):
        if field in answer:
            event[field] = answer.pop(field)
    return event


def check_set(project, answer):
    """Один проход по индексу для всех активных ссылок карточки. Решений не принимаем."""
    from .source_ledger import read
    log = read(answer)
    if not log.slots:
        raise ValueError("Сначала выберите источник ответа.")
    index = corpus._read_json(corpus._root(project) / "index_state.json")
    values = corpus.inspect_sources(project, [answer], index, inactive_files(project))
    rows = values.get(str(answer.get("number", "")), [])
    if len(rows) != len(log.slots):
        raise ValueError("Не все ссылки проверены. Откройте карточку заново.")
    return [dict(ordinal=i, verified=row.get("verified") is True,
                 reason=row.get("reason") or "", hint=row.get("hint") or "")
            for i, row in enumerate(rows)]


def choices_summary(answer):
    from .source_ledger import read
    try:
        log = read(answer)
    except ValueError:
        return []
    return [dict(slot=pos, index=event["index"], at=event["at"], note=event["note"],
                 file=event["previous"].get("file"), loc=event["old_loc"], snippet=event["old_text"],
                 mark=labels([event["previous"]])[0].mark)
            for pos, event in sorted(log.hidden.items())]


def change_selection(answer, body):
    """Снять одну цитату с рассмотрения или вернуть её на сверку. Документы и поиск неизменны."""
    from ..pipeline.source_context import refresh
    from .source_ledger import read, seal, valid_note
    log = read(answer)
    sources = answer.get("sources") or []
    action, ordinal, note = body.get("action"), body.get("ordinal"), body.get("note")
    if body.get("confirmed") is not True:
        raise ValueError("Подтвердите изменение состава источников и возврат в черновики.")
    if not valid_note(note):
        raise ValueError("Укажите причину изменения состава источников, до 2000 знаков.")
    if (type(ordinal) is not int or ordinal < 0
            or answer.get("status") not in ("proposed", "edited", "accepted", "draft")):
        raise ValueError(STALE)
    if action == "exclude":
        if ordinal >= len(sources):
            raise ValueError(STALE)
        if len(sources) < 2:
            raise ValueError("Сначала добавьте другой проверенный источник. Нельзя исключить последнюю ссылку.")
        slot, item = log.slots[ordinal], sources[ordinal]
    elif action == "restore":
        slot = ordinal
        if slot not in log.hidden or type(body.get("undo")) is not int or log.hidden[slot]["index"] != body["undo"]:
            raise ValueError(STALE)
        item = log.hidden[slot]["previous"]
        if already_used(answer, item):
            raise ValueError("Эта выдержка уже есть в ответе. Сверьте выбранные источники.")
    else:
        raise ValueError(STALE)
    event = dict(action=action, confirmed=True, position=slot, previous=item, replacement=item, status=answer.get("status"),
                 old_text=item.get("snippet") or item.get("text") or "", old_loc=item.get("loc") or "",
                 note=note.strip(), at=datetime.now().astimezone().isoformat(timespec="seconds"),
                 source_issues=list(answer.get("source_issues") or []),
                 source_selection_issues=list(answer.get("source_selection_issues") or []))
    if action == "exclude":
        sources.pop(ordinal)
    else:
        event["undo"] = body["undo"]
        sources.insert(sum(i < slot for i in log.slots), item)
    history = answer.setdefault("source_history", [])
    history.append(event)
    event.update(clear_approvals(answer))
    answer.update(status="draft", flags_stale=True, edited_at=event["at"])
    if _specialist_positions(answer):
        answer["source_selection_issues"] = []
    else:
        # При снятии последнего выбора специалиста исходная ошибка модели
        # снова относится к оставшемуся набору, пока не найдена замена.
        answer["source_selection_issues"] = next((list(e["source_selection_issues"]) for e in history
                                                  if e.get("action") == "add_found"
                                                  and e.get("source_selection_issues")),
                                                 list(event["source_selection_issues"]))
    seal(answer)
    read(answer)
    refresh(answer)
