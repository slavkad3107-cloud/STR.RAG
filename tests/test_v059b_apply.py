# -*- coding: utf-8 -*-
"""v0.59b, метка apply — доработки по приёмке Т14а («Проверено — внести» и подставленные значения).

п.1 force-путь не вносит «стало» с заглушками «<…>», «____ (уточнить)», «[Название …]» — вручную с причиной «отмечено
    «внести», но в «стало» остались заглушки: «<5920 м>» — впишите значение и отметьте снова»; в карточке/предпросмотре —
    предупреждение у галочки (shallPlaceholders / placeholderWarn);
п.2 №12: число, подставленное программой из источника, не помечается «[⚠ число не подтверждено]» (filled_numbers);
    №23: затирание «значение → заглушка» не считается, если значение стоит в текущем «стало» (_wipes_not_filled);
п.3 один формат пометки: «[◈ подставлено из «было»: том 6.1, стр. 101 — проверить]» / «… из источника ответа: ПОС1_том
    5.1.3, стр. 100 — проверить]» (answers_table.fill_source_text) — docx_writer, answers_table, changes_table, PDF, карточка;
п.4 пропуски после подстановки (№11/№36): причина «менять нечего: после подстановки … правка ИИ пустая …» в перечне и
    ТАБЛИЦЕ, выноска «⚠ ПРАВКА НЕ СОСТАВЛЕНА» в PDF; обычные пропуски — как были;
п.5 отметка force_apply пересчитывает флаги ответа (server._recheck_answer_flags → volumes._reflag), ready_state не держит
    устаревшую причину «проверить значения, подставленные программой»;
п.6 перечень старше ответов — статусы «в томе» с пометкой «по записи томов от …», не пустота (volume_statuses_meta).
Ревью v0.59b (две независимые проверки): F12 — затирание «значение → _____» гасится только у значений, возвращённых
    программой, и когда ни одно вхождение не затёрто (повтор даты/номера в абзаце шёл заменой с пустыми полями); F21 —
    изменённые после записи ответы по отпечатку в строке перечня (answer_key), не только по decisions.jsonl; F23 — мусор
    в журнале не роняет статусы; F1 — заглушки для карточки как при записи (force_shall_placeholders, с «____ (уточнить)»);
    F2 — обычный пропуск в ТАБЛИЦЕ как был; F13 — один вид источника «(из «было»: том 6.1, стр. 101)»; F14 — одна
    перепроверка флагов на запрос api_answer_edit.
Синтетика; реальные ответы прогона 7 — в песочнице _проверка_ОПОЧКА/v059b_apply."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "app" / "gui" / "index.html"
LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W16 = ("Количество отходов черных металлов рассчитано на основании ведомостей объемов работ, удельным нормам потерь, "
       "а также согласно справочным данным.")
S16 = W16.replace("ведомостей", "проектных").replace("удельным нормам", "удельных норм")
H51 = "5.1. Виды и количество отходов в период реконструкции"
FILLED_SRC = [{"placeholder": "<значение по ПОС>", "value": "206", "source": "ПОС1_том 5.1.3", "page": 100,
               "how": "из источника ответа"}]
FILLED_WAS = [{"placeholder": "<дата>", "value": "28.02.2019", "source": "том 6.1", "page": 101, "how": "из «было»"}]


def _doc(pars):
    from docx import Document
    d = Document()
    for t in pars:
        d.add_paragraph(t)
    return d


def _doc16():
    return _doc(["1. Общие сведения", LONG, LONG, H51, LONG, W16, LONG, LONG, "5.2. Накопление отходов", LONG, LONG])


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [], "remark": "х",
         "edit_location": "Том 6.1, п. 5.1", "unsupported_entities_shall": [], "target_volumes": ["6.1"]}
    a.update(kw)
    return a


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


# ───────────── п.1: force-путь и заглушки ─────────────
def test_p1_shall_placeholders_recognizer(DW):
    f = DW.shall_placeholders
    assert f("протяженность – <5920 м>, ширина 1,5 м") == ["<5920 м>"]
    assert f("(Раздел 1, ____ (уточнить) (ИРД)") == ["____ (уточнить)"]
    assert f("приказ № _____ от _____ г.") == ["_____"]
    assert f("см. [Название документа] и [реквизиты уточнить]") == ["[Название документа]", "[реквизиты уточнить]"]
    assert f("согласно письму (уточнить) администрации") == ["(уточнить)"]
    assert f("Обычный текст тома без полей, 5920 м и 28.02.2019 № 206.") == [] and f("") == []


def test_p1_force_with_angle_placeholder_stays_manual(DW):
    # 6.2 №27: отметка стояла, а в «стало» «<5920 м>» — раньше вносилось в тело тома
    shall = S16 + " Протяженность ремонтируемого участка – <5920 м>, ширина обочины – 1,5 м."
    plan, _ = DW.plan_corrections(_doc16(), [_ans("27", W16, shall, force_apply={"6.2": True, "6.1": True})], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    assert e["hint"].startswith("отмечено «внести», но в «стало» остались заглушки: «<5920 м>» — впишите значение и "
                                "отметьте снова"), e["hint"]
    assert "поля для заполнения" in e["hint"]                       # прежняя причина обычного пути — следом
    # без отметки — как было (обычный путь не менялся)
    plan0, _ = DW.plan_corrections(_doc16(), [_ans("27", W16, shall)], "6.1")
    assert plan0[0]["mode"] == "manual" and "поля для заполнения" in plan0[0]["hint"] and not plan0[0].get("force_failed")


def test_p1_force_with_defused_requisite_placeholder_stays_manual(DW):
    # 6.2 №37: «____ (уточнить)» (сторож новизны / ИИ) в «стало» — по отметке тоже не вносится
    shall = S16 + " Основание: Раздел 1, ____ (уточнить) (ИРД)."
    a = _ans("37", W16, shall, answer_overclaims=True, force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed")
    assert "в «стало» остались заглушки: «____ (уточнить)»" in e["hint"], e["hint"]
    # вставка без «было» с заглушкой — тоже вручную
    a2 = _ans("38", "", "В разделе уточнены площадки: № 1 у ПК <пикет>, № 2 у ПК 40+00.", answer_overclaims=True,
              force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc16(), [a2], "6.1")
    assert plan[0]["mode"] == "manual" and "остались заглушки: «<пикет>»" in plan[0]["hint"]
    # без заглушек отметка работает как раньше (регрессия п.2 v0.59)
    plan, _ = DW.plan_corrections(_doc16(), [_ans("16", W16, S16, answer_overclaims=True, force_apply={"6.1": True})], "6.1")
    assert plan[0]["mode"] == "replace" and plan[0]["forced"]


def test_p1_force_placeholder_row_in_report_and_preview(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    shall = S16 + " Протяженность участка – <5920 м>."
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("27", W16, shall, force_apply={"6.1": True})])
    pv = DW.preview_corrections("Т", srcs)["volumes"][0]["changes"][0]
    assert pv["mode"] == "manual" and pv["force_apply"] and pv["force_failed"] and "остались заглушки" in pv["hint"]
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    from docx import Document
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    assert "<5920 м>" not in body and W16 in body                   # тело тома не тронуто
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert row["status"] == "вручную" and "остались заглушки: «<5920 м>»" in row["note"] and row["force_failed"]


# ───────────── п.2: противоречивые пометки ─────────────
def test_p2_filled_number_from_source_not_marked_unconfirmed():
    from pmoos.output.answers_table import MARK_NUM, filled_numbers, mark_text, review_flags
    shall = "Объём ГВС принят равным 0,213467 куб.м/с по данным расчёта."
    a = _ans("12", "", shall, unsupported_numbers=[], unsupported_numbers_side={"calc_task": ["29,3 кВт", "0,213467 м3/с"]},
             calc_task="Уточнить объём ГВС 0,213467 м3/с")
    marked0 = mark_text(shall, a)
    assert MARK_NUM in marked0                                     # без подстановки — метка детектора действует
    a_f = dict(a, filled_values=[{"placeholder": "<уточнённое значение>", "value": "0,213467", "source": "том 6.1",
                                  "page": 184, "how": "из источника ответа"}], edit_shall_ai=shall.replace("0,213467", "<уточнённое значение>"))
    assert filled_numbers(a_f) == {"0.213467"}
    m = mark_text(shall, a_f)
    assert MARK_NUM not in m and "[◈ подставлено из источника ответа: том 6.1, стр. 184 — проверить]" in m
    assert "числа без источника" in review_flags(a) and "числа без источника" not in review_flags(a_f)
    # другое число из того же списка помечается по-прежнему
    assert MARK_NUM in mark_text("Мощность 29,3 кВт.", a_f)


def test_p2_docx_writer_marks_consistent_with_answers(DW):
    from pmoos.output.answers_table import MARK_NUM, mark_text
    shall = W16 + " Объём ГВС принят равным 0,213467 куб.м/с."
    a = _ans("12", W16, shall, unsupported_numbers_side={"calc_task": ["0,213467 м3/с"]},
             filled_values=[{"placeholder": "<x>", "value": "0,213467", "source": "том 6.1", "page": 184, "how": "из источника ответа"}])
    ms = DW._mark_src(a, W16, "6.1")
    assert ms["filled_values"] and MARK_NUM not in mark_text(shall, ms)
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    shown = DW.filled_mark(DW._marked(plan[0]["shall"], plan[0]), plan[0]["filled"])
    assert "0,213467 [◈ подставлено из источника ответа: том 6.1, стр. 184 — проверить] куб.м/с" in shown and MARK_NUM not in shown


def test_p2_wipes_not_filled(DW):
    was = "Правительства РФ от 28.02.2019 № 206 и применяется при оценке."
    shall = ("Правительства РФ от 28.02.2019 № 206 … утвержденной приказом Министерства сельского хозяйства РФ "
             "от _____ № _____.")
    wipes = ["«28.02.2019» → «_____»", "«РОСС RU.CG04.H00023» → «<номер сертификата>»"]
    assert DW._wipes_not_filled(wipes, was, shall, FILLED_WAS) == ["«РОСС RU.CG04.H00023» → «<номер сертификата>»"]
    assert DW._wipes_not_filled(wipes, was, "текст без даты", []) == wipes
    # значение, которого программа НЕ подставляла, затиранием остаётся, даже если оно есть в «стало» ещё где-то
    assert DW._wipes_not_filled(["«2» → «<значение>»"], "высота 2 м", "высота 2 м и ещё 2 шт.", []) == ["«2» → «<значение>»"]
    assert DW._wipes_not_filled(["«2» → «<значение>»"], "высота 2 м", "высота 2 м", [{"value": "2"}]) == []
    assert DW._wipes_not_filled([], was, shall, FILLED_WAS) == []
    # составное значение «28.02.2019 № 206» из двух подставленных — тоже возвращено программой
    both = FILLED_WAS + [{"placeholder": "<номер>", "value": "206", "source": "том 6.1", "page": 101, "how": "из «было»"}]
    assert DW._wipes_not_filled(["«28.02.2019 № 206» → «_____ _____»"], was, shall, both) == []


def test_p2_wipes_regression_repeated_value_still_manual(DW):
    """Ревью v0.59b (F12, критично): значение повторено в абзаце дважды, ИИ затёр одно из них — затирание настоящее
    (в «стало» вхождений меньше, чем в «было»), правка идёт вручную, а не заменой с пустыми полями «от _____ № _____»."""
    was = ("Перечень утверждён постановлением Правительства РФ от 28.02.2019 № 206 и применяется при оценке. "
           "Положение введено постановлением Правительства РФ от 28.02.2019 № 206 в полном объёме.")
    shall = was.replace("от 28.02.2019 № 206 и применяется", "от <дата> № <номер> и применяется")
    wipes = DW.placeholder_wipes(was, shall)
    assert wipes and DW._wipes_not_filled(wipes, was, shall, []) == wipes
    # даже если программа подставила значение в ОДНО место, второе всё ещё затёрто
    filled = [{"placeholder": "<дата>", "value": "28.02.2019", "source": "том 6.1", "page": 1, "how": "из «было»"},
              {"placeholder": "<номер>", "value": "206", "source": "том 6.1", "page": 1, "how": "из «было»"}]
    assert DW._wipes_not_filled(wipes, was, shall, filled) == wipes
    doc = _doc(["1. Общие сведения", LONG, was, LONG, H51, LONG])
    plan, _ = DW.plan_corrections(doc, [_ans("23", was, shall)], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and "заглушка вместо значения из тома" in e["hint"] and "28.02.2019» → «_____»" in e["hint"]
    assert "_____" in e["shall"]
    # №23-подобный случай (значение возвращено программой, заглушки другого документа) — по-прежнему без ложного затирания
    was2 = "Перечень утверждён постановлением Правительства РФ от 28.02.2019 № 206 и применяется при оценке."
    shall2 = was2 + " Критерии принимаются по методике, утвержденной приказом Минсельхоза РФ от <дата> № <номер>."
    plan, _ = DW.plan_corrections(_doc(["1. Общие сведения", LONG, was2, LONG, H51, LONG]),
                                  [_ans("23", was2, shall2, filled_values=filled)], "6.1")
    assert "28.02.2019» → «_____»" not in plan[0]["hint"]
    # «100 100» формулы (6.3 №61): значение программа не подставляла — затирание остаётся, как до v0.59b
    assert DW._wipes_not_filled(["«100 100» → «<сут.>»"], "100 100", "коэффициент [100 / (100 - g)]",
                                [{"value": "26 %"}]) == ["«100 100» → «<сут.>»"]


def test_p2_plan_no_false_wipe_for_returned_value(DW):
    was = "Перечень утверждён постановлением Правительства РФ от 28.02.2019 № 206 и применяется при оценке."
    shall = (was + " Критерии принимаются по методике, утвержденной приказом Министерства сельского хозяйства РФ "
             "от <дата> № <номер>.")
    doc = _doc(["1. Общие сведения", LONG, was, LONG, H51, LONG])
    a = _ans("23", was, shall, filled_values=FILLED_WAS, edit_shall_ai=shall.replace("28.02.2019", "<дата>").replace("206", "<номер>"))
    plan, _ = DW.plan_corrections(doc, [a], "6.1")
    e = plan[0]
    # возвращённая программой дата затёртой не считается (ревью F12: прочие сопоставления эвристики placeholder_wipes —
    # «206 и применяется…» у второй заглушки — остаются, как до v0.59b: строка вручную)
    assert e["mode"] == "manual" and "28.02.2019» → «_____»" not in e["hint"], e["hint"]
    # а настоящее затирание (значения в «стало» нет) по-прежнему ловится
    a2 = _ans("23", was, shall.replace("28.02.2019", "<дата>").replace("№ 206", "№ <номер>"))
    plan, _ = DW.plan_corrections(doc, [a2], "6.1")
    assert "заглушка вместо значения из тома" in plan[0]["hint"]


# ───────────── п.3: один формат пометки ─────────────
def test_p3_fill_source_text_one_format(DW):
    from pmoos.output.answers_table import _fill_mark, fill_mark_text, fill_source_text
    assert fill_source_text(FILLED_WAS[0]) == "«было»: том 6.1, стр. 101"
    assert fill_source_text(FILLED_SRC[0]) == "источника ответа: ПОС1_том 5.1.3, стр. 100"
    assert fill_source_text({"value": "7", "how": "из «было»"}) == "«было»"
    assert fill_source_text({"value": "7", "source": "ПОС"}) == "источника ответа: ПОС"
    assert fill_mark_text(FILLED_WAS[0]) == "[◈ подставлено из «было»: том 6.1, стр. 101 — проверить]"
    assert _fill_mark(FILLED_SRC[0]) == "[◈ подставлено из источника ответа: ПОС1_том 5.1.3, стр. 100 — проверить]"
    # docx_writer пишет тем же текстом
    assert DW._filled_src(FILLED_WAS[0]) == "«было»: том 6.1, стр. 101"
    assert DW.filled_mark("дата 28.02.2019 г.", FILLED_WAS) == \
        "дата 28.02.2019 [◈ подставлено из «было»: том 6.1, стр. 101 — проверить] г."
    assert DW.filled_note(FILLED_SRC) == "«<значение по ПОС>» → «206» (из источника ответа: ПОС1_том 5.1.3, стр. 100)"


def test_p3_same_mark_in_answers_table_and_docx_writer(DW):
    from pmoos.output.answers_table import mark_text
    ai = "Численность строителей — <значение по ПОС> чел."
    shall = ai.replace("<значение по ПОС>", "206")
    a = _ans("51", "", shall, filled_values=FILLED_SRC, edit_shall_ai=ai)
    via_answers = mark_text(shall, a)
    via_docx = DW.filled_mark(shall, FILLED_SRC)
    assert via_answers == via_docx == "Численность строителей — 206 [◈ подставлено из источника ответа: ПОС1_том 5.1.3, стр. 100 — проверить] чел."
    assert not re.search(r"подставлено из (?!«было»|источника ответа)", via_answers)


def test_p3_filled_records_text_same_source_format():
    """Ревью v0.59b (F13): причина «правка не завершена» / «Что сделать» и строка «◈ ПОДСТАВЛЕНО» в «Ответах» пишут
    источник так же, как статус «в томе», перечень и PDF (docx_writer.filled_note): «(из «было»: том 6.1, стр. 101)»."""
    from pmoos.output.answers_table import filled_records_text
    from pmoos.output.docx_writer import filled_note
    from pmoos.pipeline.block1_answers import _filled_note
    recs = FILLED_WAS + FILLED_SRC
    t = filled_records_text(recs, 3)
    assert t == ("«<дата>» → «28.02.2019» (из «было»: том 6.1, стр. 101); "
                 "«<значение по ПОС>» → «206» (из источника ответа: ПОС1_том 5.1.3, стр. 100)")
    assert filled_records_text(recs, 1).endswith(" и ещё 1")
    assert filled_note(recs) == t                                   # ровно тот же текст, что в статусе/перечне/PDF
    a = _ans("12", W16, W16 + " 28.02.2019 206", filled_values=recs)
    reason = _filled_note(a)
    assert "(из «было»: том 6.1, стр. 101)" in reason and "(из «было», том" not in reason
    # сохранённые перепроверкой v0.59.0 тексты (приставка в ответе, overclaim_reason) — на выходе в общем виде
    from pmoos.output.answers_table import _mark_answer, fill_source_legacy
    from pmoos.pipeline.block1_answers import ready_state
    legacy = ("заполнить поля; значения подставлены программой — проверить: «<дата>» → «28.02.2019» (из «было», том 6.1, стр. 101); "
              "«<x>» → «48» (из источника ответа, ПОС1_том 5.1.3, стр. 100)")
    assert fill_source_legacy(legacy) == legacy.replace("(из «было», ", "(из «было»: ").replace("(из источника ответа, ", "(из источника ответа: ")
    b = _ans("23", W16, W16 + " 28.02.2019", answer_overclaims=True, overclaim_reason=legacy, filled_values=FILLED_WAS,
             answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: " + legacy + ".\nЧерновик ответа: В разделе уточнено.")
    assert "(из «было»: том 6.1, стр. 101)" in ready_state(b)["reason"] and "(из «было», " not in ready_state(b)["reason"]
    shown = _mark_answer(b["answer"], b)
    assert "(из «было»: том 6.1, стр. 101)" in shown and "(из «было», " not in shown and "(из источника ответа, " not in shown


# ───────────── п.4: пропуски после подстановки ─────────────
def test_p4_filled_skip_hint_and_pdf_item(DW):
    W11 = W16 + " Высота источника принята 2 м."
    a = _ans("11", W11, W11, filled_values=[{"placeholder": "<x>", "value": "2", "source": "том 6.1", "how": "из «было»"}])
    plan, ix = DW.plan_corrections(_doc16(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "skip" and e["filled_skip"] and e["hint"] == DW.FILLED_SKIP_HINT
    assert e["hint"].startswith("менять нечего: после подстановки значений программой «стало» совпало с томом — правка ИИ "
                                "пустая, составьте изменение по замечанию")
    assert "совпало с томом" in DW._placed_text(e)
    items = DW._pdf_items(plan, ix)
    assert len(items) == 1 and items[0]["not_composed"] and items[0]["warn"] == DW.FILLED_SKIP_HINT
    assert items[0]["edit_was"] == W11 and "2 [◈ подставлено из «было»: том 6.1 — проверить] м" in items[0]["edit_shall_marked"]
    # обычный пропуск (без подстановки) — как был: без выноски
    plan0, ix0 = DW.plan_corrections(_doc16(), [_ans("12", W16, W16)], "6.1")
    assert plan0[0]["mode"] == "skip" and plan0[0]["hint"] == "«стало» совпадает с «было» — менять нечего"
    assert not plan0[0].get("filled_skip") and DW._pdf_items(plan0, ix0) == []
    plan1, _ = DW.plan_corrections(_doc16(), [_ans("13", W16, "")], "6.1")
    assert plan1[0]["hint"] == "нет текста правки («стало»)"


def test_p4_pdf_annotation_not_composed(tmp_path):
    fitz = pytest.importorskip("fitz")
    src = tmp_path / "t.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Kolichestvo othodov chernykh metallov 206 t.", fontsize=10)
    doc.save(str(src))
    doc.close()
    from pmoos.output.docx_writer import FILLED_SKIP_HINT
    from pmoos.output.pdf_patch import annotate_pdf
    items = [{"number": "11", "edit_was": "Kolichestvo othodov chernykh metallov 206 t.",
              "edit_shall": "Kolichestvo othodov chernykh metallov 206 t.", "edit_location": "п. 5.1",
              "warn": FILLED_SKIP_HINT, "not_composed": True, "filled_note": "«<x>» → «206» (из «было»: том 6.1)"},
             {"number": "36", "edit_was": "Etogo teksta v PDF net sovsem.", "edit_shall": "Etogo teksta v PDF net sovsem.",
              "edit_location": "п. 9.9", "warn": FILLED_SKIP_HINT, "not_composed": True}]
    out = tmp_path / "o.pdf"
    rep = annotate_pdf(src, items, out)
    d = fitz.open(str(out))
    texts = [a.info.get("content", "") for p in d for a in (p.annots() or [])]
    d.close()
    t11 = [x for x in texts if "№11" in x]
    t36 = [x for x in texts if "№36" in x]
    assert t11 and "ПРАВКА ПО ЗАМЕЧАНИЮ №11 — ⚠ ПРАВКА НЕ СОСТАВЛЕНА" in t11[0]
    assert "⚠ ПРАВКА НЕ СОСТАВЛЕНА: менять нечего: после подстановки значений программой" in t11[0]
    assert "ПЕРЕД ВНЕСЕНИЕМ" not in t11[0] and "ПО РЕШЕНИЮ ЭКСПЕРТА" not in t11[0] and "◈ ПОДСТАВЛЕНО ПРОГРАММОЙ" in t11[0]
    assert t36 and "МЕСТО ОПРЕДЕЛИТЬ ВРУЧНУЮ (⚠ ПРАВКА НЕ СОСТАВЛЕНА)" in t36[0] and "⚠ ПРАВКА НЕ СОСТАВЛЕНА: " in t36[0]
    assert rep["placed"] == 1 and rep["loose"] == 1


def test_p4_vol_status_for_skip_row():
    from pmoos.output.changes_table import _vol_status
    from pmoos.output.docx_writer import FILLED_SKIP_HINT
    f = [{"placeholder": "<x>", "value": "2", "source": "том 6.1", "how": "из «было»"}]
    s = _vol_status({"status": "пропуск", "note": FILLED_SKIP_HINT, "filled": f})
    assert s.startswith("в томе: пропуск — менять нечего: после подстановки значений программой «стало» совпало с томом")
    assert s.count("подставлен") == 1                              # источник не повторяется
    # ревью v0.59b (F2): обычный пропуск (без подстановки) — как до v0.59b, без причины
    assert _vol_status({"status": "пропуск", "note": "«стало» совпадает с «было» — менять нечего"}) == "в томе: пропуск"
    assert _vol_status({"status": "пропуск", "note": "нет текста правки («стало»)", "stale": "по записи томов от 01.01 10:00"}) \
        == "в томе: пропуск (по записи томов от 01.01 10:00)"
    # признак filled_skip из перечня — причина показывается и без слова «подстановки» в note
    assert _vol_status({"status": "пропуск", "note": "менять нечего", "filled": f, "filled_skip": True}).startswith(
        "в томе: пропуск — менять нечего; подставлено программой")


def test_p4_end_to_end_report_table(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import changes_rows
    f = [{"placeholder": "<x>", "value": "206", "source": "том 6.1", "page": 5, "how": "из «было»"}]
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("11", W16, W16, filled_values=f, no_change=True)])
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    row = DW.last_report("Т")["volumes"][0]["rows"][0]
    assert row["status"] == "пропуск" and row["note"] == DW.FILLED_SKIP_HINT
    cr = changes_rows("Т")
    assert cr and cr[0]["vol_status"].startswith("в томе: пропуск — менять нечего: после подстановки значений программой")


# ───────────── п.5: отметка пересчитывает флаги ─────────────
def test_p5_ready_state_reason_live_by_filled_unreviewed():
    from pmoos.pipeline.block1_answers import ready_state
    stale = "проверить значения, подставленные программой вместо заглушек ИИ: «<x>» → «206» (из «было», том 6.1)"
    a = _ans("28", W16, W16 + " Принято 206 чел.", answer_overclaims=True, overclaim_reason=stale, filled_values=[
        {"placeholder": "<x>", "value": "206", "source": "том 6.1", "page": 65, "how": "из «было»"}])
    # отметки нет — причина актуальна (сохранённый вид источника «(из «было», том 6.1)» на выходе приводится к общему —
    # ревью v0.59b, F13)
    assert ready_state(a)["reason"] == stale.replace("(из «было», ", "(из «было»: ")
    forced = dict(a, force_apply={"6.1": True})
    r = ready_state(forced)
    assert r["incomplete"] and r["prefix"] and "подставлен" not in r["reason"], r
    # снятие отметки — причина о подставленных значениях возвращается (у ответа с другой сохранённой причиной)
    other = dict(a, overclaim_reason="дополнить «стало»")
    assert "подставлен" in ready_state(other)["reason"]
    assert ready_state(dict(other, force_apply={"*": True}))["reason"] == "дополнить «стало»"


def _srv_project(tmp_path, monkeypatch, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths("С")
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def test_p5_server_force_rechecks_flags(tmp_path, monkeypatch):
    import app.gui.server as S
    import pmoos.pipeline.volumes as V
    pp = _srv_project(tmp_path, monkeypatch, [_ans("28", W16, S16, filled_values=FILLED_SRC)])
    calls = []
    monkeypatch.setattr(V, "volume_texts", lambda p: {"6.1": "текст тома"})
    monkeypatch.setattr(V, "_reflag", lambda p, answers, texts: calls.append([a["number"] for a in answers]) or {})
    S.set_force_apply("С", "28", "6.1", True)
    assert calls == [["28"]]
    saved = json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    assert saved["force_apply"] == {"6.1": True} and saved.get("flags_rechecked_at")
    S.set_force_apply("С", "28", "6.1", False)
    assert calls == [["28"], ["28"]] and "force_apply" not in json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    # томов нет — запасной путь: recheck_overclaim; сбой перепроверки отметку не роняет
    monkeypatch.setattr(V, "volume_texts", lambda p: {})
    import pmoos.pipeline.block1_answers as B
    monkeypatch.setattr(B, "recheck_overclaim", lambda a: calls.append("overclaim") or True)
    S.set_force_apply("С", "28", "6.1", True)
    assert calls[-1] == "overclaim"
    monkeypatch.setattr(B, "recheck_overclaim", lambda a: 1 / 0)
    r = S.set_force_apply("С", "28", "6.1", False)
    assert r["ok"] and json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0].get("flags_stale")


def test_p5_server_force_end_to_end_removes_filled_reason(tmp_path, monkeypatch):
    """Реальная перепроверка (volumes._reflag) по синтетическому тому: после отметки флага «значения подставлены
    программой» и причины о них нет, после снятия — снова есть."""
    import app.gui.server as S
    from pmoos.output.answers_table import review_flags
    shall = W16 + " Численность строителей принята 206 чел."
    a = _ans("28", W16, shall, filled_values=FILLED_SRC, edit_shall_ai=shall.replace("206", "<значение по ПОС>"),
             answer="В разделе уточнена численность строителей по ПОС.", unsupported_numbers=[], sources=[])
    pp, _ = _project(tmp_path, monkeypatch, [a])
    S.set_force_apply("Т", "28", "6.1", True)
    out = S.api_answers({"project": "Т"}, None)["answers"][0]
    assert "значения подставлены программой" not in out["review_flags"] and "подставлен" not in out["not_ready_reason"]
    S.set_force_apply("Т", "28", "6.1", False)
    out = S.api_answers({"project": "Т"}, None)["answers"][0]
    assert "значения подставлены программой" in out["review_flags"] and "подставлен" in out["not_ready_reason"]
    assert "значения подставлены программой" in review_flags(json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0])


def test_p5_answer_edit_with_force_rechecks_once(tmp_path, monkeypatch):
    """Ревью v0.59b (F14): правка полей + галочки в одном запросе api_answer_edit — перепроверка флагов (volumes._reflag)
    ОДИН раз, после отметок; только галочки — один раз, последней; recheck=False оставляет flags_stale до перепроверки."""
    import app.gui.server as S
    import pmoos.pipeline.volumes as V
    pp = _srv_project(tmp_path, monkeypatch, [_ans("28", W16, S16, filled_values=FILLED_SRC, target_volumes=["6.1", "6.2"])])
    calls = []
    monkeypatch.setattr(V, "volume_texts", lambda p: {"6.1": "текст тома"})
    monkeypatch.setattr(V, "_reflag", lambda p, answers, texts: calls.append(dict(answers[0].get("force_apply") or {})) or {})
    S.api_answer_edit({}, {"project": "С", "number": "28", "fields": {"edit_shall": S16 + " Уточнено.",
                                                                     "force_apply": {"6.1": True, "6.2": True}}})
    assert calls == [{"6.1": True, "6.2": True}]                     # одна перепроверка, уже с обеими отметками
    saved = json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    assert saved["force_apply"] == {"6.1": True, "6.2": True} and saved["edit_shall"].endswith("Уточнено.") \
        and not saved.get("flags_stale")
    S.api_answer_edit({}, {"project": "С", "number": "28", "fields": {"force_apply": {"6.1": False, "6.2": False}}})
    assert len(calls) == 2 and calls[-1] == {}                        # только галочки — одна перепроверка последней
    saved = json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    assert "force_apply" not in saved and not saved.get("flags_stale")
    r = S.set_force_apply("С", "28", "6.1", True, recheck=False)
    assert r["ok"] and len(calls) == 2
    assert json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0].get("flags_stale") is True


# ───────────── п.6: устаревший перечень — статусы с пометкой ─────────────
def _project(tmp_path, monkeypatch, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths("Т")
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    src = pp["root"] / "corr_sources"
    src.mkdir(parents=True, exist_ok=True)
    _doc16().save(str(src / "Раздел ПД №6_ООС_том 6.1.docx"))
    return pp, [str(src / "Раздел ПД №6_ООС_том 6.1.docx")]


def _strip_answer_keys(pp):
    """Перечень «до v0.59b»: без отпечатков ответов в строках (answer_key)."""
    from pmoos.output.docx_writer import _REPORT_NAME
    rp = pp["out"] / f"{_REPORT_NAME}.json"
    rep = json.loads(rp.read_text(encoding="utf-8"))
    for v in rep["volumes"]:
        for r in v["rows"]:
            r.pop("answer_key", None)
    rp.write_text(json.dumps(rep, ensure_ascii=False), encoding="utf-8")


def test_p6_stale_statuses_marked_not_hidden(tmp_path, monkeypatch):
    import app.gui.server as S
    from pmoos.output import docx_writer as DW
    from pmoos.output.answers_table import _corr_statuses
    from pmoos.output.changes_table import changes_rows, statuses_warning
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("16", W16, S16, answer_overclaims=True, force_apply={"6.1": True}),
                                                _ans("23", W16, W16 + " Принято 206 чел.", filled_values=FILLED_SRC)])
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    rep = DW.last_report("Т")
    assert all(r.get("answer_key") for v in rep["volumes"] for r in v["rows"])     # отпечаток ответа у каждой строки
    meta = DW.volume_statuses_meta("Т")
    assert not meta["stale"] and meta["changed"] == [] and set(DW.volume_statuses("Т")) == {"16", "23"}
    assert statuses_warning("Т") == ""
    # файл ответов пересохранён без изменений (моложе перечня по времени) — статусы по-прежнему свежие
    time.sleep(0.05)
    pp["answers"].write_text(pp["answers"].read_text(encoding="utf-8"), encoding="utf-8")
    meta = DW.volume_statuses_meta("Т")
    assert not meta["stale"] and meta["known"] and DW.volume_statuses("Т")["16"]["6.1"].get("stale") is None
    # переключение галочки у №23 → менялся только №23 (по отпечатку, журнал не нужен)
    time.sleep(0.05)
    S.set_force_apply("Т", "23", "6.1", True)
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and meta["changed"] == ["23"] and meta["known"] \
        and re.search(r"по записи томов от \d\d\.\d\d \d\d:\d\d", meta["note"])
    vs = DW.volume_statuses("Т")
    assert vs["16"]["6.1"]["status"].startswith("⚠ внесено по решению эксперта") and not vs["16"]["6.1"].get("stale")
    assert vs["23"]["6.1"]["status"] == "вручную" and vs["23"]["6.1"]["stale"].endswith("ответ менялся позже — перезапишите тома")
    cr = {r["number"]: r for r in changes_rows("Т")}
    assert cr["16"]["vol_status"].startswith("в томе: ⚠ внесено по решению эксперта") and "по записи томов" not in cr["16"]["vol_status"]
    assert cr["23"]["vol_status"].startswith("в томе: вручную") and cr["23"]["vol_status"].endswith(
        "(по записи томов от " + meta["note"].split("от ")[1].split(";")[0] + "; ответ менялся позже — перезапишите тома)")
    assert statuses_warning("Т") == ""                              # изменённые определены — общей строки нет
    # «Ответы» строку с пометкой не берут (как раньше при устаревшем перечне), свежую — берут
    assert set(_corr_statuses("Т")) == {"16"}
    # ревью v0.59b (F21): ответ менялся НЕ через журнал (перепроверка без ИИ / правка файла) — виден по отпечатку
    time.sleep(0.05)
    data = json.loads(pp["answers"].read_text(encoding="utf-8"))
    data["answers"][0]["edit_shall"] = S16 + " Дополнено."
    pp["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and set(meta["changed"]) == {"16", "23"}
    vs = DW.volume_statuses("Т")
    assert vs["16"]["6.1"].get("stale") and vs["23"]["6.1"].get("stale")
    cr = {r["number"]: r for r in changes_rows("Т")}
    assert "по записи томов от" in cr["16"]["vol_status"] and _corr_statuses("Т") == {}
    assert statuses_warning("Т") == ""
    # перечень до v0.59b (без отпечатков) и журнал без записей после перечня — пометка у всех и общее предупреждение
    _strip_answer_keys(pp)
    pp["decisions"].write_text("", encoding="utf-8")
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and meta["changed"] == [] and not meta["known"] and "ответы менялись позже" in meta["note"]
    vs = DW.volume_statuses("Т")
    assert all(d.get("stale") for per in vs.values() for d in per.values())
    assert statuses_warning("Т").startswith("⚠ статусы «в томе» — по записи томов от")
    assert _corr_statuses("Т") == {}
    from pmoos.output.changes_table import build_changes_xlsx
    from openpyxl import load_workbook
    ws = load_workbook(str(build_changes_xlsx("Т"))).active
    assert ws.cell(row=2, column=1).value == "⚠" and str(ws.cell(row=2, column=6).value).startswith("⚠ статусы «в томе»")
    assert all("(по записи томов от" in str(ws.cell(row=r, column=6).value) for r in range(3, ws.max_row + 1))


def test_p6_reverify_then_checkbox_marks_all_changed(tmp_path, monkeypatch):
    """Ревью v0.59b (F21): перепроверка без ИИ (volumes.reverify_answers) меняет answers.json без строк в decisions.jsonl;
    после неё одна галочка у №23 не должна выдавать изменённый №16 за свежий («в томе: ✓ заменено» без пометки)."""
    import app.gui.server as S
    from pmoos.output import docx_writer as DW
    from pmoos.output.answers_table import _corr_statuses
    from pmoos.output.changes_table import changes_rows
    from pmoos.pipeline import volumes as V
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("16", W16, S16, answer="В разделе уточнено."),
                                                _ans("23", W16, W16 + " Принято 206 чел.", filled_values=FILLED_SRC)])
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    time.sleep(0.05)
    data = json.loads(pp["answers"].read_text(encoding="utf-8"))
    data["answers"][0]["edit_shall"] = S16 + " Дополнено новым абзацем."
    pp["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    n0 = len(pp["decisions"].read_text(encoding="utf-8").splitlines()) if pp["decisions"].exists() else 0
    V.reverify_answers("Т")
    n1 = len(pp["decisions"].read_text(encoding="utf-8").splitlines()) if pp["decisions"].exists() else 0
    assert n1 == n0                                                  # журнал перепроверка не ведёт
    time.sleep(0.05)
    S.set_force_apply("Т", "23", "6.1", True)
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and "16" in meta["changed"] and "23" in meta["changed"]
    vs = DW.volume_statuses("Т")
    assert vs["16"]["6.1"].get("stale") and vs["23"]["6.1"].get("stale")
    cr = {r["number"]: r for r in changes_rows("Т")}
    assert "по записи томов от" in cr["16"]["vol_status"]
    assert "16" not in _corr_statuses("Т")


def test_p6_bad_decisions_line_does_not_hide_statuses(tmp_path, monkeypatch):
    """Ревью v0.59b (F23): строка decisions.jsonl не-словарь («[]») не роняет volume_statuses_meta — иначе ТАБЛИЦА
    оставалась без статусов «в томе» и без предупреждения."""
    from pmoos.output import docx_writer as DW
    from pmoos.output.changes_table import changes_rows, statuses_warning
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("16", W16, S16)])
    DW.write_corrected_volumes("Т", srcs)
    _strip_answer_keys(pp)                                           # перечень без отпечатков — решает журнал
    time.sleep(0.05)
    pp["answers"].write_text(pp["answers"].read_text(encoding="utf-8"), encoding="utf-8")
    pp["decisions"].write_text('{"ts": "2099-01-01T00:00:00", "number": "16", "status": "edited"}\n[]\n"x"\n7\n{"ts": 5}\n',
                               encoding="utf-8")
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and meta["changed"] == ["16"]
    vs = DW.volume_statuses("Т")
    assert vs["16"]["6.1"]["status"] and vs["16"]["6.1"].get("stale")
    cr = changes_rows("Т")
    assert cr[0]["vol_status"].startswith("в томе: ") and "по записи томов" in cr[0]["vol_status"]
    assert statuses_warning("Т") == ""
    # мусор в журнале, отпечатков нет, записей о номерах нет — пометка у всех, общее предупреждение, не пустота
    pp["decisions"].write_text('[]\n"x"\n', encoding="utf-8")
    meta = DW.volume_statuses_meta("Т")
    assert meta["stale"] and meta["changed"] == [] and statuses_warning("Т").startswith("⚠ статусы «в томе»")
    assert DW.volume_statuses("Т")["16"]["6.1"].get("stale")


def test_p6_no_report_or_fresh_unchanged(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    _project(tmp_path, monkeypatch, [_ans("16", W16, S16)])
    assert DW.volume_statuses("Т") == {} and DW.volume_statuses_meta("Т")["report"] == {}


# ───────────── п.1 (ревью F1): заглушки «стало» для карточки — как при записи ─────────────
N37_SHALL = ("Актуальные письма/справки о зонах с особым режимом природопользования, полученные в ходе инженерно-экологических "
             "изысканий (Раздел 1, Том 1.2 (ИРД), технический отчёт 116-25С-ИЭИ).")


def test_p1_force_shall_placeholders_like_plan(DW):
    """6.2 №37: в сыром «стало» заглушек нет, но сторож новизны ставит «____ (уточнить)» вместо «Том 1.2» — карточка
    должна предупреждать о том же, о чём откажет запись (_force_one)."""
    a = _ans("37", "", N37_SHALL, unsupported_entities_shall=["Том 1.2"], target_volumes=["6.2"],
             edit_location="Том 6.2, п. 6.5, Приложение 6")
    assert DW.shall_placeholders(N37_SHALL) == []                    # сырой текст чист…
    fp = DW.force_shall_placeholders(a)
    assert fp == {"*": ["____ (уточнить)"], "6.2": ["____ (уточнить)"]}  # …а запись увидит заглушку
    # то же — через план тома (без «было»: вставка/вручную), причина отказа force-пути называет ту же заглушку
    doc = _doc(["1. Общие сведения", LONG, "6.5. Зоны с особым режимом природопользования", LONG, LONG])
    plan, _ = DW.plan_corrections(doc, [dict(a, force_apply={"6.2": True})], "6.2")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and "остались заглушки: «____ (уточнить)»" in e["hint"]
    # №27: заглушка ИИ «<5920 м>» — и в сыром тексте, и у записи; чистое «стало» — пусто; правка по тому — своё «стало»
    b = _ans("27", W16, "протяженность – <5920 м>, ширина 1,5 м", target_volumes=["6.2"],
             volume_edits={"6.1": {"edit_shall": "чистый текст без полей " + LONG}})
    assert DW.force_shall_placeholders(b) == {"*": ["<5920 м>"], "6.2": ["<5920 м>"], "6.1": []}
    assert DW.force_shall_placeholders(_ans("6", W16, S16)) == {"*": [], "6.1": []}
    assert DW.force_shall_placeholders({"edit_shall": "см. поле edit_shall", "target_volumes": ["6.1"]}) == {"*": [], "6.1": []}


def test_p1_api_answers_gives_force_placeholders(tmp_path, monkeypatch):
    import app.gui.server as S
    _srv_project(tmp_path, monkeypatch, [_ans("37", "", N37_SHALL, unsupported_entities_shall=["Том 1.2"], target_volumes=["6.2"]),
                                         _ans("6", W16, S16)])
    out = {str(a["number"]): a for a in S.api_answers({"project": "С"}, None)["answers"]}
    assert out["37"]["force_placeholders"] == {"*": ["____ (уточнить)"], "6.2": ["____ (уточнить)"]}
    assert out["6"]["force_placeholders"] == {"*": [], "6.1": []}


# ───────────── п.1/п.3: интерфейс (JS — node) ─────────────
def _js() -> str:
    return re.search(r"<script>\s*(.*?)\s*</script>", HTML.read_text(encoding="utf-8"), re.S).group(1)


def _js_functions(*names: str) -> str:
    js = _js()
    esc = re.search(r"^const esc = .*?;\n", js, re.S | re.M).group(0)
    return esc + "".join(re.search(r"^function " + n + r"\(.*?^}\n", js, re.S | re.M).group(0) for n in names)


def _node(tmp_path: Path, code: str):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    f = tmp_path / "t.js"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    return json.loads(r.stdout)


def test_p1_ui_script_parses(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    f = tmp_path / "gui.js"
    f.write_text(_js(), encoding="utf-8")
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    js = _js()
    assert "shallPlaceholders(" in js and "placeholderWarn(" in js and "остались заглушки" in js


def test_p1_ui_placeholder_warning_at_checkbox(tmp_path):
    o = _node(tmp_path, _js_functions("phRx", "shallPlaceholders", "placeholderWarn", "forceShall", "forceVolumes", "forceOn",
                                      "forcePlaceholders", "forceBox", "filledNote") + r"""
