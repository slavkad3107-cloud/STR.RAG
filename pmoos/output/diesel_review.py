"""Сверка расхода ДЭС по исходному тому. Не подставляет значения в ответ."""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import math
from pathlib import PurePosixPath
import re
import sys

from . import page_review, staff_review as sr, uprza_reconcile as rc
from .uprza_transfer import _flat, _num

_ERROR = ("Не удалось однозначно связать расчёт ДЭС с графами УПРЗА. "
          "Сверьте реквизиты, номера источников и столбцы приложений 3.1 и 4.2 по оригиналу.")
_MISSING = "Проверьте назначение тома ООС и наличие действующего оригинала PDF в проекте."
_NUM = r"[0-9]{1,6}(?:[.,][0-9]{1,12})?"
_TASK = re.compile(
    r"(?:уточнить|проверить|сверить) принятый в расч[её]те рассеивания загрязняющих веществ "
    r"в приземном слое атмосферы на период реконструкции объекта объ[её]м газовоздушной смеси "
    r"для ДЭС \(ИЗА (?P<numbers>№ ?[0-9]{4}(?:, ?№ ?[0-9]{4}){0,7})\) согласно данным "
    r"расч[её]та источников выбросов в атмосферу \(приложение 3\.1\)\. "
    r"том №? ?(?P<vol>\d{1,3}\.\d{1,3}), приложение 4\.2\. том №? ?(?P=vol), приложение 3\.1\.?", re.I)
_ROLES = ("source", "flow", "report", "header", "rows")
_LABELS = ("Учет при расч.", "№ ист.", "Наименование источника", "Вар. Тип", "Высота ист. (м)",
           "Диаметр устья (м)", "Объем ГВС (куб.м/с)", "Скорость ГВС (м/с)",
           "Плот- ность ГВС, (кг/куб.м)", "Темп. ГВС (°С)")
_FIELDS = ("sign", "source", "name", "variant", "kind", "height", "diameter", "flow",
           "speed", "density", "temperature")
_CALC = (
    r"Расчёт по программе «Дизель» \(Версия 2\.0\)",
    r"Площадка: (?P<site>\d{1,5})", r"Цех: (?P<shop>\d{1,5})",
    r"Источник: (?P<source>[0-9]{4}(?:[-–][0-9]{4})?)", r"Вариант: \d+",
    r"Название: ДЭС", r"Источник выделений: \[1\] (?P<model>[^:]{1,70})",
    rf"Эксплуатационная мощность стационарной дизельной установки [PР]э=(?P<power>{_NUM}) \[кВт\]",
    r"Объёмный расход отработавших газов \(Qог\):",
    r"Удельный расход топлива на эксплуа?тационном \(или номинальном\) режиме работы",
    rf"двигателя bэ=(?P<fuel>{_NUM}) \[г/кВт\*ч\]",
    rf"Высота источника выбросов H=(?P<height>{_NUM}) \[м\]",
    rf"Температура отработавших газов [TТ]ог=(?P<temperature>{_NUM}) \[К\]",
    rf"Qог=8[.,]72\*0[.,]000001\*bэ\*[РP]э/\(1[.,]31/\(1\+[ТT]ог/273\)\)=(?P<flow>{_NUM}) \[м3/с\]",
)


def requested(answer):
    from ..pipeline.legacy_destination import effective
    remark = answer.get("remark")
    if not isinstance(remark, str) or len(remark) > 1200:
        return None
    match = _TASK.fullmatch(_flat(remark))
    if not match or effective(answer) != [match["vol"]]:
        return None
    numbers = re.findall(r"[0-9]{4}", match["numbers"])
    if len(set(numbers)) == len(numbers):
        return dict(volume=match["vol"], sources=numbers)


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _only(seq):
    items = list(seq)
    _require(len(items) == 1)
    return items[0]


