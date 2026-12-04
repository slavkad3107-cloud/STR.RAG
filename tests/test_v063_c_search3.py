# -*- coding: utf-8 -*-
"""v0.63, линза C, вторая допроверка (R_C, после круга 3) — находка-таблица по линиям сетки.

Р3-01. Одноимённые таблицы с равной оценкой (в томе три расчёта рассеивания, в каждом своя таблица «Параметры источников
выбросов»): правило круга 3 брало ближайшую к лучшей текстовой находке поиска темы, а та сама бывает из соседнего
расчёта — на Опочке таблица из названного в замечании приложения у 5 из 8 (у №59 правило увело её ИЗ названного
приложения). Теперь поиск темы получает страницы названного приложения, и среди равных первой идёт таблица с них.

Р3-02. Таблица на нескольких страницах: единица-таблица — часть на ОДНОЙ странице, продолжение — отдельная единица
«Продолжение таблицы (начало на стр. N): …». Находка приносила одну страницу таблицы (на Опочке так устроены 57 таблиц
из 305). Теперь части идут подряд, если вместе помещаются в окно таблицы: шапка один раз, название продолжения — на
границе страниц.

Р3-03. Продолжение ОДНОЙ строки длиннее куска (row_cont) приклеивалось с новой строки — строка таблицы рвалась надвое.
Р3-04. Продолжение без приклеенной шапки, строка которого начинается словом «Таблица» (перечень таблиц), принималось
за название новой таблицы. Куски делает настоящая нарезка (chunking.build_chunks)."""
from __future__ import annotations

import re

F = "том.pdf"
HEAD = "Код | Наименование вещества | Выброс, г/с | Выброс, т/год"


def _table(title: str, tag: str, n_rows: int, head: str = HEAD):
    rows = [f"{tag}{k:03d} | Вещество {tag} номер {k} с длинным наименованием, чтобы строка была длинной | 0,{k:04d} | 1,{k:04d}"
            for k in range(n_rows)]
    return title + "\n" + head + "\n" + "\n".join(rows), title + "\n" + head, rows


def _unit(loc: str, text: str, header: str) -> dict:
    return {"loc": loc, "text": text, "is_table": True, "origin": "grid", "header": header}


def _build(pages: list[dict]):
    from pmoos.ingest import chunking
    from pmoos.retrieval import hybrid as H
    ch = chunking.build_chunks(project="П", file_rel=F, section_code="OOS", doc_sha="0", pages=pages)
    corp = H._Corpus(ids=[c["id"] for c in ch], texts=[c["text"] for c in ch], payloads=[c["payload"] for c in ch])
    H.HybridRetriever._build_by_index(corp)
    return ch, corp


def _exp(corp, c, **kw):
    from pmoos.retrieval import hybrid as H
    (h,) = H.expand_hits([{"id": c["id"], "text": c["text"], "payload": c["payload"]}], corp.by_index, **kw)
    return h


def _of(ch, tag):
    return [c for c in ch if re.search(rf"(^|\n){tag}\d\d\d \| ", c["text"])]


TEXT = {"loc": "стр. 30", "text": "Расчёт платы за негативное воздействие приведён в таблице 7.5. " * 15, "is_table": False}


# ───────────── Р3-01: таблица из названного в замечании приложения ─────────────
def _hit(i, page, score, grid=False, f=F):
    pl = {"file": f, "page_number": str(page)}
    if grid:
        pl.update(table_src="grid", is_table=True)
    return {"id": i, "text": i, "payload": pl, "rerank_score": score}


