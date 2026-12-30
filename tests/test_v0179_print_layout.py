"""Печатная копия должна оставаться связанной с ячейками выгрузки."""
from collections import defaultdict
from zipfile import ZipFile

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.hyperlink import Hyperlink

from pmoos.output import print_layout as layout
from pmoos.output.answers_table import save_xlsx


def _make(project="Таблица изменений", *, banner=False):
    book = Workbook()
    sheet = book.active
    sheet.title = project
    if banner:
        sheet.append(["РАБОЧИЙ · НЕ ДЛЯ ПЕРЕДАЧИ"])
        sheet.merge_cells("A1:D1")
    sheet.append(["№", "Том и место", "Было", "Стало"])
    sheet.column_dimensions["A"].width = 13
    sheet.column_dimensions["B"].width = 20
    sheet.column_dimensions["C"].width = 40
    sheet.column_dimensions["D"].width = 40
    sheet.freeze_panes = "C3" if banner else "A2"
    return book


def _values(sheet):
    collected = defaultdict(list)
    for ref, field, part in sheet.iter_rows(min_row=3):
        assert ref.hyperlink.location and not ref.hyperlink.target and field.value
        assert part.data_type == "s" and part.alignment.wrap_text
        collected[ref.hyperlink.location.split("!")[-1]].append(part.value)
    return {k: "".join(v) for k, v in collected.items()}


@pytest.mark.parametrize("title,header", [
    ("Ручной разбор", 2), ("Контроль", 2), ("Таблица изменений", 1), ("Ответы на замечания", 1)
])
def test_both_ways(tmp_path, title, header):
    book = _make(title, banner=header == 2)
    src = book.active
    src.append(["9", "Том 4.1", "−1,2 м", "+1,2 м"])
    src.append(["9", "Том 4.2", "−3,2 м", "+3,2 м"])
    src.auto_filter.ref = f"A{header}:D{header + 2}"
    path = save_xlsx(book, tmp_path / "Работа.xlsx")
    with ZipFile(path) as archive:
        assert "xl/sharedStrings.xml" in archive.namelist()
        assert all(b'TargetMode="External"' not in archive.read(n)
                   for n in archive.namelist() if n.endswith(".rels"))
    loaded = load_workbook(path)
    active, page = loaded.worksheets
    assert loaded.active is active and active.title == title
    assert active.freeze_panes == src.freeze_panes and active.auto_filter.ref == src.auto_filter.ref
    assert page.title == "Для печати" and page.max_row == 8
    for target in [page, active]:
        assert target.sheet_properties.pageSetUpPr.fitToPage
        assert target.page_setup.fitToWidth == 1 and target.page_setup.fitToHeight == 0
        assert target.print_title_rows and target.print_area
        assert "&P" in target.oddFooter.right.text
    assert str(page.page_setup.paperSize) == str(page.PAPERSIZE_A4)
    if header == 2:
        assert "НЕ ДЛЯ ПЕРЕДАЧИ" in page["A1"].value
    assert "выгрузке" in page["C2"].value and "фильтры" in page["C2"].value
    back = _values(page)
    for i in [header+1, header+2]:
        first = active.cell(i, 1)
        assert first.value == "9"
        dest = page[first.hyperlink.location.split("!")[-1]]
        assert dest.hyperlink.location == f"'{title}'!B{i}"
        for c in active[i][1:]:
            assert back[c.coordinate] == c.value
    loaded.close()


@pytest.mark.parametrize("data", [
    "Конец строки.\n" * 85, "Начало.\r\n" * 79 + "Конец.", "м" * 1179, "М" * 2257,
    "контрольный_номер_без_пробелов" * 330, "м3/сут  " * 341, "Код \t адрес\n\n" * 64,
    "предложенная редакция " * 76 + "проверить.", "я" * 32767, " \t" * 170,
    "1." * 244 + "\r\nСтрока 2", "\n" * 40, "1" * 489 + "\r\n" + "2" * 490
])
def test_long_value_is_not_cut(tmp_path, data):
    parts = list(layout._parts(data))
    assert "".join(parts) == data and all(layout._lines(t, 66, printing=True) <= 14 for t in parts)
    assert all(not (a.endswith("\r") and b.startswith("\n")) for a, b in zip(parts, parts[1:]))
    wb = _make()
    wb.active.append(["27", "Книга 1", data, "Новый текст"])
    path = save_xlsx(wb, tmp_path / "Сверка.xlsx")
    book = load_workbook(path)
    copy = book[layout.PRINT_TITLE]
    assert _values(copy)["C2"] == book.active["C2"].value == data
    assert all(20 <= d.height <= 405 for d in copy.row_dimensions.values())
    book.close()


