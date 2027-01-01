"""Сверка сумм в отдельном процессе и проверка его ответа перед показом."""

from copy import deepcopy
from pathlib import Path
import runpy

import fitz
import pytest
from app.gui import server
from pmoos.output import duration_review as dr

samples = runpy.run_path(str(Path(__file__).with_name("test_v0216_duration_total.py")))
older = runpy.run_path(str(Path(__file__).with_name("test_v0214_duration_review.py")))
case = older["case"]


def document(*lines):
    with fitz.open() as pdf:
        pdf.new_page()
        samples["make_page"](pdf, lines)
        return pdf.tobytes()


def folded():
    return document(samples["HEAD"] + "+", "+" + samples["TAIL"])


@pytest.mark.parametrize("a,b", [("+", ""), ("", "+"), ("+", "+")])
def test_review_does_not_decide_on_repeated_operator(a, b):
    raw = document(samples["HEAD"] + a, b + samples["TAIL"])
    result = dr.analyze(raw, 2)
    (item,) = result["totals"]
    assert item["prefix"] == ["2", "5"]
    assert item["terms"] == ["1", "2", "3", "2"]
    assert item["subtotal"] == "8" and item["factor"] == "0,4"
    assert item["computed"] == "10,2" and item["rounded"] == "10"
    assert item["matches"] is (None if a and b else True)
    assert len(item["line_boxes"]) == 2 and not result["durations"]
    assert "original" not in item and "line_texts" not in item
    assert dr.analyze(raw, 1)["totals"] == []


@pytest.mark.parametrize("stored", [True, False])
@pytest.mark.parametrize("found", [True, False])
def test_api_keeps_raw_text_out_of_card_and_result(case, stored, found, monkeypatch):
    monkeypatch.setitem(older["ready"].__globals__, "example", folded)
    q = older["ready"](case)
    citations = older["citations"]
    if stored:
        case.upload.write_bytes(case.raw)
        q.update(citations["previous"]["args"](case))
    if found:
        q["pool"] = "found"
    start = citations["stamp"](case)
    data = server.api_source_page(q, b"" if stored else case.raw)
    assert data["page"] == data["pages"] == 2
    (item,) = data["totals"]
    assert item["matches"] is None and item["repeated_plus"] is True
    assert "line_texts" not in item and "original" not in item
    assert data["sha256"] == case.sha and citations["stamp"](case) == start


@pytest.fixture(scope="module")
def result():
    pdf = folded()
    return pdf, dr._review(pdf, 2)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("kind", "sum"),
        ("factor", "0,41"),
        ("prefix", ["2", "6"]),
        ("terms", ["3", "2", "1", "2"]),
        ("terms", ["8"]),
        ("terms", ["8"] * 33),
        ("subtotal", "8,0"),
        ("computed", "10"),
        ("rounded", "11"),
        ("places", False),
        ("places", 1),
        ("repeated_plus", False),
        ("repeated_plus", 1),
        ("matches", True),
        ("matches", False),
        ("matches", 0),
        ("operator", "="),
        ("printed", "11"),
        ("bbox", [0, 0, 1, 1]),
        ("bbox", [0, True, 5, 6]),
        ("line_boxes", []),
        ("line_boxes", [[0, 0, 1, 1]]),
        ("line_boxes", [[0, 0, 1, 1], [0, 2, 4, float("inf")]]),
        ("original", None),
        ("original", ""),
        ("original", "1" * 1802),
        ("line_texts", None),
        ("line_texts", [9, 10]),
        ("line_texts", ["", ""]),
    ],
)
def test_untrusted_amount_fields(result, key, bad):
    pdf, initial = result
    changed = deepcopy(initial)
    changed["totals"][0][key] = bad
    with pytest.raises(ValueError):
        dr.validate(changed, pdf, 2)


@pytest.mark.parametrize(
    "field",
    [
        "subtotal",
        "kind",
        "computed",
        "matches",
        "original",
        "line_boxes",
        "bbox",
        "line_texts",
        "prefix",
        "terms",
        "operator",
        "printed",
        "repeated_plus",
        "places",
        "rounded",
        "factor",
    ],
)
def test_missing_field(result, field):
    pdf, initial = result
    changed = deepcopy(initial)
    del changed["totals"][0][field]
    with pytest.raises(ValueError):
        dr.validate(changed, pdf, 2)


@pytest.mark.parametrize("bad", [None, {}, 42, [1], [""], [None] * 13])
def test_bad_row_list(result, bad):
    pdf, initial = result
    with pytest.raises(ValueError):
        dr.validate(dict(initial, totals=bad), pdf, 2)


@pytest.mark.parametrize("cut", [2, -2, 7, -7])
def test_forbid_splitting_an_operand(result, cut):
    pdf, initial = result
    changed = deepcopy(initial)
    row = changed["totals"][0]
    line = row["original"].replace("\n", "")
    row["line_texts"] = [line[:cut], line[cut:]]
    row["original"] = "\n".join(row["line_texts"])
    with pytest.raises(ValueError):
        dr.validate(changed, pdf, 2)


def test_same_frame_is_never_counted_twice(result):
    pdf, initial = result
    with pytest.raises(ValueError):
        dr.validate(dict(initial, totals=initial["totals"] * 2), pdf, 2)
    root = dict(dr._check("3", "8", "1", "6"), bbox=initial["totals"][0]["bbox"])
    with pytest.raises(ValueError):
        dr.validate(dict(initial, durations=[root]), pdf, 2)


@pytest.mark.parametrize("op,agrees", [("=", False), ("≈", True)])
def test_equality_is_not_approximation(op, agrees):
    pdf = document("Т=0,099мес+0,006мес" + op + "0,11мес")
    (row,) = dr.analyze(pdf, 2)["totals"]
    assert row["matches"] is agrees
    assert row["computed"] == "0,105" and row["rounded"] == "0,11"
