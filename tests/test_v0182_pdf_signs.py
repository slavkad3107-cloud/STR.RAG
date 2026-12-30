"""Изолированное чтение знаков в PDF со старой кодировкой."""
from contextlib import closing
import hashlib
from pathlib import Path
import runpy

import fitz
import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw

from pmoos.output import pdf_signs as signs, source_page as viewer


def _sample(symbol="—", code=177, *, scale=1, mode=0, overlay="", shift=False, rotation=0):
    """Учебная таблица кодов. Шрифт из PyMuPDF, без файлов ОС и данных проектов."""
    with fitz.open() as pdf:
        page = pdf.new_page(width=320, height=240)
        font = fitz.Font("cjk")
        parent = page.insert_font(fontname="Demo", fontbuffer=font.buffer)
        child = int(pdf.xref_get_key(parent, "DescendantFonts")[1].strip("[]").split()[0])
        mapping = pdf.get_new_xref()
        pdf.update_object(mapping, "<<>>")
        pdf.update_stream(mapping, bytes(2*code) + font.has_glyph(ord(symbol)).to_bytes(2, "big"))
        pdf.xref_set_key(child, "CIDToGIDMap", f"{mapping} 0 R")
        pdf.xref_set_key(parent, "ToUnicode", "null")
        stream = pdf.get_new_xref()
        pdf.update_object(stream, "<<>>")
        glyph = f"BT /Demo 24 Tf {mode} Tr 1 0 0 {scale} 85 120 Tm <{code:04X}> Tj ET"
        pdf.update_stream(stream, (glyph + " " + (glyph if overlay == "double" else overlay)).encode())
        page.set_contents(stream)
        if shift:
            page.set_cropbox(fitz.Rect(30, 20, 220, 180))
        page.set_rotation(rotation)
        return pdf.tobytes()


def _read(raw, page=1):
    with closing(pdfium.PdfDocument(raw)) as doc, closing(doc[page-1]) as p:
        with closing(p.render(scale=min(3, 3072 / max(p.get_size())))) as bmp, bmp.to_pil() as image:
            return signs.inspect_page(p, image)


@pytest.mark.parametrize("code", [177, 339])
@pytest.mark.parametrize("rotation", [0, 180])
@pytest.mark.parametrize("shift", [False, True])
def test_old_font_bounds_and_pixels(code, rotation, shift):
    raw = _sample(code=code, rotation=rotation, shift=shift)
    with closing(pdfium.PdfDocument(raw)) as doc, closing(doc[0]) as p:
        with closing(p.render(scale=3)) as bmp, bmp.to_pil() as image:
            original = image.tobytes()
            result = signs.inspect_page(p, image)
            mark, = result["marks"]
            assert not result["partial"] and mark["char"] == chr(code)
            x, y, r, b = mark["box"]
            assert 0 < x < r <= image.width and 0 < y < b <= image.height
            assert 65 <= r - x <= 80 and 4 <= b - y <= 10
            if rotation == 0:
                assert abs(x - (165 if shift else 255)) <= 1
            else:
                assert abs(r - (405 if shift else 705)) <= 1
            assert image.tobytes() == original
        with closing(p.render(scale=3)) as updated, updated.to_pil() as after:
            assert after.tobytes() == original


@pytest.mark.parametrize("params", [
    {"symbol": "±"}, {"symbol": "±", "scale": .16}, {"symbol": "œ", "code": 339},
    {"symbol": "−", "code": 8722}, {"symbol": "—", "code": 97}, {"mode": 3},
    {"overlay": "double"}, {"overlay": "1 g 82 120 31 16 re f 0 g 85 125.45 24 2.06 re f"},
    {"overlay": "1 g 82 120 31 16 re f"}, {"overlay": "0 g 96 118 3 22 re f"},
    {"rotation": 90}, {"rotation": 270},
])
def test_real_signs_and_obscured_ink(params):
    assert _read(_sample(**params)) == {"marks": [], "partial": False}


@pytest.mark.parametrize("cap", ["_MAX_CHARS", "_MAX_CANDIDATES", "_MAX_MARKS"])
def test_limits_are_explicit(monkeypatch, cap):
    monkeypatch.setattr(signs, cap, 0)
    assert _read(_sample()) == {"marks": [], "partial": True}


