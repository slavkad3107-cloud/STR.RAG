"""Рабочая форма сохраняет полные ячейки, адреса и двусторонние переходы при печати."""

from collections import defaultdict
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook, Workbook
from openpyxl.utils import get_column_letter

from pmoos.ingest.remarks import table_remarks
from pmoos.output import answer_form as form, print_layout
from pmoos.excel_cells import PRINT_COLUMNS


def _write(tmp_path, cols, number="0031", text="Проверить срок.", answer="Рабочая форма", source="Файл"):
    labels = ("Ссылка на материалы", "Основание", "Том", "Пункт")
    headers = (
        "№",
        "Вывод о несоответствии",
        *labels[: cols - 4],
        "Ответ",
        "Источник, раздел, файл, страница",
    )
    meta = ("Раздел описания", "Уточнить", "8.2", "3.4.5")
    values = [(number, text, *meta[: cols - 4], answer, source)]
    target = tmp_path / "Обзор.xlsx"
    obj = form.Form("Реестр.pdf", "", headers, (), True)
    stats = dict(total=1, drafts=1, confirmed=0, sources=1, missing=0)
    form._excel(target, "Пример", obj, values, stats)
    return target, [headers, *values]


def _snapshot(ws):
    texts = defaultdict(list)
    for after, group, part in ws.iter_rows(min_row=3):
        loc = after.hyperlink.location
        assert not after.hyperlink.target and loc.startswith("'Ответы на замечания'!")
        assert group.value and after.data_type == part.data_type == "s"
        assert part.font.sz == 11 and part.alignment.wrap_text
        texts[loc.split("!")[1]].append(part.value)
    return {key: "".join(v) for key, v in texts.items()}


@pytest.mark.parametrize("cols", range(4, 9))
def test_overview_and_print(tmp_path, cols):
    path, values = _write(tmp_path, cols)
    book = load_workbook(path)
    try:
        table, page = book.worksheets
        assert table is book.active
        assert table.title == "Ответы на замечания" and page.title == "Для печати"
        assert list(table.values) == values
        assert tuple(c.value for c in page[2]) == PRINT_COLUMNS
        assert table.auto_filter.ref == table.dimensions and table.freeze_panes == "B2"
        assert table["A2"].font.underline == "single" and table["A2"].hyperlink.location == "'Для печати'!A3"
        assert table["A1"].comment and "номер замечания" in table["A1"].comment.text
        assert "частично" in table.oddHeader.center.text
        for ws, size in [(table, table.PAPERSIZE_A3), (page, page.PAPERSIZE_A4)]:
            assert str(ws.page_setup.paperSize) == str(size)
            assert ws.page_setup.fitToWidth == 1 and ws.page_setup.fitToHeight == 0
            assert ws.sheet_properties.pageSetUpPr.fitToPage
            assert ws.print_title_rows and ws.print_area
            assert all(0 < d.height <= 405 for d in ws.row_dimensions.values())
        assert table.page_setup.orientation == "landscape" and page.page_setup.orientation == "portrait"
        assert all(cell.border.left.style == "thin" for row in table for cell in row[1:])
        assert all(cell.font.sz == 11 for row in table for cell in row)
        widths = [table.column_dimensions[get_column_letter(c)].width for c in range(1, cols + 1)]
        assert len(widths) == cols and sum(widths) == 201
        assert min(widths) >= 8 and min(widths[-2:]) >= 60
        assert _snapshot(page) == {c.coordinate: c.value for c in table[2][1:]}
    finally:
        book.close()


@pytest.mark.parametrize("cols", range(4, 9))
@pytest.mark.parametrize("length", [1, 27, 28, 40, 90])
def test_long_text_kept_in_cell_and_in_print_chunks(tmp_path, cols, length):
    text = "\n".join(f"Строка {n}" for n in range(length))
    path, _ = _write(tmp_path, cols, answer=text)
    book = load_workbook(path)
    try:
        table, page = book.worksheets
        cell = table.cell(2, cols - 1)
        assert cell.font.sz == (10 if length >= 28 else 11)
        assert table.cell(2, cols).font.sz == 11
        assert cell.value == _snapshot(page)[cell.coordinate] == text
        if length >= 28:
            assert table.row_dimensions[2].height == 405
        assert page.max_row >= cols + 1
    finally:
        book.close()


