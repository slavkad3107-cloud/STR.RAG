# -*- coding: utf-8 -*-
"""v0.62, аудит B — B-09: норматив, который справочник программы числит заменённым или утратившим силу, проходил без
пометки — в сгенерированный раздел (Опочка, 10.2: ПП № 913 и № 274) и в ответы (№21/№66/№50: СП 42.13330.2016).
Теперь — мягкая пометка «по справочнику программы … заменён на … — проверить» в ответах (DOCX/XLSX) и «◈ ПРОВЕРИТЬ» в
разделе; текст не меняется, правку не блокирует, в том не пишется. Справочник читается как есть."""
from __future__ import annotations

import pytest


@pytest.fixture
def REG(monkeypatch):
    from pmoos.normatives import engine
    items = [
        {"id": "ПП РФ № 913", "date": "13.09.2016", "status": "replaced", "replaced_by": "Распоряжение Правительства РФ № 2409-р",
         "title": "О ставках платы"},
        {"id": "ПП РФ № 274", "date": "01.03.2022", "status": "cancelled", "replaced_by": "ставки на текущий год",
         "title": "О применении в 2022 году ставок платы"},
        {"id": "ПП РФ № 758", "date": "29.06.2018", "status": "actual", "title": "О ставках платы за размещение ТКО"},
        {"id": "СП 42.13330.2016", "status": "replaced", "replaced_by": "СП 42.13330.2026", "title": "Градостроительство"},
        {"id": "ОНД-86", "status": "cancelled", "replaced_by": "Приказ Минприроды России №273 (МРР-2017)", "title": "Методика"},
        {"id": "СП 51.13330.2011", "status": "actual", "title": "Защита от шума"},
    ]
    reg = {engine._key(it["id"]): it for it in items}
    monkeypatch.setattr(engine, "_registry", lambda: reg)
    monkeypatch.setattr(engine, "_canon_index", lambda: {engine._canon(it["id"]): it for it in items})
    return reg


T10 = ("Компенсационные выплаты за размещение отходов рассчитываются в соответствии с постановлениями Правительства РФ от "
       "13 сентября 2016 г. № 913, от 29 июня 2018 г. № 758 и от 01 марта 2022 г. № 274.")


def test_b09_detects_replaced_and_cancelled(REG):
    from pmoos.output.docx_writer import stale_normatives
    notes = [n for _r, n in stale_normatives(T10)]
    assert notes == ["ПП РФ № 913 заменён на Распоряжение Правительства РФ № 2409-р — проверить",
                     "ПП РФ № 274 утратил силу (замена: ставки на текущий год) — проверить"], notes
    assert [n for _r, n in stale_normatives("Методика: СП 42.13330.2016. Рассеивание — по ОНД-86.")] == [
        "СП 42.13330.2016 заменён на СП 42.13330.2026 — проверить",
        "ОНД-86 утратил силу (замена: Приказ Минприроды России №273 (МРР-2017)) — проверить"]
    assert stale_normatives("Расчёт шума — по СП 51.13330.2011; ПП РФ № 758 от 29.06.2018.") == []
    # другая дата — другой акт с тем же номером: не помечается
    assert stale_normatives("постановление Правительства РФ от 01.02.2020 № 913") == []


def test_b09_generation_soft_mark(REG):
    from pmoos.pipeline import section_gen as G
    out = G.mark_stale_normatives(T10 + "\nРасчёт шума — по СП 51.13330.2011.")
    first, second = out.split("\n")
    assert first.startswith(T10) and "◈ ПРОВЕРИТЬ: по справочнику программы ПП РФ № 913 заменён" in first
    assert "ПП РФ № 274 утратил силу" in first and second == "Расчёт шума — по СП 51.13330.2011."
    assert G.mark_stale_normatives(out) == out                       # повторный проход не удваивает


def test_b09_answers_table_note_not_blocking(REG):
    from pmoos.output import answers_table as AT
    a = {"number": "21", "status": "accepted", "answer": "Требуется пересчёт.", "edit_shall": "",
         "calc_task": "Пересчитать количество отходов. Методика: СП 42.13330.2016."}
    assert AT.stale_notes(a) == ["⚠ ПО СПРАВОЧНИКУ ПРОГРАММЫ: СП 42.13330.2016 заменён на СП 42.13330.2026 — проверить"]
    assert "ПО СПРАВОЧНИКУ ПРОГРАММЫ" in AT._edit_block(a)
    assert AT.stale_notes({"number": "1"}) == []                       # старый ответ без полей — без пометок
