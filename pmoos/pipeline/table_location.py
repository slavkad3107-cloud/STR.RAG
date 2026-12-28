"""Проверка отдельной таблицы, добавленной в адрес цитаты из текста тома."""
from __future__ import annotations

import re

_PREFIX = "Сверьте таблицу и цитату."
_ADVICE = "Уточните место в поле «Где править» и сохраните правку до внесения в том."
_REFERENCE = re.compile(r"\b(?:до|перед|после|выше|ниже|см\.?(?:\s+также)?|сравн\w*(?:\s+с)?)\s+табл", re.I)


def _pairs(a):
    """Те же адрес и исходная цитата, что у поступающей в Word правки.

    Заполненный словарь тома без «Стало» не отменяет общей правки. Своя
    правка без адреса, напротив, наследует адрес, но имеет своё «Было».
    """
    from . import volumes as v
    from .legacy_destination import effective
    edits = a.get("volume_edits") or {}
    if not isinstance(edits, dict):
        return
    locations = [a.get("edit_location")] + [e.get("edit_location") for e in edits.values() if isinstance(e, dict)]
    if not any("табл" in str(s).lower() for s in locations if s):
        return
    targets = effective(a)
    for tok in targets:
        edit = edits.get(tok)
        loc = a.get("edit_location")
        was = (a.get("placements") or {}).get("_orig_was", a.get("edit_was"))
        if isinstance(edit, dict) and str(edit.get("edit_shall") or "").strip():
            loc = edit.get("edit_location") or loc
            from ..output.docx_writer import uses_common_text
            prior = (a.get("placements") or {}).get(tok)
            own_was = prior.get("previous_was", edit.get("edit_was")) if isinstance(prior, dict) else edit.get("edit_was")
            if own_was or not uses_common_text(a, tok) or (
                    f"volume_edits.{tok}.edit_was" in (a.get("expert_fields") or [])):
                was = own_was
        yield from v._struct_pairs({"edit_location": loc, "edit_was": was}, [tok])


def _stored(a):
    old = a.get("location_struct")
    if not isinstance(old, dict):
        return {}
    return {t: s[s.index(_PREFIX):] for t, s in old.items() if isinstance(s, str) and _PREFIX in s}


def other_struct(a):
    """Остальные причины показываем отдельно, даже при двух ошибках в одном томе."""
    if not _stored(a):
        return a
    other = {}
    for tok, msg in a["location_struct"].items():
        text = str(msg).partition(_PREFIX)[0].rstrip("; ")
        if text and text != "адрес правки не сходится с томом:":
            other[tok] = text
    return dict(a, location_struct=other)


def detect(project, a, index=None):
    """Только однозначная пара в пределах пункта. Заголовок позже цитаты.

    Соседние листы, возможное продолжение многостраничной таблицы, перечни,
    неоднозначные заголовки и ссылки самого заявителя не дают такого вывода.
    Отсутствие индекса не снимает ранее установленный конфликт.
    """
    from . import volumes as v
    out = {}
    snapshot = None
    old = _stored(a)
    for tok, segment, was in _pairs(a):
        refs = v.address_refs(segment)
        if not was.strip() or len(refs["tables"]) != 1 or len(refs["items"]) != 1 or refs["apps"]:
            continue
        table, = refs["tables"]
        item, = refs["items"]
        if (_REFERENCE.search(segment) or table in v.address_refs(was)["tables"]
                or table in v.address_refs(str(a.get("remark") or ""))["tables"]):
            continue
        if project and snapshot is None:
            snapshot = v._project_corpus(project)
            index = v.current_address_index(project, index, snapshot)
        if index is None:
            index = v.volume_address_index(project) if project else {}
        idx = index.get(tok) or {}
        saved = old.get(tok, "")
        if f"п. {item}." in saved and f"таблицы {table} " in saved:
            out[tok] = saved
        if not idx.get("ok") or not project:
            continue
        pages = idx["tables"].get(table) or []
        section = idx["items"].get(item)
        if not section or len(pages) != 1:
            continue
        file = v.oos_volumes(project, "OOS").get(tok)
        if not file or not str(file).lower().endswith(".pdf"):
            continue
        found = v._was_start_pages(project, was, file)
        if not found or len(found) != 1:
            continue
        quote, heading = found[0], pages[0]
        if section[0] <= quote and quote + 1 < heading <= section[1]:
            out[tok] = (f"{_PREFIX} Том {tok}, п. {item}. Начало «Было» найдено на стр. {quote} PDF. "
                        f"Заголовок таблицы {table} найден на стр. {heading} PDF. "
                        f"В замечании нет ссылки на эту таблицу. {_ADVICE}")
        else:
            out.pop(tok, None)
    if snapshot is not None:
        # Нельзя сравнить заголовок из одной редакции с цитатой из другой.
        current = v._project_corpus(project)
        if snapshot.get("corpus_error") or current.get("corpus_error"):
            out["*"] = "Не удалось прочитать данные тома. Повторите проверку адреса и цитаты."
        elif getattr(snapshot, "inputs", None) != getattr(current, "inputs", None):
            out["*"] = "Во время проверки сменилась редакция тома. Откройте ответы и повторите сверку."
    return out


def _notes(project, a):
    try:
        return detect(project, a)
    except Exception as exc:
        return {"*": f"Не удалось сверить адрес таблицы и цитаты ({type(exc).__name__}). Повторите проверку тома."}


def _select(notes, tokens):
    return " ".join(dict.fromkeys(msg for tok, msg in notes.items()
                                  if not tokens or "*" in tokens or tok == "*" or tok in tokens))


def reason(project, a, token=""):
    return _select(_notes(project, a), [token] if token else [])


def describe(location, note):
    """Адрес из карточки остаётся доступен дословно. Предупреждение не входит в поле ввода."""
    if not note or note in location:
        return location
    return f"⚠ {note}\nАдрес в карточке — {location}"


def report_copy(project, a):
    """Пометка для выгрузки старой карточки до перепроверки. Не меняет её редакцию."""
    notes = _notes(project, a)
    return dict(a, _table_address_notes=notes) if notes else a


def report_note(a, tokens=()):
    return _select(a.get("_table_address_notes") or {}, tokens)


def separate(text, a, displayed=None):
    """Если пояснение напечатано у адреса, в причинах оставляем остальные замечания."""
    for msg in (a.get("_table_address_notes") or {}).values():
        if msg in text and (displayed is None or msg in displayed):
            text = text.replace(msg, "").strip(" \r\n;")
    return text


def require(project, a, tokens):
    if tokens and (message := _select(_notes(project, a), tokens)):
        raise ValueError(f"№{a.get('number')}. {message}")
