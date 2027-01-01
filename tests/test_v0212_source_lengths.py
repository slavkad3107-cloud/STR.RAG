"""Поиск длин на учебных данных, без моделей и индекса на диске."""

from pathlib import Path

import pytest

from pmoos.output import issue_sources as corpus, source_review
from pmoos.output.source_lookup_text import text_lookup


def context(*texts):
    name = "План.pdf"
    files = {
        name: dict(
            status="done", chunks=len(texts), raw_sha="a" * 64, doc_sha="b" * 64, section="POS", version="II"
        )
    }
    rows = []
    for i, text in enumerate(texts):
        loc = f"стр. {i + 1}"
        p = dict(
            project="Учебный",
            file=name,
            loc=loc,
            page_number=i + 1,
            chunk_index=i,
            raw_sha="a" * 64,
            doc_sha="b" * 64,
            section="POS",
            version="II",
        )
        rows.append((corpus.deterministic_id(name, loc, str(i), text), text, p))
    return Path(__file__).parent / "unused_project", files, {name: rows}, set(), {}


def find(query, *texts):
    return text_lookup("Учебный", context(*texts), query)


@pytest.mark.parametrize("unit", ["м", "км"])
def test_query_spelling_does_not_change_addresses_or_text(unit):
    texts = [f"Длина участка {v}{gap}{unit}." for v in ("28.73", "28,73") for gap in ("", " ", "\u00a0")]
    texts.append(f"Прокладка линии | {unit} | 28,73")
    texts.append(f"Длина линии\n{unit}\n28,73\nСверить по схеме.")
    texts.append(f"Кабель | 28.73 | {unit}")
    expected = None
    for value in ("28.73", "28,73"):
        for gap in ("", " ", "\u202f"):
            found = find(value + gap + unit, *texts)
            assert sorted(s["page_number"] for s in found) == list(range(1, len(texts) + 1))
            for source in found:
                assert source["snippet"] == texts[source["page_number"] - 1]
            if expected is not None:
                assert found == expected
            expected = found


def test_number_can_find_complete_length_without_changing_other_fields():
    texts = ["Длина 28,73м.", "Участок 28.73км.", "Другой показатель 28,73 т.", "п. 28.73"]
    assert {s["page_number"] for s in find("28,73", *texts)} == {1, 2, 3}
    assert {s["page_number"] for s in find("28.73", *texts)} == {1, 2, 4}
    assert [s["page_number"] for s in find("28,73 м", *texts)] == [1]
    assert [s["page_number"] for s in find("28.73 км", *texts)] == [2]
    assert not find("«28.73 м»", *texts)
    assert not find("28.73 т", *texts)


@pytest.mark.parametrize(
    "text",
    [
        "128,73м",
        "28,731 м",
        "1 28,73 м",
        "1  28.73м",
        "2.28.73 м",
        "А28,73 м",
        "28,73е-2 м",
        "± 28,73м",
        "−28,73 м",
        "-28,73 м",
        "+28,73 м",
        "5–28,73 м",
        "20 / 28,73 м",
        "28,73 мм",
        "28.73км",
        "28,73м²",
        "28,73м ²",
        "28.73м³",
        "28,73 м2",
        "28,73 м3",
        "28,73 м^2",
        "28,73 м / сут.",
        "28,73 м/ч",
        "28,73 м в год",
        "28,73 м на смену",
        "28,73 м за месяц",
        "28,73м · ч",
        "28,73 м/с²",
        "28,73 м\n/год",
        "28,73 м⁻¹",
        "28,73 м куб.",
        "28,73 мг/л",
        "28,73 мс",
        "28,73 м / т",
        "28,73 м. / год",
        "28,73 м², глубина указана в м.",
        "Пункт 28.73 м",
        "п. 28.73 м",
        "Раздел 28.73 м",
        "Таблица 28.73 м",
        "№ 28.73 м",
        "Код 28.73. Отметка высоты в м.",
        "п. 28.73\nм",
        "п. 28.73 | м",
        "А | м\n28.73 | м²",
        "Участок А | м | 28,73 км",
        "Участок | км | 28,73",
        "Ширина м\n28.73\nПункт 1",
        "Участок | м | 28,731",
        "Расход | м/год | 28.73",
        "План | м | 28.73\n/год",
    ],
)
def test_no_wrong_dimension_or_identifier(text):
    assert not find("28,73 м", text)
    assert not find("28.73м", text)


def test_one_exact_candidate_can_be_reviewed_without_rewriting_measurement():
    ctx = context("Длина канала — 28,73м.")
    (source,) = text_lookup("Учебный", ctx, "28.73 м")
    doc = corpus._document("Учебный", source["file"], ctx)
    item = dict(text=source["snippet"], loc="стр. 1", sha256="a" * 64, verified=False)
    corpus._verify(source, item, doc)
    _, choices = source_review._choices(doc, source, item, add_found=True)
    assert item["verified"] and len(choices) == 1
    assert next(iter(choices.values())) == dict(source, attribution="specialist")


@pytest.mark.parametrize("sep", [" | ", "\n", " "])
def test_one_unit_covers_values_in_the_same_row_only(sep):
    row = sep.join(("Протяжённость", "м", "62,1", "98,5", "28,73"))
    assert not find("28.73 км", row)
    assert not find("28.73 м", row.replace("98,5", "шт."))
    for query in ("28.73м", "28,73 м", "28,73м", "28.73 м"):
        (only,) = find(query, row)
        assert only["snippet"] == row


@pytest.mark.parametrize("text", ["номер 28.73м", "код 28.73 м", "28.73 м за 1 смену", "марка 28.73 м"])
def test_periods_and_identifiers(text):
    assert not find("28,73 м", text)
