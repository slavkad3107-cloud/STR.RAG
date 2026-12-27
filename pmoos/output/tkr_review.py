"""Пять граф одной позиции разборки бортового камня на открытом листе ТКР.АД."""
from __future__ import annotations

from collections import Counter
import math
import re
import sys

from . import page_review

_ERROR = ("Не удалось однозначно прочитать позицию разборки бортового камня. "
          "Сверьте пять граф, титул и штамп на исходном листе ТКР.АД вручную.")
_HEADER = ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во", "Примечание"]
_WORK = re.compile(r"(?:разборка|демонтаж) (?:бетонн(?:ых|ого) )?бортов(?:ого камня|ых камней)\b", re.I)
_AMOUNT = r"(?:0|[1-9][0-9]{0,8})(?:[.,][0-9]{1,6})?"
_NOTE = re.compile(r"(?:Справочная масса *= *|Вес 1 шт\.? )(" + _AMOUNT + r") *т", re.I)


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _check(t, page):
    """Проверка результата на обеих сторонах границы процесса PDF."""
    _require(t["start"] == page and type(t["start"]) is int and t["header"] == _HEADER)
    _require(type(t["sheet"]) is int and 0 < t["sheet"] <= 99999)
    pk = t["pk"]
    _require(re.fullmatch(r"[1-9][0-9]?", pk))
    _require(re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}\." + pk, t["volume"]))
    _require(re.fullmatch(r"[\w./–—-]{2,95}[-–—]П[-–—]" + pk + r"/ТКР\.АД[-–—]ВР[1-9][0-9]{0,3}", t["mark"]))
    _require(5 < len(t["object"]) <= 900 and re.fullmatch(r"«[^«»\n]+»", t["object"]))
    _require(re.fullmatch(r"[1-9][0-9]{0,3}(?:\.[0-9]{1,4}){1,5}", t["position"]))
    work = t["work"]
    _require(len(work) <= 900 and _WORK.match(work)
             and not re.search(r"\b(?:кроме|без демонтажа|не|итого|(?:установ|монтаж|замен|отмен|исключ|"
                               r"аннулир|отказ|снят|зач[её]рк|удал|прекращ|корректиров)\w*)\b", work, re.I))
    _require(re.fullmatch(r"(?:п\.?м\.?|пог\. м|м)/т", t["unit"], re.I))
    m = _NOTE.fullmatch(t["note"])
    _require(m and re.fullmatch(_AMOUNT + "/" + _AMOUNT, t["quantity"]))
    _require(all(any(c in "123456789" for c in v) for v in [*t["quantity"].split("/"), m[1]]))
    width, height = t["page_size"]
    boxes = t["cell_boxes"]
    _require(len(boxes) == 5)
    numbers = [width, height, *t["stamp_box"], *(n for rect in boxes for n in rect)]
    _require(all(type(n) in (float, int) and math.isfinite(n) for n in numbers))
    for j, (left, top, right, bottom) in enumerate(boxes):
        _require(0 <= left < right <= width <= 6000 and 0 <= top < bottom <= height <= 6000)
        _require(top == boxes[0][1] and bottom == boxes[0][3] and (not j or boxes[j-1][2] == left))
    x, y, r, b = t["stamp_box"]
    _require(0 <= x < r <= width and boxes[0][3] < y < b <= height)


