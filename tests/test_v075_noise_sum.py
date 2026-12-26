"""Учебные таблицы. Арифметика, распознавание документа и состав группы проверяются отдельно."""
from copy import deepcopy
from decimal import localcontext
import json
import math

import pytest

from pmoos.output.noise_sum import assess


def example(values=("40,0", "40.0"), total="43", *, extra="", heading=None):
    machines = ["подъёмника", "вентилятора", "насоса", "турбины"]
    if heading is None:
        heading = "Одновременная работа " + " и ".join(machines[:len(values)])
    rows = [dict(ordinal="", name=heading, value=extra, page=8)] if heading else []
    for i, value in enumerate(values):
        name = f"Работа на строительной площадке {machines[i]}, La, дБА"
        rows.append(dict(ordinal=str(i + 1), name=name, value=value, page=8 + int(i > 0),
                         cell_boxes=[[1, 2, 3, 4]]))
    return dict(number="7.18", heading=heading, start=8, end=9, total_page=9,
                rows=rows, total=total, issues=[])


def test_equal_levels_of_different_machines_count_twice_and_preserve_pdf_metadata():
    original = example()
    before = deepcopy(original)
    result = assess(original)
    assert result["status"] == "match" and result["calculated"] == "43,01"
    assert result["warnings"] == []
    assert {k: result[k] for k in before} == before
    result["rows"][1]["cell_boxes"][0][0] = 100
    result["issues"].append("Введено после сверки")
    assert original == before


@pytest.mark.parametrize(("values", "total", "expected"), [
    (["40", "40"], "43", "uncertain"),
    (["40,0", "40,0"], "43,0", "uncertain"),
    (["40,00", "40,00"], "43,0", "match"),
    (["40,00", "40,00"], "43,00", "mismatch"),
    (["40", "50,0"], "50", "uncertain"),
    (["40,0", "50,0"], "50", "match"),
    (["40.00", "40.00"], "44", "mismatch"),
    (["40.00", "40.00"], "42", "mismatch"),
    (["42"], "43", "uncertain"),   # Касание границ в 42,5
    (["42"], "41", "uncertain"),
    (["42.00"], "42", "match"),
])
def test_status_is_computed_before_display_rounding(values, total, expected):
    result = assess(example(values, total))
    assert result["status"] == expected
    assert result["calculated"] and result["interval"]
    if expected != "match":
        assert any("округлен" in w.lower() for w in result["warnings"])


def test_mixed_precision_uses_bound_of_each_cell_and_outward_display():
    result = assess(example(["40", "50,0"], "50"))
    assert result["calculated"] == "50,41"
    low, high = [float(x.replace(",", ".")) for x in result["interval"].split(" … ")]
    lower = 10 * math.log10(10**3.95 + 10**4.995)
    upper = 10 * math.log10(10**4.05 + 10**5.005)
    assert 0 <= lower - low < .001
    assert 0 <= high - upper < .001
    assert low < 50.5 < high


def test_hypothetical_heading_value_cannot_turn_mismatch_into_match():
    result = assess(example(total="45", extra="40,0"))
    assert result["status"] == "mismatch"
    assert result["calculated"] == "43,01"
    assert result["interval"] == assess(example(total="45"))["interval"]
    assert any("40,0" in w and "не включено" in w for w in result["warnings"])
    assert any("гипотеза" in w and "44,77" in w and "нельзя" in w for w in result["warnings"])


def test_composition_warning_is_independent_of_sum_and_unused_value():
    result = assess(example(heading="Одновременная работа турбины и насоса", extra="0"))
    assert result["status"] == "match"
    assert any("состав" in w and "подзаголовке" in w for w in result["warnings"])
    assert any("0 дБА" in w and "не включено" in w for w in result["warnings"])


def test_reordered_heading_and_wordwrap_do_not_create_false_conflict():
    table = example(heading="Одновременная работа вентилятора и подъемника")
    table["rows"][2]["name"] = "Работа на строительной площадке венти- лятора, Lа, дБA"
    assert not assess(table)["warnings"]


def test_missing_heading_is_not_evidence_for_simultaneous_operation():
    result = assess(example(heading=""))
    assert result["status"] == "match"
    assert any("Нет подзаголовка" in w for w in result["warnings"])


@pytest.mark.parametrize("reason", [
    "Распознана другая единица измерения.", "Продолжение утрачено.", "Повторный итог.",
])
def test_parse_issue_prevents_any_sum_including_hypothesis(reason):
    table = example(extra="40")
    table["issues"] = [reason]
    result = assess(table)
    assert result["issues"] == [reason]
    assert result["status"] == "unavailable" and not result["calculated"] and not result["interval"]
    assert "44,77" not in str(result["warnings"])


@pytest.mark.parametrize("value", ["", " ", "—", "6,3 11,2", "16*", "₋5", "4..5", "3e2",
                                   "NaN", "Infinity", "20 дБ", None, True, 0, "0." + "0" * 80])
def test_unreadable_or_ambiguous_value_never_becomes_zero(value):
    for table in (example([value, "40"]), example(total=value)):
        result = assess(table)
        assert result["status"] == "unavailable" and result["warnings"]
        assert not result["calculated"] and not result["interval"]
        json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("damage", ["empty", "no_rows", "repeat", "missing", "no_name", "unit_only", "no_number",
                                    "wrong_heading", "two_headings", "broken_heading", "bad_row"])
def test_no_partial_sum_when_a_row_is_missing_or_ambiguous(damage):
    table = example()
    rows = table["rows"]
    if damage == "empty":
        del rows[1:]
    elif damage == "no_rows":
        table["rows"] = None
    elif damage == "repeat":
        rows[2]["ordinal"] = "1"
    elif damage == "missing":
        rows[2]["ordinal"] = "3"
    elif damage == "no_name":
        rows[2]["name"] = ""
    elif damage == "unit_only":
        rows[2]["name"] = "Работа на строительной площадке —, La, дБА"
    elif damage == "no_number":
        rows[2]["ordinal"] = ""
    elif damage == "wrong_heading":
        rows[0]["name"] = "Вентилятор"
    elif damage == "two_headings":
        rows.insert(0, rows[0].copy())
    elif damage == "broken_heading":
        rows[0]["value"] = "12 13"
    else:
        rows.append(None)
    result = assess(table)
    assert result["status"] == "unavailable" and result["warnings"]
    assert not result["calculated"] and not result["interval"]


def test_signed_levels_and_stability_far_outside_normal_range():
    with localcontext() as ctx:
        ctx.prec = 4
        result = assess(example(["−1,0", "+0,0"], "3"))
        assert result["calculated"] == "2,54"
        stable = assess(example(["4000,0", "-4000,0"], "4000"))
        assert stable["calculated"] == "4000,00" and stable["status"] == "match"
        assert ctx.prec == 4
