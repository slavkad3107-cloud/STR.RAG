"""Перенос в распознанном заголовке PDF. Сохраняем исходную цитату."""

import pytest

from test_v0212_source_lengths import find


@pytest.mark.parametrize("title", ["Длина", "Протяжённость", "Протяженность"])
@pytest.mark.parametrize("separator", ["-\n", "\u00ad\r\n", "- \n "])
def test_wrapped_label_stays_in_its_own_row(title, separator):
    text = f"{title} участ{separator}ка, м \n1720,04"
    query = title + " участка"
    for variation in (query, query + " 1720,04 м", query + " 1,72004 км"):
        (row,) = find(variation, text)
        assert row["snippet"] == text
    assert not find(query + " 1,72005 км", text + "\nДлина обочины 1720,05 м")
    assert not find(f"«{query}»", text)
    assert not find(query, text.replace("м ", "м² "))
    assert not find(query, text.replace(separator, "-\n\n"))
    assert not find(query, text.replace("ка,", "ков,"))
    assert not find("код " + query, text)
    assert not find(query, text.replace("1720,04", "Цена, руб.\n1720,04"))


def test_old_literal_and_regular_words_survive():
    plain = "Длина участка по данным изысканий 150 м."
    split = "Длина участ-\nка, м\n150"
    assert {s["page_number"] for s in find("длина участка", plain, split)} == {1, 2}
    assert [s["page_number"] for s in find("«длина участка»", plain, split)] == [1]
    assert [s["page_number"] for s in find("длина участ-", plain, split)] == [2]
    assert not find("длина участка", "Длина участ-\nка, м", "150")
