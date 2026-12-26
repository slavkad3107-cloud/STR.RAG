"""В комплекте нельзя выдать текстовую копию PDF за подлинный том Word."""
from io import BytesIO
import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document

from pmoos.output import docx_writer, issue_package, manual_review, returned_docx
from pmoos.output.working_copy import copy_reason, mark_pdf_copy
from test_v066_issue_package import Object
from test_v066_issue_volumes import Case, _bytes


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def _pdf(path, value=b"1"):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(b"%PDF-1.6\n%" + value + b"\n%%EOF\n")
    return path


def _issued(f, pdf):
    src = f.out / f.rep["volumes"][0]["output"]
    doc = Document(src)
    mark_pdf_copy(doc, pdf)
    doc.save(src)
    f.rep["output_keys"][src.name] = docx_writer._file_key(src)
    f.save()


def test_renamed_release_from_pdf_can_be_compared_but_never_delivered_as_word(tmp_path):
    f = Object()
    _issued(f, _pdf(tmp_path / "Проект.pdf"))
    # В выпуске нет ни имени рабочей копии, ни флага, ни PDF в каталоге.
    f.change()
    view = f.call()
    vol = view["volumes"][0]
    assert vol["source"] == "returned" and vol["from_pdf"], vol
    assert "РАБОЧАЯ_КОПИЯ_ИЗ_PDF" in vol["filename"]
    assert not view["ready"] and not view["answers"][0]["eligible"]
    assert any("PDF" in flag for flag in view["answers"][0]["flags"])
    with pytest.raises(ValueError):
        f.call("approve", view, number="7", comment="Сверено.")
    built = f.call("build", view)
    folder = Path(f.call("open", built, id=built["created"])["path"])
    assert "РАБОЧИЙ" in folder.name and not (folder / issue_package.ARCHIVE).exists()
    with ZipFile(folder / issue_package.DOCS / vol["filename"]) as book:
        assert copy_reason(book)


def test_return_marked_as_pdf_cannot_replace_authentic_word_or_previous_decision(tmp_path):
    c = Case()
    c.volume["from_pdf"] = False
    c.save()
    c.upload()
    c.decide()
    before = c.journal.read_bytes()
    doc = c.change()
    mark_pdf_copy(doc, _pdf(tmp_path / "Том.pdf"))
    renamed = _bytes(Document(BytesIO(_bytes(doc))))
    with pytest.raises(ValueError, match="PDF"):
        c.upload(renamed)
    assert c.journal.read_bytes() == before
    result = c.inspect()
    assert result["source"] == "returned" and not result["from_pdf"]
    assert result["rows"][0]["kind"] == "manual"


def test_old_accepted_return_from_pdf_is_not_applied_to_authentic_word(tmp_path):
    c = Case()
    c.volume["from_pdf"] = False
    c.save()
    c.upload()
    c.decide()
    # Имитируем сохранённый прежней программой возврат с корректными контрольными суммами.
    record = json.loads(c.journal.read_text("utf-8"))
    record.pop("checksum")
    doc = c.change()
    mark_pdf_copy(doc, _pdf(tmp_path / "Чужой.pdf"))
    path = c.journal.parent / (record["result"]["id"] + ".docx")
    doc.save(path)
    record["result"]["sha256"] = record["events"][0]["sha256"] = docx_writer._file_key(path)
    c.journal.write_text(json.dumps(dict(record, checksum=manual_review._digest(record))), "utf-8")
    info = c.view()["volumes"][0]["returned"]
    assert "PDF" in info["warning"] and not info["accepted"]
    result = c.original()
    assert "PDF" in result["warning"]
    assert result["rows"][0]["kind"] == "open"


def test_only_corresponding_pdf_can_be_used_for_comparison(tmp_path):
    c = Case()
    source = c.root / "corr_sources" / c.volume["volume"]
    pdf = _pdf(source.parent / "_orig" / (source.stem + ".pdf"))
    mark_pdf_copy(c.doc, pdf)
    c.doc.save(source)
    c.data["source_keys"] = docx_writer._source_keys([source])
    c.save()
    other = Document()
    other.add_heading("Источники", 1)
    other.add_paragraph("Высота 12 м.")
    mark_pdf_copy(other, _pdf(tmp_path / "Другая редакция.pdf", b"2"))
    with pytest.raises(ValueError, match="другого PDF"):
        c.upload(_bytes(other))
    assert not list((c.root / "manual_returns").rglob("review.json"))
    c.upload()
    c.decide()
    result = c.inspect()
    assert result["source"] == "returned" and result["from_pdf"] and not result["warning"]


def test_output_from_different_pdf_is_unavailable(tmp_path):
    c = Case()
    source = c.root / "corr_sources" / c.volume["volume"]
    _pdf(source.parent / "_orig" / (source.stem + ".pdf"))
    mark_pdf_copy(c.doc, _pdf(tmp_path / "Другой.pdf", b"2"))
    c.doc.save(source)
    c.data["source_keys"] = docx_writer._source_keys([source])
    c.save()
    result = c.inspect()
    assert result["source"] == "missing" and not result["path"]
    assert "другого PDF" in result["warning"] and all(r["kind"] == "open" for r in result["rows"])


def test_old_writer_lost_marker_but_source_retained_it(tmp_path):
    c = Case()
    c.volume.pop("from_pdf")
    source = c.root / "corr_sources" / c.volume["volume"]
    source.parent.mkdir(parents=True, exist_ok=True)
    doc = Document(c.src)
    mark_pdf_copy(doc, _pdf(tmp_path / "Оригинал.pdf"))
    doc.save(source)
    c.data["source_keys"] = docx_writer._source_keys([source])
    c.save()
    assert c.original()["from_pdf"]


def test_normal_original_word_still_delivers_verified_archive():
    f = Object()
    f.change()
    approved = f.approve()
    assert approved["ready"] and not approved["volumes"][0]["from_pdf"]
    built = f.call("build", approved)
    folder = Path(f.call("open", built, id=built["created"])["path"])
    with ZipFile(folder / issue_package.ARCHIVE) as book:
        payload = book.read(built["volumes"][0]["filename"])
    assert Document(BytesIO(payload)).paragraphs[1].text == f.after
    with ZipFile(BytesIO(payload)) as book:
        assert not copy_reason(book)


def test_origin_bookmark_keeps_first_paragraph_editable(tmp_path):
    c = Case()
    mark_pdf_copy(c.doc, _pdf(tmp_path / "Проект.pdf"))
    c.save()
    returned_docx.process(c.project, c.args(action="target", index=0, before="Источники", after="Источники шума"))
    draft = returned_docx.process(c.project, c.args(action="draft"))
    path = Path(draft["path"])
    with ZipFile(path) as book:
        assert copy_reason(book)
    c.upload(path.read_bytes())
    c.decide()
    result = c.inspect()
    assert result["source"] == "returned" and result["from_pdf"], result
    assert result["rows"][0]["place"] == "Абзац 1"
