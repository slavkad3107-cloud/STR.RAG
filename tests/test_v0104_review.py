"""Предпросмотр без записи, сохранение ручных полей, проверка выбора в фоне."""
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock

import openpyxl
import pytest

from app.gui import server
from pmoos.ingest import remarks as reader
from pmoos.ingest.remarks import Remark
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block, remark_review as review, volumes
from pmoos.projects import create_project

QUESTION = "Какие мероприятия снижают уровень шума?"
PROJECT = "Сверка"


def book(*rows):
    b = openpyxl.Workbook()
    b.active.append(["№", "Замечание", "Том", "Ответ"])
    for row in rows:
        b.active.append(row)
    buf = BytesIO()
    b.save(buf)
    b.close()
    return buf.getvalue()


def card(n="7", **changes):
    return dict(dict(number=n, remark=QUESTION+" Том 2.1", answer="Старый ответ.",
                     status="accepted"), **changes)


@pytest.fixture
def obj(monkeypatch):
    create_project(PROJECT)
    paths = project_paths(PROJECT)
    calls = []

    def fake(project, cfg, target, pack, *a, **k):
        calls.extend(r.number for r in pack)
        return [dict(number=r.number, remark=r.text, answer="Ответ для проверки.",
                     status="proposed") for r in pack]

    monkeypatch.setattr(block, "_answer_pack", fake)
    monkeypatch.setattr(block, "reverify_answers_locked", lambda *a, **k: {})
    monkeypatch.setattr(volumes, "use_project", lambda *a, **k: None)
    monkeypatch.setattr(reader, "_ai_extract", lambda *a, **k: pytest.fail("Запрос к модели"))
    return paths, calls


def start(chosen):
    return block.run_block1(PROJECT, {"answers.batch_size": 1},
                            remarks_path=chosen["path"], reviewed=chosen["launch"])


def inspect(raw, **query):
    return server.api_remarks_review(dict(project=PROJECT, name="Вопросы.xlsx", **query), raw)


def choose(raw, d, **kwargs):
    return inspect(raw, step="commit", stamp=d["stamp"], **kwargs)


@pytest.mark.parametrize("status", ["accepted", "edited", "rejected", "proposed", "draft"])
@pytest.mark.parametrize("manual", [{"user_answer": "Ответ специалиста."}, {"expert_fields": ["edit_shall"]}])
def test_no_retry_of_manual_changes(obj, status, manual):
    row = card(status=status, needs_ai=True, **manual)
    block._save(PROJECT, {"answers": [row]})
    raw = book(["7", QUESTION, "2.1"])
    data = inspect(raw)
    assert data["counts"] == {"keep": 1} and data["rows"][0]["manual"]
    start(choose(raw, data))
    assert block.load_answers(PROJECT)["answers"] == [row] and not obj[1]
    assert "Дозаполнить" not in block.read_answers_state(PROJECT)["message"]


@pytest.mark.parametrize("field", ["source_history", "reask_from", "restored_from"])
def test_draft_with_previous_work_is_preserved(obj, field):
    row = card(status="draft", needs_ai=True, **{field: ["сохранено"]})
    block._save(PROJECT, {"answers": [row]})
    raw = book(["7", QUESTION, "2.1"])
    data = inspect(raw)
    assert data["counts"] == {"keep": 1}
    start(choose(raw, data))
    assert block.load_answers(PROJECT)["answers"] == [row] and not obj[1]


def test_preview_only_and_changed_address(obj):
    paths, calls = obj
    a = card(user_answer="Ручное согласование.")
    b = card("8")
    c = card("9")
    block._save(PROJECT, {"answers": [a, b, c]})
    file = paths["answers"]
    contents = file.read_bytes()
    raw = book(["8", QUESTION, "2.1"], ["7", QUESTION, "2.2"], ["10", "Дополнить.", ""])
    data = inspect(raw)
    assert data["counts"] == dict(keep=1, change=1, new=1, remove=1)
    assert data["rows"][1]["answer"] == a["user_answer"]
    assert inspect(raw) == data
    with pytest.raises(ValueError, match="архив"):
        choose(raw, data)
    assert not list(paths["remarks_dir"].glob("*"))
    assert contents == file.read_bytes() and not calls
    chosen = choose(raw, data, archive="1")
    assert contents == file.read_bytes() and not calls
    start(chosen)
    result = block.load_answers(PROJECT)
    assert calls == ["7", "10"]
    assert result["superseded_answers"] == [a, c]
    assert result["answers"][0] == b
    assert result["answers"][1]["status"] == "proposed"


