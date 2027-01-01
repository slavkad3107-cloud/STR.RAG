"""Видимый знак важнее неверного текста. Продолжение нельзя отсекать границей строки."""

from pathlib import Path
import runpy

import fitz
import pytest

from pmoos.output.duration_review import analyze


formula = runpy.run_path(str(Path(__file__).with_name("test_v0214_duration_math.py")))["formula"]


@pytest.mark.parametrize(
    "options,printed,extracted",
    [
        ({"denominator": "9"}, "9", "8"),
        ({"numerator": "7"}, "7", "1"),
        ({"degree": "2"}, "2", "3"),
        ({"coefficient": "4,00"}, "4", "6"),
        ({"coefficient": "6-00"}, "-", ","),
        ({"printed": "5,0"}, "5", "3"),
    ],
)
def test_bad_character_mapping_cannot_confirm_formula(options, printed, extracted):
    # Один знак обычного встроенного шрифта в учебном PDF получает ошибочный
    # текстовый эквивалент. Начертание на экране при этом не меняется.
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=165)
        formula(page, **options)
        font_id = page.get_fonts()[0][0]
        cmap = int(doc.xref_get_key(font_id, "ToUnicode")[1].split()[0])
        glyph = fitz.Font("helv").has_glyph(ord(printed))
        stream = doc.xref_stream(cmap)
        pair = f"1 beginbfchar\n<{glyph:04x}> <{ord(extracted):04x}>\nendbfchar\n".encode()
        assert b"endcmap" in stream
        doc.update_stream(cmap, stream.replace(b"endcmap", pair + b"endcmap"))
        data = doc.tobytes()
    with fitz.open(stream=data, filetype="pdf") as check:
        assert any(
            c[0] == ord(extracted) and c[1] == glyph
            for span in check[0].get_texttrace()
            for c in span["chars"]
        )
    assert analyze(data, 1)["durations"] == []


@pytest.mark.parametrize("text", ["+ 2", "/ год", "− 1"])
def test_displaced_extension_cannot_confirm_shortened_result(text):
    with fitz.open() as doc:
        page = doc.new_page(width=320, height=165)
        formula(page)
        end = max(c[3][2] for s in page.get_texttrace() for c in s["chars"])
        page.insert_text((end + 8.4, 62.9), text, fontsize=12, fontname="Dur")
        assert analyze(doc.tobytes(), 1)["durations"] == []
