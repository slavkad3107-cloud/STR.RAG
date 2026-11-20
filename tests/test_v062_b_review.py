# -*- coding: utf-8 -*-
"""v0.62, доработка ветки v062-B по независимой проверке R_B (R-01 … R-07 и _PK_AT_RX).

R-01 «от» слитно с датой/номером («№7⏎от14.11.2023г.» — 70 мест в базе Опочки), «исх./за/рег./вх.» между датой и номером
     («от 22.08.2022 исх. № 2387», «от 05.03.2021 за № 12-47/9678») — настоящая запись, не «дата не подтверждена».
R-02 «по справочнику программы … утратил силу» — только для того же акта: номер целиком («№ 536/пр»), совместимый орган.
R-03 пометка B-09 у самого норматива во всех сдаточных (mark_text), в теле тома — нет.
R-05 метка даты/шифра не вытесняет прежнюю причину «правка не завершена» и печатается в ней одной записью.
R-06 U+FEFF (невидимый BOM) — не «арабское письмо».
R-07 длинный сбойный ответ ИИ — ограничены только дорогие проверки (короткие номера, записи, токены), не молча; сбой
     строки генерации — в журнал (допроверка — test_v062_b_review2.py).
_PK_AT_RX — то же множество совпадений без перебора на «1» + тысячи пробелов."""
from __future__ import annotations

import re
import time

import pytest


# ───────────── R-01 ─────────────
AI7 = "Задание на проектирование — приложение № 1 к дополнительному соглашению № 7 от 14.11.2023."


@pytest.mark.parametrize("src", [
    "к дополнительному соглашению №7\nот14.11.2023г. к государственному контракту",          # как на титуле тома 6.1
    "к дополнительному соглашению №7\nот 14.11.2023г. к государственному контракту",
    "дополнительное соглашение № 7 от14.11.2023",
    "дополнительное соглашение №7от 14.11.2023",
    "дополнительное соглашение от 14.11.2023г.№7",
])
def test_r01_glued_ot(src):
    from pmoos.output import docx_writer as DW
    assert DW._novel_entities(AI7, src) == []


@pytest.mark.parametrize("ai,src", [
    ("Получен ответ ПАО «Ростелеком» на запрос ГБУ ПО «Псковавтодор» № 2387 от 22.08.2022.",
     "ПАО «Ростелеком», ГБУ ПО «Псковавтодор». На Ваш запрос от 22.08.2022 исх. № 2387 сообщаем"),
    ("Согласно письму Минприроды Псковской области № 12-47/9678 от 05.03.2021 участок вне ООПТ.",
     "письмо Минприроды Псковской области от 05.03.2021 за № 12-47/9678"),
    ("Согласно письму Минприроды Псковской области от 05.03.2021 № 12-47/9678 участок вне ООПТ.",
     "письмо Минприроды Псковской области от 05.03.2021 рег. № 12-47/9678"),
    ("Согласно письму Минприроды Псковской области № 12-47/9678 от 5 марта 2021 г. участок вне ООПТ.",
     "письмо Минприроды Псковской области от 5 марта 2021 года за № 12-47/9678"),
])
def test_r01_between_words(ai, src):
    from pmoos.output import docx_writer as DW
    assert DW._novel_entities(ai, src) == [], (ai, src)


def test_r01_foreign_date_still_flagged():
    from pmoos.output import docx_writer as DW
    src = ("8. № АК-40/12-25 от 04.12.2025 года Сведения о климатических характеристиках Псковский ЦГМС № 7794. "
           "9. № АК-41/12-25 от 04.12.2025 года Сведения о фоновых концентрациях Псковский ЦГМС № 7795 04.12.2025")
    for n in ("7794", "7795"):
        assert DW._novel_entities(f"по данным справки Псковского ЦГМС № {n} от 04.12.2025", src) == \
            [f"№ {n} от 04.12.2025 (дата не подтверждена)"]


# ───────────── R-02 ─────────────
@pytest.fixture
def REG(monkeypatch):
    from pmoos.normatives import engine
    items = [
        {"id": "Приказ Минприроды России № 50", "status": "cancelled", "replaced_by": "приказ № 1", "title": "x"},
        {"id": "ПП РФ № 17", "date": "11.01.2005", "status": "cancelled", "replaced_by": "ПП РФ № 1", "title": "x"},
        {"id": "ПП РФ № 384", "status": "cancelled", "replaced_by": "ПП РФ № 1", "title": "x"},
        {"id": "Приказ Минприроды России № 1029", "status": "cancelled", "replaced_by": "приказ № 1", "title": "x"},
        {"id": "Приказ Минприроды России № 536", "status": "replaced", "replaced_by": "приказ № 158", "title": "x"},
        {"id": "Приказ Минсельхоза России № 552", "date": "13.12.2016", "status": "replaced",
         "replaced_by": "Приказ Росрыболовства от 26.05.2025 № 296", "title": "x"},
        {"id": "ПП РФ № 913", "date": "13.09.2016", "status": "replaced", "replaced_by": "Распоряжение № 2409-р", "title": "x"},
        {"id": "ПП РФ № 274", "date": "01.03.2022", "status": "cancelled", "replaced_by": "ставки на текущий год", "title": "x"},
        {"id": "СП 42.13330.2016", "status": "replaced", "replaced_by": "СП 42.13330.2026", "title": "x"},
    ]
    reg = {engine._key(it["id"]): it for it in items}
    monkeypatch.setattr(engine, "_registry", lambda: reg)
    monkeypatch.setattr(engine, "_canon_index", lambda: {engine._canon(it["id"]): it for it in items})
    return reg


