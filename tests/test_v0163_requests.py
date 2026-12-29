"""Построчный ввод и согласование проверяются на учебных данных."""
import json
from pathlib import Path
import runpy

import pytest

from app.gui import server as gui
from pmoos.output.gaps import collect_gaps
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as b
from pmoos.projects import register_project

PROJECT = "Проверка ввода"
ASK = "Паспорт топлива.\nВысота и диаметр.\nОписание источников.\nОснование расчёта."
ANSWER = "Сведения приведены в приложении."
LOCATION = "Том 6.1 пункт 4"


def row(n="1", **changes):
    a = dict(number=n, remark="Указать исходные данные.", status="draft", answer=ANSWER,
             missing_data=ASK, attachments=["Первый документ", "Второй документ"],
             edit_location=LOCATION, edit_was="Старое значение", edit_shall="Новое значение",
             target_volumes=["6.1"], sources=[], volume_edits={"6.1": dict(edit_location=LOCATION)})
    return dict(a, **changes)


def start(**changes):
    register_project(PROJECT)
    b._save(PROJECT, dict(project=PROJECT, answers=[row(**changes), row("2")]))
    return gui.api_answers({"project": PROJECT}, {})


def stored():
    return b.load_answers(PROJECT)["answers"][0]


def save(d, **fields):
    card = d["answers"][0]
    meta = d["recovery"]
    return gui.api_answer_edit({}, dict(project=PROJECT, number="1", revision=card["revision"],
                                        track_input=True, scope=meta["scope"], sheet=meta["sheet"], fields=fields))


@pytest.mark.parametrize("new", [ASK + "\nТребуется схема.", ASK.replace("\n", "\n\n", 1),
                                 ASK.replace("\n", " "), ASK.replace(" и ", "\nи "), ASK + "\r\nНовая строка."])
def test_full_path(new):
    d = start()
    assert d["answers"][0]["missing_data"] == ASK
    assert save(d, missing_data=new)["status"] == "draft"
    a, other = b.load_answers(PROJECT)["answers"]
    assert other == row("2")
    assert a["missing_data"] == new and a["answer"] == a["user_answer"] == ANSWER
    assert a["attachments"] == row()["attachments"] and "answer" not in a["expert_fields"]
    assert gui.api_answers({"project": PROJECT}, {})["answers"][0]["missing_data"] == new
    work = gui.api_missing_docs({"project": PROJECT}, {})["items"][0]["work"]
    assert work["requests"] == [new] and work["request"] == new
    gaps = collect_gaps(PROJECT)
    assert gaps["rows"][0]["need"] == new and gaps["tasks"][0]["request"] == new


@pytest.mark.parametrize("value", [ASK, ASK.replace("\n", "\r\n"), ASK.replace(" и ", "    и "), "\n" + ASK])
def test_no_change(value):
    d = start(status="rejected")
    file = project_paths(PROJECT)["answers"]
    old = file.read_bytes()
    assert save(d, missing_data=value)["unchanged"]
    assert file.read_bytes() == old


@pytest.mark.parametrize("state", ["proposed", "rejected", "accepted", "edited"])
@pytest.mark.parametrize("field", ["edit_location", "volume", "answer", "missing_data"])
def test_breaks_are_not_approval(state, field):
    from docx import Document
    from pmoos.output.docx_writer import preview_corrections
    d = start(status=state, missing_data="", attachments=[], oos_volume="ООС том 6.1.pdf", expert_fields=[])
    folder = project_paths(PROJECT)["root"] / "corr_sources"
    folder.mkdir(exist_ok=True)
    file = folder / "ООС том 6.1.docx"
    doc = Document()
    doc.add_paragraph(row()["edit_was"])
    doc.save(file)
    original = file.read_bytes()
    d = gui.api_answers({"project": PROJECT}, {})
    change = LOCATION.replace(" пункт", "\nпункт")
    fields = dict(volume_edits={"6.1": dict(edit_location=change)}) if field == "volume" else {
        field: {"edit_location": change, "answer": ANSWER.replace(" в ", "\nв "),
                "missing_data": "Укажите\nвысоту"}[field]}
    assert save(d, **fields)["status"] == "draft"
    a = stored()
    assert "answer" not in a["expert_fields"] and "edit_location" not in a["expert_fields"]
    assert "volume_edits.6.1.edit_location" not in a["expert_fields"]
    if field == "volume":
        assert a["volume_edits"]["6.1"]["edit_location"] == change
    else:
        assert a[field] == fields[field]
    preview = preview_corrections(PROJECT, [file])
    assert preview["accepted"] == 0 and not preview["stats"].get("replace")
    assert file.read_bytes() == original


@pytest.mark.parametrize("mixed", [False, True])
def test_wrong_volume_rejects_whole_submission(mixed):
    d = start(volume_edits={"6.1": dict(edit_location=LOCATION), "6.2": dict(edit_location="Том 6.2")})
    fields = {"volume_edits": {"6.2": {"edit_location": "другая глава"}}}
    if mixed:
        fields["missing_data"] = "Новый пункт"
    file = project_paths(PROJECT)["answers"]
    before = file.read_bytes()
    with pytest.raises(ValueError, match="6.2"):
        save(d, **fields)
    assert file.read_bytes() == before


@pytest.mark.parametrize("bad", [{"6.1": {"edit_shal": "ошибка"}}, {"6.1": {"edit_shall": 3}},
                                 {" 6.1": {"edit_was": "было"}}, False])
def test_no_silent_partial_write(bad):
    d = start()
    with pytest.raises(ValueError):
        save(d, volume_edits=bad, missing_data="Новый пункт")
    assert stored() == row()