def test_among_equal_same_name_tables_the_one_from_named_appendix_wins():
    from pmoos.retrieval import hybrid as H
    tabs = [_hit("g288", 288, 0.9936, True), _hit("g197", 197, 0.9935, True), _hit("g249", 249, 0.9933, True),
            _hit("gfar", 300, 0.60, True)]
    text = [_hit("t288", 288, 0.99), _hit("t195", 195, 0.95)]          # лучший текст поиска темы — из соседнего расчёта
    ids = lambda hs: [h["id"] for h in hs]                             # noqa: E731
    assert ids(H._grid_near_text(list(tabs), text)) == ["g288", "g249", "g197", "gfar"]          # правило круга 3
    # замечание называет приложение 4.2 (стр. 195–246): таблица с его страниц — первая
    assert ids(H._grid_near_text(list(tabs), text, [(F, 195, 246)])) == ["g197", "g288", "g249", "gfar"]
    # в названном приложении две таблицы — из них ближайшая к текстовой находке; остальные следом
    assert ids(H._grid_near_text(list(tabs), text, [(F, 247, 328)])) == ["g288", "g249", "g197", "gfar"]
    assert ids(H._grid_near_text(list(tabs), [_hit("t195", 195, 0.99)], [(F, 247, 328)])) == ["g249", "g288", "g197", "gfar"]
    # текстовой находки в этом файле нет — названные страницы всё равно решают
    assert ids(H._grid_near_text(list(tabs), [], [(F, 195, 246)]))[0] == "g197"
    # названы страницы другого файла или без таблиц — как без подсказки
    assert ids(H._grid_near_text(list(tabs), text, [("другой.pdf", 195, 246)])) == ["g288", "g249", "g197", "gfar"]
    assert ids(H._grid_near_text(list(tabs), text, [(F, 1, 10)])) == ["g288", "g249", "g197", "gfar"]
    # оценки различаются заметно — таблица из названного приложения лучшую не обходит
    far = [_hit("g288", 288, 0.99, True), _hit("g197", 197, 0.90, True)]
    assert ids(H._grid_near_text(list(far), text, [(F, 195, 246)])) == ["g288", "g197"]


class _Emb:
    dim = 2

    def __init__(self, order):
        self.rank = {t: k for k, t in enumerate(order)}

    def embed_queries(self, texts):
        import numpy as np
        return np.array([[1.0, 0.0] for _ in texts], dtype="float32")

    def embed_documents(self, texts):
        import numpy as np
        return np.array([[1.0 - 0.01 * self.rank[t], 0.0] for t in texts], dtype="float32")


class _Rer:
    def __init__(self, scores):
        self.scores = scores

    def rerank(self, query, pool, top=8):
        for c in pool:
            c["rerank_score"] = self.scores.get(c["id"], 0.0)
        return sorted(pool, key=lambda c: c["rerank_score"], reverse=True)[:top]


class _Store:
    def search(self, *a, **k):
        raise AssertionError("векторная база не нужна")

    def count(self, project):
        return 0

    def close(self):
        pass


def test_theme_search_takes_the_table_from_named_pages(monkeypatch):
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    cfg = load_config()
    cfg.set("retrieval.expand_context", False)
    cfg.set("retrieval.use_query_expansion", False)
    cfg.set("retrieval.use_bm25", False)
    tab = "Над таблицей: Параметры источников выбросов\nИсточник | Высота | Объём ГВС\n{} | 5 | 0,2"
    rows = [("t288", 288, "Параметры источников выбросов расчёта на период эксплуатации", {}),
            ("t197", 197, "Параметры источников выбросов расчёта на период реконструкции", {}),
            ("g197", 197, tab.format("5501"), {"is_table": True, "table_src": "grid"}),
            ("g249", 249, tab.format("6001"), {"is_table": True, "table_src": "grid"}),
            ("g288", 288, tab.format("6001 %"), {"is_table": True, "table_src": "grid"})]
    ids, texts = [r[0] for r in rows], [r[2] for r in rows]
    pls = [dict(r[3], file=F, chunk_index=k, page_number=str(r[1]), loc=f"стр. {r[1]}", section="OOS") for k, r in enumerate(rows)]
    r = H.HybridRetriever(cfg, embedder=_Emb(texts), store=_Store(),
                          reranker=_Rer({"t288": 0.98, "t197": 0.97, "g288": 0.9936, "g197": 0.9935, "g249": 0.9933}))
    corp = H._Corpus(ids=ids, texts=texts, payloads=pls)
    H.HybridRetriever._build_by_index(corp)
    r._corpus_cache["П"] = corp
    monkeypatch.setattr(r, "_inactive", lambda project: set())
    keys = {(F, k) for k in range(len(rows))}
    q = "параметры источников выбросов"
    plain = [h["id"] for h in r.search("П", q, top=2, candidates=5, chunks=keys)]
    named = [h["id"] for h in r.search("П", q, top=2, candidates=5, chunks=keys, grid_pages=[(F, 195, 246)])]
    assert plain == ["t288", "t197", "g288"]                         # по соседству с лучшим текстом — чужой расчёт
    assert named == ["t288", "t197", "g197"]                         # таблица из названного приложения; текст тот же
    # через batch_search подсказка доходит так же
    assert [h["id"] for h in r.batch_search("П", [q], top=2, candidates=5, chunks=keys, use_expansion=False,
                                            grid_pages=[(F, 195, 246)])[0]] == named


