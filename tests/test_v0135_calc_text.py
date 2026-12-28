"""Задания из полей старых версий. Во всех опытах данные учебные."""
from copy import deepcopy
import json

import pytest
from openpyxl import load_workbook

from pmoos.output import gaps, changes_table, calc_sheet
from pmoos.pipeline import reask
from pmoos.pipeline.calc_text import display


@pytest.fixture
def fields():
    return dict(task="Сверить 'объём' по двум источникам", methodology="Опыт 1-2",
                input_data={"source": {"данные": "Игрек 12,400 м³", "адрес": "Том А, лист 34"},
                            "height_source": {"value": 0, "unit": "м", "reference": "п. 2"},
                            "другая_графа": ["проверить", "не согласовано"]},
                output_data={"required": ["значение", "подтверждение"]},
                note="Конец — путь D:\\2020\\текст.pdf\nНовая строка.")


def test_same_in_all_encodings(fields):
    before = deepcopy(fields)
    text = display(fields)
    for x in (str(fields), json.dumps(fields), json.dumps(fields, ensure_ascii=False), text):
        assert display(x) == text
    assert "Что пересчитать — Сверить 'объём'" in text
    assert "Данные — Игрек 12,400 м³" in text and "Адрес — Том А, лист 34" in text
    assert "Значение — 0" in text and "Единица измерения — м" in text
    assert "другая_графа" in text and "• проверить\n" in text
    assert text.endswith(fields["note"]) and "input_data" not in text
    assert fields == before


@pytest.mark.parametrize("value", [
    "  Сохранить интервал 0,0040 т./сут.\n  ", "Проверка =0.004*168",
    "  Нет расчётных задач.", "Проверить [1,5; 2,0].", "В тексте {'task':'Да'}",
    "{'task': 'Масса'} [⚠ число не подтверждено]", "{'task': 'не полностью'",
    "{'task':'Два', 'task':'Один'}", '{"task":"Да","данные":{"x":1,"x":2}}',
    "{'task': 'Сверить', 'путь': 'D:\\2026\\123\\том.pdf'}",
    "{'task': 'Сверить', 'путь': '.\\077\\Лист.xls'}",
    "{'task': '5\\\n15 м'}", '{"task":"\\u0000"}', '{"task":"\\ud800"}',
    "{'task': 2 * 3}", "{'task':'нет', **добавить}", "{'task': get()}",
    "{'task': 'аб' 'в'}", "{'task': 'да', 'x': None}# комментарий",
    "{'task':'слишком глубоко', 'ключ':"+'['*30+'0'+']'*30+"}",
    "{'task':'длинно', 'поле':'" + "а"*66000 + "'}",
    '{"task":NaN}', '{"task": Infinity}', '{"x":"значение"}', '{}',
    "{'task':'данные','':'пустой ключ'}", "{'task': [3, не число]}",
], ids=lambda v: v[:34])
def test_keep_raw(value):
    assert display(value) == value


@pytest.mark.parametrize("text", [
    '{"task":"Выдать - форму","input_data":[-0,1.2300,1.9e-07,-12.003000]}',
    "{'task':'Выдать - форму','input_data':[-0,1.2300,1.9e-07,-12.003000]}",
])
def test_keep_precision(text):
    got = display(text)
    assert got.startswith("Что пересчитать")
    for item in ("Выдать - форму", "-0", "1.2300", "1.9e-07", "-12.003000"):
        assert item in got


def test_empty_and_unknown_fields():
    text = display(dict(task="Пример", есть=False, проба=None, список=[], текст="", число=0))
    assert all(v in text for v in ("есть — false", "проба — null", "список — []", 'текст — ""', "число — 0"))


@pytest.mark.parametrize("mode", ["dictionary", "string", "json"])
def test_marks_and_decisions(fields, mode):
    task = dict(dictionary=fields, string=str(fields), json=json.dumps(fields, ensure_ascii=False))[mode]
    a = dict(number="7", remark="Задание", calc_task=task, status="edited", answer="Сверить.",
             user_answer="Ручная правка.", edit_shall="По расчёту ____ м³.",
             unsupported_numbers_side={"calc_task": ["12,400 м³"]})
    before = deepcopy(a)
    w = gaps.work_for_answer(a)
    assert "не подтверждено" in w["calc_task"] and "input_data" not in w["calc_task"]
    assert w["action"] and w["check_calculation"] == "task"
    assert reask._summary(a)["work"] == w
    assert not gaps.work_for_answer(dict(a, status="rejected"))["calc_task"]
    assert a == before


