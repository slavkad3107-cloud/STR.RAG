# -*- coding: utf-8 -*-
"""v0.62, аудит B — B-07: шифр документа, взятый из имени файла базы.

Опочка №15/№37: «технический отчёт 116-25С-ИЭИ» — так назван файл базы, а в штампах самого отчёта «117-24/С-ИЭИ»; в тексте
базы «116-25С» нет. Теперь — «116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)»; ссылка на
файл с расширением («116-25С-ИЭИ.pdf, стр. 38») — не шифр; шифр, который есть в тексте базы, — настоящий."""
from __future__ import annotations

import pytest

PAGES = {("116-25С-ИЭИ.pdf", 1): ["Технический отчёт по результатам инженерно-экологических изысканий 117-24/С -ИЭИ.ТЧ"],
         ("116-25С-ИЭИ.pdf", 2): ["Изм. Кол.уч Лист № док. 117-24/С -ИЭИ.ТЧ Лист 2"],
         ("116-25С-ИЭИ.pdf", 38): ["Климатические характеристики района изысканий."],
         ("Раздел ПД №6_ООС_том 6.1.pdf", 1): ["717/14/15-П-1/ООС"]}
LAB = "116-25С-ИЭИ (шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ)"


@pytest.fixture
def PROJ(monkeypatch):
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    text = " ".join(" ".join(v) for v in PAGES.values())
    rec = {"key": DW._alnum_key(text), "tokens": V.tok_norm(text), "text": text, "starts": [0], "pks": [None], "pages": PAGES}
    monkeypatch.setattr(V, "_PROJECT_KEYS", {"Т": (0.0, rec)})
    monkeypatch.setattr(DW, "_B_SHIFR_CACHE", {}, raising=False)
    return rec


def _ne(text, rec):
    from pmoos.output import docx_writer as DW
    return DW._novel_entities(text, "Актуализировать письма (Раздел 1, Том 1.2 (ИРД)).", extra_tokens=rec["tokens"],
                              extra_key=rec["key"])


def test_b07_file_name_as_code_flagged_with_both_codes(PROJ):
    assert _ne("Актуальные письма получены в ходе изысканий (технический отчёт 116-25С-ИЭИ).", PROJ) == [LAB]


def test_b07_file_reference_and_real_code_not_flagged(PROJ):
    assert _ne("Повторяемость штилей — 6 % (116-25С-ИЭИ.pdf, стр. 38).", PROJ) == []
    assert _ne("Актуальные письма получены в ходе изысканий (технический отчёт 117-24/С-ИЭИ).", PROJ) == []


def test_b07_marks_and_volume_placeholder(PROJ):
    from pmoos.output import docx_writer as DW
    from pmoos.output.answers_table import mark_text
    t = "Актуальные письма получены в ходе изысканий (технический отчёт 116-25С-ИЭИ)."
    m = mark_text(t, {"status": "accepted", "unsupported_entities": [LAB]})
    assert "116-25С-ИЭИ [⚠ шифр документа не подтверждён; в самом документе — 117-24/С-ИЭИ]" in m, m
    assert DW._defuse_requisites(t, [LAB])[0] == "Актуальные письма получены в ходе изысканий (технический отчёт ____ (уточнить))."
