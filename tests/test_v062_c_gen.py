# -*- coding: utf-8 -*-
"""v0.62, аудит «потерянные и испорченные таблицы» (линза C) — генерация раздела.

C-05  таблица разметки ИИ → таблица Word: строки через пустую строку и таблица из одной строки — таблица, а не абзацы с
      «|»; «|| Итого | … |» не сдвигает графы; «\\|» — знак внутри ячейки; маркер списка и разделитель «|-|-|» /
      «| — | — |» — не строки данных; подпись «Таблица N …» над таблицей — абзац, а не нумерованный заголовок;
      объединённая шапка, которую ИИ записал в две строки (прогоны 8, 9: 9 таблиц с графой без заголовка), — одна
      объединённая ячейка над подзаголовками.
Образец «расплющенной» шапки и подписи — сырой ответ ИИ прогона 9 (5.4, 9.3) объекта Опочка."""
from __future__ import annotations

import re

import pytest


def _docx_items(tmp_path, text, chapter="Проба"):
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from pmoos.pipeline import section_gen as G
    out = tmp_path / "g.docx"
    G._write_docx("ТЕСТ", "OOS", "Раздел", [{"n": "5.4", "chapter": chapter, "level": 2, "text": text, "sources": []}],
                  "", out_path=out, appendix=[])
    doc = Document(str(out))
    items, on = [], False
    for ch in doc.element.body.iterchildren():
        tag = ch.tag.split("}")[1]
        if tag == "p":
            p = Paragraph(ch, doc)
            if p.style.name.startswith("Heading") and p.text.startswith("5.4. "):
                on = True
                continue
            if on and p.style.name.startswith("Heading") and p.text.startswith("Список литературы"):
                break
            if on and p.text.strip():
                items.append(("H" if p.style.name.startswith("Heading") else "P", p.text))
        elif tag == "tbl" and on:
            t = Table(ch, doc)
            items.append(("T", [[c.text for c in r.cells] for r in t.rows], t))
    return items


def _tables(items):
    return [x[1] for x in items if x[0] == "T"]


def test_c05_rows_separated_by_blank_lines_one_table(tmp_path):
    # на main: четыре абзаца «| Показатель | Значение |», «|---|---|», …
    items = _docx_items(tmp_path, "| Показатель | Значение |\n\n|---|---|\n\n| pH | 7,2 |\n\n| Гумус, % | 2,1 |\n\nТекст.")
    assert _tables(items) == [[["Показатель", "Значение"], ["pH", "7,2"], ["Гумус, %", "2,1"]]]
    assert not [x for x in items if x[0] == "P" and "|" in x[1]]


def test_c05_two_tables_separated_by_blank_line_stay_two(tmp_path):
    # вторая таблица со своей шапкой и разделителем — не продолжение первой
    items = _docx_items(tmp_path, "| A | B |\n|---|---|\n| 1 | 2 |\n\n| C | D | E |\n|---|---|---|\n| 3 | 4 | 5 |")
    assert _tables(items) == [[["A", "B"], ["1", "2"]], [["C", "D", "E"], ["3", "4", "5"]]]


def test_c05_single_row_table(tmp_path):
    items = _docx_items(tmp_path, "Сводка:\n\n| Всего отходов | 105172,219 т |\n\nТекст.")
    assert _tables(items) == [[["Всего отходов", "105172,219 т"]]]
    assert ("P", "Сводка:") in items and not [x for x in items if x[0] == "P" and "|" in x[1]]


def test_c05_leading_empty_cell_keeps_columns(tmp_path):
    # «|| Итого | 1,851 |» — пустая первая ячейка; на main итог уезжал в графу «Наименование»
    items = _docx_items(tmp_path, "| № | Наименование | т |\n|---|---|---|\n| 1 | Мусор | 1,851 |\n|| Итого | 1,851 |")
    assert _tables(items) == [[["№", "Наименование", "т"], ["1", "Мусор", "1,851"], ["", "Итого", "1,851"]]]


def test_c05_escaped_pipe_inside_cell(tmp_path):
    items = _docx_items(tmp_path, "| Показатель | Значение |\n|---|---|\n| Модуль \\|x\\| | 5 |\n| Отношение А\\|Б | 3 |")
    assert _tables(items) == [[["Показатель", "Значение"], ["Модуль |x|", "5"], ["Отношение А|Б", "3"]]]


def test_c05_list_marker_and_separators_not_data(tmp_path):
    items = _docx_items(tmp_path, "1. Показатели:\n   - | Показатель | Значение |\n   - |---|---|\n   - | pH | 7,2 |")
    assert _tables(items) == [[["Показатель", "Значение"], ["pH", "7,2"]]]
    assert _tables(_docx_items(tmp_path, "| Показатель | Значение |\n|-|-|\n| pH | 7,2 |")) == \
        [[["Показатель", "Значение"], ["pH", "7,2"]]]
    assert _tables(_docx_items(tmp_path, "| Показатель | Значение |\n| — | — |\n| pH | 7,2 |")) == \
        [[["Показатель", "Значение"], ["pH", "7,2"]]]
    # прочерки в строке данных (не сразу под шапкой) — данные
    assert _tables(_docx_items(tmp_path, "| A | B |\n|---|---|\n| 1 | 2 |\n| — | — |")) == [[["A", "B"], ["1", "2"], ["—", "—"]]]


