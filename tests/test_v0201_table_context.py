"""Различение явной ссылки на таблицу и исключённого либо чужого адреса."""

from copy import deepcopy
import pytest
from pmoos.output import book_tables as bt
from pmoos.output.answers_table import review_flags
from pmoos.output.docx_writer import _loc_reason
from pmoos.table_refs import table_labels

BOOK = "Книга том 8.3.pdf"
REF = "том 8.3 (табл. 4.12)"
LOC = "Том 8.3, п. 9.2, Таблица 9.18 (стр. 75)"


@pytest.mark.parametrize(
    "prefix",
    [
        "Исключить ",
        "Исключите ",
        "Нужно исключить из рассмотрения ",
        "Не использовать ",
        "Не учитывать ",
        "Не рассматривать ",
        "Не применять ",
        "Не ссылаться на ",
        "Не ",
        "Согласно внешнему справочнику ",
        "Сторонний проект, ",
        "В чужом проекте ",
        "Из внешнего справочника «",
        "Согласно СП 9999.1-2001, ",
        "По справочнику «Техника», ",
    ],
)
@pytest.mark.parametrize("ref", [REF, "том 8.3, п.4.6, таблица 4.12"])
def test_other_reference(prefix, ref):
    assert not bt.requested(prefix + ref + ".", BOOK)
    assert bt.requested(prefix + ref + ". Проверить том 8.3 (табл. 2.8).", BOOK) == {"2.8"}


@pytest.mark.parametrize(
    "tail",
    [
        "не относится к данному объекту",
        "не относится к проекту",
        "исключить",
        "не использовать",
        "исключён из рассмотрения",
        "не принимать во внимание",
        "— другой объект",
        "из другого проекта",
        "другого объекта",
        "внешнего справочника",
        "ГОСТ 999.1",
    ],
)
def test_exclusion_after(tail):
    assert not bt.requested(REF + " " + tail + ".", BOOK)
    assert bt.card_tables("Том 8.3 (табл. 4.11). " + REF + " " + tail + ".", ["8.3"]) == ["4.11"]


@pytest.mark.parametrize(
    "text",
    [
        "Не исключать " + REF,
        REF + " не исключать.",
        "Исключить повтор в томе 8.3 (табл. 4.12).",
        "Исключить ошибку. " + REF,
        "Исключить из тома 8.3 (табл. 4.12) неверную запись.",
        REF + " исключить ошибочную строку.",
        REF + " не соответствует проекту.",
        REF + " не относится к этапу строительства.",
        REF + " не содержит данных.",
        REF + "; исключить том 8.1 (табл. 9.3).",
        REF + ", а том 8.1 (табл. 9.3) внешнего справочника исключить.",
        "Уточнить уровень внешнего шума в томе 8.3 (табл. 4.12).",
        "Том 8.3, п. 6.4, таблица 4.12. Затем проверить том 8.1, таблица 9.3.",
        "Том 8.3, п. 6.4, табл. 4.12; том 8.1, таблица 9.3.",
        "Том 8.3, п. 6.4, табл. 4.12. Внешний справочник не учитывать.",
    ],
)
def test_keep_valid(text):
    assert bt.requested(text, BOOK) == {"4.12"}


@pytest.mark.parametrize("bad", ["4.12а", "4.12/4.15", "4.12.A", "4.12, а также 1.5", "4.12.123456"])
def test_partial_address_rejected(bad):
    assert not bt.requested("Том 8.3, таблица " + bad, BOOK)


def test_disjoint_tables_do_not_rely_on_saved_flags():
    item = dict(
        remark="Проверить " + REF + ".",
        edit_location=LOC,
        target_volumes=["8.3"],
        sources=[],
        status="accepted",
        location_item_mismatch=False,
        location_mismatch=False,
    )
    before = deepcopy(item)
    message = bt.table_difference(item)
    assert "4.12" in message and "9.18" in message and "75" not in message
    assert message in review_flags(item)
    assert message in _loc_reason(item, LOC)
    assert not _loc_reason(item, "Том 8.3, Таблица 4.12")
    assert item == before


@pytest.mark.parametrize(
    "change",
    [
        dict(edit_location="Том 8.3, таблицы 4.12 и 4.14"),
        dict(edit_location="Том 8.3, пункт 9.18"),
        dict(edit_location="Том 8.1, таблица 9.18"),
        dict(target_volumes=["8.1", "8.3"]),
        dict(remark="См. таблицу 4.12."),
        dict(remark="Исключить " + REF),
        dict(no_change=True),
    ],
)
def test_no_guesses(change):
    row = dict(remark="Проверить " + REF + ".", edit_location=LOC, target_volumes=["8.3"])
    row.update(change)
    assert not bt.table_difference(row)


def test_item_is_not_an_extra_table():
    assert table_labels("Таблица 4.11; п. 4.5, Таблица 4.13", in_location=True) == {"4.11", "4.13"}
    assert table_labels("Таблица П.5.5", in_location=True) == {"П.5.5"}
