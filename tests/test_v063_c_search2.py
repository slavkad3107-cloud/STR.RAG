# -*- coding: utf-8 -*-
"""v0.63, линза C, допроверка круга 2 (R_C) — поиск на заново нарезанных томах, два недостающих места правки поиска.

Р2-01. Находка-таблица по линиям сетки должна приходить таблицей, а не одним куском. Куски таблицы, разрезанной по
строкам, нарезка помечает table_cut = «rows», продолжения — table_head (приклеенная шапка); row_cont стоит только у
продолжения ОДНОЙ строки длиннее куска. Склейка искала продолжения по row_cont — в томах Опочки его нет ни у одного из
512 кусков сетки, и 11 из 29 таблиц сетки в контексте 75 замечаний были одним куском из 2–5 (таблица платы 7.5 —
половина строк). Куски здесь делает настоящая нарезка (chunking.build_chunks), а не рука.

Р2-02. Поиск ВНУТРИ набора кусков (приложение тома-адресата, тема в приложениях, лист основания) обрезал списки
кандидатов вместе с таблицами сетки: на Опочке в 39 поисках из 77 они заняли 166 мест текстовых кандидатов (в одном
списке — до 7 из 16). Теперь и там текстовые кандидаты — те же, что в базе без таблиц сетки.

Р2-03. Таблица сверх мест добавляется, только если она сама по теме. Р2-04. При отборе в контекст таблица сетки
в предел прицельных находок и в счёт мест общего поиска не входит."""
from __future__ import annotations

F = "том.pdf"
HEAD = "Код | Наименование вещества | Выброс, г/с | Выброс, т/год"


def _table(title: str, tag: str, n_rows: int) -> tuple[str, str, list[str]]:
    rows = [f"{tag}{k:03d} | Вещество {tag} номер {k} с длинным наименованием, чтобы строка была длинной | 0,{k:04d} | 1,{k:04d}"
            for k in range(n_rows)]
    return title + "\n" + HEAD + "\n" + "\n".join(rows), title + "\n" + HEAD, rows


def _volume():
    """Том: текст двух страниц; на стр. 30 три таблицы сетки подряд (длинная, короткая, длинная), на стр. 31 —
    продолжение первой; таблица приложения (не сетка). Куски — настоящей нарезкой."""
    from pmoos.ingest import chunking
    t1, h1, r1 = _table("Таблица 3.4. Перечень загрязняющих веществ", "A", 40)
    t2, h2, r2 = _table("Над таблицей: Роза ветров", "B", 3)
    t3, h3, r3 = _table("Таблица 3.5. Нормативы выбросов", "C", 25)
    t4, h4, r4 = _table("Продолжение таблицы (начало на стр. 30): Таблица 3.4. Перечень загрязняющих веществ", "D", 25)
    t5, _h5, r5 = _table("Параметры источников", "P", 30)
    pages = [
        {"loc": "стр. 30", "text": "Выбросы загрязняющих веществ при реконструкции приведены в таблице 3.4. " * 12, "is_table": False},
        {"loc": "стр. 31", "text": "Нормативы выбросов приведены в таблице 3.5, расчёт рассеивания — в приложении. " * 12, "is_table": False},
        {"loc": "стр. 30 (таблица)", "text": t1, "is_table": True, "origin": "grid", "header": h1},
        {"loc": "стр. 30 (таблица)", "text": t2, "is_table": True, "origin": "grid", "header": h2},
        {"loc": "стр. 30 (таблица)", "text": t3, "is_table": True, "origin": "grid", "header": h3},
        {"loc": "стр. 31 (таблица)", "text": t4, "is_table": True, "origin": "grid", "header": h4},
        {"loc": "стр. 200 (таблица)", "text": t5, "is_table": True},
    ]
    ch = chunking.build_chunks(project="П", file_rel=F, section_code="OOS", doc_sha="0", pages=pages)
    return ch, {"A": r1, "B": r2, "C": r3, "D": r4, "P": r5}


def _index(ch):
    from pmoos.retrieval import hybrid as H
    corp = H._Corpus(ids=[c["id"] for c in ch], texts=[c["text"] for c in ch], payloads=[c["payload"] for c in ch])
    H.HybridRetriever._build_by_index(corp)
    return corp


def _of(ch, tag):
    """Куски таблицы с пометкой строк tag, по порядку."""
    return [c for c in ch if f"| Вещество {tag} номер" in c["text"]]


