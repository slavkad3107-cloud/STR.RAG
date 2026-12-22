from io import BytesIO

import pytest
from docx import Document

from app.gui import server
from pmoos.projects import register_project


def source(text):
    buf=BytesIO()
    doc=Document()
    doc.add_paragraph(text)
    doc.save(buf)
    return buf.getvalue()


def test_preserve_last_valid_source(monkeypatch):
    register_project("Том")
    q={"project":"Том","name":"Том 8.1.docx"}
    raw=source("Базовое решение")
    server.api_corr_upload(q,raw)
    folder=server._corr_dir("Том")
    before=folder/q["name"]
    with pytest.raises(ValueError):
        server.api_corr_upload(q,b"broken")
    assert before.read_bytes()==raw
    server.api_corr_upload(q,source("Новая редакция"))
    assert (folder/"_orig"/"_заменённые"/q["name"]).read_bytes()==raw
    assert Document(before).paragraphs[0].text=="Новая редакция"


def test_failed_final_replace_restores_pair(monkeypatch):
    from pathlib import Path
    register_project("Том")
    q={"project":"Том","name":"Том 6.1.docx"}
    folder=server._corr_dir("Том")
    raw=source("Базовое решение")
    server.api_corr_upload(q,raw)
    pdf=folder/"_orig"/"Том 6.1.pdf"
    pdf.write_bytes(b"old")
    original=Path.replace
    def locked(p,t):
        if p.parent.name=="converted":
            raise PermissionError("locked")
        return original(p,t)
    monkeypatch.setattr(Path,"replace",locked)
    with pytest.raises(RuntimeError):
        server.api_corr_upload(q,source("Новая редакция"))
    assert (folder/q["name"]).read_bytes()==raw and pdf.read_bytes()==b"old"
