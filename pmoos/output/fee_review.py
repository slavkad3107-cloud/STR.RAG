"""Сверка платы с зарегистрированным PDF. Результат только для чтения."""
from __future__ import annotations

from contextlib import closing
from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
from pathlib import PurePosixPath
import re
import sys

from . import fee_page as fp, page_review, staff_review as sr
from ..pipeline import fee_review as arithmetic, volume_tables as vt

_ERROR = fp._ERROR
_CHANGED = "Открытый том изменился. Заново откройте сверку по исходному PDF."
_MISSING = ("Для сверки нужен назначенный том ООС в PDF с таким же номером и редакцией, "
            "как в замечании и индексе. Проверьте файл в материалах объекта.")
_TASK = re.compile(
    r"(?:откорректировать|скорректировать|проверить|уточнить|сверить|обновить|актуализировать)"
    r" расч[её]т платы за размещение отходов (?:на|за) период реконструкции(?: объекта)?"
    r"(?: согласно вышеизложенным замечаниям по образованию отходов)?[. ]+"
    r"(?:актуализировать ставки платы за негативное воздействие на окружающую среду\. )?"
    r"том\s*№?\s*(?P<vol>\d{1,2}\.\d{1,2}),?\s*"
    r"(?:(?:п\.\s*7\.4(?:\.2)?(?:,\s*табл(?:\.|ица)\s*7\.5)?)|табл(?:\.|ица)\s*7\.5)\.?"
    r"(?: постановление правительства РФ от \d{1,2} [а-яё]+ \d{4} г\. №\s*\d+, п\.\s*\d+ [а-я]\)\.?)?", re.I)


def requested(answer):
    """Тема и адрес в исходном замечании. Ни номер строки ведомости, ни вывод ИИ не выбирают том."""
    return _requested_volume(answer, _TASK)


def _requested_volume(answer, task):
    from ..pipeline.legacy_destination import effective
    from ..pipeline.volnum import file_volume_token
    from .issue_sources import _relative

    text = answer.get("remark")
    if not isinstance(text, str) or len(text) > 1200:
        return None
    match = task.fullmatch(" ".join(text.split()))
    if match is None:
        return None
    try:
        name = PurePosixPath(_relative(answer.get("oos_volume"))).name
        if (name.lower().endswith(".pdf") and file_volume_token(name) == match["vol"]
                and re.search(r"(?<![а-яё])(?:пм)?оос(?![а-яё])", name, re.I)
                and effective(answer) == [match["vol"]]):
            return dict(volume=match["vol"])
    except (TypeError, ValueError):
        return None


def _review(raw):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        title = sr._title(doc)
        result = fp._read(doc, title["pk"], title)
        return dict(result, digest=hashlib.sha256(raw).hexdigest(), page_count=len(doc))


def _check(ok):
    if not ok:
        raise ValueError(_ERROR)


def _parsed(hits, pk):
    chunks = [dict(file="source.pdf", page_number=h["page"], loc=f"стр. {h['page']}", is_table=False,
                   text="\n".join(h["lines"][4:]).replace("œ", "–")) for h in hits]
    tables = vt.fee_tables(chunks, {pk: "source.pdf"})
    _check(set(tables) == {(pk, vt.PER_C)})
    return fp._one(tables[pk, vt.PER_C])


def _check_mark(hit, rect, row):
    left, top, right, bottom = rect
    x, y, x1, y1 = hit["rect"]
    # Область текста не включает пустые поля внутри ячеек. На второй
    # странице короткие суммы могут занимать только начало последней графы.
    _check(abs(x-left) <= 20 and abs(right-x1) <= (right-left)*.16 and y-20 <= top < bottom <= y1+20)
    records = [(s, b) for s, b in zip(hit["lines"][4:], hit["boxes"][4:])
               if top < (b[1]+b[3])/2 < bottom]
    _check(records and all(left-1 <= b[0] < b[2] <= right+1 for _, b in records))
    above = min(b[1] for _, b in records) - top
    below = bottom - max(b[3] for _, b in records)
    _check(-3 <= above <= 20 and -3 <= below <= 20 and abs(above-below) < 4)
    lines = [text.replace("œ", "–") for text, _ in records]
    if row["type"] == "row":
        _check(len(lines) >= 7 and lines[0] == row["no"] and lines[-5] == row["class"]
               and lines[-4:] == row["vals"] and vt.ue._dehyphen_join(lines[1:-5]) == row["name"])
    elif row["type"] == "total":
        _check(len(lines) > 1 and lines[-1] == row["value"] and
               " ".join(vt.ue._dehyphen_join(lines[:-1]).split()) == row["label"])
    else:
        _check(lines == [row["text"]])