def test_fixture_is_what_the_chunker_really_makes():
    ch, _rows = _volume()
    a = _of(ch, "A")
    assert len(a) >= 3                                           # длинная таблица разрезана
    assert all(c["payload"].get("table_src") == "grid" and c["payload"].get("table_cut") == "rows" for c in a)
    assert not a[0]["payload"].get("table_head") and all(c["payload"].get("table_head") for c in a[1:])
    assert not any(c["payload"].get("row_cont") for c in ch)     # row_cont — только у строки длиннее куска
    assert len(_of(ch, "B")) == 1 and not _of(ch, "B")[0]["payload"].get("table_cut")


def test_grid_table_cut_by_rows_comes_whole_and_alone():
    # на коде 4be6a3d: находка — один кусок из трёх (row_cont нарезка у таких кусков не ставит)
    from pmoos.retrieval import hybrid as H
    ch, rows = _volume()
    corp = _index(ch)

    def exp(c):
        (h,) = H.expand_hits([{"id": c["id"], "text": c["text"], "payload": c["payload"]}], corp.by_index,
                             neighbors=1, merge_tables=True)
        return h

    for tag in ("A", "C", "D"):
        pieces = _of(ch, tag)
        assert len(pieces) >= 2
        for c in pieces:                                         # с какого куска ни найди — таблица целиком
            h = exp(c)
            assert h["expanded_from"] == [p["id"] for p in pieces], (tag, pieces.index(c))
            pos = [h["text"].find(r) for r in rows[tag]]
            assert all(p >= 0 for p in pos) and pos == sorted(pos)          # все строки, по порядку
            other = [t for t in rows if t != tag]
            assert not any(r in h["text"] for t in other for r in rows[t])  # чужих таблиц нет
            assert h["text"].startswith(pieces[0]["text"][:40])             # название и шапка — в начале
            # круг 3: шапка в таблице ОДНА — у продолжений приклеенная нарезкой шапка снята, пометки нет
            assert h["text"].count(HEAD) == 1 and "(продолжение таблицы)" not in h["text"] and "…" not in h["text"]
            body = H._grid_piece_body(c["text"], c["payload"]) if c is not pieces[0] else c["text"]
            assert h["text"][h["hit_offset"]:].startswith(body[:40])        # окно контекста — у найденного куска
            assert [p["id"] for p in h["parts"]] == h["expanded_from"]
            assert all(h["text"][p["start"]:p["end"]] for p in h["parts"])  # части склейки — на своих местах
            assert h["table_chunks"] == len(pieces)
    (b,) = _of(ch, "B")
    assert exp(b)["expanded_from"] == [b["id"]]                  # короткая таблица между двумя длинными — одна
    # таблица приложения (не сетка) — прежняя склейка подряд идущих табличных кусков, без таблиц сетки
    p = _of(ch, "P")
    assert exp(p[0])["expanded_from"] == [c["id"] for c in p]
    # текстовая находка — соседи по тексту, без таблиц сетки
    t = [c for c in ch if not c["payload"]["is_table"]]
    assert set(exp(t[-1])["expanded_from"]) <= {c["id"] for c in t}


def test_grid_table_longer_than_window_keeps_header_in_every_piece():
    # круг 3: таблица длиннее окна таблицы в контексте — куски остаются со своими шапками (окно вокруг найденной
    # строки должно нести шапку); короче окна — одна шапка
    from pmoos.retrieval import hybrid as H
    ch, _rows = _volume()
    corp = _index(ch)
    a = _of(ch, "A")
    hit = {"id": a[-1]["id"], "text": a[-1]["text"], "payload": a[-1]["payload"]}
    (h,) = H.expand_hits([dict(hit)], corp.by_index, neighbors=1, merge_tables=True, table_chars=1000)
    assert h["expanded_from"] == [c["id"] for c in a] and h["text"].count(HEAD) == len(a)
    assert h["text"][h["hit_offset"]:].startswith(a[-1]["text"][:40])
    (h,) = H.expand_hits([dict(hit)], corp.by_index, neighbors=1, merge_tables=True)            # окно по умолчанию — 6000
    assert h["text"].count(HEAD) == 1 and len(h["text"]) <= 6000


