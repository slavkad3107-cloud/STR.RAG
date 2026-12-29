"""Сверка строк демонтажа по одной таблице ООС. Плотность между строками не переносится."""
from __future__ import annotations

from collections import Counter
from decimal import Decimal, localcontext
import math
import re
import sys

from . import page_review

_ERROR = "Не удалось сверить объём и массу. Проверьте таблицу и единицы в оригинале PDF."
_NUM = r"[0-9]{1,12}(?:[.,][0-9]{1,9})?"
_NAME = r"Лом бетонных изделий,\s*отходы бетона в кусковой форме"
# Только распознавание напечатанной формы. Код не присваивается по названию отхода.
_CAPTION = re.compile(r"Таблица\s+([0-9]+(?:\.[0-9]+)*)\.?\s+" + _NAME +
                      r"\s*\(8\s*22\s*201\s*01\s*21\s*5\)", re.I)
_AMOUNT = re.compile(rf"({_NUM})(?:\s*\(плотность\s+({_NUM})\s*т\s*/\s*(?:куб\.\s*м|м[3³])\))?", re.I)
_TEXT = re.compile(r"Количество отходов «" + _NAME + r"» составит\s+(?:[-–—œ]\s+)?"
                   rf"({_NUM})\s*т\s*/\s*период\s*\(({_NUM})\s*м[3³]\s*/\s*период\)\.", re.I)
_HEADER = ["наименованиеконструктивныхэлементов", "видработ", "объем,м3", "количество,т"]


def matches_heading(number, title):
    """Та же форма и код отхода, что и при разборе строк PDF."""
    m = _CAPTION.fullmatch(f"Таблица {number}. {title}")
    return bool(m and m[1] == number)


def _check(ok):
    if not ok:
        raise ValueError(_ERROR)


def _decimal(value):
    _check(isinstance(value, str) and re.fullmatch(_NUM, value))
    return Decimal(value.replace(",", "."))


