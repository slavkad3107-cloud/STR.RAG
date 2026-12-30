# -*- coding: utf-8 -*-
"""v0.59, метка apply — «ПРОВЕРЕНО — ВНЕСТИ» (решение эксперта) и значения, подставленные программой.

п.1 отметка force_apply по томам: API corr_force (атомарно в answers.json + decisions.jsonl), answer_edit принимает
    fields.force_apply, api_answers отдаёт force_apply / filled_values; интерфейс — галочки в карточке и у ручной
    строки предпросмотра;
п.2 план корректировки: строка с force_apply вносится заменой, даже если её увели вручную СОДЕРЖАТЕЛЬНЫЕ правила
    (косметика, «правка не завершена», противоречие, место не по адресу, подставленные значения); СТРУКТУРНЫЕ защиты
    держат (заголовок пункта внутри «стало», граница списка, таблица); «было» не найдено — вручную с причиной
    «отмечено «внести», но …»; добавление без «было» с найденным заголовком — вставка «по решению эксперта»; статус
    «⚠ внесено по решению эксперта — <что было не так>», в PDF «⚠ ПРОВЕРИТЬ», в примечании Word;
п.3 filled_values без force_apply — вручную («значения подставлены программой — проверьте и отметьте…»), в «_РУЧНЫХ_
    ПРАВКАХ»/выносках/перечне значения помечены «[◈ подставлено из …, стр. N — проверить]», в теле тома — без пометки;
п.4 перечень и ТАБЛИЦА изменений: статус «внесено по решению эксперта» и источник подставленных значений.
Синтетика; реальные ответы прогона 7 — в песочнице _проверка_ОПОЧКА/v059_apply (РЕЗУЛЬТАТ.md)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "app" / "gui" / "index.html"
LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
W16 = ("Количество отходов черных металлов рассчитано на основании ведомостей объемов работ, удельным нормам потерь, "
       "а также согласно справочным данным.")
S16 = W16.replace("ведомостей", "проектных").replace("удельным нормам", "удельных норм")
H51 = "5.1. Виды и количество отходов в период реконструкции"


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


# ───────────── п.1/п.3: отметка и подставленные значения — вспомогательные ─────────────
def test_force_for_and_filled_for(DW):
    a = {"force_apply": {"6.1": True}}
    assert DW.force_for(a, "6.1") and not DW.force_for(a, "6.2") and not DW.force_for({}, "6.1")
    assert DW.force_for({"force_apply": {"*": True}}, "6.3") and DW.force_for({"force_apply": True}, "6.3")
    # v0.59c, Т14в, п.5в: том без номера — только отметка «*» (раньше — любая отметка; test_v059c_apply)
    assert not DW.force_for(a, "") and DW.force_for({"force_apply": {"*": True}}, "")
    assert not DW.force_for({"force_apply": {"6.1": False}}, "6.1")
    f = [{"placeholder": "<номер>", "value": "206", "source": "ПОС", "page": 12, "how": "из источника ответа"}]
    a2 = {"filled_values": f, "filled_values_volume": {"6.2": [{"placeholder": "<x>", "value": "7", "source": "том"}]}}
    assert DW.filled_for(a2, "6.1")[0]["value"] == "206" and DW.filled_for(a2, "6.2")[0]["value"] == "7"
    assert DW.filled_for({"_filled": [{"value": ""}, {"value": "5"}]}, "6.1") == \
        [{"placeholder": "", "value": "5", "source": "", "page": "", "how": ""}]
    assert DW.filled_note(f) == "«<номер>» → «206» (из источника ответа: ПОС, стр. 12)"


def test_filled_mark_marks_value_once_by_word_boundary(DW):
    f = [{"placeholder": "<номер>", "value": "206", "source": "ПОС", "page": 12}]
    t = DW.filled_mark("Разрешение № 206 от 2061 года, 206 м", f)
    assert t.count("[◈ подставлено из источника ответа: ПОС, стр. 12 — проверить]") == 1 and t.startswith("Разрешение № 206 [◈")
    assert "2061 [◈" not in t                                            # граница слова
    assert DW.filled_mark(t, f) == t                                     # повторно не помечается
    # пометка «[⚠ …]» у того же значения остаётся перед «◈»
    t2 = DW.filled_mark("длина 500 м [⚠ число не подтверждено] далее", [{"value": "500 м", "source": "ПОС"}])
    assert "500 м [⚠ число не подтверждено] [◈ подставлено из источника ответа: ПОС — проверить] далее" in t2
    assert DW.filled_mark("текст", []) == "текст" and DW.filled_mark("", f) == ""


def test_forced_status_text(DW):
    assert DW.forced_status({"mode": "replace", "forced_warn": "косметика"}) == "⚠ внесено по решению эксперта — косметика"
    assert DW.forced_status({"mode": "insert"}) == "⚠ вставлено по решению эксперта"


# ───────────── п.2: план — содержательные причины снимаются решением эксперта ─────────────
def test_p2_cosmetic_overclaim_row_forced_replace(DW):
    # 6.1 №16: «ПРАВКА НЕ ЗАВЕРШЕНА» + косметика — без отметки вручную, с отметкой заменяется с предупреждениями
    a = _ans("16", W16, S16, answer_overclaims=True, remark="Обосновать расчетные значения количества отходов")
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    assert plan[0]["mode"] == "manual" and "ПРАВКА НЕ ЗАВЕРШЕНА" in plan[0]["hint"] and not plan[0].get("forced")
    plan, _ = DW.plan_corrections(_doc16(), [dict(a, force_apply={"6.1": True})], "6.1")
    e = plan[0]
    assert e["mode"] == "replace" and e["forced"] and not e.get("force_failed"), e.get("hint")
    assert DW.FORCED_VIA in e["via"] and e["hint"] == ""
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in e["forced_warn"] and "правка не отвечает на замечание по существу" in e["forced_warn"]
    assert "внести вручную" not in e["forced_warn"]                     # эксперт уже решил внести
    assert DW._plan_warn(e).startswith("⚠ внесено по решению эксперта — ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»")
    # отметка другого тома — для 6.1 план прежний
    plan, _ = DW.plan_corrections(_doc16(), [dict(a, force_apply={"6.2": True})], "6.1")
    assert plan[0]["mode"] == "manual" and not plan[0].get("force_failed")


def test_p2_location_mismatch_forced(DW):
    # Т13, п.3: место не по адресу замечания — вручную; с отметкой — замена, причина в предупреждении
    a = _ans("6", W16, S16 + " Дополнено по замечанию.", remark="п. 1; п. 5.2: уточнить", location_item_mismatch=True,
             location_mismatch_reason="место правки (п. 5.1) не совпадает с адресом замечания (п. 5.2)")
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    assert plan[0]["mode"] == "manual" and "не совпадает с адресом замечания" in plan[0]["hint"]
    plan, _ = DW.plan_corrections(_doc16(), [dict(a, force_apply={"*": True})], "6.1")
    assert plan[0]["mode"] == "replace" and plan[0]["forced"] and "не совпадает с адресом замечания" in plan[0]["forced_warn"]


def test_p2_structural_guard_heading_inside_shall_stays_manual(DW):
    # заголовок пункта внутри «стало» — граница пункта: вручную и с отметкой, причина «отмечено «внести», но …»
    shall = S16 + "\n\n5.2. Накопление отходов\n\nНовый текст пункта."
    plan, _ = DW.plan_corrections(_doc16(), [_ans("5", W16, shall, force_apply={"6.1": True})], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    assert e["hint"].startswith("отмечено «внести», но замена небезопасна: ") and "заголовок пункта" in e["hint"], e["hint"]
    assert e.get("candidate") is None and e.get("candidate_blocked")


def test_p2_structural_guard_table_fragment_stays_manual(DW):
    # «было» — ячейки таблицы по строкам (фрагмент таблицы): замена разрушила бы таблицу — вручную и с отметкой;
    # одна ячейка целиком — обычная замена (как и без отметки)
    from docx import Document
    d = Document()
    d.add_paragraph("1. Общие сведения")
    d.add_paragraph(LONG)
    cells = [("Лом черных металлов", "4 61 010 01 20 5", "12,5"), ("Лом цветных металлов", "4 62 011 01 51 3", "0,8"),
             ("Отходы битума", "8 26 211 11 20 4", "3,1")]
    t = d.add_table(rows=3, cols=3)
    for r, row in enumerate(cells):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    d.add_paragraph(LONG)
    was = " ".join(" ".join(r) for r in cells)
    a = _ans("7", was, was.replace("12,5", "13,0"), answer_overclaims=True, force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(d, [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and "фрагмент таблицы" in e["hint"], e.get("hint")
    a1 = _ans("8", "Лом черных металлов", "Лом чёрных металлов (несортированный)", answer_overclaims=True, force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(d, [a1], "6.1")
    # В общем шаблоне указан п. 5.1, а в этом документе таблица под п. 1.
    assert plan[0]["mode"] == "manual" and plan[0]["force_failed"] and "п. 1" in plan[0]["hint"]
    plan, _ = DW.plan_corrections(d, [dict(a1, edit_location="Том 6.1, п. 1")], "6.1")
    assert plan[0]["mode"] == "replace" and plan[0]["forced"], plan[0].get("hint")


def test_p2_was_not_found_forced_row_manual_with_reason(DW):
    a = _ans("8", "Этого предложения в томе нет вовсе, и программа его не найдёт.", "Новая редакция предложения о выбросах.",
             answer_overclaims=True, force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed")
    assert e["hint"].startswith("отмечено «внести», но место в томе не найдено: дословная цитата «было» в томе не найдена")


def test_p2_addition_without_was_forced_insert_after_heading(DW):
    # добавление без «было», заголовок п. 5.1 в томе найден: без отметки — вручную (авто-вставка выключена), с отметкой —
    # вставка после заголовка «по решению эксперта»; прежний текст пункта не трогается
    shall = "В разделе уточнены места временного накопления отходов: площадка № 1 у ПК 12+00, площадка № 2 у ПК 40+00."
    a = _ans("9", "", shall, answer_overclaims=True)
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    assert plan[0]["mode"] == "manual"
    plan, ix = DW.plan_corrections(_doc16(), [dict(a, force_apply={"6.1": True})], "6.1")
    e = plan[0]
    assert e["mode"] == "insert" and e["forced"] and "после заголовка п. 5.1" in e["via"] and DW.FORCED_VIA in e["via"]
    assert ix.text[e["idx"]].startswith("5.1.") or ix.text[e["idx"] - 1].startswith("5.1.")
    assert DW.forced_status(e).startswith("⚠ вставлено по решению эксперта")
    # заголовок не найден — вручную с причиной
    plan, _ = DW.plan_corrections(_doc16(), [dict(a, force_apply={"6.1": True}, edit_location="Том 6.1, п. 9.9")], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0]["hint"].startswith("отмечено «внести», но место в томе не найдено")


# ───────────── п.3: подставленные значения ─────────────
FILLED = [{"placeholder": "<значение по ПОС>", "value": "206", "source": "ПОС, том 5.1", "page": 12,
           "how": "из источника ответа"}]


def test_p3_filled_values_without_force_manual_with_force_replace(DW):
    shall = W16 + " Объём лома принят 206 т по ведомости."
    a = _ans("23", W16, shall, filled_values=FILLED)
    plan, _ = DW.plan_corrections(_doc16(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e["filled"] == DW.filled_for(a, "6.1")
    assert e["hint"].startswith("значения подставлены программой («<значение по ПОС>» → «206» (из источника ответа: ПОС, том 5.1, стр. 12))"
                                " — проверьте и отметьте «Проверено — внести»"), e["hint"]
    plan, _ = DW.plan_corrections(_doc16(), [dict(a, force_apply={"6.1": True})], "6.1")
    e = plan[0]
    assert e["mode"] == "replace" and e["forced"] and "значения подставлены программой" in e["forced_warn"]
    assert "отметьте" not in e["forced_warn"]


def test_p3_filled_values_volume_per_volume(DW):
    a = _ans("24", W16, S16, volume_edits={"6.1": {"edit_shall": W16 + " Принято 206 т.", "edit_location": "Том 6.1, п. 5.1"}},
             filled_values_volume={"6.1": FILLED}, filled_values=[{"value": "999", "source": "верх"}])
    vol = DW._volume_answers([a], [Path("Раздел ПД №6_ООС_том 6.1.docx")], 0, Path("Раздел ПД №6_ООС_том 6.1.docx"))
    assert vol[0]["_filled"] == FILLED and vol[0]["edit_shall"].endswith("Принято 206 т.")
    a2 = dict(a)
    a2.pop("volume_edits")
    a2.pop("filled_values_volume")
    vol = DW._volume_answers([a2], [Path("Раздел ПД №6_ООС_том 6.1.docx")], 0, Path("Раздел ПД №6_ООС_том 6.1.docx"))
    assert vol[0]["_filled"][0]["value"] == "999"


def test_p3_filled_values_volume_without_volume_edit_not_lost(DW):
    """Проверка R-apply (№6 песочницы): filled_values_volume[том] записано, а volume_edits[том] и верхнего filled_values нет —
    значения всё равно идут в «_filled» этого тома (статус, ◈-пометки, ТАБЛИЦА), а в чужой том — нет."""
    fv = [{"placeholder": "<способ водоснабжения>", "value": "привозной водой", "source": "ПОС, том 5.1.1.1", "page": 12,
           "how": "из источника ответа"}]
    a = _ans("6", W16, W16 + " Водоснабжение строителей — привозной водой.", volume_edits={}, filled_values_volume={"6.1": fv},
             target_volumes=["6.1", "6.2"])
    s61, s62 = Path("Раздел ПД №6_ООС_том 6.1.docx"), Path("Раздел ПД №6_ООС_том 6.2.docx")
    vol = DW._volume_answers([a], [s61, s62], 0, s61)
    assert vol[0]["_filled"] == fv and DW.filled_for(vol[0], "6.1") == fv
    vol2 = DW._volume_answers([a], [s61, s62], 1, s62)
    assert vol2[0]["_filled"] == [] and DW.filled_for(vol2[0], "6.2") == []
    # план без отметки — вручную с причиной про подставленные значения; с отметкой — замена и причина в forced_warn
    plan, _ = DW.plan_corrections(_doc16(), vol, "6.1")
    assert plan[0]["mode"] == "manual" and "значения подставлены программой" in plan[0]["hint"]
    assert "привозной водой [◈ подставлено из источника ответа: ПОС, том 5.1.1.1, стр. 12 — проверить]" in DW.filled_mark(
        vol[0]["edit_shall"], plan[0]["filled"])
    vol_f = DW._volume_answers([dict(a, force_apply={"6.1": True})], [s61, s62], 0, s61)
    plan, _ = DW.plan_corrections(_doc16(), vol_f, "6.1")
    assert plan[0]["mode"] == "replace" and plan[0]["forced"] and "значения подставлены программой" in plan[0]["forced_warn"]
    # ветка «правка по тому ссылается на общее поле» — тоже берёт значения по тому, когда верхних нет
    a3 = dict(a, volume_edits={"6.1": {"edit_shall": "см. поле edit_shall", "edit_location": "Том 6.1, п. 4.1"}})
    assert DW._volume_answers([a3], [s61, s62], 0, s61)[0]["_filled"] == fv


def test_p3_answers_key_changes_with_force_and_filled(DW):
    a = _ans("1", W16, S16)
    k0 = DW._answers_key([a])
    assert DW._answers_key([dict(a, force_apply={})]) == k0 == DW._answers_key([dict(a, filled_values=[])])
    assert DW._answers_key([dict(a, force_apply={"6.1": True})]) != k0
    assert DW._answers_key([dict(a, filled_values=FILLED)]) != k0


# ───────────── п.2–п.4: запись тома, перечень, Word-примечание, ТАБЛИЦА изменений ─────────────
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


def test_p4_write_report_table_and_word_note(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    shall23 = W16 + " Объём лома принят 206 т по ведомости."
    answers = [_ans("16", W16, S16, answer_overclaims=True, force_apply={"6.1": True}),
               _ans("23", "Накопление отходов в период реконструкции не предусмотрено.", shall23, filled_values=FILLED),
               _ans("9", "", "В разделе уточнены места временного накопления отходов: площадка № 1 у ПК 12+00.",
                    answer_overclaims=True, force_apply={"6.1": True})]
    pp, srcs = _project(tmp_path, monkeypatch, answers)
    outs, failed = DW.write_corrected_volumes("Т", srcs)
    assert outs and not failed
    rep = DW.last_report("Т")
    rows = {str(r["number"]): r for r in rep["volumes"][0]["rows"]}
    assert rows["16"]["status"].startswith("⚠ внесено по решению эксперта — ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»")
    assert rows["16"]["forced"] and "внесено по решению эксперта («Проверено — внести»)" in rows["16"]["note"]
    assert rows["9"]["status"].startswith("⚠ вставлено по решению эксперта") and rows["9"]["forced"]
    assert rows["23"]["status"] == "вручную" and "значения подставлены программой" in rows["23"]["note"]
    assert rows["23"]["filled"] == FILLED and "206 [◈ подставлено из источника ответа: ПОС, том 5.1, стр. 12 — проверить]" in rows["23"]["shall"]
    assert rep["stats"]["forced"] == 2 and rep["stats"]["replace"] == 1 and rep["stats"]["insert"] == 1
    # тело тома — без пометки «◈» (правка №23 вручную — её текст только в «_РУЧНЫХ_ПРАВКАХ» с пометкой)
    from docx import Document
    body = "\n".join(p.text for p in Document(str(outs[0])).paragraphs)
    assert "◈" not in body and S16 in body
    manual = next(p for p in pp["out"].glob("*_РУЧНЫЕ_ПРАВКИ.docx"))
    mt = "\n".join(p.text for p in Document(str(manual)).paragraphs)
    assert "206 [◈ подставлено из источника ответа: ПОС, том 5.1, стр. 12 — проверить]" in mt
    # примечание Word у внесённой по решению эксперта — «⚠ ПРОВЕРИТЬ: внесено по решению эксперта — …»
    import zipfile
    with zipfile.ZipFile(str(outs[0])) as z:
        cm = re.sub(r"<[^>]+>", " ", z.read("word/comments.xml").decode("utf-8", "replace"))
    assert "внесено по решению эксперта — ответ помечен" in cm and "вставлено по решению эксперта" in cm
    # отчёт о корректировке называет «по решению эксперта»
    rt = "\n".join(p.text for p in Document(str(pp["out"] / "КОРР_финал-проверка.docx")).paragraphs)
    assert "по решению эксперта («Проверено — внести») 2" in rt
    # ТАБЛИЦА изменений: статус перечня и источник подставленных значений
    from pmoos.output.changes_table import changes_rows
    cr = {r["number"]: r for r in changes_rows("Т")}
    assert cr["16"]["vol_status"].startswith("в томе: ⚠ внесено по решению эксперта — ответ помечен")
    assert "подставлено программой: «<значение по ПОС>» → «206» (из источника ответа: ПОС, том 5.1, стр. 12)" in cr["23"]["vol_status"] \
        or "значения подставлены программой" in cr["23"]["vol_status"]
    assert "206 [◈ подставлено из источника ответа: ПОС, том 5.1, стр. 12 — проверить]" in cr["23"]["shall"]
    # volume_statuses несёт признаки
    vs = DW.volume_statuses("Т")
    assert vs["16"]["6.1"]["forced"] and vs["23"]["6.1"]["filled"] == FILLED


def test_p4_vol_status_adds_filled_source():
    from pmoos.output.changes_table import _vol_status
    st = {"status": "⚠ внесено по решению эксперта — косметика", "note": "", "filled": FILLED}
    s = _vol_status(st)
    assert s.startswith("в томе: ⚠ внесено по решению эксперта — косметика; подставлено программой: «<значение по ПОС>» → «206»")
    st2 = {"status": "вручную", "note": "в разделе ручного размещения; цитата не найдена", "filled": FILLED}
    assert "подставлено программой" in _vol_status(st2)
    st3 = {"status": "вручную", "note": "в разделе ручного размещения; значения подставлены программой (…)", "filled": FILLED}
    assert _vol_status(st3).count("подставлен") == 1


# ───────────── п.2: PDF — шапка «ВНЕСЕНА ПО РЕШЕНИЮ ЭКСПЕРТА, ⚠ ПРОВЕРИТЬ» и строка «◈» ─────────────
def test_p2_pdf_annotation_marks_forced_and_filled(tmp_path):
    fitz = pytest.importorskip("fitz")
    src = tmp_path / "t.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 80), H51, fontsize=11)
    page.insert_text((50, 110), "Kolichestvo othodov chernykh metallov 206 t.", fontsize=10)
    doc.save(str(src))
    doc.close()
    from pmoos.output.pdf_patch import annotate_pdf
    items = [{"number": "16", "edit_was": "Kolichestvo othodov chernykh metallov 206 t.", "edit_shall": "Novyi tekst 206 t.",
              "edit_location": "п. 5.1", "warn": "⚠ внесено по решению эксперта — косметика", "forced": True,
              "filled_note": "«<x>» → «206» (из источника ответа: ПОС, стр. 12)", "edit_shall_marked": "Novyi tekst 206 [◈ подставлено из источника ответа: ПОС, стр. 12 — проверить] t.",
              "applied": True}]
    out = tmp_path / "o.pdf"
    annotate_pdf(src, items, out)
    d = fitz.open(str(out))
    texts = [a.info.get("content", "") for p in d for a in (p.annots() or [])]
    d.close()
    t = "\n".join(texts)
    assert "ПРАВКА ПО ЗАМЕЧАНИЮ №16" in t and "ВНЕСЕНА ПО РЕШЕНИЮ ЭКСПЕРТА, ⚠ ПРОВЕРИТЬ" in t
    # проверка R-apply: правка уже внесена — «перед внесением» ей не подходит
    assert "⚠ ПРОВЕРИТЬ ВНЕСЁННОЕ: внесено по решению эксперта — косметика" in t
    assert "ПЕРЕД ВНЕСЕНИЕМ" not in t
    assert "◈ ПОДСТАВЛЕНО ПРОГРАММОЙ (проверить): «<x>» → «206» (из источника ответа: ПОС, стр. 12)" in t
    assert "[◈ подставлено из источника ответа: ПОС, стр. 12 — проверить]" in t


def test_p2_pdf_wording_forced_vs_plain_and_loose_summary(tmp_path):
    """Проверка R-apply: у обычной (не внесённой) правки — «ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ», у внесённой по решению эксперта —
    «ПРОВЕРИТЬ ВНЕСЁННОЕ»; то же в сводке на стр. 1, когда места в PDF не нашлось (+ пометка в шапке)."""
    fitz = pytest.importorskip("fitz")
    src = tmp_path / "t.pdf"
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 80), "Kolichestvo othodov chernykh metallov 206 t.", fontsize=10)
    doc.save(str(src))
    doc.close()
    from pmoos.output.pdf_patch import annotate_pdf
    items = [{"number": "16", "edit_was": "Kolichestvo othodov chernykh metallov 206 t.", "edit_shall": "Novyi tekst.",
              "edit_location": "п. 5.1", "warn": "⚠ заменено — проверить числа", "applied": True},
             {"number": "9", "edit_was": "", "edit_shall": "Dobavit abzats o shume.", "edit_location": "п. 3.5.2",
              "warn": "⚠ вставлено по решению эксперта — заявление о сделанном", "forced": True, "applied": True}]
    out = tmp_path / "o.pdf"
    annotate_pdf(src, items, out)
    d = fitz.open(str(out))
    texts = [a.info.get("content", "") for p in d for a in (p.annots() or [])]
    d.close()
    t16 = [x for x in texts if "№16" in x]
    t9 = [x for x in texts if "№9" in x]
    assert t16 and "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: заменено — проверить числа" in t16[0] and "ВНЕСЁННОЕ" not in t16[0]
    assert t9 and "МЕСТО ОПРЕДЕЛИТЬ ВРУЧНУЮ (В РАБОЧУЮ КОПИЮ ВНЕСЕНА ПО РЕШЕНИЮ ЭКСПЕРТА)" in t9[0], t9
    assert "⚠ ПРОВЕРИТЬ ВНЕСЁННОЕ: " in t9[0] and "ПЕРЕД ВНЕСЕНИЕМ" not in t9[0]
    assert "вставлено по решению эксперта — заявление о сделанном" in t9[0]


def test_p2_pdf_items_carry_forced_status_before_write(DW):
    a = _ans("16", W16, S16, answer_overclaims=True, force_apply={"6.1": True})
    plan, ix = DW.plan_corrections(_doc16(), [a], "6.1")
    it = DW._pdf_items(plan, ix)[0]
    assert it["forced"] and it["warn"].startswith("⚠ внесено по решению эксперта")
    a2 = _ans("23", W16, W16 + " Принято 206 т.", filled_values=FILLED)
    plan, ix = DW.plan_corrections(_doc16(), [a2], "6.1")
    it = DW._pdf_items(plan, ix)[0]
    assert it["filled_note"] == "«<значение по ПОС>» → «206» (из источника ответа: ПОС, том 5.1, стр. 12)"
    assert "206 [◈ подставлено из источника ответа: ПОС, том 5.1, стр. 12 — проверить]" in it["edit_shall_marked"]


# ───────────── п.1: сервер ─────────────
def _srv_project(tmp_path, monkeypatch, answers):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    pp = project_paths("С")
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": answers}, ensure_ascii=False), encoding="utf-8")
    return pp


def test_p1_server_corr_force_writes_answers_and_decisions(tmp_path, monkeypatch):
    import app.gui.server as S
    pp = _srv_project(tmp_path, monkeypatch, [_ans("16", W16, S16)])
    assert S.ROUTES_JSON["corr_force"] is S.api_corr_force
    r = S.api_corr_force({}, {"project": "С", "number": "16", "volume": "6.1", "on": True})
    assert r["ok"] and r["force_apply"] == {"6.1": True}
    data = json.loads(pp["answers"].read_text(encoding="utf-8"))
    assert data["answers"][0]["force_apply"] == {"6.1": True}
    assert not list(pp["answers"].parent.glob("*.tmp"))                      # атомарная запись — без хвостов
    dec = [json.loads(x) for x in pp["decisions"].read_text(encoding="utf-8").splitlines() if x.strip()]
    assert dec[-1]["status"] == "force_apply" and dec[-1]["number"] == "16" and "том 6.1" in dec[-1]["user_answer"]
    # api_answers отдаёт отметку и подставленные значения
    data["answers"][0]["filled_values"] = FILLED
    pp["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    out = S.api_answers({"project": "С"}, None)["answers"][0]
    assert out["force_apply"] == {"6.1": True} and out["filled_values"] == FILLED and out["filled_values_volume"] == {}
    # все тома и снятие
    S.api_corr_force({}, {"project": "С", "number": "16", "volume": "*", "on": True})
    assert json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]["force_apply"] == {"6.1": True, "*": True}
    S.api_corr_force({}, {"project": "С", "number": "16", "volume": "6.1", "on": False})
    S.api_corr_force({}, {"project": "С", "number": "16", "volume": "*", "on": False})
    assert "force_apply" not in json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]
    assert dec[-1] != json.loads(pp["decisions"].read_text(encoding="utf-8").splitlines()[-1])
    with pytest.raises(KeyError):
        S.api_corr_force({}, {"project": "С", "number": "99", "volume": "6.1", "on": True})


def test_p1_server_answer_edit_accepts_force_apply(tmp_path, monkeypatch):
    import app.gui.server as S
    pp = _srv_project(tmp_path, monkeypatch, [_ans("16", W16, S16)])
    called = []
    monkeypatch.setattr("pmoos.pipeline.block1_answers.edit_answer", lambda p, n, f: called.append(f) or {"status": "edited"})
    r = S.api_answer_edit({}, {"project": "С", "number": "16", "fields": {"force_apply": {"6.1": True, "6.2": False}}})
    assert r["ok"] and not called                                            # одни отметки — edit_answer не нужен
    assert json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]["force_apply"] == {"6.1": True}
    r = S.api_answer_edit({}, {"project": "С", "number": "16", "fields": {"edit_shall": S16 + " x", "force_apply": {"6.1": False}}})
    assert r["ok"] and called and "force_apply" not in called[0]              # поле не уходит в edit_answer
    assert "force_apply" not in json.loads(pp["answers"].read_text(encoding="utf-8"))["answers"][0]


def test_p1_preview_corrections_exposes_force_fields(tmp_path, monkeypatch):
    from pmoos.output import docx_writer as DW
    pp, srcs = _project(tmp_path, monkeypatch, [_ans("16", W16, S16, answer_overclaims=True, force_apply={"6.1": True}),
                                                _ans("23", W16, W16 + " Принято 206 т.", filled_values=FILLED)])
    out = DW.preview_corrections("Т", srcs)
    ch = {str(c["number"]): c for c in out["volumes"][0]["changes"]}
    assert ch["16"]["force_apply"] and ch["16"]["forced"] and not ch["16"]["force_failed"] and ch["16"]["mode"] == "replace"
    assert not ch["23"]["force_apply"] and ch["23"]["filled"] == FILLED and ch["23"]["mode"] == "manual"


# ───────────── п.1: интерфейс (JS — node) ─────────────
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


def test_p1_ui_script_parses_and_has_force_checkbox(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    f = tmp_path / "gui.js"
    f.write_text(_js(), encoding="utf-8")
    r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    js = _js()
    assert 'api("corr_force"' in js and 'querySelectorAll("[data-force]")' in js and "filledBox(a)" in js and "forceBox(a)" in js


def test_p1_ui_force_box_and_filled_note_in_node(tmp_path):
    o = _node(tmp_path, _js_functions("phRx", "shallPlaceholders", "placeholderWarn", "forceShall", "forceVolumes", "forceOn", "forcePlaceholders", "forceBox", "filledNote", "filledBox") + r"""
