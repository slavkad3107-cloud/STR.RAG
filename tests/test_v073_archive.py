"""История PDF не даёт старой рабочей копии стать оригиналом и не мешает вернуть настоящий Word."""

from io import BytesIO

import fitz
import pytest
from docx import Document
from docx.shared import Pt

from app.gui import server
from pmoos.ingest.convert import _convert_pdf_fallback
from pmoos.output import volume_origin, docx_writer
from pmoos.output.volume_origin import WorkingCopyError
from test_v073_origin import NAME, P, folder, native, state, upload


def _bytes(doc):
    output = BytesIO()
    doc.save(output)
    return output.getvalue()


def _old_copy(tmp_path, pages=1):
    """Формат построчного извлечения до появления метки в DOCX."""
    source = tmp_path / "Проект.pdf"
    with fitz.open() as pdf:
        for i in range(pages):
            page = pdf.new_page()
            page.insert_text((50, 50), f"Section 6.2, sheet {i + 1}")
            page.insert_text((50, 80), "Level at point 7: 27 m.")
            page.draw_rect((25, 25, 500, 300))
        pdf.save(source)
    word = source.with_suffix(".docx")
    _convert_pdf_fallback(source, word)
    return source.read_bytes(), word.read_bytes()


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    return folder(P)


@pytest.mark.parametrize("old_name", [NAME, NAME+" (2)", NAME+" (15)"])
def test_one_page_from_archive_cannot_displace_original_even_renamed(root, tmp_path, old_name):
    raw, old = _old_copy(tmp_path)
    archive = root / "_orig" / "_заменённые"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / (old_name+".docx")).write_bytes(old)
    (archive / (NAME+".pdf")).write_bytes(raw)
    upload(P, "Переименованный.docx", native("Подлинник"))
    before = state(root)
    with pytest.raises(WorkingCopyError, match="PDF"):
        upload(P, "Переименованный.docx", old)
    assert state(root) == before


def test_native_restored_after_unmarked_pdf_without_reopening_archive_every_time(root, tmp_path, monkeypatch):
    raw, old = _old_copy(tmp_path)
    org = root / "_orig"
    org.mkdir(exist_ok=True)
    (org / (NAME+".pdf")).write_bytes(raw)
    src = root / (NAME+".docx")
    src.write_bytes(old)
    genuine = native("Лист с таблицей и колонтитулом")
    upload(P, src.name, genuine)
    assert (org / "_заменённые" / src.name).read_bytes() == old
    before = state(root)
    with pytest.raises(WorkingCopyError, match="PDF"):
        upload(P, src.name, old)
    assert state(root) == before
    upload(P, src.name, native("Следующая редакция"))
    upload(P, src.name, genuine)
    assert src.read_bytes() == genuine

    def unexpected(*args):
        pytest.fail("Обычный Word не требует сверки страниц архивного PDF.")

    monkeypatch.setattr(volume_origin, "_archived_page", unexpected)
    for _ in range(2):
        v, = server.api_corr_list({"project": P}, None)["volumes"]
        assert not v["blocked"] and not v["from_pdf"]


def test_legacy_label_in_native_archived_word_is_not_enough(root, tmp_path, monkeypatch):
    raw, _ = _old_copy(tmp_path)
    doc = Document()
    run = doc.add_paragraph().add_run("стр. 1")
    run.bold = True
    run.font.size = Pt(9)
    doc.add_paragraph("Подлинные исходные данные, отличные от PDF другой редакции.")
    genuine = _bytes(doc)
    archive = root / "_orig" / "_заменённые"
    archive.mkdir(parents=True, exist_ok=True)
    (archive / (NAME+".pdf")).write_bytes(raw)
    (archive / (NAME+".docx")).write_bytes(genuine)
    other = archive / "Другой.docx"
    other.write_bytes(b"other-size")
    orphan = archive / "Без парного файла.docx"
    orphan.write_bytes(genuine)
    old_key = docx_writer._file_key

    def audited_key(path):
        assert path not in (other, orphan)
        return old_key(path)

    monkeypatch.setattr(docx_writer, "_file_key", audited_key)
    upload(P, NAME+".docx", genuine)
    assert (root / (NAME+".docx")).read_bytes() == genuine


@pytest.mark.parametrize("change", ["empty", "spaces", "body_text"])
def test_legacy_copy_with_blank_lines_or_plain_text_style(root, tmp_path, change):
    _, old = _old_copy(tmp_path, pages=3)
    doc = Document(BytesIO(old))
    if change == "body_text":
        doc.paragraphs[1].style = "Body Text"
    else:
        doc.paragraphs[0].insert_paragraph_before("  " if change == "spaces" else "")
    with pytest.raises(WorkingCopyError, match="PDF"):
        upload(P, NAME+".docx", _bytes(doc))
    assert not list(root.glob("*.docx"))


def test_title_before_page_labels_prevents_false_refusal(root, tmp_path):
    _, old = _old_copy(tmp_path, pages=3)
    doc = Document(BytesIO(old))
    doc.paragraphs[0].insert_paragraph_before("Раздел проекта")
    doc.paragraphs[0].insert_paragraph_before()
    data = _bytes(doc)
    upload(P, NAME+".docx", data)
    assert (root / (NAME+".docx")).read_bytes() == data
