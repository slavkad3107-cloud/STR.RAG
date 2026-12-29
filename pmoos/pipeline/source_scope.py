"""Различать место проверки в проекте и независимое основание для ответа."""
from __future__ import annotations

import re
from .volnum import file_volume_token, volume_numbers

_SEGMENT = re.compile(r"(?i:\bучаст(?:ок|ка|ку|ке|ком))\s*№?\s*[«\"]?([А-ЯЁA-Z]|\d+(?:\.\d+)*)(?!\w)")


def _path(name):
    return str(name or "").replace("\\", "/").casefold()


def volumes(answer):
    from .legacy_destination import legacy, adjacent_only
    if adjacent_only(answer):
        return set()
    if answer.get("destination_choice"):
        return set(answer.get("target_volumes") or [])
    if destinations := legacy(answer):
        return set(destinations)
    tokens = {str(v).strip() for v in answer.get("target_volumes") or []}
    tokens.update(volume_numbers(str(answer.get("edit_location") or "")))
    for token, edit in (answer.get("volume_edits") or {}).items():
        if isinstance(edit, dict) and (edit.get("edit_shall") or edit.get("edit_location")):
            tokens.add(str(token).strip())
    return tokens - {""}


def targets(answer, files):
    names = {_path(f) for f in answer.get("source_target_files") or ()}
    decision = answer.get("destination_choice") or {}
    hashes = destination_hashes(answer)
    if decision:
        names.update([p.rsplit("/", 1)[-1] for p in names])
    for rows in (answer.get("sources"), answer.get("retrieved_sources")):
        for row in rows or ():
            if isinstance(row, dict) and (str(row.get("tag") or "").startswith("ТОМ-АДРЕСАТ")
                                          or str(row.get("raw_sha") or row.get("sha256") or "").lower() in hashes):
                names.add(_path(row.get("file")))
    destination = volumes(answer)
    return {f for f in files if f and (_path(f) in names or _path(f).rsplit("/", 1)[-1] in names
                                       or file_volume_token(str(f)) in destination)}


def destination_hashes(answer):
    """Сверяем копии адресата, в том числе когда переименованы и файл, и папка."""
    decision = answer.get("destination_choice") or {}
    chosen = decision.get("files") or {}
    return {chosen[v][1] for v in decision.get("targets") or [] if v in chosen and chosen[v][1]}


def target_copies(answer, files, *, known=None):
    """Точные копии исправляемых книг, даже до явного выбора тома.

    doc_sha относится к извлечённому тексту. Здесь сравниваем только
    контрольные суммы самих файлов из индекса и решения специалиста.
    """
    if known is None:
        known = targets(answer, files)
    fingerprints = {str(s).lower() for s in destination_hashes(answer)}
    for name in known:
        sha = files.get(name, {}).get("raw_sha")
        if isinstance(sha, str) and re.fullmatch(r"[a-fA-F0-9]{64}", sha):
            fingerprints.add(sha.lower())
    return {name for name, info in files.items() if name not in known
            and str(info.get("raw_sha") or "").lower() in fingerprints}


def _labels(text, quote, wanted):
    """Два участка в одном фрагменте. Номер таблицы привязываем к её заголовку."""
    from .source_context import _TABLE
    labels = list(_SEGMENT.finditer(text))
    if not labels:
        return set()
    tables = list(_TABLE.finditer(text))
    found = set()
    start = text.find(quote) if quote else -1
    while start >= 0:
        stop = start + len(quote)
        refs = [(i, m) for i, m in enumerate(tables)
                if start <= m.start() < stop and m[1].casefold() in wanted]
        if refs:
            for i, table in refs:
                # Участок бывает частью заголовка после номера.
                end = min(stop, tables[i+1].start() if i+1 < len(tables) else stop)
                inside = [m[1] for m in labels if table.end() <= m.start() < end]
                before = [m[1] for m in labels if m.end() <= table.start()]
                found.update(inside or before[-1:])
        else:
            inside = [m[1] for m in labels if start <= m.start() < stop]
            before = [m[1] for m in labels if m.end() <= start]
            found.update(inside or before[-1:])
        start = text.find(quote, start + len(quote))
    return found


def _question(answer):
    return str(answer.get("remark") or "") + "\n" + str(answer.get("edit_location") or "")


def has_segment(answer):
    return bool(answer.get("sources") and _SEGMENT.search(_question(answer)))


def scope_required(answer):
    from .source_context import _tables
    if has_segment(answer):
        return True
    sources = answer.get("sources") or []
    if not sources or not next(_tables(_question(answer)), None):
        return False
    destinations = set(answer.get("target_volumes") or []) or volumes(answer)
    for source in sources:
        token = file_volume_token(str(source.get("file") or "")) if isinstance(source, dict) else ""
        if token and token not in destinations and any(
                "." in v and v.partition(".")[0] == token.partition(".")[0] for v in destinations):
            return True
    return False


def reason(answer, source, context="", *, preliminary=False, legacy=False):
    """Известное несовпадение задания с цитатой. Отсутствие конфликта не доказывает совпадение."""
    from .source_context import _tables
    name = source.get("file")
    if not legacy and name and targets(answer, [name]):
        return "Это исправляемый том. Для обоснования выберите независимый источник."
    question = _question(answer)
    text = " ".join(str(source.get("snippet") or source.get("text") or "").strip().strip("…").split())
    needed = set(_SEGMENT.findall(question))
    wanted = set(_tables(question))
    found = _labels(" ".join(context.split()) or text, text, wanted) if needed else set()
    if needed and found - needed:
        return ("Участок не совпадает. В замечании — " + ", ".join(sorted(needed)) +
                ", в документе — " + ", ".join(sorted(found)) + ". Проверьте другой источник.")
    # Соседние книги одного раздела могут повторять всю нумерацию таблиц.
    # Не переносим таблицу из другой книги того же раздела без привязки к участку.
    token = file_volume_token(name) if name else ""
    destinations = set(answer.get("target_volumes") or []) or volumes(answer)
    if legacy and token in destinations:
        # Прежняя ссылка может показывать исходное состояние своего тома.
        return ""
    other = {v for v in destinations if "." in v and v.split(".")[0] == token.split(".")[0] and v != token}
    shared = wanted.intersection(_tables(text)) if other else set()
    if preliminary and not found and needed and source.get("chunk_id") and type(source.get("chunk_index")) is int:
        # Предварительный экран не видит заголовка вне цитаты. Полная сверка
        # по индексу в inspect_sources обязательна перед любым согласованием.
        return ""
    if shared and not (needed and found == needed):
        return ("Таблица " + sorted(shared)[0] + " найдена в другом томе " + token +
                ". Проверьте участок и найдите самостоятельное основание для тома " + ", ".join(sorted(other)) + ".")
    return ""


def with_context(answer, source, document):
    """Название участка может идти непосредственно перед видимой таблицей в том же фрагменте."""
    legacy = source.get("attribution") != "specialist"
    quote = " ".join((source.get("snippet") or source.get("text") or "").strip().strip("…").split())
    matched = False
    for cid, text, payload in document[0].get(str(source.get("loc") or "").strip(), ()):
        if (source.get("chunk_id") and source["chunk_id"] != cid
                or source.get("chunk_index") is not None and source["chunk_index"] != payload.get("chunk_index")
                or source.get("section") and source["section"] != payload.get("section")
                or quote not in text):
            continue
        matched = True
        if problem := reason(answer, source, text, legacy=legacy):
            return problem
    return "" if matched else reason(answer, source, legacy=legacy)
