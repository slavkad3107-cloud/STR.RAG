"""Одна строка в журнале, несколько подтверждаемых мест в одном томе."""
from io import BytesIO
from pathlib import Path
import runpy

import pytest
from docx import Document

from app.gui import server
from pmoos.output import word_targets, returned_docx

single = runpy.run_path(str(Path(__file__).with_name("test_v065_returned_docx.py")))
package = runpy.run_path(str(Path(__file__).with_name("test_v066_issue_package.py")))
flow, isolated = single["flow"], package["isolated"]


def places(flow):
    return word_targets.items(flow.report()["volumes"][0]["rows"][0].get("target"))


def second(flow):
    return flow.call("append", index=2, before="Сведения по створу", after="Обновлённые сведения о створе")


def test_two_paragraphs_and_a_table_cell_are_one_decision(flow):
    flow.target()
    stale = flow.args(action="clear")
    second(flow)
    with pytest.raises(ValueError):
        server.api_corr_return({}, stale)
    flow.call("append", index=6, before="12,0", after="17,0")
    assert [t["index"] for t in places(flow)] == [1, 2, 6]
    data = Path(flow.call("draft")["path"]).read_bytes()
    doc = Document(BytesIO(data))
    assert [p.text for p in doc.paragraphs] == ["Участки", "Участок 22 м.", "Обновлённые сведения о створе"]
    assert doc.tables[0].cell(1, 1).text == "17,0"
    vol = flow.upload(data)
    assert vol["returned"]["matches"] == 1 and vol["returned"]["changes"] == 3
    c = vol["rows"][0]["comparison"]
    assert c["match"] and len(c["fragments"]) == 3 and not c["accepted"]
    assert [v["index"] for v in c["fragments"]] == [1, 2, 6]
    flow.call("accept", comment="Сверены абзацы и ячейка.")
    assert flow.report()["volumes"][0]["returned"]["accepted"] == 1
    flow.call("clear", target_index=2)
    assert not flow.report()["volumes"][0]["returned"]["accepted"]
    assert [t["index"] for t in places(flow)] == [1, 6]
    flow.call("clear", target_index=1)
    assert places(flow)[0]["index"] == 6
    assert "items" not in flow.report()["volumes"][0]["rows"][0]["target"]


def test_partial_return_never_confirms_the_whole_row(flow):
    flow.target()
    old = Path(flow.call("draft")["path"]).read_bytes()
    second(flow)
    vol = flow.upload(old)
    c = vol["rows"][0]["comparison"]
    assert not c["match"] and [t["match"] for t in c["fragments"]] == [True, False]
    with pytest.raises(ValueError):
        flow.call("accept", comment="Только первое.")
    original = Document(flow.initial)
    original.paragraphs[2].text = places(flow)[1]["after"]
    result = flow.upload(single["doc_bytes"](original))
    assert not result["rows"][0]["comparison"]["match"]


@pytest.mark.parametrize("cmd", [
    {"action": "target"}, {"action": "clear"}, {"action": "clear", "target_index": True},
    {"action": "target", "target_index": 0}, {"action": "clear", "target_index": 8},
    {"action": "append"}, {"action": "append", "target_index": 1},
    {"action": "target", "target_index": 2}, {"action": "target", "row_index": 1, "number": "2"}
])
def test_one_command_cannot_destroy_or_duplicate_other_targets(flow, cmd):
    flow.target()
    second(flow)
    path = flow.folder() / "review.json"
    before = path.read_bytes()
    args = flow.args(index=1, before="Колонка 10 м.", after="Обновлённая колонка.", **cmd)
    with pytest.raises(ValueError):
        server.api_corr_return({}, args)
    assert path.read_bytes() == before


def test_specific_place_update_keeps_other_places(flow):
    flow.target()
    second(flow)
    before = places(flow)
    flow.call("target", target_index=1, index=1, before="Колонка 10 м.", after="Колонка 15 м.")
    assert places(flow)[0]["after"] == "Колонка 15 м." and places(flow)[1] == before[1]
    result = flow.upload(Path(flow.call("draft")["path"]).read_bytes())
    assert result["rows"][0]["comparison"]["match"]


