"""Видимые единицы измерения, дробные части и границы расчёта на листе ПОС."""

from copy import deepcopy
from pathlib import Path
import runpy

import fitz
import pytest

from pmoos.output import duration_review as dr


make_page = runpy.run_path(str(Path(__file__).with_name("test_v0216_duration_total.py")))["make_page"]
PLAIN = "Т = 5мес + 2мес = 7мес"
LEFT = "Т = 2мес+1,23мес+0,5×(3мес"
RIGHT = "6мес) ≈ 7,7мес"


def page_bytes(*lines, alter=None):
    with fitz.open() as doc:
        page = make_page(doc, lines)
        if alter:
            alter(doc, page)
        return doc.tobytes()


def totals(raw):
    return dr.validate(dr._review(raw, 1), raw, 1)["totals"]


@pytest.mark.parametrize(
    "old,new,lines",
    [
        ("год", "мес", [PLAIN.replace("мес", "год")]),
        ("дня", "мес", [PLAIN.replace("мес", "дня", 1)]),
        ("А", "Т", [PLAIN.replace("Т", "А")]),
        ("год", "мес", [LEFT.replace("мес", "год") + "+", RIGHT]),
        ("дня", "мес", [LEFT + "+", "+" + RIGHT.replace("мес", "дня", 1)]),
    ],
)
def test_wrong_visible_unit_or_variable(old, new, lines):
    def alter(doc, page):
        cmap = int(doc.xref_get_key(page.get_fonts()[0][0], "ToUnicode")[1].split()[0])
        stream = doc.xref_stream(cmap)
        for actual, extracted in zip(old, new):
            glyph = fitz.Font("helv").has_glyph(ord(actual))
            assert glyph > 0
            pair = f"1 beginbfchar\n<{glyph:04x}> <{ord(extracted):04x}>\nendbfchar\n".encode()
            stream = stream.replace(b"endcmap", pair + b"endcmap")
        doc.update_stream(cmap, stream)

    raw = page_bytes(*lines, alter=alter)
    with fitz.open(stream=raw, filetype="pdf") as restored:
        assert old not in restored[0].get_text()
    assert totals(raw) == []


@pytest.mark.parametrize("label", ["2 + 3", "2,0 + К", "1,5 × К", "(2)", "2", "1,5%"])
@pytest.mark.parametrize("shape", ["stroke", "fill"])
def test_compound_denominator_cannot_disappear(label, shape):
    def place(doc, page):
        x = next(c[3][0] for s in page.get_texttrace() for c in s["chars"] if chr(c[0]) == "2")
        if shape == "stroke":
            page.draw_line((x - 6, 70), (x + 34, 70), width=0.6)
        else:
            page.draw_rect((x - 6, 70, x + 34, 70.7), color=None, fill=(0, 0, 0))
        page.insert_text((x + 1, 82), label, fontsize=10, fontname="Dur")
        page.insert_text((352, 82), "Соседняя графа", fontsize=10, fontname="Dur")

    assert totals(page_bytes(PLAIN, alter=place)) == []


@pytest.mark.parametrize("power", ["2", "−1"])
def test_column_note_cannot_hide_a_power(power):
    def place(doc, page):
        x = next(c[3][0] for s in page.get_texttrace() for c in s["chars"] if chr(c[0]) == "2")
        page.insert_text((x + 8, 50), power, fontsize=7, fontname="Dur")
        page.insert_text((320, 50), "Раздел", fontsize=7, fontname="Dur")

    assert totals(page_bytes(PLAIN, alter=place)) == []


@pytest.mark.parametrize(
    "addition", ["(+ 3 мес.)", "(− 1 мес.)", "и ещё 4 мес.", "(× 2)", "плюс ещё 1 месяц"]
)
def test_parenthesized_extra_terms(addition):
    assert not totals(page_bytes(PLAIN, addition))


@pytest.mark.parametrize(
    "caption", ["Подготовительный период 1,0 мес.", "в том числе 1 мес.", "включая 1 мес."]
)
def test_explanatory_text_is_not_an_addition(caption):
    (row,) = totals(page_bytes(PLAIN, caption))
    assert row["matches"] is True


@pytest.mark.parametrize("mode", ["overlap", "distance", "width", "decimal", "separator", "unit"])
def test_check_rejects_bad_positions_and_broken_operands(mode):
    raw = page_bytes(LEFT + "+", RIGHT)
    original = dr._review(raw, 1)
    assert dr.validate(original, raw, 1)["totals"][0]["matches"] is True
    broken = deepcopy(original)
    row = broken["totals"][0]
    a, b = row["line_boxes"]
    if mode == "overlap":
        b[1] = a[1] + 0.1
    elif mode == "distance":
        b[1] += 100
        b[3] += 100
        row["bbox"][3] += 100
    elif mode == "width":
        a[2] = a[0] + 1
        row["bbox"][2] = b[2]
    else:
        source, replacement = {
            "decimal": ("0,5", "0,\n5"),
            "separator": ("1,23", "1 ,23"),
            "unit": ("мес", "м\nес"),
        }[mode]
        row["line_texts"][0] = row["line_texts"][0].replace(source, replacement)
        row["original"] = "\n".join(row["line_texts"])
    with pytest.raises(ValueError):
        dr.validate(broken, raw, 1)


@pytest.mark.parametrize("operator,answer", [("≈", True), ("=", False)])
@pytest.mark.parametrize("first,second", [("+", ""), ("", "+"), ("+", "+")])
def test_exact_weighted_half_and_wrap(operator, answer, first, second):
    raw = page_bytes("Т=1мес+2мес+0,25×(0,5мес" + first, second + "0,6мес)" + operator + "3,28мес")
    (row,) = totals(raw)
    assert row["computed"] == "3,275" and row["rounded"] == "3,28"
    assert row["matches"] is (None if first and second else answer)