def _fmt(number):
    text = format(number, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def _row(raw, total):
    desc, work, volume, amount = raw
    _decimal(volume)
    if total:
        _check(work is None and re.fullmatch("итого отхода на объекте:?", desc, re.I))
        _decimal(amount)
        return dict(volume=volume, mass=amount)
    _check(0 < len(desc) <= 500 and re.match(r"демонтаж\s+\S", work, re.I) and len(work) <= 200)
    match = _AMOUNT.fullmatch(amount)
    _check(match)
    mass, density = match.groups()
    row = dict(element=desc.replace("œ", "–"), work=work, volume=volume, mass=mass,
               density=density, product=None, difference=None)
    if density is not None:
        _check(_decimal(density) > 0)
        # 12 целых + 9 дробных знаков на множитель. Сравнение без округления.
        with localcontext() as ctx:
            ctx.prec = 48
            product = _decimal(volume) * _decimal(density)
            row.update(product=_fmt(product), difference=_fmt(_decimal(mass) - product))
    return row


def _geometry(boxes, size, rows):
    """Проверяем все границы. Только подпись итога занимает две графы."""
    width, height = size
    _check(len(boxes) == len(rows) and all(type(v) in (float, int) and math.isfinite(v)
                                             and 0 < v <= 14400 for v in size))
    xs = [b[0] for b in boxes[0]] + [boxes[0][-1][2]]
    ys = [line[0][1] for line in boxes] + [boxes[-1][0][3]]
    for i, line in enumerate(boxes):
        _check(len(line) == len(rows[i]) == 4)
        for j, box in enumerate(line):
            if i == len(boxes)-1 and j == 1:
                _check(box is None and rows[i][j] is None)
                continue
            x, y, r, b = box
            stop = 2 if i == len(boxes)-1 and j == 0 else j+1
            _check(0 <= x < r <= width and 0 <= y < b <= height)
            _check(all(abs(a-z) <= 0.5 for a, z in zip(box, (xs[j], ys[i], xs[stop], ys[i+1]))))


def _report(t, page):
    match = _CAPTION.fullmatch(t["caption"])
    _check(match and t["start"] == page)
    rows, boxes, size = t["raw"], t["boxes"], t["page_size"]
    _check(3 <= len(rows) <= 52)
    _geometry(boxes, size, rows)
    _check(["".join(s.lower().split()).replace("ё", "е").replace("³", "3") for s in rows[0]] == _HEADER)
    data = [dict(_row(raw, i == len(rows)-1), cell_boxes=[b for b in boxes[i] if b])
            for i, raw in enumerate(rows[1:], 1)]
    total = data.pop()
    for key in ("volume", "mass"):
        amount = sum(_decimal(r[key]) for r in data)
        total["sum_" + key] = _fmt(amount)
        total[key + "_matches"] = amount == _decimal(total[key])
    stamp = t.get("stamp")
    mark, sheet = stamp or ("", None)
    if stamp:
        _check(re.fullmatch(r"[\w./–—-]{2,100}/ООС\d*", mark, re.I)
               and type(sheet) is int and 0 < sheet <= 99999)
    summary = None
    if t.get("summary"):
        quote, box = t["summary"]
        m = _TEXT.fullmatch(quote)
        x, y, r, b = box
        _check(m and 0 <= x < r <= size[0] and boxes[-1][-1][3] <= y < b <= size[1])
        summary = dict(mass=m[1], volume=m[2], box=box,
                       matches=(_decimal(m[1]) == _decimal(total["mass"])
                                and _decimal(m[2]) == _decimal(total["volume"])))
    return dict(number=match[1], caption=t["caption"], mark=mark, sheet=sheet, start=page,
                page_size=size, rows=data, total=total, summary=summary)


def analyze(raw, page):
    result = page_review.run(raw, page, "mass", _ERROR)
    try:
        tables = [_report(t, page) for t in result["tables"]]
        _check(len({t["number"] for t in tables}) == len(tables))
        return dict(pages=result["pages"], tables=tables)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(_ERROR) from exc


def _notes(page, records, t, grids):
    """Сверяем штамп и ближайшее пояснение отдельно от арифметики."""
    from . import staff_review as staff
    stamp = staff._stamp(records)
    if stamp:
        try:
            staff._visible(page, records[:3])
        except ValueError:
            stamp = None
    bottom = t["bbox"][3]
    limit = min([bottom + 110] + [g["bbox"][1] for g in grids if g["bbox"][1] > bottom])
    nearby = [r for r in records if bottom < (r[1][1]+r[1][3])/2 < limit]
    normalized = [" ".join(r[0].lower().split()) for r in nearby]
    if any(re.match(r"^(итого|всего|общий итог|сумма)\b", s)
           or re.search(r"\b(?:аннулирован\w*|неверно|вместо|исправлен\w*|для другого|в кг|в килограммах)\b", s)
           for s in normalized):
        return stamp, None
    # PDF может хранить даже соседние слова как самостоятельные надписи.
    # Вторая фраза о количестве или второй оборот «составит» делают связь спорной.
    joined = "".join("".join(s.split()) for s in normalized)
    if (joined.count("количествоотходов") != 1 or joined.count("составит") != 1
            or any(label in joined for label in ("итого", "всего", "общийитог", "сумма"))):
        return stamp, None
    starts = [i for i, s in enumerate(normalized) if s.startswith("количество отходов")]
    if len(starts) == 1:
        lines = nearby[starts[0]:starts[0]+2]
        text = " ".join(" ".join(row[0].split()) for row in lines)
        if (_TEXT.fullmatch(text) and lines[0][1][1] >= bottom
                and all(a[1][1] < b[1][1] <= a[1][3]+6 for a, b in zip(lines, lines[1:]))):
            try:
                staff._visible(page, lines)
                staff._standalone(page, records, lines)
                _ink(page, [r[1] for r in lines])
            except ValueError:
                return stamp, None
            left, top, right, base = zip(*(r[1] for r in lines))
            return stamp, (text, [min(left), min(top), max(right), max(base)])
    return stamp, None


def _ink(page, regions):
    """Проверяем также запятую. В текстовом слое возможны наложение и светлый оттиск."""
    import fitz
    bounds = [fitz.Rect(region) for region in regions]
    seen = []
    for span in page.get_texttrace():
        for code, _, _, box in span["chars"]:
            if not (48 <= code <= 57 or code in (44, 46)):
                continue
            x, y, r, b = box
            if not any(((x+r)/2, (y+b)/2) in rect for rect in bounds):
                continue
            _check(len(seen) < 1500)
            color = span["color"]
            _check(span["opacity"] >= .95 and span["type"] == 0 and
                   (color[3] >= .6 if len(color) == 4 else max(color) <= .4))
            _check(r-x > 0.8 and b-y >= 4)
            for l, top, right, base in seen:
                # Допустимая подстройка пар литер мала по сравнению с их шириной.
                if min(b, base) - max(y, top) > .4 * min(b-y, base-top):
                    _check(min(r, right) - max(x, l) <= .2 * min(r-x, right-l))
            seen.append(box)
            if code in (44, 46):
                clip = fitz.Rect(box)
                _check(clip.get_area() < 5000)
                pix = page.get_pixmap(matrix=fitz.Matrix(4, 4), colorspace=fitz.csGRAY, clip=clip)
                _check(sum(v < 130 for v in pix.samples) >= 3)


def _digits(page, table):
    """Каждой цифре в двух правых графах нужна одна ячейка, включая перенос плотности."""
    import fitz
    # Отдельный штрих перед цифрой может быть знаком минуса, поверх —
    # зачёркиванием. Рамку учитываем по рёбрам, а не по площади всей страницы.
    inner = [fitz.Rect(box) + (1, 1, -1, -1) for row in table["boxes"][1:] for box in row[2:]]
    _ink(page, inner)
    for path in page.get_drawings():
        margin = max(0.1, (path.get("width") or 0) / 2)
        rect = path["rect"]
        if path["type"] == "s" and len(path["items"]) == 1 and path["items"][0][0] == "re":
            interior = rect + (margin, margin, -margin, -margin)
            if all(interior.contains(cell) for cell in inner):
                continue
        bounds = rect + (-margin, -margin, margin, margin)
        _check(not any(bounds.intersects(cell) for cell in inner))
    data = page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
    glyphs = [(ch["c"], ch["bbox"]) for block in data["blocks"] for line in block.get("lines", [])
              for span in line["spans"] for ch in span["chars"] if ch["c"].isdecimal() or ch["c"] in ",."]
    for row, cells in zip(table["raw"][1:], table["boxes"][1:]):
        for value, (x, y, r, b) in zip(row[2:], cells[2:]):
            chars = [(s, bb) for s, bb in glyphs if x < (bb[0]+bb[2])/2 < r and y < (bb[1]+bb[3])/2 < b]
            _check("".join(c for c, _ in chars) == re.sub(r"[^\d.,]", "", value))
            _check(all(x <= l < right <= r and y-1 <= top < base <= b+1
                       for _, (l, top, right, base) in chars))


def extract(doc, page):
    from ..ingest import loaders
    from . import staff_review, waste_tables as grid
    _check(not doc.is_repaired and not doc.needs_pass and 1 <= page <= len(doc))
    pg = doc[page-1]
    if pg.rotation:
        return []
    grids = loaders.pdf_page_tables(pg, loaders.decode_garbled_text)
    numbers = Counter(m[1] for t in grids if (m := grid._NUMBER.match(t["caption"])))
    counts = grid._caption_counts(grid._outside(pg, grids))
    records = staff_review._records(pg)
    tables = []
    for t in grids:
        match = _CAPTION.fullmatch(t["caption"])
        if not (match and numbers[match[1]] == counts[match[1]] == 1 and t["ncol"] == 4
                and 3 <= len(t["rows"]) <= 52):
            continue
        try:
            boxes = [[None]*4 for _ in t["rows"]]
            for i, j, box in t["cells"]:
                _check(boxes[i][j] is None)
                boxes[i][j] = box
            stamp, summary = _notes(pg, records, t, grids)
            table = dict(start=page, caption=t["caption"], boxes=boxes, raw=t["rows"],
                         page_size=[pg.rect.width, pg.rect.height], stamp=stamp, summary=summary)
            _report(table, page)
            _digits(pg, table)
            if grid._visible(pg, t, outer_right=True, dark_text=True):
                tables.append(table)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            continue
    return tables


if __name__ == "__main__":
    import fitz
    with fitz.open(stream=sys.stdin.buffer.read(), filetype="pdf") as doc:
        page_review.emit(dict(pages=len(doc), tables=extract(doc, int(sys.argv[1]))))
