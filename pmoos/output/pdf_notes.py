"""Свободные места для значков в видимых координатах страницы PDF."""
from __future__ import annotations

import math


def _vacancies(page):
    """Центры свободных квадратов 28 × 28 пт с шагом 4 пт. Значок занимает 18 × 18.

    Растр учитывает штампы, рамки и сканы. Прямоугольники отдельно защищают
    текстовый слой, ссылки и поля ввода, в том числе невидимые на снимке.
    """
    import fitz
    import numpy as np
    from PIL import ImageDraw, ImageFilter

    width, height = page.rect.width, page.rect.height
    area = width * height
    if min(width, height) < 28 or area > 12_000_000 or max(width, height) > 16000:
        return None  # Не создавать неограниченный растр по размерам из файла.
    scale = 2 if area <= 3_000_000 else 1
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, annots=True)
    mask = pix.pil_image().point([255] * 254 + [0, 0])
    draw = ImageDraw.Draw(mask)

    def reserve(rect):
        r = (rect & page.rect) * fitz.Matrix(scale, scale)
        if not r.is_empty:
            draw.rectangle(tuple(r.irect), fill=255)

    turn = page.rotation_matrix
    for word in page.get_text("words"):
        reserve(fitz.Rect(word[:4]) * turn)
    for existing in page.annots():
        reserve(existing.rect * turn)
    for widget in page.widgets():
        reserve(widget.rect * turn)
    for link in page.get_links():
        # get_links возвращает from уже на повёрнутой странице.
        reserve(fitz.Rect(link["from"]))

    # Ячейка занята даже при одном тёмном пикселе. Неполные краевые
    # ячейки отбрасываем. На весь том храним только сетки свободных мест.
    grid = mask.reduce(4 * scale).filter(ImageFilter.MaxFilter(7))
    cells = np.asarray(grid)[:int(height // 4), :int(width // 4)]
    return cells[3:-3, 3:-3] == 0


class NoteLayout:
    """Общая сетка всех типов пометок тома. Нумерация страниц с нуля."""

    def __init__(self):
        self._grids = {}
        self.marks = {}

    def _position(self, page, anchor):
        import numpy as np

        if page.number not in self._grids:
            self._grids[page.number] = _vacancies(page)
        grid = self._grids[page.number]
        if grid is None:
            return None
        rows, cols = np.nonzero(grid)
        if not len(rows):
            return None
        x, y = 14 + cols * 4, 14 + rows * 4
        if anchor is None:
            # Сводка заполняется сверху вниз по свободным колонкам.
            i = np.lexsort((rows, cols))[0]
        else:
            hit = anchor * page.rotation_matrix
            dy = abs(y - (hit.y0 + hit.y1) / 2)
            # У той же строки на поле предпочтительнее, чем внутри таблицы.
            edge = np.minimum(x, page.rect.width - x)
            score = 4 * dy + 3 * edge + abs(x - hit.x0) * 0.1
            score[dy > 54] = np.inf
            i = score.argmin()
            if not math.isfinite(score[i]):
                return None
        r, c = int(rows[i]), int(cols[i])
        grid[max(0, r-6):r+7, max(0, c-6):c+7] = False
        return int(x[i]), int(y[i])

    def add(self, page, anchor, text, *, icon, number, index, highlight=None):
        """Вернуть True только для видимого значка в проверенном свободном месте."""
        import fitz

        title = f"STR.RAG №{number}"
        ids = [highlight.info["id"]] if highlight is not None else []
        self.marks.setdefault(index, []).append(ids)
        pos = self._position(page, anchor)
        if pos is not None:
            x, y = pos
            point = fitz.Point(x - 9, y - 9) * page.derotation_matrix - (1, 1)
            note = page.add_text_annot(point, text, icon=icon)
            note.set_info(title=title)
            note.update()
            # Значок остаётся вертикальным. Масштабируется вместе с листом.
            note.set_flags(fitz.PDF_ANNOT_IS_NO_ROTATE | fitz.PDF_ANNOT_IS_PRINT)
            area = fitz.Rect(x-12, y-12, x+12, y+12)
            if area.contains(note.rect * page.rotation_matrix):
                ids.append(note.info["id"])
                return True
            page.delete_annot(note)
        if highlight is not None:
            highlight.set_info(title=title, content=text)
            highlight.update()
        else:
            # Сохранить текст и предупреждения в комментариях PDF без
            # наложения на лист или печать. Основной путь чтения — перечень.
            note = page.add_text_annot((0, 0), text, icon=icon)
            note.set_info(title=title)
            note.update()
            note.set_flags(fitz.PDF_ANNOT_IS_NO_VIEW | fitz.PDF_ANNOT_IS_NO_ROTATE)
            ids.append(note.info["id"])
        return False
