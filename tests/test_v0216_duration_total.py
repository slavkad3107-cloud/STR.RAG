"""Короткие примеры для проверки сумм по печати, без проекта и модели."""

from decimal import localcontext
import json

import fitz
import pytest

from pmoos.output.duration_total import inspect_page


PLAIN = "Т = 1,20мес + 0,07мес = 1,27мес."
HEAD = "Т = 2мес + 5мес + 0,4*(1мес+2мес"
TAIL = "3мес+2мес) ≈ 10мес."


def make_page(
    doc, lines, *, width=640, height=235, dx=0, step=16, size=12, reverse=False, issue="", x=64, y=65
):
    page = doc.new_page(width=width, height=height)
    font = fitz.Font("helv")
    page.insert_font(fontname="Dur", fontbuffer=font.buffer)
    if issue == "dark":
        page.draw_rect((25, 30, width - 25, 160), color=None, fill=(0, 0, 0))
    for k in reversed(range(len(lines))) if reverse else range(len(lines)):
        text = lines[k]
        other = k and issue == "font"
        if other:
            page.insert_font(fontname="Roman", fontbuffer=fitz.Font("tiro").buffer)
        page.insert_text(
            (x + (dx if k else 0), y + step * k),
            text,
            fontname="Roman" if other else "Dur",
            fontsize=size * (1.3 if k and issue == "size" else 1),
            color=(1, 1, 1) if issue == "white" else (0, 0, 0),
            render_mode=3 if issue == "hidden" else 0,
            fill_opacity=0.04 if issue == "pale" else 1,
        )
    if issue == "mask":
        page.draw_rect((92, y - 10, 112, y + 1), color=None, fill=(1, 1, 1))
    if issue == "annotation":
        page.add_rect_annot((93, y - 8, 102, y + 1))
    if issue == "extra":
        page.insert_text((93, y), "2", fontsize=size, fontname="Dur")
    if issue == "minus":
        page.draw_rect((x - 17, y - 4, x - 10, y - 3), color=None, fill=(0, 0, 0))
    if issue == "struck":
        page.draw_line((91, y - 2), (125, y - 4))
    if issue == "clip":
        page.set_cropbox(fitz.Rect(0, y - 7, width, height))
    if issue == "image":
        reader = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 15, 15))
        reader.clear_with(255)
        page.insert_image(fitz.Rect(91, y - 9, 100, y), pixmap=reader)
    if issue == "rotate":
        page.set_rotation(90)
    return page


def read(*lines, **options):
    with fitz.open() as doc:
        make_page(doc, lines, **options)
        with fitz.open(stream=doc.tobytes(), filetype="pdf") as check:
            return inspect_page(check[0])


def test_simple_amounts_are_preserved_exactly():
    (row,) = read(PLAIN)
    assert row["kind"] == "sum"
    assert row["original"] == PLAIN
    assert row["terms"] == ["1,20", "0,07"]
    assert row["factor"] == "" and row["prefix"] == []
    assert row["operator"] == "=" and row["matches"] is True
    assert row["printed"] == row["computed"] == row["subtotal"] == row["rounded"] == "1,27"
    assert row["places"] == 2 and not row["repeated_plus"]
    assert len(row["line_boxes"]) == 1
    assert json.loads(json.dumps(row)) == row
    assert row["line_texts"] == [row["original"]]
    assert set(row) == {
        "kind",
        "original",
        "line_texts",
        "prefix",
        "terms",
        "factor",
        "operator",
        "printed",
        "computed",
        "subtotal",
        "rounded",
        "places",
        "repeated_plus",
        "matches",
        "bbox",
        "line_boxes",
    }


