"""Замечание с обещанием остаётся открытым, в том числе после согласования рабочего тома."""
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import answers_table as tables
from pmoos.output.answer_pending import data_reason, pending_reason, missing_text
from pmoos.pipeline import block1_answers as block

Object = runpy.run_path(str(Path(__file__).with_name("test_v066_issue_package.py")))["Object"]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


LATER = "Информация о составе одновременно работающей техники будет уточнена."
DONE = "По ведомости в дневную смену предусмотрена одна установка."
OPEN = [
    LATER, "Будет уточнена.", "Будут представлены.", "Ответ уточним позднее.",
    "Проектная документация будет дополнена после согласования.",
    "Замечание принято. Замечание учтено.", "Замечание учтено в полном объёме.",
    "Состав техники уточняется. Результат сообщим позднее.", "Документы направим дополнительно.",
    "Информация о составе одновременно работающей техники подлежит уточнению.",
    "Пересчёт в работе.", "Состав одновременно работающей техники уточняется.",
    "Для расчёта требуется график работ. Утверждённая схема приведена в приложении.",
    "Для расчёта требуется график и ведомость. График приведён в приложении.",
    "Для расчёта требуется график работ. График не приведён.",
    "График приведён в приложении. Для ответа требуется справка.",
    "Замечание принято к сведению.", "Учтено", "Сведения будут направлены дополнительно.",
    "Для ответа требуется ведомость одновременной работы техники.",
    "Не хватает исходных данных.", "Требуется ведомость одновременной работы техники.",
    "Отсутствуют исходные данные.", "Исходные данные отсутствуют.",
    "После получения исходных данных расчёт планируется уточнить.",
    "Нужны исходные данные.", "Таблица будет дополнена после проверки.",
    "Планируем исправить ссылку.", "Представим расчёт.", "Уточнены будут сведения в проекте.",
    "Необходимо получить схему.", "Для расчёта необходима схема.",
    "Сведения БУДУТ\u00a0УТОЧНЕНЫ.", "Расчёт будет пересчи\u00adтан по результатам.",
    "Замечание принято. Исходные данные не предоставлены.",
    "Схема есть. В таблицу будут внесены изменения.",
]


@pytest.mark.parametrize("text", OPEN)
def test_result_must_not_be_a_promise(text):
    row = dict(status="accepted", answer=text, edit_shall="Работы ведутся в дневную смену.",
               sources=[dict(file="Том.pdf", snippet="Есть сведения.", loc="стр. 1")])
    assert pending_reason(row)
    assert tables.ready_info(row)[0]
    assert tables.review_flags(row)
    assert not tables._explanation(dict(row, edit_shall=""))


@pytest.mark.parametrize("text", [
    DONE, "Во время строительства будет использоваться один экскаватор.",
    "Отчёт будет представлен в уполномоченный орган ежегодно.",
    "Проектом предусмотрено устройство ограждения. Оно будет выполнено до начала работ.",
    "После строительства будет выполнено озеленение.",
    "Подрядчик будет выполнять мониторинг в соответствии с графиком.",
    "Состав указан в таблице расчётных нагрузок.", "Уточнение не требуется по результатам сверки.",
    "Замечание принято. В графе объёма указана фактическая производительность.",
    "Значение уточнено. Пересчёт не требуется.", "Исходные данные приведены в приложении.",
    "Для расчёта требуется график работ. Утверждённый график приведён в приложении.",
])
def test_future_measures_and_completed_results_are_distinct(text):
    assert pending_reason({"answer": text}) == ""


@pytest.mark.parametrize("empty", [None, "", "Нет.", "нет", "Не требуется", "  — ", "-", "отсутствуют", "Не выявлено."])
def test_empty_mark_is_not_a_request(empty):
    row = dict(answer=DONE, missing_data=empty, requires_docs=False)
    assert not missing_text(row) and not pending_reason(row)
    assert not tables.issue_needs_data(row, [])
    assert tables._explanation(row)


@pytest.mark.parametrize("field", ["edit_shall", "volume_edits"])
def test_missing_even_if_edit_is_present(field):
    value = {"6.1": dict(edit_shall="Текст тома.")} if field == "volume_edits" else "Текст тома."
    row = dict(answer=DONE, missing_data="Нет данных о сроках.", **{field:value})
    assert data_reason(row) and "нужны данные" in tables.review_flags(row)
    assert tables.ready_info(row)[0] and tables.issue_needs_data(row, [])


def test_user_answer_overrides_old_model_text():
    assert not pending_reason(dict(answer=LATER, user_answer=DONE))
    assert pending_reason(dict(answer=DONE, user_answer=LATER))


@pytest.mark.parametrize("request_text", ["Требуется пересчёт объёмов.", "Требуется выполнить расчёт.",
                                     "Требуется: пересчёт платы.", "Необходим расчёт уровня шума."])
