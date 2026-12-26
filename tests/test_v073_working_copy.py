"""Маркировка рабочих копий из PDF, контроль исходника и старые построчные конверсии."""
import hashlib
import shutil
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

from pmoos.ingest import convert, loaders
from pmoos.output import working_copy as wc
from pmoos.output.docx_compare import compare_docx


@pytest.fixture
def pdf(tmp_path):
    import fitz
    src = tmp_path / "Том 6.2.PDF"
    with fitz.open() as doc:
        page = doc.new_page()
        for i in range(10):
            page.insert_text((60, 70 + 22*i), f"Section 3.5.2. Height of the source at point {i}.")
        doc.save(str(src))
    return src


def original(path):
    doc = Document()
    title = doc.add_heading("Том 6.2. Мероприятия", 0)
    start = OxmlElement("w:bookmarkStart")
    start.set(qn("w:id"), "0")
    start.set(qn("w:name"), "Содержание")
    title._p.insert(1, start)
    end = OxmlElement("w:bookmarkEnd")
    end.set(qn("w:id"), "0")
    title._p.append(end)
    doc.add_heading("Содержание", 1)
    doc.add_paragraph("Параметры выбросов источника на территории площадки. " * 7)
    table = doc.add_table(rows=2, cols=2)
    table.style = "Table Grid"
    table.cell(0, 0).text = "Наименование"
    table.cell(1, 0).text = "Источник высотой 12,5 м."
    doc.sections[0].header.paragraphs[0].text = "Шифр 717/14"
    doc.sections[0].footer.paragraphs[0].text = "Лист 61"
    doc.save(path)
    return path


def verify(path, source):
    with ZipFile(path) as book:
        assert wc.copy_reason(book) and "PDF" in wc.copy_reason(book)
        wc.validate_pdf_pair(book, source)
        assert not book.testzip()
        assert len(book.namelist()) == len(set(book.namelist()))


def test_mark_idempotent_without_rewriting_source_text_or_bookmarks(tmp_path, pdf):
    src = original(tmp_path / "Исходник.docx")
    before = src.read_bytes()
    with ZipFile(src) as book:
        assert not wc.copy_reason(book)
        wc.validate_pdf_pair(book, pdf)
    doc = Document(src)
    wc.mark_pdf_copy(doc, pdf)
    once = doc.element.xml, doc.settings.element.xml
    wc.mark_pdf_copy(doc, pdf)
    assert once == (doc.element.xml, doc.settings.element.xml)
    assert src.read_bytes() == before
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() in doc.settings.element.xml
    bookmarks = list(doc.element.iter(qn("w:bookmarkStart")))
    assert len(bookmarks) == 2 and len({b.get(qn("w:id")) for b in bookmarks}) == 2
    assert "Содержание" in [b.get(qn("w:name")) for b in bookmarks]
    copy = tmp_path / "Том.docx"
    doc.save(copy)
    verify(copy, pdf)
    renamed = copy.rename(tmp_path / "После переименования.docx")
    reopened = Document(renamed)
    reopened.save(renamed)
    verify(renamed, pdf)
    assert compare_docx(src, renamed, [])["changes"] == 0
    assert reopened.paragraphs[0].style.name == "Title"
    assert reopened.tables[0].cell(1, 0).text == "Источник высотой 12,5 м."
    assert reopened.sections[0].header.paragraphs[0].text == "Шифр 717/14"
    assert reopened.sections[0].footer.paragraphs[0].text == "Лист 61"


@pytest.mark.parametrize("retained", ["both", "variable", "bookmark"])
def test_remaining_marker_still_recognizes_copy_and_mismatched_pdf(tmp_path, pdf, retained):
    doc = Document()
    doc.add_paragraph("Текст основной части.")
    wc.mark_pdf_copy(doc, pdf)
    if retained == "variable":
        doc.paragraphs[0].text = "Эксперт отредактировал первый абзац."
        assert not list(doc.element.iter(qn("w:bookmarkStart")))
    if retained == "bookmark":
        settings = doc.settings.element
        settings.remove(settings.find(qn("w:docVars")))
    path = tmp_path / "Копия.docx"
    doc.save(path)
    verify(path, pdf)
    pdf.write_bytes(b"other document")
    with ZipFile(path) as book, pytest.raises(ValueError):
        wc.validate_pdf_pair(book, pdf)
    with pytest.raises(ValueError):
        wc.mark_pdf_copy(doc, pdf)


@pytest.mark.parametrize("damage", ["empty", "prefix", "truncated", "full", "duplicate", "unpaired"])
def test_corrupt_or_contradictory_marker_is_not_an_unmarked_legacy_document(tmp_path, pdf, damage):
    from copy import deepcopy
    doc = Document()
    doc.add_paragraph("Сведения о ПД")
    wc.mark_pdf_copy(doc, pdf)
    var = next(doc.settings.element.iter(qn("w:docVar")))
    start = next(doc.element.iter(qn("w:bookmarkStart")))
    if damage == "empty":
        var.set(qn("w:val"), "")
    elif damage == "prefix":
        start.set(qn("w:name"), "STRRAG_PdfCopy_" + "b"*24)
    elif damage == "truncated":
        start.set(qn("w:name"), "STRRAG_PdfCopy")
    elif damage == "full":
        var.set(qn("w:val"), "a"*64)
    elif damage == "duplicate":
        var.getparent().append(deepcopy(var))
    else:
        end = next(doc.element.iter(qn("w:bookmarkEnd")))
        end.getparent().remove(end)
    stream = BytesIO()
    doc.save(stream)
    with ZipFile(stream) as book:
        assert wc.copy_reason(book)
        with pytest.raises(ValueError):
            wc.validate_pdf_pair(book, pdf)


