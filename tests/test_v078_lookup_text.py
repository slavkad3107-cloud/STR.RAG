"""Проверка поиска без подключения к профилю, сети или моделям."""
from copy import deepcopy
from pathlib import Path

import pytest

from pmoos.output import issue_sources as corpus, source_review
from pmoos.output.source_lookup_text import text_lookup


def _context(**docs):
    files, chunks = {}, {}
    for file, pages in docs.items():
        files[file] = dict(status="done", chunks=len(pages), raw_sha="a"*64, doc_sha="b"*64,
                           section="Пояснения", version="II")
        chunks[file] = []
        for i, (page, text) in enumerate(pages):
            loc = f"стр. {page}"
            p = dict(project="Учебный", file=file, loc=loc, page_number=page, chunk_index=i,
                     raw_sha="a"*64, doc_sha="b"*64, section="Пояснения", version="II")
            chunks[file].append((corpus.deterministic_id(file, loc, str(i), text), text, p))
    return Path(__file__).parent / "unused_project", files, chunks, set(), {}


def _find(query, *texts):
    return text_lookup("Учебный", _context(**{"План.pdf": list(enumerate(texts, 1))}), query)


def test_accepted_by_manual_choice_but_no_selection_yet():
    snippet = "Штат | 34 | чел.\nРабочие | 22 | чел.\nИТР | 12 | чел."
    ctx = _context(**{"План.pdf": [(5, snippet)]})
    before = deepcopy(ctx)
    source, = text_lookup("Учебный", ctx, "итр рабочие 22 12")
    assert ctx == before
    assert source["file"] == "План.pdf" and source["snippet"] == snippet
    assert source["page_number"] == 5 and source["loc"] == "стр. 5"
    assert source["raw_sha"] == "a"*64 and source["doc_sha"] == "b"*64
    assert source["chunk_index"] == 0 and source["chunk_id"] == ctx[2]["План.pdf"][0][0]
    assert source["version"] == "II" and source["section"] == "Пояснения"
    assert not set(source).intersection({"attribution", "verified", "status", "key"})
    doc = corpus._document("Учебный", source["file"], ctx)
    item = dict(text=snippet, loc="стр. 5", sha256="a"*64, verified=False)
    corpus._verify(source, item, doc)
    _, choices = source_review._choices(doc, source, item, add_found=True)
    assert item["verified"] and len(choices) == 1
    assert next(iter(choices.values())) == dict(source, attribution="specialist")


@pytest.mark.parametrize("query,text", [
    ("42", "Значение 42,75 м."),
    ("42,7", "Значение 142,7 м."),
    ("42,7", "Значение 42,78 м."),
    ("7", "Значение 42,7 м."),
    ("12", "Температура − 12 градусов."),
    ("12", "Температура -12 градусов."),
    ("435", "Всего 1 435 чел."),
    ("27", "Значение 27е-3 м."),
    ("27", "Значение 27/30."),
    ("2021", "Дата 01.01.2021."),
    ("10.1", "Таблица 10.11."),
    ("допустимое воздействие", "Недопустимое воздействие."),
    ('"ИТР 9"', "ИТР всего 9 чел."),
    ("ИТР … смену", "ИТР работают в смену."),
    ("таблица 8.1 33", "Таблица 8.1. Уровень 32 дБА.\nТаблица 8.2. Уровень 33 дБА."),
    ("таблица 8.1 33", "Таблица 8.1. Уровень 32 дБА. Таблица 8.2. Уровень 33 дБА."),
])
def test_no_false_matches(query, text):
    assert not _find(query, text)


@pytest.mark.parametrize("query,text", [
    ("42,75", "Значение 42,75 м."),
    ("− 12", "Температура − 12 градусов."),
    ("1 435", "Всего 1 435 чел."),
    ("8 12 345 67 89 1", "Код 8 12 345 67 89 1 указан."),
    ("«сбор отходов»", "СБОР\n отходов предусмотрен."),
    ("таблица 10.1", "Таблица 10.1. Расчёт"),
    ("№205/07", "Письмо №205/07 от 20.05.2006."),
    ("масса 3,45", "Указано 3,45 т. Масса груза."),
])
def test_literal_or_several_terms_in_one_excerpt(query, text):
    source, = _find(query, text)
    assert source["snippet"] in text


def test_no_join_or_invented_middle():
    assert not _find("бетон 48", "Лом, бетон", "Объём 48 м³.")
    assert not _find("бетон 48", "Лом, бетон. " + "сведения "*90 + "Объём 48 м³.")
    assert not _find("бетон 48", "Иной материал. Объём 48 м³.")


def test_overlap_reveals_word_or_number_cut_at_edge():
    ctx = _context(**{"Материалы.pdf": [(4, "Масса 74"), (4, "Масса 74,5 т. В том числе металл.")]})
    assert not text_lookup("Учебный", ctx, "74")
    ctx = _context(**{"Материалы.pdf": [(4, "Недопустимое воздействие."), (4, "допустимое воздействие.")]})
    assert not text_lookup("Учебный", ctx, "допустимое")


def test_ambiguity_and_exclusions():
    rows = [(6, "Схема работ."), (19, "Схема работ.")]
    ctx = _context(**{"Папка/А.pdf": rows, "Б.pdf": rows, "В.pdf": rows})
    ctx[3].add("б.pdf")
    sources = text_lookup("Учебный", ctx, "Схема работ", ["папка\\а.PDF"])
    assert {s["file"] for s in sources} == {"В.pdf"}
    assert {s["page_number"] for s in sources} == {6, 19}
    assert len({s["chunk_id"] for s in sources}) == 2
    assert not text_lookup("Учебный", ctx, "Схема работ", ["А.pdf", "В.pdf"])


def test_corrupt_or_different_edition_is_rejected():
    rows = [(3, "Схема работ.")]
    ctx = _context(**{"А.pdf": rows, "Б.pdf": rows, "В.pdf": rows, "Г.pdf": rows})
    ctx[1]["А.pdf"]["chunks"] = 2
    ctx[2]["Б.pdf"][0][2]["doc_sha"] = "c"*64
    ctx[2]["В.pdf"][0][2]["raw_sha"] = "d"*64
    ctx[2]["Г.pdf"][0][2]["version"] = "III"
    assert not text_lookup("Учебный", ctx, "Схема")


def test_limit_and_stable_order():
    pages = [f"Вторая очередь. Длина пути {k} м." for k in range(1, 21)]
    results = _find("длина пути", *pages)
    assert len(results) == 12 and results == _find("ДЛИНА пути", *pages)


def test_refused_manual_choice_not_offered(monkeypatch):
    monkeypatch.setattr(source_review, "_choices", lambda *args, **kwargs: ([], {}))
    assert not _find("длина пути", "Длина пути равна 200 м.")


@pytest.mark.parametrize("query", ["", "  ", "…", '"  "', None, "а"*301])
def test_bad_input(query):
    with pytest.raises(ValueError):
        _find(query, "Безопасный текст.")