def _hit(doc, page, role, rows):
    _require(rows and all(r[2] for r in rows))
    leaf = doc[page-1]
    if role == "report":
        # На листах с общей рамкой её левая линия иногда проходит через
        # первую букву подписи поля. Разрешаем только такой контур листа,
        # до двоеточия. Все значения, включая номер ВИД, проверяем целиком.
        import fitz
        from .noise_tables import _obscured
        borders = [g["rect"].x0 for g in leaf.get_drawings()
                   if g["type"] == "s" and g["width"] <= 1.5 and len(g["items"]) == 1
                   and g["items"][0][0] == "re" and g["rect"].width > leaf.rect.width*.8
                   and g["rect"].height > leaf.rect.height*.9 and g["rect"].x0 < leaf.rect.width*.12]
        checked = []
        for t, box, v in rows:
            x, y, right, bottom = box
            if len(borders) == 1 and ":" in t and 0 <= borders[0]-x < 5:
                _require(not _obscured(leaf, {"bbox": fitz.Rect(box)}))
                box = [borders[0]+1.1, y, right, bottom]
            checked.append((t, box, v))
        sr._visible(leaf, checked)
    else:
        sr._visible(leaf, rows)
    return dict(page=page, role=role, lines=[r[0] for r in rows], boxes=[r[1] for r in rows],
                size=list(doc[page-1].rect)[2:])


def _marked(doc, pages, n, code):
    _require(rc._stamp(pages[n]) == code)
    records = sr._records(doc[n-1])
    offset = rc._offset(pages[n], n, code)
    _require(sr._stamp(records) == (code, n+offset))
    # Надпись «Лист» может касаться линии рамки. Проверяем сами реквизиты.
    sr._visible(doc[n-1], [records[0], records[2]])
    return offset


_STANDARD = re.compile(r"(ГОСТ Р [0-9]{5}[-–][0-9]{4}) «.{2,180}")


def _source_field(records, role):
    # Строка с уточнением после номера не совпадёт с шаблоном целиком.
    # Её всё равно нельзя игнорировать при выборе единственного источника.
    fields = [r[0] for r in records if re.search(r"\bисточник\s*[:：]", r[0], re.I)]
    _require(len(fields) == (1 if role == "source" else 0))


def _calculation(doc, n):
    hits = []
    for page, role, patterns in [(n, "source", _CALC[:8]), (n+1, "flow", _CALC[8:])]:
        records = sr._records(doc[page-1])
        _source_field(records, role)
        selected = [_only(i for i, row in enumerate(records) if re.fullmatch(pattern, row[0]))
                    for pattern in patterns]
        if role == "source":
            _require(selected[0] < selected[1] and selected[-2] < selected[-1])
            _require(selected[1:-1] == list(range(selected[1], selected[1]+6)))
        else:
            _require(selected == list(range(len(records)-6, len(records))))
        if role == "source":
            refs = [i for i, row in enumerate(records) if _STANDARD.fullmatch(row[0])]
            if len(refs) == 1 and selected[0] < refs[0] < selected[1]:
                selected.insert(1, refs[0])
        lines = [records[i] for i in selected]
        sr._standalone(doc[page-1], records, lines)
        hits.append(_hit(doc, page, role, lines))
    return hits


