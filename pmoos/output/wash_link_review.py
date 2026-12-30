"""Связь ООС с основным ПОС по двум строкам состава ПД в подлинном ООС."""
from __future__ import annotations

from contextlib import closing
import hashlib
import math
import re
import sys

from . import page_review, source_page, staff_review as sr, wash_page as wp, wash_review as wash
from ..pipeline.volumes import _pk_norm


_ERROR = ("Не удалось связать ООС с одним основным ПОС. Проверьте титулы, шифры и строки "
          "состава проектной документации для этого пускового комплекса.")
_HEADER = ["Номер", "тома", "Обозначение", "Наименование", "Примечание"]


def _check(ok):
    if not ok:
        raise ValueError(_ERROR)


def _identity(title, lines, pos):
    token, code, name, part = lines
    pk = sr._oos_part(title)
    _check(pk and re.fullmatch(r"6\.[1-9]\d?", title["token"]))
    if pos:
        _check(re.fullmatch(r"5\.1\."+pk+r"(?:\.1)?", token)
               and code in (title["code"][:-3]+"ПОС", title["code"][:-3]+"ПОС1")
               and name == "Проект организации строительства.")
        book = " Книга 1." if token == f"5.1.{pk}.1" else ""
        prefix = f"Часть {pk}.{book} "
    else:
        _check(token == title["token"] and code == title["code"]
               and name == "Мероприятия по охране окружающей")
        prefix = f"среды. Часть {pk}. "
    match = re.fullmatch(re.escape(prefix)+r"([IVX]+) пусковой комплекс", part)
    _check(match and _pk_norm(match[1]) == pk)


def _grid(page, records, header, row):
    """Ячейки принадлежат одной строке между теми же границами, что и в шапке."""
    import fitz
    from .wash_pos_page import _glyphs
    _check(not page.annot_xrefs() and b"/OC" not in page.read_contents())
    images = page.get_image_info()
    graphics = page.get_drawings()
    fences = [g["rect"] for g in graphics if g["type"] == "f"
              and g["fill_opacity"] == 1 and g["fill"] and max(g["fill"]) < .85
              and 0 < g["rect"].width < 3 and g["rect"].height > 16]
    previous = None
    for group, cols, anchor in ((header, (0, 0, 1, 2, 3), 2), (row, (0, 1, 2, 2), 0)):
        y = sum(group[anchor][1][1::2])/2
        bars = sorted((b for b in fences if b.y0 < y < b.y1), key=lambda r: r.x0)
        _check(len(bars) == 5)
        top, bottom = bars[0].y0, bars[0].y1
        _check(all(abs(b.y0-top) < .3 and abs(b.y1-bottom) < .3 for b in bars))
        if previous:
            _check(top > previous[0].y1 and all(abs(a.x0-b.x0) < .5 for a, b in zip(previous, bars)))
        previous = bars
        # Дополнительная цифра может лежать за концом слова в той же ячейке.
        band = fitz.Rect(bars[0].x1, top, bars[-1].x0, bottom)
        _check(not any(band.intersects(im["bbox"]) for im in images))
        for a, b in zip(bars, bars[1:]):
            inside = fitz.Rect(a.x1+.3, top+.3, b.x0-.3, bottom-.3)
            _check(not any(inside.intersects(g["rect"]+(-.1, -.1, .1, .1)) for g in graphics
                           if not (g["type"] == "fs" and g["seqno"] == 0 and g["rect"].contains(band))))
        _check([r for r in records if top < (r[1][1]+r[1][3])/2 < bottom
                and r[1][2] > bars[0].x0 and r[1][0] < bars[-1].x1] == group)
        for (_, (left, t, right, b), _), col in zip(group, cols):
            _check(bars[col].x1 <= left < right <= bars[col+1].x0 and top-2 <= t < b <= bottom+2)
    sr._visible(page, header+row, framed=True)
    _glyphs(page, header+row)


def _stamp(page, rows, title):
    """У листа состава свой шифр. Фоновый рисунок допустим только под печатью."""
    import fitz
    from .wash_pos_page import _glyphs
    code = re.sub(r"-[1-9]\d?/ООС$", "-СП", title["code"])
    stamps = [r for r in rows if r[0] == code]
    _check(len(stamps) == 1 and code.endswith("-П-СП"))
    text, box, visible = stamps[0]
    band = fitz.Rect(box)
    w, h = page.rect.width, page.rect.height
    _check(visible and w*.4 < band.x0 < band.x1 < w*.9 and h*.9 < band.y0 < band.y1 <= h)
    _check(not any(r is not stamps[0] and r[1][0] < .9*w and r[1][2] > .4*w and
                   r[1][1] < band.y1 and r[1][3] > band.y0 for r in rows))
    area = fitz.Rect(.41*w, band.y0, .9*w, band.y1)
    images = [im["bbox"] for im in page.get_image_info() if area.intersects(im["bbox"])]
    _check(not images or len(images) == 1 and band.intersects(images[0]))
    spans = [s for s in page.get_texttrace() if band.intersects(s["bbox"])]
    _check(spans and all(s["type"] == 0 and s["opacity"] == 1 for s in spans))
    for kind, rect in page.get_bboxlog()[min(s["seqno"] for s in spans):]:
        _check(kind == "fill-text" or not area.intersects(rect))
    _glyphs(page, stamps)
    return text, box


