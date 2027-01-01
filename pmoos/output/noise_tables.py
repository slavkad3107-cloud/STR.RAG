"""Исходные строки суммирования шума по сетке PDF. Арифметику и состав группы здесь не оцениваем.

Страницы с единицы. В каждой строке три прямоугольника в пунктах PyMuPDF от
левого верхнего угла. Пустая ячейка сохраняет своё место и прямоугольник.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from ..ingest import loaders


_NUMBER = re.compile(r"таблица\s*№?\s*(\d+(?:\.\d+)*)\.?(?=\s|$)", re.I)
_SOUND = re.compile(r"\b(?:шум\w*|звука|акустическ\w*)\b", re.I)
_GROUP = re.compile(r"\b(?:одновременн\w*|суммирован\w*|суммарн\w*)\b", re.I)
_TOTAL = re.compile(r"^(?:L[aа]\s*сумм\.?|суммарный уровень (?:звука|шума))\s*,?\s*дБ[АA]$", re.I)
_TOTAL_LIKE = re.compile(r"^(?:L[aа]?\s*сум|суммарн|итого)", re.I)
_VALUE = re.compile(r"[+−-]?[0-9]+(?:[,.][0-9]+)?")
_UNIT = re.compile(r"\bдБ[АA]$", re.I)
_OTHER = re.compile(r"октав|(?:[кk])?гц\b|Hz\b|макс|max|пиков|\bдБ(?![АA]\b)|\bdB\b", re.I)
_NORM = re.compile(r"^L\s*норм\b", re.I)
_DELTA = re.compile(r"^dL\s*сниж\b", re.I)
_LEVEL = re.compile(r"^(.+?)\s*,\s*L[aа]\s*,\s*дБ[АA]$", re.I)


def _header(t):
    a, b, c = t["rows"][0]
    return (t["head"] == 1 and re.fullmatch(r"(?:N|№)[.,]?\s*(?:п/п)?", a, re.I)
            and b.casefold().replace("ё", "е") == "наименование расчетной величины"
            and c.casefold() == "значение величины")


def _boxes(page, t):
    """Узкая схема из трёх раздельных граф. None у объединения не равен пустой клетке."""
    rows = t["rows"]
    if (t["ncol"] != 3 or len(t["xs"]) != 4 or len(rows) < 2
            or any(len(row) != 3 or None in row for row in rows)):
        return []
    cells = {(i, j): box for i, j, box in t["cells"]}
    if len(cells) != len(t["cells"]) or len(cells) != 3 * len(rows):
        return []
    result = []
    last = t["bbox"][1]
    for i in range(len(rows)):
        line = []
        for j in range(3):
            box = cells.get((i, j))
            if not box or not all(math.isfinite(x) for x in box):
                return []
            x, y, r, b = box
            if (not (0 <= x < r <= page.rect.width and 0 <= y < b <= page.rect.height)
                    or abs(x-t["xs"][j]) > 1 or abs(r-t["xs"][j+1]) > 1
                    or abs(y-last) > 1 or (line and abs(b-line[0][3]) > 1)):
                return []
            line.append(list(box))
        last = line[0][3]
        result.append(line)
    return result if abs(last-t["bbox"][3]) <= 1 else []


def _page_layers(page):
    """Один снимок графических слоёв на время сверки строк одного листа."""
    import fitz
    masks = [(seq, fitz.Rect(b)) for seq, (kind, b) in enumerate(page.get_bboxlog())
             if kind in {"fill-path", "fill-shade"} and min(b[2]-b[0], b[3]-b[1]) > 1]
    return page.get_image_info(), masks, page.get_texttrace()


def _obscured(page, t, *, layers=None):
    # У скана бывают текстовые слова штампа и невидимый слой распознавания.
    # Они не подтверждают печатные числа. Иллюстрация в стороне не мешает.
    import fitz
    bounds = fitz.Rect(t["bbox"])
    images, potential, traces = layers if layers is not None else _page_layers(page)
    if any(bounds.intersects(im["bbox"]) for im in images):
        return True
    # Текст под плашкой остаётся в get_text. Учитываем порядок рисования,
    # не принимаем за плашки фон под буквами и тонкие линии сетки.
    masks = [(seq, rect) for seq, rect in potential if bounds.intersects(rect)]
    for span in traces:
        if not bounds.intersects(span["bbox"]):
            continue
        if span["type"] == 3 or span["opacity"] == 0:
            return True
        for seq, mask in masks:
            if seq > span["seqno"] and mask.intersects(span["bbox"]):
                overlap = mask & bounds & fitz.Rect(span["bbox"])
                if min(overlap.width, overlap.height) > 1:
                    return True
    return False


def _unclear_digits(page, boxes):
    """Центр слова указывает графу, но не исключает число на линии между строками."""
    words = [w for w in page.get_text("words") if w[4].strip()]
    for row in boxes[1:]:
        for x, y, right, bottom in (row[0], row[2]):
            for w in words:
                if x <= (w[0]+w[2])/2 <= right and y <= (w[1]+w[3])/2 <= bottom:
                    # Литера шрифта может слегка выходить за габарит фактической цифры.
                    if w[0] < x-1 or w[2] > right+1 or w[1] < y-1 or w[3] > bottom+1:
                        return True
    return False


def _next(doc, p, grid):
    """Продолжение только после последней строки внизу, с той же шапкой и следующим номером."""
    if p >= len(doc) or not grid["last"] or grid["bbox"][3] < doc[p-1].rect.height * .75:
        return None
    page = doc[p]
    tabs = loaders.pdf_page_tables(page, loaders.decode_garbled_text)
    if not tabs:
        return None
    t = tabs[0]
    if (not t["first"] or t["caption"] or t["title"] or t["bbox"][1] > .2 * page.rect.height
            or t["rows"][0] != grid["rows"][0] or t["head"] != 1
            or not loaders._same_grid(t["xs"], grid["xs"], tol=1.0)):
        return None
    boxes = _boxes(page, t)
    prev = grid["rows"][-1][0]
    if (not boxes or not re.fullmatch(r"[1-9][0-9]{0,5}", prev) or _obscured(page, t)
            or _unclear_digits(page, boxes)
            or any(r[0] != str(int(prev)+i) for i, r in enumerate(t["rows"][1:], 1))):
        return None
    return t, boxes


def _read_rows(table, lines):
    """Сохраняем оригиналы строк до итога. Проверяем строки после итога отдельно."""
    issues = table["issues"]
    table["after_total"] = []
    after = ""
    ordinal = 1
    for i, (p, row, boxes) in enumerate(lines):
        serial, name, value = row
        where = f"Стр. {p}, строка {serial or 'без номера'}"
        if i == 0 and not serial and re.match(r"^одновремен\w*\s+работ\w*\b", name, re.I):
            table["heading"] = name
            if _OTHER.search(name):
                issues.append(f"{where}. В подзаголовке указан другой показатель шума.")
            if value and not _VALUE.fullmatch(value):
                issues.append(f"{where}. Значение у подзаголовка не читается однозначно.")
        else:
            if serial != str(ordinal):
                issues.append(f"{where}. Нарушена нумерация, ожидался номер {ordinal}.")
            ordinal += 1
            if not _VALUE.fullmatch(value):
                issues.append(f"{where}. Отсутствует число или в ячейке несколько значений.")
            if _TOTAL_LIKE.match(name):
                if after:
                    issues.append(f"{where}. Повторный итог таблицы.")
                else:
                    if not _TOTAL.fullmatch(name):
                        issues.append(f"{where}. Не подтверждено обозначение суммы уровней в дБА.")
                    table.update(total=value, total_boxes=boxes, total_page=p,
                                 total_ordinal=serial, total_label=name)
                    after = "total"
                continue
            if after:
                if after == "total" and _NORM.match(name) and _UNIT.search(name):
                    after = "norm"
                elif after == "norm" and _DELTA.match(name) and _UNIT.search(name):
                    after = "delta"
                else:
                    issues.append(f"{where}. Неожиданная строка после итога.")
                table["after_total"].append(dict(ordinal=serial, name=name, value=value,
                                                 page=p, cell_boxes=boxes))
                continue
            level = _LEVEL.fullmatch(name)
            if not level or not re.search(r"[^\W\d_]{2}", level[1]) or _OTHER.search(name):
                issues.append(f"{where}. Не подтверждён уровень La в дБА для источника.")
        table["rows"].append(dict(ordinal=serial, name=name, value=value, page=p, cell_boxes=boxes))
    if not any(r["ordinal"] for r in table["rows"]):
        issues.append("Не найдены нумерованные строки источников шума.")
    if not after:
        issues.append("Нет однозначного итога. Проверьте таблицу и её продолжение.")
    elif after == "norm":
        issues.append("Нет завершающей строки после норматива. Проверьте продолжение таблицы.")


def _parse(doc, page, grid, last):
    caption = grid["caption"] or grid["title"]
    if not (_SOUND.search(caption) and (_GROUP.search(caption)
            or any(_TOTAL_LIKE.match(row[1] or "") for row in grid["rows"] if len(row) == 3))):
        return None
    p = page.number + 1
    issues = []
    m = _NUMBER.match(caption)
    sizes = {str(p): [page.rect.width, page.rect.height]}
    table = dict(number=m[1] if m else "", caption=caption, heading="", start=p, end=p,
                 rows=[], total="", total_page=None, total_boxes=[], issues=issues, page_sizes=sizes)
    if (not m or re.match(r"\s*[-–—]\s*\d", caption[m.end():])
            or re.search(r"\bтаблица\s*№?\s*\d", caption[m.end():], re.I)):
        issues.append("Нет однозначного номера в подписи таблицы.")
    if _OTHER.search(caption):
        issues.append("В подписи указаны другие показатели шума. Проверьте сопоставимость уровней.")
    boxes = _boxes(page, grid)
    if not boxes or not _header(grid):
        issues.append("Не подтверждена сетка из трёх граф с заголовками номера, величины и значения.")
        return table
    if _obscured(page, grid):
        issues.append("На месте таблицы изображение или скрытый текст. Сверьте строки по оригиналу.")
        return table
    if _unclear_digits(page, boxes):
        issues.append("Число на границе ячейки. Проверьте принадлежность значения строке.")
        return table
    lines = [(p, row, boxes[i]) for i, row in enumerate(grid["rows"][1:], 1)]
    # Возможен перенос перед итогом или в паре норматив/разность после итога.
    if last and not issues and not _DELTA.match(lines[-1][1][1]):
        continuation = _next(doc, p, grid)
        if continuation:
            other, boxes2 = continuation
            tail = [(p+1, row, boxes2[i]) for i, row in enumerate(other["rows"][1:], 1)]
            joined = dict(table, rows=[], issues=[])
            _read_rows(joined, lines + tail)
            if not joined["issues"]:
                size = doc[p].rect
                joined["end"] = p+1
                sizes[str(p+1)] = [size.width, size.height]
                return joined
            issues.append("Не подтверждена структура продолжения на следующей странице.")
    _read_rows(table, lines)
    return table


def extract(raw: bytes, page: int) -> tuple[int, list[dict]]:
    """Сетки, начинающиеся на указанной странице PDF. Вызов под внешней блокировкой PyMuPDF."""
    import fitz
    try:
        doc = fitz.open(stream=raw, filetype="pdf")
    except (RuntimeError, ValueError, TypeError) as exc:
        raise ValueError("Не удалось открыть PDF для сверки таблиц.") from exc
    with doc:
        if not doc.is_pdf or doc.needs_pass:
            raise ValueError("Нужен доступный для чтения PDF.")
        if type(page) is not int or not 1 <= page <= len(doc):
            raise ValueError(f"Укажите страницу PDF от 1 до {len(doc)}.")
        current = doc[page-1]
        grids = loaders.pdf_page_tables(current, loaders.decode_garbled_text)
        tables = []
        for i, grid in enumerate(grids):
            result = _parse(doc, current, grid, i == len(grids)-1)
            if result is not None:
                tables.append(result)
        numbers = Counter(t["number"] for t in tables)
        for table in tables:
            if numbers[table["number"]] > 1:
                table["issues"].append("На странице несколько таблиц с одним номером.")
        return len(doc), tables
