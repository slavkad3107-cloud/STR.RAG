"""Адреса соседей и продолжений таблиц при сборке поискового контекста."""
from copy import deepcopy

import pytest

from pmoos.retrieval import hybrid as H


FILE = "Раздел ПД №3_ТКР.АД_том 3.1.2.pdf"


def index(*parts):
    cells = {}
    for i, (page, text, table, attrs) in enumerate(parts):
        loc = f"стр. {page}" + (" (таблица)" if table else "")
        pl = dict(file=FILE, loc=loc, page_number=page, is_table=table, doc_sha="a"*64,
                  section="TKR", chunk_index=i)
        pl.update(attrs)
        cells[FILE, i] = dict(id=f"id-{i}", text=text, payload=pl, is_table=table)
    return cells


def text(page, body, **attr):
    return page, body, False, attr


def table(page, body, **attr):
    return page, body, True, attr


def find(cells, *order, **kw):
    return H.expand_hits([cells[FILE, i] for i in order], cells, **kw)


def check_parts(cells, hit):
    own = []
    for p in hit["parts"]:
        cell = cells[p["file"], p["chunk_index"]]
        assert p["id"] == p["chunk_id"] == cell["id"]
        assert p["page"] == p["page_number"] == cell["payload"]["page_number"]
        for field in ("file", "loc", "section", "doc_sha", "is_table"):
            assert p[field] == cell["payload"][field]
        fragment = hit["text"][p["start"]:p["end"]]
        assert fragment.strip() == cell["text"].strip()
        if p["id"] == hit["id"]:
            own.append(p)
    assert len(own) == 1 and own[0]["start"] == hit["hit_offset"]


@pytest.mark.parametrize("order", [(2, 1), (1, 2), (1, 3), (3, 1), (0, 1, 2, 3)])
def test_centers_do_not_replace_each_other_even_with_shared_neighbors(order):
    cells = index(*(text(i + 1, f"Данные страницы {i + 1}.") for i in range(5)))
    before = deepcopy(cells)
    got = find(cells, *order, neighbors=2)
    assert [h["id"] for h in got] == [f"id-{i}" for i in order]
    ids = [cid for h in got for cid in h["expanded_from"]]
    assert len(ids) == len(set(ids)) and cells == before
    for h in got:
        check_parts(cells, h)


def test_40_6_first_page_after_gap_does_not_take_68_or_hide_second_hit():
    cells = index(text(67, "Лист 67"), text(68, "Конец на стр. 68"),
                  text(89, "Начало на стр. 89"), text(89, "Продолжение"))
    assert find(cells, 2, neighbors=3)[0]["expanded_from"] == ["id-2", "id-3"]
    a, b = find(cells, 2, 1)
    assert a["expanded_from"] == ["id-2", "id-3"]
    assert b["expanded_from"] == ["id-0", "id-1"]
    for h in (a, b):
        check_parts(cells, h)


@pytest.mark.parametrize("page,next_page", [(473, 3), (122, 2), (3, 3), (3, 4)])
def test_5_no_transition_from_last_text_to_unrelated_pdf_table(page, next_page):
    cells = index(text(page, "Подп. и дата"), table(next_page, "Обозначение | Наименование"))
    for i in (0, 1):
        h, = find(cells, i)
        assert h["expanded_from"] == [f"id-{i}"]
        check_parts(cells, h)


def test_ordinary_tables_need_evidence_even_on_same_page():
    cells = index(table(91, "Соседняя таблица"),
                  table(91, "| | 90\nБытовые нужды"),
                  table(91, "|  | 90\n(продолжение таблицы)\nМойка колёс"),
                  table(91, "|  | 90\n(продолжение таблицы)\nРасход воды"),
                  table(91, "|  | 9\n(продолжение таблицы)\nНомер отличается"),
                  table(92, "|  | 9\n(продолжение таблицы)\nДругая страница"))
    for i in (1, 2, 3):
        h, = find(cells, i)
        assert h["expanded_from"] == ["id-1", "id-2", "id-3"]
        check_parts(cells, h)
    assert find(cells, 5)[0]["expanded_from"] == ["id-5"]
    assert find(cells, 2, neighbors=0, merge_tables=False)[0]["expanded_from"] == ["id-2"]


