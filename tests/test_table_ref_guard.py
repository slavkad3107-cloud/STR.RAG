import pytest
from docx import Document
from pmoos.table_refs import unconfirmed_tables
from pmoos.output.answers_table import review_flags
from pmoos.output.docx_writer import plan_corrections


@pytest.mark.parametrize("word",["Таблица 1", "в таблице 1", "табл. №1", "таблицы 1"])
def test_claimed_table_not_ordinal(word):
    a = {"answer": "См. " + word, "retrieved_sources": [
        {"loc":"абз. 55 (таблица 1)","snippet":"Таблица 4.1. Источник № 6001, 25 м"}]}
    assert unconfirmed_tables(a)==["таблица 1"]
    assert any("таблица 1" in s for s in review_flags(a))
    a["answer"]="В таблице 4.1 указано 25 м"
    assert not unconfirmed_tables(a)


def test_internal_hint_not_a_document():
    a = {"answer":"Согласно Листу исходных данных", "retrieved_sources":[]}
    assert unconfirmed_tables(a)==["служебный лист исходных данных"]


def test_do_not_insert_unsupported_reference():
    doc=Document()
    old="Высота дымовой трубы источника № 6001 принимается по данным заказчика."
    doc.add_paragraph(old)
    a={"number":"1","status":"accepted","edit_was":old,
       "edit_shall":"Высота дымовой трубы источника № 6001 составляет 25 м по таблице 1.",
       "retrieved_sources":[{"snippet":"Таблица 4.1. Высота 25 м."}]}
    plan,_=plan_corrections(doc,[a])
    assert plan[0]["mode"]=="manual"
    assert "таблица 1" in plan[0]["hint"]

    doc.add_paragraph("Таблица 1. Источники выбросов")
    plan,_=plan_corrections(doc,[a])
    assert "не подтверждены таблица 1" not in plan[0].get("hint", "")
