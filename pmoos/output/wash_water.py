"""Сверка с таблицей показателей воды. Вход и выход — группы столбцов."""
from __future__ import annotations

import re

from . import wash_page as wp, staff_review as sr
from .fee_page import _aligned, _box, _mid, _rulings

_TASK = "4.1. Водопотребление и водоотведение на период реконструкции"
_LABEL = "Таблица 4.1."
_HEAD = "Характеристики очистной установки мойки колес автотранспорта"
_FLOW = "установкой «Мойдодыр» с замкнутой циркуляцией воды, производительностью "
_AFTER = ("В результате зачистки емкости установки мойки колес образуются отходы «осадок (шлам) "
          "механической очистки нефтесодержащих сточных вод, содержащий нефтепродукты в количестве "
          "менее 15 %, обводненный» (7 23 101 01 39 4). Расчет объемов образования отходов представлен в "
          "разделе 5 данного тома.")
_KEYS = ("flow", "suspended_in", "suspended_out", "oil_in", "oil_out")


def _check(ok):
    if not ok:
        raise ValueError("Не удалось однозначно сверить таблицу 4.1. Проверьте раздел водоотведения вручную.")


def _values(text):
    section, start, action, flow, label, title, caption, incoming, outgoing, *other = text
    _check(start.endswith("на графической части). Для предотвращения загрязнения при-"))
    _check(action == "легающих улиц на выезде со строительной площадки организуется мойка колес автотранспорта")
    _check(section == _TASK and label == _LABEL and title == _HEAD)
    rate, = wp._values(re.escape(_FLOW) + wp._NUM + r" м[3³]/час\. Сточ-", flow)
    _check(wp._decimal(rate) > 0)
    _check(caption == "Концентрации загрязняющих веществ на входе и выходе очистной установки, мг/л")
    _check(incoming == "на входе")
    humidity, = wp._values(r"на выходе \(влажность " + wp._NUM + r"%\)", outgoing)
    _check(wp._decimal(humidity) <= 100)
    _check([v.lower() for v in other[:4]] == ["взвеш. вещества", "нефтепр."]*2)
    a, b, c, d = (wp._values(wp._NUM, v)[0] for v in other[4:8])
    _check(sr._join(other[8:]) == _AFTER)
    # В 4.1 вещества идут парами внутри входа и выхода. В 5.1 у
    # каждого вещества подряд указаны два предела. Не путать одинаковые числа.
    return dict(flow=rate, humidity=humidity, limits=[a, c, b, d])


def _clear_grid(page, bands):
    """Кроме исходных чёрных границ внутри сетки не должно быть других фигур."""
    import fitz
    xs = bands[-1][2]
    region = fitz.Rect(xs[0]-1, bands[0][0]-1, xs[-1]+1, bands[-1][1]+1)
    borders = [bands[0][0]-.25] + [bottom+.25 for _, bottom, _ in bands]
    horizontals = [[] for _ in borders]
    for g in page.get_drawings():
        b = g["rect"]
        pad = max(.05, float(g.get("width") or 0) / 2)
        if not region.intersects(b + (-pad, -pad, pad, pad)):
            continue
        _check(len(g["items"]) == 1 and g["items"][0][0] == "re")
        if g["type"] == "s":
            _check((b+(2, 2, -2, -2)).contains(region) and g["width"] <= 1.5)
            continue
        _check(g["type"] == "f" and g["fill"] and max(g["fill"]) < .5 and g["fill_opacity"] == 1)
        if b.height < 1:
            i = wp._one(i for i, y in enumerate(borders) if abs(y-(b.y0+b.y1)/2) < .7)
            horizontals[i].append((b.x0, b.x1))
        else:
            _check(b.width < 1 and any(abs(b.y0-top) < .3 and abs(b.y1-bottom) < .3
                   and any(abs((b.x0+b.x1)/2-x) < .3 for x in edges) for top, bottom, edges in bands))
    for segments in horizontals:
        last = xs[0]
        for x, right in sorted(segments):
            _check(x-last < .3)
            last = max(last, right)
        _check(last >= xs[-1]-.3)
    _check(not any(region.intersects(im["bbox"]) for im in page.get_image_info()))


def _check_region(page, records, selected):
    """PDF может допечатать знак вплотную к строке, отдельным текстовым блоком."""
    import fitz
    x, _, right, _ = page.rect
    for row in selected:
        _, top, _, bottom = row[1]
        inset = (bottom-top)*.25
        line = fitz.Rect(x+page.rect.width*.08, top+inset, right, bottom-inset)
        _check(not any(line.intersects(r[1]) for r in records if r not in selected))


def _grid(page, rows, header, end):
    bands = _rulings(page, _mid(header), _mid(end), columns=1)
    _check([len(xs) for _, _, xs in bands] == [2, 3, 5, 5])
    table = bands[-1][2]
    _check(_aligned(bands[0][2], table[::4]) and _aligned(bands[1][2], table[::2])
           and _aligned(bands[2][2], table))
    _check(all(r-l > page.rect.width*.08 for l, r in zip(table, table[1:])))
    _clear_grid(page, bands)
    pos = 0
    for top, bottom, edges in bands:
        for left, right in zip(edges, edges[1:]):
            s, box, _ = rows[pos]
            x, y, x1, y1 = box
            _check(left < x < x1 < right and abs((x+x1)-(left+right)) < 14)
            _check(abs((top+bottom)-(y+y1)) < 5)
            pos += 1
    _check(pos == len(rows))