def test_missing_result_does_not_invent_a_missing_document(request_text):
    row = dict(answer=request_text, edit_shall="Проектный абзац.")
    assert not data_reason(row)
    assert "выполнить расчёт" in pending_reason(row)
    assert "нужны данные" not in tables.review_flags(row)


def test_no_acceptance_from_decision_placement_or_flags():
    f = Object(answer=LATER, status="proposed")
    card = server.api_answers(dict(project=f.name), None)["answers"][0]
    assert card["pending_reason"] and card["not_ready"] and card["review_flags"]
    tasks = server.api_missing_docs(dict(project=f.name), None)["items"]
    assert len(tasks) == 1 and tasks[0]["pending_reason"] == card["pending_reason"]
    d = dict(project=f.name, numbers=["7"], status="accepted", revisions={"7":card["revision"]})
    before = f.paths["answers"].read_bytes()
    assert server.api_decide({}, dict(d, bulk=True))["kept"] == ["7"]
    with pytest.raises(ValueError, match="обещания"):
        server.api_decide({}, dict(d, confirm_flags=True))
    with pytest.raises(ValueError, match="обещания"):
        block.set_decision(f.name, "7", status="accepted")
    with pytest.raises(ValueError, match="обещания"):
        block.accept_placement(f.name, "7", "6.1", f.before)
    assert before == f.paths["answers"].read_bytes()


@pytest.mark.parametrize("pending", [dict(answer=LATER),dict(user_answer=LATER),
                                     dict(missing_data="Запросить первичный расчёт."),
                                     dict(answer="Замечание принято к сведению.")])
def test_legacy_accepted_with_valid_location_cannot_be_issued(pending):
    f = Object(**pending)
    f.change()
    before = f.paths["answers"].read_bytes()
    with pytest.raises(ValueError, match="До согласования"):
        server.set_force_apply(f.name, "7", "6.1", True)
    view = f.call()
    assert not view["answers"][0]["eligible"] and not view["ready"]
    assert any("До согласования" in s for s in view["answers"][0]["flags"])
    with pytest.raises(ValueError):
        f.call("approve", view, number="7", comment="Проверено место")
    doc = f.call("build", view)
    path = Path(f.call("open", doc, id=doc["created"])["path"])
    assert "РАБОЧИЙ" in path.name and not list(path.rglob("*.zip"))
    assert before == f.paths["answers"].read_bytes()


def test_completed_answer_can_still_be_issued():
    f = Object(missing_data="Нет.",requires_docs=True,answer=DONE)
    f.change()
    assert f.approve()["ready"]


def test_manual_change_saves_a_draft_and_requires_separate_decision(monkeypatch):
    from pmoos.pipeline import volumes
    monkeypatch.setattr(volumes, "volume_texts", lambda project: {"6.1":"Учебные данные."})
    monkeypatch.setattr(volumes, "_reflag", lambda *args: None)
    f = Object(requires_docs=True, missing_data="Нужен календарь.", force_apply={"6.1":True})
    def edit(fields):
        card = server.api_answers(dict(project=f.name), None)["answers"][0]
        return server.api_answer_edit({},dict(project=f.name, number="7",revision=card["revision"], fields=fields))
    assert edit(dict(answer=LATER))["status"]=="draft"
    new = block.load_answers(f.name)["answers"][0]
    assert new["answer"]==LATER and not new.get("force_apply")
    assert edit(dict(answer=DONE, missing_data="Нет."))["status"]=="draft"
    fixed = block.load_answers(f.name)["answers"][0]
    assert not fixed["requires_docs"] and not pending_reason(fixed)
    block.set_decision(f.name, "7", status="accepted")
    assert block.load_answers(f.name)["answers"][0]["status"]=="accepted"


def test_filter_pending_and_avoid_false_accepted_badge(tmp_path):
    run=runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    result=run(tmp_path, r"""
    const a={number:"12",status:"accepted",answer:"Данные будут уточнены.",revision:"aa",
             pending_reason:"получить ведомость <оборудования>",review_flags:["нужны данные"]};
    P="Тест";window._ansFor=P;window._ansSel=-1;window._ansBase=null;
    window._ans=[a,{number:"13",status:"proposed",answer:"Готово."},{...a,status:"rejected",number:"14"}];
    _el("ansFilter").value="pending";_el("ansQuery").value="ведомость";
    filterAnswers();
    out.visible=window._ans.map((a,i)=>!_el("ansRow"+i).hidden);
    out.counter=_el("ansCount").textContent;
    out.badge=listBadge(a,{accepted:"принят"});
    window._ansSel=0;
    const calls=_fetchLog.length;
    toast = (t)=>{out.message=t;};
    await decideSel("accepted");
    out.calls=_fetchLog.length-calls;
    """)
    assert result["visible"]==[True,False,False] and result["calls"]==0
    assert result["counter"]=="Показано 1 из 3"
    assert "Не готов" in result["badge"] and "принят" not in result["badge"]
    assert "&lt;оборудования&gt;" in result["badge"] and "До согласования" in result["message"]