def test_grid_table_pieces_without_glued_header_are_still_one_table():
    # круг 3: шапка длиннее предела приклейки — нарезка её не приклеивает и поля table_head у продолжений нет;
    # продолжение узнаётся по тексту (кусок разрезанной таблицы начинается не с её названия)
    from pmoos.ingest import chunking
    from pmoos.retrieval import hybrid as H
    head = " | ".join(f"Графа {k} с очень длинным названием показателя таблицы" for k in range(16))      # > 600 знаков
    assert len(head) > 600
    rows = [f"R{k:03d} | " + " | ".join(f"{k},{j}" for j in range(15)) for k in range(60)]
    other = "Над таблицей: Роза ветров\nС | В\n10 | 20"
    pages = [{"loc": "стр. 5", "text": "Текст страницы. " * 30, "is_table": False},
             {"loc": "стр. 5 (таблица)", "text": "Таблица 9.9. Длинная шапка\n" + head + "\n" + "\n".join(rows),
              "is_table": True, "origin": "grid"},
             {"loc": "стр. 5 (таблица)", "text": other, "is_table": True, "origin": "grid"}]
    ch = chunking.build_chunks(project="П", file_rel=F, section_code="OOS", doc_sha="0", pages=pages)
    big = [c for c in ch if c["payload"].get("table_cut")]
    assert len(big) >= 3 and not any(c["payload"].get("table_head") for c in big)        # приклейки нет
    corp = _index(ch)
    for c in big:
        (h,) = H.expand_hits([{"id": c["id"], "text": c["text"], "payload": c["payload"]}], corp.by_index)
        assert h["expanded_from"] == [x["id"] for x in big]
        assert "Роза ветров" not in h["text"] and all(r in h["text"] for r in rows)
    (o,) = [c for c in ch if "Роза ветров" in c["text"]]
    (h,) = H.expand_hits([{"id": o["id"], "text": o["text"], "payload": o["payload"]}], corp.by_index)
    assert h["expanded_from"] == [o["id"]]


def test_regroup_by_pages_leaves_grid_table_as_found():
    # круг 3: отбор «страница находки и следующая» (приложение, тема в приложениях, лист) таблицу сетки не
    # перестраивает — поиск уже собрал её целиком; иначе к ней приклеивались все табличные куски двух страниц
    from pmoos.pipeline import block1_answers as B
    from pmoos.retrieval import hybrid as H
    ch, _rows = _volume()
    corp = _index(ch)
    a = _of(ch, "A")
    (h,) = H.expand_hits([{"id": a[1]["id"], "text": a[1]["text"], "payload": a[1]["payload"]}], corp.by_index)
    chunks = [{"chunk_index": c["payload"]["chunk_index"], "page": int(c["payload"]["page_number"]), "id": c["id"],
               "is_table": c["payload"]["is_table"], "text": c["text"]} for c in ch]
    assert B._regroup_pages(h, chunks, {30, 31}) is h
    # находка-таблица приложения (не сетка) и текстовая — перестраиваются по страницам, как раньше
    p = _of(ch, "P")
    hp = {"id": p[0]["id"], "text": p[0]["text"], "payload": p[0]["payload"]}
    got = B._regroup_pages(hp, chunks, {200, 201})
    assert got.get("wide") and got["expanded_from"] == [c["id"] for c in p]


class _Emb:
    """Векторы кусков задают порядок плотного списка: чем раньше текст в order, тем ближе к запросу."""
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
        self.scores, self.calls = scores, []

    def rerank(self, query, pool, top=8):
        self.calls.append([c["id"] for c in pool])
        for c in pool:
            c["rerank_score"] = self.scores.get(c["id"], 0.0)
        return sorted(pool, key=lambda c: c["rerank_score"], reverse=True)[:top]


class _Store:
    def search(self, *a, **k):                                   # поиск в наборе кусков к векторной базе не ходит
        raise AssertionError("векторная база не нужна")

    def count(self, project):
        return 0

    def close(self):
        pass


