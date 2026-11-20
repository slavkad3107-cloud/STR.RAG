# -*- coding: utf-8 -*-
"""v0.63, линза C — длинный и сбойный ввод: новые функции загрузчика, нарезки и проверки «было» работают за линейное
время и не теряют текст (урок v0.62: регулярное выражение с перебором на строке из десятков тысяч знаков; предел,
который молча выбрасывает данные)."""
from __future__ import annotations

import time


def _fast(fn, *a, limit=2.0):
    t0 = time.time()
    r = fn(*a)
    assert time.time() - t0 < limit, (fn.__name__, time.time() - t0)
    return r


def test_loader_helpers_on_long_input():
    from pmoos.ingest import loaders as L
    sp = " " * 40000
    assert _fast(L._T_CAPTION_RX.match, sp + "x") is None
    assert _fast(L._T_NUMLIKE_RX.fullmatch, "1 " * 20000 + "x") is None
    assert _fast(L._T_EXP_END_RX.search, "1," + "1" * 40000 + "x") is None
    assert _fast(L._T_EXP_END_RX.search, "1,1" * 15000) is None
    assert _fast(L._join_lines, ["слово-"] * 5000 + ["конец"]).endswith("конец")
    assert _fast(L._row_line, ["ячейка" + sp] * 50).count("|") == 49
    assert _fast(L._caption_of, ["Таблица 1 " + "о" * 40000, "строка"]) == ""          # слишком длинная строка — не подпись
    assert L._caption_of(["Таблица 1. " + "слово " * 60]) == ("Таблица 1. " + "слово " * 60).strip()   # 370 знаков — целиком
    cap = L._caption_of(["Таблица 1. " + "слово " * 80])
    assert len(cap) <= L.TABLE_CAPTION_MAX + 2 and cap.endswith(" …")                   # длинная подпись обрезана с пометкой
    assert _fast(L._pdf_text_spilled, [["a (" * 2000, "b"]] * 200) is False
    assert not _fast(L._header_like, [["1"] * 5000])


def test_table_chunking_on_long_input_keeps_everything():
    from pmoos.ingest.chunking import chunk_table_rows
    rows = [f"{k} | " + "значение " * 30 + f"| {k},5" for k in range(2000)]              # ~570 тыс. знаков
    pieces, cont = _fast(chunk_table_rows, "\n".join(rows), limit=5.0)
    assert "\n".join(pieces).split("\n") == [" ".join(r.split()) for r in rows] and not any(cont)
    one = "x" * 50000                                                                    # строка без единого пробела
    pieces, cont = _fast(chunk_table_rows, "a | b\n" + one + "\nc | d")
    joined = pieces[0]
    for p, c in zip(pieces[1:], cont[1:]):
        joined += (" " if c else "\n") + p
    assert joined.replace(" ", "") == ("a | b\n" + one + "\nc | d").replace(" ", "")     # ни знака не потеряно
    assert pieces[0] == "a | b" and pieces[-1].endswith("c | d") and all(len(p) <= 1200 + 6 for p in pieces)
    long_row = " | ".join(["ячейка с текстом"] * 400)
    pieces, cont = _fast(chunk_table_rows, long_row)
    assert all(len(p) <= 1200 for p in pieces) and cont[0] is False and all(cont[1:])
    assert " ".join(pieces) == long_row


def test_quote_window_trim_on_long_table_text():
    from pmoos.pipeline import volumes as V
    cells = [f"Ячейка таблицы номер {k}" for k in range(3000)]                          # «предложение» из 3000 строк
    text = "Начало.\n" + "\n".join(cells) + "\nКонец текста."
    was = "Ячейка таблицы номер 1500\nЯчейка таблицы номер 1501"
    r = _fast(V.verify_was, was, [{"text": text, "payload": {}}], limit=5.0)
    assert r["verified"] and r["quote"] == was
    gw = V._grams(V.normalize(was))
    assert _fast(V._trim_outer_lines, "\n".join(cells), gw, limit=3.0) == was


def test_scan_of_long_docx_like_flow_is_fast():
    from pmoos.output import uprza_emissions as ue
    text = "\n".join(f"Строка текста тома номер {k} без чисел и кодов." for k in range(20000))
    tab = "\n".join(["Код | Наименование | Класс опасности | г/с | т/год"]
                    + [f"03{k % 100:02d} | Вещество {k} | 3 | 0,{k:07d} | 1,{k:06d}" for k in range(3000)])
    units = [(None, text, False, "абз. ~20000"), (None, tab, True, "абз. ~20000 (таблица 1)"), (None, text, False, "абз. ~40000")]
    res = _fast(ue.scan_document, units, limit=20.0)
    assert len(res["rows"]) >= 2900 and res["tables"][0]["placed"]
