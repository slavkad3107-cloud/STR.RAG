"""Явные дополнительные адреса в повторно загружаемой форме ответов."""

import pytest
from pmoos.ingest.remark_tables import Table, parse_tables


def _grid(text, extra, formulas=None):
    cols = [
        ("№", "2.7 ⚠ПРОВЕРИТЬ"),
        ("Тип", "Сверка"),
        ("Том ООС", "7.4"),
        ("Замечание", text),
        ("Ответ", "Старый ответ"),
        ("Источник", "Старый документ"),
        ("Статус", "Черновик"),
        *extra,
    ]
    return Table("Ответы", [list(row) for row in zip(*cols)], formulas or set())


@pytest.mark.parametrize("heading", ["Номер стр. PDF", "Стр. ПДФ №", "страница PDF №", "№ стр. ПДФ"])
def test_new_location_in_export_is_read(heading):
    file = _grid("Сверить.", [("№ листа", "54"), (heading, "58")])
    assert parse_tables([file]) == [("2.7", "Сверить. Лист 54 Страница PDF 58")]


@pytest.mark.parametrize("text", ["Лист 5", "Сверить. Лист 5.", "Лист 5 Страница PDF 9", "Проверить ЛИСТ 5."])
def test_same_number_remains_single(text):
    assert parse_tables([_grid(text, [("№ листа", "5")])]) == [("2.7", text)]


@pytest.mark.parametrize(
    "text",
    ["Лист 51", "Лист 5.1", "Лист 5–7", "Лист 5 – 7", "Лист 5, 6", "Лист 5/7", "Лист 5 и лист 6", "Лист 7"],
)
def test_conflicting_address_is_not_silently_discarded(text):
    with pytest.raises(ValueError, match="Строка 2.*Сверьте графу"):
        parse_tables([_grid(text, [("Лист", "5")])])


def test_extra_column_with_formula_stops_even_when_cached_cell_is_empty():
    with pytest.raises(ValueError, match="формула"):
        parse_tables([_grid("Сверить.", [("Стр. ПДФ", "")], {(1, 7)})])


def test_repeated_headers_and_blank_extensions():
    f = _grid("Проверить.", [("№ листа", ""), ("Пункт", "")])
    f.rows.extend([list(f.rows[0]), ["4", "Тип", "7", "Уточнить.", "", "", "", "6", "9"]])
    assert parse_tables([f]) == [("2.7", "Проверить."), ("4", "Уточнить. Лист 6 Пункт 9")]


@pytest.mark.parametrize(
    "extra",
    [
        [("№ листа", "6"), ("Л.", "8")],
        [("П.", "6"), ("№ п.", "8")],
        [("Стр. ПДФ №", "6"), ("№ страницы PDF", "8")],
    ],
)
def test_export_with_two_address_columns_cannot_pick_one(extra):
    with pytest.raises(ValueError, match="Две графы одного адреса"):
        parse_tables([_grid("Уточнить.", extra)])


@pytest.mark.parametrize("text", ["Лист 5 и 6", "Лист 5 или 6", "Лист 5 по 9"])
def test_address_list_in_old_text_needs_review(text):
    with pytest.raises(ValueError, match="Сверьте графу"):
        parse_tables([_grid(text, [("Лист", "5")])])