def test_pages_of_appendix_named_in_remark():
    from pmoos.pipeline import block1_answers as B

    class _R:
        def file_chunks(self, project, fname):
            return [{"chunk_index": 0, "page": 100, "text": "Текст раздела", "is_table": False, "id": "a"},
                    {"chunk_index": 1, "page": 195, "text": "Приложение 4.2\nРасчёт рассеивания, период реконструкции", "is_table": False, "id": "b"},
                    {"chunk_index": 2, "page": 247, "text": "Приложение 4.3\nРасчёт рассеивания, период эксплуатации", "is_table": False, "id": "c"},
                    {"chunk_index": 3, "page": 328, "text": "конец расчёта", "is_table": False, "id": "d"}]

    oos = {"6.1": "том 6.1.pdf", "6.2": "том 6.2.pdf"}
    rem = "Уточнить объём газовоздушной смеси для ДЭС. Том 6.1, приложение 4.2."
    assert B._named_app_pages("П", _R(), rem, "том 6.1.pdf", oos, {}) == [("том 6.1.pdf", 195, 246)]
    assert B._named_app_pages("П", _R(), "Уточнить высоту источника. Том 6.1, п. 3.2.", "том 6.1.pdf", oos, {}) == []
    assert B._named_app_pages("П", _R(), rem, "том 6.2.pdf", oos, {}) == []                 # приложение названо у другого тома
    assert B._named_app_pages("П", _R(), rem, "чужой.pdf", oos, {}) == []
    assert B._named_app_pages("П", object(), rem, "том 6.1.pdf", oos, {}) == []             # заглушка поиска без кусков файла


# ───────────── Р3-02: таблица на нескольких страницах ─────────────
def _three_pages(head2: str = HEAD, start: int = 109):
    t1, h1, r1 = _table("Таблица 7.5. Расчёт платы за негативное воздействие", "A", 20)
    t2, h2, r2 = _table(f"Продолжение таблицы (начало на стр. {start}): Таблица 7.5. Расчёт платы за негативное воздействие", "B", 4, head2)
    t3, h3, r3 = _table(f"Продолжение таблицы (начало на стр. {start}): Таблица 7.5. Расчёт платы за негативное воздействие", "C", 18, head2)
    other, ho, ro = _table("Таблица 7.6. Другая таблица той же страницы", "D", 3)
    ch, corp = _build([TEXT, _unit("стр. 109 (таблица)", t1, h1), _unit("стр. 110 (таблица)", t2, h2),
                       _unit("стр. 111 (таблица)", t3, h3), _unit("стр. 111 (таблица)", other, ho)])
    return ch, corp, r1, r2, r3, ro


def test_table_on_several_pages_comes_whole_with_one_header():
    ch, corp, r1, r2, r3, ro = _three_pages()
    assert len(_of(ch, "A")) >= 2 and len(_of(ch, "B")) == 1 and len(_of(ch, "C")) >= 2     # части по страницам, две разрезаны
    want = [c["id"] for c in _of(ch, "A") + _of(ch, "B") + _of(ch, "C")]
    for c in _of(ch, "A") + _of(ch, "B") + _of(ch, "C"):                   # с какого куска и с какой страницы ни найди
        h = _exp(corp, c)
        assert h["expanded_from"] == want
        pos = [h["text"].find(r) for r in r1 + r2 + r3]
        assert all(p >= 0 for p in pos) and pos == sorted(pos)             # все строки трёх страниц, по порядку
        assert all(h["text"].count(r) == 1 for r in r1 + r2 + r3) and not any(r in h["text"] for r in ro)
        assert h["text"].count(HEAD) == 1 and "(продолжение таблицы)" not in h["text"]      # шапка один раз
        assert h["text"].count("Продолжение таблицы (начало на стр. 109)") == 2             # границы страниц видны
        assert [p["page"] for p in h["parts"]] == sorted(p["page"] for p in h["parts"]) and {p["page"] for p in h["parts"]} == {109, 110, 111}
        assert h["text"][h["hit_offset"]:].split("\n")[0] in c["text"]     # окно контекста — у найденного куска
    (d,) = _of(ch, "D")
    assert _exp(corp, d)["expanded_from"] == [d["id"]]                     # соседняя таблица — сама по себе


