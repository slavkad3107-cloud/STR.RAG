"""Подробное чтение длинных заданий, которые не помещаются по высоте в строку Excel."""
from __future__ import annotations

from textwrap import wrap

from ..pipeline.calc_text import HEADINGS

TITLE = "Задания по частям"


def _parts(text):
    # При склейке частей должен получиться в точности исходный текст с пометками.
    while text:
        end = min(len(text), 480)
        if end < len(text):
            br = text.rfind(" ", 240, end)
            if br >= 0:
                end = br + 1
        # Ограничиваем отдельно плотный текст и списки из коротких строк.
        lines = text[:end].splitlines(keepends=True)
        if len(lines) > 10:
            end = sum(map(len, lines[:10]))
        elif end < len(text):
            br = max(text.rfind("\n", 165, end), text.rfind("\r", 165, end))
            if br >= 0:
                end = br + 1
        if end < len(text):
            # Начинать следующую часть с нового параметра, оставляя его описание,
            # значение и адрес рядом. Обычный текст делится по строкам и словам.
            used, boundary, heading = 0, None, False
            for line in text[:end+1].splitlines(keepends=True):
                is_title = line.strip() in HEADINGS
                if used >= 155 and not heading and (is_title or (not line.startswith(" ") and " — " in line)):
                    boundary = used
                heading = is_title
                used += len(line)
            if boundary:
                end = boundary
        if text[end-1:end+1] == "\r\n":
            end += 1
        yield text[:end]
        text = text[end:]


def add_details(main, column, tasks):
    """tasks — пары (номер строки, полный текст до ограничения длины ячейки)."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.hyperlink import Hyperlink
    from .answers_table import xl_text

    def link(cell, target, tooltip):
        cell.hyperlink = Hyperlink(ref=cell.coordinate, location=f"'{target.parent.title}'!{target.coordinate}",
                                   tooltip=tooltip)

    sheet = None
    for row, text in tasks:
        if len(text) <= 850 and len(text.splitlines()) <= 8:
            continue
        if sheet is None:
            sheet = main.parent.create_sheet(TITLE)
            sheet.append(["№ замечания", "В таблице", "Часть", "Задание расчётчику · статус и условия см. в основной строке"])
            for c, width in zip(sheet[1], (16, 15, 14, 96)):
                sheet.column_dimensions[c.column_letter].width = width
                c.font = Font(name="Calibri", bold=True, color="FFFFFF", size=11)
                c.fill = PatternFill("solid", fgColor="204B64")
                c.alignment = Alignment(vertical="center", wrap_text=True)
            sheet.row_dimensions[1].height = 34
            sheet.freeze_panes = "D2"
            sheet.sheet_view.showGridLines = False
        src = main.cell(row, column)
        parts = list(_parts(text))
        for i, part in enumerate(parts, 1):
            sheet.append([main.cell(row, 1).value, src.coordinate, f"{i} из {len(parts)}", xl_text(part)])
            n = sheet.max_row
            for c in sheet[n]:
                c.font = Font(name="Calibri", size=11, color="00618E" if c.column == 2 else "16394A",
                              underline="single" if c.column == 2 else None)
                c.fill = PatternFill("solid", fgColor="E9F4F7" if row % 2 else "F6F8F9")
                c.alignment = Alignment(vertical="top", wrap_text=True)
            lines = sum(max(1, len(wrap(line, width=74))) for line in part.splitlines())
            sheet.row_dimensions[n].height = min(405, 16 * lines + 12)
            link(sheet.cell(n, 2), src, "Вернуться к исходной строке")
            if i == 1:
                link(src, sheet.cell(n, 4), "Открыть задание по частям")
    if sheet is not None:
        sheet.auto_filter.ref = sheet.dimensions
