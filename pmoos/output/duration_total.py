"""Проверка двух видимых записей срока в месяцах на одном листе PDF."""

from __future__ import annotations

import re

import fitz

from .duration_math import _Letter, _conflicting_glyph, _dark, _font_key, _spaces, _visible
from .duration_amounts import _NUMBER, _PART, _MONTH, _FORMULA, _calculate, _BROKEN

_START = re.compile(r"[ТT]=[0-9]")
_SIGNS = "+−—–*/×÷=≈^±∓∙·-"
_MORE = re.compile(
    rf"[,;]?(?:дополнительно)?[\[(]?(?:[{re.escape(_SIGNS)}:%]|"
    rf"(?:плюс|минус|умножитьна|разделитьна|[xх•])(?:ещ[её])?(?=[0-9(])"
    rf"|(?:и(?:ещ[её])?)?{_NUMBER}(?:мес|день|дн|сут|смен|недел|час|год|лет)"
    r"|(?:на|за|в)(?:[0-9]+)?(?:сут|день|смен|недел|месяц|квартал|год|час))",
    re.I,
)
_LIMIT = 12


def _text(letters):
    return "".join(c.char for c in letters)


def _line(page, chars, size):
    if (
        not chars
        or len(chars) > 384
        or any(abs(c.rect.height - size) > 0.05 * size for c in chars)
        or any(abs(c.y - chars[0].y) > 0.07 * size for c in chars)
    ):
        return None
    for a, b in zip(chars, chars[1:]):
        gap = b.rect.x0 - a.rect.x1
        limit = 0.7
        if a.char in "0123456789.," and b.char in "0123456789.,":
            limit = 0.12
        # У выровненного по ширине абзаца знак приближения и слова
        # «в том числе» могут быть вынесены в отдельные текстовые блоки.
        if a.char == "≈" or b.char == "≈" or (a.char + b.char) in (",в", "вт", "мч"):
            limit = 1.95
        if gap < -0.12 * min(a.rect.width, b.rect.width) or gap > limit * size:
            return None
    region = fitz.Rect(chars[0].rect)
    for c in chars[1:]:
        region |= c.rect
    region += (-0.17 * size, -0.02 * size, 0.17 * size, 0.02 * size)
    if not page.rect.contains(region) or region.get_area() > 40000:
        return None
    raw = page.get_text(clip=region).strip()
    if len(raw) > 900 or "".join(raw.split()) != _text(chars) or _BROKEN.search(raw):
        return None
    return region, raw


def _isolated_number(row, line, size):
    # Подпись в соседней колонке не должна скрывать показатель степени.
    first = 0
    for end, letter in enumerate(row, start=1):
        if end < len(row) and row[end].rect.x0 - letter.rect.x1 < 1.5 * size:
            continue
        if (
            letter.x >= line[0].x - size
            and row[first].x <= line[-1].x + 4 * size
            and re.fullmatch(rf"[+−-]?{_NUMBER}", _text(row[first:end]))
        ):
            return True
        first = end
    return False


def _adjacent_bar(paths, box, chars, size):
    """Рядом со слагаемым черта дроби. Знаменатель может быть целым выражением."""
    for path in paths:
        if path["type"] not in ("f", "s", "fs") or not (_dark(path.get("fill")) or _dark(path.get("color"))):
            continue
        rect = path["rect"]
        if (
            rect.height <= 0.18 * size
            and 0.45 * size <= rect.width <= box.width
            and (0 <= rect.y0 - box.y1 <= 0.65 * size or 0 <= box.y0 - rect.y1 <= 0.65 * size)
            and any(c.char.isdecimal() and rect.x0 <= c.x <= rect.x1 for c in chars)
        ):
            return True
    return False


def _unfinished(rows, index, lines, size):
    """Мелкая степень у границы строки либо продолжение арифметики за рамкой."""
    if index:
        previous = rows[index - 1]
        gap = lines[0][0].y - previous[0].y
        if (
            gap < size
            or gap <= 2.25 * size
            and (previous[-1].char in _SIGNS or _isolated_number(previous, lines[0], size))
        ):
            return True
    after = index + len(lines)
    if after < len(rows):
        gap = rows[after][0].y - lines[-1][0].y
        if (
            gap < size
            or gap <= 2.25 * size
            and (_MORE.match(_text(rows[after])) or _isolated_number(rows[after], lines[-1], size))
        ):
            return True
    return False