@pytest.mark.parametrize("payload", ["=3+2", "=SUM(A1:A5)", "+текст", "-правка", "@ссылка"])
def test_all_parts_are_text(tmp_path, payload):
    wb = _make()
    wb.active.append(["14", payload, "а" * 490 + payload, payload])
    file = save_xlsx(wb, tmp_path / "Отчёт.xlsx")
    book = load_workbook(file)
    for tab in book:
        cells = [c for row in tab for c in row if c.value == payload]
        assert len(cells) >= 2 and all(c.quotePrefix and c.data_type == "s" for c in cells)
    assert _values(book[layout.PRINT_TITLE])["C2"].endswith(payload)
    book.close()



@pytest.mark.parametrize("unknown", ["\uf043", "\uf0b7", "\U000F0001"])
@pytest.mark.parametrize("place", [1, 485, 488, 489, 490, 491])
def test_private_code_is_visible_only_in_print_copy(unknown, place):
    wb = _make()
    data = "ё"*place + unknown + "конец расчёта"
    wb.active.append(["3", "Приложение 4", data, ""])
    layout.prepare_book(wb)
    assert wb.active["C2"].value == data
    rows = list(wb[layout.PRINT_TITLE].iter_rows(min_row=3))
    mark = f"[U+{ord(unknown):04X}]"
    assert any(mark in c.value and "сверьте" in b.value for _, b, c in rows)
    assert _values(wb[layout.PRINT_TITLE])["C2"] == data.replace(unknown, mark)


def test_does_not_replace_calculation_links_or_other_tabs():
    wb = _make()
    s = wb.active
    s.append(["82", "Книга 1", "Параметр", "Задание\n" * 50])
    other = wb.create_sheet("Задания по частям")
    other.append(["№", "Текст"])
    other.append(["82", "Задание"])
    target = "'Задания по частям'!B2"
    s["D2"].hyperlink = Hyperlink(ref="D2", location=target)
    layout.prepare_book(wb)
    assert s["D2"].hyperlink.location == target
    assert wb.sheetnames == ["Таблица изменений", "Задания по частям", "Для печати"]
    assert s["A2"].hyperlink.location == "'Для печати'!A3"
    assert _values(wb["Для печати"])["D2"] == s["D2"].value


def test_overflow_on_another_sheet_stays_separate():
    wb = _make()
    wb.active.append(["6", "Раздел 4", "Было", "Стало"])
    other = wb.create_sheet("Что проверить")
    other.append(["№", "Предмет проверки"])
    other.append(["6", "длинная строка\n" * 68])
    layout.prepare_book(wb)
    assert wb.sheetnames == ["Таблица изменений", "Что проверить", "Для печати", "Печать · Что проверить"]
    assert _values(wb.worksheets[-1])["B2"] == other["B2"].value
    assert wb.worksheets[-1]["A3"].hyperlink.location == "'Что проверить'!B2"


def test_header_only():
    wb = _make()
    layout.prepare_book(wb)
    assert wb.sheetnames == ["Таблица изменений"]
    assert not wb.active["A1"].hyperlink


def test_uncertain_number_empty_fields_and_plain_zero():
    wb = _make()
    wb.active.append(["⚠", None, None, "Проверка ещё идёт"])
    wb.active.append(["13", None, None, None])
    wb.active.append(["4", "А", "0", "Сведения"])
    layout.prepare_book(wb)
    values = _values(wb[layout.PRINT_TITLE])
    assert values == {"D2": "Проверка ещё идёт", "A3": "13", "B4": "А", "C4": "0", "D4": "Сведения"}
