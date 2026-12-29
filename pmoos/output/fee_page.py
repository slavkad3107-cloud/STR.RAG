"""Чтение двух листов платы по сетке семи граф без использования текста ответа."""
from __future__ import annotations

from collections import defaultdict
import re

from . import staff_review as sr
from ..pipeline import volume_tables as vt

_ERROR = ("Не удалось однозначно сверить таблицу платы и её продолжение. "
          "Проверьте титул, штампы, номер таблицы, семь граф и оба листа в исходном PDF.")
_TABLE = re.compile(r"Таблица\s+7\.5\.?", re.I)
_SECTION = re.compile(r"7\.4\.2\.?\s+Природоохранные платежи за размещение отходов", re.I)


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _one(items):
    values = list(items)
    _require(len(values) == 1)
    return values[0]


def _mid(record):
    return (record[1][1] + record[1][3]) / 2


def _text(records):
    return "\n".join(r[0].replace("œ", "–") for r in records)


def _box(rs):
    x, y, right, bottom = zip(*(r[1] for r in rs))
    return [min(x), min(y), max(right), max(bottom)]


def _rulings(page, start, end, *, columns=7, min_rows=2):
    """Находим границы по вертикалям, включая ячейки, объединённые в итогах."""
    groups = defaultdict(list)
    for shape in page.get_drawings():
        b = shape["rect"]
        if (0 < b.width < 1 and b.height > 9 and b.x0 > page.rect.width*.1
                and start < b.y0 < b.y1 < end and shape["type"] == "f"):
            _require(shape.get("fill") and max(shape["fill"]) < .5 and shape.get("fill_opacity") == 1)
            groups[round(b.y0, 1), round(b.y1, 1)].append((b.x0+b.x1)*.5)
    bands = [(top, bottom, sorted(xs)) for (top, bottom), xs in sorted(groups.items())]
    _require(min_rows <= len(bands) <= 120)
    if not bands:
        return []
    _require(all(0 <= b[0]-a[1] < 2 for a, b in zip(bands, bands[1:])))
    edges = bands[0][2]
    _require(len(edges) == columns+1 and all(b-a > 10 for a, b in zip(edges, edges[1:])))
    return bands


def _aligned(a, b):
    return len(a) == len(b) and all(abs(x-y) < 1 for x, y in zip(a, b))


def _numeric_visible(page, records, *, row_edges=()):
    """Проверяем каждый знак числа, включая узкие запятые и разделённые заливки."""
    import fitz
    traces = page.get_texttrace()
    clips = [g for g in page.get_drawings(extended=True) if g["type"] == "clip"]
    masks = [(i, fitz.Rect(b)) for i, (kind, b) in enumerate(page.get_bboxlog())
             if kind in {"fill-path", "fill-shade", "stroke-path", "fill-image"}]
    for text, box, _ in records:
        if not vt._F_VAL_RX.fullmatch(text) and not (row_edges and re.fullmatch(r"\d(?: \d+){5}", text)):
            continue
        printed = []
        bounds = fitz.Rect(box)
        for span in traces:
            if not bounds.intersects(span["bbox"]):
                continue
            for code, _, _, area in span["chars"]:
                char = chr(code).replace("\u00ad", "-")
                x, y, right, bottom = area
                if char.isspace() or ((x+right)/2, (y+bottom)/2) not in bounds:
                    continue
                _require(span["type"] == 0 and span["opacity"] == 1)
                printed.append((x, char))
                # Прямоугольник знака с отступом от рамки по вертикали.
                glyph = fitz.Rect(x+.08, y+.1, right-.08, bottom-.1)
                _require(not glyph.is_empty)
                for seq, mask in masks:
                    if seq <= span["seqno"] or not mask.intersects(glyph):
                        continue
                    # У шрифта в итогах перечня нижний край метрики заходит
                    # на проверенную горизонталь сетки на долю пункта.
                    _require(mask.width > 5 and 0 < mask.height < 1 and glyph.y1-mask.y0 < .35
                             and any(abs(y0-mask.y0) < .1 for y0 in row_edges))
        _require("".join(c for _, c in sorted(printed)) == "".join(text.split()))
        # На листах с табличной сеткой каждый clip, затрагивающий число,
        # должен быть сплошным прямоугольником, содержащим все знаки.
        band = bounds + (0, bounds.height*.2, 0, -bounds.height*.2)
        for g in clips:
            if band.intersects(g["scissor"]):
                _require(len(g["items"]) == 1 and g["items"][0][0] == "re" and g["scissor"].contains(band))