def test_c05_caption_is_paragraph_not_heading(tmp_path):
    # на main: «5.4.1. Таблица 1. Результаты расчета выбросов…» — заголовок раздела (в оглавлении)
    text = ("Результаты расчёта выбросов приведены ниже.\n\n"
            "**Таблица 1. Результаты расчета выбросов загрязняющих веществ для пускового комплекса 1 (строительство, 2024 г.)**\n"
            "| Код | Наименование | г/с |\n| --- | --- | --- |\n| 0301 | Азота диоксид | 0,3677651 |\n\n"
            "Таблица 3 – Характеристика отходов\n\n| № | Наименование |\n|---|---|\n| 1 | Мусор |\n\n"
            "### Период эксплуатации\n\nТекст про эксплуатацию.")
    items = _docx_items(tmp_path, text)
    heads = [x[1] for x in items if x[0] == "H"]
    assert heads == ["5.4.1. Период эксплуатации"], heads
    assert ("P", "Таблица 1. Результаты расчета выбросов загрязняющих веществ для пускового комплекса 1 (строительство, "
                 "2024 г.)") in items
    assert ("P", "Таблица 3 – Характеристика отходов") in items
    # «Таблица N» без таблицы следом — как раньше (короткая строка — заголовок)
    h2 = [x[1] for x in _docx_items(tmp_path, "Таблица 4 – Сводные показатели\n\nТекст без таблицы.") if x[0] == "H"]
    assert h2 == ["5.4.1. Таблица 4 – Сводные показатели"]


# сырой ответ ИИ прогона 9 (Опочка, 5.4 и 9.3): объединённая шапка тома записана двумя строками
RUN9_54 = ("| Вещество | Код | Наименование | ПДК м/р, мг/м³ | Выброс загрязняющего вещества |\n"
           "| --- | --- | --- | --- | --- |\n"
           "| | | | | г/с | т/год |\n"
           "| | 0301 | Азота диоксид (Двуокись азота; пероксид азота) | 0,20000 | 0,3677651 | 1,880935 |\n"
           "| | 0304 | Азот (II) оксид (Азот монооксид) | 0,40000 | 0,0597619 | 0,305647 |")
RUN9_93 = ("| № п.п. | Наименование образующихся строительных отходов | Код по ФККО | Класс опасности (I-V) | Количество |\n"
           "| --- | --- | --- | --- | --- |\n"
           "| | | | | м3 | т |\n"
           "| 1 | Светодиодные лампы, утратившие потребительские свойства | 4 82 415 01 52 4 | 4 | 0,050 | 0,035 |\n"
           "| Итого: | | | | 81,59 | 50,99 |")


def test_c05_flattened_merged_header(tmp_path):
    for src, head, subs in ((RUN9_54, "Выброс загрязняющего вещества", ["г/с", "т/год"]), (RUN9_93, "Количество", ["м3", "т"])):
        items = _docx_items(tmp_path, src)
        (tab,) = _tables(items)
        t = next(x[2] for x in items if x[0] == "T")
        assert len(tab[0]) == 6 and tab[0][4] == tab[0][5] == head, tab[0]      # объединённая ячейка над двумя графами
        assert tab[1][4:] == subs
        assert not any(not c.strip() and any(r[j].strip() for r in tab[1:]) for j, c in enumerate(tab[0])), \
            "графы без заголовка быть не должно"
        tc = t.rows[0].cells[4]._tc
        assert tc.grid_span == 2
        assert all(r.bold for p in t.rows[1].cells[4].paragraphs for r in p.runs), "строка подзаголовков — шапка"
        assert [x[1] for x in items if x[0] == "P"] == []
    # строки длиннее шапки без строки подзаголовков — как раньше (графа дополняется, данные не теряются)
    tab = _tables(_docx_items(tmp_path, "| № | Наименование | Количество |\n|---|---|---|\n| 1 | Мусор | 12,793 | 1,851 |"))[0]
    assert tab == [["№", "Наименование", "Количество", ""], ["1", "Мусор", "12,793", "1,851"]]


def test_c05_md_helpers():
    from pmoos.pipeline import section_gen as G
    assert G._md_table_line("| a | b |") and G._md_table_line("  - | a | b |") and not G._md_table_line("| a |")
    assert not G._md_table_line("Модуль |x| + |y|")
    assert G._md_rows(["|| Итого | 5 |"]) == [["", "Итого", "5"]]
    assert G._md_rows(["| a | b ||"]) == [["a", "b", ""]]
    # длинный «сбойный» ответ — за линейное время
    import time
    t0 = time.time()
    G._md_rows(["|" + "| " * 20000 + "|"])
    G._md_block_end(["| a | b |", ""] * 5000, 1)
    assert time.time() - t0 < 2.0
