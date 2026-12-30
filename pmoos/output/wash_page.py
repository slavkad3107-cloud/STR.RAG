"""Два последовательных листа ООС. Считываем исходные данные и печатное
произведение по мойке колёс, не угадываем символы редактора формул."""
from __future__ import annotations

from decimal import Decimal
import re

from . import staff_review as sr
from .fee_page import _box

_ERROR = ("Не удалось однозначно сверить осадок от мойки колёс. Проверьте два листа "
          "п. 5.1, штампы, исходные данные, срок, число установок и итоговый абзац. "
          "Для другого формата нужна ручная сверка.")
_NUM = r"((?:0|[1-9]\d{0,6})(?:,\d{1,8})?)"
_PERIOD = "Количество осадка за расчетный период"
_SLUDGE = "Осадок (шлам) механической очистки нефтесодержащих сточных вод, содержащий"
_CODE = "нефтепродукты в количестве менее 15 %, обводненный"
_FLOW = r"Q – производительность установки, м[3³]/сут, согласно техническим характеристикам производительность очистной установки составляет "


def _check(ok):
    if not ok:
        raise ValueError(_ERROR)


def _values(pattern, text):
    hit = re.fullmatch(pattern, text, re.ASCII)
    _check(hit)
    return hit.groups()


def _decimal(value):
    return Decimal(value.replace(",", "."))


def _parse(first, second):
    """Только строки, у которых подтверждены расположение и читаемость."""
    _check(len(first) == 17 and len(second) == 7)
    _check(first[2] == "Проектными решениями для мытья колес автотранспорта, выезжающего с площадки ведения")
    first = first[:2] + first[3:]
    _check(first[0] == _SLUDGE and first[1] == _CODE + " (7 23 101 01 39 4)")
    hours0, = _values(r"суммарно " + _NUM + r" час(?:а|ов)?\. Комплект оборудования мойки колес .+", first[3])
    _check(first[2] == "работ, принята установка «Мойдодыр», в среднем в рабочие сутки очистная установка работает")
    flow, hours = _values(_FLOW + _NUM + r" м[3³]/час\. В среднем в рабочие сутки очистная установка работает "
                          + _NUM + r" час(?:а|ов)?\.", sr._join(first[4:7]))
    _check(hours0 == hours and sr._join([first[7]]) == "N – количество рабочих суток в году, сут.,")
    humidity, appendix = _values(
        "g – влажность осадка, " + _NUM + r"% \(согласно протоколу исследования химического состава отхода "
        r"строительства объекта-аналога, представлен в Приложении ([1-9]\d{0,2})\)\.", sr._join(first[8:10]))
    _check(sr._join(first[10:12]) ==
           "Расчет выполнен при условии, что смываемая с автомобиля вода имеет следующие параметры:")
    limits = []
    for i, line in enumerate(first[12:]):
        name = "взвешенные вещества" if i < 2 else "нефтепродукты"
        where = "очищенной" if i % 2 else "смываемой с автомобиля"
        value, = _values(f"- {name} в {where} воде – не более " + _NUM + r" мг/л[;.\u037e]", sr._join([line]))
        limits.append(value)
    dry, = _values(_NUM + r" т/сут\.", second[0])
    wet, = _values("При влажности осадка " + _NUM + r"% его количество за сутки составит:", second[1])
    days, = _values(_PERIOD + r" \(([1-9]\d{0,3}) дней, 1 установка мойки кол[её]с\):", second[2])
    daily, duration, mass, volume = _values(
        _NUM + r" [хx×] ([1-9]\d{0,3}) = " + _NUM + r" т \(" + _NUM + r" м[¹³3]\)\.", second[3])
    stated, size, density = _values(
        re.escape("Количество " + _SLUDGE + " " + _CODE + " составит – ") + _NUM + r" т/период \(" +
        _NUM + r" м[3³]/ период при плотности " + _NUM + r" т/м[3³]\)\.", sr._join(second[4:]))
    _check((wet, duration, mass, volume) == (humidity, days, stated, size))
    _check(all(_decimal(v) > 0 for v in (daily, dry, flow, mass, volume, density, hours)))
    _check(0 <= _decimal(humidity) < 100 and _decimal(hours) <= 24)
    _check(all(_decimal(limits[i]) >= _decimal(limits[i+1]) for i in (0, 2)))
    return dict(days=int(days), units=1, daily=daily, dry=dry, mass=mass, m3=volume, density=density,
                humidity=humidity, appendix=appendix, hours=hours, flow=flow, limits=limits)


def _one(items):
    values = list(items)
    _check(len(values) == 1)
    return values[0]


def _pick(records, start, count):
    index = _one(i for i, r in enumerate(records) if r[0].startswith(start))
    result = records[index:index+count]
    _check(len(result) == count)
    return result


