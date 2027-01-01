"""Локальная сверка одной печатной формы срока. Ввод из PDF не исполняется."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
from string import ascii_letters

import fitz


from .duration_review import _NUM, _check

_LINE = re.compile(rf"[ТT]=({_NUM})×√≈({_NUM})мес\.?")
_LIMIT = 12
_RUSSIAN = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя"
_LETTERS = ascii_letters + _RUSSIAN + _RUSSIAN.upper()
_SYMBOLS = "0123456789.,-−+×÷=≈√*/()[]{}<>:;!?|%⁄ ±∓∙·—–^" + _LETTERS


@dataclass(frozen=True)
class _Letter:
    char: str
    glyph: int
    rect: fitz.Rect
    span: dict

    @property
    def x(self):
        return (self.rect.x0 + self.rect.x1) / 2

    @property
    def y(self):
        return (self.rect.y0 + self.rect.y1) / 2


def _dark(color):
    return color and (color[3] >= 0.75 if len(color) == 4 else max(color) <= 0.3)


def _run(letters, size, gap):
    """Отдельный уровень набора. Пропуски и наложения внутри числа недопустимы."""
    if not letters or len(letters) > 48:
        return ""
    if any(not 0.85 * size <= c.rect.height <= 1.15 * size for c in letters):
        return ""
    for prev, cur in zip(letters, letters[1:]):
        if prev.char == "√" and cur.char == "≈":
            continue
        delta = cur.rect.x0 - prev.rect.x1
        limit = gap if prev.char in "0123456789.," and cur.char in "0123456789.," else 0.55
        if not -0.1 * min(prev.rect.width, cur.rect.width) <= delta <= limit * size:
            return ""
    return "".join(c.char for c in letters)


def _bar(path):
    return (
        path["type"] == "f"
        and len(path["items"]) == 1
        and path["items"][0][0] == "re"
        and path["fill_opacity"] >= 0.95
        and _dark(path["fill"])
        and not path.get("layer")
    )


def _visible(page, box, chars, bars, log, paths, notes):
    if any(box.intersects(r) for r in notes):
        return False
    allowed = {b["seqno"] for b in bars}
    first = min(c.span["seqno"] for c in chars)
    for path in paths:
        if path["type"] == "clip" and box.intersects(path["scissor"]):
            return False
        # Белый фон листа с рамкой перед печатью формулы.
        if (
            path["type"] in ("f", "fs")
            and path["seqno"] < first
            and len(path["items"]) == 1
            and path["items"][0][0] == "re"
            and path["rect"].contains(box)
            and path["fill"] in ((1.0,), (1.0, 1.0, 1.0))
        ):
            allowed.add(path["seqno"])
            if path["type"] == "fs":
                allowed.add(path["seqno"] + 1)
    for c in chars:
        s = c.span
        if (
            s["type"] != 0
            or s["opacity"] < 0.95
            or s.get("layer")
            or not _dark(s["color"])
            or tuple(s["dir"]) != (1.0, 0.0)
            or s["wmode"] != 0
            or c.glyph <= 0
            or not box.contains(c.rect)
            or c.rect.width < 0.65
        ):
            return False
        allowed.add(s["seqno"])
    # Графические минусы, маски, снимки, дополнительные знаки и иные пометки.
    line_size = max(c.rect.height for c in chars)
    outer = box + (-1.25 * line_size, 0, 1.25 * line_size, 0)
    if any(i not in allowed and outer.intersects(b) for i, (_, b) in enumerate(log)):
        return False
    # В самом оттиске проверяем каждый символ, включая запятые, и обе черты.
    scale = 4
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=box, colorspace=fitz.csGRAY)
    pixels = pix.samples_mv
    for rect, bar in [(c.rect, False) for c in chars] + [(p["rect"], True) for p in bars]:
        x0, x1 = round(rect.x0 * scale) - pix.x, round(rect.x1 * scale) - pix.x
        y0, y1 = round(rect.y0 * scale) - pix.y, round(rect.y1 * scale) - pix.y
        if not (0 <= x0 < x1 <= pix.width and 0 <= y0 < y1 <= pix.height):
            return False
        ink = sum(v < 148 for y in range(y0, y1) for v in pixels[y * pix.stride + x0 : y * pix.stride + x1])
        area = (x1 - x0) * (y1 - y0)
        if (bar and ink < area * 0.65) or (not bar and not max(3, area * 0.009) <= ink <= area * 0.8):
            return False
    return True


def _font_key(name):
    return re.sub(r"[\s,-]", "", name.rsplit("+", 1)[-1]).casefold()


def _spaces(traces):
    # В PDF могут обозначить пробелом напечатанный знак, цифру или букву.
    return [
        _Letter(" ", glyph, fitz.Rect(box), span)
        for span in traces
        for c, glyph, _, box in span["chars"]
        if 0 <= c <= 0x10FFFF and chr(c).isspace() and glyph > 0
    ]


def _conflicting_glyph(page, chars, cache):
    # Таблица ToUnicode может назвать напечатанную девятку восьмёркой.
    # Проверяем только явный конфликт. У степени и растянутого корня
    # в математических шрифтах бывают отдельные варианты начертания.
    for c in chars:
        if c.char not in _SYMBOLS:
            continue
        key = _font_key(c.span["font"])
        if key not in cache:
            refs = {f[0] for f in page.get_fonts() if f[0] and _font_key(f[3]) == key}
            if len(refs) > 8:
                # Не считать конфликт разрешённым при второй проверке того же шрифта.
                cache[key] = None
                return True
            cache[key] = []
            for ref in refs:
                raw = page.parent.extract_font(ref)[-1]
                if not raw:
                    continue
                font = fitz.Font(fontbuffer=raw)
                cache[key].append({s: font.has_glyph(ord(s)) for s in _SYMBOLS})
        if cache[key] is None:
            return True
        for codes in cache[key]:
            if codes[c.char] != c.glyph and c.glyph in codes.values():
                return True
    return False


def _read(page, eq, letters, paths, log, notes, fonts, spaces):
    y, size = eq.y, eq.rect.height
    if not 7 <= size <= 24:
        return None
    baseline = sorted(
        (c for c in letters if abs(c.y - y) < 0.27 * size and tuple(c.span["dir"]) == (1.0, 0.0)),
        key=lambda c: c.x,
    )
    text = _run(baseline, size, 0.12)
    match = _LINE.fullmatch(text)
    if not match:
        return None
    radical, approx = baseline[text.index("√")], baseline[text.index("≈")]
    x0, x1 = radical.rect.x1, approx.rect.x0
    if not 0.25 * size < x1 - x0 < 11 * size:
        return None
    bars = [
        p
        for p in paths
        if _bar(p)
        and abs(p["rect"].x0 - x0) < 0.18 * size
        and 0 <= x1 - p["rect"].x1 <= 0.6 * size
        and 0.02 * size <= p["rect"].height < 0.15 * size
        and y - 2.2 * size <= p["rect"].y0 <= y + 0.15 * size
    ]
    if len(bars) != 2:
        return None
    top_bar, mid_bar = sorted((p["rect"] for p in bars), key=lambda r: r.y0)
    if (
        abs(mid_bar.y0 - y) > 0.2 * size
        or not 1.25 * size <= y - top_bar.y0 <= 2.2 * size
        or abs(top_bar.x1 - mid_bar.x1) > 0.15 * size
    ):
        return None
    # У растянутого корня нижняя часть знака выходит за текстовую рамку.
    ink = fitz.Rect(log[radical.span["seqno"]][1])
    if abs(ink.y0 - top_bar.y0) > 0.3 * size:
        return None
    area = fitz.Rect(
        baseline[0].rect.x0 - size * 0.6,
        min(top_bar.y0 - size * 0.1, ink.y0),
        baseline[-1].rect.x1 + size * 0.6,
        max(y + 1.49 * size, ink.y1),
    )
    if not page.rect.contains(area) or area.get_area() > 60000:
        return None
    chars = [c for c in letters if (c.x, c.y) in area]
    high = [c for c in chars if c.y < y - 0.27 * size]
    degree = [c for c in high if c.x < x0]
    if (
        len(degree) != 1
        or degree[0].char != "3"
        or abs(degree[0].rect.x0 - radical.rect.x0) > 0.35 * size
        or not 0.38 * size < degree[0].rect.height < 0.78 * size
        or not 0.5 * size < y - degree[0].y < 1.3 * size
    ):
        return None
    values = []
    for row, above in (
        ([c for c in high if c.x >= x0], True),
        ([c for c in chars if c.y > y + 0.27 * size], False),
    ):
        row.sort(key=lambda c: c.x)
        number = _run(row, size, 0.12)
        if not re.fullmatch(_NUM, number):
            return None
        upper = top_bar.y1 if above else mid_bar.y1
        lower = mid_bar.y0 if above else area.y1
        if (
            abs((row[0].rect.x0 + row[-1].rect.x1 - mid_bar.x0 - mid_bar.x1) / 2) > 0.18 * size
            or row[0].rect.x0 < mid_bar.x0 - 0.13 * size
            or row[-1].rect.x1 > mid_bar.x1 + 0.13 * size
            or any(abs(c.y - row[0].y) > 0.1 * size for c in row)
            or any(c.rect.y0 < upper or c.rect.y1 > lower for c in row)
        ):
            return None
        values.append(number)
    if (
        len(chars) != len(baseline) + 1 + sum(map(len, values))
        or not _visible(page, area, chars, bars, log, paths, notes)
        or _conflicting_glyph(page, chars + [s for s in spaces if s.rect.intersects(area)], fonts)
    ):
        return None
    original = page.get_text(clip=area).strip()
    if len(original) > 160 or Counter("".join(original.split())) != Counter(c.char for c in chars):
        return None
    result = _check(match[1], *values, match[2])
    if result:
        result.update(original=original, bbox=[round(v, 3) for v in area])
    return result


def inspect_page(page) -> list[dict]:
    """До 12 однозначных записей по порядку. Сопоставляется только напечатанная арифметика."""
    try:
        return _inspect(page)
    except (RuntimeError, ValueError, IndexError, KeyError, ArithmeticError):
        # Повреждённую разметку и недоступную страницу нельзя считать проверенными.
        return []


def _inspect(page):
    if page.rotation or not all(0 < v <= 7200 for v in (page.rect.width, page.rect.height)):
        return []
    traces = page.get_texttrace()
    if sum(len(s["chars"]) for s in traces) > 16000:
        return []
    chars = [
        _Letter(chr(c), glyph, fitz.Rect(box), s)
        for s in traces
        for c, glyph, _, box in s["chars"]
        if 0 <= c <= 0x10FFFF and not chr(c).isspace()
    ]
    if not any(c.char == "√" for c in chars):
        return []
    signs = sorted((c for c in chars if c.char == "="), key=lambda c: (c.y, c.x))
    if len(signs) > 96:
        return []
    paths = page.get_drawings(extended=True)
    log = page.get_bboxlog()
    if len(paths) > 4000 or len(log) > 20000:
        return []
    notes = [a.rect for a in page.annots()] + [w.rect for w in page.widgets()]
    out, fonts, spaces = [], {}, _spaces(traces)
    for eq in signs:
        if row := _read(page, eq, chars, paths, log, notes, fonts, spaces):
            out.append(row)
            if len(out) == _LIMIT:
                break
    return out
