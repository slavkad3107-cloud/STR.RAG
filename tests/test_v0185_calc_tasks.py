"""Задание расчётчику. Контроль номеров, ручная правка и сохранность остальных полей."""
from copy import deepcopy

import pytest

from app.gui import server
from pmoos.output import answer_changes
from pmoos.output.gaps import work_for_answer
from pmoos.pipeline import answer_archive, block1_answers as b, calc_tasks as task, volumes
from pmoos.pipeline.calc_text import display
from test_v0107_recovery import PROJECT, call, make, open_copy, project, read, submit  # noqa: F401
from test_v074_reask_ui import _run

IDS = ["0061", "0062", "5101", "5102", "5103"]
NOTE = "Для реконструкции сверить высоты источников выбросов в атмосферу № 0061, № 0062, № 5101, № 5102, № 5103."
RIGHT = "Пересчитать рассеивание. ИЗА № 0061, 0062 и ИЗА № 5101–5103."
WRONG = RIGHT.replace("0062", "00612")
LEGACY = "{'task': 'Уточнить состав', 'input_data': {'density': '0.012 кг/м³', 'velocity': '6 м/с'}}"


@pytest.mark.parametrize("text,values", [
    (NOTE, IDS), (RIGHT, IDS), ("ИЗАВ 0061,0062,5101-5103", IDS),
    ("ИЗА №0061,№0062, №№5101, 5102 и 5103", IDS),
    ("ИЗА № 0061,0062 и ИЗА 5101…5103", IDS), ("ИЗА 0061 и № 0062", IDS[:2]),
    ("ИЗАВ ДЭС 5101 — передвижная установка", ["5101"]),
    ("ИЗА № 0061, 0062 — машины.", IDS[:2]), ("ИЗА № 0061,0062 в приложении 4.2", IDS[:2]),
    ("источник выброса № 0045", ["0045"]), ("источники выбросов с № 0061 по № 0062", IDS[:2]),
    ("ИЗА №0061 по состоянию на 2026 год", IDS[:1]), ("ИЗА 0061 по таблице 8.7", IDS[:1]),
    ("ИЗА № 0061; 2026 год. Приказ 1234", IDS[:1]), ("ИЗА 2026 г.", []),
    ("ИЗА 0041. Вариант 0412. Дата 2026-12-30.", ["0041"]),
    ("Вариант 0412. Давление 1000 Па. Номера веществ 0301 и 0330", []),
    ("ИЗА № 10331 или 100021", ["10331","100021"]), ("ИЗА 1001, 1001", ["1001"]),
    ("ИЗА от 1,5 м до 1200 мм", []), ("ИЗА 9999–1234", []), ("ИЗА 6700–7010", []),
    ("ИЗА 0041–003", []), ("ИЗА № 0041.02", []), ("ИЗА 10001234", []),
    ("ИЗА 3200,08", []), ("ИЗА 1998 м3/с", []), ("ИЗА 0100…", ["0100"]),
    ("ИЗА (№№ 0061 и 0062)", IDS[:2]), ("ИЗА №0061 и 0062 из таблицы 2.4", IDS[:2]),
    ("ИЗАВ № 0061–№ 0062, в том числе ИЗАВ № 5370.", ["0061","0062","5370"]),
])
def test_explicit_groups_only(text,values):
    assert task.identifiers(text) == values


@pytest.mark.parametrize("value", [WRONG, "Уточнить ИЗА 0061,0062", "ИЗА 4002 по таблице",
                                   "Уточнить ИЗА № 0061, 0062; 5101, 5102 — ДЭС"])
def test_wrong_ids_do_not_become_a_work_order(value):
    a = dict(number="4", remark=NOTE, calc_task=value, answer="Ответ", status="accepted",
             edit_was="В исходной версии.", edit_shall="В новой версии.", force_apply={"*":True})
    before = deepcopy(a)
    reason = task.problem(a)
    assert "ИЗА" in reason and reason in answer_changes.issues(a)
    assert reason == answer_changes.unsafe_replacement(a, "", a["edit_was"], a["edit_shall"])
    printed = work_for_answer(a)["calc_task"]
    assert printed.startswith("Задание приостановлено") and value not in printed
    assert a == before


@pytest.mark.parametrize("text", [RIGHT, RIGHT+" Дополнительный ИЗА 3141.",
                                  "Сверить по таблице без списка.", "Уточнить состав источников."])
def test_extra_basis_and_missing_list_not_a_conflict(text):
    a = dict(remark=NOTE, calc_task=text, status="draft")
    assert not task.problem(a)
    assert work_for_answer(a)["calc_task"] == text