@pytest.mark.parametrize("text", [
    "Учёт ЧС ведётся по приказу МЧС России № 50.",
    "Границы утверждены постановлением Администрации Себежского района № 17.",
    "Порядок установлен постановлением Администрации Псковской области № 384.",
    "Классификация работ — по приказу Минтранса России № 1029.",
    "Нормы — по приказу Минстроя России № 536/пр.",
    "Постановление Правительства Псковской области № 913 от 13.09.2016.",
    "Сведения — в письме Минприроды России № 50.",
])
def test_r02_foreign_act_not_stale(REG, text):
    from pmoos.output.docx_writer import stale_normatives
    assert stale_normatives(text) == [], text


@pytest.mark.parametrize("text,id_", [
    ("Компенсационные выплаты рассчитываются в соответствии с постановлениями Правительства РФ от 13 сентября 2016 г. "
     "№ 913, от 29 июня 2018 г. № 758 и от 01 марта 2022 г. № 274.", "ПП РФ № 913"),
    ("доп. коэффициент (1,19 согласно постановлению Правительства РФ от 01 марта 2022 г. № 274)", "ПП РФ № 274"),
    ("Методика: СП 42.13330.2016.", "СП 42.13330.2016"),
    ("Ущерб рассчитан по приказу Минсельхоза России от 13.12.2016 № 552.", "Приказ Минсельхоза России № 552"),
    ("Ставки — по ПП РФ № 913.", "ПП РФ № 913"),
])
def test_r02_same_act_still_stale(REG, text, id_):
    from pmoos.output.docx_writer import stale_normatives
    assert any(n.startswith(id_) for _r, n in stale_normatives(text)), (text, stale_normatives(text))


# ───────────── R-03 ─────────────
def test_r03_stale_mark_in_deliverables_not_in_volume(REG):
    from pmoos.output.answers_table import mark_text
    t = "Удельный норматив образования смета — по приложению 11 СП 42.13330.2016."
    m = mark_text(t, {"number": "50", "status": "accepted"})
    assert "СП 42.13330.2016 [⚠ по справочнику программы заменён СП 42.13330.2026 — проверить]" in m or \
        "СП 42.13330.2016 [⚠ по справочнику программы заменён на СП 42.13330.2026 — проверить]" in m, m
    assert mark_text(m, {"number": "50", "status": "accepted"}) == m            # повторно не ставится


def test_r03_card_field(REG):
    import importlib
    srv = importlib.import_module("app.gui.server")
    notes = srv._stale_notes({"number": "21", "calc_task": "Методика: СП 42.13330.2016."})
    assert notes and notes[0].startswith("⚠ ПО СПРАВОЧНИКУ ПРОГРАММЫ: СП 42.13330.2016 заменён")


# ───────────── R-05 ─────────────
def test_r05_soft_label_does_not_displace_reason():
    from pmoos.pipeline import block1_answers as BA
    soft = "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)"
    assert BA._b_soft_records([soft, "ст. 87"]) == ["116-25С-ИЭИ"]
    assert BA._b_soft_join("внести в «стало» то, что ответ называет сделанным", ["116-25С-ИЭИ"]) == \
        "внести в «стало» то, что ответ называет сделанным; уточнить по оригиналу документа: 116-25С-ИЭИ"
    assert BA._b_soft_join("", ["№ 7794 от 04.12.2025"]) == "уточнить по оригиналу документа: № 7794 от 04.12.2025"
    a = {"number": "37", "edit_was": "Актуальные письма приведены в приложении 6.", "was_verified": True,
         "edit_shall": "Актуальные письма — технический отчёт 116-25С-ИЭИ.",
         "answer": "Включены актуальные ответы уполномоченных органов Министерства природных ресурсов.",
         "unsupported_entities_shall": [soft], "remark": "Актуализировать письма."}
    r = BA.not_ready_reason(a)
    assert r.count("116-25С-ИЭИ") == 1 and "шифр документа не подтверждён" not in r, r
    assert r.endswith("уточнить по оригиналу документа: 116-25С-ИЭИ"), r


# ───────────── R-06 ─────────────
def test_r06_bom_not_foreign():
    from pmoos.output.docx_writer import foreign_script
    assert foreign_script("Расчёт﻿ выполнен") == []
    assert foreign_script("ﻼ") == ["арабское письмо: «ﻼ»"]