@pytest.mark.parametrize("text", [
    "т"*849 + "\r\n2", "строка\r\n"*70, "Данные\t"*135, "   "*480,
    "x"*479+"\r\nконец", "начало\n"+" \r\n"*1000+"конец", "  0,005 т\n"*75,
])
def test_exact_parts(text):
    parts = list(calc_sheet._parts(text))
    assert "".join(parts) == text
    assert all(len(p) <= 481 and len(p.splitlines()) <= 10 for p in parts)
    assert not any(a.endswith("\r") and b.startswith("\n") for a, b in zip(parts, parts[1:]))


@pytest.mark.parametrize("kind", ["changes", "issue", "gaps"])
def test_details_and_backlink(tmp_path, fields, kind):
    fields["note"] = "По акту\n" * 18 + "Последняя проверка."
    part = display(fields)
    out = tmp_path / "Пример.xlsx"
    if kind == "gaps":
        a = dict(number="7", remark="Пересчитать", calc_task=fields, status="edited", answer="Сверить.")
        gaps.build_gaps_xlsx("Пример", out_path=out, answers=[a])
        title, at = "Что проверить", "E2"
    else:
        row = dict(number="7", status="edited", flags=[], location="Том А", was="А", shall="Б", reason="Сверить",
                   attachments="", calc_task=part, issue_status="Сверить", plan_before="", plan_after="", sources="")
        changes_table._write_changes_xlsx([row], out, "Проверить дату", issue=kind == "issue")
        title, at = "Таблица изменений", "G3"
    wb = load_workbook(out)
    try:
        main, more = wb[title], wb[calc_sheet.TITLE]
        assert main[at].value == part
        assert main[at].hyperlink.location == f"'{more.title}'!D2"
        rows = list(more.iter_rows(min_row=2))
        assert "".join(r[3].value for r in rows) == part
        assert len(rows) >= 3 and more.freeze_panes == "D2"
        for a, b, _, d in rows:
            assert a.value == "7" and b.value == at and not b.hyperlink.target
            assert b.hyperlink.location == f"'{title}'!{at}"
            assert d.alignment.wrap_text and more.row_dimensions[d.row].height <= 405
    finally:
        wb.close()


def test_beyond_excel_limit_and_formula(tmp_path):
    text = "=0.02*120\n" + "Экземпляр с формулой =2.5*2.\n"*1200 + "Последняя строка"
    row = dict(number="2", status="proposed", flags=[], location="", was="", shall="", reason="",
               attachments="", calc_task=text)
    out = changes_table._write_changes_xlsx([row], tmp_path / "Формула.xlsx", "")
    wb = load_workbook(out)
    try:
        assert calc_sheet.TITLE in wb.active["G2"].value and wb.active["G2"].quotePrefix
        more = wb[calc_sheet.TITLE]
        assert more["D2"].quotePrefix
        assert "".join(c.value for c in more["D"][1:]) == text
        assert not any(c.data_type == "f" for s in wb for row in s for c in row)
    finally:
        wb.close()


@pytest.mark.parametrize("path", [r"C:\new\test.pdf", r"d:\temp\txt.doc", r"D:\2026\123\том.pdf"])
def test_ambiguous_path(path):
    raw = "{'task':'Проверить','address':'"+path+"'}"
    assert display(raw) == raw
    assert path in display(str({"task": "Проверить", "address": path}))


