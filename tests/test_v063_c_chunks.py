# -*- coding: utf-8 -*-
"""v0.63, линза C (таблицы и загрузка) — нарезка таблиц и метка «(продолжение таблицы)».

1. Таблица режется по ЦЕЛЫМ строкам, без перекрытия: раньше — по знакам с перекрытием 200, и продолжение начиналось с
   обрывка строки (3 727 продолжений корпуса Опочки) — числа под приклеенной шапкой не совпадали с графами.
2. Шапку продолжению даёт загрузчик (подпись + строки шапки, в том числе из двух строк), если он её знает.
3. Склейка кусков (stitch_chunks) снимает приклеенную шапку по записи самого куска: раньше она угадывалась по первому
   куску единицы, а у страницы с несколькими таблицами все таблицы — одна единица: метки второй и следующих таблиц
   оставались внутри текста (в прежнем корпусе Опочки — у 1 924 единиц, вместе с разницей в пробелах). Куски прежнего
   индекса (без новых полей) склеиваются, как раньше."""
from __future__ import annotations

F = "Раздел ПД №6_ООС_том 6.1.pdf"
HEAD = "№ п.п. | Наименование отходов | Код по ФККО | Класс опасности | Количество, м3 | Количество, т"
ROWS = [f"{k} | Отходы (мусор) от строительных и ремонтных работ, участок {k} | 8 90 000 01 72 4 | 4 | {k},5 | 0,{k}7"
        for k in range(1, 61)]
HEAD2 = "Код | Наименование вещества | Класс опасности | Выброс, г/с | Выброс, т/год"
ROWS2 = [f"03{k:02d} | Вещество номер {k} (условное наименование для проверки нарезки) | 3 | 0,{k:04d} | 1,{k:04d}"
         for k in range(1, 41)]


def _build(pages):
    from pmoos.ingest.chunking import build_chunks
    return build_chunks(project="X", file_rel=F, section_code="OOS", doc_sha="0", pages=pages)


def _pl(chunks):
    return [dict(c["payload"], text=c["text"]) for c in chunks]


def test_table_is_cut_by_whole_rows_without_overlap():
    text = "\n".join([HEAD] + ROWS + ["Итого: |  |  |  | 1830,0 | 20,1"])
    ch = _build([{"loc": "стр. 81 (таблица)", "text": text, "is_table": True}])
    assert len(ch) > 3
    body: list[str] = []
    for k, c in enumerate(ch):
        t = c["text"]
        if k:
            # на main продолжение начиналось с обрывка: «…ремонтных работ, участок 13 | 8 90 000 01 72 4 | 4 | 13,5…»
            assert t.startswith(HEAD + "\n(продолжение таблицы)\n"), t[:90]
            t = t.split("(продолжение таблицы)\n", 1)[1]
            assert c["payload"]["table_head"] == HEAD
        assert c["payload"]["table_cut"] == "rows" and len(t) <= 1200
        body += t.split("\n")
    # каждая строка — ровно один раз, целиком (пробелы сведены к одному, как у любого куска: «|  |» → «| |»)
    assert body == [HEAD] + ROWS + ["Итого: | | | | 1830,0 | 20,1"]
    assert ch[-1]["text"].endswith("Итого: | | | | 1830,0 | 20,1")              # короткий хвост не потерян


def test_short_tail_joins_previous_piece():
    from pmoos.ingest.chunking import chunk_table_rows
    rows = [f"{k} | " + "x" * 110 for k in range(10)] + ["Итого | 5"]
    pieces, cont = chunk_table_rows("\n".join(rows), size=600, min_chunk=80)
    assert pieces[-1].endswith("\nИтого | 5") and not any(cont)
    assert "\n".join(pieces).split("\n") == rows
    assert chunk_table_rows("a | b\nc | d") == (["a | b\nc | d"], [False])
    assert chunk_table_rows("") == ([], [])


def test_long_row_is_split_at_cell_border_and_restored():
    from pmoos.output.uprza_emissions import stitch_chunks
    long_row = "1 | " + " | ".join(f"Мероприятие {k}: " + "очень длинное описание природоохранного мероприятия " * 6 for k in range(6))
    assert len(long_row) > 1200
    text = "\n".join(["Наименование | Описание | Срок | Эффект | Стоимость | Примечание | Исполнитель", long_row, "2 | коротко | 1 | 2 | 3 | 4 | 5"])
    ch = _build([{"loc": "абз. ~12 (таблица 3)", "text": text, "is_table": True}])
    assert any(c["payload"].get("row_cont") for c in ch)
    assert all(len(c["text"].split("(продолжение таблицы)\n")[-1]) <= 1200 for c in ch)
    from pmoos.ingest.chunking import normalize_text
    (unit,) = stitch_chunks(_pl(ch))[F]
    assert unit[1] == normalize_text(text) and unit[2] is True