def _extract(doc, title, pages):
    # Поле с шифром ПОС2 (организация движения) и СВСУ относятся к другим книгам.
    found, values = {}, []
    codes = {title["code"]: "oos", title["code"][:-3]+"ПОС": "pos",
             title["code"][:-3]+"ПОС1": "pos"}
    for n in pages["composition"]:
        if n <= title["count"]:
            continue
        page = doc[n-1]
        rows = sr._records(page)
        text = [r[0] for r in rows]
        if "Обозначение" not in text or "Наименование" not in text:
            continue
        values.extend(text)
        for j, code in enumerate(text):
            key = codes.get(code)
            if not key:
                continue
            _check(key not in found and j > 0 and j+2 < len(rows))
            heads = [rows[k:k+5] for k, s in enumerate(text) if s == "Номер" and text[k:k+5] == _HEADER]
            _check(len(heads) == 1)
            row = rows[j-1:j+3]
            _identity(title, text[j-1:j+3], key == "pos")
            _grid(page, rows, heads[0], row)
            found[key] = dict(page=n, stamp=_stamp(page, rows, title),
                              records=[(s, b) for s, b, _ in heads[0]+row])
    _check(set(found) == {"pos", "oos"})
    for hit in found.values():
        token = hit["records"][5][0]
        _check(sum(bool(re.match(re.escape(token)+r"(?:\s|$)", v)) for v in values) == 1)
    return found


def _review(raw):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        title = sr._title(doc)
        pages = wp.scan(doc)
        result = wp.extract(doc, title, pages)
        return dict(wash=dict(result, digest=hashlib.sha256(raw).hexdigest()), mapped=_extract(doc, title, pages))


def _verified_row(doc, title, hit, pos):
    n, records = hit["page"], hit["records"]
    _check(type(n) is int and title["count"] < n <= len(doc) and len(records) == 9)
    lines = [s for s, _ in records]
    _check(lines[:5] == _HEADER)
    _identity(title, lines[5:], pos)
    with closing(doc[n-1]) as page, closing(page.get_textpage()) as txt:
        w, h = page.get_size()
        code, (left, top, end, _) = hit["stamp"]
        _check(code == re.sub(r"-[1-9]\d?/ООС$", "-СП", title["code"]) and code.endswith("-П-СП")
               and w*.4 < left < end < w*.9 and top > .9*h)
        for s, box in [*records, hit["stamp"]]:
            x, y, right, bottom = box
            _check(all(type(v) in (float, int) and math.isfinite(v) for v in box)
                   and 0 <= x < right <= w and 0 <= y < bottom <= h)
            _check(wash.fee._same_text(s, txt.get_text_bounded(x, h-bottom+2, right, h-y-2)))
        _check(abs(records[5][1][1]-records[6][1][1]) < 2 and
               records[7][1][1] < records[5][1][1] < records[8][1][1] < records[7][1][1]+20)
        return dict(token=lines[5], code=lines[6], description=" ".join(lines[7:]),
                    page=n, box=wp._box(records[5:]), size=[w, h])


def validate(result, raw):
    try:
        data = wash.validate(result["wash"], raw)
        wash.fee._verify(raw, data, wash._same_text, strict_edges=True)
        data["_composition"] = result["mapped"]
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    return present(raw, data)


def present(raw, data):
    """Вход — независимая копия проверенного п. 5.1 из того же файла."""
    import pypdfium2 as pdfium
    try:
        mapped = data.pop("_composition")
        data.update(water=None, ledger=None)
        with closing(pdfium.PdfDocument(raw)) as doc:
            _check(len(doc) == data["page_count"])
            pos, oos = [_verified_row(doc, data["title"], mapped[k], k == "pos")
                        for k in ("pos", "oos")]
        _check(pos["page"] <= oos["page"] < data["pdf"])
        pages, pos["image"] = source_page._render(raw, pos["page"])
        _check(pages == data["page_count"])
        if oos["page"] != pos["page"]:
            pages, oos["image"] = source_page._render(raw, oos["page"])
            _check(pages == data["page_count"])
        return dict(pages=pages, title=data.pop("title"), hits=data.pop("hits"),
                    inputs=data, mapped=pos, oos=oos)
    except Exception as exc:
        raise ValueError(_ERROR) from exc


def analyze(raw, page=1):
    return page_review.run(raw, page, "wash_link", _ERROR)


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
