"""Быстрый лист должен показывать тот же PDF, что и просмотр оригинала."""
from contextlib import closing
import hashlib
from io import BytesIO
import json
import os

import fitz
from PIL import Image, ImageChops
import pypdfium2 as pdfium
import pytest

from pmoos.data import registry
from pmoos.output import page_scan, source_page
from pmoos.paths import project_paths
from pmoos.projects import register_project


PROJECT = "Сверка страницы"
FILE = "Старые тома/Книга.PDF"


def original():
    """Учебный PDF со старой кодировкой Identity-H и невстроенным шрифтом."""
    with fitz.open() as doc:
        doc.new_page(width=110, height=60)
        p = doc.new_page(width=140, height=64)
        cid = doc.get_new_xref()
        doc.update_object(cid, "<< /Type /Font /Subtype /CIDFontType2 /BaseFont /TimesNewRomanPSMT "
                          "/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                          "/DW 820 /CIDToGIDMap /Identity >>")
        font = doc.get_new_xref()
        doc.update_object(font, "<< /Type /Font /Subtype /Type0 /BaseFont /TimesNewRomanPSMT "
                          f"/Encoding /Identity-H /DescendantFonts [{cid} 0 R] >>")
        doc.xref_set_key(p.xref, "Resources", f"<< /Font << /F1 {font} 0 R >> >>")
        stream = doc.get_new_xref()
        doc.update_object(stream, "<< >>")
        doc.update_stream(stream, b"BT /F1 24 Tf 12 23 Td <02480248024D> Tj ET")
        p.set_contents(stream)
        return doc.tobytes()


def place(data, name=FILE):
    register_project(PROJECT)
    paths = project_paths(PROJECT)
    path = paths["uploads"] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    entry = dict(status="done", raw_sha=hashlib.sha256(data).hexdigest())
    paths["index_state"].write_text(json.dumps(dict(status="done", files={name: entry})), encoding="utf-8")
    return path


@pytest.mark.parametrize("loc", ["стр. 2", "стр. 2 (таблица)", "Раздел 3, стр. 2"])
def test_letters_and_page_number_match_pdfium(loc, monkeypatch):
    data = original()
    place(data)
    monkeypatch.setattr(registry, "render_source_page", lambda *a: pytest.fail("Повторное открытие по пути"))
    mime, png = page_scan.render(PROJECT, FILE, loc, None)
    assert mime == "image/png"
    with closing(pdfium.PdfDocument(data)) as doc, closing(doc[1]) as p, closing(p.render(scale=3)) as bitmap:
        with Image.open(BytesIO(png)) as image, bitmap.to_pil() as expected:
            assert image.format == "PNG" and image.size == (420, 192)
            assert ImageChops.difference(image, expected).getbbox() is None
            # У пустого листа размеры тоже правильные. Проверяем каждую из трёх букв.
            for x in (36, 95, 154):
                assert image.crop((x, 50, x + 58, 135)).convert("L").getextrema()[0] < 100


def test_pdf_size_checked_before_reading_upload(monkeypatch):
    data = original()
    place(data)
    monkeypatch.setattr(source_page, "MAX_PDF_BYTES", len(data) - 1)
    read = source_page._read

    def metadata_only(root, rel, stamp):
        assert not rel.startswith("tmp_uploads/")
        return read(root, rel, stamp)

    monkeypatch.setattr(source_page, "_read", metadata_only)
    with pytest.raises(ValueError, match="размером"):
        page_scan.render(PROJECT, FILE, "стр. 1", None)


def test_render_and_read_share_lock_and_checked_bytes(monkeypatch):
    data = original()
    place(data)
    read = source_page._read
    calls = []

    def record(root, rel, stamp):
        raw = read(root, rel, stamp)
        if rel.startswith("tmp_uploads/"):
            assert source_page._PDF_LOCK.locked()
            calls.append(raw)
        return raw

    def render(raw, number, *, binary):
        assert source_page._PDF_LOCK.locked()
        assert binary and number == 2 and raw == data and raw is calls[0]
        return 2, b"png"

    monkeypatch.setattr(source_page, "_read", record)
    monkeypatch.setattr(source_page, "_render", render)
    assert page_scan.render(PROJECT, FILE, "стр. 2", None) == ("image/png", b"png")
    assert len(calls) == 1


def test_sha_is_computed_on_data_before_render(monkeypatch):
    place(original())
    read = source_page._read

    def changed(root, rel, stamp):
        raw = read(root, rel, stamp)
        return raw[:-1] + b"!" if rel.startswith("tmp_uploads/") else raw

    monkeypatch.setattr(source_page, "_read", changed)
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: pytest.fail("Неверная редакция"))
    with pytest.raises(ValueError, match="после индексации"):
        page_scan.render(PROJECT, FILE, "стр. 2", None)


def test_same_size_and_mtime_swap_during_render_is_rejected(monkeypatch):
    path = place(original())
    before = path.stat()

    def render(raw, number, *, binary):
        path.write_bytes(raw[:-1] + b"!")
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert path.stat().st_mtime_ns == before.st_mtime_ns
        return 2, b"png"

    monkeypatch.setattr(source_page, "_render", render)
    with pytest.raises(ValueError, match="изменил"):
        page_scan.render(PROJECT, FILE, "стр. 2", None)


@pytest.mark.parametrize("loc", ["", "стр. 0", "лист без номера"])
def test_bad_address_never_opens_previous_page(loc):
    place(original())
    with pytest.raises(FileNotFoundError, match="Лист не найден"):
        page_scan.render(PROJECT, FILE, loc, None)


@pytest.mark.parametrize("raw", [b"not a PDF", b"%PDF-1.6\ntruncated"])
def test_broken_pdf_has_no_fallback_to_another_engine(raw, monkeypatch):
    place(raw)
    monkeypatch.setattr(registry, "render_source_page", lambda *a: pytest.fail("Другой движок"))
    with pytest.raises(ValueError, match="PDF"):
        page_scan.render(PROJECT, FILE, "стр. 1", None)


def test_non_pdf_keeps_old_renderer(monkeypatch):
    name = "Раздел/Рисунок.bmp"
    buf = BytesIO()
    Image.new("RGB", (11, 7), "blue").save(buf, "BMP")
    place(buf.getvalue(), name)
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: pytest.fail("Это изображение"))
    mime, png = page_scan.render(PROJECT, name, "", None)
    with Image.open(BytesIO(png)) as image:
        assert mime == "image/png" and image.format == "PNG"
        assert image.size == (11, 7) and image.getpixel((1, 1)) == (0, 0, 255)