def _winansi_spans(page):
    """Различить одноимённые встроенный и подставной шрифт на копии листа в памяти."""
    refs = page.get_fonts()
    ambiguous = {_font_key(f[3]) for f in refs if f[1] != "n/a"} & {
        _font_key(f[3]) for f in refs if f[1] == "n/a" and f[5] == "WinAnsiEncoding"
    }
    if not ambiguous:
        return set()
    marker = "Helvetica"
    if any(_font_key(f[3]) == _font_key(marker) for f in refs):
        return set()
    with fitz.open() as doc:
        doc.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        for f in doc[0].get_fonts():
            if f[0] and f[1] == "n/a" and f[5] == "WinAnsiEncoding" and _font_key(f[3]) in ambiguous:
                doc.update_object(
                    f[0], "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
                )
        with fitz.open(stream=doc.tobytes(), filetype="pdf") as marked:
            original, other = page.get_texttrace(), marked[0].get_texttrace()
            if len(original) != len(other):
                return set()
            known = set()
            for a, b in zip(original, other):
                if a["seqno"] != b["seqno"] or [c[:2] for c in a["chars"]] != [c[:2] for c in b["chars"]]:
                    return set()
                if _font_key(a["font"]) in ambiguous and b["font"] == marker:
                    known.add(a["seqno"])
            return known


def _parse(page, rows, index, paths, log, notes, spaces, fonts):
    row = rows[index]
    size = row[0].rect.height
    if not 7 <= size <= 24:
        return None
    first = _text(row)
    lines = [row]
    expression = first
    repeated = False
    if _PART.fullmatch(first):
        if index + 1 >= len(rows):
            return None
        second = rows[index + 1]
        other = _text(second)
        # Только незакрытая скобка, полный член слева и полный член справа.
        # Нельзя склеивать дробь, число или единицу с продолжением соседней записи.
        if (
            not 1.04 * size <= second[0].y - row[0].y <= 1.55 * size
            or abs(second[0].rect.x0 - row[0].rect.x0) > 2.35 * size
            or second[-1].rect.x1 > row[-1].rect.x1 + 2.35 * size
            or row[0].span["font"] != second[0].span["font"]
            or not (first.endswith("+") or other.startswith("+"))
            or not re.match(rf"\+?{_MONTH}", other)
        ):
            return None
        repeated = first.endswith("+") and other.startswith("+")
        expression = first + (other[1:] if repeated else other)
        lines.append(second)
    match = _FORMULA.fullmatch(expression)
    if not match or _unfinished(rows, index, lines, size):
        return None
    boxes = []
    raw = []
    for letters in lines:
        prepared = _line(page, letters, size)
        if not prepared:
            return None
        region, original = prepared
        boxes.append(region)
        raw.append(original)
    # Смотрим и зазор между строками: черта таблицы меняет принадлежность записи.
    area = fitz.Rect(boxes[0]) | boxes[-1]
    visible = [c for line in lines for c in line]
    if area.get_area() > 65000 or _adjacent_bar(paths, area, visible, size):
        return None
    if not _visible(page, area, visible, [], log, paths, notes):
        return None
    # Встроенный шрифт позволяет выявить и видимую цифру или минус,
    # ошибочно переданные текстовым слоем как пробел.
    visible.extend(c for c in spaces if c.rect.intersects(area))
    if _conflicting_glyph(page, visible, fonts):
        if None not in fonts:
            fonts[None] = _winansi_spans(page)
        remaining = [c for c in visible if c.span["seqno"] not in fonts[None]]
        if _conflicting_glyph(page, remaining, fonts):
            return None
    result = _calculate(match, repeated)
    if result:
        bounds = [[round(v, 3) for v in b] for b in boxes]
        outer = [pick(axis) for pick, axis in zip((min, min, max, max), zip(*bounds))]
        result.update(original="\n".join(raw), line_texts=raw, bbox=outer, line_boxes=bounds)
    return result


def _inspect(page):
    if page.rotation or not all(0 < v <= 7200 for v in (page.rect.width, page.rect.height)):
        return []
    traces = page.get_texttrace()
    if sum(len(s["chars"]) for s in traces) > 16000:
        return []
    chars = [
        _Letter(chr(c), glyph, fitz.Rect(box), s)
        for s in traces
        if tuple(s["dir"]) == (1.0, 0.0)
        for c, glyph, _, box in s["chars"]
        if 0 <= c <= 0x10FFFF and not chr(c).isspace()
    ]
    if not any(c.char == "+" for c in chars):
        return []
    rows = []
    for c in sorted(chars, key=lambda letter: letter.y):
        if not rows or c.y - rows[-1][0].y > 0.2 * rows[-1][0].rect.height:
            rows.append([])
        rows[-1].append(c)
    for row in rows:
        row.sort(key=lambda c: c.x)
    starts = [i for i, row in enumerate(rows) if _START.match(_text(row[:3]))]
    if not starts or len(starts) > 48:
        return []
    paths = page.get_drawings(extended=True)
    log = page.get_bboxlog()
    if len(paths) > 4000 or len(log) > 20000:
        return []
    notes = [a.rect for a in page.annots()] + [w.rect for w in page.widgets()]
    spaces = _spaces(traces)
    out, fonts = [], {}
    for i in starts:
        if reading := _parse(page, rows, i, paths, log, notes, spaces, fonts):
            out.append(reading)
            if len(out) == _LIMIT:
                break
    return out


def inspect_page(page) -> list[dict]:
    """До 12 записей. Для двойного плюса арифметика условна, matches всегда None."""
    try:
        return _inspect(page)
    except (RuntimeError, ValueError, IndexError, KeyError, ArithmeticError):
        return []