const a = {status: "accepted", edit_shall: "x", target_volumes: ["6.1", "6.2"], volume_edits: {"6.3": {edit_shall: "y"}},
           force_apply: {"6.1": true}, filled_values: [{placeholder: "<номер>", value: "206", source: "ПОС", page: 12}],
           filled_values_volume: {"6.2": [{value: "7", how: "из «было»"}]}};
const box = forceBox(a), fb = filledBox(a);
console.log(JSON.stringify({vols: forceVolumes(a), on61: forceOn(a, "6.1"), on62: forceOn(a, "6.2"),
  star: forceOn({force_apply: {"*": true}}, "6.9"), box, fb,
  rej: forceBox({status: "rejected", edit_shall: "x"}), empty: forceBox({status: "accepted", edit_shall: "", volume_edits: {}}),
  noVols: forceBox({status: "accepted", edit_shall: "x"}), note: filledNote(a.filled_values)}));
""")
    # Старая запись не добавляет том к явно выбранным. Отметку старого решения можно снять.
    assert o["vols"] == ["6.1", "6.2"] and o["on61"] and not o["on62"] and o["star"]
    assert 'data-force="6.1" checked' in o["box"] and 'data-force="6.2" >' in o["box"] and 'data-force="6.3"' not in o["box"]
    old = _node(tmp_path, _js_functions("forceVolumes") + r"""
