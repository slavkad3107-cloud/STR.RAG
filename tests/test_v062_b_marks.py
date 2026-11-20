# -*- coding: utf-8 -*-
"""v0.62, ветка v062-B — допроверка R_B (ДОПРОВЕРКА.md, п. 2–4) и итоговая проверка (R_ИТОГ: R-F-04, R-F-06): пометки.

2. «Правительство» — Правительство РФ только с «РФ / Российской Федерации / России» рядом («Правительства
   Санкт-Петербурга № 274», «Правительства Москвы № 913» — не акты справочника).
3. Упоминание-история «(ранее СНиП 2.07.01-89)», «взамен …», «… заменён» — не устаревшая ссылка.
4. Пометка «по справочнику программы …» — у вхождения, которое нашла проверка, а не у каждого вхождения номера.
R-F-04. Пометка шифра (B-07) не разрывает имя файла «116-25С-ИЭИ.pdf».
R-F-06. «Нет в источниках» и «заменён по справочнику программы» у одного норматива — видны обе причины."""
from __future__ import annotations

import pytest


# ───────────── 2–4. B-09 ─────────────
@pytest.fixture
def REG(monkeypatch):
    from pmoos.normatives import engine
    items = [
        {"id": "ПП РФ № 913", "date": "13.09.2016", "status": "replaced", "replaced_by": "Распоряжение № 2409-р", "title": "x"},
        {"id": "ПП РФ № 274", "date": "01.03.2022", "status": "cancelled", "replaced_by": "ставки на текущий год", "title": "x"},
        {"id": "ПП РФ № 384", "status": "cancelled", "replaced_by": "ПП РФ № 1", "title": "x"},
        {"id": "СП 42.13330.2016", "status": "replaced", "replaced_by": "СП 42.13330.2026", "title": "x"},
        {"id": "СНиП 2.07.01-89", "status": "replaced", "replaced_by": "СП 42.13330.2026", "title": "x"},
    ]
    reg = {engine._key(it["id"]): it for it in items}
    monkeypatch.setattr(engine, "_registry", lambda: reg)
    monkeypatch.setattr(engine, "_canon_index", lambda: {engine._canon(it["id"]): it for it in items})
    return reg


@pytest.mark.parametrize("text", [
    "Ставки установлены постановлением Правительства Санкт-Петербурга № 274.",
    "Порядок — по постановлению Правительства Москвы № 913-ПП.",
    "Порядок — по постановлению Правительства Москвы № 913.",
    "Границы ООПТ — постановление Правительства Республики Карелия № 384.",
    # v0.63 (B, п. 4): «Правительства от 13.09.2016 № 913» (дата записи справочника) теперь помечается — см.
    # tests/test_v063_b_marks.py; без даты или с чужой датой — по-прежнему нет
    "Плата — по постановлению Правительства от 01.02.2020 № 913.",
    "Плата — по постановлению Правительства № 913.",
])
def test_gov_rf_only_with_rf(REG, text):
    from pmoos.output.docx_writer import stale_normatives
    assert stale_normatives(text) == [], text


@pytest.mark.parametrize("text", [
    "Плата — по постановлению Правительства РФ № 913.",
    "Плата — по постановлению Правительства Российской Федерации от 13.09.2016 № 913.",
    "Плата — по постановлению Правительства России от 13 сентября 2016 г. № 913.",
    "Ставки — по ПП РФ № 913.",
])
def test_gov_rf_with_rf_still_stale(REG, text):
    from pmoos.output.docx_writer import stale_normatives
    assert [n[:11] for _r, n in stale_normatives(text)] == ["ПП РФ № 913"], text


def test_history_mention_not_stale(REG):
    from pmoos.output.docx_writer import stale_normatives
    from pmoos.output.answers_table import mark_text
    s = "Норматив образования смета принят по Приложению 11 СП 42.13330.2016 (ранее СНиП 2.07.01-89)."
    assert [r for r, _n in stale_normatives(s)] == ["СП 42.13330.2016"]
    m = mark_text(s, {"number": "50", "status": "accepted"})
    assert m.count("[⚠ по справочнику программы") == 1 and "СП 42.13330.2016 [⚠" in m and "2.07.01-89)" in m, m
    for t in ("Расчёт по СП 42.13330.2016, взамен СНиП 2.07.01-89.", "Вместо СНиП 2.07.01-89 применён СП 42.13330.2016.",
              "СНиП 2.07.01-89 (заменён) в расчёте не применялся."):
        assert "СНиП 2.07.01-89" not in [r for r, _n in stale_normatives(t)], t
    # слово «ранее» в другом смысле — пометка остаётся
    assert [r for r, _n in stale_normatives("Как сказано ранее, расчёт выполнен по СНиП 2.07.01-89.")] == ["СНиП 2.07.01-89"]