def test_two_tables_of_one_page_stitch_without_marks():
    # обе таблицы страницы — одна единица склейки; на main у второй таблицы оставалось «шапка / (продолжение таблицы)»
    from pmoos.output.uprza_emissions import stitch_chunks
    t1, t2 = "\n".join([HEAD] + ROWS), "\n".join([HEAD2] + ROWS2)
    ch = _build([{"loc": "стр. 81 (таблица)", "text": t1, "is_table": True},
                 {"loc": "стр. 81 (таблица)", "text": t2, "is_table": True}])
    assert sum("(продолжение таблицы)" in c["text"] for c in ch) >= 4
    (unit,) = stitch_chunks(_pl(ch))[F]
    assert "(продолжение таблицы)" not in unit[1]
    assert unit[1] == t1 + "\n" + t2
    assert unit[0] == 81 and unit[2] is True and unit[3] == "стр. 81 (таблица)"


def test_loader_header_with_caption_and_two_rows_is_glued_and_removed():
    from pmoos.output.uprza_emissions import stitch_chunks
    cap = "Таблица 3.4. Перечень загрязняющих веществ, выбрасываемых в атмосферу при реконструкции"
    h1 = "Вещество |  | Использ. критерий | Значение критерия, мг/м3 | Класс опасности | Выброс загрязняющего вещества"
    h2 = "Код | Наименование |  |  |  | г/с | т/год"
    from pmoos.ingest.chunking import normalize_text
    text = "\n".join([cap, h1, h2] + ROWS2)
    ch = _build([{"loc": "стр. 30 (таблица)", "text": text, "is_table": True, "header": "\n".join([cap, h1, h2])}])
    glue = normalize_text("\n".join([cap, h1, h2]))
    assert len(ch) > 2
    for c in ch[1:]:
        # продолжение несёт подпись и ОБЕ строки шапки (на main — только первую строку таблицы)
        assert c["text"].startswith(glue + "\n(продолжение таблицы)\n03"), c["text"][:200]
    (unit,) = stitch_chunks(_pl(ch))[F]
    assert unit[1] == normalize_text(text)


def test_old_index_chunks_stitch_as_before():
    # куски прежнего индекса: перекрытие 200 знаков, шапка = первая строка, новых полей нет — склейка прежняя
    from pmoos.ingest.chunking import chunk_text, normalize_text
    from pmoos.output.uprza_emissions import stitch_chunks
    text = normalize_text("\n".join([HEAD] + ROWS))
    pieces = chunk_text(text, size=1200, overlap=200, min_chunk=80)
    pieces = [pieces[0]] + [f"{HEAD}\n(продолжение таблицы)\n{p}" for p in pieces[1:]]
    old = [{"file": F, "loc": "стр. 81 (таблица)", "page_number": 81, "is_table": True, "chunk_index": 10 + k, "text": p}
           for k, p in enumerate(pieces)]
    (unit,) = stitch_chunks(old)[F]
    assert unit[1] == text
    # прежний индекс с шапкой, отличающейся пробелами («|  | 96» при нарезке до v0.62): метка остаётся, как и раньше —
    # существующий индекс читается без изменений
    raw_head = "|  | 96"
    pieces2 = chunk_text(normalize_text("| | 96\n" + "\n".join(ROWS)), size=1200, overlap=200, min_chunk=80)
    old2 = [{"file": F, "loc": "стр. 97 (таблица)", "page_number": 97, "is_table": True, "chunk_index": k,
             "text": (p if not k else f"{raw_head}\n(продолжение таблицы)\n{p}")} for k, p in enumerate(pieces2)]
    (unit2,) = stitch_chunks(old2)[F]
    assert unit2[1].count("(продолжение таблицы)") == len(pieces2) - 1


def test_text_units_keep_overlap_chunking():
    # сплошной текст режется по-прежнему (с перекрытием): менялась только нарезка таблиц
    from pmoos.ingest.chunking import chunk_text
    text = " ".join(f"Предложение номер {k} о мероприятиях по охране окружающей среды на участке работ." for k in range(80))
    ch = _build([{"loc": "стр. 5", "text": text, "is_table": False}])
    assert [c["text"] for c in ch] == chunk_text(text, size=1200, overlap=200, min_chunk=80)
    assert all("table_cut" not in c["payload"] for c in ch)
