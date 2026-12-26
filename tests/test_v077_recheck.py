"""Регрессии старых решений при чтении, согласовании и возврате на сверку."""
from copy import deepcopy
import json

import pytest

from app.gui import server
from pmoos import memory
from pmoos.output import docx_writer, training_export
from pmoos.output.source_review import require_current_sources
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block
from pmoos.pipeline.source_context import current_issues
from pmoos.projects import create_project

PROJECT = "Испытания"
GOOD = "Уровень шума днём 51 дБА, ночью 43 дБА."
SWAPPED = "Уровень шума днём 43 дБА, ночью 51 дБА."
DOCS = "Акт обследования от 05.03.2024. Протокол отбора от 14.06.2024."
MACHINES = "Совместная работа автокрана и экскаватора не предусмотрена."


def card(n, phrase=GOOD, original=GOOD, **kwargs):
    row = dict(number=str(n), remark="Уточнить сведения о работах", answer=phrase,
               status="proposed", sources=[dict(file=f"Проект {n}.pdf", loc="стр. 9", snippet=original)])
    return dict(row, **kwargs)


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "Данные"))
    create_project(PROJECT)
    return project_paths(PROJECT)["answers"]


@pytest.mark.parametrize("text,quote", [
    ("Акт обследования от 14.06.2024.", DOCS),
    ("Протокол отбора от 5 марта 2024 года.", DOCS),
    ("Акт от 14.06.2024 №15.", "Акт №15 от 05.03.2024. Акт №16 от 14.06.2024."),
    ("Акт №15 от 14.06.2024.", "Акт от 14.06.2024 №150."),
    ("Акт от 31.02.2024.", "Акт от 31.02.2024."),
    ("Проверки в 2024 г.", "Проверки в 2023 г."),
    ("Проверки в 2024 году.", "ГОСТ 0000-2024."),
    ("Водоотведение в реку предусмотрено.", "Водоотведение не предусмотрено в реку."),
    (MACHINES, "Отвод воды в канализацию."),
    ("Одновременная работа крана и экскаватора не предусмотрена.", "Строка 31."),
    (MACHINES, "График сброса дождевых вод согласован."),
    ("Работа автокрана и экскаватора одновременно не предусмотрена.", "Режим отведения осадков."),
    (SWAPPED, GOOD),
    ("Превышения присутствуют.", "Превышения отсутствуют."),
    ("Письмо №17 от 05.02.2025.", "Письмо №17 от 12.02.2025, №18 от 05.02.2025."),
])
def test_bad_old_and_fresh(text, quote):
    for fields in ({}, dict(source_selection_issues=[], source_issues=[], low_support=False)):
        a = card(1, text, quote, **fields)
        previous = deepcopy(a)
        assert current_issues(a)
        assert not memory.example_ready(a)
        with pytest.raises(ValueError, match="№1"):
            require_current_sources(PROJECT, [a])
        assert previous == a


@pytest.mark.parametrize("text,quote", [
    ("Акт от 05.03.2024.", DOCS),
    ("Протокол отбора от 14 июня 2024 года.", DOCS),
    ("Акт №15 от 14.06.2024.", "Акт от 14 июня 2024 года №15."),
    ("Проверки в 2024 году.", "Проверки в 2024 г."),
    ("Водоотведение в реку предусмотрено.", "Водоотведение предусмотрено в реку."),
    ("Водоотведение в реку не предусмотрено.", "Водоотведение не предусмотрено в реку."),
    (MACHINES, "Автокран и экскаватор работают в разное время."),
    (MACHINES, "По утверждённому графику техника работает поочерёдно."),
    (GOOD, GOOD),
])
def test_valid_old_examples(text, quote):
    assert not current_issues(card(1, text, quote))