@pytest.mark.parametrize("a,b,c,d", [
    (-1, 21, 40, 22), (21, -1, 40, 22), (21, 21, 321, 22), (21, 21, 55, 241),
    (20, 20, 20, 20), (20, 20, 20, 40), (40, 21, 30, 20), (21, float("nan"), 32, 34),
    (21, 50, float("inf"), 60), (21, 21, 100000000, 22),
])
def test_invalid_or_clipped_coordinates(a, b, c, d):
    with closing(pdfium.PdfDocument(_sample())) as doc, closing(doc[0]) as page:
        assert signs._rect(page, 960, 720, (a, b, c, d)) is None


@pytest.mark.parametrize("shape", [
    "plus", "two", "blank", "dotted", "background", "slash", "wide", "narrow", "faint",
])
def test_not_one_stroke(shape):
    with Image.new("RGB", (110, 80), "gray" if shape == "background" else "white") as image:
        pen = ImageDraw.Draw(image)
        if shape not in ("blank", "slash"):
            pen.line((20, 40, 80, 40), "lightgray" if shape == "faint" else "black", 2)
        if shape == "two":
            pen.line((20, 37, 80, 37), "black")
        if shape == "plus":
            pen.line((50, 37, 50, 43), "black")
        if shape == "dotted":
            pen.line((49, 37, 49, 43), "white")
        if shape == "slash":
            pen.line((20, 39, 80, 42), "black", 2)
        rect = (20, 39, 80, 43)
        if shape == "wide":
            rect = (20, 30, 80, 50)
        if shape == "narrow":
            rect = (20, 40, 27, 42)
        assert not signs._stroke(image, rect)


def test_second_render_failure_restores_object(monkeypatch):
    raw = _sample()
    render = pdfium.PdfPage.render

    def broken(page, *args, **kwargs):
        if kwargs.get("crop"):
            raise ValueError("проба")
        return render(page, *args, **kwargs)

    with closing(pdfium.PdfDocument(raw)) as doc, closing(doc[0]) as p:
        with closing(p.render(scale=3)) as bm, bm.to_pil() as image:
            old = image.tobytes()
            with monkeypatch.context() as m:
                m.setattr(pdfium.PdfPage, "render", broken)
                info = signs.for_display(p, image)["signs"]
                assert info["partial"] and info["marks"] == []
        with closing(p.render(scale=3)) as bm, bm.to_pil() as restored:
            assert restored.tobytes() == old
            assert len(signs.inspect_page(p, restored)["marks"]) == 1

_sample_doc = runpy.run_path(str(Path(__file__).with_name("test_v069_source_page.py")))["Sample"]


@pytest.fixture
def example(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc = _sample_doc(tmp_path)
    doc.raw = _sample()
    doc.info["raw_sha"] = doc.sha = hashlib.sha256(doc.raw).hexdigest()
    doc.save()
    return doc


@pytest.mark.parametrize("folder", ["tmp_uploads", "corr_sources/_orig", ""])
def test_marks_are_optional_and_same_page(example, folder):
    file = example.place(folder) if folder else None
    data = None if file else example.raw
    ordinary = example.read(1, data)
    assert "signs" not in ordinary
    result = viewer.read_page(example.project, example.name, example.sha, 1, data, signs=True)
    extra = result.pop("signs")
    assert result == ordinary
    assert (extra["width"], extra["height"]) == (960, 720)
    assert extra["marks"][0]["char"] == "±"
    if file:
        assert file.read_bytes() == example.raw


@pytest.mark.parametrize("changed", ["document", "index"])
def test_verify_again_after_marking(example, monkeypatch, changed):
    location = example.place()
    original = signs.inspect_page

    def change(page, image):
        assert viewer._PDF_LOCK.locked()
        result = original(page, image)
        if changed == "document":
            location.write_bytes(b"other")
        else:
            example.index["index_generation"] = 2
            example.save()
        return result

    monkeypatch.setattr(signs, "inspect_page", change)
    with pytest.raises(ValueError, match="изменился"):
        viewer.read_page(example.project, example.name, example.sha, 1, signs=True)


def test_wrong_copy_is_not_inspected(example, monkeypatch):
    calls = []
    monkeypatch.setattr(signs, "inspect_page", lambda *a: calls.append(a))
    with pytest.raises(ValueError, match="сумма"):
        viewer.read_page(example.project, example.name, example.sha, 1, _sample("±"), signs=True)
    assert not calls


def test_temporarily_unavailable_layer_keeps_picture(example, monkeypatch):
    before = example.read(1, example.raw)
    monkeypatch.delattr(pdfium.raw, "FPDFText_HasUnicodeMapError")
    after = viewer.read_page(example.project, example.name, example.sha, 1, example.raw, signs=True)
    assert after.pop("signs") == dict(width=960, height=720, marks=[], partial=True)
    assert after == before
