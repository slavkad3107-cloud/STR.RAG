"""Строгий поиск остаётся самостоятельным. Знак не пропадает при просмотре."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_lookup as lookup, source_signs as signs

fx = runpy.run_path(str(Path(__file__).with_name("test_v0127_complex.py")))
A, C, ANSWER, docs, setup = (fx[key] for key in ("A", "C", "ANSWER", "docs", "setup"))


def example(tmp_path, monkeypatch, *texts):
    rows = list(enumerate(texts, 1))
    context = docs(**{C: rows, A: rows})
    request = setup(tmp_path, monkeypatch, context)
    return dict(request, mode="target", signed_context=True, query="35"), context


@pytest.mark.parametrize("sign", "-+−±–—")
@pytest.mark.parametrize("space", [" ", "\u00a0", "\n"])
def test_sign_and_original_unit_are_kept(tmp_path, monkeypatch, sign, space):
    full = f"Указана величина {sign}{space}35 мм."
    body, _ = example(tmp_path, monkeypatch, full)
    before = deepcopy(ANSWER)
    result = lookup.search(before, body)
    assert result["preview_only"] and result["signed_context"]
    item, = result["items"]
    assert item["file"] == C and item["snippet"] == full
    assert item["signed_parts"] == ["Указана величина ", sign+space+"35", " мм."]
    candidate, mode = lookup.candidate(before, dict(body, lookup=item["key"], mode="text"), 0)
    assert mode == "target" and candidate["retrieved_sources"][0]["snippet"] == full
    assert before == ANSWER


@pytest.mark.parametrize("query,text", [
    ("35", "Пик -35 м."), ("35", "Пик - 350 м."), ("35", "Пик - 35Б."),
    ("35", "Отметка - 35,7 м."), ("35", "Уровень - 35.0 м."), ("35", "Пик - 35, 7 м."),
    ("35", "Отметка - 35/42."), ("35", "Пункты - 35-41."), ("35", "Пункты 32 - 35."),
    ("35", "От 12 – 35 дней."), ("35", "Около 10 035."), ("35", "Расход - 35 000."),
    ("35", "Масса - 35E-03 т."), ("03", "Масса 35е- 03 т."), ("35", "Масса 35 т."),
    ("35", "Отклонение -35.432 м."), ("35.0", "Отклонение - 35.000 мм"),
    ("35,0", "Проект - 35.0 м."), ("35", "Расход - 35 - 40 л/с."),
    ("0,1", "Доля - 0,13"), ("0,1", "Доля - 0.1"),
])
def test_do_not_offer_another_number(tmp_path, monkeypatch, query, text):
    body, _ = example(tmp_path, monkeypatch, text)
    assert not lookup.search(ANSWER, dict(body, query=query))["items"]


@pytest.mark.parametrize("bad", [
    {"signed_context": 1}, {"signed_context": None}, {"signed_context": "true"},
    {"mode": "text"}, {"mode": "letters"}, {"file": A},
] + [{"query": v} for v in ("-35", "+ 35", "−35", "35.", "3,5.0", "03 5", "35/7", "3e5", "1"*33)])
def test_bad_request_is_refused(tmp_path, monkeypatch, bad):
    body, _ = example(tmp_path, monkeypatch, "Количество - 35 шт.")
    with pytest.raises(ValueError):
        lookup.search(ANSWER, dict(body, **bad))


def test_keep_other_pages_and_strict_search(tmp_path, monkeypatch):
    line = "Годовой расход - 35 т."
    body, ctx = example(tmp_path, monkeypatch, line, line)
    old = dict(body)
    old.pop("signed_context")
    assert not lookup.search(ANSWER, old)["items"]
    assert not lookup.search(ANSWER, dict(old, mode="text"))["items"]
    assert len(lookup.search(ANSWER, dict(old, mode="text", query="- 35"))["items"]) == 2
    assert len(lookup.search(ANSWER, body)["items"]) == 2
    ctx[3].add(C.casefold())
    assert not lookup.search(ANSWER, body)["items"]
    assert not lookup.search(ANSWER, old)["items"]


def test_overlapping_snippets_are_not_two_places(tmp_path, monkeypatch):
    line = "Годовой расход - 35 т."
    body, _ = example(tmp_path, monkeypatch, line)
    context = docs(**{C: [(1, line), (1, line+" Указан для всех участков."), (2, line)]})
    setup(tmp_path, monkeypatch, context)
    items = lookup.search(ANSWER, body)["items"]
    assert sorted(i["loc"] for i in items) == ["стр. 1", "стр. 2"]


def test_assignment_and_number_as_printed(tmp_path, monkeypatch):
    line = "Поток на расчётный год T = 1 - 135.000 авт/сут"
    body, _ = example(tmp_path, monkeypatch, line)
    item, = lookup.search(ANSWER, dict(body, query="135.000"))["items"]
    assert item["snippet"] == line
    assert item["signed_parts"][1] == "- 135.000"


def test_multiline_cell_keeps_name_and_dash(tmp_path, monkeypatch):
    line = "1280 Вещество\nОБУВ\n1,20000\n \n- \n0,821772 \n1300 Следующая позиция\n4,8"
    body, _ = example(tmp_path, monkeypatch, line)
    item, = lookup.search(ANSWER, dict(body, query="0,821772"))["items"]
    assert item["snippet"] in line and "Вещество" in item["snippet"]
    assert item["signed_parts"][1] == "- \n0,821772"
    assert signs.valid("0,821772")



@pytest.mark.parametrize("tail", [
    " E", " E-", " Е−", " ,01 м", " . 01 м", "\n,3 мм.", " E-4 т/г", " Е−04 т/год", " × 10⁻³ мг",
    "+20", " + 00.", "-СП", "…36", " / 42", " - 36",
])
def test_number_continues_after_space_or_sign(tmp_path, monkeypatch, tail):
    body, _ = example(tmp_path, monkeypatch, "Надпись - 35"+tail)
    assert not lookup.search(ANSWER, body)["items"]


@pytest.mark.parametrize("chunks", [
    ["Объём работ за весь период - 35", "период - 35,21 т."],
    ["Объём работ за весь период - 35", "период -  35,21 т."],
    ["Объём  работ за весь период - 35", "Объём работ за весь период -\n35,21 т."],
    ["На рассматриваемом участке. Нагрузка - 35", "Нагрузка - 351 ед."],
    ["Масса вещества в расчёте - 35", "расчёте - 35E-03 т/год."],
    ["Температура в интервале от 32 - 35 градусов.", "- 35 градусов."],
    ["По данным наблюдений - 35", "- 35 ,25 м"],
])
def test_neighbor_proves_cutoff_on_same_page_only(tmp_path, monkeypatch, chunks):
    body, _ = example(tmp_path, monkeypatch, *chunks)
    assert len(lookup.search(ANSWER, body)["items"]) == 1
    setup(tmp_path, monkeypatch, docs(**{C: [(1, t) for t in chunks]}))
    assert lookup.search(ANSWER, body)["items"] == []


@pytest.mark.parametrize("separator", ["\n", "\n \n"])
def test_name_retained_when_the_next_line_is_absent(tmp_path, monkeypatch, separator):
    line = "1280 Вещество\nОБУВ\n1,20000"+separator+"- \n0,821772"
    body, _ = example(tmp_path, monkeypatch, line)
    item, = lookup.search(ANSWER, dict(body, query="0,821772"))["items"]
    assert item["snippet"].startswith("Вещество") and item["snippet"] in line


def test_substance_with_only_the_code_of_the_following_row(tmp_path, monkeypatch):
    line = "1280 Вещество\nОБУВ\n1,20000\n\n- \n0,821772\n1300"
    body, _ = example(tmp_path, monkeypatch, line)
    item, = lookup.search(ANSWER, dict(body, query="0,821772"))["items"]
    assert item["snippet"].startswith("Вещество") and item["snippet"] in line
