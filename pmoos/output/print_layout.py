"""Чтение длинных строк и печать рабочих книг без правки исходных ячеек."""
from __future__ import annotations

import re
from copy import copy

from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter, quote_sheetname
from openpyxl.worksheet.hyperlink import Hyperlink
from openpyxl.worksheet.page import PageMargins

from ..excel_cells import PRINT_COLUMNS, cell_text as _text

PRINT_TITLE = "Для печати"
# При большей ширине Excel даже с заданным A4 увеличивал размер
# экспортируемой страницы PDF. Для оценки переноса берём те же ширины.
_PRINT_WIDTHS = (13, 22, 61)
_TABLES = {"Контроль", "Ручной разбор", "Таблица изменений", "Ответы на замечания"}
_WIDE = re.compile(r"[МШЩЖЮФЫЦДЏ@%W]|[^\u0000-\u04ff\u2000-\u22ff]")
_BREAKS = re.compile(r"\r\n|\r|\n")
_PRIVATE = re.compile("[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")


def _units(word, *, printing=False):
    # Для расчёта ширины достаточно оценить долю широких знаков.
    wide = len(_WIDE.findall(word))
    size = len(word) + wide + word.count("\t")*3
    length = len(word.rstrip())
    if printing and length >= 40:
        # У шифра без пробелов Excel переносит отдельные символы. Уже
        # 482 буквы A занимают десять строк вместо девяти. Учитываем
        # запас по всей длине, не удваивая его для широких символов.
        size += (max(0, length-wide)*2 + 4)//5
    return size


def _lines(text, width, *, printing=False):
    """Консервативная оценка для Calibri/Arial, включая абзацы и длинные шифры."""
    limit = max(3, int((width-1) * (.92 if printing else .78)))
    total = 0
    for line in _BREAKS.split(text):
        total += 1
        used = 0
        for word in re.findall(r"\S+[^\S\r\n]*|\s+", line):
            size = _units(word, printing=printing)
            if used and used + size > limit:
                total += 1
                used = 0
            extra, used = divmod(used + size - 1, limit)
            total += extra
            used += 1
    return total