@pytest.mark.parametrize("cols", range(4, 9))
@pytest.mark.parametrize("number", ["1", "004", "17.1", "12-а"])
def test_reopen_does_not_import_snapshot_or_answers(tmp_path, cols, number):
    text = "Выполнить проверку исходных данных."
    path, _ = _write(tmp_path, cols, number=number, text=text, answer="Новая строка из ответа " * 120)
    data = table_remarks(path)
    assert len(data) == 1 and data[0].number == number
    assert text in data[0].text and "Новая строка из ответа" not in data[0].text


@pytest.mark.parametrize("cols", range(4, 9))
@pytest.mark.parametrize("prefix", ["=", "-", "+", "@"])
def test_print_is_not_executable_and_has_no_external_links(tmp_path, cols, prefix):
    text = prefix + "1+1"
    path, _ = _write(tmp_path, cols, answer=text, source=text)
    book = load_workbook(path)
    try:
        table, page = book.worksheets
        for cell in table[2][-2:]:
            assert cell.value == text and cell.data_type == "s" and cell.quotePrefix
            assert _snapshot(page)[cell.coordinate] == text
        assert all(cell.data_type != "f" for ws in book for row in ws for cell in row)
    finally:
        book.close()
    with ZipFile(path) as archive:
        assert all(
            b'TargetMode="External"' not in archive.read(n) for n in archive.namelist() if n.endswith(".rels")
        )


@pytest.mark.parametrize("cols", range(4, 9))
@pytest.mark.parametrize(
    "text", ["А" * 1900, "Значение ±3,4 мг/л. " * 91, "проверка\n" * 41, "Таблица А.2.1\tПриложение 3\n" * 15]
)
def test_end_of_long_cell_on_detailed_sheet(tmp_path, cols, text):
    text += "Итог"
    path, _ = _write(tmp_path, cols, text=text, answer=text, source=text)
    book = load_workbook(path)
    try:
        table, page = book.worksheets
        chunks = _snapshot(page)
        for cell in (table["B2"], *table[2][-2:]):
            assert cell.value == text == chunks[cell.coordinate]
            assert cell.alignment.wrap_text and not cell.alignment.shrink_to_fit
    finally:
        book.close()


@pytest.mark.parametrize("name", ["Контроль", "Таблица изменений", "Ответы на замечания", "Ручной разбор"])
def test_unrelated_books_keep_their_font(name):
    wb = Workbook()
    ws = wb.active
    ws.title = name
    ws.append(["№", "Вопрос"])
    ws.append(["1", "Текст"])
    ws.append(["2", "Длинная запись\n" * 42])
    print_layout.prepare_book(wb)
    assert ws["B3"].font.sz == 11


@pytest.mark.parametrize("word", ["A", "Я", "Ш", "м", "W", "Щ", "пл", "УЭ", "Ша", "Ⅲ"])
@pytest.mark.parametrize("count", [482, 780, 1941])
def test_unbroken_codes_keep_extra_row_space(word, count):
    value = "Начало.\n" + (word * count)[:count] + "\nКонец"
    chunks = list(print_layout._parts(value))
    assert "".join(chunks) == value
    for part in chunks:
        lines = print_layout._lines(part, 61, printing=True)
        assert 1 <= lines <= 14
        assert print_layout._units(part, printing=True) >= print_layout._units(part)


def test_print_code_calibration():
    body = "Начало.\n" + "A" * 482
    assert 11 <= print_layout._lines(body, 61, printing=True) <= 14
    assert print_layout._units("А" * 40, printing=True) > 40
    assert print_layout._units("Ж" * 40, printing=True) == 80
    assert print_layout._units("1" * 39, printing=True) == 39
    assert print_layout._units("A" * 482) == 482
