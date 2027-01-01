"""Учебный PDF с независимым шрифтом и перестановкой объектов в потоке."""

import json

import fitz
import pytest

from pmoos.output.duration_math import inspect_page


def formula(
    p,
    *,
    coefficient="6,00",
    numerator="1",
    denominator="8",
    printed="3,0",
    symbol="Т",
    operator="×",
    compare="≈",
    degree="3",
    unit="мес",
    mode="",
    reverse=False,
    x=44,
    y=64,
    size=12,
    dot=False,
):
    f = fitz.Font("helv")
    p.insert_font(fontname="Dur", fontbuffer=f.buffer)
    h = size

    def length(t):
        return f.text_length(t, fontsize=h)

    prefix = f"{symbol} = {coefficient} {operator} "
    radical = x + length(prefix)
    left = radical + length("√")
    width = max(length(numerator), length(denominator)) + 0.08 * h
    center = left + width / 2
    tail = left + width + 0.25 * h
    expression = f"{compare} {printed}{unit}" + ("." if dot else "")
    items = [
        (x, y + 0.28 * h, prefix, h, "prefix"),
        (radical, y + 0.28 * h, "√", h, "radical"),
        (center - length(numerator) / 2, y - 0.5 * h, numerator, h, "numerator"),
        (center - length(denominator) / 2, y + 0.97 * h, denominator, h, "denominator"),
        (radical - 0.12 * h, y - 0.76 * h, degree, 0.58 * h, "degree"),
        (tail, y + 0.28 * h, expression, h, "tail"),
    ]
    if reverse:
        items.reverse()
    if mode == "dark":
        p.draw_rect((x - 8, y - 2 * h, tail + 80, y + 1.6 * h), color=None, fill=(0, 0, 0))
    for x_pos, b, text, font, key in items:
        if mode == "shift" and key == "denominator":
            x_pos += 0.4 * h
        if mode == "swapped" and key in ("degree", "denominator"):
            b += 1.73 * h if key == "degree" else -1.73 * h
        if mode == "big" and key == "degree":
            font = h
        if mode == "missing" and key == "degree":
            continue
        morph = (
            (fitz.Point(x_pos, b), fitz.Matrix(1, 2.1)) if key == "radical" and mode != "detached" else None
        )
        p.insert_text(
            (x_pos, b),
            text,
            fontsize=font,
            fontname="Dur",
            morph=morph,
            render_mode=3 if mode == "hidden" and key == "numerator" else 0,
            color=(1, 1, 1) if mode == "white" and key == "denominator" else (0, 0, 0),
            fill_opacity=0.03 if mode == "pale" and key == "degree" else 1,
        )
    for i, t in enumerate((y - 1.6 * h, y - 0.04 * h)):
        if mode in (("no_top" if i == 0 else "no_divider"), "no_bars"):
            continue
        p.draw_rect((left, t, left + width, t + 0.07 * h), color=None, fill=(0, 0, 0))
    if mode == "third":
        p.draw_rect((left, y - 0.2 * h, left + width, y - 0.13 * h), color=None, fill=(0, 0, 0))
    if mode == "cover":
        p.draw_rect((left, y + 0.2 * h, left + width, y + 1.2 * h), color=None, fill=(1, 1, 1))
    if mode == "mark":
        p.draw_line((left - 0.5 * h, y + 0.5 * h), (tail, y + 0.5 * h))
    if mode == "minus":
        p.draw_rect((x - 1.6 * h, y - 0.04 * h, x - 0.8 * h, y + 0.04 * h), color=None, fill=(0, 0, 0))
    if mode == "annotation":
        p.add_rect_annot((left, y + 0.1 * h, left + width, y + 1.2 * h))
    if mode == "image":
        stamp = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 20, 20))
        stamp.clear_with(255)
        p.insert_image(fitz.Rect(left, y - 0.9 * h, left + width, y - 0.1 * h), pixmap=stamp)
    if mode in ("extra", "overlap", "plus", "extension"):
        x_pos, b, word = {
            "extra": (tail + length(expression) + 1, y + 0.28 * h, "+ 1"),
            "overlap": (center - 1, y + 0.97 * h, "5"),
            "plus": (x - 10, y + 0.28 * h, "+"),
            "extension": (tail + length(expression) + 1, y + 0.28 * h, "/год"),
        }[mode]
        p.insert_text((x_pos, b), word, fontsize=h, fontname="Dur")
    if mode == "rotate":
        p.set_rotation(90)
    if mode == "clip":
        p.set_cropbox(fitz.Rect(0, y - h, p.rect.width, p.rect.height))
    if mode == "bottom":
        p.set_cropbox(fitz.Rect(0, 0, p.rect.width, y + h))
    return (x, y, tail)