@pytest.mark.parametrize(
    "formula, exact, rounded, agrees",
    [
        ("T=0.1мес+0.2мес=0.30мес", "0,3", "0,30", True),
        ("T = 0,1 мес. + 0,2 мес. = 0,3 мес.", "0,3", "0,3", True),
        ("Т = 1,001 мес + 1,004 мес ≈ 2,01 мес", "2,005", "2,01", True),
        ("Т = 1,001 мес + 1,004 мес = 2,01 мес", "2,005", "2,01", False),
        ("Т = 1,001 мес + 1,004 мес ≈ 2,00 мес", "2,005", "2,01", False),
        ("Т=2мес+2мес+2мес=4мес", "6", "6", False),
        ("Т=2мес+2мес+2мес=6мес", "6", "6", True),
        ("Т=2мес+5мес+0,4×(1мес+2мес+3мес+2мес)≈11мес.", "10,2", "10", False),
        ("Т=1мес+5мес+0,05*(1мес+9мес)≈7мес.", "6,5", "7", True),
    ],
)
def test_exact_equality_is_not_rounded(formula, exact, rounded, agrees):
    with localcontext() as ctx:
        ctx.prec = 2
        (row,) = read(formula)
    assert row["computed"] == exact and row["rounded"] == rounded
    assert row["matches"] is agrees


@pytest.mark.parametrize("sign1, sign2, repeated", [("+", "", False), ("", "+", False), ("+", "+", True)])
@pytest.mark.parametrize("reverse", [True, False])
def test_two_lines_keep_the_original_and_both_signs(sign1, sign2, repeated, reverse):
    first, second = HEAD + sign1, sign2 + TAIL
    (row,) = read(first, second, dx=-15, reverse=reverse)
    assert row["kind"] == "weighted"
    assert row["prefix"] == ["2", "5"] and row["factor"] == "0,4"
    assert row["terms"] == ["1", "2", "3", "2"] and row["subtotal"] == "8"
    assert row["computed"] == "10,2" and row["rounded"] == row["printed"] == "10"
    assert row["original"] == first + "\n" + second
    assert row["repeated_plus"] is repeated
    assert row["matches"] is (None if repeated else True)
    a, b = [fitz.Rect(box) for box in row["line_boxes"]]
    bbox = fitz.Rect(row["bbox"])
    assert a.y1 < b.y0 and bbox.contains(a) and bbox.contains(b)


def test_repeated_plus_never_releases_false_or_positive_verdict():
    (row,) = read(HEAD + "+", "+" + TAIL.replace("10мес", "23мес"))
    assert row["matches"] is None and row["printed"] == "23"
    assert row["computed"] == "10,2" and row["repeated_plus"]


@pytest.mark.parametrize(
    "first, second",
    [
        (HEAD, TAIL),
        (HEAD + "-", "+" + TAIL),
        (HEAD + "+", "−" + TAIL),
        (HEAD + "+", "++" + TAIL),
        (HEAD + "++", TAIL),
        (HEAD + "*", "+" + TAIL),
        (HEAD + "+", "±" + TAIL),
        (HEAD + "+", "+0,2/1мес+" + TAIL),
        (HEAD + "+", "Т = " + TAIL),
        (HEAD + "+", "+3мес+2мес ≈ 10мес"),
        (HEAD + "+", "+" + TAIL + " +1мес"),
        (HEAD + "+", "+" + TAIL + " и 2мес"),
        (HEAD + "+", "+" + TAIL.replace("≈", "≈≈")),
        (HEAD + "+", "Источник " + TAIL),
        (HEAD + "+", "+" + TAIL.replace("3мес", "3дн")),
        (HEAD + "+", "+" + TAIL.replace("3мес", "3.2мес")),
        (HEAD + ",", "5мес+" + TAIL),
        (HEAD[:-3] + ",", "35мес+" + TAIL),
        (HEAD[:-3], "мес+" + TAIL),
        (HEAD + "+", "+1 1/2мес+" + TAIL),
        (HEAD + "+", "+1,мес+" + TAIL),
        (HEAD + "+", "+1 5мес+" + TAIL),
    ],
)
def test_mixed_operators_fragments_and_incompatible_sources(first, second):
    assert not read(first, second)


