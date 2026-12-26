"""Предложения заголовков писем из проверенного индекса. Содержимое писем проверяют отдельно."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable

from ..pipeline.source_letters import _DASH, _TOKEN, _records
from . import issue_sources as corpus

Pair = tuple[str, str]
_TITLE = re.compile(r"\b(?:ОТВЕТ|ПИСЬМО)\b")
_PREFIX = re.compile(r"\d{0,4}|Взам\.\s*инв\..{1,140}?Подп\.\s*Дата\s*\d{1,4}", re.I)
_OMISSION = re.compile(r"[|;…\f]|\.\.\.|\b(?:оглавление|содержание|перечень|реестр)\b", re.I)


def requested(text: str) -> set[Pair]:
    """Пары писем в одном поле ответа, включая номера с общей датой."""
    return {(r.number, r.day) for r in _records(text) if r.valid and r.letter}


def heading(text: str, pair: Pair) -> str:
    """Непрерывный заголовок с отправителем. Сохраняем исходную пунктуацию и границы слов."""
    if not text or _OMISSION.search(text):
        return ""
    titles = list(_TITLE.finditer(text))
    if len(corpus._plain(text)) > 450 or len(titles) != 1:
        return ""
    at = titles[0].start()
    # Штамп перед заголовком бывает многострочным. Внутри цитаты пустые строки не склеиваем.
    if not _PREFIX.fullmatch(corpus._plain(text[:at])) or re.search(r"\n\s*\n", text[at:].strip()):
        return ""
    quote = corpus._plain(text[at:])
    tokens = list(_TOKEN.finditer(quote.translate(_DASH)))
    if not 20 <= len(quote) <= 300 or len(tokens) != 2 or quote[tokens[-1].end():] not in ("", "."):
        return ""
    issuer = quote[:tokens[0].start()].strip()
    if not issuer.isupper() or len(issuer.split()) < 3:
        return ""
    return quote if requested(quote) == {pair} else ""


def lookup(project: str, context: tuple, pairs: Iterable[Pair],
           target_files: Collection[str] = ()) -> dict[Pair, list[dict]]:
    """Один проход по контексту issue_sources._index. Значения — варианты выбора, не готовые назначения."""
    result = {pair: [] for pair in sorted(set(pairs))}
    if not result:
        return result
    _, files, groups, disabled, _ = context
    excluded = {name.replace("\\", "/").casefold() for name in target_files} | disabled
    # Сначала только короткие строки заголовков. Проверять весь документ нужно лишь при совпадении.
    for name in sorted(groups):
        key = name.casefold()
        if (key in excluded or key.rsplit("/", 1)[-1] in disabled or not key.endswith(".pdf")
                or files.get(name, {}).get("status") != "done"):
            continue
        hits = {}
        for cid, text, pl in groups[name]:
            page = pl.get("page_number")
            if (type(page) is not int or page < 1 or pl.get("is_table") or pl.get("loc") != f"стр. {page}"
                    or not isinstance(text, str) or not _TITLE.search(text)):
                continue
            for pair in requested(text) & result.keys():
                quote = heading(text, pair)
                if quote:
                    hits[page, pair] = quote
        if not hits:
            continue
        document = corpus._document(project, name, context)
        places, info, doc_sha, _ = document
        for (page, pair), snippet in sorted(hits.items()):
            loc = f"стр. {page}"
            rows = places.get(loc, ())
            # Дубли одной страницы не размножаем. Разные тексты могут быть частями оглавления.
            if len({text for _, text, _ in rows}) != 1:
                continue
            cid, text, pl = min(rows, key=lambda row: row[2]["chunk_index"])
            if pl.get("is_table") or pl.get("page_number") != page or heading(text, pair) != snippet:
                continue
            source = dict(file=name, loc=loc, page_number=page, section=pl.get("section", ""),
                          chunk_id=cid, chunk_index=pl["chunk_index"], doc_sha=doc_sha,
                          raw_sha=info.get("raw_sha", ""), version=info.get("version", ""), snippet=snippet)
            item = dict(loc=loc, text=snippet, sha256=source["raw_sha"], verified=False)
            corpus._verify(source, item, document)
            if item["verified"]:
                result[pair].append(source)
    return result
