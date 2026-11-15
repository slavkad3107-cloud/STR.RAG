# -*- coding: utf-8 -*-
"""v0.62, аудит B (выдуманные реквизиты) — B-04, B-05, B-06.

B-06 Список сущностей «стало» (unsupported_entities_shall) пересчитывается и тогда, когда общий список ответа не изменился:
     реквизит, перенесённый из текста ответа в «стало», раньше в список «стало» не попадал и по «Проверено — внести» уходил
     в том (Опочка №11, «№ 65010»); убранный из «стало» — оставался в списке (№52, «ст. 87»).
B-04 Том, названный в самом замечании / «было» / источниках («заменить данными из Раздела 1, Том 1.2 (ИРД)»), — не «ссылка
     на несуществующий том»: раньше стирался заглушкой и блокировал «внести» (Опочка №15, №37, №60).
B-05 Подмена реквизита тома (requisite_swaps, Опочка №46 «от 06.05.2020 № 238 → от 18.02.2022 № 109») видна в ручном файле,
     PDF и перечне (пометка у значения) и не вносится в том ни обычным путём, ни по отметке: новый реквизит → «____ (уточнить)».
Синтетика; настоящие ответы — песочница _проверка_ОПОЧКА/АУДИТ_v062/B_реквизиты."""
from __future__ import annotations

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W = ("Особо охраняемые природные территории федерального, регионального и местного значения в районе размещения "
     "объекта отсутствуют, что подтверждено письмами уполномоченных органов, приведёнными в приложении 6.")
REQ = "№ 12-34/5-р от 14.03.2024"
FAKE = f" Сведения подтверждены согласно письму Комитета по природопользованию Псковской области {REQ}."
VOL = "6.5. Зоны с особым режимом природопользования\n" + W + "\n" + LONG


def _ans(**kw):
    a = {"number": "11", "status": "accepted", "target_volumes": ["6.1"], "remark": "Актуализировать письма об ООПТ. Том 6.1, п. 6.5.",
         "answer": "Сведения уточнены.", "correction": "", "calc_task": "", "edit_location": "Том 6.1, п. 6.5",
         "edit_was": W, "was_verified": True, "edit_shall": W, "sources": [], "retrieved_sources": [], "attachments": []}
    a.update(kw)
    return a


def _doc(pars=None):
    from docx import Document
    d = Document()
    for t in pars or ["1. Общие сведения", LONG, "6.5. Зоны с особым режимом природопользования", W, LONG, "7. Выводы", LONG]:
        d.add_paragraph(t)
    return d


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


# ───────────── B-06 ─────────────
def test_b06_entity_moved_from_answer_into_shall_enters_shall_list():
    from pmoos.pipeline import volumes as V
    a = _ans(answer="Сведения уточнены." + FAKE)
    V._reflag("Тb06", [a], {"6.1": VOL})
    assert a["unsupported_entities"] == [REQ] and a["unsupported_entities_shall"] == []
    a["edit_shall"] = W + FAKE                      # эксперт перенёс фразу из черновика ответа в «стало»
    V._reflag("Тb06", [a], {"6.1": VOL})
    assert a["unsupported_entities"] == [REQ]       # общий набор тот же
    assert a["unsupported_entities_shall"] == [REQ]  # а список «стало» — пересчитан


def test_b06_entity_removed_from_shall_leaves_shall_list():
    from pmoos.pipeline import volumes as V
    a = _ans(answer="Сведения уточнены." + FAKE, edit_shall=W + FAKE)
    V._reflag("Тb06", [a], {"6.1": VOL})
    assert a["unsupported_entities_shall"] == [REQ]
    a["edit_shall"] = W                              # убрано из «стало», осталось в ответе
    V._reflag("Тb06", [a], {"6.1": VOL})
    assert a["unsupported_entities"] == [REQ] and a["unsupported_entities_shall"] == []


def test_b06_force_path_defuses_moved_entity(DW):
    from pmoos.pipeline import volumes as V
    a = _ans(answer="Сведения уточнены." + FAKE)
    V._reflag("Тb06", [a], {"6.1": VOL})
    a["edit_shall"] = W + FAKE
    V._reflag("Тb06", [a], {"6.1": VOL})
    a["force_apply"] = {"6.1": True}
    plan, _ = DW.plan_corrections(_doc(), [a], "6.1")
    e = plan[0]
    assert REQ not in (e.get("shall") or "")
    assert e["mode"] == "manual" and e.get("force_failed") and "«____ (уточнить)»" in e["hint"], e


