"""Подсказка к двум явным проектным длинам в одном фрагменте действующего PDF."""

from __future__ import annotations

import re

from . import source_lengths

_LINK = r"(?P<line>[а-яё-]{3,30}(?:ой|ей)\s+линии)"
_METRIC = r"(?P<measure>[0-9]{1,12}[.,][0-9]{1,9}[ \t\u00a0\u202f]*к?м)"
_STATED = re.compile(
    rf"\b(?:протяж[её]нность|длина)\s+(?:(?:проектируемой|устраиваемой|строящейся)\s+)?"
    rf"{_LINK}\s+составляет\s+{_METRIC}",
    re.I,
)
_DESIGN = re.compile(rf"\b{_LINK}\s+проектной\s+(?:длиной|протяж[её]нностью)\s+{_METRIC}", re.I)
_SECTION = re.compile(
    r"(?:\n\s*(?:\d+[.)]|\d+(?:\.\d+)+[.)]?)[ \t]+[А-ЯЁ]|\b(?i:участ(?:ок|к[ае])|очеред[ьи]|ПК\s*\d+"
    r"|(?:вариант|линия|раздел)\s*№?\s*(?:\d+|[а-яё]|[ivxl]+))\b)"
)

# Внутри пояснения встречается ссылка «по СП …, раздел Б». Заголовок
# следующего раздела на самостоятельной строке по-прежнему разрывает пару.
_REFERENCE = re.compile(
    r"\b(?:СНиП|СП|ГОСТ(?:\s+Р)?)\s+\d[\w.*/–—-]*(?:[ \t]+(?:часть|ч\.)[ \t]*\d+)?[ \t]*,[ \t]*\Z",
    re.I,
)


def _separated(block, start, end):
    for marker in _SECTION.finditer(block, start, end):
        if marker[0].lower().startswith("раздел") and _REFERENCE.search(
            block, max(start, marker.start() - 100), marker.start()
        ):
            continue
        return True
    return False


def _records(pattern, text):
    for hit in pattern.finditer(text):
        value = source_lengths.parse(hit["measure"])
        if value and not source_lengths._AFTER.match(text, hit.end()):
            yield hit, value, " ".join(hit["line"].lower().split())


def note(rows, source, query):
    """Формулы без единиц, объёмы работ и длины разных участков не сопоставляем."""
    page = source.get("page_number")
    if not page or not source["file"].lower().endswith(".pdf"):
        return ""
    text = source["snippet"]
    requested = source_lengths.parse(query)
    for phrase in (_STATED, _DESIGN):
        for hit, value, line in _records(phrase, text):
            if requested:
                if requested.value != value.value or requested.unit and requested.unit != value.unit:
                    continue
                if requested.reference and not any(b == hit.end("measure") for _, b in requested.spans(text)):
                    continue
            elif " ".join(query.lower().strip('«»"').split()) not in " ".join(hit[0].lower().split()):
                continue
            for _, block, data in rows:
                if (
                    data.get("page_number") != page
                    or data.get("file") != source["file"]
                    or not isinstance(block, str)
                ):
                    continue
                offset = block.find(text)
                if (
                    offset < 0
                    and phrase is _DESIGN
                    and type(data.get("chunk_index")) is int
                    and data["chunk_index"] + 1 == source.get("chunk_index")
                ):
                    # Одна запись попала в хвост и начало соседних фрагментов.
                    # Сопоставляем только при совпадении всей левой части цитаты,
                    # включая контекст перед измерением и остаток предыдущего блока.
                    anchor = text[: hit.end()]
                    pos = block.find(anchor)
                    if (
                        hit.start() >= 48
                        and pos >= 0
                        and block.count(anchor) == 1
                        and text.startswith(block[pos:])
                    ):
                        offset = pos
                if offset < 0:
                    continue
                for a, va, la in _records(_STATED, block):
                    if la != line or va.value != value.value:
                        continue
                    for b, vb, lb in _records(_DESIGN, block):
                        if (
                            lb != line
                            or vb.value != va.value
                            or vb.unit == va.unit
                            or not 0 <= b.start() - a.end() <= 800
                            or _separated(block, a.end(), b.start())
                            or _STATED.search(block, a.end(), b.start())
                            or _DESIGN.search(block, a.end(), b.start())
                        ):
                            continue
                        record = a if phrase is _STATED else b
                        if record[0] != hit[0] or record.start() != offset + hit.start():
                            continue
                        return (
                            f"Сверьте единицы на стр. {page}. Для {line} указаны "
                            f"{a['measure']} и {b['measure']}. Уточните, об одном ли участке идёт речь."
                        )
    return ""
