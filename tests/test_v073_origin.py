"""Импорт и выпуск. Переименование рабочей копии не восстанавливает макет PDF."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document

from app.gui import server
from pmoos.output import docx_writer, working_copy
from pmoos.output.volume_origin import WorkingCopyError
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers
from pmoos.projects import register_project


NAME = "Том 6.2"
P = "Проверка формы"


def native(text):
    doc = Document()
    doc.add_heading("Подлинная форма раздела", level=1)
    doc.add_paragraph(text)
    doc.add_table(rows=2, cols=2).cell(1,1).text = "Рабочие данные"
    doc.sections[0].header.paragraphs[0].text = "Титульный шифр"
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def two_pages():
    import fitz
    with fitz.open() as pdf:
        for i in range(2):
            page = pdf.new_page()
            page.draw_rect((12, 12, 570, 810))
            page.insert_text((60,65), "Project: volume 6.2, page %d." % (i+1))
            for j in range(14):
                page.insert_text((60,95+j*24), "Observed level at measuring point %d: 27 m." % (i*14+j))
        return pdf.tobytes()


def folder(project):
    register_project(project)
    block1_answers._save(project, dict(answers=[dict(
        number="1", status="accepted", remark="Уточнить уровень.", target_volumes=["6.2"],
        answer="По контрольной точке.", edit_was="Observed level at measuring point 7: 27 m.",
        edit_shall="Observed level at measuring point 7: 28 m.", edit_location=NAME, was_verified=True)]))
    return server._corr_dir(project)


def upload(project, name, data):
    return server.api_corr_upload(dict(project=project, name=name), data)


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    root = folder(P)
    assert root.resolve().is_relative_to(tmp_path.resolve())
    data = two_pages()
    upload(P, NAME+".pdf", data)
    pdf = root / "_orig" / (NAME+".pdf")
    assert pdf.read_bytes() == data
    return root / (NAME+".docx"), pdf


def state(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


def build(project, path):
    return docx_writer.write_corrected_volumes(project, [str(path)])


def test_pdf_and_output_with_annotations_both_keep_pair(pair):
    src, pdf = pair
    with ZipFile(src) as book:
        assert working_copy.copy_reason(book)
        working_copy.validate_pdf_pair(book, pdf)
    paths, errors = build(P, src)
    assert not errors
    out, = paths
    assert out.name == NAME+"_РАБОЧАЯ_КОПИЯ.docx"
    assert not (out.parent / (NAME+"_КОРР.docx")).exists()
    with ZipFile(out) as book:
        assert working_copy.copy_reason(book)
        working_copy.validate_pdf_pair(book, pdf)
    assert not server.api_corr_list(dict(project=P), None)["volumes"][0]["blocked"]


@pytest.mark.parametrize("role", ["new", "same", "rename", "resaved", "current"])
def test_cannot_upload_working_word_as_original_or_displace_previous_pdf(pair, role):
    src, pdf = pair
    project = P if role in ("same", "current") else "Другой"
    dst = src.parent if project == P else folder(project)
    work = build(P, src)[0][0]
    before = state(dst)
    name = work.name if role == "new" else NAME+".docx"
    data = src.read_bytes() if role == "current" else work.read_bytes()
    if role == "resaved":
        buf = BytesIO()
        Document(work).save(buf)
        data = buf.getvalue()
    with pytest.raises(WorkingCopyError, match="PDF"):
        upload(project, name, data)
    assert state(dst) == before and pdf.exists()


@pytest.mark.parametrize("mode", ["no_pdf", "other_bytes"])
def test_missing_or_changed_pdf_cannot_use_previously_cached_plan(pair, mode):
    src, pdf = pair
    build(P, src)
    before = state(project_paths(P)["out"])
    assert "error" not in docx_writer.preview_corrections(P, [src])["volumes"][0]
    if mode == "no_pdf":
        pdf.rename(pdf.with_suffix(".saved"))
    else:
        pdf.write_bytes(two_pages()+b"\n% other")
    item = server.api_corr_list(dict(project=P), None)["volumes"][0]
    assert item["blocked"] and "PDF" in item["note"]
    preview = docx_writer.preview_corrections(P, [src])
    assert "PDF" in preview["volumes"][0]["error"] and not preview["volumes"][0]["changes"]
    with pytest.raises(WorkingCopyError, match="PDF"):
        build(P, src)
    assert state(project_paths(P)["out"]) == before


def test_old_unmarked_renamed_release_is_recognized_from_exact_output(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    dst = folder(P)
    out = project_paths(P)["out"]
    out.mkdir(exist_ok=True)
    data = native("Прежняя конверсия без внутренних отметок")
    (out / (NAME+"_РАБОЧАЯ_КОПИЯ.docx")).write_bytes(data)
    with pytest.raises(WorkingCopyError, match="совпадает"):
        upload(P, NAME+".docx", data)
    assert not list(dst.glob("*.docx"))


def test_honest_replacement_by_native_volume_still_works(pair):
    src, pdf = pair
    archived = pdf.read_bytes()
    data = native("Observed level at measuring point 7: 27 m.")
    upload(P, src.name, data)
    assert not pdf.exists() and (pdf.parent / "_заменённые" / pdf.name).read_bytes() == archived
    assert src.read_bytes() == data
    output = build(P, src)[0][0]
    assert output.name == NAME+"_КОРР.docx"
    reopened = Document(output)
    assert reopened.sections[0].header.paragraphs[0].text == "Титульный шифр"
    assert reopened.tables[0].cell(1,1).text == "Рабочие данные"
    with ZipFile(output) as book:
        assert not working_copy.copy_reason(book)