@pytest.mark.parametrize("value", [True, -1, 1.0, "1", None])
def test_malformed_group_cannot_be_treated_as_a_single_target(value):
    site = dict(index=0, place="Абзац 1", before="Было", after="Стало")
    with pytest.raises(ValueError):
        word_targets.items(dict(items=[site, dict(site, index=value)]))
    with pytest.raises(ValueError):
        word_targets.items(dict(site, items=[site, dict(site, index=1)]))
    with pytest.raises(ValueError):
        word_targets.items({"items": [site, site]})


def setup_manual(replacement="Границы створа подтверждены.", obj=None):
    obj = obj or package["Object"]()
    def operation(action, **kw):
        report = server.api_corr_report({"project": obj.name}, None)
        v = report["volumes"][0]
        params = dict(project=obj.name, release=report["review_release"], volume_index=0,
                      volume=v["volume"], revision=v["returned"]["revision"], row_index=0, number="7")
        if action == "upload":
            return server.api_corr_compare(dict(params, name="Изменения.docx"), kw["raw"])
        return server.api_corr_return({}, dict(params, action=action, **kw))
    operation("target", index=1, before=obj.before, after=obj.after)
    operation("append", index=2, before="Сведения по створу.", after=replacement)
    return obj, operation


def test_final_archive_contains_both_edits_and_one_approval(isolated):
    obj, run = setup_manual()
    data = Path(run("draft")["path"]).read_bytes()
    run("upload", raw=data)
    run("accept", decision_revision=0, comment="Проверены оба места.")
    approved = obj.approve()
    assert approved["ready"]
    part, = approved["answers"][0]["parts"]
    assert len(part["fragments"]) == 2 and "Абзац 2" in part["place"] and "Абзац 3" in part["place"]
    built = obj.call("build", approved)
    folder = Path(obj.call("open", built, id=built["created"])["path"])
    doc = folder / package["pack"].DOCS / built["volumes"][0]["filename"]
    assert doc.read_bytes() == data and list(folder.rglob("*.zip"))
    run("clear", target_index=2)
    assert not obj.call()["ready"] and doc.read_bytes() == data


def test_unsourced_value_in_returned_text_stops_delivery(isolated):
    obj, run = setup_manual("Численность составляет 999 человек.")
    run("upload", raw=Path(run("draft")["path"]).read_bytes())
    run("accept", decision_revision=0, comment="Текст совпал с заданием.")
    current = obj.call()
    assert not current["ready"] and not current["answers"][0]["eligible"]
    assert "999" in str(current["answers"][0]["flags"])
    with pytest.raises(ValueError):
        obj.call("approve", current, number="7", comment="Проверено.")


def test_draft_with_highlight_is_not_a_signed_copy(flow):
    flow.target()
    second(flow)
    marked = Path(flow.call("marked")["path"])
    with pytest.raises(ValueError):
        flow.upload(marked.read_bytes())


def test_complete_content_matches_the_register(flow):
    flow.target()
    second(flow)
    result = flow.upload(Path(flow.call("draft")["path"]).read_bytes())
    item = result["rows"][0]["comparison"]
    target = result["rows"][0]["target"]
    assert word_targets.consistent(target, item)
    assert not word_targets.consistent(target, dict(item, fragments=item["fragments"][:1]))
    assert not word_targets.consistent(target, dict(item, fragments=item["fragments"][::-1]))
    assert not word_targets.consistent(target, dict(item, after="другая редакция"))
    assert not word_targets.consistent(target, dict(item, match=False))