def _legible(page, records, selected):
    """Не допускаем надпечатки, узкие маски и вырезание частей чисел."""
    import fitz
    sr._visible(page, [r for r in selected if r[1][1] > .04*page.rect.height])
    traces = page.get_texttrace()
    clips = [g for g in page.get_drawings(extended=True) if g["type"] == "clip"]
    frames = {g["seqno"]: g["rect"]+(1, 1, -1, -1) for g in page.get_drawings()
              if g["type"] in ("s", "fs") and g["width"] <= 1.5
              and len(g["items"]) == 1 and g["items"][0][0] == "re"}
    masks = [(i, fitz.Rect(b), frames.get(i) if kind == "stroke-path" else None)
             for i, (kind, b) in enumerate(page.get_bboxlog())
             if kind in {"fill-path", "fill-shade", "stroke-path", "fill-image"}]
    for row in selected:
        text, box, _ = row
        if text == "Лист":
            # У наклонной подписи штампа метрика шрифта заходит на рамку.
            # Саму подпись проверили выше. Номер проверяем посимвольно ниже.
            continue
        bounds = fitz.Rect(box)
        band = bounds + (0, bounds.height*.2, 0, -bounds.height*.2)
        _check(not any(r is not row and band.intersects(r[1]) for r in records))
        for clip in clips:
            if band.intersects(clip["scissor"]):
                _check(len(clip["items"]) == 1 and clip["items"][0][0] == "re" and clip["scissor"].contains(band))
        digits = []
        for trace in traces:
            if not band.intersects(trace["bbox"]):
                continue
            for code, gid, _, area in trace["chars"]:
                char = chr(code)
                x, y, right, bottom = area
                if char.isspace() or ((x+right)/2, (y+bottom)/2) not in band:
                    continue
                _check(trace["type"] == 0 and trace["opacity"] == 1)
                if char in "0123456789,=.%¹³":
                    digits.append((x, char))
                if char == "¹":
                    # В текстовом слое старой гарнитуры TimesNewRoman верхняя
                    # тройка имеет код 185. Единица обязана повториться в прозе.
                    _check(gid == 150 and trace["font"] == "TimesNewRoman" and " м¹)." in text)
                glyph = fitz.Rect(x+.08, y+.1, right-.08, bottom-.1)
                _check(not glyph.is_empty and all(seq <= trace["seqno"] or not mask.intersects(glyph)
                       or (frame and frame.contains(glyph)) for seq, mask, frame in masks))
        _check("".join(c for _, c in sorted(digits)) == re.sub(r"[^0-9,=.%¹³]", "", text))


def _hit(page, title, first):
    records = sr._records(page)
    code, sheet = sr._stamp(records) or ("", 0)
    _check(code == title["code"] and sheet > 0)
    label = _one(r for r in records if r[1][1] < page.rect.height*.04 and r[1][0] > page.rect.width*.8)
    _check(label[0] == str(sheet))
    if first:
        rows = _pick(records, _SLUDGE, 5) + _pick(records, "Q œ производительность установки", 12)
    else:
        dry = _one(r for r in records if re.fullmatch(_NUM + r" т/сут\.", r[0], re.ASCII))
        rows = ([dry] + _pick(records, "При влажности осадка", 1) + _pick(records, _PERIOD, 2)
                + _pick(records, "Количество Осадок (шлам)", 3))
    selected = records[:3] + [label] + rows
    _legible(page, records, selected)
    return dict(page=page.number+1, sheet=sheet, size=list(page.rect)[2:],
                lines=[r[0] for r in selected], boxes=[r[1] for r in selected])


def unpack(title, hits, count):
    _check(type(count) is int and 2 < count <= 1500 and len(hits) == 2)
    _check(title["pk"].isdecimal() and type(title["count"]) is int and title["count"] in (1, 2))
    a, b = hits
    for hit, length in zip(hits, (21, 11)):
        _check(type(hit["page"]) is int and 1 < hit["page"] <= count)
        _check(type(hit["sheet"]) is int and hit["sheet"] > 0)
        lines, boxes = hit["lines"], hit["boxes"]
        _check(len(lines) == len(boxes) == length and all(type(s) is str and 0 < len(s) < 320 for s in lines))
        _check(lines[:4] == [title["code"], "Лист", str(hit["sheet"]), str(hit["sheet"])])
        w, h = hit["size"]
        _check(0 < w < h <= 3000)
        for x, y, right, bottom in boxes:
            _check(0 <= x < right <= w and 0 <= y < bottom <= h)
        _check(boxes[3][1] < .04*h and all(box[1] > .89*h for box in boxes[:3]))
        _check(all(4 < box[3]-box[1] < 30 and box[0] > w*.05 and box[3] < h*.95 for box in boxes[4:]))
        _check(all(left[1] < right[1] for left, right in zip(boxes[4:], boxes[5:])))
    _check(b["page"] == a["page"]+1 and b["sheet"] == a["sheet"]+1)
    _check(5 < b["boxes"][7][1]-b["boxes"][6][1] < 30)
    fields = _parse(a["lines"][4:], b["lines"][4:])
    return dict(fields, pdf=b["page"], sheet=b["sheet"],
                box=_box(list(zip(b["lines"][6:8], b["boxes"][6:8]))))


def scan(doc):
    """Единственный полный проход. Сохраняем только номера кандидатов, включая дубли."""
    from ..ingest.loaders import decode_garbled_text
    from . import wash_ledger, wash_water
    result = {key: [] for key in ("calculation", "water", "ledger", "composition")}
    for page in doc:
        raw = page.get_text()
        _check(len(raw) < 250000)
        text = decode_garbled_text(raw)
        compact = " ".join(text.split())
        n = page.number + 1
        if _PERIOD in compact:
            result["calculation"].append(n)
        if wash_ledger._SECTION in compact:
            result["ledger"].append(n)
        if "4.1" in raw and wash_water._LABEL in (" ".join(s.split()) for s in text.splitlines()):
            result["water"].append(n)
        if "Обозначение" in text and "Наименование" in text:
            result["composition"].append(n)
    return result


def extract(doc, title, pages):
    number = _one(pages["calculation"])
    _check(number > 2)
    hits = [_hit(doc[number-2], title, True), _hit(doc[number-1], title, False)]
    data = unpack(title, hits, len(doc))
    return dict(data, hits=hits, title=title, page_count=len(doc))