def analyze(raw, page, name=""):
    from ..pipeline.volnum import volume_numbers
    result = page_review.run(raw, page, "tkr", _ERROR)
    try:
        table, = result["tables"]
        _check(table, page)
        nums = volume_numbers(name.replace("\\", "/").split("/")[-1])
        _require(not nums or nums == [table["volume"]])
        return result
    except (ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
        raise ValueError(_ERROR) from exc


def _bands(page):
    """Ищем смежные границы самой ведомости. Внешняя сетка может включать и штамп."""
    lines = []
    for shape in page.get_drawings():
        if (shape["type"] == "f" and not shape.get("layer") and shape["fill_opacity"] >= .95
                and shape["fill"] and max(shape["fill"]) < .35
                and len(shape["items"]) == 1 and shape["items"][0][0] == "re"):
            lines.append(shape["rect"])
    _require(len(lines) <= 3000)
    horizontal = sorted((b for b in lines if 0 < b.height <= 1.5 and b.width > page.rect.width*.55),
                        key=lambda r: r.y0)
    vertical = [b for b in lines if 0 < b.width <= 1.5 and b.height > 6]
    for top, bottom in zip(horizontal, horizontal[1:]):
        if not (abs(top.x0-bottom.x0) < .6 and abs(top.x1-bottom.x1) < .6):
            continue
        xs = sorted((v.x0+v.x1)/2 for v in vertical if abs(v.y0-top.y1) < .45
                    and abs(v.y1-bottom.y0) < .45 and top.x0 <= v.x0 and v.x1 <= top.x1+.1)
        if (len(xs) == 6 and xs[0]-top.x0 <= .8 and top.x1-xs[-1] <= .8
                and all(b-a > 8 for a, b in zip(xs, xs[1:]))):
            yield xs, (top.y0+top.y1)/2, (bottom.y0+bottom.y1)/2


def _borders(pg, cells):
    """Граница в командах рисования может быть закрашена в готовом листе."""
    import fitz
    x, y = cells[0][:2]
    r, b = cells[-1][2:]
    area = fitz.Rect(x-1, y-1, r+1, b+1)
    _require(area.get_area() < 450000 and pg.rect.contains(area))
    # Дополнительная черта (в том числе незалитый штрих) делит
    # исходную графу, хотя все шесть прежних осей ещё видны.
    for path in pg.get_drawings():
        s = path["rect"]
        if s.y0 <= y+1 and s.y1 >= b-1 and s.width <= 2:
            _require(not any(left+1 < s.x0 and s.x1 < right-1 for left, _, right, _ in cells))
        if y+1 < s.y0 and s.y1 < b-1 and s.height <= 2:
            _require(not any(s.x0 <= left+1 and s.x1 >= right-1 for left, _, right, _ in cells))
    scale = 4
    px = pg.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=area, colorspace=fitz.csGRAY)
    samples = px.samples

    def dark(i, j):
        return samples[(j-px.y)*px.stride+i-px.x] < 160

    for axis in [c[0] for c in cells] + [r]:
        i = round(axis*scale)
        _require(all(any(dark(k, j) for k in range(i-2, i+2))
                     for j in range(round(y*scale)+2, round(b*scale)-2)))
    for axis in (y, b):
        j = round(axis*scale)
        _require(all(any(dark(i, k) for k in range(j-2, j+2))
                     for i in range(round(x*scale)+2, round(r*scale)-2)))


def _cells(words, boxes):
    xs = [r[0] for r in boxes] + [boxes[-1][2]]
    top, bottom = boxes[0][1], boxes[0][3]
    cols = [[] for _ in range(5)]
    for x, y, r, b, text, *_ in words:
        if not top < (y+b)/2 < bottom or not xs[0] < (x+r)/2 < xs[-1]:
            continue
        col, = [j for j in range(5) if xs[j] < x and r < xs[j+1]]
        _require(top <= y+.5 and b <= bottom+.5)
        cols[col].append((y, x, text))
    return [" ".join(s for _, _, s in sorted(col, key=lambda a: (round(a[0]/2), a[1]))) for col in cols]


def _letters(page, boxes, expected, *, framed=False):
    """У оттиска не должно быть скрытых дублей и перечёркиваний.

    В штампе под печатным текстом встречается фон-картинка. Важен порядок
    рисования. У строки ведомости фоновые изображения не допускаются.
    """
    import fitz
    from .mass_review import _ink
    trace, log = page.get_texttrace(), page.get_bboxlog()
    _require(len(trace) <= 6000 and len(log) <= 9000)
    for box, value in zip(boxes, expected):
        area = fitz.Rect(box)
        chars, seen = [], []
        for span in trace:
            if not area.intersects(span["bbox"]):
                continue
            for code, _, _, rect in span["chars"]:
                x, y, r, b = rect
                if chr(code).isspace() or ((x+r)/2, (y+b)/2) not in area:
                    continue
                _require(span["type"] == 0 and not span.get("layer") and span["opacity"] >= .95
                         and tuple(span["dir"]) == (1., 0.) and max(span["color"]) <= .4)
                _require(r-x > .5 and b-y >= 4 and len(chars) < 1200)
                band = fitz.Rect(x+.12*(r-x), y+.15*(b-y), r-.12*(r-x), b-.08*(b-y))
                _require(area.contains(band) and not any(band.intersects(other) for other in seen))
                seen.append(band)
                chars.append(chr(code))
                for seq, (kind, bounds) in enumerate(log):
                    if kind.endswith("text") or not band.intersects(bounds):
                        continue
                    _require(seq < span["seqno"] and kind != "stroke-path"
                             and (framed or (kind == "fill-path" and fitz.Rect(bounds).contains(area))))
        _require(Counter(chars) == Counter("".join(value.split())))
    _ink(page, boxes)


