"""Регрессии ведомости, дозагрузки и сравнения версий ответа."""
from copy import deepcopy

import pytest

from pmoos.output import gaps
from pmoos.pipeline import reask, block1_answers as block


def collect(**kw):
    a = dict(number="5.1", remark="Задание", edit_location="Том 8.2, п. 2", status="accepted")
    a.update(kw)
    before = deepcopy(a)
    report = gaps.collect_gaps("Пример", answers=[a])
    assert a == before
    return report


@pytest.mark.parametrize("negative", ["Нет.", "—", " Не требуются. ", "Отсутствуют.", "не выявлено"])
def test_negative_is_not_a_request(negative):
    g = collect(missing_data=negative, answer="Пояснение приведено в приложении.", requires_docs=True)
    assert not g["rows"] and not g["tasks"]


@pytest.mark.parametrize("text", [
    "Требуется ведомость.", "Нужно предоставить протокол испытаний.",
    "Для расчёта требуется график. Вопрос открыт.", "Просим предоставить схему по п. 3.2.",
    "Внесены изменения. Требуются сведения из п. 1.2 по объекту.",
])
def test_request_in_final_text(text):
    g = collect(user_answer=text, missing_data="Нет.", answer="Сведения приведены.")
    assert len(g["rows"]) == len(g["tasks"]) == 1
    assert g["rows"][0]["need"] in text and g["rows"][0]["need"] in g["tasks"][0]["action"]
    assert g["rows"][0]["need"].endswith(text[-8:])
    assert not collect(answer=text, user_answer="Сведения приведены.")["rows"]


@pytest.mark.parametrize("text", [
    "Не требуется предоставить данные о работах.",
    "Для расчёта требуется график. Утверждённый график приведён в приложении.",
    "Для расчёта требуется протокол. Протокол приложен.",
])
def test_no_spurious_request(text):
    g = collect(answer=text)
    assert not g["rows"] and not g["tasks"]


@pytest.mark.parametrize("ct", [
    "Нет расчётных задач; требуется лишь уточнение исходных данных о количестве и марке изделий в таблице 2.8.",
    "Нет расчётных задач; уточнить данные", "Перерасчёт не требуется.", "Не нужен", "Нет.", "—",
    "Без расчёта — уточнить формулировку", "Не требуется расчёт.",
    "Нет расчётных задач по данному замечанию.", "Пересчёт не требуется", "Расчёта не требуется.",
    "Новый расчёт не требуется.", "Расчёт не требуется по данному замечанию.",
    "Расчётных задач нет. Откорректировать ссылку.", "Перерасчёт не требуется. Уточнить ссылку.",
    "Нет расчётных задач; требуется лишь уточнение исходных данных расчётной модели.",
])
def test_no_calculation(ct):
    assert not block.calc_task_real(ct)
    assert not collect(calc_task=ct)["tasks"]


@pytest.mark.parametrize("ct", [
    "Нет расчётных данных, выполнить расчёт повторно", "Без расчёта подтвердить вывод нельзя",
    "Расчёт не требуется по шуму. Пересчитать плату.",
    "Нет расчётных задач; уточнить исходные данные и выполнить расчёт.",
    "Нет расчётных задач; уточнить данные и произвести пересчёт",
    "Нет расчётных задач; требуется уточнить состав машин. Нужен пересчёт выбросов.",
])
def test_denial_with_other_task(ct):
    assert block.calc_task_real(ct)
    g = collect(calc_task=ct, expert_fields=["edit_shall"], force_apply={"8.2": True})
    assert not g["rows"] and g["tasks"][0]["calc_task"] == ct and g["tasks"][0]["action"]


@pytest.mark.parametrize("text", [
    "Требуется перерасчёт платы.", "Требуется выполнить перерасчёт.", "Для ответа необходим расчёт.",
    "Требуется пересчёт выбросов.", "Требуется выполнить расчёт.",
])
def test_calculation_only(text):
    g = collect(answer=text)
    assert not g["rows"] and "расчёт" in g["tasks"][0]["action"]
    assert "расчёт" in gaps.summary_text("Пример", g)