def test_table_cut_preserves_header_and_row_continuation_but_not_next_table():
    cells = index(table(198, "ИЗА | ГВС\n5501 | 0,25", table_cut="rows"),
                  table(198, "ИЗА | ГВС\n(продолжение таблицы)\n5502 | 0,25",
                        table_cut="rows", table_head="ИЗА | ГВС"),
                  table(198, "продолжение строки", row_cont=True, table_cut="rows"),
                  table(198, "ИЗА | Высота\n5503 | 5", table_cut="rows"))
    for i in (0, 1, 2):
        h, = find(cells, i, neighbors=0)
        assert h["expanded_from"] == ["id-0", "id-1", "id-2"]
        check_parts(cells, h)


def test_grid_7_5_on_two_pages_keeps_one_header_and_real_metadata():
    cells = index(table(109, "Таблица 7.5\nКод | Плата\n5 | 100", table_src="grid"),
                  table(110, "Продолжение таблицы (начало на стр. 109): Таблица 7.5\nКод | Плата\n6 | 6493,14",
                        table_src="grid"),
                  table(110, "Таблица 7.6\nКод | Плата\n1 | 20", table_src="grid"))
    a, b = find(cells, 1, 0, 2)
    assert a["expanded_from"] == ["id-0", "id-1"] and b["expanded_from"] == ["id-2"]
    assert a["text"].count("Код | Плата") == 1 and "6493,14" in a["text"]
    assert [p["page_number"] for p in a["parts"]] == [109, 110]
    assert [p["chunk_index"] for p in a["parts"]] == [0, 1]
    assert all(p["doc_sha"] == "a"*64 and p["table_src"] == "grid" for p in a["parts"])
    first, second = a["parts"]
    assert "original_text" not in first
    displayed = a["text"][second["start"]:second["end"]]
    assert "Таблица 7.5\n6 | 6493,14" in displayed
    assert second["original_text"] == cells[FILE, 1]["text"]
    assert "Таблица 7.5\n6 | 6493,14" not in second["original_text"]
    assert "Код | Плата\n6 | 6493,14" in second["original_text"]


def test_original_text_preserved_when_grid_header_removed_on_same_page():
    head = "Источник | Сумма"
    cells = index(table(9, head + "\nА | 1", table_src="grid", table_cut="rows"),
                  table(9, head + "\n(продолжение таблицы)\nБ | 2",
                        table_src="grid", table_cut="rows", table_head=head))
    h, = find(cells, 1)
    assert h["text"] == head + "\nА | 1\nБ | 2"
    assert h["parts"][1]["original_text"] == cells[FILE, 1]["text"]
    full, = find(cells, 1, table_chars=8)
    assert all("original_text" not in part for part in full["parts"])


def test_no_mixing_two_editions_or_foreign_hit_id():
    cells = index(text(2, "Чужая редакция", doc_sha="b"*64), text(3, "Наша редакция"))
    assert find(cells, 1)[0]["expanded_from"] == ["id-1"]
    hit = dict(cells[FILE, 1], id="not-in-index", text="Текст из другого поиска")
    assert H.expand_hits([hit], cells) == [dict(hit, source_conflict=True)]
    assert "source_conflict" not in hit


def test_unknown_page_or_inconsistent_index_is_not_a_valid_neighbor():
    cells = index(text(1, "Страница не указана", page_number=None, loc=""),
                  text(2, "Попадание"), text(3, "Неверная запись индекса", chunk_index=99))
    assert find(cells, 1)[0]["expanded_from"] == ["id-1"]
    a = deepcopy(cells[FILE, 1])
    a["payload"]["page_number"] = 8
    assert H.expand_hits([a], cells) == [dict(a, source_conflict=True)]


def test_pdf_table_when_page_available_only_from_location():
    cells = index(table(2, "Первая таблица"), table(3, "Другая таблица"))
    for cell in cells.values():
        pl = cell["payload"]
        pl["loc"] = pl["loc"].removesuffix(" (таблица)")
        del pl["page_number"], pl["doc_sha"]
    h, = find(cells, 1)
    assert h["expanded_from"] == ["id-1"] and h["parts"][0]["page"] == 3
    assert "doc_sha" not in h["parts"][0] and "page_number" not in h["parts"][0]


def test_file_chunks_passes_original_table_address_to_page_regrouping(monkeypatch):
    cells = index(table(198, "ИЗА | ГВС", loc="стр. 198 (таблица)", table_src="grid"))
    retriever = object.__new__(H.HybridRetriever)
    monkeypatch.setattr(retriever, "_load_corpus", lambda project: H._Corpus(by_index=cells))
    out, = retriever.file_chunks("Стенд", FILE)
    assert out["loc"] == "стр. 198 (таблица)" and out["page_number"] == out["page"] == 198
    assert out["id"] == out["chunk_id"] == "id-0" and out["chunk_index"] == 0
    assert out["section"] == "TKR" and out["file"] == FILE and out["doc_sha"] == "a"*64