def test_page_part_is_not_glued_to_another_table():
    from pmoos.retrieval import hybrid as H
    # продолжение названо, но шапка другая — другая таблица
    ch, corp, r1, r2, r3, _ro = _three_pages(head2="Показатель | Единица | Значение | Примечание")
    h = _exp(corp, _of(ch, "A")[0])
    assert all(r in h["text"] for r in r1) and not any(r in h["text"] for r in r2 + r3)
    # продолжение начато с другой страницы — не та таблица
    ch, corp, r1, r2, r3, _ro = _three_pages(start=108)
    h = _exp(corp, _of(ch, "A")[0])
    assert all(r in h["text"] for r in r1) and not any(r in h["text"] for r in r2 + r3)
    # одноимённые таблицы на соседних страницах без пометки продолжения — разные таблицы
    ta, ha, ra = _table("Над таблицей: Параметры источников выбросов", "P", 12)
    tb, hb, rb = _table("Над таблицей: Параметры источников выбросов", "Q", 12)
    ch, corp = _build([TEXT, _unit("стр. 197 (таблица)", ta, ha), _unit("стр. 198 (таблица)", tb, hb)])
    for tag, own, alien in (("P", ra, rb), ("Q", rb, ra)):
        h = _exp(corp, _of(ch, tag)[0])
        assert all(r in h["text"] for r in own) and not any(r in h["text"] for r in alien)
    assert H._grid_table_spans(corp.by_index, F, _of(ch, "P")[0]["payload"]["chunk_index"], _of(ch, "P")[0]["payload"]) \
        == [H._grid_span(corp.by_index, F, _of(ch, "P")[0]["payload"]["chunk_index"], _of(ch, "P")[0]["payload"])]


def test_table_on_several_pages_longer_than_window_stays_page_part():
    ch, corp, r1, r2, r3, _ro = _three_pages()
    whole = len(_exp(corp, _of(ch, "A")[0])["text"])
    h = _exp(corp, _of(ch, "B")[0], table_chars=whole - 1)                 # три страницы в окно не помещаются
    assert all(r in h["text"] for r in r2) and not any(r in h["text"] for r in r1 + r3)
    assert h["text"].startswith("Продолжение таблицы (начало на стр. 109)")               # своя страница, как раньше
    h = _exp(corp, _of(ch, "A")[1], table_chars=whole - 1)
    assert all(r in h["text"] for r in r1) and not any(r in h["text"] for r in r2 + r3) and h["text"].count(HEAD) == 1


# ───────────── Р3-03, Р3-04 ─────────────
def test_long_row_parts_are_joined_back_into_one_row():
    from pmoos.ingest import chunking
    long_row = "L000 | " + " ".join(f"слово{k}" for k in range(260)) + " | 0,5 | 1,5"
    _t, _h, rows = _table("x", "A", 3)
    text = "Таблица 5.1. Характеристика\n" + HEAD + "\n" + "\n".join([rows[0], long_row, rows[1], rows[2]])
    ch, corp = _build([TEXT, _unit("стр. 40 (таблица)", text, "Таблица 5.1. Характеристика\n" + HEAD)])
    grid = [c for c in ch if c["payload"].get("table_src") == "grid"]
    assert any(c["payload"].get("row_cont") for c in grid)                 # нарезка разрезала длинную строку
    for c in grid:
        h = _exp(corp, c)
        assert h["text"] == chunking.normalize_text(text)                  # до правки: длинная строка — в две строки таблицы
        assert long_row in h["text"]


def test_rows_starting_with_the_word_table_do_not_break_the_table():
    big = " | ".join(f"Графа {k} с очень длинным названием показателя и единицей измерения" for k in range(14))
    # строки длиннее 400 знаков: иначе нарезка примет первую строку данных за шапку и приклеит её к продолжениям
    rows = [f"Таблица {k} | " + " | ".join(f"значение {k}.{j} с длинным пояснением" for j in range(13)) for k in range(8)]
    text = "Таблица 9.3. Перечень таблиц раздела\n" + big + "\n" + "\n".join(rows)
    ch, corp = _build([TEXT, _unit("стр. 60 (таблица)", text, "Таблица 9.3. Перечень таблиц раздела\n" + big)])
    grid = [c for c in ch if c["payload"].get("table_src") == "grid"]
    assert len(grid) >= 3 and not any(c["payload"].get("table_head") for c in grid)        # шапку приклеить не удалось
    for c in (grid[0], grid[-1]):
        h = _exp(corp, c)
        assert h["expanded_from"] == [g["id"] for g in grid]               # до правки: один кусок
        assert all(h["text"].count(r + "\n") + h["text"].endswith(r) == 1 for r in rows)