# ───────────── B-04 ─────────────
def test_b04_volume_named_in_remark_not_flagged(DW):
    shall = "Приведены актуальные сведения из ИРД (том 1.2)."
    basis = "Актуализировать письма (заменить актуальными данными из Раздела 1, Том 1.2 (ИРД)). Том 6.1; п.6.5."
    known = {"6.1", "6.2", "6.3", "3.1.1"}
    assert DW._novel_entities(shall, basis, known_volumes=known) == []
    # не названный нигде том — по-прежнему выдумка
    assert DW._novel_entities(shall, "Актуализировать письма. Том 6.1; п.6.5.", known_volumes=known) == ["том 1.2"]
    assert DW._novel_entities("Исходные данные — в Томе 8, стр. 38.", basis, known_volumes=known) == ["Томе 8"]


def test_b04_reflag_volume_from_remark(DW):
    from pmoos.pipeline import volumes as V
    a = _ans(remark="Актуализировать письма о зонах с особым режимом природопользования (заменить актуальными данными из "
                    "Раздела 1, Том 1.2 (ИРД)). Том 6.1; п.6.5; приложение 6.",
             edit_shall=W + " Приведены актуальные сведения из ИРД (том 1.2).", answer="Сведения из ИРД (Том 1.2) приведены.")
    V._reflag("Тb04", [a], {"6.1": VOL})
    assert not any("1.2" in str(x) for x in (a.get("unsupported_entities") or []) + (a.get("unsupported_entities_shall") or []))


# ───────────── B-05 ─────────────
W46 = ("Методика утверждена приказом Министерства сельского хозяйства РФ от 06.05.2020 № 238 (далее — Методика (2020)). "
       "Расчёт размера вреда выполняется для компонентов, последствия которых невозможно предотвратить.")
S46 = W46.replace("от 06.05.2020 № 238", "от 18.02.2022 № 109").replace("(2020)", "(2022)")
SWAP = "от 06.05.2020 № 238 → от 18.02.2022 № 109"


def _ans46(**kw):
    a = _ans(number="46", target_volumes=["6.2"], edit_location="Том 6.2, п. 6.6", edit_was=W46, edit_shall=S46,
             remark="Откорректировать оценку ущерба водным биоресурсам. Том 6.2, п.6.6.", requisite_swaps=[SWAP],
             unsupported_entities_shall=[])
    a.update(kw)
    return a


def _doc46():
    return _doc(["1. Общие сведения", LONG, "6.6. Оценка ущерба водным биоресурсам", W46, LONG, "7. Выводы", LONG])


def test_b05_swap_marked_in_manual_file_pdf_and_list(DW):
    from pmoos.output.answers_table import mark_text
    ms = DW._mark_src(_ans46(), W46, "6.2")
    t = mark_text(S46, ms)
    assert "от 18.02.2022 № 109 [⚠ реквизит тома заменён — нет в источниках]" in t, t


def test_b05_swap_requisites_helper(DW):
    assert DW.swap_requisites(_ans46(), S46) == ["от 18.02.2022 № 109"]
    assert DW.swap_requisites(_ans46(), "приказом … № 109 от 18.02.2022 г.") == ["№ 109 от 18.02.2022"]
    assert DW.swap_requisites({"number": "1"}, S46) == []                 # старый ответ без поля — как раньше


def test_b05_normal_path_defuses_swapped_requisite(DW):
    # обычный путь — как у остальных неподтверждённых реквизитов (принятое поведение, РЕЗЮМЕ v0.61 п.4): заглушка и статус
    plan, _ = DW.plan_corrections(_doc46(), [_ans46()], "6.2")
    e = plan[0]
    assert "№ 109" not in e["shall"] and "____ (уточнить)" in e["shall"], e["shall"]
    assert e.get("defused") == ["от 18.02.2022 № 109"]


def test_b05_force_refused_and_card_shows_placeholder(DW):
    # как настоящий №46: строка ручная по другой причине («ПРАВКА НЕ ЗАВЕРШЕНА»), эксперт отметил «внести»
    a = _ans46(force_apply={"6.2": True}, answer_overclaims=True)
    assert DW.force_shall_placeholders(a) == {"*": ["____ (уточнить)"], "6.2": ["____ (уточнить)"]}
    plan, _ = DW.plan_corrections(_doc46(), [a], "6.2")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    assert "остались заглушки: «____ (уточнить)»" in e["hint"] and "№ 109" not in e["shall"], e["hint"]
