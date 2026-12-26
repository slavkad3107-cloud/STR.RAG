"""Обещанное изменение должно оставаться проверяемым после ручного редактирования."""
import runpy
from copy import deepcopy
from pathlib import Path

import pytest
from docx import Document

from app.gui import server
from pmoos import memory
from pmoos.output import answer_changes, docx_writer
from pmoos.output.answer_pending import pending_reason
from pmoos.pipeline import block1_answers as block

helper = runpy.run_path(str(Path(__file__).with_name("test_v077_recheck.py")))
PROJECT, store = helper["PROJECT"], helper["store"]
CLAIM = "В том 2.4 уточнена протяжённость трассы ПК 2: 4,75 км."
OLD = "В период строительства предусмотрены защитные ограждения площадки."
OTHER = "Предусмотрены защитные ограждения строительной площадки вблизи ручья."
VALUE = "ПК 2. Длина трассы 4750 м."
PREFIX = "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: сверить документ.\nЧерновик ответа: "


def row(**kw):
    return dict(dict(number="1", status="proposed", remark="Укажите длину участка.",
                     answer=CLAIM, edit_location="том 2.4", target_volumes=["2.4"],
                     sources=[dict(file="Ведомость.pdf", loc="стр. 1", snippet=VALUE)],
                     edit_was=OLD, edit_shall=OTHER, was_verified=True), **kw)


@pytest.mark.parametrize("kw", [
    {}, {"answer": PREFIX + CLAIM}, {"user_answer": CLAIM, "answer": VALUE},
    {"user_answer": CLAIM, "status": "edited", "expert_fields": ["answer", "edit_shall"]},
    {"answer_overclaims": False, "expert_fields": ["edit_shall"]},
    {"answer": PREFIX + VALUE, "edit_shall": VALUE}, {"answer_overclaims": True, "answer": VALUE},
    {"edit_shall": "ПК 2. Длина трассы 4700 м."}, {"edit_shall": "ПК 1. Длина трассы 4750 м."},
    {"edit_shall": "ПК 2. Длина кабеля 4750 м."}, {"edit_shall": "ПК 2. Высота 4750 м."},
    {"edit_shall": "ПК 2. Длина трассы 4750 м²."}, {"edit_shall": "ПК 2. Длина трассы 4750 м/с."},
])
def test_final_claim_and_actual_change(kw):
    a = row(**kw)
    before = deepcopy(a)
    assert pending_reason(a) and not memory.example_ready(a)
    assert a == before


@pytest.mark.parametrize("kw", [
    {"answer": OTHER}, {"user_answer": OTHER}, {"answer": PREFIX+CLAIM, "user_answer": OTHER},
    {"edit_shall": VALUE}, {"edit_shall": "ПК 2. Протяжённость трассы 4,750 км."},
])
def test_complete_edit_or_new_explanation(kw):
    a = row(**kw)
    assert not pending_reason(a)
    assert memory.example_ready(a)


@pytest.mark.parametrize("own,top,valid", [(OTHER, VALUE, False), (VALUE, OTHER, True)])
def test_volume_overrides_top_level(own, top, valid):
    a = row(edit_shall=top, target_volumes=["2.3", "2.4"],
            volume_edits={"2.4": dict(edit_shall=own)}, expert_fields=["volume_edits.2.4.edit_shall"])
    assert bool(not pending_reason(a)) == valid


def test_cleared_destination_cannot_use_another_book():
    a = row(edit_shall=VALUE, target_volumes=["2.3", "2.4"],
            expert_fields=["volume_edits.2.4.edit_shall"])
    assert pending_reason(a)


@pytest.mark.parametrize("old", [
    "Ведомость работ п. 1.18) \nДемонтаж бортов", "п. 3. Сезон работы.",
    "См. табл. 4. Показатели.", "Данные на стр. 60. Значения приведены.",
    "Таблица 5.5.\nРезультаты расчёта.", "См. прил. 6. Ведомость объёмов.",
])
def test_reference_does_not_start_a_list(old):
    assert not answer_changes.list_reason(old, "1. уточнить.\n2. представить.")
    assert not answer_changes.list_reason(old, "в таблице 5.5.\n\nТаблица 5.5.\nПоказатели")
    assert not answer_changes.list_reason("Начало; 7. Меры.", "в таблице 5.5.\n\nТаблица 5.5.\nПоказатели")


