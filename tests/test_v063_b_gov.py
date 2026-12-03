# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — п. 4 волны: «Постановление Правительства от 13.09.2016 № 913» без «РФ» — акт
Правительства РФ, если дата та же, что у записи справочника; с названием региона, без даты или с другой датой — нет."""
from __future__ import annotations

import pytest


@pytest.fixture
def REG(monkeypatch):
    from pmoos.normatives import engine
    items = [
        {"id": "ПП РФ № 913", "date": "13.09.2016", "status": "replaced", "replaced_by": "Распоряжение № 2409-р", "title": "x"},
        {"id": "ПП РФ № 274", "date": "01.03.2022", "status": "cancelled", "replaced_by": "ставки на текущий год", "title": "x"},
        {"id": "Приказ Минприроды России № 913", "date": "13.09.2016", "status": "cancelled", "replaced_by": "x", "title": "x"},
    ]
    reg = {engine._key(it["id"]): it for it in items}
    monkeypatch.setattr(engine, "_registry", lambda: reg)
    monkeypatch.setattr(engine, "_canon_index", lambda: {engine._canon(it["id"]): it for it in items})
    return reg


@pytest.mark.parametrize("text", [
    "Плата — по постановлению Правительства от 13.09.2016 № 913.",
    "Плата — по постановлению Правительства от 13 сентября 2016 г. № 913.",
    "Плата — по постановлению Правительства № 913 от 13.09.2016.",
    "Коэффициент — по постановлению Правительства от 01.03.2022 № 274.",
])
def test_p4_bare_government_with_registry_date_marked(REG, text):
    from pmoos.output.docx_writer import stale_normatives
    from pmoos.output.answers_table import mark_text
    notes = [n for _r, n in stale_normatives(text)]
    assert len(notes) == 1 and notes[0].startswith("ПП РФ № "), (text, notes)
    assert mark_text(text, {"number": "1", "status": "accepted"}).count("[⚠ по справочнику программы") == 1


@pytest.mark.parametrize("text", [
    "Плата — по постановлению Правительства от 01.02.2020 № 913.",                      # дата не та
    "Плата — по постановлению Правительства № 913.",                                    # даты нет
    "Плата — по постановлению Правительства Санкт-Петербурга от 13.09.2016 № 913.",     # регион назван
    "Плата — по постановлению Правительства Москвы № 913 от 13.09.2016.",
    "Плата — по постановлению Правительства Псковской области от 13.09.2016 № 913.",
    "Порядок — по постановлению Администрации района от 13.09.2016 № 913.",
])
def test_p4_bare_government_other_cases_not_marked(REG, text):
    from pmoos.output.docx_writer import stale_normatives
    assert stale_normatives(text) == [], text
