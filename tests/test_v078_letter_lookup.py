"""Автономные проверки подбора по синтетическому корпусу. Рабочий проект не требуется."""
from collections import defaultdict

import pytest

from pmoos.output import issue_sources as corpus
from pmoos.output.source_letter_lookup import heading, lookup, requested
from pmoos.pipeline.source_letters import check_pairs


PAIR = ("А-07/31", "03.02.2024")
TITLE = "ОТВЕТ АДМИНИСТРАЦИИ Г. СЕВЕРСКА № А-07/31 ОТ 03.02.2024 Г."
CLAIM = "Ответ от 03.02.2024 № А-07/31"
STAMP = "Взам. инв. №\n \nПодп. и дата\nЛист 12 Изм. Подп.\nДата\n\n16\n"
FILE = "Пример.pdf"
PROJECT = "Проверка"


def context(root, rows):
    """Те же проверки chunk_id и редакции, что при подготовке предложения в программе."""
    groups = defaultdict(list)
    for name, page, text, table in rows:
        loc = f"стр. {page}" + (" (таблица)" if table else "")
        index = len(groups[name])
        payload = dict(file=name, project=PROJECT, loc=loc, page_number=page, is_table=table,
                       section="TEST", chunk_index=index, doc_sha="a"*64, raw_sha="b"*64)
        cid = corpus.deterministic_id(name, loc, str(index), text)
        groups[name].append((cid, text, payload))
    files = {name: dict(status="done", chunks=len(items), section="TEST", raw_sha="b"*64)
             for name, items in groups.items()}
    return root, files, groups, set(), {}


@pytest.mark.parametrize("issuer", [
    "АДМИНИСТРАЦИИ Г. СЕВЕРСКА", "Управления г. Северска", "МП г.\nСеверска", "МП г. Южно-Северска",
])
def test_city_inside_issuer(issuer):
    text = f"Ответ {issuer} № А-07/31 от 03.02.2024"
    assert requested(text) == {PAIR}
    assert not check_pairs([dict(file=FILE, loc="стр. 1", snippet=text)], CLAIM)


@pytest.mark.parametrize("date", ["2024 г.", "03.02.2024 Г.", "2024г.", "2024   г."])
def test_period_after_year_still_ends_sentence(date):
    assert not requested(f"Ответ за {date} Документ № А-07/31 от 03.02.2024")


def test_requested_pairs_are_separate_and_unique():
    text = "Ответы от 03.02.2024 № А-07/31 и № Б-22. " + CLAIM
    assert requested(text) == {PAIR, ("Б-22", PAIR[1])}
    assert not requested("Приказ от 03.02.2024 № А-07/31. Ответ № Б-22 от 31.02.2024")
    assert not requested("Ответ № А-07/31 … от 03.02.2024")


def test_whole_title_and_original_spelling():
    assert heading(STAMP + TITLE, PAIR) == TITLE
    wrapped = TITLE.replace("07/", "07/\n").replace("2024 Г.", "2024Г.")
    assert heading(wrapped, PAIR) == wrapped.replace("\n", " ")
    other = "ПИСЬМО ДЕПАРТАМЕНТА ЭКОЛОГИИ ОТ 03.02.2024 № А-07/31"
    assert heading(other, PAIR) == other


@pytest.mark.parametrize("text", [
    "Содержание " + TITLE, TITLE + " ....... 16", TITLE + " 16", "Согласно " + TITLE,
    TITLE + " " + TITLE, TITLE + " № Б-22", "Реестр " + TITLE, "| " + TITLE + " |",
    TITLE.replace(" ОТ ", "\n\nОТ "), TITLE.replace("ОТВЕТ", "ПРИКАЗ"),
    TITLE.replace("/31", "/310"), TITLE.replace("А-07", "A-07"), TITLE.replace("03.02", "04.02"),
    TITLE.replace("03.02", "31.02"), TITLE.replace("ОТ 03", "… ОТ 03"),
    TITLE + " согласование получено", "ОТВЕТ № А-07/31 ОТ 03.02.2024",
])
def test_refuse_toc_ambiguity_and_partial_matches(text):
    assert not heading(text, PAIR)


def test_one_exact_address_no_search_history(tmp_path):
    ctx = context(tmp_path, [
        (FILE, 1, TITLE + " ............. 16", False),
        (FILE, 7, "По материалам изысканий получен " + TITLE, False),
        (FILE, 17, STAMP + TITLE, False),
        (FILE, 17, TITLE, True),
        (FILE, 17, STAMP + TITLE, False),
        (FILE, 23, TITLE, True),
    ])
    bad = ("А-07/31", "04.02.2024")
    results = lookup(PROJECT, ctx, [PAIR, PAIR, bad])
    assert not results[bad]
    single, = results[PAIR]
    assert single["file"] == FILE and single["loc"] == "стр. 17" and single["page_number"] == 17
    assert single["chunk_index"] == 2 and single["chunk_id"] == ctx[2][FILE][2][0]
    assert single["doc_sha"] == "a"*64 and single["raw_sha"] == "b"*64
    assert single["snippet"] == TITLE and "attribution" not in single
    assert not check_pairs([single], CLAIM)
    assert check_pairs([single], "Согласование работ получено письмом от 03.02.2024 № А-07/31.")


def test_different_origins_require_choice(tmp_path):
    ctx = context(tmp_path, [(FILE, 17, TITLE, False), (FILE, 18, TITLE, False),
                             ("А.pdf", 10, TITLE, False)])
    found = lookup(PROJECT, ctx, [PAIR])[PAIR]
    assert {(s["file"], s["page_number"]) for s in found} == {(FILE, 17), (FILE, 18), ("А.pdf", 10)}
    ctx[3].add(FILE.casefold())
    assert not lookup(PROJECT, ctx, [PAIR], ("А.pdf",))[PAIR]


def test_multiple_text_fragments_on_same_page(tmp_path):
    ctx = context(tmp_path, [(FILE, 17, TITLE, False), (FILE, 17, "Продолжение списка", False)])
    assert not lookup(PROJECT, ctx, [PAIR])[PAIR]


def test_damaged_edition_is_not_silently_substituted(tmp_path):
    ctx = context(tmp_path, [(FILE, 17, TITLE, False)])
    ctx[2][FILE][0][2]["raw_sha"] = "c"*64
    with pytest.raises(corpus._Unconfirmed):
        lookup(PROJECT, ctx, [PAIR])
