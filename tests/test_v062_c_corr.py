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
    # В общем шаблоне п. 5.2, в документе п. 5.3. Сначала проверяем отказ при конфликте.
    rejected, _ = DW.plan_corrections(d, [a], "6.1")
    assert rejected[0]["mode"] == "manual" and "п. 5.3" in rejected[0]["hint"]
    a["edit_location"] = "Том 6.1, п. 5.3"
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


# ───────────────────────── C-03: цитата стоит в томе дословно, а место не берётся ─────────────────────────
# таблица 7.3 тома 6.1 (стр. 107) в томе из PDF: каждая ячейка — отдельная строка
T73 = ["Наименование мероприятия", "Сроки проведения", "Организация, осуществля-", "ющая мониторинг", "Компонент",
       "экосистемы", "Контроль за соблюдением границ отвода земель", "Постоянно", "Ответственное лицо строи-",
       "тельной организации", "Земельные ресурсы", "Контроль периодичности вывоза хоз-бытовых (фекальных) от-", "ходов",
       "Еженедельно", "Ответственное лицо подряд-", "ной организации", "Водная среда, почвы",
       "Контроль состояния передвижной техники и концентраций за-", "грязняющих веществ в выхлопных газах",
       "В соответствии с графиком ТО", "Главный механик строи-", "тельной организации", "Атмосферный воздух"]
H73 = "7.3. Программа производственного экологического контроля"
S73 = "Ежедневно в конце рабочей смены, с записью в журнале производственного экологического контроля"


def _doc_lines(lines):
    from docx import Document
    d = Document()
    for t in lines:
        d.add_paragraph(t)
    return d


def _doc73():
    return _doc_lines(["1. Общие сведения", LONG, LONG, H73, LONG, "Таблица 7.3."] + T73 + [LONG, LONG, "7.4. Плата", LONG])


def test_c03_force_long_table_quote_names_real_reason(DW):
    # «было» — 23 строки-ячейки таблицы, дословно как в томе. На main: «…место в томе не найдено: дословная цитата
    # „было“ в томе не найдена» либо «найдена не дословно (сходство NN %) — примите место или поправьте „было“»
    was = "\n".join(T73)
    a = _ans("24", was, was.replace("Еженедельно", S73), remark="х", answer_overclaims=True,
             edit_location="Том 6.1, п. 7.3, Таблица 7.3", force_apply={"6.1": True})
    plan, _ = DW.plan_corrections(_doc73(), [a], "6.1")
    e = plan[0]
    assert e["mode"] == "manual" and e.get("force_failed") and not e.get("forced")
    h = e["hint"]
    assert h.startswith("отмечено «внести», но замена небезопасна: «было» — фрагмент таблицы (ячейки по строкам, "
                        "строк тома: 23)"), h
    assert "цитата в томе есть дословно" in h and "внести в таблицу вручную" in h
    assert "не найдена" not in h and "сходство" not in h and "примите место" not in h, h
    assert h.count("фрагмент таблицы (ячейки по строкам") == 1, "причина — один раз"
    assert not e.get("candidate")


def test_c03_normal_path_long_table_quote_reason_upfront(DW):
    # без отметки: незавершённая правка сразу называет и вторую причину (раньше — «похожее место в томе: „…“» с
    # обрывком той же таблицы либо ничего; отказ «цитата не найдена» эксперт получал только после «внести»)
    was = "\n".join(T73)
    a = _ans("24", was, was.replace("Еженедельно", S73), remark="х", answer_overclaims=True,
             edit_location="Том 6.1, п. 7.3, Таблица 7.3")
    e = DW.plan_corrections(_doc73(), [a], "6.1")[0][0]
    assert e["mode"] == "manual"
    assert "«было» — фрагмент таблицы (ячейки по строкам, строк тома: 23)" in e["hint"], e["hint"]
    assert "похожее место в томе" not in e["hint"]
    # чистый ответ (ни одной содержательной причины): причина — она же, а не «дословная цитата … не найдена»
    a2 = _ans("25", was, was.replace("Еженедельно", S73), edit_location="Том 6.1, п. 7.3, Таблица 7.3",
              remark="Уточнить программу производственного экологического контроля: периодичность вывоза хоз-бытовых "
                     "отходов и контроль состояния передвижной техники.")
    e2 = DW.plan_corrections(_doc73(), [a2], "6.1")[0][0]
    assert e2["mode"] == "manual" and e2["hint"].startswith("«было» — фрагмент таблицы (ячейки по строкам"), e2["hint"]
    assert not e2.get("candidate")