@pytest.mark.parametrize("field", ["answer", "user_answer", "edit_shall", "volume_edits", "correction"])
def test_each_field_is_checked_again_after_modification(field):
    a = card(1, source_selection_issues=[], source_issues=[])
    assert current_issues(a) == []
    a[field] = {"1": {"edit_shall": SWAPPED}} if field == "volume_edits" else SWAPPED
    assert current_issues(a)
    a["sources"][0]["snippet"] = SWAPPED
    if field in {"answer", "user_answer"}:
        assert not current_issues(a)
    else:
        assert current_issues(a)  # исходный ответ теперь противоречит цитате
    a["sources"][0]["snippet"] = GOOD
    a[field] = {} if field == "volume_edits" else GOOD
    assert not current_issues(a)


@pytest.mark.parametrize("quote,allowed", [
    ("Письмо № 15 от 10 февраля 2025 года.", True),
    ("Письмо от 10 февраля 2025 года № 15.", True),
    ("Письмо № 15 от 11 февраля 2025 года.", False),
    ("Письмо № 16 от 10 февраля 2025 года.", False),
    ("Письмо № 15 от 11 февраля 2025 года. Письмо № 16 от 10 февраля 2025 года.", False),
    ("10 февраля 2025 года. Письмо № 15.", False),
    ("Письмо № 150 от 10 февраля 2025 года.", False),
])
def test_equivalent_calendar_date_in_writer(quote, allowed):
    assert bool(docx_writer._novel_entities("Письмо № 15 от 10.02.2025.", quote)) != allowed


def test_reading_does_not_change_old_answers_and_bulk_preserves_good(store):
    rows = [card(1), card(2, SWAPPED), card(3, SWAPPED, source_selection_issues=[]), card(4)]
    block._save(PROJECT, {"answers": rows})
    before = store.read_bytes()
    cards = server.api_answers({"project": PROJECT}, None)["answers"]
    assert store.read_bytes() == before
    assert [a["number"] for a in cards if a["source_issues"]] == ["2", "3"]
    with pytest.raises(ValueError):
        server.api_decide({}, dict(project=PROJECT, numbers=["2"], confirm_flags=True))
    assert store.read_bytes() == before
    reply = server.api_decide({}, dict(project=PROJECT, numbers=["1", "2", "3", "4"], bulk=True))
    assert reply["kept"] == ["2", "3"] and reply["count"] == 2
    assert [v["remark_number"] for v in training_export.build_triples(PROJECT)] == ["1", "4"]
    assert [v["remark_number"] for v in training_export.build_triples(PROJECT, accepted_only=False)] == ["1", "4"]


def test_reopen_only_reviewed_rows_with_revisions(store):
    rows = [card(1, SWAPPED, status="edited", force_apply={"*": True}),
            card(2, SWAPPED, status="accepted"), card(3, status="accepted")]
    block._save(PROJECT, {"answers": rows})
    cards = server.api_answers({"project": PROJECT}, None)["answers"]
    versions = {a["number"]: a["revision"] for a in cards}
    body = dict(project=PROJECT, numbers=["1", "2"], status="proposed", reopen_sources=True, revisions=versions)
    before = store.read_bytes()
    for change in (dict(revisions={}), dict(revisions=dict(versions, **{"2": "старая"})),
                   dict(numbers=["1", "3"]), dict(numbers=["1", "7"]), dict(status="accepted")):
        with pytest.raises((ValueError, KeyError)):
            server.api_decide({}, {**body, **change})
        assert store.read_bytes() == before
    assert server.api_decide({}, body)["count"] == 2
    result = json.loads(store.read_bytes())["answers"]
    assert result[2] == rows[2]
    assert [a["status"] for a in result] == ["draft", "draft", "accepted"]
    assert result[0]["expert_fields"] == ["answer"] and not result[0].get("force_apply")
    assert result[0]["reopen_history"][0]["approvals"]["force_apply"] == {"*": True}
    for old, new in zip(rows, result):
        assert old["sources"] == new["sources"] and old["answer"] == new["answer"]
    with pytest.raises(ValueError):
        server.api_decide({}, body)
