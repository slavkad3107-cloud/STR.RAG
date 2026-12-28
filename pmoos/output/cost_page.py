"""Печатные строки затрат 7.6 и их источник по воздуху в том же томе."""
from __future__ import annotations

from decimal import Decimal, localcontext
import re

from . import fee_page as grid, staff_review as sr, wash_page as wp
from .fee_page import _aligned, _box, _mid, _one
from ..pipeline import fee_review as arithmetic

ERROR = ("Не удалось подтвердить сводку затрат 7.6, её продолжение и сноску. "
         "Сверьте на подлиннике последний лист 7.5 и следующий лист.")
_SECTION = re.compile(r"7\.4\.3\.? Перечень и расчет затрат на реализацию природоохранных мероприятий [ит] компенсационных выплат")
_TITLE = "Ориентировочный перечень и стоимость реализации природоохранных мероприятий на период реконструкции объекта проектирования"
_HEADER = ("Наименование мероприятий", "Затраты на реализацию*, руб.")
_COMMON = "Своевременное и в полном объеме внесение платы за негативное воздействие на окружающую среду от "
_WASTE = _COMMON + "размещения отходов, образовавшихся в результате реконструкции (за исключением твердых коммунальных)"
_AIR = _COMMON + "выбросов загрязняющих веществ, образовавшихся в результате реконструкции"
_NOTE = re.compile(r"\*\s*[-–—]\s*ориентировочная стоимость работ, компенсационных выплат\.?")
_INTRO = ("В разделе выполнен расчет природоохранных платежей за загрязнение атмосферного воздуха для периода "
          "эксплуатации и почвы (при размещении отходов) для периода реконструкции и эксплуатации объекта проектирования.")
_SUB = "7.4.1. Природоохранные платежи за загрязнение атмосферного воздуха"
_DESCRIPTION = ("Природоохранные платежи за негативное воздействие на окружающую среду от загрязнения атмосферного "
                "воздуха на период проведения строительных работ (учтены стационарные источники выбросов)")
_AMOUNT = re.compile(r"(?:0|[1-9]\d{0,14})(?:,\d{1,2})?")


def require(ok):
    if not ok:
        raise ValueError(ERROR)


def _title_locations(doc, num):
    from ..ingest.loaders import decode_garbled_text
    rx = re.compile(r"Таблица\s+" + re.escape(num) + r"\.?")
    for page in doc:
        raw = page.get_text()
        require(len(raw) < 250000)
        if num in raw and any(rx.fullmatch(s.strip()) for s in decode_garbled_text(raw).splitlines()):
            yield page.number+1


def _records(page):
    records = sr._records(page)
    stamp = sr._stamp(records)
    require(stamp and stamp[1] > 0)
    top = _one(r for r in records if r[1][0] > page.rect.width*.88 and r[1][1] < page.rect.height*.04)
    require(top[0] == str(stamp[1]) and top[2])
    return records, records[:3]+[top], [r for r in records if r is not top and
            r[1][0] > page.rect.width*.08 and _mid(r) < records[1][1][1]]


def _hit(page, records, prefix, selected, bands):
    require(selected)
    wp._legible(page, records, prefix)
    _printed_numbers(page, prefix + selected)
    grid._label_background(page, prefix + ([] if bands else selected))
    # У примечания первая звёздочка касается контура страницы.
    sr._visible(page, [(s, [b[0]+1.5, *b[1:]] if _NOTE.fullmatch(s) else b, ok)
                       for s, b, ok in selected])
    if bands:
        require(grid._ruling_check(page, bands, selected))
        grid._numeric_visible(page, selected, row_edges=[b[1] for b in bands])
    rows = prefix+selected
    return dict(page=page.number+1, sheet=int(prefix[2][0]), size=list(page.rect)[2:],
                lines=[r[0] for r in rows], boxes=[r[1] for r in rows], bands=bands, horizontal=True)


def _printed_numbers(page, rows):
    """Светлое число внутри тёмной фразы не различимо по контрасту фразы целиком."""
    areas = [b for s, b, _ in rows if any(c.isdigit() for c in s)]
    for span in page.get_texttrace():
        color = span.get("color")
        if color and len(color) in (1, 3) and max(color) < .55 and span["opacity"] == 1 and span["type"] == 0:
            continue
        for code, _, _, (x, y, right, bottom) in span["chars"]:
            if chr(code).isdigit() or chr(code) in ",.":
                require(not any(l < (x+right)/2 < r and t < (y+bottom)/2 < b for l, t, r, b in areas))


