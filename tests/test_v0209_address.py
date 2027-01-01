"""Импорт адресов замечаний из таблиц с раздельными номерами листа и страницы."""

import pytest

from pmoos.ingest.remark_tables import Table, parse_tables, read_tables


def _parse(columns):
    names, values = zip(*columns)
    return parse_tables([Table("Таблица", [list(names), list(values)])])


@pytest.mark.parametrize(
    "extra,expected",
    [
        (
            [("Том №", "6.2"), ("Пункт", "3.5.2"), ("№ листа", "61"), ("Стр. PDF", "65")],
            "Том 6.2 Пункт 3.5.2 Лист 61 Страница PDF 65",
        ),
        (
            [("Страница PDF", "58"), ("Номер листа", "54"), ("Раздел ПД", "5"), ("П.", "16")],
            "Страница PDF 58 Лист 54 Раздел ПД 5 Пункт 16",
        ),
        ([("Лист №", "22"), ("Стр.", "24"), ("№ тома", "3")], "Лист 22 Страница 24 Том 3"),
        ([("№л.", "11"), ("Стр.\nПДФ", "14"), ("Пункт №", "7")], "Лист 11 Страница PDF 14 Пункт 7"),
        ([("Л.", "7"), ("№ страницы", "9"), ("№ раздела ПД", "6")], "Лист 7 Страница 9 Раздел ПД 6"),
        ([("№листа", "Лист 14"), ("Стр. PDF", "Стр. 15")], "Лист 14 Страница PDF 15"),
        ([("№ стр.", "88"), ("Номер листа", "3–4"), ("№тома", "5.2")], "Страница 88 Лист 3–4 Том 5.2"),
    ],
)
def test_address_aliases_in_file_order(extra, expected):
    main = [("№ замечания", "2.7"), ("Замечание", "Уточнить обоснование."), ("Ответ", "Не брать")]
    assert (
        _parse(extra + main) == _parse(main[::-1] + extra) == [("2.7", f"Уточнить обоснование. {expected}")]
    )


@pytest.mark.parametrize("header", ["№ пункта", "Номер пункта", "№пункта"])
@pytest.mark.parametrize("counter", ["№", "№ замечания", "№ п/п"])
def test_number_can_be_an_address_do_not_guess(header, counter):
    row = [(counter, "13.2"), ("Замечание", "Сверить."), (header, "5.1"), ("№ листа", "7")]
    for cols in (row, row[::-1]):
        with pytest.raises(ValueError, match="«№ замечания».*«Пункт»"):
            _parse(cols)
    # С прежним одинарным номером по-прежнему можно загрузить данные.
    assert _parse(row[1:]) == [("5.1", "Сверить. Лист 7")]
    row[0], row[2] = ("№ замечания", "13.2"), ("Пункт", "5.1")
    assert _parse(row) == [("13.2", "Сверить. Пункт 5.1 Лист 7")]


@pytest.mark.parametrize("alias", ["Том №", "№ листа", "Стр. PDF"])
def test_address_in_xlsx_formula_is_not_plain_text(tmp_path, alias):
    from openpyxl import Workbook

    wb = Workbook()
    sheet = wb.active
    sheet.append(["№", "Замечание", alias, "Ответ"])
    sheet.append(["1", "Сверить.", "=2+3", "=1+2"])
    path = tmp_path / "Адрес замечания.xlsx"
    wb.save(path)
    with pytest.raises(ValueError, match="формула"):
        parse_tables(read_tables(path))
    sheet["C2"] = 5
    wb.save(path)
    rows = parse_tables(read_tables(path))
    assert len(rows) == 1 and rows[0][1].endswith(" 5")


def test_exported_grid_and_old_addresses_can_be_read_again():
    cols = [("№", "31"), ("Замечание", "Сверить документ."), ("Лист", "61"), ("Страница", "65")]
    ordinary = _parse(cols)
    assert ordinary == [("31", "Сверить документ. Лист 61 Страница 65")]
    exported = [
        ("№", "31"),
        ("Тип", "Текст"),
        ("Том ООС", "6.2"),
        ("Замечание", ordinary[0][1]),
        ("Ответ", "Правку не переносить"),
        ("Источник", "Файл"),
        ("Статус", "Черновик"),
        ("№ листа", "61"),
        ("Стр. PDF", "65"),
    ]
    assert _parse(exported[:-2]) == ordinary
    assert _parse(exported[:-1] + [("Стр.", "65")]) == ordinary
    # Из обычного номера страницы нельзя выводить номер страницы PDF.
    with pytest.raises(ValueError, match="Страница PDF"):
        _parse(exported)


def test_two_candidate_numbers_without_any_sheet():
    row = [("№", "7.4"), ("Замечание", "Проверить."), ("№ пункта", "12")]
    with pytest.raises(ValueError, match="«№ замечания».*«Пункт».*«Порядок»"):
        _parse(row)
    assert _parse([("Порядок", "1"), ("№ замечания", "7.4"), ("Замечание", "Проверить.")]) == [
        ("7.4", "Проверить.")
    ]


def test_docx_preserves_sheet_pdf_and_number_in_separate_columns(tmp_path):
    import docx

    doc = docx.Document()
    table = doc.add_table(rows=2, cols=5)
    for col, values in zip(
        table.columns,
        [
            ("№ стр. PDF", "ПДФ № 63"),
            ("№ пункта", "17.3"),
            ("№ листа", "59"),
            ("Замечание", "Сверить срок."),
            ("Ответ", "Пропустить"),
        ],
    ):
        for cell, value in zip(col.cells, values):
            cell.text = value
    path = tmp_path / "Замечания.docx"
    doc.save(path)
    assert parse_tables(read_tables(path)) == [("17.3", "Сверить срок. Страница PDF 63 Лист 59")]