def test_c03_reason_upfront_for_placeholder_row(DW):
    # «стало» с заглушками вместо значений тома (6.1 №21, 6.2 №44): на main причина только «заглушка…», и после того как
    # эксперт впишет значения и отметит «внести», — «цитата не найдена». Теперь настоящая причина видна сразу
    was = "\n".join(T73)
    shall = was.replace("Еженедельно", "<периодичность вывоза>") + "\nКонтроль уровня шума строительной техники\nЕжемесячно"
    a = _ans("21", was, shall, edit_location="Том 6.1, п. 7.3, Таблица 7.3",
             remark="Уточнить программу производственного экологического контроля: периодичность вывоза хоз-бытовых "
                    "отходов и контроль состояния передвижной техники.")
    e = DW.plan_corrections(_doc73(), [a], "6.1")[0][0]
    assert e["mode"] == "manual"
    assert "«было» — фрагмент таблицы (ячейки по строкам, строк тома: 23)" in e["hint"], e["hint"]


def test_c03_reason_upfront_when_window_found(DW):
    # «было» на 14 строк тома (6.2 №3 — 18, №39 — 15): 11-строчное окно находится со сходством 0,83, но заменить можно
    # только часть — причина видна у ручной строки сразу (по отметке «внести» будет тот же отказ)
    was = "\n".join(T73[6:20])
    shall = was.replace("Еженедельно", "<периодичность вывоза>") + "\nКонтроль уровня шума строительной техники\nЕжемесячно"
    a = _ans("3", was, shall, edit_location="Том 6.1, п. 7.3, Таблица 7.3",
             remark="Уточнить программу производственного экологического контроля: периодичность вывоза хоз-бытовых "
                    "отходов и контроль состояния передвижной техники.")
    e = DW.plan_corrections(_doc73(), [a], "6.1")[0][0]
    assert e["mode"] == "manual"
    assert "«было» — фрагмент таблицы (ячейки по строкам, строк тома: 14)" in e["hint"], e["hint"]
    af = dict(a, answer_overclaims=True, force_apply={"6.1": True})
    ef = DW.plan_corrections(_doc73(), [af], "6.1")[0][0]
    assert ef.get("force_failed") and "строк тома: 14" in ef["hint"], ef["hint"]


def test_c03_long_plain_quote_reason(DW):
    # длинный сплошной текст (не таблица): 13 строк тома подряд — причина про длину, без слова «таблица»
    para = [f"Мероприятие номер {k}: организация сбора и своевременного вывоза образующихся отходов производства и "
            f"потребления с площадки участка работ номер {k} специализированной организацией." for k in range(1, 14)]
    d = _doc_lines(["1. Общие сведения", LONG, "5.4. Мероприятия по обращению с отходами"] + para + [LONG, LONG])
    was = " ".join(para)
    a = _ans("30", was, was.replace("своевременного", "ежедневного"), remark="х", answer_overclaims=True,
             force_apply={"6.1": True})
    e = DW.plan_corrections(d, [a], "6.1")[0][0]
    assert e["mode"] == "manual" and e.get("force_failed")
    assert "есть в томе дословно, но занимает строк тома подряд: 13" in e["hint"], e["hint"]
    assert "не длиннее 11 строк" in e["hint"] and "фрагмент таблицы" not in e["hint"]