# ───────────── Р3-06: мусор в скрытых настройках поиска ─────────────
def test_garbage_in_hidden_grid_settings_does_not_break_search(monkeypatch, capsys):
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    rows = [("t0", 10, "выбросы азота диоксида", {}), ("t1", 11, "выбросы азота оксида", {}),
            ("g0", 12, "Таблица 3.4. Выбросы азота диоксида\nКод | г/с\n0301 | 0,1", {"is_table": True, "table_src": "grid"}),
            ("g1", 13, "Над таблицей: Роза ветров\nС | Ю\n1 | 2", {"is_table": True, "table_src": "grid"})]

    def got(scores=None, **sets):
        cfg = load_config()
        cfg.set("retrieval.expand_context", False)
        cfg.set("retrieval.use_query_expansion", False)
        cfg.set("retrieval.use_bm25", False)
        for k, v in sets.items():
            cfg.set("retrieval." + k, v)
        ids, texts = [r[0] for r in rows], [r[2] for r in rows]
        pls = [dict(r[3], file=F, chunk_index=k, page_number=str(r[1]), loc=f"стр. {r[1]}", section="OOS") for k, r in enumerate(rows)]
        r = H.HybridRetriever(cfg, embedder=_Emb(texts), store=_Store(), reranker=_Rer(scores or {"t0": 0.9, "t1": 0.8, "g0": 0.95, "g1": 0.05}))
        corp = H._Corpus(ids=ids, texts=texts, payloads=pls)
        H.HybridRetriever._build_by_index(corp)
        r._corpus_cache["П"] = corp
        monkeypatch.setattr(r, "_inactive", lambda project: set())
        return [h["id"] for h in r.search("П", "выбросы азота диоксида", top=2, candidates=4, chunks={(F, k) for k in range(4)})]

    base = ["t0", "t1", "g0"]
    assert got() == base
    monkeypatch.setattr(H, "_BAD_SETTINGS", set())
    assert got(grid_tables_extra="да") == base and got(grid_tables_extra=None) == base      # до правки: ValueError / TypeError
    assert got(grid_tables_min_score="0,1") == base and got(grid_tables_min_score=None) == base
    out = capsys.readouterr().out
    assert out.count("retrieval.grid_tables_extra") == 1 and "не число" in out             # сказано один раз
    both = {"t0": 0.9, "t1": 0.8, "g0": 0.95, "g1": 0.85}                                  # обе таблицы — по теме
    assert got(both, grid_tables_extra="2") == ["t0", "t1", "g0", "g1"]                    # число строкой читается
    assert got(both, grid_tables_extra=2, grid_tables_min_score="0,9") == base             # «0,9» с запятой — это 0,9
    assert got(grid_tables_extra=0) == ["t0", "t1"] and got(grid_tables_min_score=0.99) == ["t0", "t1"]


# ───────────── Р3-05: окно фрагмента в генерации раздела ─────────────
def test_generation_window_shows_header_and_found_rows_of_grid_table():
    from pmoos.pipeline import section_gen as G
    cell = "Мероприятие по мониторингу состояния окружающей среды в период реконструкции объекта"
    rows = [f"{k} | {cell} номер {k} | {cell} | ежеквартально | подрядчик" for k in range(24)]
    text, header, _r = "Таблица 5.12. Мониторинг\nN | Мероприятие | Содержание | Срок | Исполнитель\n" + "\n".join(rows), \
        "Таблица 5.12. Мониторинг\nN | Мероприятие | Содержание | Срок | Исполнитель", rows
    ch, corp = _build([TEXT, _unit("стр. 89 (таблица)", text, header)])
    grid = [c for c in ch if c["payload"].get("table_src") == "grid"]
    assert len(grid) >= 4
    for c in grid:
        h = _exp(corp, dict(c, payload=dict(c["payload"], text=c["text"])))        # в находке из базы текст куска — в записи
        win = G._hit_window(h, 1500, 3500)
        own = [r for r in rows if r in c["text"]]
        assert len(win) <= 3500 and win.startswith("Таблица 5.12. Мониторинг N | Мероприятие")       # название и шапка
        assert all(" ".join(r.split()) in win for r in own), grid.index(c)       # до правки: с третьего куска — ни одной
    # короткая таблица — целиком, даже если её строки не «густые» (длинные ячейки)
    short = "Таблица 1.1. ТЭП\nПоказатель | Значение\n" + "\n".join(f"Показатель {k} с длинным описанием того, что именно измеряется | {k}" for k in range(30))
    ch, corp = _build([TEXT, _unit("стр. 16 (таблица)", short, "Таблица 1.1. ТЭП\nПоказатель | Значение")])
    g = [c for c in ch if c["payload"].get("table_src") == "grid"]
    h = _exp(corp, dict(g[-1], payload=dict(g[-1]["payload"], text=g[-1]["text"])))
    assert len(h["text"]) > 1500 and G._hit_window(h, 1500, 3500) == " ".join(h["text"].split())
    # не таблица сетки — прежнее окно
    plain = {"id": "x", "text": "слово " * 900, "payload": {"file": F, "loc": "стр. 5", "text": "слово " * 300}}
    assert len(G._hit_window(plain, 1500, 3500)) == 1500