const a = {status: "accepted", edit_shall: "протяженность – <5920 м>, ширина 1,5 м", target_volumes: ["6.2"],
           volume_edits: {"6.1": {edit_shall: "чистый текст без полей"}}, force_apply: {}};
const b = {status: "accepted", edit_shall: "Раздел 1, ____ (уточнить) (ИРД)", target_volumes: ["6.2"]};
console.log(JSON.stringify({ph: shallPlaceholders("<x1> и ____ (уточнить), [Название документа], (уточнить), ХХ"),
  none: shallPlaceholders("обычный текст 5920 м"), box: forceBox(a), box2: forceBox(b),
  note: filledNote([{placeholder: "<номер>", value: "206", source: "ПОС", page: 12}, {value: "7", how: "из «было»", source: "том 6.1", page: 101}])}));
""")
    assert o["ph"] == ["<x1>", "____ (уточнить)", "[Название документа]", "(уточнить)", "ХХ"] and o["none"] == []
    assert "⚠ в «стало» остались заглушки: «&lt;5920 м&gt;»" in o["box"] and "при записи правка не внесётся" in o["box"]
    assert o["box"].count("остались заглушки") == 1                   # у тома 6.1 своё «стало» без полей — предупреждения нет
    assert "«____ (уточнить)»" in o["box2"]
    assert o["note"] == "«<номер>» → «206» (из источника ответа: ПОС, стр. 12); «7» (из «было»: том 6.1, стр. 101)"


def test_p1_ui_force_box_uses_server_placeholders(tmp_path):
    """Ревью v0.59b (F1): карточка берёт заглушки плана (force_placeholders сервера) — у №37 предупреждение есть, хотя
    регэксп по сырому «стало» ничего не находит; без поля сервера — по сырому тексту, как раньше."""
    o = _node(tmp_path, _js_functions("phRx", "shallPlaceholders", "placeholderWarn", "forceShall", "forceVolumes", "forceOn",
                                      "forcePlaceholders", "forceBox") + r"""
