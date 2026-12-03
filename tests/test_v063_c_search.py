# -*- coding: utf-8 -*-
"""v0.63, линза C, круг 2 (п. 7) — поиск на заново нарезанных томах: таблицы по линиям сетки не вытесняют текст.

Таблица по линиям сетки (table_src = «grid») повторяет текст своей страницы. При поиске по тому она занимала места
текстовых находок (тома Опочки: место тома-адресата из трёх), а склейка соседей превращала находку в окно из десятков
чужих таблиц. Теперь текстовая выдача — та же, что без таблиц сетки в базе; таблица, которая по оценке вошла бы в
выдачу, добавляется сверх мест (retrieval.grid_tables_extra, по умолчанию 1); находка-таблица сетки — только её куски.
В базе без таблиц сетки поиск не меняется."""
from __future__ import annotations

F = "том.pdf"


class _Emb:
    dim = 3

    def embed_queries(self, texts):
        import numpy as np
        return np.array([[1.0, 0.0, 0.0] for _ in texts], dtype="float32")


class _Rer:
    def __init__(self, scores):
        self.scores = scores
        self.calls = []

    def rerank(self, query, pool, top=8):
        self.calls.append([c["id"] for c in pool])
        for c in pool:
            c["rerank_score"] = self.scores.get(c["id"], 0.0)
        return sorted(pool, key=lambda c: c["rerank_score"], reverse=True)[:top]


class _Store:
    def __init__(self, hits):
        self.hits, self.tops = hits, []

    def search(self, project, qv, *, top=8, sections=None, exclude_sections=None):
        self.tops.append(top)
        return [dict(h) for h in self.hits[:top]]

    def count(self, project):
        return len(self.hits)

    def close(self):
        pass


def _chunks(grid=True):
    """Том: шесть текстовых кусков, три таблицы сетки тех же страниц (вторая — из двух кусков), таблица приложения."""
    rows = [("t0", "Выбросы азота диоксида при реконструкции составят 0,1 г/с", {}),
            ("t1", "Выбросы азота диоксида при эксплуатации составят 0,2 г/с", {}),
            ("t2", "Перечень источников выбросов азота диоксида приведён ниже", {}),
            ("t3", "Отходы строительства вывозятся на полигон", {}),
            ("t4", "Шум строительной техники в расчётной точке", {}),
            ("t5", "Плата за выбросы азота диоксида рассчитана по ставкам", {}),
            ("g0", "Над таблицей: Вещество: 0301 Азота диоксид\nИсточник | Выброс, г/с\n6001 | 0,1",
             {"is_table": True, "table_src": "grid", "table_cut": "rows"}),
            ("g1", "Таблица 3.4. Перечень выбросов азота диоксида\nКод | Вещество | г/с\n0301 | Азота диоксид | 0,1",
             {"is_table": True, "table_src": "grid", "table_cut": "rows"}),
            ("g1b", "Таблица 3.4. Перечень выбросов азота диоксида\nКод | Вещество | г/с\n(продолжение таблицы)\n"
                    "0337 | Углерода оксид | 0,5",
             {"is_table": True, "table_src": "grid", "table_cut": "rows",
              "table_head": "Таблица 3.4. Перечень выбросов азота диоксида\nКод | Вещество | г/с"}),
            ("g2", "Над таблицей: Роза ветров\nС | В | Ю | З\n10 | 20 | 30 | 40", {"is_table": True, "table_src": "grid", "table_cut": "rows"}),
            ("p0", "Код | Вещество | Выброс азота диоксида\n0301 | Азота диоксид | 1,0", {"is_table": True}),
            ("p1", "0337 | Углерода оксид | 2,0", {"is_table": True})]
    rows = [r for r in rows if grid or r[2].get("table_src") != "grid"]
    ids = [r[0] for r in rows]
    texts = [r[1] for r in rows]
    # куски одной таблицы стоят на одном месте тома (loc) — как у нарезки
    pls = [dict(r[2], file=F, chunk_index=k, page_number=str(10 + k), section="OOS",
                loc="стр. 16 (таблица)" if r[0] in ("g1", "g1b") else f"стр. {10 + k}") for k, r in enumerate(rows)]
    return ids, texts, pls


SCORES = {"g0": 0.99, "g1": 0.95, "t0": 0.9, "t1": 0.8, "t2": 0.7, "t5": 0.6, "p0": 0.5, "t3": 0.1, "t4": 0.1, "g1b": 0.3, "g2": 0.05}
DENSE = ["g0", "t0", "g1", "t1", "t2", "g1b", "t5", "g2", "p0", "t3", "t4", "p1"]


def _retr(monkeypatch, grid=True, scores=SCORES, expand=False, **cfg_set):
    from pmoos.config import load_config
    from pmoos.retrieval import hybrid as H
    cfg = load_config()
    cfg.set("retrieval.expand_context", expand)
    cfg.set("retrieval.use_query_expansion", False)
    for k, v in cfg_set.items():
        cfg.set("retrieval." + k, v)
    ids, texts, pls = _chunks(grid)
    by = {i: {"id": i, "score": 1.0, "text": t, "payload": p} for i, t, p in zip(ids, texts, pls)}
    store = _Store([by[i] for i in DENSE if i in by])
    rer = _Rer(scores)
    r = H.HybridRetriever(cfg, embedder=_Emb(), store=store, reranker=rer)
    corp = H._Corpus(ids=ids, texts=texts, payloads=pls)
    H.HybridRetriever._build_by_index(corp)
    r._build_bm25(corp)
    r._corpus_cache["П"] = corp
    monkeypatch.setattr(r, "_inactive", lambda project: set())
    return r, store, rer


