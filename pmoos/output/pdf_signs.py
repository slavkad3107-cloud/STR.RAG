"""Подсказки к изображению PDF. Текст, цитаты и значения не меняются."""
from __future__ import annotations

from contextlib import closing
import ctypes
import math

_MAX_CHARS = 80000
_MAX_MARKS = 100
_MAX_CANDIDATES = 512


def _device(page, width, height, x, y):
    """Те же параметры, что при page.render без дополнительной обрезки и поворота."""
    import pypdfium2.raw as pdf
    u, v = ctypes.c_int(), ctypes.c_int()
    if not pdf.FPDF_PageToDevice(page, 0, 0, width, height, 0, x, y, u, v):
        raise ValueError("Координаты знака недоступны.")
    return u.value, v.value


def _rect(page, width, height, box):
    x, y, r, b = box
    if not all(math.isfinite(z) and abs(z) < 1e7 for z in box) or not (x < r and y < b):
        return None
    points = [_device(page, width, height, u, v) for u in (x, r) for v in (y, b)]
    xx, yy = zip(*points)
    left, top, right, bottom = min(xx), min(yy), max(xx), max(yy)
    if 0 <= left < right <= width and 0 <= top < bottom <= height:
        return left, top, right, bottom
    return None


def _stroke(image, rect):
    """В центре узкой рамки видна непрерывная черта, сверху и снизу просвет."""
    x, y, r, b = rect
    dx, dy = r - x, b - y
    if not (9 <= dx <= 160 and 1 <= dy <= max(2, dx * .23)):
        return False
    margin = max(3, round(dx * .23))
    if y < margin or b + margin > image.height:
        return False
    # Не определяем смысл и не строим текст из пикселей. Пересечения,
    # фон, пустой слой и невидимые символы не дают уверенной подсказки.
    inset = max(1, dx // 8)
    with image.crop((x + inset, y - margin, r - inset, b + margin)) as part:
        with part.convert("L") as gray:
            px = gray.load()
            bands = set()
            for u in range(gray.width):
                dark = [v for v in range(gray.height) if px[u, v] < 205]
                if not dark or dark[0] < margin - 1 or dark[-1] > margin + dy:
                    return False
                # Даже очень сплюснутый ± может попасть в узкую рамку.
                # Не принимаем два штриха или вертикальную перекладину.
                if dark[-1] - dark[0] + 1 != len(dark):
                    return False
                bands.add((dark[0], dark[-1]))
            tops, ends = zip(*bands)
            return (max(tops) <= min(ends) and max(tops) - min(tops) <= 1
                    and max(ends) - min(ends) <= 1)


def _visible(text, index):
    import pypdfium2.raw as pdf
    obj = pdf.FPDFText_GetTextObject(text, index)
    if not obj or pdf.FPDFTextObj_GetTextRenderMode(obj) not in (0, 2):
        return False
    rgba = [ctypes.c_uint() for _ in range(4)]
    if not pdf.FPDFText_GetFillColor(text, index, *rgba):
        return False
    return rgba[3].value == 255 and max(c.value for c in rgba[:3]) < 160


def _belongs(page, image, rect, text, index):
    """Без найденного текстового объекта черта должна исчезнуть по всей длине.

    Проверяем небольшой участок во временной странице в памяти. Снимок для
    показа уже создан. На диск PDF не записывается. При наличии линии поверх
    или под невидимым текстом одна только геометрия дала бы ложную метку.
    """
    import pypdfium2.raw as pdf
    obj = pdf.FPDFText_GetTextObject(text, index)
    active = ctypes.c_int()
    if not obj or not pdf.FPDFPageObj_GetIsActive(obj, active) or not active.value:
        return False
    scale = min(3, 3072 / max(page.get_size()))
    if image.size != tuple(math.ceil(scale * n) for n in page.get_size()):
        return False
    x, y, r, b = rect
    # В render каждая граница округляется вверх. Берём внутреннюю
    # точку пикселя, чтобы избежать сдвигов при делении на масштаб.
    crop = tuple(max(0, (n - .5) / scale) for n in (x, image.height - b - 1, image.width - r, y - 1))
    if not pdf.FPDFPageObj_SetIsActive(obj, 0):
        return False
    try:
        with closing(page.render(scale=scale, crop=crop)) as tile, tile.to_pil() as alt:
            if alt.size != (r - x, b - y + 2):
                return False
            with alt.convert("L") as gray:
                pixels = gray.load()
                inset = max(1, gray.width // 8)
                return all(pixels[u, v] >= 225 for u in range(inset, gray.width - inset)
                           for v in range(gray.height))
    finally:
        if not pdf.FPDFPageObj_SetIsActive(obj, 1):
            raise ValueError("Не удалось восстановить слой просмотра.")


def _positions(text, count):
    """Индексы символов PDFium, а не позиции в строке с пропусками и переносами."""
    import pypdfium2.raw as pdf
    for char in "±œ":
        with closing(text.search(char, match_case=True)) as query:
            while hit := query.get_next():
                index, length = hit
                if length == 1 and 0 <= index < count and pdf.FPDFText_GetUnicode(text, index) == ord(char):
                    yield index, char


def inspect_page(page, image):
    """Координаты относятся только к переданному растру из того же открытого листа."""
    from pypdfium2 import raw as pdf
    marks, partial = {}, False
    with closing(page.get_textpage()) as text:
        count = text.count_chars()
        if not 0 <= count <= _MAX_CHARS:
            return dict(marks=[], partial=True)
        for seen, (i, char) in enumerate(_positions(text, count)):
            if seen >= _MAX_CANDIDATES or len(marks) >= _MAX_MARKS:
                partial = True
                break
            # В старых шрифтах без таблицы Unicode один код читается как ±
            # или œ. Обычная буква и математический допуск сюда не попадают.
            if pdf.FPDFText_HasUnicodeMapError(text, i) != 1:
                continue
            box = text.get_charbox(i)
            rect = _rect(page, image.width, image.height, box)
            if not rect or not _visible(text, i) or not _stroke(image, rect):
                continue
            if _belongs(page, image, rect, text, i):
                marks[rect] = char
    ordered = sorted(marks, key=lambda a: (a[1], a[0]))
    return dict(marks=[dict(box=list(box), char=marks[box]) for box in ordered], partial=partial)


def for_display(page, image):
    """Не закрывать доступ к подлиннику из-за проблем с текстовым слоем."""
    try:
        info = inspect_page(page, image)
    except Exception:
        info = dict(marks=[], partial=True)
    if not info["marks"] and not info["partial"]:
        return {}
    return dict(signs=dict(width=image.width, height=image.height, **info))
