"""Поиск длины сохраняет исходную цитату и различает графы и единицы."""

from copy import deepcopy

import pytest

from pmoos.output import issue_sources as corpus, source_review
from test_v0212_source_length_note import B, sample
from test_v0212_source_lengths import context, find, text_lookup


@pytest.mark.parametrize(
    "original",
    [
        "Протяженность, м 1720,04",
        "Протяжённость,\u00a0м \r\n 1720.040",
        "Протяжённость, м | 1720,04 |",
        "| Длина участка, м | 1720,040 |",
        "Длина, м\t1720.04",
        "Длина участ-\nка, м \n1720,04 \n\nДругие условия",
        "Длина участ\u00ad\r\nка, м \r\n1720.04",
        "Длина, км 1.72004",
        "Длина участка, км\n1,72004",
        "Длина участка | км | 1,720040",
        "Протяженность | м | 1720.040 | 1200,00",
        "Участок\nм\n1720,04",
        "Протяженность канала 1720.04м.",
        "Протяженность канала 1,72004 км.",
    ],
)
def test_one_exact_value_preserves_source(original):
    ctx = context(original)
    before = deepcopy(ctx)
    first = None
    for query in ("1720,04 м", "1720.040м", "1.72004 км", "1,720040км"):
        (source,) = text_lookup("Учебный", ctx, query)
        assert source["snippet"] == original
        if first is None:
            first = source
        assert first == source
        assert not text_lookup("Учебный", ctx, query, target_files=["ПЛАН.PDF"])
        doc = corpus._document("Учебный", source["file"], ctx)
        item = dict(text=original, loc=source["loc"], sha256="a" * 64, verified=False)
        corpus._verify(source, item, doc)
        _, choices = source_review._choices(doc, source, item, add_found=True)
        assert item["verified"] and len(choices) == 1
        assert next(iter(choices.values())) == dict(source, attribution="specialist")
        assert ctx == before


@pytest.mark.parametrize(
    "text",
    [
        "Протяжённость, м 1720,05",
        "Протяжённость, м 1720,040001",
        "Протяженность, м 11720,04",
        "Протяженность, м\n1720,041",
        "Длина, км 1.720041",
        "Длина, км 1720,04",
        "Длина, м 1,72004",
        "Длина, м −1720,04",
        "Длина, м\n+1720,04",
        "Протяженность, м\n\n1720,04",
        "Протяженность, м\nУчасток Б\n1720,04",
        "Протяженность, м / год 1720,04",
        "Протяженность, м²\n1720,04",
        "Протяженность, м3 1720,04",
        "Протяженность, мм | 1720,04",
        "Протяженность, м\n1720,04\nшт.",
        "Протяженность, м\n1720,04\n/год",
        "Длина, м 1720,04 100",
        "Длина, м 100 1720,04",
        "Длина, м\n100\n1720,04",
        "Длина, м\n1720,04\n100",
        "Длина, м | 100 | 1720,04",
        "Длина, м | 1720,04 | 100",
        "Длина, м | | 1720,04 | |",
        "Длина, м | 1720,04 | руб.",
        "Длина, м\nСтоимость, руб.\n1720,04",
        "Длина, км | 1720,04 | м",
        "Длина, км 1720,04 м",
        "Длина, м\n1,72004 км",
        "Ширина, м 1720,04",
        "Километраж, м 1720,04",
        "Километраж | м | 1720,04",
        "Километраж | 1720,04 | м",
        "Километраж\nм\n1720,04",
        "Километраж дороги 1,72004 км",
        "Пикет 1720,04 м",
        "ПК 1720,04 м",
        "ПК | 1720,04 м",
        "Км 1,72004 км",
        "км 3+ 1720,04 м",
        "ПК 23+1720,04 м",
        "Код | м | 1720,04",
        "Цена | м | 1720,04",
        "Сумма | м | 1720,04",
        "Таблица 1720,04 м",
        "Скорость 1,72004 км / ч",
        "1,72004 км в год",
        "1,72004 км × 2",
        "1,72004 км ²",
    ],
)
def test_no_guessing_from_nearby_number_or_unit(text):
    assert not find("1720,04 м", text)
    assert not find("1.720040 км", text)


@pytest.mark.parametrize("query", ["1790 м", "1790.0м", "1790,000 м", "1.79 км", "1,790 км"])
def test_integer_tens_and_decimal_zeros(query):
    texts = [
        "Длина, м 1790",
        "Длина, м 1790.0",
        "Длина, м 1790,00",
        "Длина, км 1,7900",
        "Длина, м 179",
        "Длина, м 17900",
        "Длина, км 1,7901",
        "Длина, м 1790,000000001",
    ]
    assert {i["page_number"] for i in find(query, *texts)} == {1, 2, 3, 4}


def test_literal_unscoped_and_context_queries():
    text = "Пункт 7.3.2.\nДлина, м 1790.0"
    assert find("пункт 7.3.2 1,79 км", text)
    assert find("длина 1,79 км", text)
    assert not find("пункт 7.3.20 1,79 км", text)
    assert not find("пункт 7.3.2 1,79 км", text.replace("Длина", "Пункт 7.3.3.\nДлина"))
    assert not find("ширина 1,79 км", "Ширина 2 м\n" + text)
    assert not find("1,79", text)
    assert not find("«1790 м»", text)
    assert not find("«1.79 км»", text)
    assert find("1790,00", text)
    assert find("1790,00", "Стоимость 1790,00 руб.")
    assert not find("1790.00", "Стоимость 1790,00 руб.")
    assert find("1790", "Стоимость 1790 руб.")
    assert find("км 3+120", "км 3+120")


def test_units_in_the_query_first_before_truncation():
    direct = "Длина канала 1720,04 м."
    records = find("1720,04 м", *(["Длина, км | 1,72004 |"] * 12 + [direct]))
    assert len(records) == 12 and records[0]["snippet"] == direct


def test_keep_a_conflict_notice_with_converted_query():
    assert sample(snippet=B, query="0,028730 км")
    assert not sample(snippet=B, query="0,028731 км")
    assert not sample(snippet=B, query="28,73 км")


def test_previous_caption_cannot_shadow_fresh_explicit_length():
    assert find("794 м", "Длина, м 10. Участок соединения имеет протяжённость 794 м.")
    assert not find("794 м", "Длина участ-\nка, км\n794 м")


def test_four_digit_measurement_is_not_an_emission_id_and_name():
    from pmoos.output import source_emissions

    for query in ("1790 м", "1790 М"):
        assert not source_emissions.note([], {"snippet": "Длина, м 1790"}, {}, query)
        assert not source_emissions.note([], {"snippet": "Длина, км 1,79"}, {}, query)
        assert "раздельно" in source_emissions.note([], {"snippet": "Код 1790, другая графа м"}, {}, query)
    ordinary = {"snippet": "Участок 1790. Ниже расположен склад"}
    assert "раздельно" in source_emissions.note([], ordinary, {}, "1790 склад")