def test_c03_absent_quote_keeps_old_reason(DW):
    # цитаты в томе нет — причина прежняя (test_v059_apply::test_p2_was_not_found_forced_row_manual_with_reason)
    a = _ans("8", "Этого предложения в томе нет вовсе, и программа его не найдёт никогда и нигде.",
             "Новая редакция предложения о выбросах.", remark="х", answer_overclaims=True, force_apply={"6.1": True})
    e = DW.plan_corrections(_doc73(), [a], "6.1")[0][0]
    assert e["hint"].startswith("отмечено «внести», но место в томе не найдено: дословная цитата «было» в томе не найдена")
    ix = DW._Index(_doc73())
    assert DW._whole_was_reason(ix, "Этого предложения в томе нет вовсе, и программа его не найдёт никогда и нигде.") == ""
    assert DW._whole_was_reason(ix, "Постоянно") == "", "короткая цитата — без этой причины"


def test_c03_inexact_quote_no_accept_advice_without_candidate(DW):
    # цитата похожа, но не дословна (сходство 50–80 %), кандидата места нет — совет «примите место» не печатается
    base = ("Отходы накапливаются в металлических контейнерах с крышкой на специально оборудованной площадке с твердым "
            "покрытием и вывозятся специализированной организацией по договору на размещение.")
    d = _doc_lines(["1. Общие сведения", LONG, "5.3. Накопление отходов", LONG, base, LONG, LONG])
    was = ("Отходы накапливаются в металлических контейнерах на площадке с покрытием из плит и передаются региональному "
           "оператору по договору на обезвреживание и утилизацию отходов.")
    a = _ans("31", was, was + " Вывоз ежедневный.", remark="х", answer_overclaims=True, force_apply={"6.1": True})
    e = DW.plan_corrections(d, [a], "6.1")[0][0]
    if "не дословно (сходство" in e["hint"]:
        assert not e.get("candidate")
        assert "примите место" not in e["hint"] and "поправьте «было» по тексту тома или внесите вручную" in e["hint"], e["hint"]
    else:                                       # сходство ниже 50 % — прежняя причина «не найдена»
        assert "дословная цитата «было» в томе не найдена" in e["hint"], e["hint"]


def test_c03_table_rows_are_not_running_titles(DW):
    # строка вещества повторяется в таблице выбросов по этапам 6 раз — это не колонтитул; настоящий повтор — остаётся
    row = ["0301 Азота диоксид (Двуокись азота; пероксид азота)", "ПДК м/р 0,20000", "3", "0,3677651", "1,880935"]
    lines = ["3.3. Воздействие на атмосферный воздух", LONG, "Таблица 3.4."]
    for k in range(6):
        lines += [f"Этап {k + 1}: земляные работы и перевозка грузов"] + row + ["Всего веществ: 13", "1,25", "6,41"]
        lines += ["Поле максимальных концентраций и расчетные точки участка", LONG]
    d = _doc_lines(lines)
    ix = DW._Index(d)
    i_row = [i for i, t in enumerate(ix.text) if t == row[0]]
    i_ttl = [i for i, t in enumerate(ix.text) if t.startswith("Поле максимальных концентраций")]
    assert len(i_row) == 6 and not (set(i_row) & ix.noise), "строка таблицы веществ не должна считаться колонтитулом"
    assert len(i_ttl) == 6 and set(i_ttl) <= ix.noise, "обычная повторяющаяся строка — по-прежнему «шум»"
    assert DW._table_line("ИТОГО отхода на объекте:") and DW._table_line("Лом и отходы (4 61 010 01 20 5)")
    assert not DW._table_line("2045 год по данным расчёта") and not DW._table_line("Итоговая оценка воздействия")
    # цитата строки таблицы теперь находится — и честно уходит вручную как фрагмент таблицы (на main: «не найдена»)
    a = _ans("40", " ".join(row), " ".join(row).replace("1,880935", "1,990000"), remark="х", answer_overclaims=True,
             force_apply={"6.1": True})
    e = DW.plan_corrections(d, [a], "6.1")[0][0]
    assert e["mode"] == "manual" and "фрагмент таблицы" in e["hint"] and "не найдена" not in e["hint"], e["hint"]