def _label_background(page, labels):
    """Проверяем и краску под текстом. Контраст всей строки не гарантирует видимость номера."""
    import fitz
    fields = []
    for _, box, _ in labels:
        rect = fitz.Rect(box)
        fields.append(rect + (0, rect.height*.20, 0, -rect.height*.20))
    for shape in page.get_drawings():
        if shape["type"] not in ("f", "fs"):
            continue
        b = shape["rect"]
        for field in fields:
            if not field.intersects(b):
                continue
            # Штатная белая подложка верхнего номера листа.
            _require(shape.get("fill") == (1., 1., 1.) and b.contains(field)
                     and len(shape["items"]) == 1 and shape["items"][0][0] == "re")
    for kind, box in page.get_bboxlog():
        if kind in {"fill-image", "fill-shade"}:
            _require(not any(field.intersects(box) for field in fields))


def _ruling_check(page, bands, body):
    """Горизонтали могут отсутствовать у таблицы только с вертикальными линиями."""
    import fitz
    left, right = bands[0][2][0], bands[0][2][-1]
    area = fitz.Rect(left-.5, bands[0][0]-.9, right+.5, bands[-1][1]+.9)
    text = [fitz.Rect(box) for _, box, _ in body]
    horizontal = False
    for shape in page.get_drawings():
        b = shape["rect"]
        if not (area.intersects(b) or any(t.intersects(b) for t in text)):
            continue
        if shape["type"] == "s" and b.contains(area):
            _require(len(shape["items"]) == 1 and shape["items"][0][0] == "re")
            continue
        # Нижний край окна с номером листа касается метрики первой строки.
        if (shape["type"] == "fs" and shape.get("fill") == (1., 1., 1.)
                and len(shape["items"]) == 1 and shape["items"][0][0] == "re"
                and b.x0 > .88*page.rect.width and b.y1 < .05*page.rect.height
                and b.y1 < bands[0][0]-.5
                and not any(b.intersects(t+(0, t.height*.2, 0, -t.height*.2)) for t in text)):
            continue
        if b.width < 1 and b.height < 1:
            continue
        _require(shape["type"] == "f" and len(shape["items"]) == 1 and shape["items"][0][0] == "re")
        if b.width > 1 and b.height > 1:
            # Плашка до текста тоже может сделать печать невидимой.
            _require(shape.get("fill") and min(shape["fill"]) == 1
                     and not any(t.intersects(b) for t in text)
                     and any(fitz.Rect(a+.5, top+.5, c-.5, end-.5).contains(b)
                             for top, end, xs in bands for a, c in zip(xs, xs[1:])))
        elif b.height < 1 and b.width > 5:
            _require(shape.get("fill") and max(shape["fill"]) < .5 and shape.get("fill_opacity") == 1)
            _require(any(abs(y-b.y0) < .25 or abs(y-b.y1) < .25 for band in bands for y in band[:2]))
            horizontal = True
    return horizontal


def _grid(page, records, start, end, header, edges):
    bands = _rulings(page, start, end)
    if edges is None:
        edges = bands[0][2]
    body = [r for r in records if r[1][2] > edges[0]-3 and start <= _mid(r) < end]
    sr._visible(page, body)
    _numeric_visible(page, body)
    title = [r for r in body if _mid(r) < bands[0][0]]
    _require(bool(title) == header)
    ordered, layout = list(title), []
    for i, (top, bottom, xs) in enumerate(bands):
        rs = [r for r in body if top < _mid(r) < bottom]
        _require(rs and _aligned([xs[0], xs[-1]], [edges[0], edges[-1]]))
        cells = [[] for _ in xs[1:]]
        for r in rs:
            x, _, right, _ = r[1]
            k = _one(j for j, (a, b) in enumerate(zip(xs, xs[1:])) if x > a-.8 and right < b+.8)
            cells[k].append(r)
        for cell in cells:
            cell.sort(key=_mid)
            _require(all(_mid(b)-_mid(a) > 4 for a, b in zip(cell, cell[1:])))
        lines = [r for cell in cells for r in cell]
        texts = [_text(cell) for cell in cells]
        if len(xs) == 8:
            _require(_aligned(xs, edges) and all(cells))
            if header and i == 0:
                kind = "header"
                _require(all(re.match(p, value, re.I) for p, value in zip(
                    (r"(?:N|№)", "Наименование", "Класс", "Количество|Масса", "Ставка", "Доп|Коэффициент",
                     "Платежи|Плата"), texts)))
            else:
                kind = "row"
                _require(re.fullmatch(r"[1-9]\d{0,3}", texts[0]) and re.fullmatch("[1-5]", texts[2]))
                _require(all(len(cell) == 1 and vt._F_VAL_RX.fullmatch(_text(cell)) for cell in cells[3:]))
        elif len(xs) == 2:
            kind = "section"
            _require(vt._F_SECTION_RX.match(_text(lines)) and len(lines) == 1)
        else:
            kind = "total"
            _require(len(xs) in (3, 4) and abs(xs[-2]-edges[-2]) < 1)
            _require(vt._F_TOTAL_RX.match(_text(lines)) and len(cells[-1]) == 1 and
                     vt._F_VAL_RX.fullmatch(texts[-1]))
        layout.append(dict(kind=kind, rect=[edges[0], top, edges[-1], bottom], fields=texts))
        ordered += lines
    _require(len(ordered) == len(body))
    return ordered, layout, edges, bands, _ruling_check(page, bands, body)


