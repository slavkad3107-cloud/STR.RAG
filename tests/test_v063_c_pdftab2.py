# -*- coding: utf-8 -*-
"""v0.63, линза C, круг 2 — таблицы PDF по линиям сетки: R63C-01 (название), R63C-05 (пределы), R63C-06 (отбраковка).

R63C-01. Таблица без подписи «Таблица N» уходила в базу без названия (тома Опочки: 194 из 390; отчёт УПРЗА «Выбросы
источников по веществам» — пять таблиц подряд с одной шапкой, вещество не названо ни в одной). Теперь первой строкой
стоит текст прямо над таблицей («Над таблицей: …»); таблица без подписи и без осмысленного текста над ней не
выдаётся — страница остаётся текстом, как раньше.
R63C-05. Время поиска растёт от числа ячеек и отрезков: страница оценивается до поиска, тяжёлая — под часовым.
R63C-06. Блок текста в рамке и искажённая шапка таблицей не выдаются.

PDF собирается здесь же (линии + текст встроенным шрифтом, латиницей); «восстановление кодировки» — подстановка."""
from __future__ import annotations

import time

import pytest

fitz = pytest.importorskip("fitz")

COLS = (40, 170, 50, 80, 80)
HEAD = [["Kod", "Naimenovanie", "Klass", "g/s", "t/god"]]
ROWS = [["0301", "Azota dioksid", "3", "0,1000000", "1,000000"], ["0337", "Ugleroda oksid", "4", "0,0500000", "0,500000"]]
HLINE = "Kod | Naimenovanie | Klass | g/s | t/god"


def _dec(s: str) -> str:
    for a, b in (("§", ""), ("Tablica", "Таблица"), ("Prodolzhenie tablicy", "Продолжение таблицы"), ("Izm", "Изм"),
                 ("Kol.uch", "Кол.уч"), ("List", "Лист"), ("Podp.", "Подп."), ("Data", "Дата")):
        s = (s or "").replace(a, b)
    return s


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
    return ys[-1]


def _page(d, sheet="30", frame=True):
    """Страница с рамкой листа: поле и штамп внизу («Изм | Кол.уч | Лист | № док. | Подп. | Дата», шифр, лист)."""
    p = d.new_page(width=595, height=842)
    if frame:
        p.draw_rect(fitz.Rect(20, 15, 580, 825), width=1)
        p.draw_line((20, 790), (580, 790), width=1)
        for x in (60, 100, 140, 190, 240, 280, 520):
            p.draw_line((x, 790), (x, 825), width=1)
        p.draw_line((20, 808), (280, 808), width=1)
        for x, t in ((22, "Izm"), (62, "Kol.uch"), (102, "List"), (142, "N dok."), (192, "Podp."), (242, "Data")):
            p.insert_text((x, 821), t, fontsize=7)
        p.insert_text((290, 812), "717/14/15-P-1/OOS", fontsize=9)
        p.insert_text((540, 812), sheet, fontsize=9)
    return p


def _text(p, y, *lines, x=70, pitch=12):
    for k, ln in enumerate(lines):
        p.insert_text((x, y + pitch * k), ln, fontsize=9)
    return y + pitch * (len(lines) - 1)


def _run(tmp_path, build, finish=True):
    from pmoos.ingest import loaders as L
    d = fitz.open()
    build(d)
    path = tmp_path / "t.pdf"
    d.save(str(path))
    d.close()
    d = fitz.open(str(path))
    g = L._PdfGridTables("t.pdf")
    real = L.decode_garbled_text
    L.decode_garbled_text = _dec
    try:
        for i, page in enumerate(d, start=1):
            g.add(page, i)
    finally:
        L.decode_garbled_text = real
    if finish:
        g.finish()
    return g


def _firsts(g):
    return {i: [u["text"].splitlines()[0] for u in us] for i, us in sorted(g.units.items())}


