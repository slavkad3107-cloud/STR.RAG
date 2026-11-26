# -*- coding: utf-8 -*-
"""v0.63, ветка v063-B (реквизиты) — п. 2 и п. 5 волны: заглушка «____ (уточнить)» и правка тома.

п. 2. Обычный путь: правка, в которой неподтверждённый реквизит заменён на «____ (уточнить)», в том автоматически не
      вносится — вручную с причиной (раньше — «⚠ заменено, реквизиты заменены заглушками»); по отметке «Проверено — внести»
      — отказ с той же причиной, без повтора.
п. 5. Причина «в «стало» остались заглушки: …»: прямо сказано, какую заглушку поставила программа."""
from __future__ import annotations

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
REQ, ORG = "№ 77-О от 01.02.2025", "ООО «ЭкоТранс-Сервис»"
S = f"Отходы передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _doc():
    from docx import Document
    d = Document()
    for t in ("1. Общие сведения", LONG, "5.3. Обращение с отходами", LONG, W, LONG):
        d.add_paragraph(t)
    return d


def _ans(shall=S, **kw):
    a = {"number": "1", "status": "accepted", "remark": "Указать организацию и договор на передачу отходов.",
         "edit_location": "Том 6.1, п. 5.3", "edit_was": W, "edit_shall": shall, "target_volumes": ["6.1"], "sources": [],
         "attachments": [], "was_verified": True, "answer": "Организация и договор указаны."}
    a.update(kw)
    return a


# ───────────── п. 2 ─────────────
def test_p2_placeholder_edit_goes_manual_not_into_volume(DW):
    """Сторож заменил реквизит и организацию заглушкой — правка не вносится: вручную, причина называет заглушку и реквизиты."""
    for a in (_ans(unsupported_entities_shall=[REQ, ORG]),           # список перепроверки
              _ans(unsupported_requisites=[ORG, REQ]),               # пометки первичного детектора
              _ans()):                                               # ответ без списков — сторож плана
        plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
        e = plan[0]
        assert e["mode"] == "manual" and e["idx"] == -1 and not e.get("force_failed"), e
        assert e["hint"].startswith("в «стало» остались заглушки: «____ (уточнить)» (её программа поставила вместо "
                                    "неподтверждённых реквизитов: "), e["hint"]
        # проверка v0.63 (R63-05): совет говорит, что делать (вписать тот же реквизит снова бесполезно)
        assert REQ in e["hint"] and ORG in e["hint"] and DW.B_DEFUSED_ADVICE in e["hint"], e["hint"]
        assert "впишите значение" not in e["hint"]
        assert "____ (уточнить)" in e["shall"] and "ЭкоТранс" not in e["shall"]      # в ручном файле — «стало» с заглушкой


def test_p2_confirmed_requisite_still_applied(DW):
    """Контроль: тот же текст без неподтверждённых реквизитов (реквизит назван в замечании) вносится, как раньше."""
    a = _ans(remark=f"Указать организацию и договор: {ORG}, договор {REQ}.", unsupported_entities_shall=[])
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    assert plan[0]["mode"] == "replace" and not plan[0].get("defused"), plan[0]


def test_p2_force_refused_same_reason_once(DW):
    """По отметке «Проверено — внести» — отказ; причина о заглушках — один раз (строка обычного пути её не повторяет)."""
    a = _ans(unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced"), e
    assert e["hint"].startswith("отмечено «внести», но в «стало» остались заглушки: «____ (уточнить)» (её программа поставила "
                                "вместо неподтверждённых реквизитов: "), e["hint"]
    assert e["hint"].count("остались заглушки") == 1 and DW.B_DEFUSED_ADVICE_FORCE in e["hint"], e["hint"]


def test_p2_report_status_manual(tmp_path, monkeypatch):
    """Сквозной: запись тома — «вручную», текст тома не тронут, в ручном разделе — «стало» с заглушками."""
    import json
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.output import docx_writer as DW
    src = tmp_path / "Том 6.1.docx"
    _doc().save(str(src))
    project_paths("В63")["answers"].write_text(json.dumps({"answers": [_ans()]}, ensure_ascii=False), encoding="utf-8")
    outs, failed = DW.write_corrected_volumes("В63", [str(src)])
    from docx import Document
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    head = body.split("ТРЕБУЮЩИЕ РУЧНОГО РАЗМЕЩЕНИЯ")[0]
    assert W in head and "____ (уточнить)" not in head and "ЭкоТранс" not in head
    row = DW.last_report("В63")["volumes"][0]["rows"][0]
    assert row["status"] == "вручную" and "остались заглушки: «____ (уточнить)»" in row["note"], row
    assert DW.last_report("В63")["stats"]["replace"] == 0


# ───────────── п. 5 ─────────────
def test_p5_reason_names_program_placeholder():
    from pmoos.output.docx_writer import defused_reason
    assert defused_reason(["<5920 м>"], []) == "«<5920 м>»"
    assert defused_reason(["____ (уточнить)"], ["№ 4521 от 01.02.2023"]) == \
        "«____ (уточнить)» (её программа поставила вместо неподтверждённых реквизитов: № 4521 от 01.02.2023)"
    assert defused_reason(["<5920 м>", "____ (уточнить)"], ["№ 4521 от 01.02.2023", "ООО «Х»"]) == \
        "«<5920 м>», «____ (уточнить)» (из них «____ (уточнить)» программа поставила вместо неподтверждённых реквизитов: " \
        "№ 4521 от 01.02.2023; ООО «Х»)"


def test_p5_mixed_placeholders_in_force_refusal(DW):
    """Заглушка ИИ «<…>» и заглушка программы в одном «стало»: причина не приписывает «<…>» неподтверждённым реквизитам."""
    shall = S.replace("на оказание услуг", "сроком на <срок> на оказание услуг")
    a = _ans(shall, unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True}, answer_overclaims=True)
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    h = plan[0]["hint"]
    assert plan[0].get("force_failed") and "«<срок>»" in h and \
        "(из них «____ (уточнить)» программа поставила вместо неподтверждённых реквизитов: " in h, h
    assert "(вместо неподтверждённых реквизитов" not in h
