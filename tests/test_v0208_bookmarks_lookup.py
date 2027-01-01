"""Из сверки в обычный поиск. Строки и индивидуальные расчёты вымышленные."""

from pathlib import Path
import runpy

import pytest

from pmoos.output import noise_individual, table_bookmarks

pytest.importorskip("fitz")
_demo = runpy.run_path(str(Path(__file__).with_name("test_v094_individual.py")))


def summary():
    t = _demo["_summary"]()
    t["individual"] = noise_individual._comparison(t, _demo["_records"]())
    assert noise_individual.consistent(t)
    return t


def test_only_name_from_this_row_even_when_caption_has_inventory():
    t = summary()
    assert table_bookmarks.lookup_terms([t], [dict(number="7.12")]) == [
        dict(term="насос", table="7.12", row="1"),
        dict(term="вентилятор", table="7.12", row="2"),
    ]
    assert not table_bookmarks.lookup_terms([t], [dict(number="7.11")])
    assert not table_bookmarks.lookup_terms([t], [])


def test_no_automatic_equivalence_or_unrelated_terms():
    t = summary()
    t["rows"][1]["name"] = "Работа поливочной машины, La, дБА"
    a, b = _demo["_records"]()
    t["individual"] = noise_individual._comparison(t, [dict(a, equipment="поливомоечная машина"), b])
    assert noise_individual.consistent(t)
    assert t["individual"]["rows"][0]["relation"] == "possible"
    assert table_bookmarks.lookup_terms([t], [dict(number="7.12")]) == [
        dict(term="вентилятор", table="7.12", row="2"),
    ]


def test_skip_changed_and_repeated_terms():
    t = summary()
    next_t = dict(t, number="7.13")
    notes = [dict(number="7.12"), dict(number="7.13")]
    assert len(table_bookmarks.lookup_terms([t, next_t], notes)) == 2
    t["rows"][1]["value"] = "92,0"
    assert not table_bookmarks.lookup_terms([t, next_t], notes)
    t.pop("individual")
    assert not table_bookmarks.lookup_terms([t], notes)
