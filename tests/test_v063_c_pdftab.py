# -*- coding: utf-8 -*-
"""v0.63, линза C (таблицы и загрузка), вторая часть C-06 — таблицы страниц PDF с восстановленной кодировкой шрифта.

На таких страницах pdfplumber отдаёт ячейки как «(cid:20)…», и таблицы в индекс не попадали вовсе (тома ООС Опочки —
вся основная часть). Теперь сетку таблицы находит PyMuPDF (find_tables — по линиям), текст ячейки собирается из слов
страницы и проходит то же восстановление кодировки; рамка листа и штамп отбрасываются; ненадёжная таблица не выдаётся —
страница остаётся как раньше. Текст страницы не меняется никогда.

PDF для тестов собирается здесь же (линии + текст встроенным шрифтом, латиницей); «восстановление кодировки» в тестах —
подстановка «Tablica» → «Таблица» (сам сдвиг кодировки проверяют прежние тесты decode_garbled)."""
from __future__ import annotations

import pytest

fitz = pytest.importorskip("fitz")


def _dec(s: str) -> str:
    return (s or "").replace("§", "").replace("Tablica", "Таблица").replace("Prodolzhenie tablicy", "Продолжение таблицы")


def _grid(page, x0, y0, col_w, row_h, rows, merges=None):
    """Сетка таблицы линиями; rows — [[текст]]; merges — {(r, c): (строк, граф)}."""
    xs = [x0]
    for w in col_w:
        xs.append(xs[-1] + w)
    ys = [y0 + k * row_h for k in range(len(rows) + 1)]
    skip_v, skip_h = set(), set()
    for (r, c), (rs, cs) in (merges or {}).items():
        for rr in range(r, r + rs):
            for cc in range(c + 1, c + cs):
                skip_v.add((rr, cc))
        for cc in range(c, c + cs):
            for rr in range(r + 1, r + rs):
                skip_h.add((rr, cc))
    for r in range(len(rows)):
        for c in range(len(col_w) + 1):
            if (r, c) not in skip_v:
                page.draw_line((xs[c], ys[r]), (xs[c], ys[r + 1]), width=0.7)
    for r in range(len(rows) + 1):
        for c in range(len(col_w)):
            if (r, c) not in skip_h:
                page.draw_line((xs[c], ys[r]), (xs[c + 1], ys[r]), width=0.7)
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            for k, ln in enumerate(str(v or "").split("\n")):
                if ln:
                    page.insert_text((xs[c] + 3, ys[r] + 11 + 9 * k), ln, fontsize=8)


def _frame(page, sheet="30"):
    """Рамка листа: большое поле страницы и штамп внизу («Изм | Кол.уч | Лист | № док. | Подп. | Дата», шифр, лист)."""
    page.draw_rect(fitz.Rect(20, 15, 580, 825), width=1)
    page.draw_line((20, 790), (580, 790), width=1)
    for x in (60, 100, 140, 190, 240, 280, 520):
        page.draw_line((x, 790), (x, 825), width=1)
    page.draw_line((20, 808), (280, 808), width=1)
    for x, t in ((22, "Izm"), (62, "Kol.uch"), (102, "List"), (142, "N dok."), (192, "Podp."), (242, "Data")):
        page.insert_text((x, 821), t, fontsize=7)
    page.insert_text((290, 812), "717/14/15-P-1/OOS", fontsize=9)
    page.insert_text((540, 812), sheet, fontsize=9)


HEAD = [["Veshchestvo", "", "Klass", "Vybros", ""], ["Kod", "Naimenovanie", "", "g/s", "t/god"]]
HEAD_M = {(0, 0): (1, 2), (0, 2): (2, 1), (0, 3): (1, 2)}
COLS = (40, 170, 50, 80, 80)


def _doc(tmp_path, build, name="t.pdf"):
    d = fitz.open()
    build(d)
    p = tmp_path / name
    d.save(str(p))
    d.close()
    return p


