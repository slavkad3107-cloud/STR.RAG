"""Идентичность обозначений. Не проверяет действие документа или соблюдение норм."""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator


_ISO = r"(?:ИСО|ISO|МЭК|IEC)(?:[ \t]*/[ \t]*(?:МЭК|IEC))?"
_PREFIX = (rf"ГОСТ(?:[ \t]+Р)?(?:[ \t]+{_ISO})?|{_ISO}|СанПиН|СНиП|СП|СН|ГН|"
           r"МДС|МРР|РД|ОДМ|ОДН|ВСН|МУ|МР|ИТС|ОНД|ПНД[ \t]*Ф")
# Допускаем перенос номера на одну строку внутри цитаты. Внутренние разделители
# не захватывают « - 20 м» или « — 20» после номера.
_CODE = re.compile(
    rf"(?<!\w)(?P<name>{_PREFIX})[ \t\u00a0]*(?:[№\-–‑‐—][ \t\u00a0]*)?"
    r"(?:\r?\n[ \t\u00a0]*)?(?P<number>\d+(?:[./:\-–‑‐—]\d+)*\*?)"
    r"(?!\w|[./:\-–‑‐—]\d)", re.I)
_DASH = str.maketrans({ch: "-" for ch in "–‑‐—"})
_CONTINUED = re.compile(r"(?:,\d|[ \u00a0\u202f\u2009]\d{3}(?!\d))")


def _codes(text: str) -> Iterator[tuple[int, int, str]]:
    from .volumes import _UNIT_AFTER_RX
    for m in _CODE.finditer(text):
        number = m["number"].translate(_DASH)
        end = m.end()
        # Даже вплотную к шифру «-20 м» остаётся величиной. Само число
        # «согласно СП 20 м» также не считаем обозначением.
        suffix = text[end:end+40]
        if _UNIT_AFTER_RX.match(suffix) or _CONTINUED.match(suffix):
            tail = re.search(r"-\d+(?:\.\d+)?$", number)
            if not tail:
                if _UNIT_AFTER_RX.match(suffix) or number.isdigit():
                    continue
            else:
                number = number[:tail.start()]
                end = m.start("number") + tail.start()
        prefix = "".join(m["name"].casefold().split())
        yield m.start(), end, prefix + " " + number


def mask_designations(text: str) -> str:
    """Сохранить позиции и границы строк, исключить шифры из величин и дат."""
    chars = list(text)
    for start, end, _ in _codes(text):
        chars[start:end] = re.sub(r"[^\r\n]", " ", text[start:end])
    return "".join(chars)


def check_designations(snippets: Iterable[str], text: str, remark: str = "") -> list[str]:
    """Повторение шифра из замечания допустимо. Новым номерам нужна опора в цитатах."""
    claims = {key: text[a:b] for a, b, key in _codes(text)}
    if not claims:
        return []
    known = {key for _, _, key in _codes(remark or "")}
    for snippet in snippets:
        known.update(key for _, _, key in _codes(snippet))
    return [f"Сверьте обозначение «{' '.join(raw.split())}». В замечании и выбранных "
            "независимых цитатах такого обозначения нет."
            for key, raw in claims.items() if key not in known]