def _find(doc):
    from ..ingest.loaders import decode_garbled_text
    for page in doc:
        raw = page.get_text()
        _check(len(raw) < 250000)
        if "4.1" in raw and _LABEL in (" ".join(s.split()) for s in decode_garbled_text(raw).splitlines()):
            yield page.number + 1


def unpack(title, hit, count):
    _check(set(hit) == {"page", "sheet", "size", "lines", "boxes"})
    page, sheet = hit["page"], hit["sheet"]
    _check(type(page) is int and 2 < page <= count and type(sheet) is int and sheet > 0)
    lines, boxes = hit["lines"], hit["boxes"]
    _check(len(lines) == len(boxes) == 25 and all(type(s) is str and 0 < len(s) < 320 for s in lines))
    _check(lines[:4] == [title["code"], "Лист", str(sheet), str(sheet)])
    width, height = hit["size"]
    _check(0 < width < height < 3000)
    for x, y, right, bottom in boxes:
        _check(0 <= x < right <= width and 0 <= y < bottom <= height)
    _check(boxes[3][1] < .04*height and all(box[1] > .89*height for box in boxes[:3]))
    for box in boxes[4:]:
        _check(4 < box[3]-box[1] < 30 and box[0] > width*.05 and box[3] < height*.95)
    def row(lo, hi):
        group = boxes[lo:hi]
        _check(max(b[1] for b in group)-min(b[1] for b in group) < 2)
        _check(all(l[2] < r[0] for l, r in zip(group, group[1:])))
    row(11, 13)
    row(13, 17)
    row(17, 21)
    for header, value in zip(boxes[13:17], boxes[17:21]):
        _check(abs(header[0]+header[2]-value[0]-value[2]) < 12)
    indices = [4, 5, 6, 7, 8, 9, 10, 11, 13, 17, 21, 22, 23, 24]
    _check(all(boxes[i][1] < boxes[j][1] for i, j in zip(indices, indices[1:])))
    return dict(_values(lines[4:]), pdf=page, sheet=sheet, hit=hit)


def extract(doc, volume):
    title = sr._title(doc)
    _check(title["token"] == volume)
    number = wp._one(_find(doc))
    page = doc[number-1]
    records = sr._records(page)
    code, sheet = sr._stamp(records) or ("", 0)
    _check(code == title["code"] and sheet > 0)
    label = wp._one(r for r in records if r[1][1] < page.rect.height*.04 and r[1][0] > page.rect.width*.8)
    section = wp._one(r for r in records if r[0] == _TASK)
    flow = wp._one(r for r in records if r[0].startswith(_FLOW))
    rows = wp._pick(records, _LABEL, 17)
    i = records.index(flow)
    chosen = records[:3] + [label, section] + records[i-2:i+1] + rows
    _check_region(page, records, chosen[4:])
    wp._legible(page, records, chosen)
    _grid(page, rows[2:13], rows[1], rows[13])
    hit = dict(page=number, sheet=sheet, size=list(page.rect)[2:],
               lines=[r[0] for r in chosen], boxes=[r[1] for r in chosen])
    return unpack(title, hit, len(doc))


def _changes(data, water):
    left = [data["flow"], *data["limits"]]
    right = [water["flow"], *water["limits"]]
    return [key for key, a, b in zip(_KEYS, left, right) if wp._decimal(a) != wp._decimal(b)]


def validate(result, data):
    if not result:
        return None
    hit = result["hit"]
    clean = unpack(data["title"], hit, data["page_count"])
    _check(set(result) == set(clean) and all(
        type(result[k]) is type(v) and result[k] == v for k, v in clean.items()))
    _check(clean["pdf"] < data["pdf"]-1 and clean["sheet"] < data["sheet"]-1)
    return clean


def render(raw, data, compare):
    from . import fee_review as fee, source_page
    water = data.get("water")
    if not water:
        return None
    hit = water["hit"]
    fee._verify(raw, dict(title=data["title"], page_count=data["page_count"], hits=[hit]),
                compare, strict_edges=True)
    count, image = source_page._render(raw, water["pdf"])
    _check(count == data["page_count"])
    fields = list(zip(hit["lines"], hit["boxes"]))
    areas = [_box(fields[i:j]) for i, j in ((5, 8), (8, 21), (11, 13), (21, 25))]
    # Порядок четырёх отдельных рамок повторяет п. 5.1, а не физическую сетку 4.1.
    areas.extend(_box([fields[13+i], fields[17+i]]) for i in (0, 2, 1, 3))
    return dict(water, changes=_changes(data, water), hit=dict(page=hit["page"], sheet=hit["sheet"],
                size=hit["size"], image=image, areas=areas))
