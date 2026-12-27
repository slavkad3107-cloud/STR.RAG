"""Только временные проекты, настоящие DOCX и JS страницы с подменённым транспортом."""
import os
import runpy
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from app.gui import server as gui
from pmoos.output import docx_writer
from pmoos.pipeline import block1_answers
from pmoos.projects import list_projects, register_project


P = "Остров"
PROJECT = {"project": P}
NAME = "Том 6.1.docx"
REQ = dict(PROJECT, name=NAME)


def word(text):
    b = BytesIO()
    d = Document()
    d.add_paragraph(text)
    d.save(b)
    return b.getvalue()


def volumes():
    return gui.api_corr_list(PROJECT, {})


@pytest.fixture
def folder():
    register_project(P)
    gui.api_corr_upload(REQ, word("Первая редакция"))
    return gui._corr_dir(P)


def test_stale_actions_preserve_new_document(folder):
    old = dict(REQ, source_revision=volumes()["source_revision"])
    newer = word("Согласование вручную")
    response = gui.api_corr_upload(old, newer)
    assert response["source_revision"] == volumes()["source_revision"] != old["source_revision"]
    with pytest.raises(RuntimeError, match="изменил"):
        gui.api_corr_delete({}, old)
    with pytest.raises(RuntimeError, match="изменил"):
        gui.api_corr_upload(old, word("Третья редакция"))
    with pytest.raises(RuntimeError, match="изменил"):
        gui.api_corr_write({}, old)
    assert (folder / NAME).read_bytes() == newer
    result = gui.api_corr_delete({}, dict(REQ, source_revision=response["source_revision"]))
    archived = folder / "_orig" / "_заменённые"
    assert result["ok"] and not volumes()["volumes"]
    assert Document(archived / NAME).paragraphs[0].text == "Первая редакция"
    assert (archived / "Том 6.1 (2).docx").read_bytes() == newer