def _report(doc, pages, start, offset):
    records = sr._records(doc[start-1])
    rows = [_only(r for r in records if r[0].startswith(s))
            for s in ("УПРЗА «ЭКОЛОГ»", "Предприятие:", "ВИД:", "ВР:", "Расчет:")]
    hits = [_hit(doc, start, "report", rows)]
    params, end = rc._parameters(pages, start+1, "строительство", offset)
    _require(_marked(doc, pages, end, rc._stamp(pages[start])) == offset)
    records = sr._records(doc[start])
    i = _only(i for i, row in enumerate(records) if row[0] == "Учет")
    header = [_only(r for r in records if r[0] == "Параметры источников выбросов")]
    hits.append(_hit(doc, start+1, "header", header+records[i:i+26]))
    wanted = {(row["source_page"], row["site"], row["shop"], row["source"], row["sign"])
              for row in params if row["name"] == "ДЭС"}
    n = _only({key[0] for key in wanted})
    _require(start+1 <= n < end)
    records = sr._records(doc[n-1])
    selected = []
    for k, row in enumerate(records):
        if row[0] != "ДЭС":
            continue
        _require(2 <= k and k+8 < len(records))
        line = records[k-2:k+9]
        region = _only(r for r in records[:k] if rc._SITE.fullmatch(r[0]))
        site, shop = rc._SITE.fullmatch(region[0]).groups()
        key = (n, site, shop, line[1][0], line[0][0])
        _require(key in wanted)
        wanted.remove(key)
        if not selected:
            selected.append(region)
        _require(region is selected[0])
        # Не допускаем дополнительную цифру, знак или название в полосе граф.
        mid = (row[1][1]+row[1][3])/2
        _require([r for r in records if r[1][1] < mid < r[1][3] and r[1][0] < line[-1][1][2]] == line)
        selected.extend(line)
    _require(not wanted)
    hits.append(_hit(doc, n, "rows", selected))
    return hits


def _review(raw):
    import fitz
    from ..ingest.loaders import decode_garbled_text
    with fitz.open(stream=raw, filetype="pdf") as doc:
        _require(not doc.is_repaired and not doc.needs_pass and 2 <= len(doc) <= 1500)
        title = sr._title(doc)
        pages = {}
        for page in doc:
            text = decode_garbled_text(page.get_text()).strip()
            _require(len(text) <= 250000)
            pages[page.number+1] = text
        n = _only(n for n, t in pages.items() if "Расчёт по программе «Дизель»" in t)
        _require(n+1 in pages and _only(i for i, t in pages.items() if "Qог=" in t) == n+1)
        p = _only(i for i, t in pages.items() if (a := rc._title(t)) and a[0] == "строительство" and not a[2])
        _require(n+1 < p and p+1 in pages)
        # Если есть парный годовой отчёт, нельзя молча принять чужой этап.
        annual = [a[1] for t in pages.values() if (a := rc._title(t)) and a[0] == "строительство" and a[2]]
        _require(not annual or annual == [rc._title(pages[p])[1]])
        offset = _marked(doc, pages, n, title["code"])
        _require(all(_marked(doc, pages, i, title["code"]) == offset for i in (n+1, p)))
        hits = _calculation(doc, n) + _report(doc, pages, p, offset)
        return dict(hits=hits, title=title, pages=len(doc), digest=hashlib.sha256(raw).hexdigest())


def _valid_hit(hit, role, count):
    _require(isinstance(hit, dict) and set(hit) == {"page", "role", "lines", "boxes", "size"})
    _require(type(hit["page"]) is int and 0 < hit["page"] <= count and hit["role"] == role)
    size, lines, boxes = hit["size"], hit["lines"], hit["boxes"]
    _require(isinstance(size, list) and len(size) == 2 and
             all(type(n) in (float, int) and 50 < n < 5000 for n in size))
    _require(isinstance(lines, list) and isinstance(boxes, list) and 0 < len(lines) == len(boxes) <= 89)
    for t, b in zip(lines, boxes):
        _require(isinstance(t, str) and 1 <= len(t) <= 260 and t.isprintable())
        _require(isinstance(b, list) and len(b) == 4 and
                 all(type(x) in (float, int) and math.isfinite(x) for x in b))
        _require(0 <= b[0] < b[2] <= size[0] and 0 <= b[1] < b[3] <= size[1])
    if role in ("source", "flow", "report"):
        _require(all(a[1] < b[1] for a, b in zip(boxes, boxes[1:])))


