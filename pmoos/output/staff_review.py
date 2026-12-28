"""Адреса исходной численности в ООС. Только чтение, без расчёта по ПОС."""
from __future__ import annotations

import hashlib
import math
import re
import sys
from pathlib import PurePosixPath

from ..pipeline.volnum import file_volume_token
from . import page_review

_ERROR = "Не удалось сверить адреса численности. Проверьте разделы по исходному PDF."
_MISSING = "Выберите один действующий том ООС и проверьте его имя, редакцию и индекс."
_POINT = r"[1-9]\d{0,2}(?:\.\d{1,3}){0,3}"
_TASK = re.compile(
    r"\s*(?:уточнить|проверить|сверить|скорректировать)\s+(?:количество|численность)\s+"
    r"(?:строителей|работающих|работников)\s+(?:согласно\s+данным|по\s+данным|в\s+соответствии\s+с)"
    r"\s+(?:раздела\s+)?ПОС[.,;:]?\s*том\s*№?\s*(?P<token>\d+\.\d+)\s*[,;:]\s*"
    rf"п\.\s*(?P<first>{_POINT})\s*(?:[,;]|и)\s*п\.\s*(?P<second>{_POINT})[.]?"
    rf"(?:\s*(?:раздел\s+\d+\s*,\s*)?том\s*№?\s*(?P<source>\d+(?:\.\d+){{1,4}})\s*[,;:]\s*"
    rf"п\.\s*(?P<left>{_POINT})\s*(?:[,;]|и)\s*п\.\s*(?P<right>{_POINT})\.?)?\s*", re.I)
_STAFF = re.compile(r"\b(?:максимальная\s+)?численность\s+(?:работников|работающих|строителей)\b", re.I)
_SHIFT = re.compile(r"\bв (?:наиболее )?многочисленную смену\s*[-–—:]\s*(\d{1,5})\s+человек[а]?\b", re.I)
_WORKERS = re.compile(r"\bиз них\s+(\d{1,5})\s*(?:[-–—:]\s*)?рабочи[хй]\b", re.I)
_HEADER = re.compile(r"^("+_POINT+r")\.?\s+([А-ЯЁа-яё].*)$")
_TOPIC = re.compile(r"^(?:общие сведения|исходные данные|основные сведения|виды и количество отходов|"
                    r"образование отходов|расч[её]т количества отходов)\b", re.I)


def requested(answer):
    """Отделяем два адреса в ООС от адресов источника в ПОС."""
    from ..pipeline.legacy_destination import effective
    remark = answer.get("remark")
    if not isinstance(remark, str) or len(remark) > 1200:
        return None
    m = _TASK.fullmatch(remark)
    if not m or effective(answer) != [m["token"]] or m["first"] == m["second"]:
        return None
    if m["source"] and (m["source"].partition(".")[0] == m["token"].partition(".")[0]
                        or m["left"] == m["right"]):
        return None
    return dict(volume=m["token"], points=[m["first"], m["second"]], pos=m["source"] or "",
                pos_points=[m["left"], m["right"]] if m["source"] else [])


def _join(lines):
    s = "\n".join(lines).replace("œ", "–")
    s = re.sub(r"(?<=[а-яёА-ЯЁ])[-\u00ad]\n(?=[а-яё])", "", s)
    return " ".join(s.split())


def _records(page):
    import fitz
    from ..ingest.loaders import decode_garbled_text
    records = []
    data = page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
    for block in data["blocks"]:
        for line in block.get("lines", ()):
            text = decode_garbled_text("".join(s["text"] for s in line["spans"]).strip())
            text = text.replace("\u00ad", "-").replace("\xa0", " ")
            if text:
                records.append((text, list(line["bbox"]), line["dir"] == (1, 0)
                                and all(s.get("alpha", 255) == 255 and
                                        min(s.get("color", 0).to_bytes(3, "big")) < 220
                                        for s in line["spans"])))
    return records


def _visible(page, rows, *, framed=False):
    import fitz
    from .noise_tables import _obscured, _page_layers
    from .pdf_reference import _clear_band
    _require(not page.rotation and not page.first_annot and not page.first_widget)
    strokes = [g for g in page.get_drawings() if g["type"] != "f"]
    if framed:
        # У листов ПОС рамка с белым фоном рисуется первым объектом.
        # Заливка уже проверяется в _obscured. Края контура проверяем отдельно.
        strokes = [dict(g, type="s") if g["type"] == "fs" and g["seqno"] == 0
                   and g["fill"] == (1., 1., 1.) else g for g in strokes]
    layers = _page_layers(page)
    for text, box, visible in rows:
        rect = fitz.Rect(box)
        inset = rect.height*.20
        band = rect+(0, inset, 0, -inset)
        _require(visible and page.rect.contains(band) and not _obscured(page, {"bbox": band}, layers=layers))
        _clear_band(strokes, band)