# ───────────── R63C-01: название над таблицей ─────────────
def test_r2_text_above_table_becomes_its_name(tmp_path):
    # три таблицы «Выбросы источников по веществам» подряд: над каждой — «Вещество: …». До круга 2 первая строка
    # каждой единицы — шапка: вещества в куске нет
    def build(d):
        p = _page(d)
        _text(p, 50, "§ Obychnyj abzac dokumenta, kotoryj k tablice ne otnositsya.")
        y = 90
        for name in ("Veshchestvo: 0301 Azota dioksid (Dvuokis azota)", "Veshchestvo: 0304 Azot (II) oksid",
                     "Veshchestvo: 0330\nSera dioksid"):
            y = _text(p, y, *name.split("\n"))
            y = _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS[:1]) + 30

    g = _run(tmp_path, build)
    (u1, u2, u3) = g.units[1]
    assert u1["text"].splitlines() == ["Над таблицей: Veshchestvo: 0301 Azota dioksid (Dvuokis azota)", HLINE,
                                       "0301 | Azota dioksid | 3 | 0,1000000 | 1,000000"]
    assert u2["text"].splitlines()[0] == "Над таблицей: Veshchestvo: 0304 Azot (II) oksid"
    assert u3["text"].splitlines()[0] == "Над таблицей: Veshchestvo: 0330 Sera dioksid"          # название в две строки
    assert u1["header"].splitlines() == [u1["text"].splitlines()[0], HLINE]      # и в приклейке к продолжениям куска
    assert g.stat["tables"] == 3 and g.stat["no_title"] == 0
    assert all("_root" not in u and "_top" not in u for u in g.units[1])        # служебных полей в единице нет


def test_r2_caption_still_wins_and_long_caption_is_a_caption(tmp_path):
    def build(d):
        p = _page(d)
        y = _text(p, 60, "Tablica 3.4. Perechen veshchestv")
        y = _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS) + 40
        # подпись в семь строк (том 6.1, стр. 20) — подпись, а не «текст над таблицей» из её хвоста
        y = _text(p, y, "Tablica 2.1.", *[f"Rekomendacii po ispolzovaniyu pochv, stroka {k} dlinnogo nazvaniya" for k in range(1, 7)])
        _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS)

    g = _run(tmp_path, build)
    a, b = _firsts(g)[1]
    assert a == "Таблица 3.4. Perechen veshchestv"
    assert b.startswith("Таблица 2.1. Rekomendacii po ispolzovaniyu pochv, stroka 1") and "stroka 5" in b


@pytest.mark.parametrize("above", ["", "31", "far", "stamp"])
def test_r2_table_without_caption_and_meaningful_text_is_not_emitted(tmp_path, above):
    # ни подписи, ни текста: над таблицей пусто / только номер листа / текст далеко / строка штампа
    def build(d):
        p = _page(d)
        if above == "31":
            p.insert_text((300, 34), "31", fontsize=9)
        elif above == "far":
            _text(p, 60, "§ Abzac daleko nad tablicej, k nej ne otnositsya.")
        elif above == "stamp":
            _text(p, 190, "Izm Kol.uch List N dok. Podp. Data")
        _grid(p, 70, 200 if above else 40, COLS, 18, HEAD + ROWS)

    g = _run(tmp_path, build)
    assert not g.units and g.stat["no_title"] == 1 and g.stat["tables"] == 0


def test_r2_untitled_table_page_stays_text_and_log_says_so(tmp_path, monkeypatch, capsys):
    from pmoos.ingest import loaders as L
    monkeypatch.setattr(L, "is_garbled", lambda t: "§" in (t or ""))
    monkeypatch.setattr(L, "decode_garbled_text", _dec)
    monkeypatch.setattr(L, "_ipa_ratio", lambda t: 0.5 if "§" in (t or "") else 0.0)
    d = fitz.open()
    p = _page(d)
    p.insert_text((560, 400), "§", fontsize=6)
    _grid(p, 70, 40, COLS, 18, HEAD + ROWS)
    path = tmp_path / "t.pdf"
    d.save(str(path))
    d.close()
    pages = L.extract_pdf(path, ocr=False)
    assert [u["loc"] for u in pages] == ["стр. 1"] and "0301" in pages[0]["text"]       # текст страницы — как раньше
    assert "без подписи и текста над таблицей — не взято: 1" in capsys.readouterr().out