def _calculate(first, second):
    lines = first["lines"].copy()
    calc = dict(page=first["page"], flow_page=second["page"])
    if len(lines) == 9:
        match = _STANDARD.fullmatch(lines.pop(1))
        _require(match)
        calc["standard"] = match[1]
    _require(len(lines) == 8 and len(second["lines"]) == 6)
    for line, pattern in zip(lines+second["lines"], _CALC):
        match = re.fullmatch(pattern, line)
        _require(match)
        calc.update(match.groupdict())
    numbers = re.split("[-–]", calc["source"])
    _require(len(numbers) == 1 or numbers[0] < numbers[1])
    with localcontext() as ctx:
        ctx.prec = 48
        power, fuel, temp, flow = (_num(calc[k]) for k in ("power", "fuel", "temperature", "flow"))
        _require(min(power, fuel, temp, flow) > 0 and flow.as_tuple().exponent < 0)
        # Воспроизводим именно записанную формулу. Округление только на последнем шаге.
        value = Decimal("8.72") * Decimal("0.000001") * fuel * power / (
            Decimal("1.31") / (1 + temp/273))
        computed = value.quantize(flow, rounding=ROUND_HALF_UP)
        calc.update(computed=str(computed), matches=(computed == flow))
    return calc


def _center(b):
    return (b[0]+b[2])/2


def _values(header, data):
    _require(header["lines"][0] == "Параметры источников выбросов" and len(header["lines"]) == 27)
    _require(abs(header["size"][0] - data["size"][0]) < .2)
    mids = []
    pos = 1
    for label, width in zip(_LABELS, (3, 2, 1, 1, 3, 3, 3, 3, 4, 3)):
        _require(" ".join(header["lines"][pos:pos+width]) == label)
        group = header["boxes"][pos:pos+width]
        x = _center(group[0])
        _require(all(abs(_center(b)-x) <= 2 for b in group))
        _require(all(a[1] < b[1] for a, b in zip(group, group[1:])))
        _require(not mids or x > mids[-1]+12)
        mids.append(x)
        pos += width
    site = rc._SITE.fullmatch(data["lines"][0])
    _require(site and len(data["lines"]) % 11 == 1 and len(data["lines"]) > 1)
    rows = []
    last = data["boxes"][0][1]
    for i in range(1, len(data["lines"]), 11):
        boxes = data["boxes"][i:i+11]
        _require(last < boxes[0][1] and all(abs(b[1]-boxes[0][1]) < 1.5 for b in boxes))
        last = boxes[0][1]
        _require(all(a[2] < b[0] for a, b in zip(boxes, boxes[1:])))
        # «Вар. Тип» извлекается одной строкой. Значения занимают две графы.
        _require(_center(boxes[3]) < mids[3] < _center(boxes[4]))
        _require(all(abs(_center(b)-x) <= 3 for b, x in zip(boxes[:3]+boxes[5:], mids[:3]+mids[4:])))
        row = dict(zip(_FIELDS, data["lines"][i:i+11]))
        _require(row["sign"] in ("+", "%", "-") and rc._ID.fullmatch(row["source"])
                 and row["name"] == "ДЭС" and row["kind"] == "1" and re.fullmatch(r"\d{1,2}", row["variant"]))
        _require(all(re.fullmatch(_NUM, row[k]) for k in _FIELDS[5:]))
        _require(min(_num(row[k]) for k in ("diameter", "flow", "density")) > 0)
        _require(all(x["source"] != row["source"] for x in rows))
        rows.append(dict(row, site=site[1], shop=site[2], page=data["page"]))
    return rows


def validate(result, raw):
    _require(isinstance(result, dict) and set(result) == {"pages", "digest", "hits", "title"})
    _require(result["digest"] == hashlib.sha256(raw).hexdigest())
    count, title, hits = result["pages"], result["title"], result["hits"]
    _require(type(count) is int and 2 <= count <= 1500 and isinstance(hits, list) and len(hits) == 5)
    _require(isinstance(title, dict) and set(title) == {"token", "pk", "code", "count"} and
             type(title["count"]) is int and title["count"] in (1, 2) and
             all(isinstance(title[k], str) for k in ("token", "code", "pk")) and
             re.fullmatch(r"\d+\.\d+", title["token"]) and re.fullmatch(r"\d{0,3}", title["pk"]) and
             re.fullmatch(r"[\w./–—-]{2,100}/ООС\d*", title["code"], re.I))
    for role, hit in zip(_ROLES, hits):
        _valid_hit(hit, role, count)
    a, b, p, h, r = (hit["page"] for hit in hits)
    _require(a+1 == b < p and p+1 == h <= r < h+40)
    report = hits[2]["lines"]
    _require(len(report) == 5 and report[0].startswith("УПРЗА «ЭКОЛОГ»") and
             report[1].startswith("Предприятие:") and re.fullmatch(r"ВИД: \d+, строительство", report[2], re.I)
             and re.match(r"ВР: \d+, ", report[3]) and rc._MODE.fullmatch(report[4])
             and report[4].endswith("(лето)"))
    return dict(pages=count, title=title, hits=hits, calc=_calculate(*hits[:2]), rows=_values(*hits[3:]))