def test_original_is_part_of_revision_and_rolls_back(folder, monkeypatch):
    pdf = folder / "_orig" / "ТОМ 6.1.PDF"
    pdf.write_bytes(b"old")
    old = dict(REQ, source_revision=volumes()["source_revision"])
    pdf.write_bytes(b"new")
    with pytest.raises(RuntimeError, match="изменил"):
        gui.api_corr_delete({}, old)
    current = dict(REQ, source_revision=volumes()["source_revision"])
    replace = Path.replace

    def locked(path, target):
        if path == folder / NAME:
            raise PermissionError("Word")
        return replace(path, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(RuntimeError, match="отменено"):
        gui.api_corr_delete({}, current)
    assert pdf.read_bytes() == b"new" and (folder / NAME).exists()
    monkeypatch.setattr(Path, "replace", replace)
    assert gui.api_corr_delete({}, current)["ok"]
    assert (pdf.parent / "_заменённые" / pdf.name).read_bytes() == b"new"
    assert not pdf.exists()


def test_only_listed_documents_can_be_archived(folder):
    (folder / "черновик.txt").write_text("Оставить", encoding="utf-8")
    for name in ("черновик.txt", "ошибка.docx", "../" + NAME, "", None):
        with pytest.raises(ValueError):
            gui.api_corr_delete({}, dict(REQ, name=name))
    assert (folder / "черновик.txt").exists() and (folder / NAME).exists()
    # Совместимость с предыдущими версиями. Даже без редакции не удаляем насовсем.
    assert gui.api_corr_delete({}, REQ)["ok"]
    assert (folder / "_orig" / "_заменённые" / NAME).exists()


def test_list_cannot_rewrite_source_or_recreate_deleted_project(folder):
    garbled = word("ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ")
    (folder / NAME).write_bytes(garbled)
    volumes()
    assert (folder / NAME).read_bytes() == garbled
    (folder / "_orig" / "Том 6.1.pdf").write_bytes(b"pdf")
    assert "кодировку" in volumes()["volumes"][0]["note"]
    assert (folder / NAME).read_bytes() == garbled
    gui.api_corr_list({"project": "Исчезнувший"}, {})
    assert "Исчезнувший" not in list_projects()


def test_busy_writer_blocks_concurrent_volume_actions(folder, monkeypatch):
    def writer(q, body):
        for action in (volumes, lambda: gui.api_corr_delete({}, REQ),
                       lambda: gui.api_corr_upload(REQ, b"empty"), lambda: gui.api_corr_preview({}, PROJECT)):
            with pytest.raises(RuntimeError, match="обработка"):
                action()
        return "ok"

    monkeypatch.setattr(gui, "_corr_write_do", writer)
    assert gui.api_corr_write({}, PROJECT) == "ok"
    assert volumes()["volumes"] and (folder / NAME).exists()


def test_other_process_cannot_remove_volume_in_use(folder):
    child = """
import sys
from app.gui import server
from pmoos.core.filelock import LockBusy
try:
    server.api_corr_delete({}, {"project": sys.argv[1], "name": sys.argv[2]})
except LockBusy:
    sys.exit(0)
raise AssertionError("Том снят во время записи")
"""
    env = dict(os.environ, PMOOS_DATA_DIR=str(folder.parents[2]))
    with gui._corr_file_lock(P):
        subprocess.run([sys.executable, "-B", "-c", child, P, NAME], env=env, timeout=30, check=True,
                       cwd=Path(__file__).resolve().parents[1])
    assert (folder / NAME).is_file()


@pytest.mark.parametrize("change", ["document", "answer"])
def test_preview_rejects_mixed_versions(folder, monkeypatch, change):
    block1_answers._save(P, {"answers": []})

    def preview(project, sources, *, checked_data):
        assert checked_data == {"answers": []}
        with pytest.raises(RuntimeError, match="обработка"):
            gui.api_corr_delete({}, REQ)
        if change == "document":
            (folder / NAME).write_bytes(word("Другая редакция"))
        else:
            block1_answers._save(P, {"answers": [{"number": "1", "answer": "Исправлено"}]})
        return {}

    monkeypatch.setattr(docx_writer, "preview_corrections", preview)
    with pytest.raises(RuntimeError, match="изменились"):
        gui.api_corr_preview({}, PROJECT)


def test_gui_actions_belong_to_one_project_and_revision(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
    toast = () => {};
    askEntry = async () => "";
    const btn = {dataset:{cdel:"Том 6.1.docx"}};
    document.querySelectorAll = s => s === "[data-cdel]" ? [btn] : [];
    const delay = () => new Promise(r=>setTimeout(r, 10));
    const list = {volumes:[{name:btn.dataset.cdel, kb:1}], source_revision:"v1"};
    let release;
    const delayed = () => new Promise(resolve=>{release = resolve;});
    P = "A";
    _replies.corr_list = delayed;
    const start = renderExport();
    await delay(); P = "B"; release(list); await start;
    out.lateReport = _fetchLog.some(u=>u.includes("corr_report"));
    P = "A"; _replies.corr_list = list;
    await renderExport();
    out.firstReport = _fetchLog.find(u=>u.includes("corr_report"));
    const oldDelete = btn.onclick;
    const oldSeq = corrView.seq;
    await renderExport();
    await oldDelete();
    await corrWrite(oldSeq);
    await corrUpload([{name:"Том 6.3.docx"}], oldSeq);
    out.stale = _fetchLog.filter(u=>/corr_(delete|write|upload)/.test(u));
    P = "B"; await btn.onclick();
    P = "A"; await btn.onclick();
    out.deletes = _fetchLog.filter(u=>u.includes("corr_delete")).map(u=>JSON.parse(u.slice(u.indexOf(" ")+1)));
    _replies.corr_upload = delayed;
    const upload = corrUpload([{name:"Том 6.2.docx"},{name:"Том 6.3.docx"}]);
    await delay();
    const pending = corrView;
    await renderExport();
    out.kept = pending === corrView && _el("corrReport").inert;
    P = "B"; release({saved:"Том 6.2.docx",source_revision:"v2"}); await upload;
    out.uploads = _fetchLog.filter(u=>u.includes("corr_upload"));
    P = "A"; await renderExport();
    _replies.corr_write = delayed;
    const write = corrWrite();
    await delay(); P = "B"; _el("corrBox").textContent = "B";
    release({names:["Документ А"], outputs:[], report:{volumes:[]}}); await write;
    out.released = !_el("corrReport").inert;
    out.box = _el("corrBox").textContent;
    out.writes = _fetchLog.filter(u=>u.includes("corr_write"));
    """)
    assert not result["lateReport"] and not result["stale"]
    assert result["kept"] and result["released"] and "source_revision=v1" in result["firstReport"]
    assert result["deletes"] == [{"project": "A", "name": NAME, "source_revision": "v1"}]
    assert len(result["uploads"]) == 1 and "project=A" in result["uploads"][0]
    assert "source_revision=v1" in result["uploads"][0]
    assert result["box"] == "B" and len(result["writes"]) == 1
    assert '"source_revision":"v1"' in result["writes"][0]


def test_gui_cancel_replace_and_advance_revision_per_file(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
    P = "A"; toast = () => {};
    _replies.corr_list = {volumes:[{name:"Том 6.1.docx"}], source_revision:"v1"};
    await renderExport();
    let confirmations = 0;
    askEntry = async () => { confirmations++; return null; };
    const revisions = [];
    _replies.corr_upload = url => {
      revisions.push(new URL(url, "http://localhost").searchParams.get("source_revision"));
      return {saved:"Успех",source_revision:"v"+(1+revisions.length)};
    };
    await corrUpload([{name:"ТОМ 6.1.pdf"}, {name:"Том 6.2.docx"}, {name:"Том 6.3.docx"}]);
    out.confirms=confirmations; out.revisions=revisions;
    """)
    assert result == {"confirms": 1, "revisions": ["v1", "v2"]}
