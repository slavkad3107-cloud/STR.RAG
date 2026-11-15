# -*- coding: utf-8 -*-
"""v0.62, аудит «потерянные и испорченные таблицы» (линза C) — корректировка томов.

C-01  замена, которая захватывает больше одной ячейки таблицы Word (название + код, абзац + шапка), не выполняется ни
      в обычном пути, ни по «Проверено — внести»: вручную с причиной «…захватывает несколько ячеек…»; замена внутри
      одной ячейки — как раньше; финал-проверка не пишет «✓ заменено», если текст соседних ячеек всё же стёрт.
C-03  «Проверено — внести»: цитата «было» дословно стоит в томе, но длиннее окна поиска (таблица по ячейкам) или
      идёт по строкам, принятым за колонтитул, — причина отказа называет это, а не «цитата не найдена» / «сходство 54 %»;
      строки таблиц (код вещества, код ФККО, соседи-числа) колонтитулом не считаются.
C-02  «_РУЧНЫЕ_ПРАВКИ»: «было» не обрезается; выноска PDF: пределы выше, обрезка — с пометкой.
Синтетика на строках томов Опочки; настоящие данные — _проверка_ОПОЧКА/АУДИТ_v062/C_таблицы (ИСПРАВЛЕНИЯ.md)."""
from __future__ import annotations

import re

import pytest

LONG = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома. "
REM_W = ("В таблице отходов для отхода «Лом кирпичной кладки от сноса и разборки зданий» не указан вид обращения; "
         "уточнить для лома кирпичной кладки.")
WASTE = [("№ п.п.", "Наименование отхода", "Код по ФККО", "Класс опасности", "Количество, м3", "Количество, т"),
         ("9", "Отходы корчевания пней (вид обращения – размещение)", "1 52 110 02 21 5", "5", "70,08", "63,08"),
         ("10", "Лом кирпичной кладки от сноса и разборки зданий", "8 12 201 01 20 5", "5", "3,32", "6,56"),
         ("", "Итого:", "", "", "62761,997", "105172,219")]


@pytest.fixture
def DW(monkeypatch):
    from pmoos.output import docx_writer as DW
    monkeypatch.setattr(DW, "_PLAN_PROJECT", {"name": ""})
    return DW


def _ans(n, was, shall, **kw):
    a = {"number": n, "status": "accepted", "edit_was": was, "edit_shall": shall, "attachments": [], "remark": REM_W,
         "edit_location": "Том 6.1, п. 5.2", "unsupported_entities_shall": [], "target_volumes": ["6.1"]}
    a.update(kw)
    return a


def _doc_table(rows=WASTE, lead="Перечень отходов с описанием классов опасности представлен в таблице 5.10:"):
    from docx import Document
    d = Document()
    d.add_paragraph("5.2. Оценка класса опасности отходов проектируемого объекта на период реконструкции")
    d.add_paragraph(LONG)
    d.add_paragraph(lead)
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    d.add_paragraph(LONG)
    d.add_paragraph(LONG)
    return d


def _cells(d):
    return [[c.text for c in r.cells] for t in d.tables for r in t.rows]


def _apply(DW, d, answers, tmp_path, name="out.docx"):
    from docx import Document
    plan, ix = DW.plan_corrections(d, answers, "6.1")
    DW._apply_plan(d, plan, ix, aux_doc=Document())
    DW.repair_structure(d)
    out = tmp_path / name
    d.save(str(out))
    return plan, Document(str(out)), out


# ───────────────────────── C-01: ячейки таблицы Word ─────────────────────────
def test_c01_two_cells_normal_path_stays_manual(DW, tmp_path):
    # «было» = название + код ФККО (две ячейки). На main: «✓ заменено», графа «Код по ФККО» пустая
    d = _doc_table()
    before = _cells(d)
    a = _ans("911", "Лом кирпичной кладки от сноса и разборки зданий 8 12 201 01 20 5",
             "Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение) 8 12 201 01 20 5")
    plan, d2, out = _apply(DW, d, [a], tmp_path)
    e = plan[0]
    assert e["mode"] == "manual", e.get("hint")
    assert "фрагмент таблицы" in e["hint"] and "несколько ячеек" in e["hint"] and "вручную" in e["hint"], e["hint"]
    assert _cells(d2) == before, "таблица не должна измениться"
    rows = DW.verify_corrected(out, plan, None)
    assert not rows[0]["status"].startswith("✓")


def test_c01_two_cells_as_ai_sees_table_with_pipes(DW, tmp_path):
    # тот же случай в виде, в каком ИИ видит таблицу DOCX во фрагменте («ячейка | ячейка»)
    d = _doc_table()
    before = _cells(d)
    a = _ans("912", "Лом кирпичной кладки от сноса и разборки зданий | 8 12 201 01 20 5",
             "Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение) | 8 12 201 01 20 5")
    plan, d2, _ = _apply(DW, d, [a], tmp_path)
    assert plan[0]["mode"] == "manual" and "несколько ячеек" in plan[0]["hint"], plan[0].get("hint")
    assert _cells(d2) == before