@pytest.mark.parametrize("before,after,expected", [
    ("Количество 888 человек, срок 10 дней.", "Срок 10 дней.", ""),
    ("Масса 11 т, 12 т, 13 т, 14 т, 15 т, 16 т, 17 т.",
     "Масса 11 т, 12 т, 13 т, 14 т, 15 т, 16 т, 999 т.", "999"),
    ("Исходные данные.", "Данные не согласованы.", "отрицание"),
    ("Исходные данные.", "Сведения проверены. Данные не согласованы.", "отрицание"),
    ("Исходные данные.", "Данные будут уточнены.", "обещания"),
    ("Исходные данные.", "ПРАВКА НЕ ЗАВЕРШЕНА. Уточнение.", "завершить"),
    ("57 рабочих и 9 ИТР.", "9 рабочих и 57 ИТР.", "порядок"),
    ("57 рабочих и 9 ИТР.", "57 рабочих и 9 ИТР. Всего 57.", "повторов"),
    ("57 рабочих и 9 ИТР.", "На объекте 57 рабочих и 9 ИТР.", ""),
])
def test_group_checks_both_paragraphs_and_preserves_old_values(before, after, expected):
    source = dict(file="Условия.docx", loc="стр. 1", snippet="Данные согласованы.")
    parts = [dict(place="Абзац 2", index=1, before="Неизвестны.", after="Данные согласованы."),
             dict(place="Абзац 3", index=2, before=before, after=after)]
    flags = word_targets.content_issues(dict(sources=[source]), dict(token="1", fragments=parts))
    if expected:
        assert any("Абзац 3" in reason and expected in reason for reason in flags)
    else:
        assert not flags


def test_mixed_volume_keeps_automatic_partial_replacement(isolated):
    from pmoos.output import docx_writer as writer
    obj = package["Object"]()
    volume = obj.rep["volumes"][0]
    original = obj.out / volume["output"]
    doc = Document(original)
    doc.add_paragraph("Сведения. Данные предварительные. Сверить материалы.")
    plan = [dict(number="6", mode="replace", was="Данные предварительные.", shall="Данные согласованы.",
                 location="подробно", idx=3, k=1, is_table=False)]
    writer._apply_plan(doc, plan, writer._Index(doc))
    doc.save(original)
    volume["rows"] += writer._checked_rows(original, plan, None)
    obj.rep["output_keys"][original.name] = writer._file_key(original)
    obj.data["answers"].append(dict(obj.a, number="6", remark="Проверить данные."))
    obj.data["count"] = 2
    obj.save()
    obj, run = setup_manual(obj=obj)
    run("upload", raw=Path(run("draft")["path"]).read_bytes())
    run("accept", decision_revision=0, comment="Сверено.")
    view = obj.call()
    assert not view["blocked"] and all(a["eligible"] for a in view["answers"])
    for number in ("6", "7"):
        view = obj.call("approve", view, number=number, comment="Согласовано.")
    assert obj.call("build", view)["ready"]


def test_dialog_identifies_each_saved_target(tmp_path):
    ui = runpy.run_path(str(Path(__file__).with_name("test_v065_return_ui.py")))
    result = ui["run"](tmp_path, """
    chooseReturnTarget=targetDialog;
    const rep=report(), second={place:"Абзац 11",before:"Было",after:"Стало",index:11};
    rep.volumes[1].rows[0].target={items:[target,second]};
    _replies.corr_return=(url,opt)=>{
      const body=JSON.parse(opt.body);sent.push(body);
      if(body.action==="search")return {hits:[],next:0};
      return {report:report()};
    };
    show(rep);inspectChange(1,0);field("returnTarget").onclick();await tick();
    out.first=field("targetAfter").value;
    field("savedPlace1").onclick();
    out.second=field("targetAfter").value;
    field("placeAdd").onclick();
    out.reset=field("targetSave").disabled;
    field("savedPlace1").onclick();
    confirm=()=>true;await field("targetClear").onclick();await tick();
    out.sent=sent.at(-1);
    """)
    assert result["first"] == "После выбора" and result["second"] == "Стало"
    assert result["reset"] and result["sent"]["action"] == "clear"
    assert result["sent"]["target_index"] == 11