Q = "выбросы азота диоксида"


def test_grid_tables_do_not_take_text_slots(monkeypatch):
    r, store, _rer = _retr(monkeypatch)
    got = [h["id"] for h in r.search("П", Q, top=3, candidates=6)]
    # до правки: ['g0', 'g1', 't0'] — два места из трёх заняты таблицами, t1 и t2 вытеснены
    assert got == ["t0", "t1", "t2", "g0"]                       # три текстовых места + одна таблица сверх мест
    # текстовая выдача — та же, что в базе без таблиц сетки
    r0, store0, _ = _retr(monkeypatch, grid=False)
    assert [h["id"] for h in r0.search("П", Q, top=3, candidates=6)] == got[:3]
    # поиск по файлу тома (том-адресат) — так же
    assert [h["id"] for h in r.search("П", Q, top=3, candidates=6, files=[F])] == ["t0", "t1", "t2", "g0"]
    # в базе без таблиц сетки запрос к векторной базе прежний (без запаса), с таблицами — с запасом
    from pmoos.retrieval import hybrid as H
    assert store0.tops == [6] and store.tops[0] == 6 + 4           # запас — на все четыре куска таблиц сетки базы


def test_grid_table_is_added_only_if_it_would_have_entered(monkeypatch):
    low = dict(SCORES, g0=0.65, g1=0.2)                         # таблицы оценены ниже третьей текстовой находки
    r, _s, _ = _retr(monkeypatch, scores=low)
    assert [h["id"] for h in r.search("П", Q, top=3, candidates=6)] == ["t0", "t1", "t2"]
    r, _s, _ = _retr(monkeypatch, grid_tables_extra=2)
    assert [h["id"] for h in r.search("П", Q, top=3, candidates=6)] == ["t0", "t1", "t2", "g0", "g1"]
    r, _s, _ = _retr(monkeypatch, grid_tables_extra=0)           # таблицы сетки в выдачу не добавлять
    assert [h["id"] for h in r.search("П", Q, top=3, candidates=6)] == ["t0", "t1", "t2"]
    r, _s, _ = _retr(monkeypatch, grid_tables_extra=-1)          # прежнее поведение: наравне с текстом
    assert [h["id"] for h in r.search("П", Q, top=3, candidates=6)] == ["g0", "g1", "t0"]
    # текстовых находок меньше, чем мест: таблица добавляется
    r, _s, _ = _retr(monkeypatch)
    assert [h["id"] for h in r.search("П", Q, top=12, candidates=20)][-1] == "g0"
    # без реранкера — по порядку слияния, правило то же
    r, _s, rer = _retr(monkeypatch, use_rerank=False)
    got = [h["id"] for h in r.search("П", Q, top=3, candidates=6)]
    assert len(got) in (3, 4) and not any(g in got[:3] for g in ("g0", "g1", "g1b", "g2")) and not rer.calls


def test_bm25_and_dense_candidates_are_counted_without_grid_tables(monkeypatch):
    r, _s, _ = _retr(monkeypatch)
    r._grid_on, r._files_filter = True, None
    got = r._bm25("П", Q, candidates=2, sections=None, exclude_sections=None)
    text = [h["id"] for h in got if h["payload"].get("table_src") != "grid"]
    assert len(text) == 2                                        # два текстовых кандидата, таблицы сетки — сверх
    r._grid_on = False
    assert len(r._bm25("П", Q, candidates=2, sections=None, exclude_sections=None)) == 2      # прежний путь
    r._grid_on, r._grid_n = True, 4
    d = r._dense("П", Q, candidates=3, sections=None, exclude_sections=None)
    assert [h["id"] for h in d if h["payload"].get("table_src") != "grid"] == ["t0", "t1", "t2"]
    r._grid_on = False
    assert [h["id"] for h in r._dense("П", Q, candidates=3, sections=None, exclude_sections=None)] == ["g0", "t0", "g1"]


def test_expand_hits_grid_table_is_only_its_own_pieces(monkeypatch):
    from pmoos.retrieval import hybrid as H
    for grid in (True, False):
        ids, texts, pls = _chunks(True)
        if not grid:                                             # тот же том в прежнем индексе: пометки нет
            pls = [{k: v for k, v in p.items() if k not in ("table_src", "table_cut", "row_cont")} for p in pls]
        corp = H._Corpus(ids=ids, texts=texts, payloads=pls)
        H.HybridRetriever._build_by_index(corp)
        assert corp.has_grid is grid

        def exp(i):
            k = ids.index(i)
            (h,) = H.expand_hits([{"id": i, "text": texts[k], "payload": pls[k]}], corp.by_index, neighbors=1, merge_tables=True)
            return h["expanded_from"]

        if grid:
            assert exp("g1b") == ["g1", "g1b"] and exp("g1") == ["g1", "g1b"]      # таблица из двух кусков — целиком
            assert exp("g0") == ["g0"] and exp("g2") == ["g2"]                     # соседние таблицы не приклеены
            assert exp("p0") == ["p0", "p1"]                                       # таблица приложения — без таблиц сетки
            assert exp("t5") == ["t4", "t5"]                                       # сосед-таблица сетки не приклеен
            assert exp("t1") == ["t0", "t1", "t2"]
        else:                                                    # прежний индекс — прежняя склейка
            assert exp("p0") == ["g0", "g1", "g1b", "g2", "p0", "p1"] and exp("t5") == ["t4", "t5", "g0"]