def _identity(doc, pg, header_top):
    from .staff_review import _records, _title, _visible
    title = _title(doc, "ТКР.АД")
    # У поддерживаемой формы два согласованных титула. Повреждение
    # второго (например, исчез номер тома) не должно выглядеть как один.
    _require(title["count"] == 2)
    rows = _records(pg)
    w, h = pg.rect.width, pg.rect.height
    # Внизу справа предусмотрены только шифр, «Лист» и его номер.
    stamp = [r for r in rows if r[1][0] > w*.4 and r[1][1] > h*.92]
    mark, label, sheet = sorted(stamp, key=lambda r: r[1][0])
    if not label[0].casefold() == "лист":
        label, sheet = sheet, label
    _require(label[0].casefold() == "лист" and label[1][0] > w*.85
             and label[1][1] < sheet[1][1] and label[1][0] < (sheet[1][0]+sheet[1][2])/2 < label[1][2]
             and re.fullmatch(r"[1-9]\d{0,4}", sheet[0]) and all(r[2] for r in stamp))
    _require(re.fullmatch(re.escape(title["code"]) + r"[-–—]ВР[1-9]\d{0,3}", mark[0])
             and mark[1][2] < label[1][0])
    heading = [r for r in rows if r[1][3] <= header_top and r[1][0] >= w*.10]
    heading.sort(key=lambda r:r[1][1])
    text = " ".join(" ".join(r[0] for r in heading).split())
    _require(text.startswith("Объект: ") and all(r[2] for r in heading))
    name = text.removeprefix("Объект: ")
    _letters(pg, [r[1] for r in stamp+heading], [r[0] for r in stamp+heading], framed=True)
    for i in range(title["count"]):
        cover = doc[i]
        records = _records(cover)
        parts = [r for r in records if re.search(r"пусковой комплекс", r[0], re.I)]
        _require(len(parts) == 1 and re.fullmatch(r"Часть +" + title["pk"] +
                 r"\. +[IVX]+ +пусковой комплекс", parts[0][0], re.I))
        start, = [j for j, r in enumerate(records) if r[0].startswith("«")]
        end, = [j for j, r in enumerate(records) if r[0].endswith("»") and j >= start]
        project = records[start:end+1]
        _require(" ".join(" ".join(r[0] for r in project).split()) == name)
        _visible(cover, project)
    stamp_box = [min(r[1][0] for r in stamp), min(r[1][1] for r in stamp),
                 max(r[1][2] for r in stamp), max(r[1][3] for r in stamp)]
    return dict(pk=title["pk"], volume=title["token"], object=name, mark=mark[0],
                sheet=int(sheet[0]), stamp_box=stamp_box)


def extract(doc, page):
    try:
        _require(type(page) is int and 1 < page <= len(doc))
        pg = doc[page-1]
        _require(not pg.rotation and not pg.first_annot and not pg.first_widget)
        words = pg.get_text("words")
        _require(10 <= len(words) <= 6000)
        # Не пропускаем конкурирующую позицию, даже если у неё повреждена разметка.
        target, = [w for w in words if w[4].casefold() in ("бортового", "бортовых")]
        header, row = [], []
        for xs, y, b in _bands(pg):
            boxes = [[x, y, r, b] for x, r in zip(xs, xs[1:])]
            if y < (target[1]+target[3])/2 < b:
                row.append(boxes)
            elif any(w[4] == "Примечание" and y < w[1] < b for w in words):
                header.append(boxes)
        head, = header
        cells, = row
        _require(head[0][3] <= cells[0][1] and all(abs(a[0]-z[0]) < .5 and abs(a[2]-z[2]) < .5
                                                for a, z in zip(head, cells)))
        columns = _cells(words, head)
        values = _cells(words, cells)
        _require(columns == _HEADER and _WORK.match(values[1]))
        _require(sum(w[4].rstrip(".") == values[0] and cells[0][0] < (w[0]+w[2])/2 < cells[0][2]
                     for w in words) == 1)
        _borders(pg, head)
        _borders(pg, cells)
        _letters(pg, head+cells, columns+values)
        t = dict(start=page, header=columns, position=values[0], work=values[1], unit=values[2],
                 quantity=values[3], note=values[4], cell_boxes=cells,
                 page_size=[pg.rect.width, pg.rect.height], **_identity(doc, pg, head[0][1]))
        _check(t, page)
        return [t]
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, AttributeError, RuntimeError):
        return []


if __name__ == "__main__":
    import fitz
    with fitz.open(stream=sys.stdin.buffer.read(), filetype="pdf") as doc:
        page_review.emit(dict(pages=len(doc), tables=extract(doc, int(sys.argv[1]))))
