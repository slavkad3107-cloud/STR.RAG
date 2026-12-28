"""Основание условной проверки 7.4. Текст об отходах не задаёт множитель выбросов."""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
import base64
import re

from . import cost_page as cp, fee_page as grid, fee_review as fee, staff_review as sr
from ..pipeline import air_payment, fee_review as arithmetic


def extract_note(doc, hit):
    page = doc[hit["page"]-1]
    records, prefix, rows = cp._records(page)
    begin = cp._one(r for r in rows if r[0].startswith("Ставки платы за выбросы"))
    end = cp._one(r for r in rows if re.fullmatch(r"Таблица 7\.4\.?", r[0]))
    text = [r for r in rows if cp._mid(begin) <= cp._mid(r) < cp._mid(end)]
    grid._label_background(page, text)
    return cp._hit(page, records, prefix, text, [])


def _paragraph(note, hit, charge):
    rows = cp._read(note, charge, hit["page"])
    cp.require(not note["bands"] and note["size"] == hit["size"])
    cp.require(note["boxes"][:4] == hit["boxes"][:4])
    text = cp._join(rows)
    pattern = (r"Ставки платы за выбросы загрязняющих веществ в атмосферный воздух стационарными "
               r"источниками приведены в приложениях к Постановлению Правительства РФ от [^.]{7,40} г\. № \d+\. "
               r"Для расчета платы за негативное воздействие при размещении отходов, в соответствии с "
               r"постановлением Правительства РФ от \d{1,2} [а-яё]+ (20\d\d) г\. № \d+ использовался доп\. "
               r"коэффициент (\d{1,3}(?:,\d{1,8})?)\.")
    match = re.fullmatch(pattern, text)
    cp.require(match)
    rect = cp._box(rows)
    index = cp._one(i for i, t in enumerate(hit["lines"]) if re.fullmatch(r"Таблица 7\.4\.?", t))
    cp.require(0 < hit["boxes"][index][1]-rect[3] < 50)
    return cp._loc(hit, rect, text=text, year=match[1], value=match[2])


def _no_divider(raw, hit, box):
    """Между знаками и в полях шрифта тоже могут быть части разделителя."""
    import pypdfium2 as pdfium
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING
    left, top, right, bottom = box
    kinds = [FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING]
    with closing(pdfium.PdfDocument(raw)) as pdf, closing(pdf[hit["page"]-1]) as page:
        height = page.get_height()
        for obj in page.get_objects(filter=kinds):
            x, y, r, b = obj.get_bounds()
            if x < hit["bands"][0][2][0] and r > hit["bands"][0][2][-1] and \
                    height-b < hit["bands"][0][0] and height-y > hit["bands"][-1][1]:
                continue
            cp.require(x > right+1 or r < left-1 or height-b > bottom+1 or height-y < top-1)


def _grid(raw, hit, air, frame, sx, sy):
    bands = hit["bands"][2:-1]
    cp.require(len(bands) == len(air["rows"]) and air.get("factor"))
    x, right = bands[0][2][3:5]
    y, bottom = bands[0][0], bands[-1][1]
    cp.require(bottom-y > 12 and right-x > 15)
    values = [(t, r) for t, r in zip(hit["lines"], hit["boxes"])
              if x < (r[0]+r[2])/2 < right and y < (r[1]+r[3])/2 < bottom]
    factor, box = cp._one(values)
    cp.require(factor == air["factor"] and arithmetic._value(factor) > 0)
    l, t, u, b = box
    cp.require(x+1 < l < u < right-1 and y < t < b < bottom)
    cp.require(abs((t+b)-(y+bottom)) < 8)
    _no_divider(raw, hit, box)
    # Проверяем всё поле на самом листе, включая короткие разделители.
    # Число может касаться высоты соседней строки объединённой ячейки.
    region = (round((x+1)*sx), round((y+1)*sy), round((right-1)*sx), round((bottom-1)*sy))
    blank = frame.crop(region).convert("RGB")
    blank.paste((255, 255, 255), (round(l*sx)-region[0]-1, round(t*sy)-region[1]-1,
                                  round(u*sx)-region[0]+1, round(b*sy)-region[1]+1))
    # Жёлтая или светло-серая линия тоже разделяет графу. Проверяем каждый канал.
    cp.require(all(low >= 248 for low, _ in blank.getextrema()))
    common = cp._loc(hit, [x, y, right, bottom], value=factor)
    return dict(air_payment.review(air["rows"], factor), common=common)


def attach(raw, charge, hit, note, air, image, compare):
    from PIL import Image
    air.update(products=None, note=None)
    with Image.open(BytesIO(base64.b64decode(image.split(",", 1)[1]))) as frame:
        sx, sy = frame.width/hit["size"][0], frame.height/hit["size"][1]
        try:
            air["products"] = _grid(raw, hit, air, frame, sx, sy)
        except (ValueError, KeyError, ArithmeticError, IndexError, TypeError):
            pass
        gray = frame.convert("L")
    if not note:
        return
    try:
        context = _paragraph(note, hit, charge)
        fee._verify(raw, dict(title=charge["title"], page_count=charge["page_count"], hits=[note]), compare)
        for x, y, right, bottom in note["boxes"][4:]:
            lo, hi = gray.crop((round(x*sx), round(y*sy), round(right*sx), round(bottom*sy))).getextrema()
            cp.require(lo < 155 and hi > 195 and hi-lo >= 120)
        air["note"] = context
    except (ValueError, TypeError, AttributeError, RuntimeError, IndexError, ArithmeticError, KeyError):
        # При недоступной поясняющей фразе не теряем исходную таблицу.
        return