def _standalone(page, rows, selected):
    """Проверяем свободное место перед реквизитом и после него."""
    for row in selected:
        _, y, _, bottom = row[1]
        mid = (y+bottom)/2
        _require(not any(r is not row and r[1][1] < mid < r[1][3] and r[1][2] > page.rect.width*.08
                         for r in rows))
        _require(not any(im["bbox"][1] < mid < im["bbox"][3] and im["bbox"][2] > page.rect.width*.08
                         for im in page.get_image_info()))


def _oos_part(title):
    """Проверка явного шифра -П-N/ООС. Из номера книги ПК не выводим."""
    ident = re.search(r"[-–—]П[-–—]([1-9]\d?)/ООС$", title["code"], re.I)
    if ident and re.fullmatch(r"\d+\.\d+", title["token"]):
        part = ident[1]
        _require(part == title["token"].split(".")[1] == title["pk"])
        return part


def _title(doc, suffix="ООС"):
    from ..pipeline.volnum import volume_numbers
    from ..pipeline.volumes import _title_pk_of
    titles = []
    for i in range(2):
        page = doc[i]
        rows = _records(page)
        text = "\n".join(s for s, *_ in rows)
        nums = volume_numbers(text)
        if i and not nums:
            break
        _require(len(nums) == 1)
        codes = [r for r in rows if re.fullmatch(r"[\w./–—-]{2,100}/"+re.escape(suffix)+r"\d*", r[0], re.I)]
        labels = [r for r in rows if re.fullmatch(r"том\s*№?\s*"+re.escape(nums[0]), r[0], re.I)]
        parts = [r for r in rows if re.search(r"\bпусковой\s+комплекс\b", r[0], re.I)]
        _require(len(codes) == len(labels) == 1 and len(parts) <= 1)
        pk, _ = _title_pk_of({i+1: text})
        _require(not parts or pk)
        _visible(page, codes+labels+parts)
        _standalone(page, rows, codes+labels+parts)
        item = dict(token=nums[0], code=codes[0][0], pk=pk or "")
        if suffix == "ООС":
            part = _oos_part(item)
            if part:
                _require(len(parts) == 1 and re.match(r"часть\s+" + part + r"\s*\.", parts[0][0], re.I))
        titles.append(item)
    _require(titles and all(t == titles[0] for t in titles))
    return dict(titles[0], count=len(titles))


def _stamp(records):
    head = [t for t, *_ in records[:3]]
    if (len(head) != 3 or head[1].casefold() != "лист" or not re.fullmatch(r"[1-9]\d{0,4}", head[2])
            or not re.fullmatch(r"[\w./–—-]{2,100}/ООС\d*", head[0], re.I)):
        return None
    return head[0], int(head[2])


def _header(lines):
    for text, _, visible in reversed(lines):
        match = _HEADER.fullmatch(text)
        if not match:
            continue
        if not visible or "..." in text or not _TOPIC.match(match[2]):
            return False
        return text
    return None


def _locate(doc, page, index, records):
    stamp = _stamp(records)
    if not stamp or page.rotation:
        return
    heading_rows = records[:index]
    heading = _header(heading_rows)
    number = page.number+1
    heading_page = number
    if heading is None and number > 1:
        previous = _records(doc[number-2])
        if _stamp(previous) != (stamp[0], stamp[1]-1):
            return
        heading_rows = previous
        heading = _header(previous)
        heading_page -= 1
    if not heading:
        return
    _standalone(page, records[3:], records[:3])
    if heading_page != number:
        _standalone(doc[heading_page-1], heading_rows[3:], heading_rows[:3])
    _visible(doc[heading_page-1], heading_rows[:3]+[row for row in heading_rows if row[0] == heading])
    # В копиях из PDF фраза может начинаться посередине строки. Отдельно
    # сохраняем контекст об этапе, не захватывая соседний заголовок отхода.
    start = index
    if index and re.search(r"\bпродолжительность\s+(?:выполнения\s+)?работ\b", records[index-1][0], re.I):
        start -= 1
    lines = []
    boxes = []
    for text, box, visible in records[start:index+6]:
        if not visible or (boxes and not 0 < box[1]-boxes[-1][1] <= 1.65*(boxes[-1][3]-boxes[-1][1])):
            return
        lines.append(text)
        boxes.append(box)
        joined = _join(lines)
        if _SHIFT.search(joined) and _WORKERS.search(joined) and re.search(
                r"(?:охрана|рабочих|ИТР|служащие|МОП|\))\.?$", joined, re.I):
            _visible(page, records[:3]+records[start:start+len(lines)])
            return dict(page=number, sheet=stamp[1], code=stamp[0], header=heading,
                        heading_page=heading_page, size=list(page.rect)[2:], lines=lines, boxes=boxes)


