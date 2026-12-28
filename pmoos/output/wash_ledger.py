"""Перенос осадка от мойки из расчёта в перечень отходов и два итога.

Идентификация по разделу, коду, названию и сетке. Номер таблицы, номер
строки, печатные значения и разрыв между листами берутся из документа.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, localcontext
import math
import re

from . import fee_page as grid, staff_review as sr, wash_page as wp
from .fee_page import _aligned, _box, _mid, _one
from .wash_page import _check, _decimal

_SECTION = "5.2. Оценка класса опасности отходов проектируемого объекта на период реконструкции"
_CODE = "7 23 101 01 39 4"
_NAME = wp._SLUDGE + " " + wp._CODE + " (вид обращения – размещение)"
_UNIT = ("м3", "т")
_HEADER = ("№п.п.", "Наименование образующихся строительных отходов", "Код по ФККО",
           "Класс опасности (I-V)", "Количество (за весь период реконструкции)")


def _rule_check(page, bands, records):
    """Проверяем горизонтали, включая деление количества на м³ и т в шапке."""
    import fitz
    edges = bands[1][2]
    _check(len(edges) == 7)
    region = fitz.Rect(edges[0]-.28, bands[0][0]-.55, edges[-1]+.28, bands[-1][1]+.55)
    _check(not any(region.intersects(i["bbox"]) for i in page.get_image_info()))
    horizontal = []
    for shape in page.get_drawings():
        b = shape["rect"]
        pad = max(.01, (shape.get("width") or 0)/2)
        if not region.intersects(b+(-pad, -pad, pad, pad)):
            continue
        _check(len(shape["items"]) == 1 and shape["items"][0][0] == "re")
        if shape["type"] == "s":
            _check(pad <= .75 and (b+(pad, pad, -pad, -pad)).contains(region))
            continue
        if shape["type"] == "f" and shape.get("fill") and min(shape["fill"]) == 1:
            # Пустое поле внутри одной ячейки может быть закрашено. Не
            # принимаем такую заливку на тексте или на разделителях.
            _check(any(fitz.Rect(left+.5, top+.5, right-.5, end-.5).contains(b)
                       for top, end, xs in bands for left, right in zip(xs, xs[1:])))
            _check(not any(b.intersects(r[1]) for r in records))
            continue
        _check(shape["type"] == "f" and shape.get("fill") and max(shape["fill"]) < .5
               and shape.get("fill_opacity") == 1)
        if b.height < 1:
            if b.width > 5:
                horizontal.append((b.y0, b.x0, b.x1))
            else:
                _check(b.width < 1 and any(abs(x-b.x0) < .6 for x in edges)
                       and any(abs(top-b.y1) < .3 or abs(end-b.y0) < .3 for top, end, _ in bands))
        else:
            _check(b.width < 1 and any(abs(top-b.y0) < .15 and abs(end-b.y1) < .15
                   and any(abs(x-b.x0) < .4 for x in xs) for top, end, xs in bands))
    rows = [(bands[0][0]-.5, bands[0][2]), (bands[0][1], edges[-3:])]
    for i, (_, end, xs) in enumerate(bands[1:], 1):
        next_edges = bands[i+1][2] if i+1 < len(bands) else []
        rows.append((end, edges if len(next_edges) == 7 else xs))
    expected = [(y, x, r) for y, row in rows for x, r in zip(row, row[1:])]
    actual = sorted(horizontal, key=lambda a: (round(a[0], 1), a[1]))
    _check(len(actual) == len(expected) and all(_aligned(a, b) for a, b in zip(actual, expected)))


def _loc(hit, rect):
    return dict(page=hit["page"], sheet=hit["sheet"], rect=rect)


def _cells(records, xs):
    cells = [[] for _ in xs[1:]]
    for r in records:
        x, _, right, _ = r[1]
        j = _one(i for i, (a, b) in enumerate(zip(xs, xs[1:])) if x > a-.8 and right < b+.8)
        cells[j].append(r)
    _check(all(cells))
    for cell in cells:
        cell.sort(key=_mid)
        _check(all(_mid(r)-_mid(l) > 5 for l, r in zip(cell, cell[1:])))
    return cells


def _header(rs, edges, middle):
    lower = [r for r in rs if _mid(r) > middle and r[1][0] > edges[4]]
    cells = _cells([r for r in rs if r not in lower], edges[:5]+[edges[-1]])
    units = _cells(lower, edges[-3:])
    labels = [sr._join(r[0] for r in cell) for cell in cells]
    labels[0] = labels[0].replace(" ", "")
    _check(tuple(labels) == _HEADER and tuple(_one(c)[0] for c in units) == _UNIT)


def _read_hit(hit, title, first, previous):
    _check(set(hit) == {"page", "sheet", "size", "lines", "boxes", "bands"})
    w, h = hit["size"]
    _check(0 < w < h <= 3000)
    lines, boxes, bands = hit["lines"], hit["boxes"], hit["bands"]
    _check(3 <= len(bands) <= 120 and 16 < len(lines) == len(boxes) <= 1400)
    _check(lines[:4] == [title["code"], "Лист", str(hit["sheet"]), str(hit["sheet"])])
    _check(boxes[3][1] < .04*h and all(box[1] > .89*h for box in boxes[:3]))
    for x, y, right, bottom in boxes:
        _check(0 <= x < right <= w and 0 <= y < bottom <= h)
    _check(all(isinstance(t, str) and 0 < len(t) <= 320 for t in lines))
    edges = bands[1][2]
    _check(len(edges) == 7 and all(b-a > 10 for a, b in zip(edges, edges[1:])))
    _check(_aligned(bands[0][2], edges[:5]+[edges[-1]]))
    _check(previous is None or _aligned(previous, edges))
    for top, end, xs in bands:
        _check(.03*h < top < end < .95*h and 9 < end-top < 230)
        _check(all(math.isfinite(x) and 0 < x < w for x in xs))
    _check(all(0 <= b[0]-a[1] < 2 for a, b in zip(bands, bands[1:])))
    records = list(zip(lines[4:], boxes[4:]))
    intro = sorted((r for r in records if _mid(r) < bands[0][0]), key=_mid)
    caption = None
    if first:
        _check(5 <= len(intro) <= 10 and intro[0][0] == _SECTION)
        _check(all(_mid(b)-_mid(a) > 5 for a, b in zip(intro, intro[1:])))
        name = _one(r for r in intro if re.fullmatch(r"Таблица 5\.\d{1,3}\.?", r[0]))
        caption = name[0].split()[1].rstrip(".")
        i = intro.index(name)
        _check(sr._join(t for t, _ in intro[1:i]).endswith("представлен в таблице " + caption + "."))
        _check(sr._join(t for t, _ in intro[i+1:]).startswith("Перечень отходов, образующихся"))
    else:
        _check(not intro)
    header = [r for r in records if bands[0][0] <= _mid(r) < bands[1][1]]
    _header(header, edges, bands[0][1])
    head = _loc(hit, _box(intro+header))
    rows = []
    used = len(header) + len(intro)
    for top, end, xs in bands[2:]:
        rr = [r for r in records if top <= _mid(r) < end]
        used += len(rr)
        _check(_aligned(xs, edges) or _aligned(xs, [edges[0]]+edges[-3:]))
        fields = _cells(rr, xs)
        m3, mass = [_one(c)[0] for c in fields[-2:]]
        _check(all(re.fullmatch(r"(?:0|[1-9]\d{0,10})(?:,\d{1,8})?", val) for val in (m3, mass)))
        item = dict(_loc(hit, [xs[0], top, xs[-1], end]), mass=mass, m3=m3)
        if len(fields) == 3:
            item["label"] = _one(fields[0])[0]
        else:
            code = _one(fields[2])[0]
            _check(re.fullmatch(r"\d \d{2} \d{3} \d{2} \d{2} [45]", code))
            grade = _one(fields[3])[0]
            _check(grade == code[-1])
            name = sr._join(t for t, _ in fields[1])
            _check((code == _CODE) == (name == _NAME))
            item.update(number=_one(fields[0])[0], code=code, grade=grade)
        rows.append(item)
    _check(used == len(records))
    return caption, head, rows, edges


def _sum(total, parts):
    _check(parts)
    for key in ("mass", "m3"):
        expected = _decimal(total[key])
        actual = sum(_decimal(part[key]) for part in parts)
        total["sum_"+key] = format(actual, "f").replace(".", ",")
        total["status_"+key] = ("exact" if expected == actual else "rounded"
                                if actual.quantize(expected, rounding=ROUND_HALF_UP) == expected else "different")


def unpack(hits, data):
    _check(1 <= len(hits) <= 2)
    rows, totals, group = [], [], []
    edges, table, head = None, None, None
    for i, hit in enumerate(hits):
        n = hit["page"]
        _check(type(n) is int and data["pdf"] < n <= data["page_count"])
        _check(type(hit["sheet"]) is int and hit["sheet"] == n-data["pdf"]+data["sheet"])
        _check(not i or n == hits[i-1]["page"]+1)
        caption, header, entries, edges = _read_hit(hit, data["title"], not i, edges)
        if not i:
            table, head = caption, header
        for item in entries:
            _check(len(totals) < 3)
            if "label" not in item:
                _check(item["number"] == str(len(rows)+1) and item["grade"] == str(4+len(totals)))
                rows.append(item)
                group.append(item)
                continue
            _check(item["label"] == ("Итого 4-го класса опасности", "Итого 5-го класса опасности", "Итого:")[len(totals)])
            with localcontext() as ctx:
                ctx.prec = 48
                _sum(item, group if len(totals) < 2 else rows)
            group = []
            totals.append(item)
    _check(len(totals) == 3 and not group and len(set(r["code"] for r in rows)) == len(rows))
    row = _one(r for r in rows if r["code"] == _CODE)
    row.pop("grade")
    changes = [k for k in ("mass", "m3") if _decimal(row[k]) != _decimal(data[k])]
    return dict(table=table, count=len(rows), hits=hits, head=head, row=row, totals=totals, changes=changes)


def _find(doc):
    from ..ingest.loaders import decode_garbled_text
    for page in doc:
        raw = page.get_text()
        _check(len(raw) < 250000)
        if _SECTION in " ".join(decode_garbled_text(raw).split()):
            yield page.number+1


def _hit(page, title, first):
    records = sr._records(page)
    stamp = sr._stamp(records)
    _check(stamp and stamp[0] == title["code"] and stamp[1] > 0)
    top = _one(r for r in records if r[1][1] < page.rect.height*.04 and r[0].isdecimal())
    _check(top[0] == str(stamp[1]) and top[2])
    start = _mid(_one(r for r in records if r[0] == _SECTION))-.1 if first else _mid(top)+1
    later = [r for r in records if r[0].startswith("5.3. ") and _mid(r) > start]
    end = _mid(_one(later)) if later else records[1][1][1]
    if later:
        sr._visible(page, later)
    bands = grid._rulings(page, start, end, columns=5)
    _check(len(bands) >= 3)
    rows = [r for r in records if start <= _mid(r) < end and r[1][2] > page.rect.width*.08]
    _rule_check(page, bands, rows)
    chosen = records[:3] + [top] + rows
    wp._legible(page, records, chosen[:4])
    # В длинном названии объекта начало строки вплотную к левой
    # рамке. Для него контролируем заливку по тексту и весь текст в
    # PDFium, а контур рамки проверяем по внутренней полосе.
    checked = []
    for t, box, visible in rows:
        if first and _mid((t, box)) < bands[0][0] and box[0] < bands[0][2][0]-2:
            box = [box[0]+1, *box[1:]]
        checked.append((t, box, visible))
    sr._visible(page, checked)
    grid._numeric_visible(page, rows, row_edges=[b[1] for b in bands])
    return dict(page=page.number+1, sheet=stamp[1], size=list(page.rect)[2:],
                lines=[r[0] for r in chosen], boxes=[r[1] for r in chosen], bands=bands)


def extract(doc, data):
    n = _one(_find(doc))
    first = _hit(doc[n-1], data["title"], True)
    hits = [first]
    if "Итого:" not in first["lines"]:
        _check(n < len(doc))
        hits.append(_hit(doc[n], data["title"], False))
    return unpack(hits, data)


def validate(result, data):
    if not result:
        return None
    clean = unpack(result["hits"], data)
    _check(set(result) == set(clean) and all(type(result[k]) is type(v) and result[k] == v for k, v in clean.items()))
    return clean


def _visible_grid(image, hit):
    """Проверяем непрерывность сетки на том самом изображении, которое увидит специалист."""
    w, h = hit["size"]
    sx, sy = image.width/w, image.height/h
    _check(min(sx, sy) >= 1.5)
    ink = image.convert("L").point(lambda x: 255 if x < 190 else 0)

    def edge(x, y, right, bottom, axis):
        strip = ink.crop((round(x*sx), round(y*sy), round(right*sx), round(bottom*sy)))
        projection = strip.getprojection()[axis]
        _check(len(projection) > 5 and all(projection))

    bands = hit["bands"]
    for i, (top, bottom, xs) in enumerate(bands):
        for x in xs:
            edge(x-1, top+1, x+1, bottom-1, 1)
        if not i:
            edge(xs[0]+1, top-1.3, xs[-1]-1, top+.8, 0)
        left = xs[-2] if not i else xs[0]
        edge(left+1, bottom-.8, xs[-1]-1, bottom+1.3, 0)
    return ink


def _visible_numbers(pdf, hit, ink):
    """Проверяем каждый знак чисел и кода по собственным координатам PDFium."""
    from contextlib import closing
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING
    sx, sy = ink.width/hit["size"][0], ink.height/hit["size"][1]
    numeric = [(s.replace(" ", ""), box) for s, box in zip(hit["lines"][4:], hit["boxes"][4:])
               if re.fullmatch(r"\d[\d ,]*", s)]
    with closing(pdf[hit["page"]-1]) as page, closing(page.get_textpage()) as text:
        height = page.get_height()
        count = text.count_chars()
        _check(0 < count <= 20000)
        # У частично закрашенной запятой иногда остаются следы краски
        # сразу на двух краях. Проверяем и наложенные на знак фигуры.
        paths = []
        bands = hit["bands"]
        left, right = bands[0][2][0], bands[0][2][-1]
        for obj in page.get_objects(filter=[FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING]):
            x, y, r, b = obj.get_bounds()
            # Внешняя рамка уже проверена как контур вокруг всей таблицы.
            if x < left and r > right and height-b < bands[0][0] and height-y > bands[-1][1]:
                continue
            paths.append((x, height-b, r, height-y))
            _check(len(paths) <= 5000)
        glyphs = []
        for i in range(count):
            x, y, r, b = text.get_charbox(i)
            if r-x > .15 and b-y > .15:
                glyphs.append((x, height-b, r, height-y))
        for value, (x, y, r, b) in numeric:
            digits = [(l, t, u, v) for l, t, u, v in glyphs if x < (l+u)/2 < r and y < (t+v)/2 < b]
            _check(len(digits) == len(value))
            for l, t, u, v in digits:
                _check(x-1 < l < u < r+1 and y-1 < t < v < b+1)
                _check(not any(x0 < u and x1 > l and y0 < v and y1 > t for x0, y0, x1, y1 in paths))
                mark = ink.crop((round(l*sx), round(t*sy), round(u*sx), round(v*sy)))
                _check(mark.width >= 2 and mark.height >= 2 and mark.getbbox())
                left, top, right, bottom = mark.getbbox()
                _check(bottom-top >= mark.height*.55 and right-left >= mark.width*.45)


def render(raw, data, compare):
    import base64
    from contextlib import closing
    from io import BytesIO
    from PIL import Image
    import pypdfium2 as pdfium
    from . import fee_review as fee, source_page
    ledger = data.get("ledger")
    if not ledger:
        return None
    fee._verify(raw, dict(title=data["title"], page_count=data["page_count"], hits=ledger["hits"]), compare)
    hits = []
    with closing(pdfium.PdfDocument(raw)) as pdf:
        for hit in ledger["hits"]:
            count, image = source_page._render(raw, hit["page"])
            _check(count == data["page_count"])
            with Image.open(BytesIO(base64.b64decode(image.split(",", 1)[1]))) as frame:
                ink = _visible_grid(frame, hit)
                _visible_numbers(pdf, hit, ink)
            hits.append(dict(page=hit["page"], sheet=hit["sheet"], size=hit["size"], image=image))
    return dict(ledger, hits=hits)