def _cell(text):
    from ..ingest.loaders import decode_garbled_text
    # В этом шрифте 9 — код 0x1C. Обычный strip() потеряет последнюю цифру 1,29.
    text = text.strip(" \r\n\t")
    if re.fullmatch(r"[\x0e-\x11\x13-\x1c]+", text):
        return "".join(chr(ord(c)+29) for c in text)
    return "".join(decode_garbled_text(text).replace("\x02", "-").split())


def _borders(page, top, bottom, left, right):
    """Ищем линии на показанном листе, включая заливки и закрашенные разделители."""
    from itertools import groupby
    scale = 3
    _require(0 <= left < right <= page.get_width() and right-left < 1600
             and 0 <= top < bottom <= page.get_height() and bottom-top < 110)
    crop = (left, page.get_height()-bottom, page.get_width()-right, top)
    with closing(page.render(scale=scale, crop=crop)) as bmp:
        image = bmp.to_pil().convert("L")
    w, h = image.size
    px = image.load()
    def vertical(x):
        return sum(px[x, y] < 182 for y in range(h)) >= .84*h
    edges = []
    for yes, pixels in groupby(range(w), key=vertical):
        if yes:
            run = list(pixels)
            _require(len(run) <= 6)
            edges.append(left+(run[0]+run[-1]+1)/(2*scale))
    _require(len(edges) == len(_FIELDS))
    return edges


def _grid(doc, header, rows):
    # От центра графы учёта до правого края графы температуры.
    box = header["boxes"]
    left = _center(box[1])
    right = _center(box[24]) + .65*(_center(box[24])-_center(box[22]))
    with closing(doc[header["page"]-1]) as page:
        edges = _borders(page, box[8][1]-.65, box[10][3]+.65, left, right)
    with closing(doc[rows["page"]-1]) as page:
        for i in range(1, len(rows["boxes"]), 11):
            cells = rows["boxes"][i:i+11]
            borders = _borders(page, cells[2][1]-.65, cells[2][3]+.65, left, right)
            for k, (cell, edge) in enumerate(zip(cells, borders)):
                _require(abs(edge-edges[k]) <= 1 and cell[2] < edge+1)
                _require(not k or cell[0] > borders[k-1]-1)


def _verify(raw, result):
    """Второе чтение тех же координат движком, который показывает листы."""
    import pypdfium2 as pdfium
    sr._verify_pages(raw, dict(result, hits=[]))
    with closing(pdfium.PdfDocument(raw)) as doc:
        _grid(doc, *result["hits"][3:])
        for hit in result["hits"]:
            with closing(doc[hit["page"]-1]) as page, closing(page.get_textpage()) as text:
                _require(all(abs(a-b)<.1 for a, b in zip(hit["size"], page.get_size())))
                height = page.get_height()
                for s, (x, y, right, bottom) in zip(hit["lines"], hit["boxes"]):
                    actual = text.get_text_bounded(x, height-bottom+1, right, height-y-1)
                    _require("".join(s.split()) == _cell(actual))


def analyze(raw, page=1):
    from .source_page import _render
    result = page_review.run(raw, page, "diesel", _ERROR)
    try:
        _verify(raw, result)
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    for hit in result["hits"]:
        pages, hit["image"] = _render(raw, hit["page"])
        _require(pages == result["pages"])
    return result


