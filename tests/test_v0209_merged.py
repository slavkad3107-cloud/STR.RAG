"""Физическое объединение в строке данных не заменяет адрес замечания."""

import pytest

from pmoos.ingest.remarks import table_remarks


def _write(tmp_path, fmt, merge=None):
    rows = [
        ["Служебная надпись", "", "", ""],
        ["№ замечания", "№ листа", "Замечание", "Ответ"],
        ["17", "" if merge == "horizontal" else "17", "Сверить.", ""],
        ["29", "" if merge == "vertical" else "31", "Пояснить.", ""],
    ]
    path = tmp_path / ("Замечания." + fmt)
    if fmt == "docx":
        from docx import Document

        doc = Document()
        table = doc.add_table(rows=0, cols=4)
        for row in rows:
            for cell, value in zip(table.add_row().cells, row, strict=True):
                cell.text = value
        table.cell(0, 0).merge(table.cell(0, 3))
        if merge == "horizontal":
            table.cell(2, 0).merge(table.cell(2, 1))
        if merge == "vertical":
            table.cell(2, 1).merge(table.cell(3, 1))
        doc.save(path)
    else:
        from openpyxl import Workbook

        book = Workbook()
        for row in rows:
            book.active.append(row)
        book.active.merge_cells("A1:D1")
        if merge == "horizontal":
            book.active.merge_cells("A3:B3")
        if merge == "vertical":
            book.active.merge_cells("B3:B4")
        book.save(path)
        book.close()
    return path


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
def test_merged_title_and_equal_but_separate_sheet_and_number_are_valid(tmp_path, fmt):
    path = _write(tmp_path, fmt)
    before = path.read_bytes()
    assert [(r.number, r.text) for r in table_remarks(path)] == [
        ("17", "Сверить. Лист 17"),
        ("29", "Пояснить. Лист 31"),
    ]
    assert path.read_bytes() == before


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize("kind", ["horizontal", "vertical"])
def test_do_not_copy_merged_number_or_sheet_to_adjacent_cell(tmp_path, fmt, kind):
    path = _write(tmp_path, fmt, kind)
    before = path.read_bytes()
    with pytest.raises(ValueError, match=r"Строка [34].*объединённые ячейки"):
        table_remarks(path)
    assert path.read_bytes() == before


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
def test_empty_merged_lines_and_merged_reply_do_not_affect_import(tmp_path, fmt):
    path = _write(tmp_path, fmt)
    if fmt == "xlsx":
        from openpyxl import load_workbook

        book = load_workbook(path)
        sheet = book.active
        sheet.insert_rows(4)
        sheet.merge_cells("A4:C4")
        sheet.merge_cells("A10:B13")
        sheet.merge_cells("D3:D5")
        sheet["D3"] = "Общий ответ"
        book.save(path)
        book.close()
    else:
        from docx import Document

        doc = Document(path)
        table = doc.tables[0]
        blank = table.add_row()
        blank.cells[0].merge(blank.cells[2])
        table.cell(2, 3).merge(table.cell(3, 3)).text = "Общий ответ"
        doc.save(path)
    assert [(r.number, r.text) for r in table_remarks(path)] == [
        ("17", "Сверить. Лист 17"),
        ("29", "Пояснить. Лист 31"),
    ]