Q = "объём газовоздушной смеси источника"
ROWS = [("t0", "Объём газовоздушной смеси источника 5501 принят 0,213 м3/с", {}),
        ("t1", "Объём газовоздушной смеси источника 5502 принят по расчёту ДЭС", {}),
        ("t2", "Температура газовоздушной смеси источника 723 К", {}),
        ("t3", "Скорость выхода смеси из устья источника", {}),
        ("t4", "Высота источника выброса 2 м, диаметр устья 0,1 м", {}),
        ("g0", "Над таблицей: Параметры источников выбросов\nИсточник | Объём газовоздушной смеси\n5501 | 0,213",
         {"is_table": True, "table_src": "grid"}),
        ("g1", "Над таблицей: Параметры источников выбросов\nИсточник | Объём газовоздушной смеси\n5502 | 0,213",
         {"is_table": True, "table_src": "grid"}),
        ("g2", "Над таблицей: Расчётные точки\nТочка | Объём газовоздушной смеси источника\n1 | нет",
         {"is_table": True, "table_src": "grid"}),
        ("g3", "Над таблицей: Посты\nПост | Объём газовоздушной смеси источника\n1 | нет",
         {"is_table": True, "table_src": "grid"})]
DENSE = ["g0", "g1", "g2", "t0", "g3", "t1", "t2", "t3", "t4"]     # впереди — таблицы сетки
SCORES = {"t1": 0.9, "t0": 0.8, "t2": 0.7, "t3": 0.2, "t4": 0.1, "g0": 0.95, "g1": 0.5, "g2": 0.05, "g3": 0.01}


def _retr(monkeypatch, grid=True, **cfg_set):
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    cfg = load_config()
    cfg.set("retrieval.expand_context", False)
    cfg.set("retrieval.use_query_expansion", False)
    for k, v in cfg_set.items():
        cfg.set("retrieval." + k, v)
    rows = [r for r in ROWS if grid or r[2].get("table_src") != "grid"]
    ids, texts = [r[0] for r in rows], [r[1] for r in rows]
    pls = [dict(r[2], file=F, chunk_index=k, page_number=str(200 + k), section="OOS") for k, r in enumerate(rows)]
    by_text = dict(zip(ids, texts))
    rer = _Rer(SCORES)
    r = H.HybridRetriever(cfg, embedder=_Emb([by_text[i] for i in DENSE if i in by_text]), store=_Store(), reranker=rer)
    corp = H._Corpus(ids=ids, texts=texts, payloads=pls)
    H.HybridRetriever._build_by_index(corp)
    r._build_bm25(corp)
    r._corpus_cache["П"] = corp
    monkeypatch.setattr(r, "_inactive", lambda project: set())
    return r, rer, {(F, k) for k in range(len(rows))}


def _text(ids):
    return [i for i in ids if i.startswith("t")]


def test_search_inside_chunk_set_grid_tables_do_not_take_places(monkeypatch):
    for bm25 in (False, True):
        r, rer, keys = _retr(monkeypatch, use_bm25=bm25)
        got = [h["id"] for h in r.search("П", Q, top=2, candidates=3, chunks=keys)]
        r0, rer0, keys0 = _retr(monkeypatch, grid=False, use_bm25=bm25)
        base = [h["id"] for h in r0.search("П", Q, top=2, candidates=3, chunks=keys0)]
        # текстовые находки и текстовые кандидаты реранкера — те же, что в базе без таблиц сетки
        assert _text(got) == base == ["t1", "t0"], bm25
        if bm25:      # порядок словарного списка зависит от статистики базы (в ней на четыре куска больше) — сверяем состав
            assert set(_text(rer.calls[-1])) == set(rer0.calls[-1]) >= {"t0", "t1", "t2"}
        else:
            assert _text(rer.calls[-1]) == rer0.calls[-1] == ["t0", "t1", "t2"]
        assert got[2:] == ["g0"]                                 # одна таблица сверх мест — лучшая по оценке
    # до правки: плотный список из трёх мест — g0, g1, g2: текстовых кандидатов не оставалось вовсе
    r, _rer, keys = _retr(monkeypatch, use_bm25=False)
    r._grid_on = True
    lists, _w, _g = r._restricted_lists("П", Q, [Q], keys, candidates=3)
    assert _text([it["id"] for it in lists[0]]) == ["t0", "t1", "t2"]
    assert [it["id"] for it in lists[0] if it["id"].startswith("g")] == ["g0", "g1", "g2", "g3"]


def test_search_inside_chunk_set_without_grid_tables_is_unchanged(monkeypatch):
    r, _rer, keys = _retr(monkeypatch, grid=False)
    for on in (False, True):                                     # в базе без таблиц сетки путь и итог прежние
        r._grid_on = on
        lists, _w, _g = r._restricted_lists("П", Q, [Q], keys, candidates=3)
        assert [[it["id"] for it in lst] for lst in lists][0] == ["t0", "t1", "t2"]
        assert all(len(lst) == 3 for lst in lists)
    # прежнее поведение по настройке: таблицы сетки наравне с текстом
    r, _rer, keys = _retr(monkeypatch, grid_tables_extra=-1, use_bm25=False)
    assert [h["id"] for h in r.search("П", Q, top=2, candidates=3, chunks=keys)] == ["g0", "g1"]