# ───────────── R-07 ─────────────
def test_r07_long_garbage_generation_limited(monkeypatch, capsys):
    from pmoos.pipeline import section_gen as G
    text = "\n".join(f"Письмо № {i}-{i % 97}/р от {1 + i % 28}.0{1 + i % 9}.20{10 + i % 15} ООО «Фирма{i}»" for i in range(3000))
    t0 = time.time()
    out = G.mark_unsupported_requisites(text, "контекст", pages={("f.pdf", 1): ["x"]})
    assert time.time() - t0 < 10
    assert out.endswith(G._B10_PARTIAL) and "◈ ПРОВЕРИТЬ: реквизиты в части текста не проверены" in out
    # сбой проверки строки — в журнал, не молча
    from pmoos.output import docx_writer as DW

    def boom(*_a, **_k):
        raise ValueError("проба")
    monkeypatch.setattr(DW, "_novel_entities", boom)
    G.mark_unsupported_requisites("Справка № 1 от 01.01.2020.", "контекст", pages={("f.pdf", 1): ["x"]})
    assert "[gen] сторож реквизитов" in capsys.readouterr().out


# ───────────── _PK_AT_RX ─────────────
def test_pk_at_rx_linear_and_same():
    from pmoos.pipeline import section_gen as G
    for t in ("1" + " " * 40000, ("1" + " " * 300) * 130, "№ 1" + " " * 4000 + "от"):
        t0 = time.time()
        list(G._PK_AT_RX.finditer(t))
        assert time.time() - t0 < 2
    for t, want in (("для 2-го пускового комплекса", "2"), ("1 пусковой комплекс", "1"), ("ПК 3 – 7,3 км", "3"),
                    ("II пускового", "II"), ("ПК 1-3", None), ("3 - м пусковом", "3")):
        got = [next(g for g in m.groups() if g) for m in G._PK_AT_RX.finditer(t)]
        assert (got[:1] == [want]) if want else got == [], (t, got)


def test_r07_long_answer_text_limited():
    """Перепроверка ответа: сбойное «стало» из тысяч записей — дорогие проверки ограничены, сработавший предел — пометка."""
    from pmoos.output import docx_writer as DW
    t = "\n".join(f"Письмо № {i}-{i % 97}/р от {1 + i % 28}.0{1 + i % 9}.20{10 + i % 15} ООО «Фирма{i}»" for i in range(3000))
    t0 = time.time()
    ents = DW._novel_entities(t, "замечание")
    assert time.time() - t0 < 20 and DW.B_LONG_LABEL in ents
    assert DW.B_LONG_LABEL not in DW._novel_entities("Письмо № 1 от 01.01.2020.", "замечание")


def test_r07_limits_not_silent():
    """Обычная проверка нормативов — без предела (как в main): 15 неподтверждённых СП названы все, пометки «не проверены»
    нет; предел дорогих проверок (короткие номера «№ N») — не молча: сущность-пометка; в генерации она переходит в общую
    пометку подраздела, а не в «реквизит «…» не найден»."""
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import section_gen as G
    t = "Учтены: " + ", ".join(f"СП {100 + i}.13330.20{10 + i}" for i in range(15)) + "."
    assert len(DW._new_refs(t, "")) == 15
    ents = DW._novel_entities(t, "замечание")
    assert len(ents) == 15 and DW.B_LONG_LABEL not in ents
    many = "Учтены: " + "; ".join(f"справка № {1000 + i} от 0{1 + i % 9}.03.2021" for i in range(450)) + "."
    assert DW.B_LONG_LABEL in DW._novel_entities(many, "замечание")
    out = G.mark_unsupported_requisites(many, "контекст", pages={("f.pdf", 1): ["x"]})
    assert out.endswith(G._B10_PARTIAL) and "«реквизиты в части текста" not in out, out[-300:]


# ───────────── R-04 ─────────────
def test_r04_card_soft_line(tmp_path):
    """Карточка: «дата/шифр не подтверждены» — своя строка, не под «возможна выдумка ИИ» (функции index.html — в node)."""
    import json
    import shutil
    import subprocess
    from pathlib import Path
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен — проверка интерфейса на JS пропущена")
    html = (Path(__file__).resolve().parent.parent / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    code = "".join(re.search(r"^" + re.escape(h) + r".*\n", html, re.M).group(0)
                   for h in ("const B_SOFT_RX = ", "function bHard(", "function bSoft("))
    code += """
const a = {unsupported_entities: ["№ 7794 от 04.12.2025 (дата не подтверждена)", "ООО «Х»",
  "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)"],
  unsupported_entities_att: ["№ 273 от 20.06.2017 (дата акта не подтверждена)", "№ 7794 от 04.12.2025 (дата не подтверждена)"]};
console.log(JSON.stringify({hard: bHard(a.unsupported_entities), soft: bSoft(a), att: bHard(a.unsupported_entities_att)}));
"""
    f = tmp_path / "t.js"
    f.write_text(code, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]
    o = json.loads(r.stdout)
    assert o["hard"] == ["ООО «Х»"] and o["att"] == []
    assert o["soft"] == ["№ 7794 от 04.12.2025 (дата не подтверждена)",
                         "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)",
                         "№ 273 от 20.06.2017 (дата акта не подтверждена)"]
    assert "Номер есть в источниках, но не подтверждена дата (или шифр) документа" in html
    assert "${bHard(a.unsupported_entities).length ?" in html and "(a.stale_notes||[]).length" in html
