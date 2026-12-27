"""Полный возврат на сверку места и повторное согласование после замены тома."""
from io import BytesIO
from pathlib import Path
import runpy

import pytest
from docx import Document

from app.gui import server
from pmoos.output import docx_writer, placement_source
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block


sim = runpy.run_path(str(Path(__file__).with_name("test_v091_placement.py")))
Q, P = sim["Q"], sim["P"]


def saved():
    return block.load_answers(P)["answers"][0]


def selection(view):
    return dict(Q, number="31", revision=view["answer_revisions"]["31"], preview_id=view["preview_id"])


@pytest.mark.parametrize("mode", ["replace", "insert"])
def test_return_one_placement_and_approve_new_edition(mode):
    original = sim["accept"](mode, own=(mode == "replace"))
    doc = Document(BytesIO(original))
    doc.core_properties.comments = "Новая редакция с тем же уточняемым пунктом"
    buf = BytesIO()
    doc.save(buf)
    sim["upload"](buf.getvalue())
    before = saved()
    preview = server.api_corr_preview({}, Q)
    change = sim["change"](preview)
    assert change["review_place"] == "6.2" and change["placement_problem"]
    assert change["mode"] == "manual" and not change.get("candidate")
    req = dict(selection(preview), volume="6.2")
    for bad in (dict(req, volume="6.3"), dict(req, preview_id="old"), dict(req, revision="old")):
        with pytest.raises(ValueError):
            server.api_return_place({}, bad)
        assert before == saved()
    server.api_return_place({}, req)
    row = saved()
    assert row["answer"] == before["answer"] and row["edit_shall"] == before["edit_shall"]
    assert row["status"] == "draft" and row["flags_stale"] and not row.get("placements")
    assert row["placement_history"][-1]["previous"] == before["placements"]["6.2"]
    if mode == "replace":
        assert row["volume_edits"]["6.2"]["edit_was"] == row["edit_was"] == sim["NEAR"]
    with pytest.raises(ValueError):
        server.api_return_place({}, req)
    fresh = server.api_corr_preview({}, Q)
    server.api_save_check({}, dict(selection(fresh), check_token=fresh["check_tokens"]["31"]))
    assert saved()["status"] == "draft"
    approved = server.api_decide({}, dict(Q, numbers=["31"], status="accepted",
                                          revision=sim["card"]()["revision"], confirm_flags=True))
    assert approved["count"] == 1
    confirmed = server.api_corr_preview({}, Q)
    item = sim["change"](confirmed)
    assert not item.get("placement_problem") and not item.get("candidate_blocked")
    c = item["candidate"]
    server.api_corr_accept({}, dict(selection(confirmed), volume="6.2", mode=mode,
                                    text=c["text"], heading=c.get("heading") or ""))
    assert saved()["placements"]["6.2"]["edition"] != before["placements"]["6.2"]["edition"]
    written = server.api_corr_write({}, dict(Q, source_revision=sim["revision"]()))
    assert written["outputs"] and not written["failed"]
    result = Document(written["outputs"][0])
    rows = [p.text for p in result.paragraphs]
    dest = sim["NEW"] if mode == "replace" else sim["ADD"]
    assert rows.index(dest) == rows.index(sim["FIRST"]) + 1
    assert not docx_writer.volume_statuses_meta(P)["stale"]


def test_recheck_refuses_race_after_preview():
    sim["accept"]("replace")
    sim["upload"](sim["book"](sim["MOVED"]))
    req = dict(selection(server.api_corr_preview({}, Q)), volume="6.2")
    before = saved()
    sim["upload"](sim["book"](sim["RETITLED"]))
    with pytest.raises(ValueError):
        server.api_return_place({}, req)
    assert saved() == before


@pytest.mark.parametrize("heading", [sim["MOVED"], sim["RETITLED"], "8 Водоснабжение во время эксплуатации"])
def test_editor_legacy_without_placement_does_not_repeat_wrong_section(heading):
    sim["accept"]("replace", own=True)
    data = block.load_answers(P)
    row = data["answers"][0]
    row.pop("placements")
    row["force_apply"] = {"6.2": True}
    block._save(P, data)
    sim["upload"](sim["book"](heading))
    plan = sim["change"](server.api_corr_preview({}, Q))
    assert plan["mode"] == "manual" and plan["placement_problem"] and plan["review_place"] == "6.2"
    out = server.api_corr_write({}, dict(Q, source_revision=sim["revision"]()))
    assert sim["NEW"] not in [p.text for p in Document(out["outputs"][0]).paragraphs]
    fresh = server.api_corr_preview({}, Q)
    server.api_return_place({}, dict(selection(fresh), volume="6.2"))
    assert saved()["placement_history"][-1]["previous"]["from_journal"]
    assert not saved()["volume_edits"]["6.2"]["edit_was"]