def _review(raw):
    import fitz
    from ..ingest.loaders import decode_garbled_text
    with fitz.open(stream=raw, filetype="pdf") as doc:
        if doc.is_repaired or doc.needs_pass or not 1 <= len(doc) <= 1500:
            raise ValueError(_ERROR)
        title = _title(doc)
        hits = []
        for page in doc:
            if not _STAFF.search(decode_garbled_text(page.get_text())):
                continue
            records = _records(page)
            for i, (text, *_) in enumerate(records):
                if _STAFF.search(text):
                    hit = _locate(doc, page, i, records)
                    if hit:
                        hits.append(hit)
                    if len(hits) > 32:
                        raise ValueError(_ERROR)
        return dict(pages=len(doc), digest=hashlib.sha256(raw).hexdigest(), hits=hits, title=title)


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _values(hit, pages):
    _require(isinstance(hit, dict) and set(hit) == {
        "page", "sheet", "code", "header", "heading_page", "size", "lines", "boxes"})
    _require(all(type(hit[k]) is int and hit[k] > 0 for k in ("page", "sheet", "heading_page")))
    _require(hit["page"] <= pages and hit["page"]-hit["heading_page"] in (0, 1))
    _require(isinstance(hit["code"], str) and re.fullmatch(r"[\w./–—-]{2,100}/ООС\d*", hit["code"], re.I))
    _require(isinstance(hit["header"], str) and len(hit["header"]) <= 220)
    m = _HEADER.fullmatch(hit["header"])
    _require(m and _TOPIC.match(m[2]) and "..." not in hit["header"])
    texts, boxes, size = hit["lines"], hit["boxes"], hit["size"]
    _require(isinstance(texts, list) and 1 <= len(texts) <= 7
             and all(type(s) is str and 0 < len(s) <= 512 and "\n" not in s for s in texts))
    _require(isinstance(size, list) and len(size) == 2 and isinstance(boxes, list) and len(boxes) == len(texts))
    _require(all(isinstance(box, list) and len(box) == 4 for box in boxes))
    _require(all(type(c) in (float, int) and 0 <= c <= 2000 and math.isfinite(c)
                 for row in [size, *boxes] for c in row))
    _require(all(x < r <= size[0] and 5 < b-y and b <= size[1] for x, y, r, b in boxes))
    _require(all(0 < b[1]-a[1] <= 1.65*(a[3]-a[1]) for a, b in zip(boxes, boxes[1:])))
    phrase = _join(texts)
    totals, workers = _SHIFT.findall(phrase), _WORKERS.findall(phrase)
    _require(len(_STAFF.findall(phrase)) == len(totals) == len(workers) == 1)
    return dict(hit, point=m[1], shift=int(totals[0]), workers=int(workers[0]))


def validate(result, raw):
    _require(isinstance(result, dict) and set(result) == {"pages", "digest", "hits", "title"})
    _require(result["digest"] == hashlib.sha256(raw).hexdigest())
    _require(type(result["pages"]) is int and 1 <= result["pages"] <= 1500)
    _require(isinstance(result["hits"], list) and len(result["hits"]) <= 32)
    title = result["title"]
    _require(isinstance(title, dict) and set(title) == {"token", "pk", "code", "count"}
             and type(title["count"]) is int and title["count"] in (1, 2)
             and all(isinstance(title[k], str) for k in ("token", "code", "pk"))
             and re.fullmatch(r"\d+\.\d+", title["token"]) and re.fullmatch(r"\d{0,3}", title["pk"]))
    _require(all(isinstance(h, dict) and h.get("code") == title["code"] for h in result["hits"]))
    return dict(pages=result["pages"], title=title, hits=[_values(hit, result["pages"]) for hit in result["hits"]])


def _plain(text):
    return re.sub("[^а-яёa-z0-9]", "", text.casefold())


def _pdfium_text(text):
    from ..ingest.loaders import decode_garbled_text
    # В части чертёжных шрифтов коды цифр 0x13–0x1C. Применяем сдвиг
    # только при одновременно распознанной перекодировке кириллицы.
    decoded = decode_garbled_text(text)
    if decoded != text:
        decoded = decoded.translate({code: chr(code+29) for code in range(19, 29)})
    return _plain(decoded)