def prepare(value=WRONG):
    data = b.load_answers(PROJECT)
    a = data["answers"][0]
    a.update(calc_task=value, status="accepted", answer="Ответ специалиста.", user_answer="Ответ специалиста.",
             remark=NOTE, target_volumes=["6.2"], category="Перерасчёт", needs_ai=False,
             force_apply={"6.2":True}, expert_fields=["answer"], confirmed_requisites=["Реквизит"])
    b._save(PROJECT,data)
    return deepcopy(a)


def current():
    return b.load_answers(PROJECT)["answers"][0]


@pytest.mark.parametrize("old", [WRONG, LEGACY, "", "Нет расчётных задач", "Первая строка\nВторая строка"])
@pytest.mark.parametrize("new", [RIGHT, "Проверить источники\nи исходные параметры.", ""])
def test_edit_and_history(project, old, new):
    original=prepare(old)
    entry=make(fields={"calc_task":new})
    submit(entry)
    saved=current()
    if old==new:
        assert saved == original
        return
    assert saved["calc_task"]==new
    assert saved["status"]=="draft" and "calc_task" in saved["expert_fields"]
    assert not saved.get("force_apply") and not saved.get("confirmed_requisites")
    assert saved["ai_text"]["calc_task"] == old
    assert saved["calc_history"][0]["text"]==old
    assert saved["answer"]==saved["user_answer"]==original["answer"]
    assert saved["sources"]==original["sources"]
    view=read()["answers"][0]
    assert view["calc_manual"] and view["calc_history"][0]["text"]==display(old)
    assert not view["calc_problem"]
    assert view["calc_task"]==new
    if new==RIGHT:
        assert view["calc_sources"]["expected"]==view["calc_sources"]["actual"]==IDS
    with pytest.raises(ValueError):
        submit(entry)
    submit(make(fields={"calc_task":new}))
    assert current()==saved
    b.recheck_category(saved)
    assert saved["calc_task"]==new


@pytest.mark.parametrize("raw",[LEGACY,display(LEGACY),display(LEGACY).replace("\n","\r\n")])
def test_structured_task_unchanged(project,raw):
    original=prepare(LEGACY)
    submit(make(fields={"calc_task":raw}))
    assert current()==original
    submit(make(fields={"calc_task":raw, "missing_data":"Нужна ведомость."}))
    assert current()["calc_task"]==LEGACY
    assert not current().get("calc_history") and "calc_task" not in current()["expert_fields"]


def test_repeated_edits_preserve_original_and_prior_expert_text(project):
    prepare(LEGACY)
    for text in [RIGHT, "Уточнить заново.", "", RIGHT]:
        submit(make(fields={"calc_task":text}))
    a=current()
    assert a["ai_text"]["calc_task"]==LEGACY
    assert [r["text"] for r in task.history(a)]==[display(LEGACY),RIGHT,"Уточнить заново.",""]
    assert [r["manual"] for r in task.history(a)]==[False,True,True,True]
    assert {"calc_task","calc_history"} <= set(server._EXPERT_KEYS)
    assert {"calc_task","calc_history"} <= set(b.REVERIFY_KEEP_KEYS)


@pytest.mark.parametrize("new",["", "Начало\nКонец", RIGHT, "Список 1.\n"*500])
def test_recovery_is_not_an_edit(project,new):
    before=prepare()
    entry=make(fields={"calc_task":new})
    entry.update(call("save",entry))
    assert open_copy(entry)["item"]["fields"]=={"calc_task":new}
    assert current()==before
    call("discard",entry)
    assert current()==before


@pytest.mark.parametrize("invalid", [None,True,22,{},["задача"]])
def test_api_wrong_shape_does_not_change_data(project,invalid):
    before=prepare()
    with pytest.raises(ValueError):
        submit(make(fields={"calc_task":invalid}))
    assert current()==before


@pytest.mark.parametrize("state",["Перерасчёт", "Пояснение"])
@pytest.mark.parametrize("text",["", b.CALC_TASK_TEMPLATE+"Уточнить параметры."])
def test_manual_priority(monkeypatch,text,state):
    a=dict(category="Перерасчёт", remark=NOTE, expert_fields=["calc_task"],calc_task=text)
    monkeypatch.setattr(b,"_classify_remark",lambda remark:state)
    b.recheck_category(a)
    assert a["calc_task"]==text
    assert work_for_answer(a)["calc_task"]==text


def test_cannot_force_in_same_operation(project):
    a=prepare()
    with pytest.raises(ValueError):
        b.edit_answer(PROJECT,a["number"],dict(calc_task=RIGHT,answer="Новый текст."),
                      force_changes={"6.2":True})
    assert current()==a


def test_history_and_archive_show_display_not_dict():
    old=dict(expert_fields=["calc_task"],calc_task=LEGACY)
    change,=answer_archive._fields(old,{"calc_task":"Новый текст."})
    assert change["key"]=="calc_task" and change["before"]==display(LEGACY) and not change["reason"]
    old["expert_fields"]=[]
    assert answer_archive._fields(old,{})[0]["reason"]