def file_chunks(cells):
    retriever = object.__new__(H.HybridRetriever)
    retriever._load_corpus = lambda project: H._Corpus(by_index=cells)
    return retriever.file_chunks("Стенд", FILE)


def test_stale_id_cannot_be_confirmed_by_matching_text_or_page_regrouping():
    from pmoos.pipeline import block1_answers as b, source_context
    cells = index(text(9, "Уровень шума составляет 42,7 дБА."))
    stale = dict(cells[FILE, 0], id="old-edition")
    hit, = H.expand_hits([stale], cells)
    assert hit.get("source_conflict")
    assert b._regroup_pages(stale, file_chunks(cells), {9}) == hit
    windows = []
    _, cards = b._format_context([hit], windows=windows)
    answer = b._normalize_answer(dict(used_sources=[1], source_quotes=[dict(n=1, quote=hit["text"])]))
    sources, issues = source_context.resolve_sources(answer, cards, windows)
    assert not sources and issues


def test_regroup_unnamed_page_cannot_join_tables_or_mislabeled_file():
    from pmoos.pipeline.block1_answers import _regroup_pages
    cells = index(table(9, "Таблица А"), table(9, "Таблица Б"), table(9, "Другой том", file="Иной.pdf"))
    chunks = file_chunks(cells)
    assert [c["id"] for c in chunks] == ["id-0", "id-1"]
    for c in chunks:
        del c["file"]
    h = cells[FILE, 0]
    del h["payload"]["file"]
    reg = _regroup_pages(h, chunks, {9})
    assert reg["expanded_from"] == ["id-0"]


@pytest.mark.parametrize("other_page", [9, 10])
def test_regroup_does_not_restore_table_3_33_as_part_of_3_32(other_page):
    from pmoos.pipeline.block1_answers import _regroup_pages
    cells = index(table(9, "Таблица 3.32. Дневное воздействие. Шум в точке А"),
                  table(other_page, "47,2 дБА в точке Б ночью. Данные таблицы 3.33."),
                  table(other_page, "Шум на иной площадке", table_src="grid"))
    chunks = file_chunks(cells)
    for i in (0, 1):
        for h in (cells[FILE, i], find(cells, i)[0]):
            reg = _regroup_pages(h, chunks, {9, 10})
            assert reg["expanded_from"] == [h["id"]]
            assert reg["text"] == cells[FILE, i]["text"]
            check_parts(cells, reg)


def test_regroup_preserves_confirmed_continuation_and_split_row_without_duplicating_hits():
    from pmoos.pipeline.block1_answers import _regroup_pages
    cells = index(table(198, "ИЗА | ГВС\n5501 | 0,25", table_cut="rows"),
                  table(198, "ИЗА | ГВС\n5502 | 0,25", table_cut="rows", table_head="ИЗА | ГВС"),
                  table(198, "продолжение строки", row_cont=True, table_cut="rows"),
                  table(198, "ИЗА | Высота\n5503 | 5", table_cut="rows"))
    chunks = file_chunks(cells)
    for i in (0, 1, 2):
        reg = _regroup_pages(cells[FILE, i], chunks, {198})
        assert reg["expanded_from"] == ["id-0", "id-1", "id-2"]
        check_parts(cells, reg)
    a, b = [_regroup_pages(h, chunks, {198}) for h in find(cells, 1, 2)]
    assert a["expanded_from"] == ["id-0", "id-1"] and b["expanded_from"] == ["id-2"]


@pytest.mark.parametrize("key,changed", [("file", "Другой.pdf"), ("section", "POS"), ("doc_sha", "b"*64),
                                         ("version", 2), ("raw_sha", "c"*64)])
def test_regroup_text_only_from_own_document_and_edition(key, changed):
    from pmoos.pipeline.block1_answers import _regroup_pages
    meta = dict(version=1, raw_sha="d"*64)
    cells = index(text(181, "Расчёт ДЭС", **meta), text(182, "Qог=0.213467", **meta),
                  text(182, "Чужая строка", **meta))
    chunks = file_chunks(cells)
    chunks[2][key] = changed
    h = cells[FILE, 0]
    reg = _regroup_pages(h, chunks, {181, 182})
    assert reg["expanded_from"] == ["id-0", "id-1"] and reg["wide"]
    assert reg["parts"][1]["version"] == 1 and reg["parts"][1]["raw_sha"] == "d"*64
    check_parts(cells, reg)
    chunks[0][key] = changed
    assert _regroup_pages(h, chunks, {181, 182}) == dict(h, source_conflict=True)