console.log(JSON.stringify([forceVolumes({volume_edits:{"6.3":{}}}),
  forceVolumes({target_volumes:["6.1"],force_apply:{"6.3":true}})]));
""")
    assert old == [["6.3"], ["6.1", "6.3"]]
    assert "ПРОВЕРЕНО — ВНЕСТИ" in o["box"] and o["rej"] == "" and o["empty"] == ""
    assert 'data-force="*"' in o["noVols"] and "все тома" in o["noVols"]
    assert o["note"] == "«<номер>» → «206» (из источника ответа: ПОС, стр. 12)"
    assert "◈ Программа подставила значения" in o["fb"] and "том 6.2: «7» (из «было»)" in o["fb"]


def test_p1_ui_preview_block_shows_forced_and_checkbox_in_node(tmp_path):
    js = _js()
    sec = re.search(r"^const SEC_RU = .*?;\n", js, re.S | re.M).group(0) + re.search(r"^const SEC_LAT_RX = .*?;\n", js, re.S | re.M).group(0)
    o = _node(tmp_path, sec + _js_functions("ruSec", "diffTokens", "joinWords", "diffWords", "diffHtml", "clipBox",
                                            "phRx", "shallPlaceholders", "placeholderWarn", "filledNote", "previewBlock") + r"""