def test_html_and_input_names(tmp_path):
    _run(tmp_path,r"""
const row={calc_task:"Сверить",calc_sources:{expected:["0012"],actual:["0013"]},
           calc_problem:"отсутствует 0012 <img>",calc_history:[{text:"</div><script>1</script>",at:"дата"}]};
const editor=calcTaskEditor(row,(id,v)=>id+" "+v);
assert.match(editor,/calcReview Сверить/);
assert.match(editor,/В сохранённом задании/);
assert.match(editor,/приостановлено/);
assert.doesNotMatch(editor,/<img>|<script>/);
assert.match(editor,/data-calc-back="0"/);
const [pair]=inputPairs({calc_task:"Новая строка"});
assert.equal(pair.label,"Задание расчётчику");
assert.equal(inputElement(row,pair).id,"calcReview");
assert.equal(calcTaskEditor({},()=>"" ).includes("приостановлено"),false);
""")



@pytest.mark.parametrize("value",["ИЗА №0061 №0062 №5101 №5102 №5103",
                                  "ИЗА 0061\n№ 0062\n№5101 N5102 No. 5103"])
def test_numbered_lists(value):
    assert task.identifiers(value)==IDS
    assert "00612" not in task.problem(dict(remark=NOTE,calc_task=WRONG))


@pytest.mark.parametrize("ref",["страницы PDF 197–198", "Стр.197 — 198", "на страницах 197 и 198",
                                "PDF 197, 198", "PDF стр. 197 и 198", "страница 197", "PDF 197-198",
                                "стр. №197", "PDF 197", "Страницы 197, 198 и 199", "PDF 197 – 198"])
def test_pages_preserve_units(ref):
    from pmoos.output.docx_writer import _novel_entities
    for extra in ("", ", 198 м", ". Высота 198 м"):
        text=ref+extra
        masked=volumes._mask_not_values(text)
        assert len(masked)==len(text)
        assert volumes._num_unit_pairs(masked)==(({"198"},{("198","m")}) if extra else (set(),set()))
        assert not _novel_entities(text,"")
        assert work_for_answer(dict(number="1",status="draft",calc_task=text))["calc_task"]==text


@pytest.mark.parametrize("text",["PDF 197–198 т/год","стр. 197 — 198 т/год","стр. 197,5 м",
                                "страницы 197.5 м", "PDF 197 м³/ч", "PDF 197    кг", "PDF 197 198 т"])
def test_numbers_after_page_label(text):
    assert volumes._mask_not_values(text)==text


def test_page_word_does_not_hide_codes():
    from pmoos.output.docx_writer import _novel_entities
    for raw in ("PDF-197–198","СП 198.123.2013", "АО «ПримерТест»"):
        assert _novel_entities("См. PDF 197–198. "+raw,"")==_novel_entities(raw,"")!=[]


@pytest.mark.parametrize("chosen",[RIGHT,"",{"task":"Исходное."}])
@pytest.mark.parametrize("offered",[WRONG,"",RIGHT,{"task":"Вариант."}])
def test_repeat_keeps_manual_and_history(chosen,offered):
    from pmoos.pipeline.reask import _draft, _summary
    from pmoos.output.docx_writer import _req_ai_texts
    old=dict(remark=NOTE, number="4", answer="Ответ", expert_fields=["calc_task","edit_location"],
             calc_task=chosen, calc_history=[dict(text=LEGACY,manual=False)],
             ai_text={"calc_task":LEGACY},unsupported_numbers_side={"calc_task":["12 м"]})
    candidate=dict(remark=NOTE,number="4",answer="Новый ответ",calc_task=offered,
                   unsupported_numbers_side={"calc_task":["24 м"],"correction":["11 м"]})
    item=dict(before=old,candidate=candidate)
    snapshot=deepcopy(item)
    new=_draft(item,False)
    assert new==_draft(item,False) and new["answer"]==candidate["answer"]
    assert new["calc_task"]==chosen and new["expert_fields"]==["calc_task"]
    assert new["ai_text"]==old["ai_text"] and new["flags_stale"] and new["status"]=="draft"
    assert new["unsupported_numbers_side"]=={"correction":["11 м"],"calc_task":["12 м"]}
    assert new["calc_history"][0]==old["calc_history"][0]
    proposal=display(offered) if display(offered)!=display(chosen) else ""
    assert _summary(new)["calc_option"]==proposal
    if proposal:
        assert proposal in _req_ai_texts(new)
        assert new["calc_history"][-1]["text"]==offered and task.history(new)[-1]["proposal"]
    back=_draft(item,True)
    assert back["calc_task"]==chosen and back["calc_history"]==old["calc_history"]
    new["calc_history"][0]["text"]="Изменено"
    assert item==snapshot
    old["expert_fields"]=[]
    assert _draft(item,False)["calc_task"]==offered