const n37 = {number: "37", status: "accepted", edit_shall: %s, target_volumes: ["6.2"], volume_edits: {}, force_apply: {},
             force_placeholders: {"*": ["____ (уточнить)"], "6.2": ["____ (уточнить)"]}};
const raw = Object.assign({}, n37, {force_placeholders: undefined});
const clean = {status: "accepted", edit_shall: "a <x>", target_volumes: ["6.2"], force_placeholders: {"*": [], "6.2": []}};
console.log(JSON.stringify({ph37: forcePlaceholders(n37, "6.2"), box37: forceBox(n37), boxRaw: forceBox(raw),
  phRaw: forcePlaceholders(raw, "6.2"), boxClean: forceBox(clean), phStar: forcePlaceholders(n37, "*")}));
""" % json.dumps(N37_SHALL, ensure_ascii=False))
    assert o["ph37"] == ["____ (уточнить)"] and o["phStar"] == ["____ (уточнить)"]
    # v0.63 (проверка R63-05): заглушку, которой в сыром «стало» нет, поставит программа — предупреждение называет её и
    # говорит, что делать (прежнее «остались заглушки … впишите значения» вело по кругу)
    assert "«____ (уточнить)»" in o["box37"] and "реквизит, которого нет в источниках" in o["box37"]
    # круг 3 (решение по R63-05): отметка «внести» реквизит не подтверждает — сверить и нажать «реквизит верен» или исправить
    assert "нажмите «реквизит верен» у записи" in o["box37"] and "впишите значения" not in o["box37"]
    assert o["phRaw"] == [] and "остались заглушки" not in o["boxRaw"]      # без поля сервера — по сырому тексту
    assert "остались заглушки" not in o["boxClean"]                        # сервер сказал «чисто» — регэксп не спорит


def test_p1_ui_preview_block_warns_placeholders(tmp_path):
    js = _js()
    sec = re.search(r"^const SEC_RU = .*?;\n", js, re.S | re.M).group(0) + re.search(r"^const SEC_LAT_RX = .*?;\n", js, re.S | re.M).group(0)
    o = _node(tmp_path, sec + _js_functions("ruSec", "diffTokens", "joinWords", "diffWords", "diffHtml", "clipBox",
                                            "phRx", "shallPlaceholders", "placeholderWarn", "filledNote", "previewBlock") + r"""
const manual = previewBlock({volume: "6.2", placed: "в конец тома", mode: "manual", was: "a", shall: "b <5920 м>", hint: "x"}, []);
const clean = previewBlock({volume: "6.2", placed: "в конец тома", mode: "manual", was: "a", shall: "b", hint: "x"}, []);
console.log(JSON.stringify({manual, clean}));
""")
    assert "остались заглушки: «&lt;5920 м&gt;»" in o["manual"] and 'data-force="6.2"' in o["manual"]
    assert "остались заглушки" not in o["clean"]