@pytest.mark.parametrize(
    "text",
    [
        "Т=1мес++2мес≈3мес",
        "Т=1мес+2дня=3мес",
        "Т=1 2мес+4мес=16мес",
        "Т=1,2.1мес+1мес≈2,2мес",
        "Т=1,1мес+2.01мес=3,11мес",
        "Т=1/2мес+2мес≈3мес",
        "Т=1 ½мес+2мес≈3мес",
        "Т=2мес+3мес=5мес/год",
        "Т=1мес+2мес+функция(3мес+4мес)≈8мес",
        "Т=1мес+2мес+0*(1мес+2мес)≈3мес",
        "Т=1мес+2мес+0,3*(1мес−2мес)≈3мес",
        "Т=1мес+2мес+0,3*(1мес)≈3мес",
        "Т=1мес+2мес=3мес +",
        "Т=1мес+2мес≈",
        "Т=1мес+2мес=3",
        "Т=1мес+2мес",
        "A=1мес+2мес=3мес",
        "Т=1мес+2мес≈3мес*0,5",
        "−" + PLAIN,
        "Т=1е2мес+2мес≈3мес",
        "Т=1мес+2мес=>3мес",
        "Т=1мес+2мес=-3мес",
        "Т=" + "1мес+" * 32 + "1мес≈33мес",
        "Т=1.0000001мес+1мес=2мес",
    ],
)
def test_no_guessing_from_malformed_or_extended_formula(text):
    assert not read(text)


@pytest.mark.parametrize(
    "issue",
    [
        "mask",
        "annotation",
        "extra",
        "minus",
        "struck",
        "clip",
        "image",
        "rotate",
        "hidden",
        "white",
        "dark",
        "pale",
    ],
)
def test_visible_text_only(issue):
    assert not read(PLAIN, issue=issue)


@pytest.mark.parametrize(
    "options",
    [
        {"dx": 65},
        {"step": 35},
        {"step": 10},
        {"issue": "font"},
        {"issue": "size"},
        {"issue": "mask"},
        {"width": 125},
    ],
)
def test_ambiguous_line_geometry(options):
    assert not read(HEAD + "+", "+" + TAIL, **options)


def test_no_extra_or_intervening_line():
    assert not read(HEAD + "+", "В другом разделе", "+" + TAIL)
    assert not read(PLAIN, "+1мес")
    assert not read(PLAIN, "/ сутки")
    assert not read(PLAIN, ", +2мес")
    assert not read(PLAIN, "на год")
    assert not read("Т = 1мес +", PLAIN)


@pytest.mark.parametrize("kind", ["rule", "filled", "exponent"])
def test_do_not_join_across_a_separator_or_lose_an_exponent(kind):
    with fitz.open() as doc:
        p = make_page(doc, [HEAD + "+", "+" + TAIL])
        assert len(inspect_page(p)) == 1
        if kind == "rule":
            p.draw_line((50, 69.3), (410, 69.3), width=0.4)
        if kind == "filled":
            p.draw_rect((58, 68.9, 410, 69.2), color=None, fill=(0, 0, 0))
        if kind == "exponent":
            p.insert_text((116, 54), "2", fontsize=4, fontname="Dur")
        assert not inspect_page(p)


def test_no_cross_page_join_and_no_mutation():
    with fitz.open() as doc:
        make_page(doc, [HEAD + "+"])
        make_page(doc, ["+" + TAIL])
        data = doc.tobytes(no_new_id=True)
        assert not inspect_page(doc[0]) and not inspect_page(doc[1])
        assert data == doc.tobytes(no_new_id=True)


def test_bound_duplicates_and_neighbors():
    with fitz.open() as doc:
        page = make_page(doc, [PLAIN] * 14, height=620, step=36)
        rows = inspect_page(page)
        assert len(rows) == 12
        assert rows == inspect_page(page)
        assert len({tuple(r["bbox"]) for r in rows}) == 12
        assert [r["bbox"][1] for r in rows] == sorted(r["bbox"][1] for r in rows)
