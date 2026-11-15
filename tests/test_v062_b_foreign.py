# -*- coding: utf-8 -*-
"""v0.62, аудит B — B-12: посторонние письменности в тексте ИИ (Опочка №63, «Задание расчётчику»: «СНиП 2.04.01-85*
«بناء и реконструкция автомобильных дорог»») проходили в ручной файл, ТАБЛИЦУ изменений и финал-проверку без пометки; в
том такой текст мог уйти. Теперь: пометка «[⚠ посторонние символы — проверить]» у такого текста во всех сдаточных,
строка «⚠ В ТЕКСТЕ ПОСТОРОННИЕ СИМВОЛЫ …» в колонке ответа, причина «правка не завершена», если они в «стало», и в том —
ни обычным путём, ни по «Проверено — внести»."""
from __future__ import annotations

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = ("Расчёт образования отходов выполнен по ведомостям объёмов работ раздела проекта организации строительства "
     "с учётом норм потерь материалов при производстве строительно-монтажных работ.")
S = W.replace("с учётом норм", "согласно «بناء и реконструкция автомобильных дорог» с учётом норм")


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _doc():
    from docx import Document
    d = Document()
    for t in ("1. Общие сведения", LONG, "5.1. Образование отходов", W, LONG):
        d.add_paragraph(t)
    return d


def test_b12_detect_and_mark():
    from pmoos.output.docx_writer import foreign_script
    from pmoos.output.answers_table import mark_text, foreign_notes
    assert foreign_script("СНиП 2.04.01-85* «بناء и реконструкция»") == ["арабское письмо: «بناء»"]
    assert foreign_script("ПДК 0,5 мг/м³; α = 0,2; Δt = 5 °С; Ø 100 мм") == []        # греческие буквы и знаки — не посторонние
    assert foreign_script("Расчёт 中文 выполнен") == ["китайские иероглифы: «中文»"]
    a = {"number": "63", "status": "accepted", "calc_task": "Методика: СНиП 2.04.01-85* «بناء и реконструкция автомобильных дорог»."}
    assert "«بناء [⚠ посторонние символы — проверить] и реконструкция" in mark_text(a["calc_task"], a)
    assert foreign_notes(a) == ["⚠ В ТЕКСТЕ ПОСТОРОННИЕ СИМВОЛЫ (арабское письмо: «بناء») — проверить"]
    assert foreign_notes({"number": "1"}) == []


def test_b12_not_into_volume_normal_and_force(DW):
    a = {"number": "63", "status": "accepted", "edit_was": W, "edit_shall": S, "remark": "Уточнить образование отходов.",
         "edit_location": "Том 6.3, п. 5.1", "target_volumes": ["6.3"], "sources": [], "attachments": [],
         "unsupported_entities_shall": []}
    plan, _ = DW.plan_corrections(_doc(), [dict(a)], "6.3")
    assert plan[0]["mode"] == "manual" and "посторонние символы (арабское письмо: «بناء»)" in plan[0]["hint"], plan[0]
    plan2, _ = DW.plan_corrections(_doc(), [dict(a, force_apply={"6.3": True})], "6.3")
    assert plan2[0]["mode"] == "manual" and plan2[0].get("force_failed") and "посторонние символы" in plan2[0]["hint"]


def test_b12_not_ready_reason():
    from pmoos.pipeline.block1_answers import not_ready_reason
    a = {"number": "63", "edit_was": W, "edit_shall": S, "was_verified": True, "answer": "Уточнено.", "remark": "Уточнить."}
    assert not_ready_reason(a) == "убрать из «стало» посторонние символы (арабское письмо: «بناء») — проверить текст"