def _parts(text):
    """Делить по словам и строкам без потерь, включая переходы CRLF."""
    start = 0
    while start < len(text):
        stop = min(start + 490, len(text))
        while True:
            if stop < len(text):
                # Сохраняем короткие абзацы целиком, особенно предупреждения
                # с номером тома и ссылки. Длинные разделяем по словам.
                middle = start + (stop-start)//2
                cut = text.rfind("\n", middle, stop)
                if cut < 0:
                    cut = max(text.rfind(c, middle, stop) for c in (" ", "\t"))
                if cut > start:
                    stop = cut + 1
                if text[stop-1:stop+1] == "\r\n":
                    stop += 1
                # Частный знак в печатной копии обозначен целым кодом.
                marker = text.rfind("[U+", max(start, stop-10), stop+2)
                if marker > start and marker < stop:
                    token = re.match(r"\[U\+[0-9A-F]{4,6}\]", text[marker:marker+10])
                    if token and marker + len(token[0]) > stop:
                        stop = marker
            if _lines(text[start:stop], _PRINT_WIDTHS[2], printing=True) <= 14:
                break
            stop = start + max(1, (stop-start)*2//3)
        yield text[start:stop]
        start = stop


def _page(sheet, header, total_width):
    """Шапка и номера страниц повторяются без изменения размеров экрана."""
    page = sheet.page_setup
    page.orientation = "landscape" if total_width > 110 else "portrait"
    page.paperSize = sheet.PAPERSIZE_A3 if total_width > 192 else sheet.PAPERSIZE_A4
    page.fitToWidth = 1
    page.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.page_margins = PageMargins(left=.33, right=.33, top=.45, bottom=.48, header=.18, footer=.2)
    if header:
        sheet.print_title_rows = f"1:{header}"
    sheet.print_area = sheet.dimensions
    sheet.oddFooter.left.text = sheet.title
    sheet.oddFooter.right.text = "Страница &P из &N"


def _fit_rows(sheet, header, *, answer_form=False):
    widths = [sheet.column_dimensions[get_column_letter(c)].width for c in range(1, sheet.max_column+1)]
    long = False
    for n, row in enumerate(sheet.iter_rows(), 1):
        dim = sheet.row_dimensions[n]
        if n == 1 and header == 2:
            continue  # общая надпись над графами
        minimum = 1
        for cell, width in zip(row, widths):
            text = _text(cell)
            if not text:
                continue
            if not cell.alignment.wrap_text:
                alignment = copy(cell.alignment)
                alignment.wrap_text = True
                cell.alignment = alignment
            lines = _lines(text, width)
            # На обзорном листе формы при высоте 405 пт в Excel помещались
            # 28 строк Calibri 11 без запаса на нижние элементы букв. Уплотняем
            # только длинные значения. Снимок на A4 сохраняет шрифт 11.
            if answer_form and n > header and lines >= 28:
                font = copy(cell.font)
                font.size = 10
                cell.font = font
            minimum = max(minimum, lines)
        height = minimum * 16 + 7
        if n == header:
            height = max(31, height)
        elif height > 400:
            long = True
        dim.height = min(405, max(height, dim.height or 0))
    _page(sheet, header, sum(widths))
    return long


def _link(src, dest, hint):
    if src.value is not None and not src.hyperlink:
        src.hyperlink = Hyperlink(ref=src.coordinate, location=f"{quote_sheetname(dest.parent.title)}!{dest.coordinate}",
                                  tooltip=hint)


def _print_copy(source, header, number_column=None, answer_labels=()):
    """Снимок при выгрузке. К источнику можно перейти по адресу слева."""
    explicit_number = number_column is not None
    if number_column is None:
        number_column = 0
    wb = source.parent
    title_tab = PRINT_TITLE if source is wb.active else ("Печать · " + source.title)[:31]
    sheet = wb.create_sheet(title_tab)
    source.oddHeader.center.text = f"Обзор таблицы. Полный текст строк на листе «{sheet.title}»."
    sheet.sheet_properties.tabColor = "00796B"
    sheet.sheet_view.showGridLines = False
    sheet.freeze_panes = "A3"
    widths = _PRINT_WIDTHS
    for name, width in zip("ABC", widths):
        sheet.column_dimensions[name].width = width
    fields = [_text(c) for c in source[header]]
    title = source.title
    if header > 1:
        title += " · " + _text(source["A1"])
    sheet.append([title])
    sheet.merge_cells("A1:C1")
    sheet.append(PRINT_COLUMNS)
    sheet.row_dimensions[1].height = max(31, min(405, 17*_lines(title, 100)+8))
    sheet.row_dimensions[2].height = 40
    light = Font(name="Calibri", color="FFFFFF", size=11, bold=True)
    band = PatternFill("solid", fgColor="17445B")
    top = Alignment(vertical="center", wrap_text=True)
    for row in sheet.iter_rows(max_row=2):
        for cell in row:
            cell.font, cell.fill, cell.alignment = light, band, top
    heading = source.cell(header, number_column + 1)
    _link(sheet["A1"], heading, "Вернуться к таблице")
    _link(heading, sheet["A1"], "Открыть текст по строкам для печати")
    body = Font(name="Calibri", color="162F43", size=11)
    label = Font(name="Calibri", color="153E55", size=11, bold=True)
    anchor = Font(name="Calibri", color="065D76", size=11, underline="single")
    colors = [PatternFill("solid", fgColor=s) for s in ("E9F3F4", "F7FAFC")]
    align = Alignment(vertical="top", wrap_text=True)
    idx = 2
    for n, row in enumerate(source.iter_rows(min_row=header+1), 1):
        anchor_cell = row[number_column]
        number = _text(anchor_cell).strip()
        first = None
        simple = (number and number == _text(anchor_cell) and not _BREAKS.search(number)
                  and not _PRIVATE.search(number) and any(_text(c) for c in row if c is not anchor_cell))
        key = number if simple and len(number) <= 18 else ""
        # Номер может включать буквы, несколько уровней и предупреждения.
        # На продолжениях повторяем его целиком. В самой графе номера длинное
        # значение остаётся отдельным полем, в том числе для возврата к нему.
        repeated = key
        if (not key and simple and (explicit_number or fields[number_column].strip().startswith("№"))
                and len(number) <= 80 and _lines(number, widths[0], printing=True) <= 12):
            repeated = number
        for src, field in zip(row, fields):
            if src is anchor_cell and key:
                continue
            text = _text(src)
            if not text:
                continue
            # В шрифтах старых PDF встречаются частные коды. Excel может
            # показать их квадратом и превратить всю строку в картинку.
            # Не приписываем знаку значение. Источник сохраняем дословно.
            uncertain = bool(_PRIVATE.search(text))
            visible = _PRIVATE.sub(lambda m: f"[U+{ord(m[0]):04X}]", text) if uncertain else text
            parts = list(_parts(visible))
            for i, part in enumerate(parts, 1):
                name = field if len(parts) == 1 else f"{field}\n{i} из {len(parts)}"
                # В форме последние две графы всегда ответ и источники.
                # Не изменяем сам текст, в том числе пробелы на границах частей.
                if answer_labels and i > 1 and src.column == len(fields) - 1:
                    name += "\n" + answer_labels[n - 1]
                if uncertain and "[U+" in part:
                    name += "\nЗнак в скобках сверьте по оригиналу"
                ref = (repeated + "\n" if repeated else "") + src.coordinate
                sheet.append([ref, name, part])
                idx += 1
                cells = tuple(sheet.cell(idx, col) for col in (1, 2, 3))
                for c, font in zip(cells, (anchor, label, body)):
                    c.data_type = "s"
                    c.fill, c.font, c.alignment = colors[n % 2], font, align
                if uncertain and "[U+" in part:
                    cells[1].fill = PatternFill("solid", fgColor="FFF1CF")
                _link(cells[0], src, "Вернуться к исходной ячейке")
                if first is None:
                    first = cells[0]
                lines = max(_lines(value, width, printing=True) for value, width in zip((ref, name, part), widths))
                sheet.row_dimensions[idx].height = max(20, min(405, 15*lines+4))
        if first is not None:
            _link(anchor_cell, first, "Открыть эту запись для печати")
    _page(sheet, 2, sum(widths))
    sheet.oddFooter.left.text = source.title


def prepare_book(book, *, answer_form=False, number_column=0, answer_labels=()):
    """Основная таблица остаётся активной, с теми же значениями и адресами."""
    for sheet in list(book.worksheets):
        header = 2 if sheet.title in {"Контроль", "Ручной разбор"} else 0 if sheet.title == "Пометки" else 1
        long = _fit_rows(sheet, header, answer_form=answer_form and sheet is book.active)
        if header and sheet.max_row > header and (sheet.title in _TABLES or long):
            if answer_form and sheet is book.active:
                if answer_labels and len(answer_labels) != sheet.max_row - header:
                    raise ValueError("Число пометок для печати не совпадает с числом замечаний.")
                _print_copy(sheet, header, number_column, answer_labels)
            else:
                _print_copy(sheet, header)