def test_rejected_without_manual_text_is_counted_as_archive(obj):
    a = card(status="rejected")
    block._save(PROJECT, {"answers": [a]})
    raw = book(["7", QUESTION, "2.1"])
    data = inspect(raw)
    assert data["counts"] == {"replace": 1} and data["archive"]
    start(choose(raw, data, archive="1"))
    assert obj[1] == ["7"]
    assert block.load_answers(PROJECT)["superseded_answers"] == [a]


@pytest.mark.parametrize("bad", [["7 "], ["7", "7"], [""]])
def test_uncertain_old_numbers(obj, bad):
    block._save(PROJECT, {"answers": [card(n) for n in bad]})
    with pytest.raises(ValueError, match="номера"):
        inspect(book(["7", QUESTION, "2.1"]))
    assert not obj[1]


@pytest.mark.parametrize("change", ["file", "decision", "other", "empty"])
def test_invalid_confirmation(obj, change):
    raw = book(["7", QUESTION, "2.1"])
    data = inspect(raw)
    if change == "file":
        raw = book(["7", QUESTION, "3"])
    elif change == "decision":
        block._save(PROJECT, {"answers": [card()]})
    elif change == "other":
        create_project("Второй")
        data = review.review("Второй", "Вопросы.xlsx", raw)
    else:
        data["stamp"] = ""
    with pytest.raises(ValueError):
        choose(raw, data)
    assert not list(obj[0]["remarks_dir"].glob("*")) and not obj[1]


@pytest.mark.parametrize("change", ["file", "decision", "new_version", "during", "false_token"])
def test_changed_after_review(obj, change, monkeypatch):
    raw = book(["7", QUESTION, "2.1"])
    chosen = choose(raw, inspect(raw))
    source = Path(chosen["path"])
    if change == "during":
        fake = block._answer_pack

        def now(*args, **kwargs):
            result = fake(*args, **kwargs)
            source.write_bytes(book(["12", "Иной вопрос.", ""]))
            return result
        monkeypatch.setattr(block, "_answer_pack", now)
    elif change == "decision":
        block._save(PROJECT, {"answers": [card()]})
    elif change == "new_version":
        server.api_remarks_upload(dict(project=PROJECT, name="А.xlsx"), raw)
    elif change == "file":
        source.write_bytes(book(["7", QUESTION, "2.2"]))
    else:
        chosen["launch"] = "0"*64
    was = block.load_answers(PROJECT)
    with pytest.raises(ValueError):
        start(chosen)
    assert obj[1] == (["7"] if change == "during" else [])
    assert was == block.load_answers(PROJECT)


def test_current_file_uses_same_identity(obj, monkeypatch):
    raw = book(["7", QUESTION, "2.1"])
    a = choose(raw, inspect(raw))
    d = review.review(PROJECT, selected=a["path"])
    b = review.review(PROJECT, selected=a["path"], stamp=d["stamp"])
    assert a == b
    assert len(list(obj[0]["remarks_dir"].glob("*"))) == 1
    mock = Mock(return_value=4)
    monkeypatch.setattr(block, "start_answers_background", mock)
    monkeypatch.setattr(server, "_ot", lambda p: "линейный")
    args = dict(project=PROJECT, action="start", remarks_path=b["path"])
    with pytest.raises(ValueError):
        server.api_answers_ctl({}, args)
    server.api_answers_ctl({}, dict(args, launch=b["launch"]))
    assert mock.call_args.kwargs["reviewed"] == b["launch"]


def test_ai_extraction_requires_separate_consent(obj):
    name, raw = "Произвольный.txt", "В тексте не выделена нумерация.".encode()
    d = review.review(PROJECT, name, raw)
    assert d["needs_ai"] and not d["rows"]
    with pytest.raises(ValueError, match="отдельный"):
        review.review(PROJECT, name, raw, stamp=d["stamp"])
    block._save(PROJECT, {"answers": [card()]})
    with pytest.raises(ValueError, match="без ИИ"):
        review.review(PROJECT, name, raw)
    assert not obj[1]


def test_space_normalization_and_order():
    old = dict(answers=[card(n) for n in ("1", "2")])
    result = review.differences([Remark(n, QUESTION+"\nТом    2.1") for n in ("2", "1")], old)
    assert [(r["number"], r["action"]) for r in result] == [("2", "keep"), ("1", "keep")]