def test_multiple_channels_and_duplicates():
    note = "Письмо по изысканиям"
    g = collect(answer="Просим предоставить схему участка.", missing_data=note,
                attachments=[note, note+". ", "График"], calc_task="Пересчитать плату.")
    assert [r["need"] for r in g["rows"]] == [note, "Просим предоставить схему участка.", "График"]
    task, = g["tasks"]
    assert note in task["action"] and "схему" in task["action"]
    assert task["number"] == "5.1" and "Пересчитать" in task["calc_task"]
    assert "Задания расчётчику" in gaps.summary_text("Пример", g)


def test_do_not_issue_a_template_or_rejected_task():
    ct = block.CALC_TASK_TEMPLATE+"Приложить документ."
    g = collect(calc_task=ct, missing_data="Протокол измерений.")
    todo, = g["tasks"]
    assert not todo["calc_task"] and todo["check_calculation"] == "template"
    assert "Уточнить необходимость" in todo["action"] and "шаблон" in todo["note"]
    assert not collect(status="rejected", answer="Требуется расчёт.", calc_task="Пересчитать.")["tasks"]


def test_requisites_marked_even_when_request_comes_from_answer():
    rec = "№ 4321/45 от 11.02.2021"
    a = dict(status="accepted", answer=f"Просим предоставить данные из протокола {rec}.",
             calc_task="Пересчитать расход 26 л/с.", unsupported_entities=[rec],
             unsupported_numbers_side={"calc_task": ["26 л/с"]})
    g = collect(**a)
    task, = g["tasks"]
    for s in (task["action"], g["rows"][0]["need"], task["request"]):
        assert "____ (уточнить)" in s and "4321/45" not in s and "No " not in s
    assert "не подтверждено" in task["calc_task"]
    assert reask._summary(a)["work"]["calc_task"] == task["calc_task"]
    assert reask._summary(dict(a, calc_task=""))["work"]["calc_task"] == ""


def test_workbook(tmp_path):
    from openpyxl import load_workbook
    a = dict(number="7", status="edited", answer="Данные приведены.",
             calc_task="=Сверить результат.", edit_location="Раздел OOS")
    b = dict(number="8", status="accepted", answer="Требуется справка.", calc_task="Нет.")
    path = gaps.build_gaps_xlsx("Пример", out_path=tmp_path/"Проверка.xlsx", answers=[a, b])
    wb = load_workbook(path)
    try:
        assert wb.sheetnames == ["Недостающие данные", "Сводка", "Что проверить"]
        assert wb.worksheets[0].max_row == 2 and wb.worksheets[0]["A2"].value == "8"
        s = wb["Что проверить"]
        assert s.auto_filter.ref == "A1:G3" and s.freeze_panes == "B2"
        assert s["E2"].value == a["calc_task"] and s["E2"].data_type == "s" and s["E2"].quotePrefix
        assert s["A3"].value == "8" and s["E3"].value in (None, "")
        assert "Сверить результат" in s["D2"].value and s["F2"].value.startswith("правка")
    finally:
        wb.close()


@pytest.mark.parametrize("text", [
    "Требуется перерасчёт, для расчёта необходима ведомость периодов работы техники.",
    "Требуется расчётная схема дороги.", "Нужны расчётные данные из ПОС.",
    "Просим представить протокол испытаний.", "Необходимо представить ведомость объёмов работ.",
    "Для расчёта требуется письмо № 45. Письмо получено за № 46.",
    "Для расчёта требуется график. График представлен не в полном объёме.",
    "Для расчёта требуется письмо. Письмо получено не было.",
    "Для расчёта требуется протокол измерений воздуха. Протокол приложен по воде.",
])
def test_unresolved_request(text):
    g = collect(answer=text)
    assert g["rows"] and g["tasks"] and g["tasks"][0]["request"]


def test_repeated_redacted_labels_still_represent_two_different_documents():
    files = ["Справка № 781", "Справка № 782"]
    g = collect(attachments=files+[files[0]], unsupported_entities_att=["№ 781", "№ 782"])
    assert len(g["rows"]) == 2
    assert all("уточнить" in r["need"] for r in g["rows"])
