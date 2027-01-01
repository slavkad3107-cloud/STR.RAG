"""Подписи над длиной участка в таблице расчёта транспортного потока."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import re

from . import source_lengths

_CITY = re.compile(r"Город\s*:\s*[^|:\d]{1,75}\s+((?:19|20)\d{2})", re.I)
_ROAD = re.compile(r"Магистраль\s*:", re.I)
_COMPLEX = re.compile(
    r"(?P<pk>(?a:VIII|VII|VI|IV|IX|III|II|I|V|X|[1-9]\d?))\s+пусковой\s+комплекс(?P<tail>\s+[^|:]{1,140})?",
    re.I,
)
_SEGMENT = re.compile(r"Данные\s+о\s+перегоне\s*:?", re.I)
_COORD = re.compile(
    r"(?:координаты|[XYZ](?:\s*\(ср\.\s*ширина\))?|\((?:начало|конец)\)|[-−+]?\d{1,12}(?:[.,]\d{1,9})?)",
    re.I,
)
_NUMBER = re.compile(r"\d{1,3}(?:\.\d{1,3}){0,3}\.?")
_ORDINAL = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")


@dataclass(frozen=True)
class _Label:
    value: Decimal
    year: str
    pk: str
    page: int


def _heading(text):
    """Только последовательные строки одного заголовка в том же фрагменте."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    cities = [i for i, line in enumerate(lines) if _CITY.fullmatch(line)]
    if not cities:
        return None
    lines = lines[cities[-1] :]
    if len(lines) > 32:
        return None
    city = _CITY.fullmatch(lines[0])
    cursor = 1
    for pattern in (_ROAD, _COMPLEX, _SEGMENT):
        if cursor < len(lines) and _NUMBER.fullmatch(lines[cursor]):
            cursor += 1
        if cursor >= len(lines) or not (hit := pattern.fullmatch(lines[cursor])):
            return None
        if pattern is _COMPLEX:
            if re.search(
                r"\b(?:комплекс\w*|пусков\w*|ПК|вариант|участок|год|или|либо|кроме|исключая|[IVX]+|\d+)\b",
                hit["tail"] or "",
                re.I,
            ):
                return None
            pk = hit["pk"].upper()
        cursor += 1
    if not all(_COORD.fullmatch(line) for line in lines[cursor:]):
        return None
    return pk, city[1]


def _label(rows, source):
    page = source.get("page_number")
    if (
        type(source.get("chunk_index")) is not int
        or not source.get("chunk_id")
        or type(page) is not int
        or page < 1
        or not source["file"].lower().endswith(".pdf")
    ):
        return None
    snippet = source["snippet"]
    matches = list(source_lengths._CAPTION.finditer(snippet))
    if len(matches) != 1:
        return None
    row = matches[0]
    for cid, text, data in rows:
        if cid != source.get("chunk_id"):
            continue
        if (
            data.get("file") != source["file"]
            or data.get("page_number") != page
            or data.get("chunk_index") != source.get("chunk_index")
            or str(data.get("loc", "")).strip() != source["loc"]
            or not isinstance(text, str)
            or text.count(snippet) != 1
        ):
            return None
        offset = text.index(snippet)
        start = offset + row.start()
        if start and text[start - 1] != "\n":
            return None
        if not (actual := source_lengths._CAPTION.match(text, start)) or actual.end(2) != offset + row.end(2):
            return None
        value = source_lengths.parse(row[2] + " " + row[1])
        if not value or (actual.start(1), actual.end(2)) not in value.spans(text):
            return None
        header = _heading(text[:start])
        if not header:
            return None
        pk, year = header
        metres = Decimal(row[2].replace(",", "."))
        if row[1].lower() == "км":
            value_tuple = metres.as_tuple()
            metres = Decimal((value_tuple.sign, value_tuple.digits, value_tuple.exponent + 3))
        return _Label(metres, year, pk, page)
    return None


def _number(pk):
    return _ORDINAL.index(pk) + 1 if pk in _ORDINAL else int(pk)


def notes(groups, sources):
    """Не расширяем цитату и не переносим контекст из соседних фрагментов и с титула."""
    labeled = []
    for source in sources:
        name = source["file"]
        if item := _label(groups.get(name, ()), source):
            labeled.append(((source["file"], source["chunk_id"], source["snippet"]), name, item))
    result = {}
    for key, name, item in labeled:
        note = f"Над строкой указан {item.pk} пусковой комплекс. Год в строке «Город» — {item.year}."
        other = next(
            (
                x
                for _, file, x in labeled
                if file == name
                and x.page != item.page
                and x.value == item.value
                and _number(x.pk) != _number(item.pk)
            ),
            None,
        )
        if other:
            note += f" На стр. {other.page} та же длина, но указан другой комплекс ({other.pk}). Сверьте оба листа."
        result[key] = note
    return result
