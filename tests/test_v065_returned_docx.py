"""Пользовательские сценарии сверки возвращённых томов. Все файлы учебные."""
from io import BytesIO
import json
from pathlib import Path
import zipfile

from docx import Document
from openpyxl import load_workbook
import pytest

from app.gui import server
from pmoos.output import docx_writer, returned_docx
from pmoos.paths import project_paths
from pmoos.projects import create_project, export_project, import_project


def doc_bytes(doc):
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


class Flow:
    def __init__(self, project):
        self.p = project
        self.paths = project_paths(project)
        self.out = self.paths["out"]
        self.initial = self.out / "Том 6.1_КОРР.docx"

    def report(self):
        return server.api_corr_report({"project": self.p}, None)

    def args(self, **kw):
        report = self.report()
        v = report["volumes"][0]
        return dict({"release": report["review_release"], "volume": v["volume"], "volume_index": 0,
                     "project": self.p, "revision": v["returned"]["revision"], "row_index": 0,
                     "number": "1", "decision_revision": 0}, **kw)

    def call(self, cmd, **kw):
        return server.api_corr_return({}, self.args(action=cmd, **kw))

    def upload(self, payload, **kw):
        d = self.args(**{"name": "Исправлено.docx", **kw})
        return server.api_corr_compare({k: str(v) for k, v in d.items()}, payload)["report"]["volumes"][0]

    def change(self, value="Колонка 12 м."):
        doc = Document(self.initial)
        doc.paragraphs[1].text = value
        return doc_bytes(doc)

    def target(self):
        return self.call("target", index=1, before="Колонка 10 м.", after="Участок 22 м.")

    def folder(self):
        return next((self.paths["root"] / "manual_returns").iterdir())