def test_partial_list_and_intact_list():
    whole = "1. Первая мера.\n2. Вторая мера.\n3. Третья мера.\n4. Последняя мера."
    partial = "Вторая мера; 3. Третья мера."
    assert answer_changes.list_reason(partial, whole)
    assert not answer_changes.list_reason(whole, whole.replace("Третья", "Основная"))
    assert not answer_changes.list_reason("В п. 2.3 указано значение 4.12 м.", whole)
    assert not answer_changes.list_reason("2. Один пункт.", "2. Один пункт.\n3. Новый пункт.")


@pytest.mark.parametrize("start", ["Начало меры; 3. Сверить", "исполнить; 3. сверить", "3) сверить"])
@pytest.mark.parametrize("new", [
    "1. ограничить срок.\n2. работы по охране.\n3. для охраны.",
    "1) Создать пост; 2) сверить данные; 3) Проверить участок.",
    "1.\u00a0«Положение».\n\u00a02. 15 дней.\n3. проверить.",
    "1. исполнить поручение.\n3. сверить данные.",
])
def test_cannot_repeat_previous_items_in_the_middle(start, new):
    a = row(status="accepted", answer="Перечень мер уточнён.", force_apply={"*": True},
            edit_was=start + " условия проведения строительных работ.", edit_shall=new)
    assert "списка" in pending_reason(a, working=True)
    assert not memory.example_ready(a)
    doc = Document()
    doc.add_paragraph("1. Установить границы.")
    doc.add_paragraph("2. Организовать проезд.")
    doc.add_paragraph(a["edit_was"])
    plan, _ = docx_writer.plan_corrections(doc, [a], vol_token="2.4")
    assert plan[0]["mode"] == "manual" and not plan[0]["force"]


@pytest.mark.parametrize("forced", [False, True])
@pytest.mark.parametrize("list_case", [False, True])
def test_assignment_does_not_authorize_an_unsafe_replacement(forced, list_case):
    a = row(status="accepted", force_apply={"2.4":forced}, _place_accepted=True)
    if list_case:
        a.update(answer="Перечень мер уточнён.", edit_was="Вторая мера; 3. Третья мера для участка.",
                 edit_shall="1. Первая мера.\n2. Вторая мера.\n3. Третья мера.\n4. Последняя.")
    doc = Document()
    doc.add_paragraph(a["edit_was"])
    plan, _ = docx_writer.plan_corrections(doc, [a], vol_token="2.4")
    assert plan[0]["mode"] == "manual" and not plan[0]["force"]
    assert "списка" in plan[0]["hint"] if list_case else "длина" in plan[0]["hint"]


def test_reopen_only_visible_unchanged_revision_and_keep_history(store):
    rows = [row(status="accepted", force_apply={"*": True}), row(number="2", status="accepted", edit_shall=VALUE)]
    block._save(PROJECT, dict(answers=rows))
    before = store.read_bytes()
    hit, valid = server.api_answers(dict(project=PROJECT), None)["answers"]
    assert hit["change_issues"] and hit["pending_reason"] and not hit["source_issues"]
    assert not valid["change_issues"]
    body = dict(project=PROJECT, status="proposed", numbers=["1"], reopen_changes=True,
                revisions={"1":hit["revision"]})
    for changes in (dict(revisions={"1":"old"}), dict(reopen_sources=True), dict(status="accepted"),
                    dict(numbers=["1","2"], revisions={"1":hit["revision"], "2":valid["revision"]})):
        with pytest.raises(ValueError):
            server.api_decide({}, dict(body, **changes))
        assert store.read_bytes() == before
    assert server.api_decide({}, body)["count"] == 1
    updated, second = block.load_answers(PROJECT)["answers"]
    assert second == rows[1] and updated["status"] == "draft" and not updated.get("force_apply")
    assert all(updated[k] == rows[0][k] for k in ("answer", "edit_was", "edit_shall", "sources"))
    event = updated["reopen_history"][-1]
    assert event["review"] == "changes" and event["approvals"]["force_apply"] == {"*":True}
    with pytest.raises(ValueError):
        server.api_decide({}, body)


