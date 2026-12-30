"""Согласование именно показанной редакции ответа. Данные и транспорт тестовые."""
import hashlib
import json
import runpy
from pathlib import Path

import pytest

from app.gui import server as gui
from pmoos.output import answers_table
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as answers
from pmoos.projects import register_project


P = "Порт"
SRC = {"file": "Том.pdf", "loc": "стр. 4", "snippet": "Описание изысканий."}


def row(n=1, **change):
    a = dict(number=str(n), remark="Пояснить результаты исследования.", status="proposed",
             answer="Исследования проведены.", attachments=[], edit_was="", edit_shall="",
             edit_location="", missing_data="", unsupported_entities_shall=[], sources=[SRC])
    return dict(a, **change)


def save(*items):
    register_project(P)
    answers._save(P, {"project": P, "answers": list(items)})


def card():
    return gui.api_answers({"project": P}, {})["answers"][0]


def decision(revision, numbers=("1",), **kwargs):
    return gui.api_decide({}, dict(project=P, numbers=list(numbers), status="accepted",
                                   revision=revision, **kwargs))


def edit(revision, **fields):
    return gui.api_answer_edit({}, dict(project=P, number="1", revision=revision, fields=fields))


def test_missing_empty_duplicate_and_repeated_decisions():
    save(row(), row(2, answer="", needs_ai=True))
    cards = gui.api_answers({"project": P}, {})["answers"]
    rev = cards[0]["revision"]
    assert decision(rev, ["missing"])["count"] == 0
    assert decision(cards[1]["revision"], ["2"])["skipped"] == ["2"]
    assert not project_paths(P)["decisions"].exists()
    assert decision(rev, ["1", 1])["count"] == 1
    assert decision(card()["revision"])["count"] == 0
    assert len(project_paths(P)["decisions"].read_text(encoding="utf-8").splitlines()) == 1
    save(row(), row(answer="Другая строка"))
    with pytest.raises(ValueError, match="повторяется"):
        decision(card()["revision"])
    with pytest.raises(ValueError, match="повторяется"):
        edit(card()["revision"], answer="замена")


def test_noop_does_not_change_rejection_or_convert_empty_draft():
    save(row(status="rejected"))
    path = project_paths(P)["answers"]
    before = path.read_bytes()
    assert edit(card()["revision"], answer=row()["answer"])["unchanged"]
    assert path.read_bytes() == before
    assert not project_paths(P)["decisions"].exists()
    save(row(answer="", status="draft", needs_ai=True))
    assert edit(card()["revision"], missing_data="Нет документа")["status"] == "draft"
    assert card()["needs_ai"]
    with pytest.raises(ValueError, match="пустым"):
        edit(card()["revision"], answer="   ")


def test_stale_edit_selection_force_placement_and_requisite_blocked():
    save(row())
    old = card()["revision"]
    edit(old, answer="Другая вкладка")
    current = project_paths(P)["answers"].read_bytes()
    for action in (lambda: edit(old, missing_data="приложение"), lambda: decision(old),
                   lambda: gui.api_corr_accept({}, dict(project=P, number="1", revision=old, text="фрагмент")),
                   lambda: gui.api_corr_force({}, dict(project=P, number="1", revision=old, volume="6.1")),
                   lambda: gui.api_corr_requisite({}, dict(project=P, number="1", revision=old, entity="письмо"))):
        with pytest.raises(ValueError, match="изменил"):
            action()
        assert project_paths(P)["answers"].read_bytes() == current
    assert card()["answer"] == "Другая вкладка"


def test_bulk_stale_cancels_all_and_changes_of_documents_invalidate_card():
    save(row(), row(2))
    cards = gui.api_answers({"project": P}, {})["answers"]
    request = dict(project=P, numbers=["1", "2"], status="accepted", bulk=True,
                   revisions={r["number"]: r["revision"] for r in cards})
    save(row(), row(2, answer="Новая редакция"))
    with pytest.raises(ValueError, match="изменил"):
        gui.api_decide({}, request)
    assert card()["status"] == "proposed"
    (gui._corr_dir(P) / "6.1.docx").write_bytes(b"test")
    with pytest.raises(ValueError, match="изменил"):
        decision(cards[0]["revision"])


def test_fresh_delivery_flags_read_under_lock(monkeypatch):
    save(row())
    state = {"flagged": False}
    def delivery(project, rows):
        assert answers._ANSWERS_LOCK._is_owned()
        return {}, {"1": {"6.1": {"mode": "manual"}}} if state["flagged"] else {}, {}
    def decorate(a, volumes, *, meta=None):
        return dict(a, _corr_notes=["Сверить место"]) if volumes else a
    monkeypatch.setattr(answers_table, "_delivery_statuses", delivery)
    monkeypatch.setattr(answers_table, "_with_corr", decorate)
    old = card()
    assert not old["review_flags"]
    state["flagged"] = True
    with pytest.raises(ValueError, match="изменил"):
        decision(old["revision"])
    now = card()
    assert "Сверить место" in " ".join(now["review_flags"])
    assert decision(now["revision"], bulk=True)["kept"] == ["1"]
    assert decision(now["revision"])["kept"] == ["1"]
    assert decision(now["revision"], confirm_flags=True)["count"] == 1


def test_version_switch_invalidates_old_card():
    save(row())
    old = card()["revision"]
    versions = {"groups":{"g":{"versions":[{"file":"Том.pdf", "is_current":False},
                                           {"file":"Том-2.pdf", "is_current":True}]}}}
    project_paths(P)["versions"].write_text(json.dumps(versions), encoding="utf-8")
    fresh = card()
    assert old != fresh["revision"]
    assert SRC["file"] in " ".join(fresh["review_flags"])
    with pytest.raises(ValueError, match="изменил"):
        decision(old)
    assert decision(fresh["revision"], bulk=True)["kept"] == ["1"]