def validate(result, raw):
    """Не доверяем результату отдельного процесса без привязки к этим байтам, листам и строкам."""
    try:
        _check(result["digest"] == hashlib.sha256(raw).hexdigest())
        start, end = result["pages"]
        sheet, last = result["sheets"]
        count = result["page_count"]
        _check(all(type(i) is int for i in (start, end, sheet, last, count)))
        _check(1 < start < end <= count <= 1500 and end == start+1 and last == sheet+1 and sheet >= 1)
        title, hits = result["title"], result["hits"]
        _check(title["count"] in (1, 2) and title["pk"].isdecimal() and len(hits) == 2)
        for hit, page, label in zip(hits, (start, end), (sheet, last)):
            _check(hit["page"] == page and hit["sheet"] == label)
            _check(type(hit["horizontal"]) is bool and hit["horizontal"] == hits[0]["horizontal"])
            _check(6 <= len(hit["boxes"]) == len(hit["lines"]) <= 1500)
            _check(hit["rect"] == fp._box(list(zip(hit["lines"][4:], hit["boxes"][4:]))))
            _check(hit["lines"][:3] == [title["code"], "Лист", str(label)])
            w, h = hit["size"]
            _check(0 < w < 5000 and 0 < h < 5000)
            for x, y, right, bottom in [*hit["boxes"], hit["rect"]]:
                _check(0 <= x < right <= w and 0 <= y < bottom <= h)
        _check(fp._SECTION.fullmatch(hits[0]["lines"][3]) and fp._TABLE.fullmatch(hits[0]["lines"][4]))
        _check(re.match(r"7\.4\.3\.?\s", hits[1]["lines"][3]))
        table = _parsed(hits, title["pk"])
        _check(table == result["table"] and not table["fee_parse_issue"] and table["pages"] == [start, end])
        _check(len(result["marks"]) == len(table["items"]))
        previous = {}
        edges = result["marks"][0]["rect"][::2]
        for i, hit in enumerate(hits):
            marks = [m for m in result["marks"] if m["page"] == hit["page"]]
            bands = hit["bands"]
            _check(len(bands) == len(marks)+(1-i) and len(bands[0][2]) == 8)
            _check(all(0 <= b[0]-a[1] < 2 for a, b in zip(bands, bands[1:])))
            for top, end, xs in bands:
                _check(0 < top < end <= hit["size"][1] and end-top > 9
                       and fp._aligned([xs[0], xs[-1]], edges))
                _check(all(a < b for a, b in zip(xs, xs[1:])))
                if len(xs) == 8:
                    _check(fp._aligned(xs, hits[0]["bands"][0][2]) and all(b-a > 10 for a,b in zip(xs,xs[1:])))
            for (top, end, xs), m in zip(bands[1-i:], marks):
                _check(m["rect"] == [edges[0], top, edges[1], end])
                _check(len(xs) in {"total": (3, 4), "row": (8,), "section": (2,)}[m["kind"]])
        for i, (mark, row) in enumerate(zip(result["marks"], table["items"])):
            p = mark["page"]
            _check(p == row["page"] and mark["index"] == i and mark["number"] == row.get("no")
                   and mark["kind"] == row["type"])
            left, top, right, bottom = mark["rect"]
            _check(fp._aligned(edges, [left, right]))
            w, h = hits[p-start]["size"]
            _check(0 <= left < right <= w and previous.get(p, 0) <= top < bottom <= h)
            _check_mark(hits[p-start], mark["rect"], row)
            previous[p] = bottom
        return result
    except (TypeError, KeyError, ValueError, IndexError, AttributeError) as exc:
        raise ValueError(_ERROR) from exc


def _same_text(value, actual):
    from ..ingest.loaders import decode_garbled_text
    # В этих PDF цифры в PDFium могут иметь коды 0x13–0x1C. Проверяем всю
    # строку, прежде чем отбрасывать пробелы, чтобы не потерять 0x1C (9).
    expected = "".join(value.split())
    if not expected or any(2 <= ord(c) <= 28 and c not in "\r\n" for c in value):
        return False
    if not any(2 <= ord(c) <= 28 and c not in "\r\n" for c in actual):
        if expected == "".join(decode_garbled_text(actual).replace("\u00ad", "-").split()):
            return True
    shifted = "".join(chr(ord(c)+29) if 2 <= ord(c) <= 97 and c not in "\r\n " else c for c in actual)
    return expected == "".join(decode_garbled_text(shifted).replace("±", "œ").split())


