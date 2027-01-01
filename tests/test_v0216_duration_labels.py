"""Даже верное число не даёт совпадения при конфликте обозначений в шрифте PDF."""

from pathlib import Path
import runpy

import fitz
import pytest

from pmoos.output.duration_math import inspect_page
from pmoos.output.duration_review import analyze

formula = runpy.run_path(str(Path(__file__).with_name("test_v0214_duration_math.py")))["formula"]


@pytest.mark.parametrize(
    "old,new,options",
    [
        *((unit, "мес", dict(unit=unit)) for unit in ["дня", "год", "мин", "час"]),
        ("А", "Т", dict(symbol="А")),
        ("-", " ", dict(unit="мес-")),
        ("7", " ", dict(unit="мес7")),
        ("-", " ", dict(symbol="-Т")),
    ],
)
def test_wrong_label_or_blank_character(old, new, options):
    font = fitz.Font("helv")
    with fitz.open() as pdf:
        page = pdf.new_page(width=320, height=165)
        formula(page, **options)
        cmap = int(pdf.xref_get_key(page.get_fonts()[0][0], "ToUnicode")[1].split()[0])
        stream = pdf.xref_stream(cmap)
        for src, target in zip(old, new, strict=True):
            glyph = font.has_glyph(ord(src))
            assert glyph and b"endcmap" in stream
            pair = f"1 beginbfchar\n<{glyph:04x}> <{ord(target):04x}>\nendbfchar\n".encode()
            stream = stream.replace(b"endcmap", pair + b"endcmap")
        pdf.update_stream(cmap, stream)
        raw = pdf.tobytes()
    with fitz.open(stream=raw, filetype="pdf") as out:
        glyphs = [c[:2] for s in out[0].get_texttrace() for c in s["chars"]]
        for src, target in zip(old, new, strict=True):
            assert (ord(target), font.has_glyph(ord(src))) in glyphs
        assert inspect_page(out[0]) == []
    assert analyze(raw, 1)["durations"] == []


@pytest.mark.parametrize("symbol", ["Т", "T"])
def test_correct_symbol_in_either_alphabet(symbol):
    with fitz.open() as pdf:
        page = pdf.new_page(width=320, height=165)
        formula(page, symbol=symbol)
        assert inspect_page(page)[0]["matches"] is True


def test_ambiguous_font_stays_ambiguous_on_repeated_check():
    from types import SimpleNamespace
    from pmoos.output.duration_math import _conflicting_glyph

    refs = [(i, "", "", "TestFamily") for i in range(1, 10)]
    page = SimpleNamespace(get_fonts=lambda: refs)
    chars = [SimpleNamespace(char="1", glyph=1, span={"font": "TestFamily"})]
    cache = {}
    for _ in range(3):
        assert _conflicting_glyph(page, chars, cache)