def _first(d):
    p = d.new_page(width=595, height=842)
    _frame(p)
    p.insert_text((70, 60), "§ Tekst nad tablicej, obychnyj abzac dokumenta.", fontsize=9)
    p.insert_text((70, 100), "Tablica 3.4.", fontsize=9)
    p.insert_text((70, 112), "Perechen zagryaznyayushchih veshchestv", fontsize=9)
    rows = HEAD + [["Zemlyanye raboty", "", "", "", ""],
                   ["0301", "Azota dioksid\n(Dvuokis azota)", "3", "0,1000000", "1,000000"],
                   ["0337", "Ugleroda oksid", "4", "7,3787000E-\n09", "0,500000"],
                   ["Vsego veshchestv : 2", "", "", "0,1500000", "1,500000"]]
    _grid(p, 70, 120, COLS, 24, rows, {**HEAD_M, (2, 0): (1, 5), (5, 0): (1, 2)})
    return p


def test_grid_table_cells_header_caption_and_frame(tmp_path):
    from pmoos.ingest import loaders as L
    d = fitz.open(str(_doc(tmp_path, _first)))
    why: list = []
    (t,) = L.pdf_page_tables(d[0], _dec, why)
    assert [r for r, _bb in why] == ["рамка листа"]                    # рамка листа со штампом — не таблица
    assert t["caption"] == "Таблица 3.4. Perechen zagryaznyayushchih veshchestv"
    assert t["head"] == 2 and t["ncol"] == 5
    assert t["rows"] == [["Veshchestvo", None, "Klass", "Vybros", None],           # None — место объединённой ячейки
                         ["Kod", "Naimenovanie", None, "g/s", "t/god"],
                         ["Zemlyanye raboty", None, None, None, None],
                         ["0301", "Azota dioksid (Dvuokis azota)", "3", "0,1000000", "1,000000"],   # строки ячейки — в одну
                         ["0337", "Ugleroda oksid", "4", "7,3787000E-09", "0,500000"],              # число с порядком цело
                         ["Vsego veshchestv : 2", None, "", "0,1500000", "1,500000"]]
    assert t["first"] is False and t["last"] is True


def test_unreliable_grid_is_not_returned(tmp_path):
    from pmoos.ingest import loaders as L

    def cross(d):                       # слово лежит поперёк границы граф — сетка определена неверно
        p = d.new_page(width=595, height=842)
        _grid(p, 70, 120, COLS, 24, HEAD + [["0301", "Azota dioksid", "3", "0,1", "1,0"]], HEAD_M)
        p.insert_text((95, 185), "dlinnoeslovopoperekgranicy", fontsize=8)

    def no_head(d):                     # шапки нет: первая строка — числа
        p = d.new_page(width=595, height=842)
        _grid(p, 70, 120, COLS, 24, [["0301", "Azota dioksid", "3", "0,1", "1,0"], ["0337", "Ugleroda oksid", "4", "0,2", "2,0"]])

    def rotated(d):
        p = d.new_page(width=595, height=842)
        _grid(p, 70, 120, COLS, 24, HEAD + [["0301", "Azota dioksid", "3", "0,1", "1,0"]], HEAD_M)
        p.set_rotation(90)

    why: list = []
    assert L.pdf_page_tables(fitz.open(str(_doc(tmp_path, cross, "a.pdf")))[0], _dec, why) == []
    assert why[-1][0] == "слово вне ячеек или поперёк границы граф"
    (t,) = L.pdf_page_tables(fitz.open(str(_doc(tmp_path, no_head, "b.pdf")))[0], _dec)
    assert t["head"] == 0                                              # сетка надёжна, но шапки нет …
    g = L._PdfGridTables("b.pdf")
    g.add(fitz.open(str(tmp_path / "b.pdf"))[0], 1)
    assert g.units == {} and g.stat["no_header"] == 1                  # … такая таблица в индекс не идёт
    why = []
    assert L.pdf_page_tables(fitz.open(str(_doc(tmp_path, rotated, "c.pdf")))[0], _dec, why) == []
    assert why == [("страница с поворотом", None)]