# Для поиска конкурирующей подписи учитываем и заголовки с текстом
# на той же строке. Подтверждение самой таблицы по сетке остаётся строгим.
_CANDIDATE = re.compile(
    r"^[^\S\n]*(?:Таблица|Табл\.|(?:Продолжение|Окончание|Конец|Продолж\.|Прод\.)\s*табл(?:ицы|\.)?)"
    r"\s*№?\s*0*7\s*\.\s*0*5(?!\d|[^\S\n]*\.[^\S\n]*\d)(?=$|[\s.,:–—-])", re.I | re.M)


def _find(doc):
    from ..ingest.loaders import decode_garbled_text
    for page in doc:
        raw = page.get_text()
        _require(len(raw) < 250000)
        for _ in _CANDIDATE.finditer(decode_garbled_text(raw)):
            yield page.number + 1


def _read(doc, pk, title):
    _require(isinstance(pk, str) and pk.isdecimal() and title["pk"] == pk)
    number = _one(_find(doc))
    _require(number < len(doc))
    chunks, hits, grid, sheets = [], [], [], []
    edges = None
    for n in (number, number+1):
        pg = doc[n-1]
        records = sr._records(pg)
        stamp = sr._stamp(records)
        _require(stamp and stamp[0] == title["code"] and stamp[1] > 0)
        _require(not sheets or stamp[1] == sheets[-1]+1)
        sheets.append(stamp[1])
        sr._visible(pg, records[:3])
        first = n == number
        if first:
            heading = _one(r for r in records if _SECTION.fullmatch(r[0]))
            caption = _one(r for r in records if _TABLE.fullmatch(r[0]))
            _require(_mid(heading) < _mid(caption))
            sr._visible(pg, [heading])
            start, end = _mid(caption), records[1][1][1]
            labels = [heading]
        else:
            follow = _one(r for r in records if re.match(r"7\.4\.3\.?\s", r[0]))
            sr._visible(pg, [follow])
            # В верхнем поле рамки может повторяться номер печатного листа.
            # Не включаем его в верхнюю строку продолжения.
            top = [r for r in records if r[1][0] > pg.rect.width*.88 and
                   r[1][3] < pg.rect.height*.045 and r[0].isdecimal()]
            _require(not top or (len(top) == 1 and top[0][0] == str(stamp[1]) and top[0][2]))
            start, end = 0, _mid(follow)
            records = [r for r in records if r not in top]
            labels = [follow]
        _label_background(pg, records[:3] + labels)
        lines, bands, edges, rulings, horizontal = _grid(pg, records, start, end, first, edges)
        for b in bands:
            if b["kind"] != "header":
                grid.append((n, b))
        shown = records[:3] + labels + lines
        hits.append(dict(page=n, sheet=stamp[1], size=list(pg.rect)[2:], lines=[r[0] for r in shown],
                         boxes=[r[1] for r in shown], rect=_box(lines), bands=rulings, horizontal=horizontal))
        chunks.append(dict(file="source.pdf", page_number=n, loc=f"стр. {n}", is_table=False, text=_text(lines)))
    tabs = vt.fee_tables(chunks, {pk: "source.pdf"})
    _require(set(tabs) == {(pk, vt.PER_C)})
    table = _one(tabs[pk, vt.PER_C])
    _require(not table["fee_parse_issue"] and table["table_no"] == "7.5")
    _require(len(grid) == len(table["items"]))
    for (n, b), item in zip(grid, table["items"]):
        _require(item["type"] == b["kind"] and item["page"] == n)
        if item["type"] == "row":
            _require([item["no"], item["class"], *item["vals"]] == [b["fields"][0], *b["fields"][2:]])
        if item["type"] == "total":
            _require(item["value"] == b["fields"][-1])
    _require(table["items"][-1]["type"] == "total" and
             re.search(r"за\s+период", table["items"][-1]["label"], re.I))
    _require(table["fee_review"]["checked"] and table["fee_review"]["totals"])
    return dict(pages=[number, number+1], sheets=sheets, table=table, title=title, hits=hits,
                marks=[dict(index=i, page=n, rect=b["rect"], kind=b["kind"], number=it.get("no"))
                       for i, ((n, b), it) in enumerate(zip(grid, table["items"]))])


def extract(doc, pk):
    """Читает открытый документ. Правки, выбор ставок и назначение ответа сюда не входят."""
    try:
        _require(not doc.is_repaired and not doc.needs_pass and 2 <= len(doc) <= 1500)
        return _read(doc, pk, sr._title(doc))
    except Exception as exc:
        raise ValueError(_ERROR) from exc