const forced = previewBlock({volume: "6.1", placed: "ЗАМЕНА", mode: "replace", forced: true, was: "a b", shall: "a c", hint: "⚠ внесено по решению эксперта — косметика"}, []);
const manual = previewBlock({volume: "6.1", placed: "в конец тома", mode: "manual", was: "", shall: "новый", hint: "косметика",
                             filled: [{placeholder: "<x>", value: "206", source: "ПОС"}]}, []);
const failed = previewBlock({volume: "6.2", placed: "в конец тома", mode: "manual", force_apply: true, force_failed: true, was: "a", shall: "b",
                             hint: "отмечено «внести», но замена небезопасна: таблица"}, []);
const plain = previewBlock({volume: "6.1", placed: "ЗАМЕНА", mode: "replace", was: "a", shall: "b"}, []);
console.log(JSON.stringify({forced, manual, failed, plain}));
""")
    assert "⚠ внесено по решению эксперта («Проверено — внести»)" in o["forced"]
    assert 'data-force="6.1" >' in o["manual"] and "Проверено — внести в том 6.1" in o["manual"]
    assert "◈ подставлено программой (проверить): «&lt;x&gt;» → «206» (из источника ответа: ПОС)" in o["manual"]   # esc() экранирует «<»
    assert 'data-force="6.2" checked' in o["failed"] and "внести не удалось" in o["failed"]
    assert "data-force" not in o["plain"] and "по решению эксперта" not in o["plain"]