def _verify_part(doc, title):
    from ..ingest.loaders import decode_garbled_text
    part = sr._oos_part(title)
    if not part:
        return
    # У старых титулов буквам I и точке соответствуют коды 44 и 17.
    # Часть и ПК сверяем в обоих заголовках независимо от результата разбора.
    from ..pipeline.volumes import title_pks
    for i in range(2):
        with closing(doc[i]) as page, closing(page.get_textpage()) as text:
            lines = decode_garbled_text(text.get_text_range()).splitlines()
            heads = [s for s in lines if "пусковойкомплекс" in "".join(s.lower().split())]
            if i and not heads:
                _check(title["count"] == 1)
                continue
            _check(i < title["count"] and len(heads) == 1)
            s = "".join(heads[0].lower().split()).replace("\x11", ".")
            hit = re.fullmatch(r"часть([1-9]\d?)\.([ivx,0-9]+)пусковойкомплекс\.?", s)
            _check(hit and hit[1] == part)
            ordinal = hit[2].replace(",", "i").upper()
            _check(title_pks(ordinal + " пусковой комплекс", title_page=True) == {part})


def _verify(raw, result, compare=_same_text, *, strict_edges=False):
    import pypdfium2 as pdfium
    sr._verify_pages(raw, dict(title=result["title"], pages=result["page_count"], hits=[]))
    with closing(pdfium.PdfDocument(raw)) as doc:
        _verify_part(doc, result["title"])
        for hit in result["hits"]:
            with closing(doc[hit["page"]-1]) as page, closing(page.get_textpage()) as text:
                _check(all(abs(a-b) < .1 for a, b in zip(hit["size"], page.get_size())))
                height = page.get_height()
                for j, (s, (x, y, right, bottom)) in enumerate(zip(hit["lines"], hit["boxes"])):
                    actual = text.get_text_bounded(x, height-bottom+2, right, height-y-2)
                    _check(compare(s, actual))
                    if strict_edges and j >= 4:
                        # В сильно растянутой рамке текст по-прежнему совпадёт.
                        # Обе границы должны проходить вплотную к печати.
                        _check(right-x > 4)
                        margin = min(10, (right-x)*.8)
                        _check(not compare(s, text.get_text_bounded(x+margin, height-bottom+2, right, height-y-2)))
                        _check(not compare(s, text.get_text_bounded(x, height-bottom+2, right-margin, height-y-2)))


def _calculate(table):
    rows, printed, summed, exact = [], Decimal(0), Decimal(0), Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 130
        for index, item in enumerate(table["items"]):
            if item["type"] != "row":
                continue
            mass, rate, factor, pay = map(arithmetic._value, item["vals"])
            row = dict(index=index, number=item["no"], name=item["name"], hazard=item["class"],
                       values=item["vals"], page=item["page"])
            if None not in (mass, rate, factor, pay):
                product = mass * rate * factor
                rounded = product.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                row.update(exact=arithmetic._fmt(product), rounded=arithmetic._fmt(rounded), different=rounded != pay)
                printed += pay
                summed += rounded
                exact += product
            else:
                _check(mass is not None and all(x in arithmetic._DASH for x in item["vals"][1:]))
            rows.append(row)
        review = table["fee_review"]
        _check(review["checked"] + review["dashes"] == len(rows) and review["checked"])
        _check(not any(i["kind"] in {"fields", "missing", "no_total", "empty_total", "missing_total"}
                       for i in review["issues"]))
        return dict(rows=rows, printed=arithmetic._fmt(printed), rounded=arithmetic._fmt(summed),
                    at_end=arithmetic._fmt(exact.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
                    total=table["items"][-1]["value"])


def _verified(raw, page):
    result = page_review.run(raw, page, "fee", _ERROR)
    try:
        _verify(raw, result)
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    return result


def analyze(raw, page=1):
    return _present(raw, _verified(raw, page))


def _present(raw, result):
    import pypdfium2 as pdfium
    from . import table_image
    from .source_page import _render
    t = result["table"]
    calc = _calculate(t)
    try:
        with closing(pdfium.PdfDocument(raw)) as pdf:
            for hit in result["hits"]:
                pages, hit["image"] = _render(raw, hit["page"])
                _check(pages == result["page_count"])
                table_image.verify(pdf, hit, hit["image"])
                del hit["lines"], hit["boxes"], hit["bands"], hit["horizontal"]
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    return dict(pages=result["page_count"], title=result["title"], hits=result["hits"], marks=result["marks"],
                source=t["fee_source"], review=t["fee_review"], calc=calc)


def inspect(project, answer):
    return _inspect_volume(project, answer, requested(answer), fee=True)


def _inspect_volume(project, answer, query, *, shown_sha=None, **mode):
    from . import source_page
    from .issue_sources import _relative
    if not query:
        raise ValueError(_MISSING)
    name = _relative(answer["oos_volume"])
    entry = source_page._index_entry(project, name, registered=True)
    if not entry[2]:
        raise ValueError(_MISSING)
    if shown_sha is not None and shown_sha != entry[2]:
        raise ValueError(_CHANGED)
    result = source_page.read_page(project, name, entry[2], 1, **mode)
    if (result.get("missing") or entry != source_page._index_entry(project, name, registered=True)
            or result["title"]["token"] != query["volume"]):
        raise ValueError(_MISSING)
    del result["page"]
    return dict(result, **query, number=str(answer["number"]))


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