def test_select_context_grid_tables_are_beyond_places():
    """Р2-04: таблица сетки — сверх мест и при отборе в контекст (предел прицельных, места общего поиска)."""
    from pmoos.pipeline import block1_answers as B

    def hit(i, tag="", grid=False):
        pl = {"_tag": tag} if tag else {}
        if grid:
            pl.update(table_src="grid", is_table=True)
        return {"id": i, "text": i, "payload": pl}

    # три темы, у каждой две находки и три таблицы сетки (retrieval.grid_tables_extra = 3)
    hits = []
    for j in range(3):
        hits += [hit(f"t{j}a", "ПО ТЕМЕ: расчёт"), hit(f"t{j}b", "ПО ТЕМЕ: расчёт")]
        hits += [hit(f"g{j}{k}", "ПО ТЕМЕ: расчёт", True) for k in range(3)]
    hits += [hit(f"o{k}") for k in range(8)]
    sel = [h["id"] for h in B._select_context(hits, 8, min_general=3, targeted_max=8)]
    assert [i for i in sel if i.startswith("t")] == ["t0a", "t0b", "t1a", "t1b", "t2a", "t2b"]   # до правки t2a, t2b выпадали
    assert len([i for i in sel if i.startswith("g")]) == 9
    assert [i for i in sel if i.startswith("o")] == ["o0", "o1", "o2"]
    # одна тема: две находки и таблица сетки — общий поиск получает столько же мест, сколько без таблицы
    one = [hit("ta", "ПО ТЕМЕ: расчёт"), hit("tb", "ПО ТЕМЕ: расчёт"), hit("g", "ПО ТЕМЕ: расчёт", True)] + [hit(f"o{k}") for k in range(8)]
    a = [h["id"] for h in B._select_context(one, 8, min_general=3, targeted_max=8)]
    b = [h["id"] for h in B._select_context([h for h in one if h["id"] != "g"], 8, min_general=3, targeted_max=8)]
    assert [i for i in a if i != "g"] == b and "g" in a          # до правки общий поиск терял одно место
    # без таблиц сетки — прежний отбор: предел прицельных действует
    many = [hit(f"t{k}", "ПО ТЕМЕ: расчёт") for k in range(12)] + [hit(f"o{k}") for k in range(8)]
    got = [h["id"] for h in B._select_context(many, 8, min_general=3, targeted_max=8)]
    assert got == [f"t{k}" for k in range(8)] + ["o0", "o1", "o2"]


def test_extra_grid_table_must_be_relevant_itself(monkeypatch):
    """Р2-03: таблица сверх мест добавляется, только если она сама по теме (оценка не ниже
    retrieval.grid_tables_min_score, по умолчанию 0,1) — а не просто «не хуже последней текстовой находки»."""
    weak = {"t1": 0.02, "t0": 0.01, "t2": 0.005, "g0": 0.03, "g1": 0.004}      # всё найденное — не по теме
    r, rer, keys = _retr(monkeypatch, use_bm25=False)
    rer.scores = weak
    assert [h["id"] for h in r.search("П", Q, top=2, candidates=3, chunks=keys)] == ["t1", "t0"]   # до правки: + g0 (0,03)
    r, rer, keys = _retr(monkeypatch, use_bm25=False, grid_tables_min_score=0)                    # порог выключен
    rer.scores = weak
    assert [h["id"] for h in r.search("П", Q, top=2, candidates=3, chunks=keys)] == ["t1", "t0", "g0"]
    r, rer, keys = _retr(monkeypatch, use_bm25=False)
    rer.scores = dict(weak, g0=0.5)                                                               # таблица по теме
    assert [h["id"] for h in r.search("П", Q, top=2, candidates=3, chunks=keys)] == ["t1", "t0", "g0"]