def test_c03_word_table_cells_are_not_running_titles(DW):
    # том с таблицами Word: одно и то же название вещества в ячейках шести таблиц — не колонтитул
    from docx import Document
    name = "Керосин (Керосин прямой перегонки; керосин дезодорированный)"
    d = Document()
    d.add_paragraph("3.3. Воздействие на атмосферный воздух")
    d.add_paragraph(LONG)
    for k in range(6):
        d.add_paragraph(f"Таблица 3.{k + 4}. Перечень загрязняющих веществ, этап {k + 1}")
        t = d.add_table(rows=2, cols=3)
        for c, v in enumerate(("Код", "Наименование вещества", "Выброс, т/год")):
            t.cell(0, c).text = v
        for c, v in enumerate(("2732", name, f"0,5{k}")):
            t.cell(1, c).text = v
        d.add_paragraph(LONG)
    ix = DW._Index(d)
    idx = [i for i, t in enumerate(ix.text) if t == name]
    assert len(idx) == 6 and not (set(idx) & ix.noise)
    i, k, s = ix.find(name, set())
    assert i in idx and s >= 0.99


def test_c03_reason_when_quote_runs_over_repeated_lines(DW):
    # короткая цитата (до 11 строк) дословно в томе, но по строке, принятой за колонтитул: причина называет это
    ttl = "Расчетные точки на границе жилой застройки участка"
    lines = ["8. Шум", LONG]
    for k in range(6):
        lines += [ttl, f"Уровень звука в расчетной точке номер {k + 1} не превышает допустимых значений для дневного времени."]
        lines += [LONG]
    d = _doc_lines(lines)
    ix = DW._Index(d)
    was = ttl + " Уровень звука в расчетной точке номер 3 не превышает допустимых значений для дневного времени."
    why = DW._whole_was_reason(ix, was)
    assert why.startswith("«было» есть в томе дословно, но часть его строк повторяется в томе пять и более раз"), why
    assert "; " not in why, "причина — одной частью"
    a = _ans("41", was, was.replace("дневного", "дневного и ночного"), remark="х", answer_overclaims=True,
             force_apply={"6.1": True})
    e = DW.plan_corrections(d, [a], "6.1")[0][0]
    assert e.get("force_failed") and "повторяется в томе пять и более раз" in e["hint"] and "не найдена" not in e["hint"], e["hint"]


# ───────────────────────── C-02: «было» / «стало» не обрезаются молча ─────────────────────────
def test_c02_manual_file_keeps_whole_was_and_shall(DW):
    # «было» — 46 строк таблицы (больше 1000 знаков) + хвост; на main в «_РУЧНЫЕ_ПРАВКИ» оставались первые 600 знаков
    from docx import Document
    tail = "КОНЕЦ-ЦИТАТЫ-БЫЛО"
    was = "\n".join(T73 * 2) + "\n" + tail
    shall = "\n".join(x.replace("Еженедельно", S73) for x in T73 * 4) + "\nКОНЕЦ-ТЕКСТА-СТАЛО"
    assert len(was) > 1000 and len(shall) > 2000
    a = _ans("24", was, shall, remark="х", answer_overclaims=True, edit_location="Том 6.1, п. 7.3, Таблица 7.3",
             calc_task="Пересчитать таблицу. " * 60 + "КОНЕЦ-ЗАДАНИЯ")
    d = _doc73()
    plan, ix = DW.plan_corrections(d, [a], "6.1")
    assert plan[0]["mode"] == "manual"
    aux = Document()
    DW._apply_plan(d, plan, ix, aux_doc=aux)
    text = "\n".join(p.text for p in aux.paragraphs)
    assert tail in text, "«было» в ручном файле должно быть целиком"
    assert "КОНЕЦ-ТЕКСТА-СТАЛО" in text and "КОНЕЦ-ЗАДАНИЯ" in text
    i_was, i_shall = text.index("БЫЛО: "), text.index("СТАЛО: ")
    assert i_was < text.index(tail) < i_shall


def _pdf(tmp_path, lines):
    import fitz
    d = fitz.open()
    d.new_page().insert_text((72, 80), "Title page", fontsize=11)
    p = d.new_page()
    for k, ln in enumerate(lines):
        p.insert_text((72, 80 + 18 * k), ln, fontsize=11)
    src = tmp_path / "vol.pdf"
    d.save(str(src))
    d.close()
    return src