def extract(doc, fee):
    n = _one(_title_locations(doc, "7.6"))
    require(n == fee["pages"][-1] and n < len(doc))
    hits = []
    for j in (n-1, n):
        page = doc[j]
        records, prefix, rows = _records(page)
        if not hits:
            first = _one(r for r in rows if re.match(r"7\.4\.3\.?\s", r[0]))
            start = _mid(first)-.1
            rows = [r for r in rows if _mid(r) >= start]
        else:
            start = _mid(prefix[-1])+1
            rows = [r for r in rows if _mid(r) >= start]
        bands = grid._rulings(page, start, records[1][1][1], columns=2, min_rows=0)
        hits.append(_hit(page, records, prefix, rows, bands))
    return hits


def extract_air(doc, fee):
    n = _one(_title_locations(doc, "7.4"))
    require(n < fee["pages"][0])
    page = doc[n-1]
    records, prefix, rows = _records(page)
    first = _one(r for r in rows if r[0].startswith("7.4. Расчет затрат"))
    sub = _one(r for r in rows if r[0] == _SUB)
    caption = _one(r for r in rows if re.fullmatch(r"Таблица 7\.4\.?", r[0]))
    require(_mid(first) < _mid(sub) < _mid(caption))
    selected = [r for r in rows if _mid(first) <= _mid(r) <= _mid(sub) or _mid(r) >= _mid(caption)]
    bands = grid._rulings(page, _mid(caption), records[1][1][1], columns=5)
    return _hit(page, records, prefix, selected, bands)


def _read(hit, fee, page):
    require(set(hit) == {"page", "sheet", "size", "lines", "boxes", "bands", "horizontal"})
    w, h = hit["size"]
    require(type(hit["page"]) is int and hit["page"] == page and 1 < page <= fee["page_count"])
    sheet = page-fee["pages"][0]+fee["sheets"][0]
    require(type(hit["sheet"]) is int and hit["sheet"] == sheet and sheet > 0)
    require(0 < w < h <= 3000 and hit["horizontal"] is True)
    lines, boxes, bands = hit["lines"], hit["boxes"], hit["bands"]
    require(4 < len(lines) == len(boxes) <= 900 and len(bands) <= 120)
    require(lines[:4] == [fee["title"]["code"], "Лист", str(sheet), str(sheet)])
    require(all(b[1] > .89*h for b in boxes[:3]) and boxes[3][1] < .04*h)
    require(all(isinstance(t, str) and 0 < len(t) <= 360 for t in lines))
    require(all(0 <= x < r <= w and 0 <= y < b <= h for x, y, r, b in boxes))
    require(all(.03*h < top < bottom < .95*h and 9 < bottom-top < 230 and
                2 <= len(xs) <= 6 and 0 < xs[0] < xs[-1] < w and
                all(b-a > 10 for a, b in zip(xs, xs[1:])) for top, bottom, xs in bands))
    require(all(0 <= b[0]-a[1] < 2 for a, b in zip(bands, bands[1:])))
    return list(zip(lines[4:], boxes[4:]))


def _loc(hit, rect, **fields):
    return dict(page=hit["page"], sheet=hit["sheet"], rect=rect, **fields)


def _join(rows):
    ordered = sorted(rows, key=_mid)
    require(all(_mid(r)-_mid(l) > 4 for l, r in zip(ordered, ordered[1:])))
    return sr._join(t for t, _ in ordered)


def _line(rows, band):
    top, end, xs = band
    return [r for r in rows if top <= _mid(r) < end]


def _cells(rows, xs):
    cells = [[] for _ in xs[1:]]
    for r in rows:
        # У длинного описания метрика последней буквы может касаться сетки.
        margin = .75 if r[0][0].isdigit() else 1.5
        k = _one(i for i, (l, u) in enumerate(zip(xs, xs[1:])) if r[1][0] > l-margin and r[1][2] < u+margin)
        cells[k].append(r)
    return [_join(c) for c in cells]


def _sum(values):
    with localcontext() as ctx:
        ctx.prec = 48
        return arithmetic._fmt(sum(arithmetic._value(v) for v in values))


def _amount(hit, band, val):
    top, end, xs = band
    require(_AMOUNT.fullmatch(val))
    return _loc(hit, [xs[0], top, xs[-1], end], value=val)


