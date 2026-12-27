"""Сверка ближайшего пояснения под таблицей бытовых отходов ООС."""
from __future__ import annotations

from contextlib import closing
from fractions import Fraction
import math
import re

from . import staff_review as basis

_ROMAN = ("", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X")
_COMPLEX = re.compile(r"\b([IVX]+)\s+пускового комплекса\b", re.I)
_AMOUNT = r"([0-9]{1,12}(?:[.,][0-9]{1,9})?)"
_SUMMARY = re.compile(
    r"Количество отхода Мусор от офисных и бытовых помещений организаций несортированный "
    r"\(исключая крупногабаритный\), образующегося в процессе жизнедеятельности работников, "
    r"занятых на реконструкции ([^.;:]{1,380}) составит\s*[-–—]\s*"+
    _AMOUNT+r"\s*т\s*/\s*период\s*\("+_AMOUNT+r"\s*м[3³]\s*/\s*период\)\.", re.I)
_MISSING = "Пояснение под таблицей и его пусковой комплекс не удалось сверить. Проверьте текст по оригиналу."


def _require(ok):
    if not ok:
        raise ValueError(_MISSING)


def _paragraph(lines):
    quote = basis._join(lines)
    m = _SUMMARY.fullmatch(quote)
    _require(m)
    place, mass, volume = m.groups()
    complexes = _COMPLEX.findall(place)
    _require(len(complexes) <= 1)
    if complexes:
        _require(complexes[0].upper() in _ROMAN[1:])
        # Номер в составе диапазона или оговорки не задаёт один комплекс.
        _require(_COMPLEX.match(place) and re.match(
            r"^[IVX]+\s+пускового комплекса (?:автодороги|автомобильной дороги)\b", place, re.I))
    other = _COMPLEX.sub("", place)
    _require(not re.search(r"пусков|комплекс|\bПК\b|\bне\b|вместо|исключ|кроме|составит|\b[IVX]+\b",
                           other, re.I))
    return dict(quote=quote, stated=complexes[0].upper() if complexes else "", M=mass, V=volume)


def _read(doc, table):
    """Выполняется в том же изолированном процессе, что и извлечение таблицы."""
    page = doc[table["page"]-1]
    title = basis._title(doc)
    _require(title["pk"] and 0 < int(title["pk"]) < len(_ROMAN))
    covers = []
    for i in range(title["count"]):
        rows = basis._records(doc[i])
        part = [r for r in rows if re.search(r"\bпусковой комплекс\b", r[0], re.I)]
        code = [r for r in rows if r[0] == title["code"]]
        volume = [r for r in rows if re.fullmatch(r"том\s*№?\s*"+re.escape(title["token"]), r[0], re.I)]
        _require(len(part) == len(code) == len(volume) == 1)
        covers.append(part+code+volume)
    rows = basis._records(page)
    stamp = basis._stamp(rows)
    _require(stamp and stamp[0] == title["code"])
    bottom = table["bbox"][3]
    below = [r for r in rows[3:] if (r[1][1]+r[1][3])/2 > bottom and r[1][2] > page.rect.width*.1]
    below.sort(key=lambda r: (r[1][1], r[1][0]))
    _require(below and 0 < below[0][1][1]-bottom < 30)
    text = []
    for row in below[:9]:
        text.append(row)
        if row[0].endswith(")."):
            break
    _paragraph([r[0] for r in text])
    basis._visible(page, rows[:3]+text)
    basis._standalone(page, rows[3:], rows[:3])
    basis._standalone(page, rows, text)
    return dict(title=title, covers=covers, stamp=rows[:3], lines=text)


def read(doc, table):
    # Отсутствие нужной верстки у пояснения не отменяет проверку чисел в таблице.
    try:
        return _read(doc, table)
    except (ValueError, KeyError, TypeError, IndexError, RuntimeError, OverflowError):
        return None


def _text(s):
    return "".join(s.replace("±", "–").replace("œ", "–").replace("\xad", "-").split())


def _pdfium_text(text):
    from ..ingest.loaders import decode_garbled_text
    # PDFium может пометить концевой перенос строки кодом 2.
    s = decode_garbled_text(re.sub("\x02\\s*$", "-", text))
    # В старом шрифте числовые коды и знаки сдвинуты. Возвращаем римскую
    # единицу только в позиции номера ПК перед словом «пусковой/пускового».
    if s != text or any(19 <= ord(c) <= 28 for c in s):
        s = s.translate({i: chr(i+29) for i in [3, *range(11, 29)]})
        s = re.sub(r"[I,]+(?=\s*пусково)", lambda m: m[0].replace(",", "I"), s)
    return _text(s)


def _verify(doc, n, rows, size=None):
    with closing(doc[n-1]) as page, closing(page.get_textpage()) as text:
        width, height = page.get_size()
        if size:
            _require(abs(width-size[0]) < .1 and abs(height-size[1]) < .1)
        for line, box, visible in rows:
            x, y, r, b = box
            _require(visible is True and type(line) is str and 0 < len(line) <= 220
                     and all(type(v) in (float, int) and math.isfinite(v) for v in box)
                     and 0 <= x < r <= width and 0 <= y and 5 < b-y and b <= height)
            actual = text.get_text_bounded(x, height-b+2, r, height-y-2)
            _require(_text(line) == _pdfium_text(actual))


def _verified(raw, info, report):
    import pypdfium2 as pdfium
    covers, stamp, lines = info["covers"], info["stamp"], info["lines"]
    title = info["title"]
    _require(len(covers) == title["count"] and len(covers) in (1, 2)
             and len(lines) in range(1, 10) and len(stamp) == 3)
    _require(type(title["pk"]) is str and re.fullmatch(r"[1-9]|10", title["pk"])
             and re.fullmatch(r"\d+\.\d+", title["token"]))
    target = _ROMAN[int(title["pk"])]
    code, sheet = basis._stamp(stamp)
    _require(code == title["code"])
    with closing(pdfium.PdfDocument(raw)) as doc:
        for i, rows in enumerate(covers):
            _require(len(rows) == 3 and rows[1][0] == code
                     and re.fullmatch(r"том\s*№?\s*"+re.escape(title["token"]), rows[2][0], re.I)
                     and re.findall(r"\b([IVX]+)\s+пусковой комплекс\b", rows[0][0], re.I) == [target])
            _verify(doc, i+1, rows)
        _verify(doc, report["start"], stamp+lines, report["page_size"])
    result = _paragraph([r[0] for r in lines])
    boxes = [r[1] for r in lines]
    bottom = report["total"]["cell_boxes"][0][3]
    _require(0 < boxes[0][1]-bottom < 30 and
             all(0 < b[1]-a[1] < (a[3]-a[1])*1.5 for a, b in zip(boxes, boxes[1:])))
    area = [min(b[0] for b in boxes), boxes[0][1], max(b[2] for b in boxes), boxes[-1][3]]
    notes = []
    if not result["stated"]:
        notes.append(f"На титуле {target} ПК. В пояснении под таблицей номер комплекса не указан.")
    elif target != result["stated"]:
        notes.append(f"На титуле {target} ПК, в пояснении под таблицей указан {result['stated']} ПК. "
                     "Сверьте принадлежность расчёта до переноса итогов.")
    for key, label, unit in (("M", "Масса", "т"), ("V", "Объём", "м³")):
        total = report["total"][key]
        if Fraction(total.replace(",", ".")) != Fraction(result[key].replace(",", ".")):
            notes.append(f"{label} в таблице {total} {unit}, под таблицей {result[key]} {unit}. Сверьте итог.")
    return dict(result, sheet=sheet, token=title["token"], target=target, code=code, box=area, notes=notes)


def attach(raw, info, report):
    try:
        evidence = _verified(raw, info, report) if info else None
    except Exception:
        evidence = None
    if evidence is None:
        report["notes"].append(_MISSING)
    else:
        report["summary"] = evidence
