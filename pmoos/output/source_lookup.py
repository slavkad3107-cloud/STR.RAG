"""Поиск за пределами исходной выдачи. До явного выбора карточка остаётся неизменной."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
from secrets import token_hex
from threading import Lock
from time import monotonic

from . import issue_sources as corpus, source_letter_lookup as letters, source_review
from . import source_complex, source_signs
from .common import final_answer_text
from ..pipeline.source_scope import targets as _targets, reason, target_copies
from ..versioning.versions import inactive_files

# В браузер передаём ключ выбора. Обратно оттуда не принимаем ни путь, ни цитату.
# Ключ живёт только в пределах редакции карточки и не заменяет сверку с индексом.
_TTL = 15 * 60
_LIMIT = 128
_cache = OrderedDict()
_lock = Lock()
_EXPIRED = "Результат поиска устарел. Откройте карточку и выполните поиск ещё раз."


def _scope(body):
    return body["project"], str(body["number"]), body["revision"]


def selection_stamp(project, source):
    """До выбора найденного документа ещё нет в списке файлов карточки."""
    root = corpus._root(project)
    paths = (root / corpus._CACHE, root / corpus._SIGS, corpus._upload(root, source["file"]))
    result = []
    for path in paths:
        try:
            info = path.stat()
        except FileNotFoundError:
            result.append(None)
        else:
            result.append((info.st_size, info.st_mtime_ns, info.st_ino, info.st_ctime_ns))
    return tuple(result)


def _prune(now):
    while _cache and next(iter(_cache.values()))[0] <= now:
        _cache.popitem(last=False)


def _pairs(answer):
    fields = [final_answer_text(answer), answer.get("correction"), answer.get("edit_shall")]
    fields.extend(row.get("edit_shall") for row in (answer.get("volume_edits") or {}).values())
    return set().union(*(letters.requested(text) for text in fields if text))


def _found(answer):
    rows = answer.get("retrieved_sources")
    if rows is None:
        return []
    if not isinstance(rows, list) or not all(isinstance(s, dict) for s in rows):
        raise ValueError("Повреждён список результатов поиска. Проверьте копию проекта.")
    return rows


def search(answer: dict, body: dict) -> dict:
    mode, query = body.get("mode"), body.get("query", "")
    if mode not in ("letters", "text", "target"):
        raise ValueError("Выберите поиск по тексту или реквизитам писем.")
    if not isinstance(query, str) or len(query) > 160 or (mode != "letters" and not query.strip()):
        raise ValueError("Введите фрагмент для поиска длиной до 160 знаков.")
    signed = body.get("signed_context", False)
    if type(signed) is not bool or signed and (mode != "target" or not source_signs.valid(query.strip())):
        raise ValueError("Для просмотра в исправляемом томе введите одно число без знака, до 32 символов.")
    selected = body.get("file", "")
    if "file" in body and (mode != "text" or not isinstance(selected, str) or not selected.strip()):
        raise ValueError("Выберите документ из результатов поиска основания.")
    if answer.get("status") not in ("proposed", "edited", "accepted", "draft"):
        raise ValueError("Сначала верните ответ на рассмотрение.")
    position = len(_found(answer))
    pairs = _pairs(answer) if mode == "letters" else set()
    if mode == "letters" and not pairs:
        raise ValueError("В ответе и правках не найдены пары номера и даты письма. Попробуйте поиск по тексту.")
    project = body["project"]
    root = corpus._root(project)
    initial = source_complex.state(root) if mode == "text" else None
    index = corpus._read_json(root / "index_state.json")
    from ..ingest.workbook import old_books, update_notice
    old = old_books(index)
    if old:
        raise ValueError(update_notice(old))
    context = corpus._index(project, index, inactive_files(project))
    targets = _targets(answer, context[1])
    scope = source_complex.Scope({})
    files = ()
    if mode == "text":
        files = source_complex.originals(root, targets)
        scope = source_complex.scope(project, answer, context, targets, initial[0])
    prioritized = bool(scope.pk and body.get("original_order") is not True)
    copies = target_copies(answer, context[1], known=targets) if mode != "target" else set()
    groups = {name: rows for name, rows in context[2].items()
              if (name in targets) == (mode == "target") and name not in copies}
    # Имя сверяем целиком с допустимыми книгами, включая подпапку.
    # Оно не используется как путь к произвольному файлу на диске.
    if selected and selected not in groups:
        raise ValueError("Документ недоступен для поиска основания. Повторите поиск по всем документам.")
    if selected:
        # После выбора полностью проверяем только нужную книгу.
        groups = {selected: groups[selected]}
    matched = set()
    unconfirmed = set()
    if mode != "letters" and not selected:
        # При возврате целого старого корпуса новые документы в нём
        # могут отсутствовать полностью. Учитываем только область поиска.
        for name, info in context[1].items():
            if (info.get("status") == "done" and name not in context[2]
                    and (name in targets) == (mode == "target") and name not in copies
                    and name.casefold() not in context[3] and name.rsplit("/", 1)[-1].casefold() not in context[3]):
                unconfirmed.add(name)
    selection = (*context[:2], groups, *context[3:])
    missing = []
    if mode == "letters":
        matches = letters.lookup(project, selection, pairs)
        options = [source for rows in matches.values() for source in rows]
        missing = [f"№ {num} от {day}" for (num, day), rows in matches.items() if not rows]
    else:
        from .source_lookup_text import text_lookup
        if mode == "target":
            # В этом режиме выдаём только те тома, в которые вносят правку.
            # Порядок файлов, регистрацию и подписи исходного индекса сохраняем.
            if not targets:
                raise ValueError("Исправляемый том не найден в индексе. Проверьте назначение тома и его загрузку.")
        options = text_lookup(project, selection, query.strip(), priority=scope.rank if prioritized else None,
                              matched_files=matched if mode == "text" else None, signed_context=signed,
                              unconfirmed=unconfirmed)
        if selected and selected not in matched:
            raise ValueError("В выбранном документе нет проверяемой выдержки. Повторите поиск по всем документам.")
    if initial is not None:
        source_complex.check(root, initial, files)
    result = []
    labels = {}
    if mode == "target" and not signed:
        from . import source_length_labels
        labels = source_length_labels.notes(groups, options[:12])
    for source in options[:12]:
        if (source["file"] in targets) != (mode == "target"):
            continue
        key = token_hex(16)
        with _lock:
            now = monotonic()
            _prune(now)
            _cache[key] = (now + _TTL, _scope(body), position, deepcopy(source), mode, initial, files)
            while len(_cache) > _LIMIT:
                _cache.popitem(last=False)
        result.append(dict(key=key, ordinal=position, used=source_review.already_used(answer, source),
                           warning=reason(answer, source, preliminary=True) if mode != "target" else "",
                           file=source["file"], loc=source["loc"], snippet=source["snippet"]))
        if signed:
            text = source["snippet"]
            _, a, b = next(source_signs.spans(text, query.strip()))
            result[-1]["signed_parts"] = [text[:a], text[a:b], text[b:]]
        elif mode != "letters":
            kind, note_pk = scope.describe(source["file"])
            if note_pk:
                result[-1].update(pk_status=kind, pk_note=note_pk)
            from .source_quantities import notice
            if hint := notice(query, source["snippet"]):
                result[-1]["quantity_note"] = hint
            from . import source_length_note
            if hint := source_length_note.note(groups[source["file"]], source, query):
                result[-1]["length_note"] = hint
            if labels and (label := labels.get((source["file"], source.get("chunk_id"), source["snippet"]))):
                result[-1]["length_note"] = " ".join(filter(None, (result[-1].get("length_note"), label)))
            from .source_emissions import note
            if hint := note(groups[source["file"]], source, answer, query):
                result[-1]["emission_note"] = hint
    data = dict(items=result, missing=missing, excluded=len(targets), preview_only=mode == "target")
    if unconfirmed:
        data["search_warning"] = (
            f"Часть документов пропущена при поиске. Не удалось подтвердить редакцию или состав "
            f"фрагментов в индексе. Файлов — {len(unconfirmed)}. "
            "Проверьте загрузки, затем в разделе «База» нажмите «Индексировать» и повторите поиск.")
    if signed:
        data["signed_context"] = True
    if mode == "text":
        names = sorted(matched, key=lambda n: (scope.rank(n) if prioritized else 0, n.casefold(), n))
        data.update(files=names, selected_file=selected, excluded_copies=len(copies),
                    file_status={name: scope.describe(name)[0] for name in names})
    if scope.status:
        info = scope.status
        if scope.pk:
            info += (" При равной точности выше документы этого комплекса." if prioritized
                     else " Порядок без приоритета комплекса.")
            if result and not any(r.get("pk_status") == "same" for r in result):
                info += " Среди показанных нет подтверждённого совпадения комплекса."
        data.update(pk_summary=info, pk_available=bool(scope.pk), pk_prioritized=prioritized)
    if initial is not None:
        source_complex.check(root, initial, files)
    return data


def _hit(body, ordinal):
    key = body.get("lookup")
    if not isinstance(key, str) or type(ordinal) is not int:
        raise ValueError(_EXPIRED)
    with _lock:
        _prune(monotonic())
        hit = _cache.get(key)
    if not hit or hit[1] != _scope(body) or ordinal != hit[2]:
        raise ValueError(_EXPIRED)
    if hit[5] is not None:
        source_complex.check(corpus._root(body["project"]), hit[5], hit[6])
    return hit


def recheck(body, ordinal):
    if "lookup" in body:
        _hit(body, ordinal)


def candidate(answer: dict, body: dict, ordinal: int) -> tuple[dict, str]:
    """Временный результат для штатного просмотра и применения через source_review."""
    hit = _hit(body, ordinal)
    rows = _found(answer)
    if len(rows) != ordinal:
        raise ValueError(_EXPIRED)
    return dict(answer, retrieved_sources=[*rows, deepcopy(hit[3])]), hit[4]