def test_text_spilled_into_next_row_makes_table_unreliable(tmp_path):
    # в отчёте УПРЗА (том 6.1, стр. 291) наименование не поместилось в свою строку, и его хвост «)» напечатан в строке
    # следующего вещества: «0410 | ) Метан». Таблица в самом PDF перепутана — не выдаётся
    from pmoos.ingest import loaders as L

    def spilled(d):
        p = d.new_page(width=595, height=842)
        _grid(p, 70, 120, COLS, 24, HEAD + [["0337", "Ugleroda oksid (Uglerod okis;\nugarnyj", "4", "0,1", "1,0"],
                                           ["0410", ") Metan", "", "0,2", "2,0"]], HEAD_M)

    def torn(d):                        # хвост строки, разорванной страницей, — первая строка таблицы: это не признак
        p = d.new_page(width=595, height=842)
        _grid(p, 70, 120, COLS, 24, HEAD + [["", "metilenoksid)", "", "", ""], ["2704", "Benzin (neftyanoj)", "4", "0,2", "2,0"]],
              HEAD_M)

    why: list = []
    assert L.pdf_page_tables(fitz.open(str(_doc(tmp_path, spilled, "a.pdf")))[0], _dec, why) == []
    assert why[-1][0] == "текст ячейки перешёл в соседнюю строку таблицы"
    (t,) = L.pdf_page_tables(fitz.open(str(_doc(tmp_path, torn, "b.pdf")))[0], _dec)
    assert t["rows"][2] == ["", "metilenoksid)", "", "", ""] and t["head"] == 2
    assert L._pdf_text_spilled([["a (b", "x"], ["c) d", "y"]]) and not L._pdf_text_spilled([["a (b)", "x"], ["c) d", "y"]])


def _two_pages(d, same_grid=True, text_between=False):
    p1 = d.new_page(width=595, height=842)
    _frame(p1, "30")
    p1.insert_text((70, 60), "§ Tekst nad tablicej.", fontsize=9)
    p1.insert_text((70, 688), "Tablica 7.5. Raschet platy za razmeshchenie othodov", fontsize=9)
    _grid(p1, 70, 696, COLS, 24, HEAD + [["0301", "Azota dioksid", "3", "0,1000000", "1,000000"]], HEAD_M)
    if text_between:
        p1.insert_text((70, 782), "Tekst pod tablicej na toj zhe stranice.", fontsize=9)
    p2 = d.new_page(width=595, height=842)
    _frame(p2, "31")
    p2.insert_text((300, 30), "31", fontsize=9)                        # номер листа сверху — не текст над таблицей
    p2.insert_text((560, 400), "§", fontsize=6)
    cols = COLS if same_grid else (60, 150, 50, 80, 80)
    _grid(p2, 70, 40, cols, 24, [["0337", "Ugleroda oksid", "4", "0,0500000", "0,500000"],
                                 ["Vsego veshchestv : 2", "", "", "0,1500000", "1,500000"]], {(1, 0): (1, 2)})