def test_c01_text_and_header_row_stays_manual(DW, tmp_path):
    # «было» = абзац над таблицей + шапка таблицы. На main: шапка стиралась, «✓ заменено»
    lead = "Требования к плодородному слою почв, подлежащих снятию при производстве земляных работ, представлены в таблице:"
    rows = [("Показатель", "Характеристика плодородного и потенциально плодородного слоя почв"),
            ("Массовая доля гумуса, %", "в нижней границе плодородного слоя - не менее 2 %"),
            ("pH (водн.), ед. pH", "от 5,5 до 8,2")]
    d = _doc_table(rows, lead)
    before = _cells(d)
    a = _ans("914", lead + " Показатель Характеристика плодородного и потенциально плодородного слоя почв",
             "Требования к плодородному слою почв, подлежащих снятию при производстве земляных работ, приняты по "
             "ГОСТ 17.5.3.06-85 и представлены в таблице ниже.",
             remark="Требования к плодородному слою почв, подлежащих снятию при производстве земляных работ: уточнить "
                    "показатели и характеристики плодородного слоя.")
    plan, d2, _ = _apply(DW, d, [a], tmp_path)
    e = plan[0]
    assert e["mode"] == "manual", e.get("hint")
    assert "текст вне таблицы и ячейку таблицы" in e["hint"], e["hint"]
    assert _cells(d2) == before, "шапка таблицы не должна стереться"


def test_c01_force_two_cells_refused_with_reason(DW, tmp_path):
    # «Проверено — внести»: структурная защита держит и по решению эксперта
    d = _doc_table()
    before = _cells(d)
    a = _ans("902", "Лом кирпичной кладки от сноса и разборки зданий 8 12 201 01 20 5",
             "Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение) 8 12 201 01 20 5",
             remark="х", answer_overclaims=True, force_apply={"6.1": True})
    plan, d2, _ = _apply(DW, d, [a], tmp_path)
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    assert e["hint"].startswith("отмечено «внести», но замена небезопасна: ") and "несколько ячеек" in e["hint"], e["hint"]
    assert _cells(d2) == before


def test_c01_single_cell_replaced_as_before(DW, tmp_path):
    # одна ячейка целиком — обычная замена, соседние ячейки строки целы
    d = _doc_table()
    a = _ans("901", "Лом кирпичной кладки от сноса и разборки зданий",
             "Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение)",
             remark="х", answer_overclaims=True, force_apply={"6.1": True})
    plan, d2, _ = _apply(DW, d, [a], tmp_path)
    assert plan[0]["mode"] == "replace" and plan[0].get("forced"), plan[0].get("hint")
    row = _cells(d2)[2]
    assert row[1].startswith("Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение)")
    assert row[0] == "10" and row[2:] == ["8 12 201 01 20 5", "5", "3,32", "6,56"]
    assert not plan[0].get("cells_glued")


def test_c01_two_paragraphs_of_one_cell_replaced(DW, tmp_path):
    # два абзаца ОДНОЙ ячейки — это не «несколько ячеек»: замена разрешена
    from docx import Document
    d = Document()
    d.add_paragraph("5.3. Характеристика временного накопления отходов")
    d.add_paragraph(LONG)
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Место накопления"
    t.cell(0, 1).text = "Описание"
    t.cell(1, 0).text = "Площадка № 1"
    t.cell(1, 1).text = "Отходы накапливаются в металлических контейнерах с крышкой на площадке с твердым покрытием"
    t.cell(1, 1).add_paragraph("и вывозятся специализированной организацией по договору на размещение.")
    d.add_paragraph(LONG)
    was = ("Отходы накапливаются в металлических контейнерах с крышкой на площадке с твердым покрытием и вывозятся "
           "специализированной организацией по договору на размещение.")
    a = _ans("903", was, was.replace("по договору на размещение", "по договору на размещение на полигоне ТБО"),
             remark="х", answer_overclaims=True, force_apply={"6.1": True})
    plan, d2, _ = _apply(DW, d, [a], tmp_path)
    assert plan[0]["mode"] == "replace", plan[0].get("hint")
    assert "на полигоне ТБО" in _cells(d2)[1][1] and _cells(d2)[1][0] == "Площадка № 1"


def test_c01_verify_reports_glued_cells(DW, tmp_path):
    # страховка: если окно из разных ячеек всё же дошло до записи (в обход защиты), финал-проверка не пишет «✓»
    from docx import Document
    d = _doc_table()
    ix = DW._Index(d)
    i = next(j for j, t in enumerate(ix.text) if t == "Лом кирпичной кладки от сноса и разборки зданий")
    assert ix.text[i + 1] == "8 12 201 01 20 5"
    e = {"number": "77", "mode": "replace", "idx": i, "k": 2, "score": 1.0, "is_table": False, "via": "",
         "was": "Лом кирпичной кладки от сноса и разборки зданий 8 12 201 01 20 5", "location": "п. 5.2",
         "shall": "Лом кирпичной кладки от сноса и разборки зданий (вид обращения – размещение) 8 12 201 01 20 5",
         "par_text": "Лом кирпичной кладки", "attachments": []}
    DW._apply_plan(d, [e], ix, aux_doc=Document())
    DW.repair_structure(d)
    out = tmp_path / "glued.docx"
    d.save(str(out))
    assert e.get("cells_glued") == ["8 12 201 01 20 5"]
    row = DW.verify_corrected(out, [e], None)[0]
    assert row["status"].startswith("⚠") and "опустели ячейки" in row["status"], row["status"]
    assert "8 12 201 01 20 5" in row["note"]


def test_c01_index_cell_paths(DW):
    d = _doc_table()
    ix = DW._Index(d)
    assert len(ix.cell) == len(ix.pars)
    body = [c for c, t in zip(ix.cell, ix.text) if t.startswith("5.2.") or t == LONG]
    assert body and all(c == "" for c in body)
    in_tab = [c for c, t in zip(ix.cell, ix.text) if t in ("10", "8 12 201 01 20 5")]
    assert len(in_tab) == 2 and all(in_tab) and in_tab[0] != in_tab[1]