def test_equal_same_name_grid_tables_the_one_next_to_the_found_text_wins(monkeypatch):
    """К сведению проверяющего: в приложениях тома три расчёта, в каждом своя таблица «Параметры источников выбросов»
    с той же шапкой — оценки равны до третьего знака, и место сверх мест получала первая в пуле. Теперь — ближайшая
    по страницам к лучшей текстовой находке этого поиска."""
    from pmoos.retrieval import hybrid as H

    def hit(i, page, score, grid=False, f=F):
        pl = {"file": f, "page_number": str(page)}
        if grid:
            pl.update(table_src="grid", is_table=True)
        return {"id": i, "text": i, "payload": pl, "rerank_score": score}

    tabs = [hit("g197", 197, 0.9934, True), hit("g249", 249, 0.9933, True), hit("g288", 288, 0.9931, True),
            hit("gfar", 300, 0.60, True)]
    text = [hit("t246", 246, 0.97), hit("t195", 195, 0.95)]
    assert [h["id"] for h in H._grid_near_text(list(tabs), text)] == ["g249", "g288", "g197", "gfar"]
    # до правки и без текстовой находки в этом файле — порядок по оценке (первая в пуле)
    assert [h["id"] for h in H._grid_near_text(list(tabs), [hit("x", 246, 0.9, f="другой.pdf")])] == ["g197", "g249", "g288", "gfar"]
    # оценки различаются заметно — близость к тексту порядок не меняет
    far = [hit("g197", 197, 0.99, True), hit("g249", 249, 0.90, True)]
    assert [h["id"] for h in H._grid_near_text(list(far), text)] == ["g197", "g249"]
    assert H._grid_near_text([], text) == [] and len(H._grid_near_text(tabs[:1], text)) == 1
    # без оценок (реранкер выключен) — как пришли
    raw = [{"id": "a", "payload": {"table_src": "grid"}}, {"id": "b", "payload": {"table_src": "grid"}}]
    assert H._grid_near_text(list(raw), text) == raw


def test_bm25_statistics_do_not_count_grid_tables(monkeypatch):
    """Р2-08: словарные оценки не-сеточных кусков в базе с таблицами сетки — в точности те, что в базе без них
    (таблица сетки повторяет текст страницы и в статистике слов не участвует); сами таблицы сетки словарём ищутся."""
    import numpy as np
    from rank_bm25 import BM25Okapi
    from pmoos.retrieval import hybrid as H
    r, _rer, _keys = _retr(monkeypatch)                         # база с четырьмя таблицами сетки
    r0, _rer0, _keys0 = _retr(monkeypatch, grid=False)          # та же база без них
    corp, corp0 = r._corpus_cache["П"], r0._corpus_cache["П"]
    assert isinstance(corp.bm25, H._Bm25NoGridStats) and isinstance(corp0.bm25, BM25Okapi)
    for q in (Q, "температура смеси 723", "высота источника выброса", "слово которого нет"):
        sc, sc0 = corp.bm25.get_scores(H._tok(q)), corp0.bm25.get_scores(H._tok(q))
        text = [k for k, i in enumerate(corp.ids) if i.startswith("t")]
        assert len(sc) == len(corp.ids) and np.array_equal(np.asarray(sc)[text], np.asarray(sc0))
    sc = corp.bm25.get_scores(H._tok(Q))
    assert all(sc[k] > 0 for k, i in enumerate(corp.ids) if i.startswith("g"))        # таблицы сетки словарём находятся
    # до правки: в статистике на четыре куска больше — оценки текстовых кусков другие
    plain = BM25Okapi([H._tok(t) for t in corp.texts]).get_scores(H._tok(Q))
    assert not np.array_equal(np.asarray(plain)[text], np.asarray(sc0))
    # прежнее поведение по настройке (−1) и база без таблиц сетки — обычный BM25Okapi
    r1, _rer1, _keys1 = _retr(monkeypatch, grid_tables_extra=-1)
    assert isinstance(r1._corpus_cache["П"].bm25, BM25Okapi)


def _retr_volume(monkeypatch, ch, scores, first, **cfg_set):
    """Поиск внутри набора кусков ch тома _volume() (куски — настоящей нарезкой): плотный список — сначала куски
    first, потом остальные по порядку тома; оценки реранкера — scores (кусок, оценка), у прочих 0."""
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    cfg = load_config()
    cfg.set("retrieval.use_query_expansion", False)
    cfg.set("retrieval.use_bm25", False)
    for k, v in cfg_set.items():
        cfg.set("retrieval." + k, v)
    ids = {c["id"] for c in first}
    order = [c["text"] for c in first] + [c["text"] for c in ch if c["id"] not in ids]
    rer = _Rer({c["id"]: s for c, s in scores})
    r = H.HybridRetriever(cfg, embedder=_Emb(order), store=_Store(), reranker=rer)
    corp = _index(ch)
    r._build_bm25(corp)
    r._corpus_cache["П"] = corp
    monkeypatch.setattr(r, "_inactive", lambda project: set())
    return r, {(F, c["payload"]["chunk_index"]) for c in ch}