def _verify_pages(raw, result):
    from contextlib import closing
    import pypdfium2 as pdfium
    with closing(pdfium.PdfDocument(raw)) as doc:
        _require(len(doc) == result["pages"])
        title = result["title"]
        for i in range(title["count"]):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                content = _pdfium_text(text.get_text_range())
                _require(_plain(title["code"]) in content)
                _require(re.search(r"том"+_plain(title["token"])+r"(?!\d)", content))
        for hit in result["hits"]:
            with closing(doc[hit["page"]-1]) as page, closing(page.get_textpage()) as text:
                _require(all(abs(a-b) < .1 for a, b in zip(hit["size"], page.get_size())))
                stamp = _plain(hit["code"]+"Лист"+str(hit["sheet"]))
                # В штампе номер листа может непосредственно предшествовать
                # заголовку с числом на следующей строке.
                rows = (s for s in text.get_text_range().split("\n") if s.strip())
                content = "".join(_pdfium_text(s) for s in list(rows)[:3])
                _require(re.match(re.escape(stamp)+r"(?!\d)", content))
                height = page.get_height()
                for s, (x, y, right, bottom) in zip(hit["lines"], hit["boxes"]):
                    actual = text.get_text_bounded(x, height-bottom+2, right, height-y-2)
                    _require(_plain(s) and _plain(s) == _pdfium_text(actual))
            with closing(doc[hit["heading_page"]-1]) as page, closing(page.get_textpage()) as text:
                _require(_plain(hit["header"]) in _pdfium_text(text.get_text_range()))


def analyze(raw, page=1):
    """Вызывается только внутри source_page.read_page под общим замком PDFium."""
    from .source_page import _render
    result = page_review.run(raw, page, "staff", _ERROR)
    if len(result["hits"]) != 2:
        raise ValueError("Не нашлось ровно двух однозначных фрагментов о численности. "
                         "Сверьте оба пункта по оригиналу, включая сканы.")
    try:
        _verify_pages(raw, result)
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    for hit in result["hits"]:
        pages, image = _render(raw, hit["page"])
        _require(pages == result["pages"])
        hit["image"] = image
    return result


def _same_quote(value, hits):
    """Одних вводных слов недостаточно. Сохраняем знаки внутри чисел."""
    def clean(s):
        return re.sub(r"\s*[-–—]\s*", "–", _join(s.splitlines()).casefold()).strip(" .")
    was = clean(value)
    for h in hits:
        full = clean("\n".join(h["lines"]))
        phrase = _STAFF.search(full)
        if phrase:
            main = full[phrase.start():].partition(" (согласно данным")[0].strip(" .")
            if was in (full, full[phrase.start():], main):
                return True
    return False


def inspect(project, answer):
    from . import source_page
    from .issue_sources import _relative
    query = requested(answer)
    if not query:
        raise ValueError("Не удалось отделить два адреса ООС от ссылок на ПОС. Проверьте назначение тома.")
    name = _relative(answer.get("oos_volume"))
    if (not name.lower().endswith(".pdf") or file_volume_token(PurePosixPath(name).name) != query["volume"]
            or not re.search(r"(?<![а-яё])(?:пм)?оос(?![а-яё])", PurePosixPath(name).name, re.I)):
        raise ValueError(_MISSING)
    entry = source_page._index_entry(project, name, registered=True)
    digest = entry[2]
    # Источником координат служит действующий оригинал из объекта. Ни путь,
    # ни номера страниц или выдержки из запроса браузера не используем.
    if not digest:
        raise ValueError(_MISSING)
    result = source_page.read_page(project, name, digest, 1, staff=True)
    if result.get("missing"):
        raise ValueError("В проекте нет сохранённого оригинала ООС. Загрузите эту редакцию тома.")
    if entry != source_page._index_entry(project, name, registered=True):
        raise ValueError(_MISSING)
    if result["title"]["token"] != query["volume"]:
        raise ValueError("На титуле другой номер тома. Сверьте оригинал, имя и назначение ООС.")
    a, b = result["hits"]
    if (a["point"] != query["points"][0] or b["point"] != query["points"][1]
            or a["code"] != b["code"] or a["page"] >= b["page"] or a["sheet"] >= b["sheet"]):
        raise ValueError("Найденные фразы относятся к другим пунктам или разным шифрам. Сверьте оригинал.")
    del result["page"]
    notes = []
    was = str(answer.get("edit_was") or "").strip()
    if was and not _same_quote(was, (a, b)):
        notes.append("Текст в сохранённом «Было» не совпадает с найденным абзацем о численности. "
                     "Сверьте цитату и оба адреса, даже если исходный текст найден в томе.")
    if (a["shift"], a["workers"]) != (b["shift"], b["workers"]):
        notes.append("В двух пунктах численность различается. Уточните причину до изменения текста.")
    for h in (a, b):
        if h["workers"] > h["shift"]:
            notes.append(f"В пункте {h['point']} рабочих больше, чем работников в смену. Проверьте оригинал.")
        s = re.search(r"\bработ\s+(\d+)\s+этапа\b", _join(h["lines"]), re.I)
        if s:
            notes.append(f"В п. {h['point']} указано «{s[1]} этапа». Сверьте этап с ПОС отдельно от номера тома.")
    return dict(result, **query, notes=notes, number=str(answer["number"]))


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
