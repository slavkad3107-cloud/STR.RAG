"""Типографский дефис на переносе и несовместимая единица после него."""

import pytest

from test_v0212_source_lengths import find


@pytest.mark.parametrize("sep", ["-\n", "\u00ad\n", "\u2010\n", "\u2011\r\n"])
def test_wrapped_title_hyphen_variants_preserve_the_label_and_quote(sep):
    text = f"Длина участ{sep}ка, м\n1240"
    for query in ("Длина участка", "Длина участка 1,24 км", "1240 м"):
        (row,) = find(query, text)
        assert row["snippet"] == text
    assert not find("«Длина участка»", text)
    assert not find("Длина участка 1240 км", text)
    assert not find("Длина участка 1,24 км", text + "\nкм")


@pytest.mark.parametrize("sign", ["\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2212"])
def test_wrapped_title_does_not_authorize_a_second_different_unit(sign):
    text = f"Длина участ{sign}\nка, м\n"
    for quantity in ("1240 км", "1240 | км", "км | 1240"):
        assert not find("1240 км", text + quantity)
    if sign not in "\u2010\u2011":
        assert not find("Длина участка", text + "1240")
        assert not find("1240 м", text + "1240")
