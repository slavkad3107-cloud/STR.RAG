"""Локальный поиск непрерывных цитат для ручного выбора. Исправляемые тома исключены."""
from __future__ import annotations

import re
from typing import Iterable, Iterator

from . import issue_sources as corpus
from . import source_review, source_quantities, source_emissions, source_signs


_HEADER = re.compile(r"(?im)(?:^|(?<=[.!?]))[ \t]*таблица\s*№?\s*\d")
_NUMBER_GROUP = re.compile(r"(?<!\w)(?:\d \d{2} \d{3} \d{2} \d{2} [0-5]|\d{1,3}(?: \d{3})+)(?!\w)")
_PAUSE = re.compile(r"(?<=\.)\s+(?=[А-ЯЁ])|\n[ \t]*\n")
_LIMIT = 12


def _query(query: str) -> tuple[str, tuple[str, ...]]:
    if not isinstance(query, str) or len(query) > 300 or not any(c.isalnum() for c in query):
        raise ValueError("Введите слова или число для поиска, до 300 знаков.")
    phrase = corpus._plain(query).lower()
    if phrase[0] + phrase[-1] in ('""', '«»', '“”'):
        return phrase[1:-1].strip(), ()
    # Группы цифр, включая разряды и коды, нельзя разносить по фрагменту.
    if "…" in phrase or "..." in phrase or re.search(r"[+−-] \d|\d +/ +\d", phrase):
        return phrase, ()
    grouped = _NUMBER_GROUP.sub(lambda m: m[0].replace(" ", "\n"), phrase)
    words = tuple(dict.fromkeys(t.replace("\n", " ") for t in grouped.split(" ") if any(c.isalnum() for c in t)))
    return phrase, words if 1 < len(words) <= 24 else ()


def _matches(text: str, phrase: str) -> Iterator[tuple[int, int]]:
    """Границы в исходном тексте. В частности, 42 не совпадает с 42,7 и −42."""
    for m in re.finditer(r"\s+".join(map(re.escape, phrase.split())), text):
        a, b = m.span()
        if (a and text[a-1].isalnum() and text[a].isalnum()
                or text[a].isdigit() and re.search(r"±\s*$", text[max(0, a-12):a])
                or b < len(text) and text[b-1].isalnum() and text[b].isalnum()
                or text[b-1].isdigit() and re.match(r"-\d", text[b:b+2])
                or corpus._numeric_break(text, a) or corpus._numeric_break(text, b)):
            continue
        yield a, b


def _spans(text: str, phrase: str, words: tuple[str, ...]) -> Iterator[tuple[int, int, int]]:
    """Фраза имеет приоритет. Для нескольких ключей ищем ближайшее окно со всеми ключами."""
    exact = list(_matches(text, phrase))
    if exact:
        for a, b in exact:
            yield 0, a, b
    elif words:
        occurrences = []
        for word in words:
            hits = list(_matches(text, word))
            if not hits:
                return
            occurrences.extend((a, b, word) for a, b in hits)
        recent = {}
        for a, b, word in sorted(occurrences):
            recent[word] = a, b
            if len(recent) == len(words):
                left = min(x for x, _ in recent.values())
                right = max(y for _, y in recent.values())
                if right - left <= 450:
                    yield 1, left, right
                del recent[min(recent, key=recent.get)]


def _window(text: str, a: int, b: int) -> str:
    """Только срез оригинала, включая разделители ячеек и переводы строк."""
    if len(text) <= 500 and ("|" in text or _HEADER.match(text)):
        return text.strip()
    start = max(0, a - 100)
    end = min(len(text), b + 125)
    # Не разрываем короткую строку таблицы, длинную режем по границе слова.
    row_start = text.rfind("\n", 0, start) + 1
    row_end = text.find("\n", end)
    if row_end < 0:
        row_end = len(text)
    if start - row_start < 80:
        start = row_start
    if row_end - end < 80:
        end = row_end
    if "|" not in text and not _HEADER.match(text):
        for cut in _PAUSE.finditer(text, start, end):
            if cut.end() <= a:
                start = cut.end()
            elif cut.start() >= b and cut.start() - start > 35:
                end = cut.start()
                break
        # Номер пункта после числовой ячейки может сливаться с ней при свёртке пробелов.
        if prefix := re.match(r"\d+\)\s+", text[start:a]):
            start += prefix.end()
    while start and (not text[start-1].isspace() or corpus._numeric_break(text, start)):
        start -= 1
    while end < len(text) and (not text[end].isspace() or corpus._numeric_break(text, end)):
        end += 1
    return text[start:end].strip()