@pytest.fixture
def flow(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    name = "Проверка 0.65"
    create_project(name)
    f = Flow(name)
    f.out.mkdir(exist_ok=True)
    doc = Document()
    doc.add_heading("Участки", 1)
    doc.add_paragraph("Колонка 10 м.")
    doc.add_paragraph("Сведения по створу")
    tab = doc.add_table(rows=2, cols=2)
    for cell, text in zip(tab._cells, ["Источник", "Высота", "ИЗА 6001", "12,0"]):
        cell.text = text
    doc.save(f.initial)
    rows = [dict(number="1", mode="manual", was="Колонка 10 м.", shall="Колонка 12 м."),
            dict(number="2", mode="manual", was="", shall="Значение ещё не выбрано"),
            dict(number="3", mode="skip", was="", shall="")]
    v = dict(volume="Том 6.1.docx", output=f.initial.name, rows=rows)
    f.report_file = f.out / (docx_writer._REPORT_NAME + ".json")
    f.data = dict(at="2026-01-01", release_id="sample", volumes=[v],
                  output_keys={f.initial.name: docx_writer._file_key(f.initial)})
    f.report_file.write_text(json.dumps(f.data), "utf-8")
    return f


def test_round_trip_accept_revoke_excel_and_open_separate_copy(flow):
    before = flow.initial.read_bytes()
    copy = Path(flow.call("copy")["path"])
    assert copy.read_bytes() == before and copy != flow.initial
    returned = flow.change()
    copy.write_bytes(returned)
    vol = flow.upload(returned)
    assert vol["returned"]["matches"] == 1 and not vol["returned"]["accepted"]
    assert vol["rows"][0]["comparison"]["match"] and vol["rows"][0]["review"]["state"] == "todo"
    late = flow.args(action="accept", comment="Старая вкладка")
    with pytest.raises(ValueError):
        flow.call("accept", comment=" ")
    with pytest.raises(ValueError):
        flow.call("accept", row_index=1, number="2", comment="Не совпало")
    flow.call("accept", comment="=1+2")
    with pytest.raises(ValueError):
        server.api_corr_return({}, late)
    opened = Path(flow.call("open")["path"])
    assert opened not in (copy, flow.initial) and opened.read_bytes() == returned
    opened.write_bytes(b"work in progress")
    assert flow.report()["volumes"][0]["returned"]["accepted"] == 1
    book = load_workbook(server.api_corr_review({}, flow.args(action="export"))["path"])
    sheet = book.active
    assert sheet["S3"].value == "Принято" and sheet["T3"].data_type == "s" and sheet["T3"].value == "=1+2"
    assert sheet["R3"].value == "Колонка 12 м." and sheet["C3"].value == "К разбору"
    book.close()
    with pytest.raises(ValueError):
        flow.call("revoke", decision_revision=0, comment="Уже изменено")
    flow.call("revoke", decision_revision=1, comment="Нужен оригинал")
    item = flow.report()["volumes"][0]["rows"][0]["comparison"]
    assert not item["accepted"] and item["decision_revision"] == 2
    assert flow.initial.read_bytes() == before and docx_writer.last_report(flow.p) == flow.data
    assert not flow.paths["answers"].exists()


def test_explicit_table_target_and_verified_draft(flow):
    matches = flow.call("search", query="12,0", row_index=1, number="2")["hits"]
    assert len(matches) == 1 and "ячейка" in matches[0]["place"].lower()
    body = dict(row_index=1, number="2", index=matches[0]["index"], before="12,0", after="13,5")
    flow.call("target", **body)
    flow.target()
    draft = Path(flow.call("draft")["path"])
    doc = Document(draft)
    assert doc.tables[0].cell(1, 1).text == "13,5"
    assert doc.paragraphs[1].text == "Участок 22 м."
    with zipfile.ZipFile(flow.initial) as a, zipfile.ZipFile(draft) as b:
        assert a.namelist() == b.namelist()
        assert all(a.read(n) == b.read(n) for n in a.namelist() if n != "word/document.xml")
    checked = flow.upload(draft.read_bytes())
    assert checked["returned"]["matches"] == checked["returned"]["changes"] == 2
    assert not checked["returned"]["accepted"] and checked["rows"][1]["comparison"]["after"] == "13,5"


def test_retarget_keeps_history_including_after_project_transfer(flow):
    data = flow.change()
    flow.upload(data)
    flow.call("accept", comment="Проверено в оригинале")
    flow.target()
    v = flow.report()["volumes"][0]
    assert not v["returned"]["name"] and "comparison" not in v["rows"][0]
    assert v["rows"][0]["target"]["after"] == "Участок 22 м."
    other = Flow(import_project(export_project(flow.p), name="Новое имя"))
    for f in flow, other:
        history, = f.call("history")["items"]
        assert not history["current"] and history["accepted"] == 1
        assert "Проверено в оригинале" in history["comments"][0]
        assert Path(f.call("history_open", history_id=history["id"])["path"]).read_bytes() == data
        assert not f.report()["volumes"][0]["returned"]["accepted"]
    flow.call("clear")
    assert "target" not in flow.report()["volumes"][0]["rows"][0]


@pytest.mark.parametrize("change", [dict(index=-1), dict(index=True), dict(row_index=2, number="3"),
                                    dict(number="2"), dict(before="чужой абзац"), dict(after=""),
                                    dict(after="Колонка 10 м."), dict(after="а\nб"), dict(after="а\x00б"),
                                    dict(revision="старая"), dict(volume="Другой том"), dict(release="другой")])
def test_bad_target_is_not_saved(flow, change):
    params = dict(index=1, before="Колонка 10 м.", after="Участок 22 м.")
    with pytest.raises(ValueError):
        flow.call("target", **{**params, **change})
    assert not flow.report()["volumes"][0]["returned"]["revision"]


def test_same_place_cannot_close_two_remarks(flow):
    flow.target()
    with pytest.raises(ValueError, match="другом замечании"):
        flow.call("target", row_index=1, number="2", index=1, before="Колонка 10 м.", after="Колонка 30 м.")


def test_same_or_broken_docx_does_not_replace_valid_return(flow):
    data = flow.change()
    prior = flow.upload(data)
    invalid = BytesIO()
    with zipfile.ZipFile(BytesIO(data)) as book, zipfile.ZipFile(invalid, "w") as other:
        for name in book.namelist():
            if name != "_rels/.rels":
                other.writestr(name, book.read(name))
    for payload in (b"", b"not word", invalid.getvalue(), flow.initial.read_bytes(), data):
        with pytest.raises(ValueError):
            flow.upload(payload)
    assert flow.report()["volumes"][0] == prior


@pytest.mark.parametrize("action", ["alter", "remove", "ledger", "no_ledger", "stale"])
def test_invalidated_confirmation_is_never_displayed(flow, action):
    flow.upload(flow.change())
    flow.call("accept", comment="Сверено")
    original = next(flow.folder().glob("*.docx"))
    ledger = flow.folder() / "review.json"
    if action == "alter":
        original.write_bytes(flow.change("Колонка 35 м."))
    elif action == "remove":
        original.unlink()
    elif action == "ledger":
        ledger.write_text("{}", "utf-8")
    elif action == "no_ledger":
        ledger.unlink()
    else:
        flow.initial.write_bytes(b"changed")
    vol = flow.report()["volumes"][0]
    assert vol["returned"]["warning"] and not vol["returned"]["accepted"]
    assert "comparison" not in vol["rows"][0]
    with pytest.raises(ValueError):
        flow.call("accept", comment="Нельзя принять")
    if action in ("alter", "remove"):
        previous, = flow.call("history")["items"]
        assert not previous["current"] and previous["warning"]
        with pytest.raises(ValueError):
            flow.call("history_open", history_id=previous["id"])
        assert not flow.upload(flow.change())["returned"]["warning"]


def test_disk_failure_keeps_previous_file_and_ledger(flow, monkeypatch):
    flow.upload(flow.change())
    before = {p.name: p.read_bytes() for p in flow.folder().iterdir()}
    def fail(*args):
        raise OSError("Имитируем нехватку места")
    monkeypatch.setattr(returned_docx, "_atomic_save", fail)
    with pytest.raises(OSError):
        flow.upload(flow.change("Другой текст."))
    assert before == {p.name: p.read_bytes() for p in flow.folder().iterdir()}


def test_release_changed_during_compare(flow, monkeypatch):
    from pmoos.output import docx_compare
    real = docx_compare.compare_docx
    def intervene(*args):
        checked = real(*args)
        flow.initial.write_bytes(b"new")
        return checked
    monkeypatch.setattr(docx_compare, "compare_docx", intervene)
    with pytest.raises(ValueError):
        flow.upload(flow.change())
    assert not list(flow.folder().glob("*.docx")) and not (flow.folder() / "review.json").exists()


def test_complex_format_refuses_draft_without_destroying_spans(flow):
    doc = Document(flow.initial)
    p = doc.paragraphs[1]
    p.text = "Колон"
    p.add_run("ка 10 м.").bold = True
    doc.save(flow.initial)
    flow.data["output_keys"][flow.initial.name] = docx_writer._file_key(flow.initial)
    flow.report_file.write_text(json.dumps(flow.data), "utf-8")
    flow.target()
    with pytest.raises(ValueError, match="оформление"):
        flow.call("draft")
    assert Document(flow.initial).paragraphs[1].runs[1].bold


def test_empty_or_oversize_upload_is_rejected_before_reading():
    for value in (0, -1, returned_docx.MAX_DOCX + 1):
        with pytest.raises(ValueError):
            returned_docx.check_size(value)