def read(**options):
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=180)
        formula(page, **options)
        with fitz.open(stream=doc.tobytes(), filetype="pdf") as check:
            return inspect_page(check[0])


@pytest.mark.parametrize(
    "options", [{}, {"reverse": True}, {"dot": True}, {"symbol": "T", "size": 10}, {"size": 17}]
)
def test_visible_formula_and_closed_contract(options):
    (row,) = read(**options)
    assert set(row) == {
        "original",
        "coefficient",
        "numerator",
        "denominator",
        "printed",
        "places",
        "computed",
        "rounded",
        "matches",
        "bbox",
    }
    assert row["coefficient"] == "6,00" and row["numerator"] == "1" and row["denominator"] == "8"
    assert row["places"] == 1 and row["printed"] == "3,0"
    assert row["computed"] == "3" and row["rounded"] == "3,0" and row["matches"] is True
    assert "√" in row["original"] and "3,0мес" in row["original"]
    assert row["bbox"][0] < 44 < row["bbox"][2] and row["bbox"][1] < 64 < row["bbox"][3]
    assert json.loads(json.dumps(row)) == row


@pytest.mark.parametrize(
    "mode",
    [
        "hidden",
        "white",
        "pale",
        "cover",
        "dark",
        "mark",
        "annotation",
        "overlap",
        "missing",
        "swapped",
        "shift",
        "big",
        "third",
        "no_bars",
        "no_top",
        "no_divider",
        "plus",
        "extension",
        "extra",
        "rotate",
        "clip",
        "bottom",
        "minus",
        "detached",
        "image",
    ],
)
def test_ambiguous_or_invisible_is_not_offered(mode):
    assert not read(mode=mode)


@pytest.mark.parametrize(
    "options",
    [
        {"denominator": "0"},
        {"degree": "2"},
        {"degree": "4"},
        {"symbol": "H"},
        {"operator": "+"},
        {"compare": "="},
        {"unit": "кг"},
        {"unit": "мес/год"},
        {"numerator": "1,2.1"},
        {"numerator": "1+0"},
        {"numerator": "-2"},
        {"numerator": "0"},
        {"coefficient": "0"},
        {"coefficient": "6+1"},
        {"coefficient": "7.2.1"},
        {"printed": "3,0,0"},
        {"printed": "1e8"},
        {"printed": "1+2"},
        {"printed": "3,0000001"},
    ],
)
def test_only_the_prescribed_shape(options):
    assert not read(**options)


def test_precise_half_up_and_preservation_of_decimal_spelling():
    (row,) = read(coefficient="1.005", numerator="9", denominator="9", printed="1.00")
    assert row["printed"] == "1.00" and row["coefficient"] == "1.005" and row["places"] == 2
    assert row["computed"] == "1,005" and row["rounded"] == "1,01" and row["matches"] is False


def test_repeated_values_keep_their_own_location_and_limit():
    with fitz.open() as doc:
        p = doc.new_page(width=400, height=1100)
        for i in reversed(range(14)):
            formula(p, y=45 + 72 * i)
        rows = inspect_page(p)
        assert len(rows) == 12
        assert all(r["bbox"][1] < 45 + 72 * i < r["bbox"][3] for i, r in enumerate(rows))


def test_text_alone_is_not_a_visible_printed_fraction():
    with fitz.open() as doc:
        p = doc.new_page()
        assert inspect_page(p) == []
        p.insert_font(fontname="Dur", fontbuffer=fitz.Font("helv").buffer)
        p.insert_text((30, 70), "Т = 6,00 × √1\n8\n3\n≈3,0мес", fontname="Dur")
        assert inspect_page(p) == []


def test_hidden_second_reading_cannot_change_the_neighbors():
    with fitz.open() as doc:
        p = doc.new_page(width=400, height=380)
        formula(p, y=55, coefficient="4")
        formula(p, y=146, mode="hidden")
        formula(p, y=238, coefficient="5")
        formula(p, y=320, mode="cover")
        data = doc.tobytes(no_new_id=True)
        rows = inspect_page(p)
        assert [r["coefficient"] for r in rows] == ["4", "5"]
        assert rows == inspect_page(p)
        assert data == doc.tobytes(no_new_id=True)


def test_denominator_three_and_index_three_are_separate():
    (row,) = read(coefficient="4,2", numerator="1,25", denominator="3", printed="3,0")
    assert row["denominator"] == "3" and row["numerator"] == "1,25"
    assert row["rounded"] == "3,1" and row["computed"] == "3,136983323" and not row["matches"]