@pytest.mark.parametrize("stored", [True, False])
@pytest.mark.parametrize("kind", ["object", "repr", "json", "escaped"])
def test_requisite_from_task_is_not_expert_input(monkeypatch, kind, stored):
    from docx import Document
    from pmoos.output import docx_writer as dw
    monkeypatch.setattr(dw, "_PLAN_PROJECT", {"name": ""})
    req, org = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
    was = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
    filler = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
    now = f"Отходы IV класса опасности передаются {org} по договору {req} на оказание услуг по обращению с отходами."
    doc = Document()
    for t in ("1. Общие сведения", filler, "5.3. Обращение с отходами", filler, was, filler):
        doc.add_paragraph(t)
    task = dict(task="Сверить", input_data=dict(source=f"Проверить адрес {org} по договору {req}."))
    raw = {"object": task, "repr": str(task), "json": json.dumps(task, ensure_ascii=False),
           "escaped": json.dumps(task)}[kind]
    a = dict(number="7", status="edited", expert_fields=["edit_shall"], ai_shall={"edit_shall": was},
             unsupported_entities_shall=[req, org], force_apply={"6.1": True}, target_volumes=["6.1"],
             remark="Указать организацию и договор на передачу отходов.", edit_location="Том 6.1, п. 5.3",
             edit_was=was, edit_shall=now, was_verified=True, sources=[], attachments=[], answer="См. п. 5.3.")
    if stored:
        a.update(ai_text={"calc_task": raw}, calc_task="Пересчитать массу.")
    else:
        a.update(calc_task=raw)
    assert {c["ent"]: c["state"] for c in dw.requisite_checks(a)} == {req: "ai", org: "ai"}
    item = dw.plan_corrections(doc, [a], "6.1")[0][0]
    assert item["mode"] == "manual" and item.get("force_failed") and org not in item["shall"]


@pytest.mark.parametrize("kind", ["object", "json", "escaped"])
def test_checks_on_decoded_text(monkeypatch, kind):
    from pmoos.pipeline import volumes
    from pmoos.output import answers_table
    monkeypatch.setattr(volumes, "pk_of", lambda tok, project: {"6.1": "1", "6.3": "3"}[tok])
    task = dict(task="Пересчитать", input_data=dict(source="Том 6.3, стр. 77. Исходная масса 0,87 т."))
    raw = {"object": task, "json": json.dumps(task, ensure_ascii=False), "escaped": json.dumps(task)}[kind]
    a = dict(number="8", remark="Проверить массу", status="draft", answer="Сверить.",
             calc_task=raw, target_volumes=["6.1"], sources=[], attachments=[])
    assert volumes.foreign_volume_refs(a, ["6.1", "6.3"]) == ["6.3"]
    assert "0,87 т" in answers_table._answer_texts(a)
    volumes._reflag("Проверка задания", [a], {"6.1": "Исходных данных нет.", "6.3": "Проверка."})
    assert "0,87 т" in a["unsupported_numbers_side"]["calc_task"]
    assert not any(n in a["unsupported_numbers_side"]["calc_task"] for n in ("0435", "0440"))
    assert not {volumes.CHECK_NUMBERS, volumes.CHECK_ENTITIES}.intersection(volumes.checks_failed(a))
    assert a["calc_task"] == raw


@pytest.mark.parametrize("sep", [" ", "\u00a0", "\u202f", "\u2009"])
@pytest.mark.parametrize("label", ["value", "source", "note"])
def test_grouped_amount_is_not_split(sep, label):
    from pmoos.pipeline import volumes
    from pmoos.output.answers_table import mark_text
    amount = f"1{sep}200,50 м³"
    text = display({"task": "Сверить", "input_data": {label: amount}})
    assert not volumes.unsupported_numbers(text, "Графа 5 — " + amount)
    bad = volumes.unsupported_numbers(text, "Графа 5 — 1 м³")
    assert len(bad) == 1 and "200,50" in bad[0]
    marked = mark_text(text, {"unsupported_numbers_side": {"calc_task": bad}})
    assert "1 [⚠" not in marked and "не подтверждено" in marked
    assert volumes.unsupported_numbers("Служащих — 1", f"Служащих — 1{sep}200 чел.")
    assert not volumes.unsupported_numbers("Служащих — 1", "Служащих — 1")


def test_heading_and_source_are_read_together():
    body = {"task": "Сверить." * 45, "source_data": {
        "продолжительность_периода": {"данные": "Месяц " * 22, "адрес": "Лист 12"}},
        "result_format": "Указать срок."}
    chunks = list(calc_sheet._parts(display(body)))
    assert len(chunks) == 2 and chunks[1].startswith("Данные и источники\n  Продолжительность периода")
    assert "Адрес — Лист 12" in chunks[1] and "".join(chunks) == display(body)