@pytest.mark.parametrize("prefix", [True, False])
def test_accept_and_bulk_and_force_cannot_bypass(store, prefix):
    a = row(answer=(PREFIX if prefix else "") + CLAIM)
    block._save(PROJECT, dict(answers=[a]))
    before = store.read_bytes()
    body = dict(project=PROJECT, status="accepted", numbers=["1"], confirm_flags=True)
    with pytest.raises(ValueError):
        server.api_decide({}, body)
    assert server.api_decide({}, dict(body, bulk=True))["kept"] == ["1"]
    with pytest.raises(ValueError):
        block.set_decision(PROJECT, "1", status="accepted")
    assert before == store.read_bytes()


@pytest.mark.parametrize("shall", [VALUE, OTHER])
def test_working_mark_is_not_consent_or_a_public_override(store, shall):
    a = row(status="accepted", answer=PREFIX + CLAIM, edit_shall=shall,
            answer_overclaims=True, overclaim_reason="проверить реквизиты")
    block._save(PROJECT, dict(answers=[a]))
    before = store.read_bytes()
    assert pending_reason(a)
    assert bool(pending_reason(a, working=True)) == (shall == OTHER)
    with pytest.raises(ValueError, match="До согласования"):
        server.api_corr_force({}, dict(project=PROJECT, number="1", volume="2.4", on=True))
    assert before == store.read_bytes()
    assert not memory.example_ready(a)


def test_memory_revalidates_saved_example(store):
    a = row(status="accepted", edit_shall=VALUE)
    item = memory._from_answer(a)
    assert memory._active(item)
    assert not memory._active(dict(item, answer="Исправленный ответ."))
    assert not memory._active(dict(item, edit_shall=OTHER))
    assert not memory._active(memory._from_answer(row(status="accepted")))
    assert not memory._active(dict(item, retracted=True))


def test_filter_changes_and_accepted_subset(tmp_path):
    run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]
    got = run(tmp_path, r"""
      const a={number:"11",status:"accepted",change_issues:["длина ПК 2","границы списка"]};
      P="Проверка";window._ansFor=P;window._ansSel=-1;window._ansBase=null;
      window._ans=[a,{number:"12",status:"accepted"},{...a,status:"rejected",number:"13"},
                   {...a,status:"draft",number:"14"}];
      _el("ansFilter").value="changes";_el("ansQuery").value="границы";
      filterAnswers();
      out.visible=window._ans.map((a,i)=>!_el("ansRow"+i).hidden);
      out.reopen=sourceReopenRows().map(a=>a.number);
      _el("ansQuery").value="14";filterAnswers();out.hidden=_el("sourceReopen").hidden;
    """)
    assert got["visible"] == [True, False, False, True]
    assert got["reopen"] == ["11"] and got["hidden"]


@pytest.mark.parametrize("phrase", [
    "В томе 2.4 уточнена протяжённость трассы. ПК 2 — 4,75 км.",
    "В томе 2.4 уточнена протяжённость трассы ПК 2.\nДлина трассы 4,75 км.",
    "В томе 2.4 уточнена протяжённость трассы ПК 2. Её длина 4,75 км.",
    "В томе 2.4 уточнена протяжённость трассы. Её длина 4,75 км.",
    "В томе 2.4 уточнена протяжённость трассы ПК 2. Её длина 4,75 км (по ПД_том 7.3.2.pdf, стр. 14).",
    "В томе 2.4 уточнена протяжённость трассы 4,75 км.",
    "Протяжённость трассы ПК 2 в томе 2.4 уточнена и составляет 4,75 км.",
    "Уточнена протяжённость трассы ПК 2 — 4,75 км в томе 2.4.",
])
@pytest.mark.parametrize("valid", [False, True])
def test_correct_stage_in_assigned_volume(phrase, valid):
    own = VALUE if valid else VALUE.replace("ПК 2", "ПК 3")
    a = row(answer=phrase, remark="Укажите длину второго пускового комплекса.",
            target_volumes=["2.3", "2.4"], edit_shall=VALUE, expert_fields=["answer"],
            volume_edits={"2.4":dict(edit_shall=own)})
    assert bool(not pending_reason(a)) == valid


def test_location_only_and_wrong_target():
    assert pending_reason(row(target_volumes=[], edit_location="том 2.3", edit_shall=VALUE))
    assert not pending_reason(row(target_volumes=[], edit_location="том 2.4", edit_shall=VALUE))
