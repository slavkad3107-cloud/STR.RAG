"""Закладки на напечатанную строку в исправляемом томе. Это не независимые источники."""

from __future__ import annotations

import hashlib
import json
import re

from . import book_tables, noise_tables, source_books, source_lookup

_FIELD = "table_bookmarks"
_STALE = "Устаревшая закладка. Откройте действующий том и повторно сверьте строку."
_IDS = re.compile(r"[a-f0-9]{64}")


def _key(note, answer):
    scope = [str(answer["number"]), answer["remark"], note]
    return hashlib.sha256(json.dumps(scope, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def options(answer, address, name, sha, tables, pages):
    """Только строки из сводок с уже проверенными подписями и адресом замечания."""
    result = []
    volume, point, leaf, requested = address
    for table in tables:
        if table["number"] not in requested:
            continue
        row = table.get("total_ordinal")
        label = table.get("total_label")
        value = table.get("total")
        at = table.get("total_page")
        if (
            table.get("issues")
            or table.get("status") not in ("match", "mismatch")
            or type(at) is not int
            or not table["start"] <= at <= table["end"]
            or not isinstance(row, str)
            or not re.fullmatch(r"[1-9][0-9]{0,4}", row)
            or row != str(1 + sum(bool(r["ordinal"]) for r in table["rows"]))
            or not isinstance(label, str)
            or not noise_tables._TOTAL.fullmatch(label)
            or not isinstance(value, str)
            or not noise_tables._VALUE.fullmatch(value)
            or not isinstance(table["caption"], str)
            or len(table["caption"]) > 600
        ):
            continue
        note = dict(
            file=name,
            sha256=sha,
            pages=pages,
            volume=volume,
            point=point,
            leaf=leaf,
            number=table["number"],
            caption=table["caption"],
            start=table["start"],
            end=table["end"],
            page=at,
            row=row,
            label=label,
            value=value,
        )
        result.append(dict(note, key=_key(note, answer)))
    return result


def _valid(note, answer):
    """Даже при чтении старой карточки номер и адрес должны быть однозначными."""
    if "number" not in answer or "remark" not in answer:
        return False
    if not all(type(note.get(k)) is int for k in ("start", "end", "page", "pages")):
        return False
    if not 1 <= note["start"] <= note["page"] <= note["end"] <= note["pages"]:
        return False
    if not all(
        isinstance(note.get(k), str) and note[k].strip()
        for k in ("file", "caption", "sha256", "number", "row", "label", "value", "volume", "point", "leaf")
    ):
        return False
    return (
        len(note["caption"]) <= 600
        and _IDS.fullmatch(note["sha256"])
        and re.fullmatch(r"[1-9][0-9]{0,4}", note["row"])
        and noise_tables._VALUE.fullmatch(note["value"])
        and noise_tables._TOTAL.fullmatch(note["label"])
        and all(re.fullmatch(book_tables._NUM, note[k]) for k in ("volume", "point", "number"))
        and re.fullmatch(r"[1-9][0-9]{0,5}", note["leaf"])
    )


def entries(answer):
    """В карточке видна сохранённая копия. Текущую редакцию проверяем при открытии."""
    notes = answer.get(_FIELD) or []
    # Лимит относится к добавлению строк. При восстановлении читаем весь список,
    # чтобы лишние повреждённые записи не скрыли корректные закладки.
    if not isinstance(notes, list):
        return []
    valid = []
    seen = set()
    duplicates = set()
    for item in notes:
        if not isinstance(item, dict):
            continue
        note = dict(item)
        key = note.pop("key", None)
        if (
            isinstance(key, str)
            and _IDS.fullmatch(key)
            and _valid(note, answer)
            and key == _key(note, answer)
        ):
            if note["number"] in seen:
                duplicates.add(note["number"])
            seen.add(note["number"])
            valid.append(item)
    return [n for n in valid if n["number"] not in duplicates]


def _choices(body):
    keys = body.get("keys")
    if (
        not isinstance(keys, list)
        or not 1 <= len(keys) <= 8
        or not all(isinstance(k, str) and _IDS.fullmatch(k) for k in keys)
        or len(keys) != len(set(keys))
    ):
        raise ValueError("Выберите строки из текущей сверки.")
    return set(keys)


def _combine(previous, notes, keys):
    incoming = [note for note in notes if note["key"] in keys]
    numbers = {n["number"] for n in incoming}
    if len(incoming) != len(keys) or len(numbers) != len(keys) or {n["key"] for n in incoming} != keys:
        raise ValueError(_STALE)
    keep = [n for n in previous if n["number"] not in numbers]
    if len(keep) + len(incoming) > 8:
        raise ValueError("Можно сохранить до восьми строк. Снимите ненужные закладки.")
    return sorted(keep + incoming, key=lambda n: (n["start"], tuple(map(int, n["number"].split(".")))))


def change(answer, body):
    """Перечитываем книгу из проекта. Клиент передаёт только ключи, без путей и выписанных значений."""
    project = body["project"]
    if body["action"] == "clean_bookmarks":
        previous = entries(answer)
        if (
            set(body) != {"action", "project", "number", "revision"}
            or answer.get("status") not in ("draft", "proposed")
            or previous == (answer.get(_FIELD) or [])
        ):
            raise ValueError(_STALE)
        return previous, None
    keys = _choices(body)
    remove = body["action"] == "remove_bookmarks"
    fields = {"action", "project", "number", "revision", "keys"}
    if not remove:
        fields.update({"ticket", "page"})
    if set(body) != fields or answer.get("status") not in ("draft", "proposed"):
        raise ValueError("Сохранять закладки можно в открытом замечании. Сверьте карточку заново.")
    previous = entries(answer)
    if previous != (answer.get(_FIELD) or []):
        raise ValueError("Состав сохранённых закладок изменился. Проверьте прежнюю редакцию карточки.")
    if remove:
        remain = [n for n in previous if n["key"] not in keys]
        if len(remain) + len(keys) != len(previous):
            raise ValueError(_STALE)
        return remain, None
    if (
        type(body["page"]) is not int
        or body["page"] < 1
        or not isinstance(body["ticket"], str)
        or not _IDS.fullmatch(body["ticket"])
    ):
        raise ValueError(_STALE)
    books = [b for b in source_books._snapshot(body, answer)[0] if b["target"]]
    if len(books) != 1 or books[0]["copy"]:
        raise ValueError(_STALE)
    book = books[0]
    stamp = source_lookup.selection_stamp(project, book)
    args = {k: body[k] for k in ("project", "number", "revision", "page")}
    args.update(book=book["book"], check="noise", shown_sha=book["sha256"])
    data = source_books.read(args, answer, b"")
    if (
        not data.get("noise_request")
        or data.get("noise_ticket") != body["ticket"]
        or data.get("page") != body["page"]
        or data.get("sha256") != book["sha256"]
        or data.get("file") != book["file"]
        or data.get("missing")
    ):
        raise ValueError(_STALE)
    return _combine(previous, data.get(_FIELD) or [], keys), (book, stamp)


def put(answer, body, updated, original):
    """Вызывается под замком записи после повторной сверки редакции карточки."""
    if original:
        book, stamp = original
        if book not in source_books._snapshot(body, answer)[0] or stamp != source_lookup.selection_stamp(
            body["project"], book
        ):
            raise ValueError(_STALE)
    if updated:
        answer[_FIELD] = updated
    else:
        answer.pop(_FIELD, None)


def lookup_terms(tables, notes):
    """Точное название из заголовка индивидуального расчёта. Аналог не подставляем."""
    from . import noise_individual

    labels = {n["number"] for n in notes}
    used, terms = set(), []
    for t in tables:
        if t["number"] not in labels or not noise_individual.consistent(t):
            continue
        for row in t["individual"]["rows"]:
            if row["relation"] not in ("name", "listed"):
                continue
            caption = row["source"]["equipment"]
            matches = [
                piece.strip()
                for piece in re.split(r"[,;]|\s+и\s+", caption)
                if noise_individual._relation(row["name"], piece.strip()) == "name"
            ]
            if len(matches) != 1:
                continue
            term = " ".join(matches[0].split())
            if (
                not 2 <= len(term) <= 100
                or not re.fullmatch(r"[\w .()/–‑-]+", term)
                or not any(c.isalpha() for c in term)
                or term.casefold() in used
            ):
                continue
            terms.append(dict(term=term, table=t["number"], row=row["ordinal"]))
            used.add(term.casefold())
            if len(terms) >= 24:
                return terms
    return terms
