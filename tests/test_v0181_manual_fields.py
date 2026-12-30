"""Личный ввод в сверке ведомости, включая черновик без текста ответа."""
from copy import deepcopy

import pytest

from pmoos.ingest.remarks import Remark
from pmoos.pipeline import block1_answers as block, remark_review
from test_v0104_review import PROJECT, QUESTION, book, inspect, obj
from test_v0106_drafts import drafts, edit


REQUEST = "Проверить состав и режимы работы техники для пункта 3.5.2."


def preview(**fields):
    a = dict(number="31", remark=QUESTION, status="draft", **fields)
    original = deepcopy(a)
    row, = remark_review.differences([Remark("31", QUESTION)], {"answers": [a]})
    assert a == original
    return row


def test_request_only_survives_review_and_goes_to_archive_on_confirmed_change(obj):
    paths, calls = obj
    raw = book(["7", "Проверить участок.", "6.1"], ["31", QUESTION, "6.2"])
    drafts(raw)
    edit(1, {"missing_data": REQUEST})
    before = block.load_answers(PROJECT)
    contents = paths["answers"].read_bytes()
    expected = [{"title": "Не хватает", "text": REQUEST}]
    same = inspect(raw)["rows"][1]
    assert same["action"] == "keep" and same["manual"] and not same["answer"]
    assert same["manual_fields"] == expected

    changed = book(["7", "Проверить участок.", "6.1"], ["31", QUESTION, "6.1"])
    review = inspect(changed)
    row = review["rows"][1]
    assert row["action"] == "change" and row["manual_fields"] == expected
    assert "6.2" in row["before"] and "6.1" in row["text"]
    assert inspect(changed) == review and not calls
    with pytest.raises(ValueError):
        inspect(changed, step="drafts", stamp=review["draft_stamp"])
    assert paths["answers"].read_bytes() == contents
    inspect(changed, step="drafts", stamp=review["draft_stamp"], archive="1")
    result = block.load_answers(PROJECT)
    assert result["superseded_answers"] == [before["answers"][1]]
    assert result["answers"][0] == before["answers"][0] and not calls
    assert result["answers"][1]["status"] == "draft"
    assert not result["answers"][1].get("missing_data")


def test_only_one_changed_question_in_75_and_original_answer_shown_once():
    cards = [dict(number=str(i), remark=QUESTION + " Том 6.2", status="accepted",
                  answer="Ранее", user_answer="Согласованный текст",
                  expert_fields=["answer", "missing_data"], missing_data=REQUEST)
             for i in range(1, 76)]
    new = [Remark(c["number"], c["remark"]) for c in cards]
    new[30].text = QUESTION + " Том 6.1"
    rows = remark_review.differences(new, {"answers": cards})
    assert [r["number"] for r in rows if r["action"] != "keep"] == ["31"]
    assert rows[30]["action"] == "change" and rows[30]["answer"] == "Согласованный текст"
    assert rows[30]["manual_fields"] == [{"title": "Не хватает", "text": REQUEST}]


def test_separate_fields_include_explicit_clears_and_distinguish_volumes():
    fields = ["edit_location", "edit_was", "edit_shall", "correction", "attachments",
              "volume_edits.6.1.edit_was", "volume_edits.6.1.edit_shall",
              "volume_edits.6.2.edit_location", "volume_edits.6.2.edit_shall"]
    row = preview(expert_fields=fields + fields, edit_location="Пункт 4", edit_was="Раньше",
                  edit_shall="Общий текст", correction="", attachments=["А; Б", "Схема\nлист 2"],
                  volume_edits={"6.1": dict(edit_was="Свой текст", edit_shall=""),
                                "6.2": dict(edit_location="Пункт 3", edit_shall="Правка 2",
                                            edit_was="Без ручной отметки")})
    assert len(row["manual_fields"]) == len(fields)
    assert {v["title"]: v["text"] for v in row["manual_fields"]} == {
        "Где править": "Пункт 4", "Было": "Раньше", "Стало": "Общий текст",
        "Корректировка": "", "Приложения": "А; Б\nСхема\nлист 2",
        "Том 6.1 · Было": "Свой текст", "Том 6.1 · Стало": "",
        "Том 6.2 · Где править": "Пункт 3", "Том 6.2 · Стало": "Правка 2"}


@pytest.mark.parametrize("old,shown", [
    (None, ""), ([], ""), ("", ""), ("Строка 1\n\nСтрока 2", "Строка 1\n\nСтрока 2"),
    (["Высота", "Схема"], "Высота\nСхема"),
    ({"Том А": "Высота", "Том Б": ["Схема", "План"]}, "Том А — Высота\nТом Б — Схема\nПлан"),
])
def test_old_request_and_removed_card(old, shown):
    a = dict(number="12-а", remark=QUESTION, status="draft", missing_data=old,
             attachments="План; Акт", expert_fields=["missing_data", "attachments"])
    row, = remark_review.differences([], {"answers": [a]})
    assert row["action"] == "remove" and row["manual"]
    assert row["manual_fields"] == [{"title": "Не хватает", "text": shown},
                                     {"title": "Приложения", "text": "План\nАкт"}]


@pytest.mark.parametrize("marks", [None, [], ["answer"], "missing_data", {"missing_data": True},
                                   [None, {}, "token", "request_history", "ai_text", "metadata",
                                    "volume_edits.other.edit_shall", "volume_edits.6.1.token"]])
def test_no_service_or_unmarked_fields(marks):
    row = preview(expert_fields=marks, missing_data="Не помечено", token="Служебное",
                  ai_text={"answer": "Сведения модели"}, request_history=["Другая редакция"],
                  volume_edits={"other": {"edit_shall": "Не том"}, "6.1": {"token": "Скрыто"}})
    assert "manual_fields" not in row


@pytest.mark.parametrize("bad", [{"token": "служебное"}, {"source_history": ["история"]},
                                 {"Запрос": [{"authorization": "скрыто"}]}, "sk-" + "0" * 24,
                                 "Автоматический ответ не сформирован. Ошибка поставщика."])
def test_malformed_request_does_not_expose_service_notes(bad):
    row = preview(expert_fields=["missing_data", "edit_location"], missing_data=bad, edit_location="Пункт 6")
    assert row["manual_fields"] == [{"title": "Где править", "text": "Пункт 6"}]


@pytest.mark.parametrize("stale", [False, True])
def test_review_conflict_keeps_message_and_does_not_hide_unexpected_errors(monkeypatch, stale):
    import json
    from test_v0155_resume import handler
    problem = remark_review.ReviewChanged() if stale else RuntimeError("Ошибка чтения данных.")
    h = handler(monkeypatch, "remarks_review", b"raw", 3, fail=problem)
    h._route("POST")
    assert h.codes == ([409] if stale else [500])
    assert len(h.errors) == 1
    assert json.loads(h.wfile.getvalue())["error"] == str(problem)


def test_different_bytes_raise_review_changed(obj):
    raw = book(["7", "Проверить отметки.", "6.1"])
    state = inspect(raw)
    other = book(["7", "Проверить отметки.", "6.2"])
    with pytest.raises(remark_review.ReviewChanged, match="Откройте сверку заново"):
        inspect(other, step="commit", stamp=state["stamp"])
    assert not block.load_answers(PROJECT)
