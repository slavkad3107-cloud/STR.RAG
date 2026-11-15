# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки): A-07 (том у замечания к нескольким томам), A-12 (ссылки на таблицы/приложения источника в
сгенерированном разделе), A-13 (пустой адрес одними словами; вид edit_was_src после перепроверки)."""
import pytest


# ───────────── A-07 ─────────────
def test_a07_volume_column_and_missing_volumes():
    from pmoos.output import answers_table as AT
    a = {"number": "70", "status": "accepted", "target_volumes": ["6.1", "6.2", "6.3"],
         "oos_volume": "Раздел ПД №6_ООС_том 6.3.pdf", "edit_location": "Том 6.1, п. 6.6, п. 6.7", "edit_shall": "Текст."}
    assert AT.oos_volume_label(a) == "тома 6.1, 6.2, 6.3"
    assert AT.oos_volume_label(dict(a, target_volumes=["6.3"])) == "Раздел ПД №6_ООС_том 6.3.pdf"
    assert AT.missing_volumes(a) == ["6.2", "6.3"]
    assert "в «где править» нет томов 6.2, 6.3" in AT.review_flags(a)
    # перечень томов полный / правки по томам есть / адрес без томов — пометки нет
    assert AT.missing_volumes(dict(a, edit_location="Том 6.1, 6.2, 6.3, п. 4.4")) == []
    assert AT.missing_volumes(dict(a, volume_edits={"6.2": {"edit_shall": "x"}, "6.3": {"edit_shall": "y"}})) == []
    assert AT.missing_volumes(dict(a, edit_location="п. 6.6")) == []
    assert AT.missing_volumes(dict(a, target_volumes=["6.1"])) == []


# ───────────── A-12 ─────────────
def test_a12_source_table_and_appendix_refs_marked():
    from pmoos.pipeline import section_gen as G
    res = [{"n": "2.4", "text": "Результаты исследований приведены в таблицах 7.3.4.7-7.3.4.10, протоколы — в Приложении Г "
                                "[116-25С-ИЭИ.pdf, стр. 122].\n| Показатель | Значение |\n| Таблица 7.1 | 5 |"},
           {"n": "5.4", "text": "Таблица 5.4.1 — Выбросы, ПК 1 (том 6.1) — по табл. 3.4 тома [Раздел ПД №6_ООС_том 6.1.pdf, "
                                "стр. 30]\n| Код | Вещество |\nСм. табл. 5.4.1. Справка ЦГМС (Приложение 4.1) [файл.pdf, стр. 35]."
                                "\nВ соответствии с Приложением №1 к дополнительному соглашению работы выполнены.\n"
                                "◈ ПРОВЕРИТЬ: см. таблицы 3.7 и 3.8 из томов ООС.\nСправка — в Приложении 2 раздела."}]
    n = G.mark_source_refs(res, "OOS")
    t24, t54 = res[0]["text"].split("\n"), res[1]["text"].split("\n")
    assert n == 2
    assert G.SRCREF_MARK in t24[0] and "(таблицах 7.3.4.7-7.3.4.10; Приложении Г)" in t24[0]
    assert t24[0].startswith("Результаты исследований приведены в таблицах 7.3.4.7-7.3.4.10, протоколы")   # текст тот же
    assert G.SRCREF_MARK not in t24[2]                                # строка таблицы — нет
    assert G.SRCREF_MARK not in t54[0]                                # «табл. 3.4 тома» — документ назван
    assert G.SRCREF_MARK in t54[2] and "(Приложение 4.1)" in t54[2] and "табл. 5.4.1" not in t54[2].split("◈")[1]
    assert G.SRCREF_MARK not in t54[3]                                # «№1 к … соглашению» — документ назван
    assert G.SRCREF_MARK not in t54[4] and G.SRCREF_MARK not in t54[5]   # строка «◈ …»; Приложение 2 есть в разделе
    assert G.mark_source_refs(res, "OOS") == 0                        # повторно не помечается


def test_a12_long_line_linear():
    from pmoos.pipeline import section_gen as G
    line = "табл. 1.1" + ", 1.1" * 20000 + " текст"
    assert G.source_refs_in_line(line, set(), set(), set())


# ───────────── A-13 ─────────────
def test_a13_empty_address_same_words():
    from pmoos.output.docx_writer import NO_PLACE_TEXT
    assert NO_PLACE_TEXT == "место правки не указано"


F61 = "Раздел ПД №6_ООС_том 6.1.pdf"


@pytest.fixture
def corpus(monkeypatch):
    from pmoos.pipeline import volumes as V
    pages = {(F61, 101): ["6.6. Оценка ущерба водным биоресурсам. В соответствии с постановлением Правительства РФ от "
                          "28.02.2019 № 206 отнесение водного объекта производится по критериям."]}
    rec = {"pages": pages, "key": "", "tokens": "", "text": ""}
    monkeypatch.setattr(V, "_project_corpus", lambda project: rec if project == "СИНТ" else {"key": "", "tokens": "", "text": ""})
    monkeypatch.setattr(V, "oos_volumes", lambda project, target="OOS": {"6.1": F61})


def test_a13_was_src_normalized(corpus):
    from pmoos.pipeline import volumes as V
    a = {"edit_was": "В соответствии с постановлением Правительства РФ от 28.02.2019 № 206 отнесение водного объекта",
         "edit_was_src": {"file": "том 6.1", "loc": "", "snippet": "…", "score": 0.99}}
    assert V._was_src_normalize("СИНТ", a) is True
    assert a["edit_was_src"]["file"] == F61 and a["edit_was_src"]["loc"] == "стр. 101" and a["edit_was_src"]["page_ok"]
    assert V._was_src_normalize("СИНТ", a) is False
    b = {"edit_was": "x", "edit_was_src": {"file": F61, "loc": "стр. 5"}}
    assert V._was_src_normalize("СИНТ", b) is False                  # вид ответа ИИ — не трогаем
    c = {"edit_was": "x", "edit_was_src": {"file": "том 6.1", "loc": ""}}
    assert V._was_src_normalize("НЕТ", c) is True                   # кэша страниц нет — только имя файла тома
    assert c["edit_was_src"] == {"file": F61, "loc": ""}
    assert V._was_src_normalize("", {"edit_was_src": {"file": "том 6.1", "loc": ""}}) is False