def test_two_pieces_of_one_grid_table_take_one_place(monkeypatch):
    """Круг 3: оба куска одной разрезанной таблицы прошли в «сверх мест» (retrieval.grid_tables_extra = 3) — таблица
    приходила дважды: целиком и ещё раз вторым куском (Опочка, №42, таблица 5.11). Одна таблица — одно место."""
    from pmoos.retrieval import hybrid as H
    ch, _rows = _volume()
    a, (b,), c = _of(ch, "A"), _of(ch, "B"), _of(ch, "C")
    t = [x for x in ch if not x["payload"]["is_table"]]
    scores = [(t[0], 0.5), (t[1], 0.4), (a[0], 0.9), (a[1], 0.8), (c[0], 0.7), (b, 0.6)]
    r, keys = _retr_volume(monkeypatch, ch, scores, [a[0], a[1], c[0], b, t[0], t[1]], grid_tables_extra=3)
    got = r.search("П", "перечень загрязняющих веществ", top=2, candidates=10, chunks=keys)
    assert [h["id"] for h in got[:2]] == [t[0]["id"], t[1]["id"]]
    # до правки: A целиком, второй кусок A отдельно, C — а таблица B в три места уже не входила
    assert [h["id"] for h in got[2:]] == [a[0]["id"], c[0]["id"], b["id"]]
    assert got[2]["expanded_from"] == [p["id"] for p in a] and got[3]["expanded_from"] == [p["id"] for p in c]
    # одна таблица сверх мест (по умолчанию) — как раньше: лучшая
    r, keys = _retr_volume(monkeypatch, ch, scores, [a[0], a[1], c[0], b, t[0], t[1]])
    got = r.search("П", "перечень загрязняющих веществ", top=2, candidates=10, chunks=keys)
    assert [h["id"] for h in got[2:]] == [a[0]["id"]]
    # склейка (таблицы наравне с текстом, retrieval.grid_tables_extra = −1): кусок уже отданной таблицы не повторяется
    corp = _index(ch)
    hits = [{"id": x["id"], "text": x["text"], "payload": x["payload"]} for x in (a[1], a[0], b, a[2])]
    out = H.expand_hits(hits, corp.by_index)
    assert [h["id"] for h in out] == [a[1]["id"], b["id"]]
    assert out[0]["expanded_from"] == [p["id"] for p in a]
    # разные таблицы — каждая на своём месте; без склейки (index пуст) находки не трогаются
    assert [h["id"] for h in H._grid_distinct(hits, corp.by_index, 3)] == [a[1]["id"], b["id"]]
    assert H._grid_distinct(hits, {}, 3) == hits[:3]


def test_same_grid_table_found_by_two_searches_goes_to_context_once():
    """Круг 3: таблица сетки найдена поиском тома-адресата по первому куску и поиском темы — по второму; оба раза
    она собрана целиком. В контекст ответа идёт один раз."""
    from pmoos.pipeline import block1_answers as B

    def hit(i, tag, parts=None, grid=True):
        pl = {"_tag": tag}
        if grid:
            pl.update(table_src="grid", is_table=True)
        return dict({"id": i, "text": i, "payload": pl}, **({"expanded_from": parts} if parts else {}))

    hits = [hit("x", "ПО ТЕМЕ: расчёт", grid=False),
            hit("p2", "ПО ТЕМЕ: расчёт", ["p1", "p2", "p3"]),          # та же таблица — по второму куску
            hit("q1", "ПО ТЕМЕ: расчёт", ["q1", "q2"]),                # другая таблица
            hit("p1", B._TAG_VOL + " 6.1", ["p1", "p2", "p3"]),        # том-адресат идёт в отборе раньше тем
            hit("o1", "", grid=False)]
    sel = [h["id"] for h in B._select_context(hits, 8, min_general=3, targeted_max=8)]
    assert sel == ["p1", "x", "q1", "o1"]                              # до правки: p1, x, p2, q1, o1