def test_mark_only_found_occurrence(REG):
    from pmoos.output.answers_table import mark_text
    s = "Плата по постановлению Правительства РФ от 01.03.2022 № 274; ответ Росприроднадзора № 274 учтён."
    m = mark_text(s, {"number": "10", "status": "accepted"})
    assert m.count("[⚠") == 1 and m.index("[⚠") < m.index("Росприроднадзора"), m
    assert "Росприроднадзора № 274 учтён" in m


# ───────────── итоговая проверка (R_ИТОГ): R-F-04, R-F-06 ─────────────
SHIFR = "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)"


def test_rf04_shifr_mark_keeps_file_name():
    """Пометка шифра (B-07) не разрывает имя файла: «116-25С-ИЭИ.pdf» — ссылка на файл, а не шифр в тексте."""
    from pmoos.output.answers_table import mark_text
    a = {"number": "900", "status": "accepted", "unsupported_entities": [SHIFR]}
    m = mark_text("По отчёту 116-25С-ИЭИ (том 6.2, стр. 5) и файлу 116-25С-ИЭИ.pdf, стр. 38; копия — 116-25С-ИЭИ.DOCX.", a)
    assert "файлу 116-25С-ИЭИ.pdf, стр. 38" in m and "копия — 116-25С-ИЭИ.DOCX." in m, m
    assert m.count("[⚠ шифр документа не подтверждён") == 1 and "отчёту 116-25С-ИЭИ [⚠ шифр документа" in m, m
    # точка конца предложения после шифра — не расширение файла: пометка на месте
    m2 = mark_text("Данные — по отчёту 116-25С-ИЭИ. Далее — по тому 6.2.", a)
    assert "отчёту 116-25С-ИЭИ [⚠ шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ]. Далее" in m2, m2
    # только имя файла — пометки нет
    m3 = mark_text("См. файл 116-25С-ИЭИ.pdf, стр. 38.", a)
    assert "[⚠" not in m3, m3


def test_rf06_stale_and_unconfirmed_marks_both_visible(REG):
    """Норматив и «нет в источниках» (сторож), и «заменён по справочнику программы» (B-09) — видны обе причины: вторая
    дописывается в стоящую пометку; повторный проход ничего не добавляет; пометки внутри пометки нет."""
    import re
    from pmoos.output.answers_table import mark_text
    a = {"number": "900", "status": "accepted", "target_volumes": ["6.1"], "unsupported_entities": ["СП 42.13330.2016"]}
    for st in ("accepted", "edited"):
        m = mark_text("Планировка по СП 42.13330.2016 (том 6.2).", dict(a, status=st))
        assert ("СП 42.13330.2016 [⚠ нет в источниках; по справочнику программы заменён на СП 42.13330.2026 — проверить]"
                in m), m
        assert mark_text(m, dict(a, status=st)) == m
        assert not re.search(r"\[⚠[^\[\]]*\[⚠", m) and m.count("по справочнику программы") == 1
    # без пометки сторожа — отдельная пометка, как раньше
    m = mark_text("Планировка по СП 42.13330.2016 (том 6.2).", {"number": "900", "status": "accepted"})
    assert "СП 42.13330.2016 [⚠ по справочнику программы заменён на СП 42.13330.2026 — проверить] (том 6.2)" in m, m
    # акт: «дата акта не подтверждена» и «утратил силу» — обе причины у номера
    b = {"number": "901", "status": "edited",
         "unsupported_entities": ["№ 274 (дата акта не подтверждена)"]}
    m = mark_text("Коэффициент — по постановлению Правительства РФ № 274.", b)
    assert "№ 274 [⚠ дата акта не подтверждена; по справочнику программы утратил силу — проверить]" in m, m
