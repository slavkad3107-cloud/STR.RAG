"""Выдержка и её единицы должны относиться к одной записи."""

from copy import deepcopy

import pytest

from pmoos.output import issue_sources as corpus, source_review
from test_v0212_source_lengths import context, find, text_lookup
from test_v0212_source_length_note import A, B, sample


@pytest.mark.parametrize(
    "text",
    [
        "п. | 3.5 | м | 28,73",
        "пункт | 3.5 | м",
        "Тариф | 3,5 | м | 20,5",
        "Сечение | м | 3,5 | м²",
        "Длина | м | 3,5 | км",
        "Тариф | 3,5 | м | 10",
        "Длина 3,5 м\n²",
        "Скорость 3,5 м\r\nв час",
        "Скорость 3,5 м за 1,5 ч",
        "Скорость 3,5 м в течение часа",
        "Удельная длина 3,5 м на 1 км",
        "п. 3.5\nм",
        "Участок | 3,5\nм | 20,5",
        "Остаток | м | 3,5 | мм",
        "Сумма 3,5\nм\n28,73",
        "3,5\nм\n28,73",
        "Ширина м 3,5 4,8\nв час",
        "Длина 3,5 м\n2",
        "Сечение | м | 3,5 | м за смену",
        "Длина | м | 3,5 | м/ч",
    ],
)
def test_dimension_belongs_to_number_only(text):
    for query in ("3,5 м", "3.5м"):
        assert not find(query, text)


@pytest.mark.parametrize(
    "text",
    [
        "Длина 3,5\nм.",
        "3,5\nм",
        "пункт 3.5.2 3,5 м",
        "Кабель | 3,5 | м",
        "Монтаж | м | 3,5\n2 | Опоры | шт. | 8",
        "Объём работ | м | 3,5 | 12 | 42",
    ],
)
def test_keep_valid_inline_and_row_measurements(text):
    assert [s["snippet"] for s in find("3,5 м", text)] == [text]


def test_scoped_query_keeps_full_words_and_one_verified_original():
    right = "Пункт 3.5.2. По проекту длина 3,5м."
    options = [
        "Пункт 3.5.2, где 3,5 км и 9 м",
        "Пункт 3.5.2. Указано 3,5 м², шаг 2 м",
        "Пункт 3.5.2. Пункт 3.5.3. Длина 3,5 м",
        "Пункт 3.5.20. Длина 3,5 м",
        "Пункт 3.5.2. Проверка.\n3.5.3 Новая запись. Длина 3,5 м",
        "Пункт 3.5.2. " + "а " * 216 + "3,5 м²",
        "Пункт 3.5.2.\n\nМонтаж 3,5 м",
        "Пункт 3.5.2. Длина 13,5 м",
        right,
    ]
    ctx = context(*options)
    before = deepcopy(ctx)
    for query in ("пункт 3.5.2 3,5 м", "пункт 3.5.2 3.5м"):
        (source,) = text_lookup("Учебный", ctx, query)
        assert source["snippet"] == right and source["page_number"] == len(options)
        doc = corpus._document("Учебный", source["file"], ctx)
        item = dict(text=right, loc=source["loc"], sha256="a" * 64, verified=False)
        corpus._verify(source, item, doc)
        _, choices = source_review._choices(doc, source, item, add_found=True)
        assert item["verified"] and len(choices) == 1
        assert next(iter(choices.values())) == dict(source, attribution="specialist")
        assert not text_lookup("Учебный", ctx, query, target_files=["ПЛАН.PDF"])
        assert ctx == before
    assert not find("«пункт 3.5.2 3,5 м»", right)
    assert find("пункт 3.5.2", right)
    assert not find("3,5 м", "Пункт 3.5.2")
    assert find("пункт 3.5.2 3,5 м", "Пункт 3.5.2 3,5 м")


@pytest.mark.parametrize(
    "separator",
    [
        "Вариант Б",
        "Линия №2",
        "2.3 Объект",
        "Раздел II.",
        A.replace("28.73", "17.89"),
        B.replace("28,73", "17,89"),
    ],
)
def test_hint_must_not_jump_over_another_record(separator):
    assert not sample(block=A + "\n" + separator + "\n" + B)


def test_hint_is_bound_to_the_actual_query_record():
    # Изменённая единица в другой записи с тем же числом на том же листе.
    other = A.replace("км", "м") + "\n" + B.replace(" м:", " км:")
    assert not sample(block=other)
    assert not sample(snippet=B, block=other, query="28,73 м")
    assert not sample(snippet=A + "\nВариант Б", block=A + "\n" + B)
    assert not sample(snippet=A + "\nВариант Б", block=A + "\nВариант Б\n" + A + "\n" + B)


def test_scoped_hint_stays_within_the_requested_entry():
    text = "Пункт 7.3.2. " + A + "\n" + B + "\nПункт 7.3.3. Полоса 28,73 км."
    assert sample(snippet=text, block=text, query="пункт 7.3.2 28,73 км")
    assert not sample(snippet=text, block=text, query="пункт 7.3.3 28,73 км")


def test_hint_is_outside_the_selected_citation(monkeypatch, tmp_path):
    from pmoos.output import source_lookup

    text = A + "\n" + B
    ctx = context(text)
    body = dict(project="Учебный", number="7", revision="R", query="28,73 км", mode="text")
    answer = dict(number="7", status="draft", sources=[], retrieved_sources=[])
    before = deepcopy((answer, ctx))
    monkeypatch.setattr(corpus, "_root", lambda p: tmp_path)
    monkeypatch.setattr(corpus, "_read_json", lambda *a: {})
    monkeypatch.setattr(corpus, "_index", lambda *a: ctx)
    monkeypatch.setattr(source_lookup, "inactive_files", lambda p: set())
    monkeypatch.setattr(source_lookup, "_targets", lambda *a: set())
    (item,) = source_lookup.search(answer, body)["items"]
    assert "Сверьте единицы" in item["length_note"]
    row, mode = source_lookup.candidate(answer, dict(body, lookup=item["key"]), item["ordinal"])
    (selected,) = row["retrieved_sources"]
    assert mode == "text" and selected["snippet"] == item["snippet"] == A
    assert "length_note" not in selected and not row["sources"]
    assert (answer, ctx) == before