def test_r2_only_lines_close_to_the_table_make_the_name(tmp_path):
    def build(d):
        p = _page(d)
        # абзац, пустая строка, строка-название: в название идёт только строка вплотную к таблице
        y = _text(p, 60, "§ Abzac teksta nad nazvaniem tablicy idet v dve stroki i konchaetsya", "tochkoj v konce vtoroj stroki.")
        y = _text(p, y + 26, "Posty izmereniya fonovyh koncentracij")
        y = _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS) + 30
        # длинный абзац прямо над таблицей: его конец, не длиннее предела
        y = _text(p, y, *[f"Stroka {k} dlinnogo abzaca nad tablicej, v kotoroj dovolno mnogo slov, chtoby ona byla dlinnoj i polnoj" for k in range(1, 6)])
        y = _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS) + 30
        # заголовок, под ним перечень обозначений с точкой в конце: название — заголовок
        y = _text(p, y, "Parametry istochnikov vybrosov")
        y = _text(p, y + 22, "Tipy istochnikov:", "1 - Tochechnyj;", "2 - Linejnyj;", "12 - Peredvizhnoj.", pitch=10)
        _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS)

    from pmoos.ingest import loaders as L
    a, b, c = _firsts(_run(tmp_path, build))[1]
    assert a == "Над таблицей: Posty izmereniya fonovyh koncentracij"
    assert b.startswith("Над таблицей: … ") and b.endswith("Stroka 5 dlinnogo abzaca nad tablicej, v kotoroj dovolno mnogo slov, chtoby ona byla dlinnoj i polnoj")
    assert len(b) <= len("Над таблицей: … ") + L.PDF_TITLE_MAX and "Stroka 3" not in b
    assert c == "Над таблицей: Parametry istochnikov vybrosov"


def test_r2_table_right_under_another_takes_its_name(tmp_path):
    def build(d):
        p = _page(d)
        y = _text(p, 60, "Raschetnye ploshchadki")
        y = _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS)
        _grid(p, 70, y + 12, (60, 150, 50, 80, 80), 18, [["Tip", "Opisanie", "Zona", "Shag", "Vysota"]] + ROWS)   # без текста между
        q = _page(d, "31")
        y = _grid(q, 70, 40, COLS, 18, HEAD + ROWS)                    # верхняя без названия — и нижняя без названия
        _grid(q, 70, y + 12, (60, 150, 50, 80, 80), 18, [["Tip", "Opisanie", "Zona", "Shag", "Vysota"]] + ROWS)

    g = _run(tmp_path, build)
    assert _firsts(g) == {1: ["Над таблицей: Raschetnye ploshchadki"] * 2}
    assert g.units[1][1]["text"].splitlines()[1] == "Tip | Opisanie | Zona | Shag | Vysota" and g.stat["no_title"] == 2


def _bottom_table(p, y, cap, rows):
    y = _text(p, y, *cap)
    return _grid(p, 70, y + 6, COLS, 18, rows)


def test_r2_first_table_of_page_headless_part_and_same_header(tmp_path):
    def build(d):
        p = _page(d)
        _text(p, 60, "§ Tekst.")
        _bottom_table(p, 720, ["Veshchestvo: 0301 Azota dioksid"], HEAD + ROWS[:1])           # до конца поля страницы
        q = _page(d, "31")
        _grid(q, 70, 40, COLS, 18, ROWS[1:] + [["Itogo:", "", "", "0,1500000", "1,500000"]])   # без шапки, та же сетка
        _bottom_table(q, 700, ["Tablica 5.5. Lom betonnyh izdelij"], HEAD + ROWS[:1])
        _text(q, 770, "Demontazh trub 57,3 143,6")                     # под сеткой — оборванная страницей строка
        r = _page(d, "32")
        _grid(r, 73, 40, COLS, 18, HEAD + ROWS[1:])                    # та же шапка, сетка сдвинута на 3 пункта

    f = _firsts(_run(tmp_path, build))
    assert f[2][0] == "Продолжение таблицы (начало на стр. 1): Veshchestvo: 0301 Azota dioksid"      # без «Над таблицей»
    assert f[3] == ["Продолжение таблицы (начало на стр. 2): Таблица 5.5. Lom betonnyh izdelij"]