def test_headless_part_on_next_page_gets_header_and_caption(tmp_path):
    from pmoos.ingest import loaders as L
    d = fitz.open(str(_doc(tmp_path, _two_pages)))
    g = L._PdfGridTables("t.pdf")
    real = L.decode_garbled_text
    L.decode_garbled_text = _dec
    try:
        for i, page in enumerate(d, start=1):
            g.add(page, i)
    finally:
        L.decode_garbled_text = real
    (u1,), (u2,) = g.units[1], g.units[2]
    assert u1["loc"] == "стр. 1 (таблица)" and u1["is_table"]
    assert u1["text"].splitlines() == ["Таблица 7.5. Raschet platy za razmeshchenie othodov",
                                       "Veshchestvo |  | Klass | Vybros", "Kod | Naimenovanie |  | g/s | t/god",
                                       "0301 | Azota dioksid | 3 | 0,1000000 | 1,000000"]
    # часть таблицы без шапки на следующей странице с той же сеткой граф: шапка и подпись начала — от первой части
    assert u2["text"].splitlines() == [
        "Продолжение таблицы (начало на стр. 1): Таблица 7.5. Raschet platy za razmeshchenie othodov",
        "Veshchestvo |  | Klass | Vybros", "Kod | Naimenovanie |  | g/s | t/god",
        "0337 | Ugleroda oksid | 4 | 0,0500000 | 0,500000", "Vsego veshchestv : 2 |  |  | 0,1500000 | 1,500000"]
    assert u2["header"].splitlines()[1:] == ["Veshchestvo |  | Klass | Vybros", "Kod | Naimenovanie |  | g/s | t/god"]


@pytest.mark.parametrize("kw", [{"same_grid": False}, {"text_between": True}])
def test_headless_part_is_dropped_when_not_a_sure_continuation(tmp_path, kw):
    # другая сетка граф или текст под первой частью — это не продолжение: таблица без шапки в индекс не идёт
    from pmoos.ingest import loaders as L
    d = fitz.open(str(_doc(tmp_path, lambda dd: _two_pages(dd, **kw))))
    g = L._PdfGridTables("t.pdf")
    for i, page in enumerate(d, start=1):
        g.add(page, i)
    assert sorted(g.units) == [1] and g.stat["no_header"] == 1


def _fake_garbled(monkeypatch):
    """Страница с «§» считается страницей с испорченной кодировкой шрифта, «восстановление» — _dec."""
    from pmoos.ingest import loaders as L
    monkeypatch.setattr(L, "_ipa_ratio", lambda t: 0.5 if "§" in (t or "") else 0.0)
    monkeypatch.setattr(L, "decode_garbled_text", _dec)
    monkeypatch.setattr(L, "is_garbled", lambda t, **k: False)
    return L


def test_extract_pdf_adds_table_units_only_for_decoded_pages_and_keeps_text(tmp_path, monkeypatch):
    L = _fake_garbled(monkeypatch)

    def build(d):
        _first(d)                                   # стр. 1 — «испорченная кодировка» (есть «§»)
        p = d.new_page(width=595, height=842)       # стр. 2 — обычный шрифт: таблицы берёт pdfplumber, как раньше
        p.insert_text((70, 60), "Obychnaya stranica s tekstom i tablicej dlya pdfplumber.", fontsize=9)
        _grid(p, 70, 120, COLS, 24, HEAD + [["0301", "Azota dioksid", "3", "0,1", "1,0"]], HEAD_M)

    path = _doc(tmp_path, build)
    pages = L.extract_pdf(path, ocr=False)
    text_units = [p for p in pages if not p["is_table"]]
    tabs1 = [p for p in pages if p["is_table"] and p["loc"] == "стр. 1 (таблица)"]
    assert [p["loc"] for p in text_units] == ["стр. 1", "стр. 2"]
    (t,) = tabs1
    assert t["text"].splitlines()[0] == "Таблица 3.4. Perechen zagryaznyayushchih veshchestv"
    assert "0337 | Ugleroda oksid | 4 | 7,3787000E-09 | 0,500000" in t["text"]
    assert "717/14/15" not in t["text"] and "Izm" not in t["text"]                 # штамп в таблицу не попал
    assert t["header"].splitlines() == ["Таблица 3.4. Perechen zagryaznyayushchih veshchestv",
                                        "Veshchestvo |  | Klass | Vybros", "Kod | Naimenovanie |  | g/s | t/god"]
    # текст страниц — тот же, что без поиска таблиц
    monkeypatch.setattr(L._PdfGridTables, "add", lambda self, page, i: None)
    plain = L.extract_pdf(path, ocr=False)
    assert [p for p in plain if not p["is_table"]] == text_units
    assert not [p for p in plain if p["loc"] == "стр. 1 (таблица)"]                # до v0.63 таблиц этой страницы не было
    assert [p for p in plain if p["is_table"]] == [p for p in pages if p["is_table"] and p["loc"] != "стр. 1 (таблица)"]