@pytest.mark.parametrize("sep", ["\n", "\r", "\r\n", ";", "; "])
def test_attachments(sep):
    d = start()
    save(d, attachments=sep.join(["Справка", "План", "Акт"]))
    assert stored()["attachments"] == ["Справка", "План", "Акт"]


def test_semicolon_inside_a_label():
    names = ["Ведомость; лист А", "Схема"]
    d = start(attachments=names)
    save(d, attachments="\n".join(names + ["Акт"]))
    assert stored()["attachments"] == names + ["Акт"]


def test_multiline_label_needs_list():
    d = start(attachments=["Ведомость\nлист А"])
    with pytest.raises(ValueError):
        save(d, missing_data="Другое", attachments="Схема\nлист Б")
    assert stored()["missing_data"] == ASK
    save(d, attachments=["План\nлист Б", "Сводка; лист А"])
    assert stored()["attachments"] == ["План\nлист Б", "Сводка; лист А"]


@pytest.mark.parametrize("legacy,expected", [("Письмо\nПлан", ["Письмо", "План"]),
                                              ([123, "План"], ["123", "План"]),
                                              ({"Том": "Схема"}, ["Том — Схема"])])
def test_old_documents(legacy, expected):
    d = start(attachments=legacy, missing_data=["Высота", "Схема"])
    assert d["answers"][0]["attachments"] == expected
    assert d["answers"][0]["missing_data"] == "Высота\nСхема"
    work = gui.api_missing_docs({"project": PROJECT}, {})["items"][0]
    assert work["attachments"] == expected and work["work"]["request"] == "Высота\nСхема"
    assert collect_gaps(PROJECT)["rows"][0]["need"] == "Высота\nСхема"
    assert stored() == row(attachments=legacy, missing_data=["Высота", "Схема"])


@pytest.mark.parametrize("old,new", [({"том А": "Высота"}, {"том Б": "Высота"}),
                                      (["Высота", "Источник"], "Высота\nИсточник")])
def test_raw_data_part_of_revision(old, new):
    d = start(missing_data=old)
    data = b.load_answers(PROJECT)
    data["answers"][0]["missing_data"] = new
    b._save(PROJECT, data)
    with pytest.raises(ValueError):
        save(d, missing_data="Старый ввод")
    assert stored()["missing_data"] == new


def test_request_with_empty_old_answer():
    d = start(answer="", needs_ai=True)
    save(d, missing_data="Схема\nПисьмо")
    assert stored()["needs_ai"] and not stored()["answer"] and stored()["status"] == "draft"


def test_html_and_post(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result = run(tmp_path, r"""
      P = "Тест";
      const item={number:"1",answer:"",remark:"Вопрос",status:"draft",revision:"R1",
        attachments:["Схема\nЛист", "Письмо"],missing_data:"Вопрос\n</textarea><i>пример</i>",
        volume_edits:{"6.1":{edit_location:"Приложение\nсхема"}}};
      _replies.answers={project:P,answers:[item]};
      await renderAnswers("1");
      out.html=_el("ansDetail").innerHTML;
      _el("edMiss").value="Высота\nПлан";
      _el("edAtt").value="Схема\\nЛист\nПисьмо\nАкт";
      await saveAnsEdit();
      out.post=_fetchLog.find(x=>x.startsWith("/api/answer_edit "));
    """)
    html = result["html"]
    for field in ("edMiss", "edAtt", "edLoc", "veLoc0"):
        assert f'<textarea id="{field}"' in html
    assert "Вопрос\n&lt;/textarea&gt;&lt;i&gt;пример&lt;/i&gt;" in html
    assert json.loads(result["post"].split(" ", 1)[1])["fields"] == {
        "missing_data": "Высота\nПлан", "attachments": ["Схема\nЛист", "Письмо", "Акт"]}


@pytest.mark.parametrize("old", [{"том А": "Источник"}, ["Уточнить", "Высота"], 123])
def test_old_fields_in_document_and_check(old):
    from docx import Document
    from pmoos.output import answers_table, docx_writer
    from pmoos.answer_fields import request_text

    d = start(missing_data=old, attachments="Схема\nПисьмо")
    a = stored()
    assert answers_table.issue_attachment_titles(a, []) == ["Схема", "Письмо"]
    report = Document()
    docx_writer._add_corrections(report, [a])
    assert request_text(old) in "\n".join(p.text for p in report.paragraphs)
    doc = Document()
    doc.add_paragraph(a["edit_was"])
    plan, _ = docx_writer.plan_corrections(doc, [a], "6.1", project=PROJECT)
    assert plan[0]["attachments"] == ["Схема", "Письмо"]
    save(d, attachments="Справка")
    assert not stored().get("checks_failed") and stored()["missing_data"] == old


def test_unbound_sheet_is_explained():
    start()
    folder = project_paths(PROJECT)["remarks_dir"]
    folder.mkdir(exist_ok=True)
    (folder / "Опрос.txt").write_text("Опишите основание подбора.", encoding="utf8")
    d = gui.api_answers({"project": PROJECT}, {})
    m = d["recovery"]
    a = d["answers"][0]
    item = dict(number="1", remark=a["remark"], revision=a["revision"], sheet=m["sheet"],
                fields={"missing_data": ASK})
    data = dict(key="2" * 32, project=PROJECT, scope=m["scope"])
    saved = gui.api_answer_input({}, dict(data, action="save", item=item))
    data["etag"] = saved["etag"]
    result = gui.api_answer_input({}, dict(data, action="view"))
    assert not result["current"] and "нет привязки" in result["note"] and result["item"] == item
    with pytest.raises(ValueError):
        gui.api_answer_input({}, dict(data, action="restore", number="1", revision=a["revision"]))
