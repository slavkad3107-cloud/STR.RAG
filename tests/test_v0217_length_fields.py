"""Явная длина не подтверждается датой, пикетажем либо чужой графой таблицы."""

import pytest

from test_v0212_source_lengths import find


@pytest.mark.parametrize(
    "heading",
    [
        "ПК.",
        "П.К.",
        "П. К.",
        "PK",
        "ПK",
        "PК",
        "ПК №",
        "ПК начала",
        "ПК конца",
        "Километровый знак",
        "Км автодороги",
        "Код:",
        "Пункт №",
        "Цена, руб.",
        "Стоимость, руб.",
    ],
)
def test_do_not_turn_identifier_or_wrong_column_into_an_equivalent_measurement(heading):
    rows = (heading + " | м | 1240", heading + " | 1240 | м", heading + " | 1,24 | км")
    for query in ("1240 м", "1,24 км"):
        assert not find(query, *rows)


@pytest.mark.parametrize(
    "text",
    [
        "Дата: 12.05 м",
        "Дата съёмки | 12.05 | м",
        "Дата выдачи | м | 12.05",
        "Дата составления: 12.05 м",
        "Дата: | м | 12.05",
        "Дата съёмки | 12.05.2024 | м",
    ],
)
def test_date_is_not_a_length_but_literal_date_is_still_available(text):
    for query in ("12,05 м", "0,01205 км"):
        assert not find(query, text)
    assert find("«12.05.2024»", "Дата съёмки 12.05.2024")


@pytest.mark.parametrize(
    "title",
    [
        "Протяжённость участка (км)",
        "Длина, км:",
        "Длина, мм",
        "Длина участка, см",
        "Объём, м³",
        "Площадь, м²",
        "Длина, м/год",
        "Расстояние, км:",
        "Ширина, км",
    ],
)
def test_table_title_and_cell_must_be_consistent(title):
    for tail in (" | 1240 м", " | м | 1240", " | 1240 | м", "\n1240 м"):
        assert not find("1,24 км", title + tail)


@pytest.mark.parametrize("next_cell", ["т/год", "руб./м", "кв. м", "куб.м.", "компл.", "| км", "| мм"])
def test_wrapped_title_does_not_absorb_next_unit(next_cell):
    for title in ("Длина", "Длина участ-\nка"):
        text = f"{title}, м\n1240\n{next_cell}"
        assert not find("1,24 км", text)
        assert not find("длина участка 1240 м", text)


@pytest.mark.parametrize("title", ["Длина участка", "Протяженность", "Длина участ-\nка"])
def test_numbered_next_work_is_not_a_square_power(title):
    text = f"{title}, м\n1240\n2\nРемонт\nшт\n1"
    (found,) = find("1,24 км", text)
    assert "1240" in found["snippet"]
    assert not find("1,24 км", f"{title}, м\n1240\n2")


@pytest.mark.parametrize(
    "text",
    [
        "ПК 13+00. Длина дороги 1240 м.",
        "Длина участка, м | 1240 м",
        "Протяжённость участка (м) | 1240 м",
        "Длина, км: 1,24 км",
        "Трубопровод | м | 1240 | 750,50",
        "Дата: 12.05.2024\nПротяжённость, м 1240",
        "Длина, м\n1240\nЦена, руб.\n530",
        "Длина кабеля 1240.000 м",
        "Протяжённость, м\n1240\nСледующий показатель",
    ],
)
def test_number_with_an_independent_length_caption_remains_verbatim(text):
    for query in ("1240 м", "1,24 км"):
        (row,) = find(query, text)
        assert row["snippet"] in text


def test_decimal_centimeter_is_not_a_neighbor_value():
    text = "Протяжённость, м\n1240,05"
    assert find("1,24005 км", text) and not find("1,24006 км", text)
    assert not find("1240,05 км", text)
    assert find("пк 3+20", "ПК 3+20")