def test_grid_table_chunks_are_marked_and_do_not_change_page_text(tmp_path, monkeypatch):
    # таблица по линиям сетки повторяет текст своей страницы: её куски помечены (table_src = «grid») и в «текст
    # страницы» для сверки значений генерации не добавляются — после переиндексации тома он тот же, что был
    L = _fake_garbled(monkeypatch)
    from pmoos.ingest.chunking import build_chunks
    from pmoos.pipeline import section_gen as G
    pages = L.extract_pdf(_doc(tmp_path, _first), ocr=False)
    ch = build_chunks(project="X", file_rel="том.pdf", section_code="OOS", doc_sha="0", pages=pages)
    tab = [c for c in ch if c["payload"]["is_table"]]
    assert tab and all(c["payload"]["table_src"] == "grid" for c in tab)
    assert all("table_src" not in c["payload"] for c in ch if not c["payload"]["is_table"])

    class Corpus:
        texts = [c["text"] for c in ch]
        payloads = [c["payload"] for c in ch]
    G._CORPUS.clear()
    got = G._corpus_pages("X", Corpus())
    assert got == {("том.pdf", "1"): [c["text"] for c in ch if not c["payload"]["is_table"]]}
    # таблица pdfplumber (обычный шрифт) такой пометки не несёт и, как раньше, входит в текст страницы
    plain = build_chunks(project="X", file_rel="том.pdf", section_code="OOS", doc_sha="0",
                         pages=[{"loc": "стр. 2", "text": "Текст страницы два.", "is_table": False},
                                {"loc": "стр. 2 (таблица)", "text": "Код | Наименование\n0301 | Азота диоксид", "is_table": True}])
    assert all("table_src" not in c["payload"] for c in plain)
    G._CORPUS.clear()

    class Corpus2:
        texts = [c["text"] for c in plain]
        payloads = [c["payload"] for c in plain]
    assert len(G._corpus_pages("X", Corpus2())[("том.pdf", "2")]) == 2
    G._CORPUS.clear()


def test_time_budget_stops_table_search_and_says_so(tmp_path, monkeypatch, capsys):
    L = _fake_garbled(monkeypatch)
    monkeypatch.setattr(L, "PDF_TABLE_BUDGET_S", -1.0)

    def build(d):
        _first(d)
        _first(d)

    pages = L.extract_pdf(_doc(tmp_path, build), ocr=False)
    assert [p["loc"] for p in pages if not p["is_table"]] == ["стр. 1", "стр. 2"]   # текст страниц на месте
    assert [p["loc"] for p in pages if p["is_table"]] == ["стр. 1 (таблица)"]       # дальше таблицы не искались
    out = capsys.readouterr().out
    assert "поиск таблиц по линиям остановлен на стр. 1" in out and "только текстом" in out


def test_library_failure_leaves_page_as_before(tmp_path, monkeypatch):
    L = _fake_garbled(monkeypatch)
    path = _doc(tmp_path, _first)

    class Boom:
        rotation = 0

        def find_tables(self):
            raise RuntimeError("сбой")

    why: list = []
    assert L.pdf_page_tables(Boom(), _dec, why) == [] and why[0][0].startswith("сбой библиотеки")
    monkeypatch.setattr(L, "pdf_page_tables", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("сбой")))
    pages = L.extract_pdf(path, ocr=False)
    assert [p["loc"] for p in pages] == ["стр. 1"]