def test_legacy_report_without_placement_and_manual_only():
    old = {"volume": "ООС том 6.2.docx", "rows": [dict(number="31", mode="replace",
            location_answer="Том 6.2, п. 3.5.2", vol_section="п. 8.4")]}
    report = {"volumes": [old]}
    folder = project_paths(P)["root"] / "corr_sources"
    assert placement_source.report_problem(report, [], folder)
    old["rows"][0]["mode"] = "manual"
    assert not placement_source.report_problem(report, [], folder)
    old["rows"][0].update(mode="replace", vol_section="п. 3.5.2.1")
    assert not placement_source.report_problem(report, [], folder)


def test_same_number_different_files_ambiguous():
    folder = server._corr_dir(P)
    for name in ("ООС том 6.2.docx", "Второй том 6.2.docx"):
        (folder / name).write_bytes(sim["book"](sim["FIRST"]))
    with pytest.raises(ValueError):
        placement_source.select_source(folder, "6.2")


def test_gui_return_placement_keeps_draft(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, """
      P="П";
      const base={number:"31",remark:"Р",status:"accepted",answer:"Мой текст",edit_shall:"Новый текст",revision:"R"};
      _replies.answers={project:P,answers:[base]};
      await renderAnswers("31");
      _replies.corr_preview={preview_id:"A",answer_revisions:{"31":"R"},stats:{manual:1},
        volumes:[{volume:"6.2",changes:[{number:"31",volume_token:"6.2",mode:"manual",placed:"вручную",
          placement_problem:"Сменился том <имя>",review_place:"6.2",shall_full:base.edit_shall}]}]};
      await checkPlacement();
      out.html=_el("ansDetail").innerHTML;
      out.notes=window._placeWarn;
      _replies.return_place=(_,args)=>{out.payload=JSON.parse(args.body);return {ok:true,status:"draft"}};
      globalThis.confirm=()=>true;
      _replies.answers={project:P,answers:[{...base,status:"draft",flags_stale:true,revision:"R2"}]};
      await returnPlacement(window._ans[0],"6.2");
      out.draft=window._ans[0].status;out.stale=window._previewId;
    """)
    assert "Вернуть место на сверку" in result["html"] and "&lt;имя&gt;" in result["html"]
    assert "data-force=" not in result["html"] and "№ 31" in result["notes"]
    assert result["payload"] == dict(number="31", volume="6.2", project="П", revision="R", preview_id="A")
    assert result["draft"] == "draft" and not result["stale"]


@pytest.mark.parametrize("heading", [sim["MOVED"], "8 Водоснабжение во время эксплуатации"])
def test_numbered_word_heading_is_stronger_than_match_without_history(heading):
    from docx import Document
    doc = Document(BytesIO(sim["book"](heading)))
    row = dict(number="4", remark="Указать способ сбора отходов.", status="accepted",
               answer="Сбор отходов уточнён.", edit_was=sim["OLD"], edit_shall=sim["NEW"],
               edit_location="Том 6.2, п. 3.5.2", force_apply={"6.2": True}, target_volumes=["6.2"])
    plan, _ = docx_writer.plan_corrections(doc, [row], "6.2")
    assert plan[0]["mode"] == "manual" and "п. 8" in plan[0]["hint"]


def test_wrong_heading_in_legacy_record_with_same_number(tmp_path):
    import json
    folder = tmp_path / "corr_sources"
    folder.mkdir()
    original = {"volume": "ООС том 6.2.docx", "rows": [dict(number="31", mode="replace",
                location_answer="Том 6.2, п. 3.5.2", vol_section="п. 3.5.2")]}
    data = [dict(number="31", volume_edits={"6.2": {"edit_was": sim["OLD"]}})]
    ledger = dict(number="31", status="placement", user_answer="том 6.2: " + sim["OLD"])
    (tmp_path / "decisions.jsonl").write_text(json.dumps(ledger) + "\n", encoding="utf-8")
    assert placement_source.report_problem(dict(volumes=[original]), data, folder)
    original["rows"][0]["mode"] = "manual"
    assert not placement_source.report_problem(dict(volumes=[original]), data, folder)