def test_r2_first_table_of_page_caption_left_on_previous_page(tmp_path):
    def build(d):
        p = _page(d)
        _text(p, 60, "§ Tekst razdela.")
        _text(p, 760, "Tablica 5.3.", "Perechen othodov rekonstrukcii")   # подпись в конце страницы, таблица — на следующей
        q = _page(d, "31")
        _grid(q, 70, 40, COLS, 18, HEAD + ROWS)
        # таблица начата на странице вне сеток: подпись, название, шапка и строка — текстом (сетка слита с рамкой)
        _text(q, 700, "Tablica 5.10.", "Perechen veshchestv", "Kod Naimenovanie Klass g/s t/god", "0301 Azota dioksid 3 0,1 1,0")
        r = _page(d, "32")
        _grid(r, 70, 40, COLS, 18, HEAD + ROWS[1:])
        # подпись, за которой идёт посторонний текст: к таблице следующей страницы не относится
        _text(r, 690, "Tablica 5.11. Svodka")
        _text(r, 730, "Posle podpisi idet postoronnij tekst bez slov shapki tablicy,", "eshche stroka teksta.",
              "i eshche odna stroka.", "i poslednyaya stroka.")
        s = _page(d, "33")
        _grid(s, 70, 40, COLS, 18, HEAD + ROWS)

    g = _run(tmp_path, build)
    assert _firsts(g) == {2: ["Таблица 5.3. Perechen othodov rekonstrukcii"],
                          3: ["Продолжение таблицы (начало на стр. 2): Таблица 5.10. Perechen veshchestv"]}
    assert g.stat["no_title"] == 1


def test_r2_prev_caption_rules():
    from pmoos.ingest.loaders import _pdf_prev_caption as f
    head = ["Категории загрязнения почв | Рекомендации по использованию почв"]
    T = True
    # подпись из одного номера: название — следующая строка, даже начатая словом шапки; дальше — та же шапка
    after = [("Текст.", False), ("Таблица 2.1.", False), ("Рекомендации по использованию почв разных категорий", T),
             ("Категории загрязнения почв Рекомендации по использованию почв", False), ("Чистая Без ограничений", T)]
    assert f(after, head) == ("Таблица 2.1. Рекомендации по использованию почв разных категорий", True)
    assert f(after[:3], head) == ("Таблица 2.1. Рекомендации по использованию почв разных категорий", False)
    # подпись с названием в строке: строка, начатая словом шапки, — уже шапка
    after2 = [("Таблица 7.2 Мероприятия", False), ("Категории загрязнения почв Рекомендации по использованию почв", T)]
    assert f(after2, head) == ("Таблица 7.2 Мероприятия", True)
    assert f([("Таблица 7.2 Мероприятия", False), ("Посторонний текст после подписи.", False)], head) == ("", False)
    assert f([], head) == ("", False) and f([("Просто текст", False)], head) == ("", False)
    assert f(["Таблица 9.1. Название"], head) == ("Таблица 9.1. Название", False)             # строки без признака — тоже


def test_r2_running_header_is_not_a_name(tmp_path):
    def build(d, tops):
        for k, top in enumerate(tops):
            p = _page(d, str(30 + k))
            y = _text(p, 50, top)
            _grid(p, 70, y + 6, COLS, 18, HEAD + ROWS)

    # одна и та же строка вверху трёх страниц подряд (номер листа меняется) — колонтитул: таблиц нет
    g = _run(tmp_path, lambda d: build(d, [f"Proektnaya dokumentaciya OOS, list {k}" for k in (1, 2, 3)]))
    assert not g.units and g.stat["no_title"] == 3 and g.stat["tables"] == 0
    # разные названия вверху страниц и одно название на двух страницах не подряд — названия
    g = _run(tmp_path, lambda d: build(d, ["Veshchestvo: 0301 Azota dioksid", "Veshchestvo: 0304 Azot oksid",
                                           "Veshchestvo: 0301 Azota dioksid", "Veshchestvo: 0330 Sera dioksid"]))
    assert sorted(g.units) == [1, 2, 3, 4] and g.stat["no_title"] == 0
    # до finish() таблицы с названием-колонтитулом ещё в списке: решение принимается по всему файлу
    g = _run(tmp_path, lambda d: build(d, ["Kolontitul toma"] * 3), finish=False)
    assert sorted(g.units) == [1, 2, 3]
    g.finish()
    assert not g.units