# ───────────── круг 4: Р3-02 — часть таблицы, не поместившейся в окно, говорит, где остальное ─────────────
def test_page_part_of_a_table_longer_than_window_says_where_the_rest_is():
    ch, corp, r1, r2, r3, _ro = _three_pages()
    whole = _exp(corp, _of(ch, "A")[0])
    assert "не целиком" not in whole["text"]                               # таблица целиком — признака нет
    lim = len(whole["text"]) - 1                                           # три страницы в окно не помещаются
    a = _exp(corp, _of(ch, "A")[1], table_chars=lim)
    assert a["text"].endswith("(таблица приведена не целиком, здесь только часть со стр. 109: "
                              "таблица продолжается на стр. 110–111)")     # до правки: первая страница без признака
    b = _exp(corp, _of(ch, "B")[0], table_chars=lim)
    assert b["text"].endswith("(таблица приведена не целиком, здесь только часть со стр. 110: "
                              "начало таблицы — на стр. 109; таблица продолжается на стр. 111)")
    c = _exp(corp, _of(ch, "C")[0], table_chars=lim)
    assert c["text"].endswith("(таблица приведена не целиком, здесь только часть со стр. 111: "
                              "начало таблицы — на стр. 109–110)")
    for h, own in ((a, r1), (b, r2), (c, r3)):                             # строки своей страницы — все, по одному разу
        assert all(h["text"].count(r) == 1 for r in own)
        assert all(h["text"][p["start"]:p["end"]] for p in h["parts"])     # части склейки — на своих местах
    # таблица одной страницы (соседняя) и таблица без продолжений — без признака
    (d,) = _of(ch, "D")
    assert "не целиком" not in _exp(corp, d, table_chars=lim)["text"]


def test_garbage_in_table_window_settings_does_not_break_search(monkeypatch, capsys):
    """Круг 4 (Р3-06): окно таблицы в поиске (retrieval.table_snippet_chars, snippet_chars) читается так же терпимо."""
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    ch, corp, _r1, _r2, _r3, _ro = _three_pages()
    monkeypatch.setattr(H, "_BAD_SETTINGS", set())

    def got(**sets):
        cfg = load_config()
        cfg.set("retrieval.use_query_expansion", False)
        cfg.set("retrieval.use_bm25", False)
        for k, v in sets.items():
            cfg.set("retrieval." + k, v)
        a = _of(ch, "A")
        r = H.HybridRetriever(cfg, embedder=_Emb([c["text"] for c in ch]), store=_Store(),
                              reranker=_Rer({ch[0]["id"]: 0.5, a[0]["id"]: 0.9}))
        r._corpus_cache["П"] = corp
        monkeypatch.setattr(r, "_inactive", lambda project: set())
        res = r.search("П", "расчёт платы", top=1, candidates=4, chunks={(F, c["payload"]["chunk_index"]) for c in ch})
        return [len(h.get("expanded_from") or []) for h in res if (h.get("payload") or {}).get("table_src") == "grid"]

    base = got()
    assert base and base[0] >= 5                                           # таблица трёх страниц — целиком
    assert got(table_snippet_chars="много") == base and got(snippet_chars="да") == base    # до правки: ValueError
    assert got(table_snippet_chars="6 000") == base                        # не число — значение по умолчанию
    assert got(table_snippet_chars="1500")[0] < base[0]                    # число строкой читается: окно меньше — часть
    out = capsys.readouterr().out
    assert out.count("retrieval.table_snippet_chars") == 1 and out.count("retrieval.snippet_chars") == 1
