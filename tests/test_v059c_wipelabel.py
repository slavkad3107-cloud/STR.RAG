# -*- coding: utf-8 -*-
"""v0.59c, Т14в (6.1 №11): подпись затирания в плане корректировки (перечень, PDF, КОРР, ТАБЛИЦА) — та же, что в
поле ответа shall_placeholder_wipes, если оно уточняет значение по странице места правки."""
from pmoos.output import docx_writer as DW


def test_wipe_label_takes_honest_label_from_answer_field():
    honest = "4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)"
    assert DW._wipe_label("4.70", [honest]) == honest
    assert DW._wipe_label("4.70", ["тома 6.1: " + honest]) == honest


def test_wipe_label_keeps_label_without_matching_field():
    assert DW._wipe_label("4.70", None) == "4.70"
    assert DW._wipe_label("4.70", []) == "4.70"
    assert DW._wipe_label("4.70", ["5361"]) == "4.70"
    assert DW._wipe_label("5361", ["5361"]) == "5361"
    # подпись плана «было» → «заглушка»
    honest = "4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)"
    assert DW._wipe_label("«4.70» → «<версия программы>»", [honest]) == honest + " → «<версия программы>»"
    assert DW._wipe_label("«5361» → «<значение>»", ["5361"]) == "«5361» → «<значение>»"
    # «47» не подменяется подписью про «4.70» (сравнение по целому значению в кавычках или началу подписи)
    assert DW._wipe_label("47", ["4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)"]) == "47"


def test_plan_hint_uses_honest_label():
    from docx import Document
    doc = Document()
    doc.add_paragraph("Расчёт выполнен по программе УПРЗА «Эколог» 4.4, реализующей приложения МРР-2017 версия 4.70 "
                      "Copyright © 1990-2019 фирмы «Интеграл».")
    a = {"number": "11", "status": "accepted", "remark": "р",
         "edit_was": "Расчёт выполнен по программе УПРЗА «Эколог» 4.4, реализующей приложения МРР-2017 версия 4.70 "
                     "Copyright © 1990-2019 фирмы «Интеграл».",
         "edit_shall": "Расчёт выполнен по программе УПРЗА «Эколог» 4.4, реализующей приложения МРР-2017 версия "
                       "<версия программы> Copyright © 1990-2019 фирмы «Интеграл».",
         "was_verified": True,
         "shall_placeholder_wipes": ["4.6 (на месте правки, стр. 29; в «было» ИИ — «4.70» со стр. 35)"]}
    plan, _ix = DW.plan_corrections(doc, [a], "6.1")
    rows = [e for e in plan if e.get("number") == "11"]
    assert rows and rows[0]["mode"] == "manual"
    assert "на месте правки, стр. 29" in rows[0]["hint"]
    assert "заглушка вместо значения из тома: «4.70»" not in rows[0]["hint"]