def _notes(path):
    import fitz
    out = []
    with fitz.open(str(path)) as d:
        for pg in d:
            for an in pg.annots() or []:
                if an.type[1] == "Text":
                    out.append((an.info.get("content") or "", an.rect, pg.rect))
    return out


def test_c02_pdf_note_whole_text_up_to_new_limits(tmp_path):
    # «стало» 3000 знаков и «было» 1400 — в выноске целиком (на main: 1300 и 400 без пометки)
    from pmoos.output import pdf_patch as PP
    src = _pdf(tmp_path, ["5.1 Waste types and amounts", "Waste is collected in containers and removed by a licensed company"])
    was = "Waste is collected in containers and removed by a licensed company " + "old text " * 148 + "WAS-END"
    shall = "Waste is collected in closed containers " + "new text " * 325 + "SHALL-END"
    assert 1300 < len(was) <= PP.NOTE_WAS_MAX and 2900 < len(shall) <= PP.NOTE_SHALL_MAX
    out = tmp_path / "o.pdf"
    rep = PP.annotate_pdf(src, [{"number": "5", "edit_was": was, "edit_shall": shall, "edit_location": "Том 6.1, п. 5.1",
                                 "warn": "ответ помечен «ПРАВКА НЕ ЗАВЕРШЕНА»"}], out)
    notes = _notes(out)
    assert len(notes) == 1 and rep["rows"][0]["number"] == "5"
    c = notes[0][0]
    assert "WAS-END" in c and c.rstrip().endswith("SHALL-END") and "обрезано" not in c


def test_c02_pdf_note_cut_is_marked_and_stays_on_page(tmp_path):
    # длиннее пределов — обрезка с пометкой, где полный текст; значок выноски на странице; файл не раздувается
    from pmoos.output import pdf_patch as PP
    src = _pdf(tmp_path, ["5.1 Waste types and amounts", "Waste is collected in containers and removed by a licensed company"])
    was = "Waste is collected in containers and removed by a licensed company " + "old text " * 400 + "WAS-END"
    shall = "Waste is collected in closed containers " + "new text " * 900 + "SHALL-END"
    items = [{"number": "5", "edit_was": was, "edit_shall": shall, "edit_location": "Том 6.1, п. 5.1", "warn": "проверить"},
             {"number": "6", "edit_was": "", "edit_shall": shall, "edit_location": "Том 6.1, п. 9.9 (нет такого)", "warn": "x"},
             {"number": "7", "edit_was": was, "edit_shall": shall, "edit_location": "Том 6.1, п. 5.1", "applied": True,
              "forced": True, "warn": "внесено по решению эксперта"}]
    out = tmp_path / "o.pdf"
    PP.annotate_pdf(src, items, out)
    notes = _notes(out)
    assert len(notes) == 3
    mark_manual, mark_applied = "[обрезано — полный текст в файле ручных правок]", "[обрезано — полный текст в таблице изменений]"
    by = {re.search(r"№(\d+)", c).group(1): c for c, _r, _p in notes}
    assert by["5"].count(mark_manual) == 2 and by["5"].rstrip().endswith(mark_manual)      # и «было», и «стало»
    assert by["6"].count(mark_manual) == 1
    assert by["7"].count(mark_applied) == 2 and mark_manual not in by["7"]
    assert all("WAS-END" not in c and "SHALL-END" not in c for c in by.values())
    for c, rect, page in notes:
        assert len(c) < PP.NOTE_WAS_MAX + PP.NOTE_SHALL_MAX + 2500
        assert page.x0 <= rect.x0 and rect.x1 <= page.x1 and page.y0 <= rect.y0 and rect.y1 <= page.y1, (rect, page)
    # текст выноски лежит в PDF строкой UTF-16 в шестнадцатеричной записи — около 4 байт на знак, не больше
    assert out.stat().st_size - src.stat().st_size < 5 * sum(len(c) for c, _r, _p in notes) + 5000, "файл раздут"
    assert PP._cut_note("абв", 10) == "абв" and PP._cut_note("", 10) == "" and PP._cut_note(None, 10) == ""
