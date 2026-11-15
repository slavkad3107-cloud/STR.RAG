# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-03: ссылка на ДРУГОЙ том ООС в тексте ответа, «стало», задании расчётчику.

На Опочке: №56 (замечание к тому 6.3) — в ответе, «стало» и задании расчётчику «…(С.-Петербург, НИИ Атмосфера, 2012 г.,
Том 6.2, приложение 4.2)»; №11 (том 6.1) — «Том 6.2, приложение 4.2»; №36 (том 6.2) — «Том 6.1, Приложение 4.3».
Пометок не было (том сверялся только в поле «где править»).
Доработка по проверке (R-A-07): «другой том ООС» — том ДРУГОГО пускового комплекса; ПК томов — по титулам Опочки
(фикстура opochka_title_pks); ПК не известен — мягкая пометка (тесты — в test_v062_a_r_review.py)."""
import pytest

pytestmark = pytest.mark.usefixtures("opochka_title_pks")

LONG ="Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
OOS = {"6.1", "6.2", "6.3"}
REF = ("Высоты источников выбросов приняты в соответствии с разделом 2.2.2 «Методического пособия» "
       "(С.-Петербург, НИИ Атмосфера, 2012 г., Том 6.2, приложение 4.2).")


def _a56(**kw):
    a = {"number": "56", "status": "accepted", "target_volumes": ["6.3"],
         "remark": "В расчете рассеивания высоту источников принять по пособию. Том 6.3, приложение 4.2.",
         "answer": "Высоты источников уточнены. " + REF, "edit_shall": REF, "calc_task": "Пересчитать. " + REF,
         "edit_location": "Том 6.3, Приложение 4.2"}
    a.update(kw)
    return a


def test_a03_refs_found_only_for_other_oos_volumes():
    from pmoos.pipeline import volumes as V
    assert V.foreign_volume_refs(_a56(), OOS) == ["6.2"]
    # том из самого замечания, том-адресат, смежный том (не ООС) — не чужие
    assert V.foreign_volume_refs(_a56(remark="Принять по тому 6.2. Том 6.3, приложение 4.2."), OOS) == []
    assert V.foreign_volume_refs(_a56(answer="См. том 6.3 и том 5.1.2.", edit_shall="Текст.", calc_task=""), OOS) == []
    # перечень томов: «в томах 6.2 и 6.3» при адресате 6.2 → 6.3
    b = _a56(target_volumes=["6.2"], remark="Том 6.2, приложение 4.3.", edit_shall="Текст.", calc_task="",
             answer="Высота 0,2 м (источники №6001 в томах 6.2 и 6.3).")
    assert V.foreign_volume_refs(b, OOS) == ["6.3"]
    # поля, которые написал эксперт, не проверяются; приставка программы — тоже
    c = _a56(expert_fields=["answer", "edit_shall", "calc_task"])
    assert V.foreign_volume_refs(c, OOS) == []
    # нет томов ООС / нет адресатов — нечего сверять
    assert V.foreign_volume_refs(_a56(), set()) == [] and V.foreign_volume_refs(_a56(target_volumes=[]), OOS) == []


def test_a03_reverify_sets_and_clears_field():
    from pmoos.pipeline import volumes as V
    a = _a56()
    texts = {"6.1": LONG, "6.2": LONG, "6.3": LONG}
    V._reflag("НЕТ-ПРОЕКТА", [a], texts)
    assert a["foreign_volume_refs"] == ["6.2"]
    a["edit_shall"] = a["answer"] = a["calc_task"] = "Высоты источников приняты по пособию."
    V._reflag("НЕТ-ПРОЕКТА", [a], texts)
    assert "foreign_volume_refs" not in a


def test_a03_mark_and_status():
    from pmoos.output import answers_table as AT
    a = _a56(foreign_volume_refs=["6.2"])
    t = AT.mark_text(REF, a)
    assert f"Том 6.2 {AT.MARK_FVOL}, приложение 4.2" in t
    assert AT.mark_text(t, a).count(AT.MARK_FVOL) == 1                 # повторно не ставится
    assert AT.mark_text("в томах 6.2 и 6.3", dict(a, foreign_volume_refs=["6.3"])) == \
        f"в томах 6.2 и 6.3 {AT.MARK_FVOL}"
    assert "ссылка на другой том ООС: том 6.2" in AT.review_flags(a)
    assert AT.MARK_FVOL in AT._edit_block(a)
    b = dict(a)
    b.pop("foreign_volume_refs")
    assert AT.mark_text(REF, b) == AT.mark_text(REF, {"number": "56"}) and AT.MARK_FVOL not in AT.mark_text(REF, b)


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def test_a03_plan_manual_unless_expert_marked(monkeypatch):
    """В «стало» ссылка на другой том ООС: обычный путь — вручную с причиной (и пометкой в тексте ручного файла);
    по отметке «Проверено — внести» — вносится, причина — в предупреждении."""
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    was = "Высоты источников выбросов приняты равными двум метрам для всех неорганизованных источников площадки."
    shall = "Высоты источников выбросов приняты по пособию (Том 6.2, приложение 4.2) для всех источников площадки."
    pars = ["3.3. Воздействие на атмосферный воздух"] + [LONG] * 3 + [was] + [LONG] * 3
    base = {"number": "56", "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [],
            "remark": "Высоту источников выбросов принять по пособию. Том 6.3, п.3.3.", "edit_location": "Том 6.3, п. 3.3",
            "target_volumes": ["6.3"], "unsupported_entities_shall": []}
    plan, _ix = DW.plan_corrections(_doc(pars), [dict(base)], "6.3")
    assert plan[0]["mode"] == "replace"                               # без поля — как раньше
    a = dict(base, foreign_volume_refs=["6.2"])
    plan, _ix = DW.plan_corrections(_doc(pars), [a], "6.3")
    e = plan[0]
    assert e["mode"] == "manual" and e["hint"].startswith("в «стало» ссылка на другой том ООС (том 6.2), а правка — в том 6.3")
    assert "Том 6.2 [⚠ другой том ООС], приложение 4.2" in DW._marked(e["shall"], e)   # ручной файл, перечень, PDF
    f = dict(a, force_apply={"6.3": True})
    plan, _ix = DW.plan_corrections(_doc(pars), [f], "6.3")
    e = plan[0]
    assert e["mode"] == "replace" and e.get("forced")
    assert "ссылка на другой том ООС (том 6.2)" in (e.get("forced_warn") or "")