def simulate_office(monkeypatch, reference):
    def fake_soffice(src, destination, timeout):
        return shutil.copyfile(reference, destination / (src.stem + ".docx"))

    monkeypatch.setattr(convert, "soffice_path", lambda: "stand-in")
    monkeypatch.setattr(convert, "_convert_via_soffice", fake_soffice)
    monkeypatch.setattr(convert, "word_version", lambda: 16)
    monkeypatch.setattr(convert, "_convert_via_word",
                        lambda src, dst, timeout: shutil.copyfile(reference, dst))


@pytest.mark.parametrize("method", ["pdf-text", "ocr-text", "word", "soffice"])
def test_each_pdf_conversion_marks_before_publication(tmp_path, monkeypatch, pdf, method):
    reference = original(tmp_path / "Макет.docx")
    simulate_office(monkeypatch, reference)
    monkeypatch.setattr(loaders, "extract_file",
                        lambda src, ocr: [dict(loc="стр. 1", text="Распознанный текст на листе. " * 10)])
    result = convert.to_docx(pdf, tmp_path / "out", prefer=(method,))
    assert result["method"] == method
    verify(result["path"], pdf)
    assert Document(result["path"]).paragraphs
    if method in ("word", "soffice"):
        assert compare_docx(reference, result["path"], [])["changes"] == 0
        with ZipFile(reference) as before, ZipFile(result["path"]) as after:
            assert before.namelist() == after.namelist()
            for name in set(before.namelist()) - {"word/document.xml", "word/settings.xml"}:
                assert before.read(name) == after.read(name)


@pytest.mark.parametrize("ext, method", [(".docx", "copy"), (".doc", "word"),
                                         (".rtf", "soffice"), (".odt", "soffice")])
def test_other_sources_are_not_marked_as_pdf(tmp_path, monkeypatch, ext, method):
    source = original(tmp_path / ("Том 6.2" + ext))
    simulate_office(monkeypatch, source)
    result = convert.to_docx(source, tmp_path / "out", prefer=(method,))
    assert result["path"].read_bytes() == source.read_bytes()
    with ZipFile(result["path"]) as book:
        assert not wc.copy_reason(book)


def test_marker_failure_never_publishes_an_unmarked_pdf_copy(tmp_path, monkeypatch, pdf):
    out = tmp_path / "Том 6.2.docx"
    out.write_bytes(b"previous")
    def fail(*args):
        raise ValueError("нет метки")
    monkeypatch.setattr(wc, "mark_converted_file", fail)
    with pytest.raises(RuntimeError, match="нет метки"):
        convert.to_docx(pdf, tmp_path, prefer=("pdf-text",))
    assert out.read_bytes() == b"previous"


def test_minimal_document_without_settings_gets_valid_relationships(tmp_path, pdf):
    from lxml import etree
    src = original(tmp_path / "Исходник.docx")
    plain = tmp_path / "Нет настроек.docx"
    with ZipFile(src) as book, ZipFile(plain, "w") as out:
        for name in book.namelist():
            if name == "word/settings.xml":
                continue
            data = book.read(name)
            if name in ("[Content_Types].xml", "word/_rels/document.xml.rels"):
                node = etree.fromstring(data)
                for child in list(node):
                    if "settings.xml" in (child.get("Target"), child.get("PartName", "").split("/")[-1]):
                        node.remove(child)
                data = etree.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)
            out.writestr(name, data)
    with ZipFile(plain) as book:
        assert not wc.copy_reason(book)
    wc.mark_converted_file(plain, pdf)
    verify(plain, pdf)
    assert compare_docx(src, plain, [])["changes"] == 0
    assert hashlib.sha256(pdf.read_bytes()).hexdigest() in Document(plain).settings.element.xml


def test_existing_document_variables_and_first_table_preserved(pdf):
    doc = Document()
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "Ведомость"
    variables = OxmlElement("w:docVars")
    author = OxmlElement("w:docVar")
    author.set(qn("w:name"), "AuthorCode")
    author.set(qn("w:val"), "01")
    variables.append(author)
    doc.settings.element.append(variables)
    wc.mark_pdf_copy(doc, pdf)
    assert doc.tables[0].cell(0, 0).text == "Ведомость"
    assert not doc.paragraphs
    assert len(doc.settings.element.findall(qn("w:docVars"))) == 1
    assert len(variables) == 2 and variables[0].get(qn("w:val")) == "01"


@pytest.mark.parametrize("variant", ["old", "table", "header", "title", "single", "wrong_size", "plain", "gap"])
def test_legacy_post_conversion_signature_is_specific(variant, pdf):
    doc = Document()
    if variant == "title":
        doc.add_heading("Том 6.2", 0)
    for i in range(1, 2 if variant == "single" else 4):
        number = i+1 if i == 2 and variant == "gap" else i
        label = doc.add_paragraph().add_run(f"стр. {number}")
        label.bold = variant != "plain"
        label.font.size = Pt(11 if variant == "wrong_size" else 9)
        doc.add_paragraph("Строка текста.")
    if variant == "table":
        doc.add_table(rows=1, cols=1)
    if variant == "header":
        doc.sections[0].header.paragraphs[0].text = "Оригинальное оформление"
    stream = BytesIO()
    doc.save(stream)
    with ZipFile(stream) as book:
        wc.validate_pdf_pair(book, pdf)
        assert bool(wc.copy_reason(book)) == (variant == "old")
