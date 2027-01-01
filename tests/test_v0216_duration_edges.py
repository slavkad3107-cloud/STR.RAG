"""Риски пропуска члена при расчёте общей продолжительности строительства."""

from pathlib import Path
import runpy

import fitz
import pytest

from pmoos.output.duration_total import inspect_page


source = runpy.run_path(str(Path(__file__).with_name("test_v0216_duration_total.py")))
make_page = source["make_page"]
head, tail = source["HEAD"], source["TAIL"]
simple = "Т = 1мес + 2мес = 3мес"


@pytest.mark.parametrize(
    "lines,visible,extracted",
    [
        ([simple.replace("1", "4")], "4", "1"),
        ([simple.replace("3", "4")], "4", "3"),
        ([simple.replace("+", "−")], "−", "+"),
        ([simple.replace("+ 2", "+72")], "7", " "),
        ([simple.replace("+ 2", "+−2")], "−", " "),
        ([head.replace("*", "/") + "+", tail], "/", "*"),
        ([head.replace("(", "[") + "+", tail], "[", "("),
        ([head.replace("0,4", "0,7") + "+", tail], "7", "4"),
        ([head + "+", "−" + tail], "−", " "),
        ([head + "+", tail.replace("3мес", "9мес")], "9", "3"),
        ([head + "−", "+" + tail], "−", "+"),
    ],
)
def test_printed_digit_sign_or_factor_disagrees_with_text_layer(lines, visible, extracted):
    with fitz.open() as doc:
        page = make_page(doc, lines)
        ref = page.get_fonts()[0][0]
        cmap = int(doc.xref_get_key(ref, "ToUnicode")[1].split()[0])
        glyph = fitz.Font("helv").has_glyph(ord(visible))
        table = doc.xref_stream(cmap)
        pair = f"1 beginbfchar\n<{glyph:04x}> <{ord(extracted):04x}>\nendbfchar\n".encode()
        doc.update_stream(cmap, table.replace(b"endcmap", pair + b"endcmap"))
        data = doc.tobytes()
    with fitz.open(stream=data, filetype="pdf") as restored:
        page = restored[0]
        assert any(
            c[0] == ord(extracted) and c[1] == glyph for span in page.get_texttrace() for c in span["chars"]
        )
        assert inspect_page(page) == []


@pytest.mark.parametrize(
    "line,step",
    [
        ("+2мес", 20),
        ("−2мес", 21),
        ("± 2 мес", 16),
        ("х 2", 16),
        ("минус 2 мес", 16),
        ("плюс 2 мес", 16),
        ("и 2 мес", 16),
        ("2 дня", 16),
        ("× 1,5", 24),
        ("· 2", 16),
    ],
)
def test_following_arithmetic_must_not_be_dropped(line, step):
    with fitz.open() as doc:
        page = make_page(doc, [simple, line], step=step)
        assert not inspect_page(page)


@pytest.mark.parametrize("part", ["denominator", "power", "previous"])
def test_other_levels_are_not_part_of_a_simple_sum(part):
    with fitz.open() as doc:
        if part == "previous":
            page = make_page(doc, ["3 мес +", simple], step=20)
        else:
            page = make_page(doc, [simple])
            x = next(c[3][0] for s in page.get_texttrace() for c in s["chars"] if chr(c[0]) == "2")
            if part == "denominator":
                page.draw_line((x - 2, 70), (x + 31, 70), width=0.65)
                page.insert_text((x + 10, 82), "2", fontsize=11, fontname="Dur")
            if part == "power":
                page.insert_text((x + 7, 51), "2", fontsize=6, fontname="Dur")
        assert inspect_page(page) == []


@pytest.mark.parametrize(
    "line", ["Подготовительный период 1,0 мес.", "Смена вахты", "Характеристики участка", simple]
)
def test_ordinary_next_line_is_not_an_arithmetic_continuation(line):
    with fitz.open() as doc:
        page = make_page(doc, [simple, line], step=16)
        rows = inspect_page(page)
        assert len(rows) == (2 if line == simple else 1)
        assert all(r["matches"] for r in rows)
