# -*- coding: utf-8 -*-
"""v0.62, аудит «потерянные и испорченные таблицы» (линза C), C-06 (первая часть) — шапка у продолжения таблицы.

Длинная таблица режется на куски; к каждому продолжению приклеивается шапка, чтобы строка не отрывалась от названий граф.
Раньше шапкой считалась первая строка таблицы вообще — у 97 % продолжений корпуса Опочки (3 181 из 3 242 разрезанных
таблиц) это номер листа из рамки («|  | 96», «227») или надпись штампа. Теперь — первая строка с двумя и более
ячейками-словами, не рамка листа; нет такой — продолжение без приклейки. Действует на новые индексации; склейка кусков
(stitch_chunks) снимает и прежнюю, и новую приклейку."""
from __future__ import annotations

ROWS = "\n".join(f"{k} | Отходы (мусор) от строительных и ремонтных работ, участок {k} | 8 90 000 01 72 4 | 4 | {k},5 | 0,{k}7"
                 for k in range(1, 61))
HEAD = "№ п.п. | Наименование отходов | Код по ФККО | Класс опасности | Количество, м3 | Количество, т"


def _chunks(text):
    from pmoos.ingest.chunking import build_chunks
    return build_chunks(project="X", file_rel="Раздел ПД №6_ООС_том 6.1.pdf", section_code="OOS", doc_sha="0",
                        pages=[{"loc": "стр. 81 (таблица)", "text": text, "is_table": True}])


def test_c06_continuation_gets_table_header_not_sheet_number():
    # первая строка таблицы pdfplumber — рамка листа с номером («|  | 80»); на main: «|  | 80\n(продолжение таблицы)\n…»
    text = "|  | 80\n" + HEAD + "\n" + ROWS
    ch = _chunks(text)
    assert len(ch) > 2
    for c in ch[1:]:
        assert c["text"].startswith(HEAD + "\n(продолжение таблицы)\n"), c["text"][:80]
    assert not any(c["text"].startswith("|  | 80\n(продолжение") for c in ch)


def test_c06_stamp_row_is_not_header():
    stamp = "Изм | Кол.уч | Лист | № док. | Подп. | Дата"
    ch = _chunks("717/14/15-П-1/ООС | Лист\n" + stamp + "\n" + HEAD + "\n" + ROWS)
    assert all(c["text"].startswith(HEAD + "\n(продолжение таблицы)\n") for c in ch[1:])


def test_c06_no_header_no_junk_prefix():
    # шапки нет (таблица-«рамка» с одной ячейкой текста) — продолжение без приклейки, а не с номером листа
    text = "227\n" + "\n".join(f"песок {k}, супесь {k}" for k in range(300))
    ch = _chunks(text)
    assert len(ch) > 1 and not any("(продолжение таблицы)" in c["text"] for c in ch)
    from pmoos.ingest.chunking import table_header
    assert table_header("|  | 96\n|  | Объект: «Реконструкция автомобильной дороги»") == ""
    assert table_header("Изм | Кол.уч | Лист | № док. | Подп. | Дата\n" + HEAD) == HEAD


def test_c06_stitch_removes_new_and_old_marks():
    # склейка возвращает таблицу без приклеенных шапок — и для нового индекса, и для прежнего (шапка = первая строка)
    from pmoos.ingest.chunking import normalize_text
    from pmoos.output.uprza_emissions import stitch_chunks
    text = "|  | 80\n" + HEAD + "\n" + ROWS
    new = [dict(c["payload"], text=c["text"]) for c in _chunks(text)]
    (unit,) = stitch_chunks(new)["Раздел ПД №6_ООС_том 6.1.pdf"]
    assert "(продолжение таблицы)" not in unit[1]
    assert unit[1].count(HEAD) == 1 and unit[1].rstrip().endswith("60,5 | 0,607")
    assert normalize_text(text).endswith(unit[1][-200:])
    # прежний индекс: к продолжениям приклеена первая строка таблицы («Лист 80 | Таблица 5.10») — снимается, как раньше
    text2 = "Лист 80 | Таблица 5.10\n" + HEAD + "\n" + ROWS
    new2 = [dict(c["payload"], text=c["text"]) for c in _chunks(text2)]
    (unit_n,) = stitch_chunks(new2)["Раздел ПД №6_ООС_том 6.1.pdf"]
    old = [dict(c, text=("Лист 80 | Таблица 5.10\n(продолжение таблицы)\n" + c["text"].split("(продолжение таблицы)\n", 1)[1])
                if "(продолжение таблицы)" in c["text"] else c["text"]) for c in new2]
    (unit2,) = stitch_chunks(old)["Раздел ПД №6_ООС_том 6.1.pdf"]
    assert unit2[1] == unit_n[1] and "(продолжение таблицы)" not in unit2[1]
