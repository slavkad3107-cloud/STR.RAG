"""Переходы к приложениям из расчёта мойки. Ни один переход не подтверждает исходные данные."""
from contextlib import closing
import re

from . import fee_review

# В старых чертёжных шрифтах часть знаков имеет сдвиг на 29. В том числе
# код 0x1C для цифры 9, поэтому разбираем до splitlines() и strip().
_SHIFT = {n: chr(n + 29) for n in range(11, 29) if n != 13}
_ENTRY = re.compile(r"приложение([1-9][0-9]{0,2})\.([а-я].*)")
_NUMBER = re.compile(r"(?<!\.)\.{3,}([1-9][0-9]{0,4})$")
_WASH = re.compile(r"(?:сведенияоб|характеристики|паспорт)?установк[аие]мойкиколес(?:\([^()]+\))?")
_MAX_FRONT = 32


def _compact(value):
    return "".join(value.casefold().replace("ё", "е").replace("\u00ad", "-").split())


def _read(doc, number, code, offset, *, scan=False):
    """Физический адрес — лишь кандидат. Нужны штамп и номер в углу того же листа."""
    from ..ingest.loaders import decode_garbled_text

    sheet = number - offset
    if not (1 <= number <= len(doc) and sheet > 0):
        return []
    with closing(doc[number-1]) as page, closing(page.get_textpage()) as text:
        if page.get_rotation() or text.count_chars() > 80000:
            return []
        width, height = page.get_size()
        corner = text.get_text_bounded(width*.8, height*.96, width, height)
        if not fee_review._same_text(str(sheet), corner):
            return []
        raw = text.get_text_range()
        decoded = decode_garbled_text(raw)
        if decoded != raw:
            decoded = decoded.translate(_SHIFT)
        lines = [_compact(s) for s in decoded.splitlines() if s.strip()]
        # В разных шрифтах три графы штампа образуют от одной до трёх строк.
        stamp = re.compile(re.escape(code) + rf"лист{sheet}(?:изм\.?.*)?")
        end = next((i for i in range(1, min(len(lines), 3)+1) if stamp.fullmatch("".join(lines[:i]))), None)
        if end is None:
            return []
        if scan:
            from pypdfium2 import raw as pdf
            for image in page.get_objects(filter=(pdf.FPDF_PAGEOBJ_IMAGE,)):
                x, y, right, top = image.get_bounds()
                if right - x > width*.4 and top - y > height*.4:
                    break
            else:
                return []
        return lines[end:]


def _entries(lines):
    """Строки верхнего уровня оглавления. «3.1» не является приложением «3»."""
    for i, line in enumerate(lines):
        match = _ENTRY.fullmatch(line)
        if not match:
            continue
        name = match[2]
        for j in range(i, min(i + 3, len(lines))):
            if j != i:
                if lines[j].startswith("приложение"):
                    break
                name += lines[j]
            if end := _NUMBER.search(name):
                yield match[1], name[:end.start()], int(end[1])
                break


def _locate(doc, code, first, offset, appendix):
    entries = []
    for page in range(1, min(first, _MAX_FRONT + 1)):
        lines = _read(doc, page, code, offset)
        if sum(bool(_NUMBER.search(s)) for s in lines) >= 2:
            entries.extend((page, *entry) for entry in _entries(lines))

    destinations = []
    contents = set()
    for kind in ("equipment", "protocol"):
        if kind == "equipment":
            matches = [row for row in entries if _WASH.fullmatch(row[2])]
        else:
            matches = [row for row in entries if row[1] == appendix]
        if len(matches) != 1:
            continue
        toc, key, name, sheet = matches[0]
        if (sum(row[1] == key or row[3] == sheet for row in entries) != 1
                or (key == appendix and _WASH.fullmatch(name))):
            continue
        page = sheet + offset
        if not first + 1 < page <= len(doc):
            continue
        lines = _read(doc, page, code, offset)
        titles = [s for s in lines if s.startswith("приложение")]
        if len(titles) != 1 or titles[0].removesuffix(".") != f"приложение{key}.{name}":
            continue
        contents.add(toc)
        destinations.append(dict(kind=kind, page=page, sheet=sheet))
        if kind == "equipment" and not any(row[3] == sheet + 1 for row in entries):
            following = _read(doc, page + 1, code, offset, scan=True)
            if following and not any(s.startswith("приложение") for s in following):
                destinations.append(dict(kind="scan", page=page + 1, sheet=sheet + 1))
    if len(contents) == 1:
        page = contents.pop()
        destinations.insert(0, dict(kind="contents", page=page, sheet=page-offset))
    return destinations


def links(raw: bytes, data: dict) -> list[dict]:
    """После wash_review.analyze, на тех же байтах под замком PDFium в source_page.read_page."""
    import pypdfium2 as pdfium

    try:
        first, second = data["hits"]
        count, code, appendix = data["pages"], _compact(data["title"]["code"]), data["inputs"]["appendix"]
        if (not isinstance(raw, bytes) or not raw.startswith(b"%PDF-") or not code
                or type(count) is not int or not 2 < count <= 1500
                or not re.fullmatch(r"[1-9][0-9]{0,2}", appendix)
                or any(type(h[k]) is not int or h[k] <= 0 for h in (first, second) for k in ("page", "sheet"))
                or any(first[k] + 1 != second[k] for k in ("page", "sheet"))):
            return []
        offset = first["page"] - first["sheet"]
        with closing(pdfium.PdfDocument(raw)) as doc:
            if len(doc) != count or not _read(doc, second["page"], code, offset):
                return []
            start = _read(doc, first["page"], code, offset)
            references = re.findall(r"представленвприложении([0-9]+)\)", "".join(start))
            if references != [appendix]:
                return []
            return _locate(doc, code, first["page"], offset, appendix)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RuntimeError, OSError):
        # Подсказка не должна закрывать ранее проверенный расчёт и плату.
        return []
