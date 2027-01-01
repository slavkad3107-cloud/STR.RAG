"""Служебное место в списке, номер замечания и отдельный адрес документа."""

import pytest

from pmoos.ingest.remark_tables import Table, parse_tables


def _read(head, row):
    return parse_tables([Table("Ведомость", [head, row])])


@pytest.mark.parametrize("tail", [[], ["Ответ", "Источник"]])
def test_counter_and_old_point_number(tail):
    header = ["№ п/п", "№ пункта", "Замечание", *tail]
    row = ["1", "12.4", "Уточнить срок.", *([""] * len(tail))]
    assert _read(header, row) == [("12.4", "Уточнить срок.")]
    assert _read(header[::-1], row[::-1]) == [("12.4", "Уточнить срок.")]


@pytest.mark.parametrize("name", ["Лист", "№ листа", "Стр. PDF", "Ссылка на материалы"])
def test_explicit_address_does_not_resolve_two_ids(name):
    with pytest.raises(ValueError, match="Неясно, где номер"):
        _read(["№ п/п", "№ пункта", "Замечание", name], ["1", "9", "Уточнить.", "5"])


@pytest.mark.parametrize(
    "left,right",
    [
        ("Лист", "№ листа"),
        ("Лист", "Лист"),
        ("Пункт", "П."),
        ("Стр. PDF", "Страница PDF"),
        ("№ стр. ПДФ", "Стр. PDF"),
        ("Том №", "№ тома"),
    ],
)
def test_same_address_twice_fails_closed(left, right):
    with pytest.raises(ValueError, match="Две графы одного адреса"):
        _read(["№ замечания", "Замечание", left, right], ["12.4", "Уточнить.", "56", "91"])


def test_separate_locations_remain_distinct():
    assert _read(["№", "Замечание", "№ листа", "№ стр. ПДФ"], ["12", "Уточнить.", "56", "91"]) == [
        ("12", "Уточнить. Лист 56 Страница PDF 91")
    ]