# ───────────── R63C-05: пределы по линиям, ячейкам и времени на страницу ─────────────
def _big_grid(d, n_rows, n_cols):
    p = d.new_page(width=595, height=842)
    x0, y0, w, h = 40, 60, 520, 700
    for r in range(n_rows + 1):
        p.draw_line((x0, y0 + r * h / n_rows), (x0 + w, y0 + r * h / n_rows))
    for c in range(n_cols + 1):
        p.draw_line((x0 + c * w / n_cols, y0), (x0 + c * w / n_cols, y0 + h))
    p.insert_text((45, 50), "Tablica 1. Bolshaya setka", fontsize=9)
    return p


def test_r2_grid_cost_counts_segments_and_cells(tmp_path):
    from pmoos.ingest import loaders as L
    d = fitz.open()
    _big_grid(d, 30, 6)
    p = _page(d)
    _grid(p, 70, 100, COLS, 18, HEAD + ROWS)
    path = tmp_path / "c.pdf"
    d.save(str(path))
    d = fitz.open(str(path))
    assert L._pdf_grid_cost(d[0]) == (38, 38, 31 * 7)                  # 31 + 7 линий, 31 уровень × 7 вертикалей
    npath, nseg, ncell = L._pdf_grid_cost(d[1])
    # рамка листа (прямоугольник — 4 стороны), 9 линий штампа, сетка 3×5 по сторонам ячеек: 3·6 + 4·5 отрезков
    assert nseg == 4 + 9 + 38 and ncell == (2 + 2 + 4) * (2 + 7 + 6 - 1)        # одна вертикаль сетки — на линии штампа