def unpack(hits, fee):
    require(len(hits) == 2)
    result, amounts, edges, titles = {}, [], None, []
    for i, hit in enumerate(hits):
        rows = _read(hit, fee, fee["pages"][-1]+i)
        bands = hit["bands"]
        require((0 <= len(bands) <= 2) if not i else (3 <= len(bands) <= 4))
        start = bands[0][0] if bands else hit["size"][1]
        intro = sorted((r for r in rows if _mid(r) < start), key=_mid)
        used = len(intro)
        if not i:
            name = _one(r for r in intro if re.fullmatch(r"Таблица 7\.6\.?", r[0]))
            idx = intro.index(name)
            preceding = _join(intro[:idx])
            tail = _TITLE + " представлена в таблице 7.6."
            require(preceding.endswith(tail) and _SECTION.fullmatch(preceding[:-len(tail)].rstrip()))
            result["head"] = _loc(hit, _box([name]))
            intro = intro[idx+1:]
        else:
            note = _one(r for r in rows if _NOTE.fullmatch(r[0]))
            require(bands[-1][1] < _mid(note) < bands[-1][1]+24)
            result["note"] = _loc(hit, _box([note]), text=note[0])
            used += 1
        if intro:
            require(_join(intro) == _TITLE)
            titles.append(_loc(hit, _box(intro)))
        if bands:
            require(titles)
        for j, band in enumerate(bands):
            top, end, xs = band
            require(len(xs) == 3 and (edges is None or _aligned(xs, edges)))
            edges = xs
            group = _line(rows, band)
            used += len(group)
            cells = _cells(group, xs)
            if not j:
                require(tuple(cells) == _HEADER)
                continue
            require(len(amounts) < 3 and cells[0] == (_WASTE, _AIR, "ИТОГО:")[len(amounts)])
            amounts.append(_amount(hit, band, cells[1]))
        require(used == len(rows))
    require(len(amounts) == 3)
    result["caption"] = _one(titles)
    result["waste"], result["air"], result["total"] = amounts
    result["sum"] = _sum(a["value"] for a in amounts[:2])
    result["sum_match"] = arithmetic._value(result["sum"]) == arithmetic._value(amounts[-1]["value"])
    return result


def unpack_air(hit, fee, summary):
    rows = _read(hit, fee, fee["pages"][0]-1)
    bands = hit["bands"]
    require(4 <= len(bands) <= 120)
    top = bands[0][0]
    intro = sorted((r for r in rows if _mid(r) < top), key=_mid)
    sub = _one(r for r in intro if r[0] == _SUB)
    caption = _one(r for r in intro if re.fullmatch(r"Таблица 7\.4\.?", r[0]))
    j = intro.index(sub)
    require(intro.index(caption) == j+1 and _join(intro[j+2:]) == _DESCRIPTION)
    prefix = "7.4. Расчет затрат на реализацию природоохранных мероприятий и компенсационных выплат "
    require(_join(intro[:j]) == prefix + _INTRO)
    columns = bands[0][2]
    require(len(columns) == 6)
    used, payments, factors = len(intro), [], []
    pk = fee["title"]["pk"]
    ordinal = {"1": "I", "2": "II", "3": "III"}.get(pk)
    require(ordinal)
    suffix = " " + ordinal + " пусковой комплекс"
    labels = [suffix, ""] if pk == "1" else [suffix]
    for i, band in enumerate(bands):
        start, end, xs = band
        group = _line(rows, band)
        used += len(group)
        cells = _cells(group, xs)
        if i == 0:
            require(cells[:3] == ["Наименование загрязняющего вещества",
                                   "Количество образующегося вещества, т/год (Мiатм.)", "ставка платы. руб./т"])
            year = re.fullmatch(r"Доп\. коэффициент (20\d\d) г\.", cells[3])
            require(year and cells[4] == "Платежи за загрязнение атмосферы в пределах нормативов, руб./год (Пн атм.)")
        elif i == 1:
            require(_aligned(xs, [columns[0], columns[-1]]))
            suffix = _one(s for s in labels if cells == [
                "Период реконструкции"+s+" (учтены стационарные источники выбросов)"])
        elif i == len(bands)-1:
            require(_aligned(xs, [columns[0], *columns[-2:]]))
            require(cells[0] == "Итого на период реконструкции"+suffix)
            total = _amount(hit, band, cells[-1])
        else:
            require(_aligned(xs, columns))
            name, mass, rate, factor, pay = cells
            require(name and len(name) <= 160 and arithmetic._value(mass) is not None
                    and arithmetic._value(rate) is not None and _AMOUNT.fullmatch(pay))
            if factor:
                require(arithmetic._value(factor) is not None)
                factors.append(factor)
            payments.append(dict(_amount(hit, band, pay), name=name, mass=mass, rate=rate))
    require(len(rows) == used and len({p["name"] for p in payments}) == len(payments))
    values = [p["value"] for p in payments]
    amount = _sum(values)
    return dict(head=_loc(hit, _box(intro[j+1:] + _line(rows, bands[0]))),
                intro=_loc(hit, _box(intro[:j]), text=_INTRO), year=year[1], values=values,
                factor=factors[0] if len(factors) == 1 else None, rows=payments, total=total, sum=amount,
                sum_match=arithmetic._value(total["value"]) == arithmetic._value(amount),
                match=arithmetic._value(total["value"]) == arithmetic._value(summary["air"]["value"]))
