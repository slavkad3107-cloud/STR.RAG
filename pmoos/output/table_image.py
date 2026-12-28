"""Контроль видимой сетки и контраста в изображении страницы для просмотра."""
from __future__ import annotations

import re


def _check(ok):
    if not ok:
        raise ValueError("На изображении PDF не удалось подтвердить печать или границы таблицы.")


def _visible_grid(image, hit, ledger, air):
    """Проверяем непрерывность сетки на том самом изображении, которое увидит специалист."""
    w, h = hit["size"]
    sx, sy = image.width/w, image.height/h
    _check(min(sx, sy) >= 1.5)
    gray = image.convert("L")
    ink = gray.point(lambda x: 255 if x < 190 else 0)
    # Чёрное на чёрном и бледное на белом могут формально иметь
    # открытый текст. У платы и сводки проверяем также штамп и номер листа.
    for x, y, right, bottom in hit["boxes"][4 if ledger else 0:]:
        line = gray.crop((round(x*sx), round(y*sy), round(right*sx), round(bottom*sy)))
        lo, hi = line.getextrema()
        _check(lo < 155 and hi > 195 and hi-lo >= 120)

    def edge(x, y, right, bottom, axis):
        strip = ink.crop((round(x*sx), round(y*sy), round(right*sx), round(bottom*sy)))
        projection = strip.getprojection()[axis]
        _check(len(projection) > 5 and all(projection))

    bands = hit["bands"]
    for i, (top, bottom, xs) in enumerate(bands):
        for x in xs:
            edge(x-1, top+1, x+1, bottom-1, 1)
        if not ledger and not hit["horizontal"]:
            continue
        if not i:
            edge(xs[0]+1, top-1.3, xs[-1]-1, top+.8, 0)
        if air and 2 <= i < len(bands)-2:
            # Объединённая графа доп. коэффициента не имеет внутренних горизонталей.
            edge(xs[0]+1, bottom-.8, xs[3]-1, bottom+1.3, 0)
            edge(xs[4]+1, bottom-.8, xs[-1]-1, bottom+1.3, 0)
        else:
            left = xs[-2] if ledger and not i else xs[0]
            edge(left+1, bottom-.8, xs[-1]-1, bottom+1.3, 0)
    return ink, gray


def _visible_numbers(pdf, hit, ink, gray):
    """Проверяем каждый знак чисел и кода по собственным координатам PDFium."""
    from contextlib import closing
    from pypdfium2.raw import FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING
    sx, sy = ink.width/hit["size"][0], ink.height/hit["size"][1]
    numeric = [(s.replace(" ", ""), box) for s, box in zip(hit["lines"][4:], hit["boxes"][4:])
               if re.fullmatch(r"\d[\d ,.]*", s)]
    with closing(pdf[hit["page"]-1]) as page, closing(page.get_textpage()) as text:
        height = page.get_height()
        count = text.count_chars()
        _check(0 < count <= 20000)
        # У частично закрашенной запятой иногда остаются следы краски
        # сразу на двух краях. Проверяем и наложенные на знак фигуры.
        paths = []
        bands = hit["bands"]
        if not bands:
            _check(not numeric)
            return
        left, right = bands[0][2][0], bands[0][2][-1]
        for obj in page.get_objects(filter=[FPDF_PAGEOBJ_PATH, FPDF_PAGEOBJ_IMAGE, FPDF_PAGEOBJ_SHADING]):
            x, y, r, b = obj.get_bounds()
            # Внешняя рамка уже проверена как контур вокруг всей таблицы.
            if x < left and r > right and height-b < bands[0][0] and height-y > bands[-1][1]:
                continue
            paths.append((x, height-b, r, height-y))
            _check(len(paths) <= 5000)
        glyphs = []
        for i in range(count):
            x, y, r, b = text.get_charbox(i)
            if r-x > .15 and b-y > .15:
                glyphs.append((x, height-b, r, height-y))
        for value, (x, y, r, b) in numeric:
            digits = [(l, t, u, v) for l, t, u, v in glyphs if x < (l+u)/2 < r and y < (t+v)/2 < b]
            _check(len(digits) == len(value))
            for l, t, u, v in digits:
                _check(x-1 < l < u < r+1 and y-1 < t < v < b+1)
                _check(not any(x0 < u and x1 > l and y0 < v and y1 > t for x0, y0, x1, y1 in paths))
                box = (round(l*sx), round(t*sy), round(u*sx), round(v*sy))
                mark = ink.crop(box)
                _check(gray.crop(box).getextrema()[0] < 155)
                _check(mark.width >= 2 and mark.height >= 2 and mark.getbbox())
                left, top, right, bottom = mark.getbbox()
                _check(bottom-top >= mark.height*.55 and right-left >= mark.width*.45)


def verify(pdf, hit, image, *, ledger=False, air=False):
    import base64
    from io import BytesIO
    from PIL import Image
    with Image.open(BytesIO(base64.b64decode(image.split(",", 1)[1]))) as frame:
        ink, gray = _visible_grid(frame, hit, ledger, air)
        _visible_numbers(pdf, hit, ink, gray)
