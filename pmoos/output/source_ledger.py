"""Постоянные позиции ссылок в журнале. В sources остаётся только действующий набор."""
from __future__ import annotations

from dataclasses import dataclass

from .manual_review import _digest


@dataclass
class Ledger:
    slots: list[int]               # порядковый номер на экране → постоянная позиция
    hidden: dict[int, dict]        # позиция → последнее действующее исключение
    reviewed: list[dict]           # список для обязательной сверки по индексу


def seal(answer):
    """Защита от случайной потери записи при переносе. Выполнять только после проверки прежнего журнала."""
    answer["source_journal"] = _digest([answer["sources"], answer["source_history"]])


def _from_search(answer, event):
    found, ref = event.get("found_ordinal"), event["replacement"]
    pool = answer.get("retrieved_sources")
    if type(found) is not int or found < 0 or not isinstance(pool, list):
        return False
    rows = [s for s in pool if isinstance(s, dict)]
    if found >= len(rows):
        return False
    original = rows[found]
    return (original == event["previous"] and ref.get("attribution") == "specialist"
            and original.get("file") == ref.get("file") and original.get("loc") == ref.get("loc")
            and (original.get("snippet") or original.get("text")) == ref.get("snippet")
            and event.get("old_text") == ref.get("snippet")
            and event.get("old_loc") == original.get("loc") and event.get("new_loc") == ref.get("loc")
            and all(original.get(k) in (None, "") or original.get(k) == ref.get(k)
                    for k in ("doc_sha", "raw_sha", "chunk_id", "chunk_index", "page_number", "version")))


def valid_note(note):
    return isinstance(note, str) and len(note) <= 2000 and any(ch.isalnum() for ch in note)


def evidence(answer):
    """После явного отбора черновики поиска не участвуют в проверке оснований."""
    active = list(answer.get("sources") or [])
    if "source_journal" in answer:
        return active
    return active + list(answer.get("retrieved_sources") or [])


def read(answer):
    """Проверить структуру без чтения файлов, пересчёта флагов и записи в карточку."""
    number = answer.get("number", "")
    damaged = f"№{number}. История замен не соответствует источникам. Сверьте ответ и журнал ссылок."
    sources = answer.get("sources", [])
    history = answer.get("source_history", [])
    if (not isinstance(sources, list) or not all(isinstance(s, dict) for s in sources)
            or not isinstance(history, list) or not all(isinstance(e, dict) for e in history)
            or "source_history" in answer and (not history or not sources)):
        raise ValueError(damaged)
    tracked = any(e.get("action") in ("exclude", "restore") for e in history)
    if tracked != ("source_journal" in answer) or (
            tracked and answer["source_journal"] != _digest([sources, history])):
        raise ValueError(damaged)
    # Каждый выбор из найденного всегда дописывался в конец, в том числе в старых версиях.
    width = len(sources) + sum((e.get("action") == "exclude") - (e.get("action") in ("restore", "add_found"))
                               for e in history)
    if width < 0:
        raise ValueError(damaged)
    hidden, latest, additions = {}, {}, set()
    for i, event in enumerate(history):
        pos, action = event.get("position"), event.get("action")
        prior, new = event.get("previous"), event.get("replacement")
        if (type(pos) is not int or pos < 0 or not isinstance(prior, dict) or not isinstance(new, dict)
                or pos in latest and latest[pos] != prior
                or "action" in event and (action not in ("exclude", "restore", "add_found")
                                          or not isinstance(event.get("note"), str)
                                          or not event["note"].strip() or not event.get("at"))):
            raise ValueError(damaged)
        if action in ("exclude", "restore") and (
                event.get("confirmed") is not True or not valid_note(event.get("note"))
                or event.get("old_text") != (prior.get("snippet") or prior.get("text") or "")
                or event.get("old_loc") != (prior.get("loc") or "")):
            raise ValueError(damaged)
        if action == "add_found":
            if pos != width or not _from_search(answer, event):
                raise ValueError(damaged)
            width += 1
            additions.add(pos)
        elif pos >= width:
            raise ValueError(damaged)
        elif action == "restore":
            if (pos not in hidden or type(event.get("undo")) is not int
                    or hidden[pos][0] != event["undo"] or prior != new):
                raise ValueError(damaged)
            del hidden[pos]
        elif pos in hidden:
            raise ValueError(damaged)
        elif action == "exclude":
            if prior != new or width - len(hidden) < 2:
                raise ValueError(damaged)
            hidden[pos] = (i, event)
        elif action is not None:
            raise ValueError(damaged)
        if (new.get("attribution") == "specialist") != (pos in additions):
            raise ValueError(damaged)
        latest[pos] = new
    slots = [pos for pos in range(width) if pos not in hidden]
    if len(slots) != len(sources):
        raise ValueError(damaged)
    for pos, ref in zip(slots, sources):
        if (pos in latest and ref != latest[pos]
                or (ref.get("attribution") == "specialist") != (pos in additions)):
            raise ValueError(damaged)
    return Ledger(slots, {pos: dict(e, index=i) for pos, (i, e) in hidden.items()},
                  sources if tracked or additions else list(latest.values()))