def test_leaf_checks_index_and_refuses_substituted_file(monkeypatch):
    from pmoos.output import source_page
    name = "Том%20первый.pdf"
    save(row(sources=[dict(SRC, file=name)]))
    paths = project_paths(P)
    paths["uploads"].mkdir(parents=True, exist_ok=True)
    doc = paths["uploads"] / name
    doc.write_bytes(b"%PDF-first")
    state = {"files": {name: {"status": "done", "raw_sha": hashlib.sha256(doc.read_bytes()).hexdigest()}}}
    paths["index_state"].write_text(json.dumps(state), encoding="utf8")
    called = []
    def render(data, number, *, binary):
        assert binary
        called.append((data, number))
        return 4, b"png"
    monkeypatch.setattr(source_page, "_render", render)
    q = dict(project=P, number="1", loc=SRC["loc"], revision=card()["revision"], file=name)
    assert gui.api_page_scan(q, None) == ("image/png", b"png")
    doc.write_bytes(b"other document")
    with pytest.raises(ValueError, match="изменил"):
        decision(q["revision"])
    with pytest.raises(ValueError, match="после индексации"):
        gui.api_page_scan(dict(q, revision=card()["revision"]), None)
    assert called == [(b"%PDF-first", 4)]


def test_no_source_is_not_clean_and_manual_acceptance_keeps_warning():
    save(row(sources=[], retrieved_sources=[SRC], low_support=True, sources_unverified=True))
    a = card()
    assert a["review_flags"] and a["sources_unverified"] and not a["sources"]
    assert a["found_sources"][0]["file"] == SRC["file"] and a["basis_missing"]
    assert decision(a["revision"], bulk=True)["count"] == 0
    with pytest.raises(ValueError, match="Источник не выбран"):
        decision(a["revision"], confirm_flags=True)
    assert card()["review_flags"] and card()["status"] == "proposed"
    save(row(sources=[SRC] * 8, low_support=True))
    a = card()
    assert a["source_warning"] and not a["sources_unverified"] and len(a["sources"]) == 8


def test_legacy_user_text_and_new_approval_required():
    save(row(status="edited", user_answer="Текст эксперта", force_apply={"6.1": True},
             confirmed_requisites=["test"], placements={"6.1": {"was": "Ранее"}}))
    assert card()["answer"] == "Текст эксперта"
    result = edit(card()["revision"], edit_shall="Изменённый текст.")
    assert "заново" in " ".join(result["warnings"])
    stored = answers.load_answers(P)["answers"][0]
    assert stored["answer"] == stored["user_answer"] == "Текст эксперта"
    assert not any(stored.get(k) for k in ("force_apply", "confirmed_requisites", "placements"))


def test_browser_guard_and_saving_only_modified_fields(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    out = run(tmp_path, """
      P = "ОБ";
      _replies.answers = {project:P, answers:[{number:"1",answer:"Текст",remark:"Р",status:"proposed",revision:"R1"}]};
      await renderAnswers("1");
      _fetchLog.length=0;
      _el("edAnswer").value="Исправленный текст";
      await decideSel("accepted");
      await decideAll("accepted");
      await checkPlacement();
      await renderAnswers();
      out.guard=_fetchLog.filter(x=>!x.startsWith("/api/answers_state?")).length;
      out.kept=_el("edAnswer").value;
      await saveAnsEdit();
      out.sent=_fetchLog.find(x=>x.startsWith("/api/answer_edit "));
      _fetchLog.length=0;
      await api("corr_requisite", {project:P, number:"1", entity:"письмо", on:true});
      out.rev=_fetchLog[0];
      window._placeCands={"1":[{text:"Другой проект"}]};
      window._previewCh={"1":[{}]}; window._saveWarn={"1":["другое"]};
      resetAnswerView();
      out.clear=JSON.stringify([window._placeCands,window._previewCh,window._saveWarn,window._ans]);
    """)
    assert out["guard"] == 0 and out["kept"] == "Исправленный текст"
    data = json.loads(out["sent"].split(" ", 1)[1])
    assert data["revision"] == "R1" and data["fields"] == {"answer": "Исправленный текст"}
    assert json.loads(out["rev"].split(" ", 1)[1])["revision"] == "R1"
    assert out["clear"] == "[{},{},{},[]]"


def test_preview_reload_is_bound_to_matching_revision(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    out = run(tmp_path, """
      P = "ОБ";
      const base = {number:"1",answer:"Текст",remark:"Р",status:"accepted",revision:"R1"};
      _replies.answers = {project:P, answers:[base]};
      await renderAnswers("1");
      _replies.corr_preview = {volumes:[{volume:"6.1", changes:[{number:"1",placed:"найдено",
        candidate:{text:"Проверенный абзац"}}]}], stats:{}, answer_revisions:{"1":"R2"}};
      _replies.answers = {project:P,answers:[{...base,revision:"R2",review_flags:["перепроверено"]}]};
      await checkPlacement();
      out.newFlags=window._ans[0].review_flags;
      out.place=window._placeCands["1"][0].text;
      _replies.answers = {project:P,answers:[{...base,revision:"R3"}]};
      await checkPlacement();
      out.old=window._placeCands["1"] || null;
      out.warning=window._placeWarn;
      const pending=renderAnswers("1");
      P="Другой"; resetAnswerView(); await pending;
      out.after=window._ans;
    """)
    assert out["newFlags"] == ["перепроверено"]
    assert out["place"] == "Проверенный абзац" and out["old"] is None
    assert "изменились" in out["warning"] and not out["after"]
