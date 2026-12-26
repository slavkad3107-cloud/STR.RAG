"""Автоматические замены не распространяются на титул, оглавление и поля Word."""
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
import pytest

from pmoos.output import docx_writer as writer
from test_v073_shape import OLD, NEW, _volume, _answer, _project, _element, _same_except_target
from test_v066_issue_package import Object


@pytest.mark.parametrize("kind", ["title", "derived", "toc", "cover", "field", "gallery"])
def test_duplicate_in_front_is_not_a_second_correction(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    front = doc.paragraphs[1]
    if kind == "derived":
        style = doc.styles.add_style("Особый стиль", WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = doc.styles["Title"]
        front.style = style
        doc.paragraphs[2].text = "Документ"
    elif kind == "toc":
        front = doc.paragraphs[7].insert_paragraph_before()
        front.style = doc.styles.add_style("Оглавление 2", WD_STYLE_TYPE.PARAGRAPH)
    elif kind == "cover":
        front = doc.paragraphs[3]
    elif kind == "field":
        heading = doc.paragraphs[7]
        start = heading.insert_paragraph_before()
        start.add_run()._r.append(_element("fldChar", fldCharType="begin"))
        front = heading.insert_paragraph_before()
        end = heading.insert_paragraph_before()
        end.add_run()._r.append(_element("fldChar", fldCharType="end"))
    elif kind == "gallery":
        doc.paragraphs[2].text = "Документ"
        front.style = "Normal"
        wrapper = _element("sdt")
        front._p.addprevious(wrapper)
        pr = _element("sdtPr")
        wrapper.append(pr)
        obj = _element("docPartObj")
        pr.append(obj)
        obj.append(_element("docPartGallery", val="Cover Pages"))
        content = _element("sdtContent")
        wrapper.append(content)
        content.append(front._p)
    front.text = OLD
    location = target._p.getroottree().getpath(target._p)
    project, src = _project(tmp_path, doc, _answer())
    preview = writer.preview_corrections(project, [src])
    change, = preview["volumes"][0]["changes"]
    assert change["mode"] == "replace" and change["places"] == 1
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors
    out, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    _same_except_target(src, out, location)


def test_ordinary_repeats_are_still_found(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    doc.add_paragraph(OLD)
    project, src = _project(tmp_path, doc, _answer())
    preview = writer.preview_corrections(project, [src])
    change, = preview["volumes"][0]["changes"]
    assert change["mode"] == "replace" and change["places"] == 2
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors
    out, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    assert sum(p.text == NEW for p in Document(out).paragraphs) == 2


def test_issue_accepts_bom_in_existing_version_and_index_files(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    obj = Object()
    obj.paths["versions"].write_text(
        '{"groups": {"g": {"versions": [{"file":"Условия.docx","is_current":true}]}}}', "utf-8-sig")
    index = obj.paths["index_state"]
    index.write_text(index.read_text("utf-8"), "utf-8-sig")
    obj.change()
    assert obj.approve()["ready"]
