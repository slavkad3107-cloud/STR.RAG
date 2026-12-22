"""Контроль журнала разбора по комплектам, томам и замечаниям."""
import json
from pathlib import Path
import runpy

import pytest


@pytest.fixture
def trial(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    from app.gui import server as s
    from pmoos.output.docx_writer import _file_key, _REPORT_NAME
    from pmoos.paths import project_paths
    from pmoos.projects import create_project
    p = "Проверка 064"
    create_project(p)
    paths = project_paths(p)
    dest = paths["out"]
    dest.mkdir(exist_ok=True)
    f = dest / (_REPORT_NAME + ".json")
    doc = dest / (_REPORT_NAME + ".docx")
    pdf = dest / "Том_ПРАВКИ.pdf"
    doc.write_bytes(b"doc")
    pdf.write_bytes(b"pdf")
    row = dict(number="1", remark="Уточнить", mode="manual", status="Вручную",
               where="тома 1, 2", location="том 1", shall="=123")
    rep = dict(at="2026-12-22T09:00:00", release_id="first", volumes=[
        dict(volume="1.docx", rows=[row], from_pdf=True, pdf=dict(output=str(pdf), rows=[
            dict(page=8, number="1", status="аннотация")])),
        dict(volume="2.docx", rows=[row, dict(row, number="2", mode="skip")])],
        report_docx=str(doc), report_docx_key=_file_key(doc), output_keys={pdf.name: _file_key(pdf)})
    f.write_text(json.dumps(rep), "utf-8")
    q = dict(project=p)
    release = s.api_corr_report(q, None)["review_release"]
    body = dict(**q, action="save", release=release, volume_index=0, row_index=0,
                volume="1.docx", number="1", state="reviewed", note="=1+2", revision=0)
    return s, q, body, f, paths["root"] / "manual_review.json"


def test_review_does_not_change_volume_or_answers(trial):
    s, q, body, f, journal = trial
    before = f.read_bytes()
    result = s.api_corr_review({}, body)["review"]
    assert result["revision"] == 1
    assert s.api_corr_review({}, dict(body, revision=1))["review"] == result
    with pytest.raises(ValueError, match="уже изменили"):
        s.api_corr_review({}, dict(body, note="Запоздалый ввод"))
    a, b = s.api_corr_report(q, None)["volumes"]
    assert a["rows"][0]["review"] == result and b["rows"][0]["review"]["state"] == "todo"
    assert a["rows"][0]["status"] == "Вручную" and f.read_bytes() == before
    assert not (journal.parent / "answers.json").exists()


@pytest.mark.parametrize("bad", [
    dict(note=" "), dict(state="blocked", note=""), dict(state="accepted"),
    dict(volume_index=-1), dict(volume="2.docx"), dict(number="5"), dict(revision=False),
    dict(release="другой"), dict(note="!" * 4001), dict(note="a\x00b")])
def test_invalid_input_never_writes(trial, bad):
    s, _, body, _, journal = trial
    with pytest.raises(ValueError):
        s.api_corr_review({}, {**body, **bad})
    assert not journal.exists()


def test_last_note_survives_reissue_without_reusing_state(trial):
    s, q, body, f, _ = trial
    s.api_corr_review({}, body)
    data = json.loads(f.read_text("utf8"))
    for version in ("second", "third"):
        data["release_id"] = version  # то же время, новая выдача
        f.write_text(json.dumps(data), "utf8")
        rep = s.api_corr_report(q, None)
        row = rep["volumes"][0]["rows"][0]
        assert row["previous_review"]["note"] == "=1+2"
        assert row["review"]["state"] == "todo"
        with pytest.raises(ValueError):
            s.api_corr_review({}, body)
        s.api_corr_review({}, dict(body, release=rep["review_release"], state="working", note=""))
        row = s.api_corr_report(q, None)["volumes"][0]["rows"][0]
        assert row["previous_review"]["note"] == "=1+2"
    data["volumes"][0]["rows"] *= 2
    f.write_text(json.dumps(data), "utf8")
    assert all("previous_review" not in r for r in s.api_corr_report(q, None)["volumes"][0]["rows"])


@pytest.mark.parametrize("bad", [dict(revision=True), dict(slot="чужой"), dict(release="другая"),
                                 dict(number="2"), dict(note=""), dict(volume="2.docx")])
def test_broken_journal_is_preserved(trial, bad):
    s, q, body, _, journal = trial
    s.api_corr_review({}, body)
    entry, = json.loads(journal.read_text("utf8"))
    damaged = json.dumps([{**entry, **bad}])
    journal.write_text(damaged, "utf8")
    rep = s.api_corr_report(q, None)
    assert rep["review_error"] and rep["volumes"][0]["rows"][0]["review"]["state"] == "todo"
    for action in ("save", "export"):
        with pytest.raises(ValueError):
            s.api_corr_review({}, dict(body, action=action, revision=1))
    assert journal.read_text("utf8") == damaged


def test_export_is_plain_text_and_preserves_earlier_work(trial):
    from openpyxl import load_workbook
    s, _, body, _, _ = trial
    s.api_corr_review({}, body)
    export = dict(body, action="export")
    result = s.api_corr_review({}, export)
    assert result["count"] == 3
    path = Path(result["path"])
    book = load_workbook(path)
    sh = book.active
    assert sh["D3"].value == "=1+2" and sh["D3"].data_type == sh["H3"].data_type == "s"
    assert sh["C4"].value == "К разбору" and sh["F3"].value == "том 1" and sh["J3"].value == "8"
    book.close()
    path.write_bytes(b"user edits")
    assert Path(s.api_corr_review({}, export)["path"]) != path and path.read_bytes() == b"user edits"


def test_stale_keeps_history_but_disables_writes(trial):
    s, q, body, f, _ = trial
    s.api_corr_review({}, body)
    (f.parent / "Том_ПРАВКИ.pdf").write_bytes(b"new")
    rep = s.api_corr_report(q, None)
    assert rep["stale"] and rep["review_release"] == body["release"]
    assert rep["volumes"][0]["rows"][0]["review"]["note"] == body["note"]
    assert not rep["volumes"][0]["pdf"]["output"]
    with pytest.raises(ValueError):
        s.api_corr_review({}, dict(body, revision=1))


def test_deleted_project_does_not_return_from_old_tab(trial):
    from pmoos.projects import list_projects
    s, q, body, _, journal = trial
    p = q["project"]
    s.api_project_delete({}, dict(name=p, confirm=p))
    for action in ("save", "export"):
        with pytest.raises(ValueError):
            s.api_corr_review({}, dict(body, action=action))
    assert s.api_corr_report(q, None) == {}
    assert not journal.parent.exists() and p not in list_projects()


def test_import_does_not_open_original_files(trial):
    from pmoos.projects import export_project, import_project
    from pmoos.paths import project_paths
    s, q, body, _, _ = trial
    s.api_corr_review({}, body)
    copy = import_project(export_project(q["project"]), name="Копия")
    folder = project_paths(copy)["out"]
    report = s.api_corr_report({"project": copy}, None)
    assert Path(report["report_docx"]).parent == folder
    assert Path(report["volumes"][0]["pdf"]["output"]).parent == folder
    assert report["volumes"][0]["rows"][0]["previous_review"]["note"] == body["note"]
    Path(report["report_docx"]).write_bytes(b"edits")
    changed = s.api_corr_report({"project": copy}, None)
    assert not changed["report_docx"] and changed["report_warning"]


def test_confirmed_edits_only_and_gui_filters(tmp_path):
    from pmoos.output.answers_table import _unapplied_reason
    from pmoos.output.manual_review import _manual
    assert _manual(dict(mode="insert")) and not _manual(dict(mode="replace", verified=True))
    legacy = dict(mode="replace", status="✓ заменено")
    assert _unapplied_reason({}, {"1": legacy}, None)
    assert not _unapplied_reason({}, {"1": dict(legacy, verified=True)}, None)
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
      const rows=reviewItems({volumes:[
        {volume:"1",rows:[{number:"1",mode:"insert"},{number:"11",mode:"insert",verified:true}]},
        {volume:"2",rows:[{number:"1",mode:"skip",review:{state:"reviewed",note:"Сверено"}}]}]});
      out.open=reviewFilter(rows,"open","","").map(x=>x.n);
      out.num=reviewFilter(rows,"","","№ 1").length;
      out.search=reviewFilter(rows,"manual","1","сверено").length;
      out.done=reviewFilter(rows,"verified","","").map(x=>x.n);
    """)
    assert result == dict(open=["1"], num=2, search=1, done=["11"])