def _compare(result, query, answer):
    calc = result["calc"]
    notes = []
    by_id = {row["source"]: row for row in result["rows"]}
    if not set(query["sources"]) <= by_id.keys():
        raise ValueError("В параметрах УПРЗА нет однозначных строк всех указанных ДЭС. Сверьте приложение 4.2.")
    result["rows"] = [by_id[source] for source in query["sources"]]
    limits = re.split("[-–]", calc["source"])
    label = result["hits"][2]["lines"][1]
    stage = re.search(r"\b(\d{1,3})\s*(?:-й\s*)?этап\b", label, re.I)
    pk = result["title"]["pk"]
    if stage and pk and stage[1] != pk:
        notes.append(f"В названии предприятия указан этап {stage[1]}, на титуле ПК {pk}. "
                     "Сверьте соответствие этапа и пускового комплекса отдельно.")
    if calc.get("standard"):
        standard = calc["standard"].replace("–", "-")
        from ..pipeline.calc_text import display
        cited = re.findall(r"ГОСТ Р \d{5}[-–]\d{4}", _flat(display(answer.get("calc_task") or "")), re.I)
        for ref in dict.fromkeys(cited):
            other = ref.upper().replace("–", "-")
            if standard[:-4] == other[:-4] and standard != other:
                notes.append(f"На PDF {calc['page']} указан {standard}, в сохранённом задании — {other}. "
                             "Уточните применимую редакцию перед согласованием.")
    if not calc["matches"]:
        notes.append("Напечатанный расход расходится с результатом формулы. Сверьте исходные данные.")
    if len(limits) > 1:
        notes.append("В приложении 3.1 указан диапазон номеров. Общий расчёт не подтверждает "
                     "одинаковые условия работы каждой установки.")
    for row in result["rows"]:
        if row["sign"] == "-":
            notes.append(f"№{row['source']} помечен «−». По легенде таблицы источник не учитывается.")
        row["coverage"] = "none"
        if ((row["site"], row["shop"]) == (calc["site"], calc["shop"])
                and limits[0] <= row["source"] <= limits[-1]):
            row["coverage"] = "single" if len(limits) == 1 else "range"
        else:
            notes.append(f"№{row['source']} не подтверждён этим расчётом. Нужна привязка установки "
                         "к источнику и его параметрам. Совпадения чисел недостаточно.")
        row["different"] = (_num(row["flow"]) != _num(calc["flow"])) if row["coverage"] != "none" else None
    if str(answer.get("edit_was_unverified") or "").strip():
        notes.append("В карточке есть неподтверждённое «Было». Проверьте, не перепутаны ли диаметр, "
                     "объём и скорость.")
    notes.append("Сверьте режим работы, температуру и условия задания расхода. "
                 "H из расчёта показана отдельно от высоты в УПРЗА. Рассеивание не пересчитывалось.")
    return notes


def inspect(project, answer):
    from ..pipeline.volnum import file_volume_token
    from . import source_page
    from .issue_sources import _relative
    query = requested(answer)
    name = _relative(answer.get("oos_volume"))
    if (not query or not name.lower().endswith(".pdf") or file_volume_token(PurePosixPath(name).name) != query["volume"]
            or not re.search(r"(?<![а-яё])(?:пм)?оос(?![а-яё])", PurePosixPath(name).name, re.I)):
        raise ValueError(_MISSING)
    entry = source_page._index_entry(project, name, registered=True)
    if not entry[2]:
        raise ValueError(_MISSING)
    result = source_page.read_page(project, name, entry[2], 1, diesel=True)
    if (result.get("missing") or entry != source_page._index_entry(project, name, registered=True)
            or result["title"]["token"] != query["volume"]):
        raise ValueError(_MISSING)
    notes = _compare(result, query, answer)
    del result["page"]
    return dict(result, **query, notes=notes, number=str(answer["number"]))


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