def _broken_edge(text: str, quote: str, pl: dict, neighbors: dict) -> bool:
    """Перекрытие соседних кусков иногда доказывает обрыв слова именно на краю чанка."""
    i = pl.get("chunk_index")
    if type(i) is not int:
        return True
    for step in (-1, 1):
        other, loc = neighbors.get(i + step, ("", None))
        if not other or loc != pl.get("loc"):
            continue
        if step < 0 and text.startswith(quote):
            edge = other.rfind(text[:32])
        elif step > 0 and text.endswith(quote):
            pos = other.find(text[-32:])
            edge = pos + len(text[-32:]) if pos >= 0 else -1
        else:
            continue
        if 0 < edge < len(other) and (corpus._numeric_break(other, edge)
                                      or other[edge-1].isalnum() and other[edge].isalnum()):
            return True
    return False


def _search(rows, phrase: str, words: tuple[str, ...], pair=None, *, signed_context=False):
    tokens = phrase.split()
    neighbors = {pl["chunk_index"]: (text, pl.get("loc")) for _, text, pl in rows
                 if type(pl.get("chunk_index")) is int and isinstance(text, str)}
    for cid, text, pl in rows:
        if not isinstance(text, str) or not isinstance(cid, str):
            continue
        folded = text.lower()
        if pair:
            if "/" not in text or pair.prefix not in text:
                continue
        elif not all(token in folded for token in tokens):
            continue
        # Отдельные заголовки таблиц разделяют области поиска даже внутри одного чанка.
        cuts = [0, *(m.start() for m in _HEADER.finditer(text) if m.start()), len(text)]
        full = corpus._plain(text)
        for left, right in zip(cuts, cuts[1:]):
            part = text[left:right]
            if signed_context:
                candidates = ((mode, a, b, source_signs.stacked_window(part, a, b))
                              for mode, a, b in source_signs.spans(part, phrase))
            elif pair:
                candidates = pair.matches(part)
            else:
                candidates = ((mode, a, b, None) for mode, a, b in _spans(part.lower(), phrase, words))
            for mode, a, b, row in candidates:
                if mode and not pair and source_emissions.crosses_rows(phrase, part, a, b):
                    continue
                quote = row or _window(part, a, b)
                if (not quote or len(quote) > 1000 or quote.startswith("…") or quote.endswith("…")
                        or full.count(corpus._plain(quote)) != 1 or _broken_edge(text, quote, pl, neighbors)):
                    continue
                if signed_context:
                    match = next(source_signs.spans(quote, phrase), None)
                    if (not match or part.index(quote) + match[1] != a
                            or source_signs.cut_at_edge(text, left+a, left+b, pl, neighbors)):
                        continue
                score = (mode, "|" not in part[a:b], (b-a)//30, abs(len(quote)-200), b-a)
                yield score, cid, quote, pl
                if quote == part.strip():
                    break


def _proposal(document, name, cid, quote, pl) -> dict | None:
    _, info, fingerprint, _ = document
    source = dict(file=name, loc=pl["loc"].strip(), snippet=quote, chunk_id=cid,
                  chunk_index=pl["chunk_index"], doc_sha=fingerprint)
    for field in ("version", "raw_sha"):
        if info.get(field):
            source[field] = info[field]
    for field in ("section", "page_number"):
        if pl.get(field) is not None:
            source[field] = pl[field]
    item = dict(loc=source["loc"], text=quote, sha256=info.get("raw_sha"), verified=False)
    corpus._verify(source, item, document)
    _, choices = source_review._choices(document, source, item, add_found=True)
    if item["verified"] and len(choices) == 1:
        return source
    return None


def text_lookup(project: str, context: tuple, query: str, target_files: Iterable[str] = (), *,
                priority=None, matched_files: set[str] | None = None, signed_context=False,
                unconfirmed: set[str] | None = None) -> list[dict]:
    """До 12 проверенных выдержек по всему набору или по одному документу.

    В matched_files попадают только книги хотя бы с одной пригодной
    выдержкой. Имена берём из текущего индекса, без повторного чтения
    корпуса для каждого документа и без изменения порядка общего поиска.
    """
    phrase, words = _query(query)
    pair = None if signed_context else source_quantities.parse(query)
    _, files, groups, inactive, _ = context
    if isinstance(target_files, str):
        target_files = [target_files]
    targets = {str(f).replace("\\", "/").rsplit("/", 1)[-1].casefold() for f in target_files or ()}
    ranked = []
    for name, rows in groups.items():
        base = name.rsplit("/", 1)[-1].casefold()
        if name not in files or base in targets or base in inactive or name.casefold() in inactive:
            continue
        # Устаревший текст не даст совпадения даже при правильном запросе
        # из новой редакции. Проверяем заголовок и объём до ранжирования.
        info = files[name]
        if unconfirmed is not None and rows and info.get("status") == "done":
            first = rows[0][2]
            if (info.get("chunks") != len(rows)
                    or any(info.get(k) and first.get(k)
                           and str(info[k]).lower() != str(first[k]).lower()
                           for k in ("doc_sha", "raw_sha"))):
                unconfirmed.add(name)
                continue
        if not signed_context and not pair and base.endswith(".pdf"):
            by_position = None
            for score, cid, quote, pl in source_emissions.find(rows, query):
                if by_position is None:
                    by_position = {p["chunk_index"]: (t, p.get("loc")) for _, t, p in rows
                                   if type(p.get("chunk_index")) is int and isinstance(t, str)}
                text = by_position[pl["chunk_index"]][0]
                if _broken_edge(text, quote, pl, by_position):
                    continue
                ranked.append((score, name, cid, quote, pl))
        for score, cid, quote, pl in _search(rows, phrase, words, pair, signed_context=signed_context):
            ranked.append((score, name, cid, quote, pl))
    verified = {}
    seen = {}
    results = []
    emission_rows = {}
    def order(row):
        score, name, cid, quote, _ = row
        # Целая строка и точное совпадение важнее близости слов.
        # Внутри группы ставим нужный комплекс выше до отсечения выдачи.
        return score[0], priority(name) if priority else 0, score[1:], name, cid, quote

    matched = set()
    for score, name, cid, quote, pl in sorted(ranked, key=order):
        show = len(results) < _LIMIT
        # За пределом выдачи проверяем до первого годного совпадения
        # каждой книги. Простого вхождения фразы недостаточно.
        if not show and (matched_files is None or name in matched):
            continue
        # Несколько близких наборов ключей могут дать вложенные окна одного адреса.
        # В просмотре числа два пересекающихся фрагмента одного листа часто
        # несут одну строку. Не скрываем такое же значение на других листах.
        windows = seen.setdefault((name, pl["loc"] if signed_context else cid), [])
        comparable = corpus._plain(quote) if signed_context else quote
        if any(comparable in old or old in comparable for old in windows):
            continue
        # Один ряд нередко попадает в два перекрывающихся фрагмента.
        # Убираем повтор только на том же листе и после проверки целой строки.
        page_key = (name, pl.get("loc"))
        if page_key in emission_rows:
            text = next((t for i, t, _ in groups[name] if i == cid), "")
            if any(source_emissions.overlaps(text, quote, row) for row in emission_rows[page_key]):
                continue
        try:
            if name not in verified:
                verified[name] = None
                verified[name] = corpus._document(project, name, context)
            if verified[name] is None:
                continue
            candidate = _proposal(verified[name], name, cid, quote, pl)
        except corpus._Unconfirmed:
            if unconfirmed is not None and verified.get(name) is None:
                unconfirmed.add(name)
            continue
        if candidate:
            matched.add(name)
            if not show:
                continue
            if score[0] == -1:
                emission_rows.setdefault(page_key, []).append(quote)
            windows.append(comparable)
            results.append(candidate)
            if len(results) >= _LIMIT and matched_files is None:
                break
    if matched_files is not None:
        matched_files.update(matched)
    return results