@pytest.mark.parametrize("kind", ["grid", "hatch"])
def test_r2_page_over_limits_is_not_searched(tmp_path, monkeypatch, capsys, kind):
    # сетка 200×40 — полминуты поиска, 300×60 — не дождаться; штриховка из тысяч коротких линий — больше минуты.
    # Теперь такая страница оценивается до поиска и остаётся текстом
    from pmoos.ingest import loaders as L
    called = []
    real = fitz.Page.find_tables
    monkeypatch.setattr(fitz.Page, "find_tables", lambda self, *a, **k: called.append(1) or real(self, *a, **k))
    d = fitz.open()
    if kind == "grid":
        _big_grid(d, 300, 60)
    else:
        p = d.new_page(width=1190, height=842)
        sh = p.new_shape()
        for k in range(6000):
            x, y = 20 + (k % 500) * 2.3, 20 + (k // 500) * 26
            sh.draw_line((x, y), (x, y + 20))
            sh.finish(width=0.2)
        sh.commit()
    path = tmp_path / "big.pdf"
    d.save(str(path))
    d = fitz.open(str(path))
    g = L._PdfGridTables("big.pdf")
    t0 = time.perf_counter()
    g.add(d[0], 1)
    assert time.perf_counter() - t0 < 5.0 and not called and not g.units and g.stat["limit"] == 1
    out = capsys.readouterr().out
    assert "стр. 1 — таблицы по линиям не искались (линий сетки" in out and "страница индексируется текстом" in out
    why: list = []                                          # прямой вызов поиска таблиц страницы защищён так же
    assert L.pdf_page_tables(d[0], None, why) == [] and why[0][0].startswith("страница сверх предела: линий сетки")
    assert not called
    # обычная страница под пределами ищется как раньше
    d2 = fitz.open()
    _big_grid(d2, 30, 6)
    g2 = L._PdfGridTables("ok.pdf")
    g2.add(d2[0], 1)
    assert called and g2.stat["limit"] == 0


def test_r2_time_limit_per_page_interrupts_the_search(tmp_path, monkeypatch, capsys):
    import sys
    from pmoos.ingest import loaders as L

    def step(n):
        return n + 1

    def slow(*a, **k):                                      # «поиск», который сам не кончится за разумное время
        n, end = 0, time.perf_counter() + 30
        while time.perf_counter() < end:
            n = step(n)
        return []

    monkeypatch.setattr(fitz.Page, "find_tables", slow)
    monkeypatch.setattr(L, "PDF_TABLE_WATCH", 0.0)          # под часовым — любая страница
    monkeypatch.setattr(L, "PDF_TABLE_PAGE_S", 0.3)
    d = fitz.open()
    _big_grid(d, 30, 6)
    before = sys.getprofile()
    g = L._PdfGridTables("slow.pdf")
    t0 = time.perf_counter()
    g.add(d[0], 1)
    assert time.perf_counter() - t0 < 5.0 and not g.units and g.stat["limit"] == 1
    assert "стр. 1 — таблицы по линиям не искались (поиск шёл дольше 0.3 с)" in capsys.readouterr().out
    assert sys.getprofile() is before                      # часовой снят
    assert L._with_deadline(lambda: step(4), 5.0) == 5 and sys.getprofile() is before
    with pytest.raises(L._PdfTableTimeout):
        L._with_deadline(slow, 0.2)
    assert not issubclass(L._PdfTableTimeout, Exception)   # «except Exception» внутри библиотеки его не проглотит


def test_r2_limits_in_extract_pdf_leave_text_and_report(tmp_path, monkeypatch, capsys):
    from pmoos.ingest import loaders as L
    monkeypatch.setattr(L, "is_garbled", lambda t: "§" in (t or ""))
    monkeypatch.setattr(L, "decode_garbled_text", _dec)
    monkeypatch.setattr(L, "_ipa_ratio", lambda t: 0.5 if "§" in (t or "") else 0.0)
    monkeypatch.setattr(L, "PDF_TABLE_MAX_CELLS", 100)
    d = fitz.open()
    p = _big_grid(d, 30, 6)
    p.insert_text((300, 780), "§ Tekst stranicy", fontsize=9)
    path = tmp_path / "t.pdf"
    d.save(str(path))
    d.close()
    pages = L.extract_pdf(path, ocr=False)
    assert [u["loc"] for u in pages] == ["стр. 1"] and "Tekst stranicy" in pages[0]["text"]
    out = capsys.readouterr().out
    assert "ячеек по оценке 217" in out and "страниц сверх предела линий или времени: 1" in out


# ───────────── R63C-06: строки сплошного текста и искажённая шапка ─────────────
def test_r2_prose_in_a_frame_is_not_a_table(tmp_path):
    from pmoos.ingest import loaders as L
    prose = [["gde N - srednegodovaya sutochnaya intensivnost dvizheniya", ""], ["Prinimaem dnevnuyu intensivnost 255 ed/chas", ""],
             ["Takim obrazom shumovye harakteristiki potokov", ""], ["po uchastku avtodorogi sostavyat", ""],
             ["L ekv = 60 dBA", "L maks = 64 dBA"], ["dlya dnevnogo vremeni sutok", ""], ["L noch = 50 dBA", "L maks = 60 dBA"]]
    d = fitz.open()
    p = _page(d)
    _text(p, 60, "Raschet shuma")
    _grid(p, 70, 70, (300, 150), 18, prose)
    # соседние случаи — таблицы: хвост из трёх строк с переносом названия; строки-разделы среди строк данных
    _text(p, 290, "Tablica 3.5. Hvost tablicy")
    _grid(p, 70, 300, COLS, 18, HEAD + [["", "kerosin dezodorirovannyj)", "", "", ""], ROWS[0]])
    _text(p, 420, "Tablica 3.6. Tablica s razdelami")
    sect = [[f"Razdel {k}", "", "", "", ""] for k in range(1, 5)]
    _grid(p, 70, 430, COLS, 18, HEAD + [x for s in sect for x in (s, ROWS[0], ROWS[1])][:11],
          {(r, 0): (1, 5) for r in (1, 4, 7, 10)})
    path = tmp_path / "p.pdf"
    d.save(str(path))
    d = fitz.open(str(path))
    why: list = []
    tabs = L.pdf_page_tables(d[0], _dec, why)
    assert [t["caption"] for t in tabs] == ["Таблица 3.5. Hvost tablicy", "Таблица 3.6. Таблица s razdelami"]
    assert "строки сплошного текста: больше половины строк — из одной ячейки" in [r for r, _bb in why]


@pytest.mark.parametrize("cell, ok", [("(m) Y", False), ("Y (m)", True), ("Y", True)])
def test_r2_header_cell_started_with_text_of_the_cell_above(tmp_path, cell, ok):
    # том 6.3, стр. 202: «(м)» из верхней ячейки шапки напечатано в нижней — «X | Y | X | (м) Y»
    from pmoos.ingest import loaders as L
    d = fitz.open()
    p = _page(d)
    _text(p, 60, "Tablica 4.1. Raschetnye ploshchadki")
    _grid(p, 70, 70, (60, 100, 100, 100), 18, [["Kod", "Koordinaty serediny", "", "Shirina"], ["", "X", cell, ""],
                                                ["1", "2,90", "425,55", "20,00"], ["2", "3,10", "430,00", "20,00"]],
          {(0, 0): (2, 1), (0, 1): (1, 2), (0, 3): (2, 1)})
    path = tmp_path / "h.pdf"
    d.save(str(path))
    d = fitz.open(str(path))
    why: list = []
    tabs = L.pdf_page_tables(d[0], _dec, why)
    assert bool(tabs) is ok
    assert ("текст ячейки шапки перешёл в строку ниже" in [r for r, _bb in why]) is (not ok)
    if ok:
        assert tabs[0]["head"] == 2 and tabs[0]["rows"][1][2] == cell


# ───────────── таблица сетки повторяет текст страницы: «текст страниц» перепроверки тот же ─────────────
def test_r2_grid_table_chunks_do_not_enter_page_text_of_reverify():
    # Опочка №49 на заново нарезанном томе: подпись «Таблица 5.3» таблицы сетки стр. 74 (взята с конца стр. 73)
    # давала «таблица 5.3 … стоит на стр. 73, 74» вместо «стр. 73» — кусок таблицы сетки попадал в текст страницы
    import json, pickle
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    paths = project_paths("ПроектСетка")
    paths["root"].mkdir(parents=True, exist_ok=True)
    vol, other = "Раздел ПД №6_ООС_том 6.2.pdf", "Раздел ПД №3_ТКР_том 3.1.pdf"
    paths["index_state"].write_text(json.dumps({"files": {vol: {"status": "done", "section": "OOS"},
                                                          other: {"status": "done", "section": "TKR"}}}), encoding="utf-8")
    rows = [(vol, "стр. 73", "Текст страницы. Таблица 5.3. Отходы, образующиеся при реконструкции", {}),
            (vol, "стр. 74", "материалов и изделий отход Семена газонных трав 0,1215", {}),
            (vol, "стр. 74 (таблица)", "Таблица 5.3. Отходы, образующиеся при реконструкции\nматериалов | отход\nСемена | 0,1215",
             {"is_table": True, "table_src": "grid"}),
            (vol, "стр. 150 (таблица)", "Код | Наименование\n0301 | Азота диоксид", {"is_table": True}),     # pdfplumber — как раньше
            (other, "стр. 5", "Расход битума 12,5 т", {}),
            (other, "стр. 5 (таблица)", "Материал | Расход\nБитум | 99,9 т", {"is_table": True, "table_src": "grid"})]
    with open(paths["root"] / "bm25_corpus.pkl", "wb") as f:
        pickle.dump({"count": len(rows), "ids": [str(k) for k in range(len(rows))], "texts": [r[2] for r in rows],
                     "payloads": [dict(r[3], file=r[0], loc=r[1]) for r in rows], "tokens": None}, f)
    V._PROJECT_KEYS.clear()
    rec = V._project_corpus("ПроектСетка")
    assert rec["pages"][(vol, 74)] == ["материалов и изделий отход Семена газонных трав 0,1215"]
    assert len(rec["pages"][(vol, 73)]) == 1 and len(rec["pages"][(vol, 150)]) == 1 and len(rec["pages"][(other, 5)]) == 1
    assert "12,5" in rec["text"] and "99,9" not in rec["text"]            # текст проекта (без томов ООС) — тоже без неё
    V._PROJECT_KEYS.clear()
