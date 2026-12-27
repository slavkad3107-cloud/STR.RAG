"""Проверка назначения величины в явной подписи на странице ссылки."""
from __future__ import annotations

import re


_LAND = re.compile(r"\b(?:землеотвод|полос\w* отвода|площад\w* (?:постоянного |временного |земельного )?отвода)\w*", re.I)
_SHOULDER = re.compile(r"\bобочин\w*", re.I)
_SOIL = re.compile(r"\b(?:псп|плодородн\w* сло\w*|грунт\w*)\b", re.I)
_BUILD = re.compile(r"\b(?:строительн\w* отход\w*|отход\w* (?:периода |при |во время )?строительств\w*|"
                    r"асфальтобетонн\w* крошк\w*)", re.I)
_SWEEP = re.compile(r"\b(?:см[её]т[ау]?|(?:уборк|очистк)\w* (?:автомобильн\w* )?дорог\w*)\b", re.I)
# Не переносим подпись через границу фрагмента, предложения или другой расчёт.
_EDGE = re.compile(r"[;!?…|]|\.(?!\d)|\bбез уч[её]та\b", re.I)
_COMMA = re.compile(r",(?!\d)")
_VALUE = re.compile(r"\d\s*(?:т\s*/\s*год|м[²2]|кв\.?\s*м)\b", re.I)
_LOCAL_PK = re.compile(r"\bПК\s*№?\s*(\d+)\b", re.I)
_SWEEP_VALUE = re.compile(r"\bсм[её]т(?:а)?\b[^\d]{0,100}\b(?:при уборке|от уборки) (?:автомобильной )?дороги"
                          r"(?: состав\w*)?\s*[-–—:=]?\s*$", re.I)
_AREA_VALUE = re.compile(r"\bплощад\w* (?:покрытия )?(?:территории )?\(?обочин\w*"
                         r"(?: в обоих направлениях)?\)?(?: состав\w*)?\s*[-–—:=]?\s*$", re.I)
_MASS = re.compile(r"\s*т\s*/\s*год\b", re.I)
_SURFACE = re.compile(r"\s*(?:м[²2]|кв\.?\s*м)(?!\w|\s*/)", re.I)


def value_subject(text: str, start: int, end: int) -> str:
    """Слова при текущем числе, в том числе в конструкции «число — показатель»."""
    left = _EDGE.split(text[max(0, start - 240):start])[-1]
    right = _EDGE.split(text[end:end + 100], maxsplit=1)[0]
    left = _VALUE.split(left)[-1]
    # В длинной фразе «Строительные отходы (крошка, металлы) … в объёме,
    # соответствующем …» обе запятые входят в описание одного показателя.
    for part in reversed(_COMMA.split(left)):
        if any(rx.search(part) for rx in (_LAND, _SHOULDER, _SWEEP, _BUILD, _SOIL)):
            left = part
            break
    right = _COMMA.split(_VALUE.split(right, maxsplit=1)[0], maxsplit=1)[0]
    return left + " " + right


def purpose_warning(words, family, period, exact, pages, pk):
    """pages — ленивый обход именно названных страниц, без текста соседних листов.

    Совпадение числа с формулой само по себе ничего не доказывает. Если на
    названных страницах есть и подпись самого искомого показателя с этим же
    значением, оставляем решение прочим проверкам.
    """
    if family == "m2" and _LAND.search(words) and not _SHOULDER.search(words):
        source, unit, claim = _AREA_VALUE, _SURFACE, _LAND
        message = "в источнике площадь обочин — проверьте площадь землеотвода"
    elif family == "t_year" and not _SWEEP.search(words):
        if _SOIL.search(words):
            claim = _SOIL
            message = "в источнике смёт при уборке дороги — проверьте данные о грунте"
        elif _BUILD.search(words) or (period == "строительства" and re.search("отход", words, re.I)):
            claim = _BUILD
            message = "в источнике смёт при уборке дороги — проверьте отходы периода строительства"
        else:
            return ""
        source, unit = _SWEEP_VALUE, _MASS
    else:
        return ""
    hit = ""
    for label, page, text in pages:
        for match in exact.finditer(text):
            suffix = unit.match(text, match.end())
            if not suffix:
                continue
            before = _EDGE.split(text[max(0, match.start() - 180):match.start()])[-1]
            local = _LOCAL_PK.findall(before)
            if pk and local and local[-1] != pk:
                continue
            if source.search(before):
                hit = hit or f"{message} ({label}, стр. {page})"
            elif claim.search(value_subject(text, match.start(), suffix.end())):
                return ""
    return hit
