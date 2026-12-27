"""Начало без индекса, повтор поиска и замена ведомости на одном объекте."""
from pathlib import Path

import pytest

from test_v0104_review import PROJECT, QUESTION, obj, book, choose, inspect, start
from app.gui import server
from pmoos.ingest.remark_files import versions
from pmoos.pipeline import block1_answers as b


def rows():
    return book(*[[str(n), QUESTION, "6.2"] for n in range(31, 35)])


def drafts(raw, **params):
    r = inspect(raw)
    assert r["draft_stamp"] and r["stamp"] != r["draft_stamp"]
    return inspect(raw, step="drafts", stamp=r["draft_stamp"], **params)


def cards():
    return server.api_answers({"project": PROJECT}, {})["answers"]


def edit(pos, fields):
    a = cards()[pos]
    return server.api_answer_edit({}, dict(project=PROJECT, number=a["number"],
                                           fields=fields, revision=a["revision"]))


def test_first_review(obj):
    paths, calls = obj
    raw = rows()
    r = inspect(raw)
    assert not paths["answers"].exists() and not versions(paths["remarks_dir"])
    result = inspect(raw, step="drafts", stamp=r["draft_stamp"])
    assert "launch" not in result and result["created"] == ["31", "32", "33", "34"]
    assert not calls and not paths["answers"].with_name("answers_state.json").exists()
    assert len(cards()) == 4
    for a in cards():
        assert not a["answer"] and not a["sources"] and not a["manual_input"]
        assert not a["needs_ai"] and not a["error"] and a["manual_start"]
        assert a["status"] == "draft" and a["target_volumes"] == ["6.2"]
    assert inspect(raw)["counts"] == {"retry": 4}
    with pytest.raises(ValueError):
        b.set_decisions(PROJECT, [{"number": "31", "status": "accepted"}])


@pytest.mark.parametrize("how", ["missing", "commit", "invalid", "file", "other", "active", "index", "object"])
def test_guard(obj, how, monkeypatch):
    paths, _ = obj
    raw = rows()
    r = inspect(raw)
    stamp = r["draft_stamp"]
    if how == "missing":
        stamp = ""
    if how == "commit":
        stamp = r["stamp"]
    if how == "invalid":
        stamp += "a"
    if how == "file":
        raw = book(["7", QUESTION, "6.1"])
    if how == "other":
        monkeypatch.setattr(server, "_ot", lambda p: "линейный")
    if how == "active":
        monkeypatch.setattr(b, "answers_running", lambda p: True)
    if how == "index":
        monkeypatch.setattr("pmoos.index.indexer.is_running", lambda p: True)
    if how == "object":
        b._save(PROJECT, {"project": "Другой", "answers": []})
        stamp = inspect(raw)["draft_stamp"]
    with pytest.raises(ValueError):
        inspect(raw, step="drafts", stamp=stamp, archive="1", extract="1")
    assert not versions(paths["remarks_dir"]) and not b.load_answers(PROJECT).get("answers")


def test_arbitrary_text(obj):
    q = dict(project=PROJECT, name="Безномера.txt")
    raw = "Уточнить расчёты в целом.".encode()
    got = server.api_remarks_review(q, raw)
    assert got["needs_ai"] and not got["draft_stamp"]
    with pytest.raises(ValueError):
        server.api_remarks_review(dict(q, stamp=got["stamp"], step="drafts", extract="1"), raw)
    assert not b.load_answers(PROJECT)


@pytest.mark.parametrize("field", ["answer", "missing_data", "edit_location", "edit_shall", "edit_was"])
def test_only_one_expert_field(obj, field):
    paths, calls = obj
    raw = rows()
    drafts(raw)
    result = edit(0, {field: "Сверить состав техники с графиком."})
    assert any("Нет исходных томов" in w for w in result["warnings"])
    first = b.load_answers(PROJECT)["answers"][0]
    assert field in first["expert_fields"] and first["status"] == "draft"
    new = inspect(raw)
    assert new["counts"] == {"keep": 1, "retry": 3}
    after = start(choose(raw, new))
    assert calls == ["32", "33", "34"]
    assert after["answers"][0] == first
    if field != "answer":
        assert "Без текста ответа: 1" in b.read_answers_state(PROJECT)["message"]
        assert not cards()[0]["answer"]
    assert len(versions(paths["remarks_dir"])) == 1


@pytest.mark.parametrize("why", ["fail", "stop"])
def test_incomplete_pack(obj, monkeypatch, why):
    _, calls = obj
    raw = rows()
    drafts(raw)
    edit(3, {"missing_data": "Нужны исходные значения."})
    before = b.load_answers(PROJECT)["answers"]
    fake = b._answer_pack

    def once(*args):
        pack = fake(*args)
        if why == "fail":
            pack[0].update(needs_ai=True, error="Испытание")
        else:
            monkeypatch.setattr(b, "_ans_stop_requested", lambda p: True)
        return pack

    with monkeypatch.context() as m:
        m.setattr(b, "_answer_pack", once)
        state = start(choose(raw, inspect(raw)))
    assert calls == ["31"] and state["partial"]
    assert state["answers"][1:] == before[1:] and len(cards()) == 4
    assert b.read_answers_state(PROJECT)["status"] == ("error" if why == "fail" else "paused")
    if why == "stop":
        monkeypatch.setattr(b, "_ans_stop_requested", lambda p: False)
    start(choose(raw, inspect(raw)))
    assert calls[1:] == (["31", "32", "33"] if why == "fail" else ["32", "33"])


@pytest.mark.parametrize("status", ["accepted", "edited", "rejected", "proposed", "draft"])
def test_archive_changed_only(obj, status):
    paths, calls = obj
    drafts(rows())
    data = b.load_answers(PROJECT)
    old = data["answers"]
    old[1].update(status=status, answer="Оставить текст", confirmed_requisites=["А"])
    b._save(PROJECT, data)
    raw = book(["32", QUESTION, "6.2"], ["31", QUESTION, "6.3"], ["9", QUESTION, "6.1"])
    with pytest.raises(ValueError, match="архив"):
        drafts(raw)
    assert b.load_answers(PROJECT) == data and len(versions(paths["remarks_dir"])) == 1
    assert drafts(raw, archive="1")["created"] == ["31", "9"]
    after = b.load_answers(PROJECT)
    assert after["answers"][0] == old[1]
    assert [a["number"] for a in after["answers"]] == ["32", "31", "9"]
    assert after["superseded_answers"] == [old[0], old[2], old[3]]
    assert after["remarks_file"]["name"] != data["remarks_file"]["name"]
    assert after["answers"][1]["answer"] == "" and after["answers"][1]["status"] == "draft"
    assert not calls


def test_changed_during_review(obj):
    paths, _ = obj
    raw = rows()
    drafts(raw)
    q = dict(project=PROJECT, selected=str(versions(paths["remarks_dir"])[0]))
    r = server.api_remarks_review(q, b"")
    edit(1, {"missing_data": "Оригинал."})
    before = paths["answers"].read_bytes()
    with pytest.raises(ValueError):
        server.api_remarks_review(dict(q, step="drafts", stamp=r["draft_stamp"]), b"")
    assert paths["answers"].read_bytes() == before


def test_saved_file_and_duplicate_numbers(obj):
    paths, calls = obj
    raw = book(["7", QUESTION, "6.1"], ["7", QUESTION, "6.2"], ["7.2", QUESTION, "6.3"])
    dest = choose(raw, inspect(raw))
    q = dict(project=PROJECT, selected=dest["path"])
    r = server.api_remarks_review(q, b"")
    result = server.api_remarks_review(dict(q, step="drafts", stamp=r["draft_stamp"]), b"")
    assert result["total"] == len(set(result["created"])) == 3 and "7.2" in result["created"]
    assert not calls and len(versions(paths["remarks_dir"])) == 1
    assert Path(result["path"]).read_bytes() == raw



@pytest.mark.parametrize("legacy,partial", [(True, True), (False, True), (False, False), (True, False)])
def test_wrong_question_in_old_table(obj, legacy, partial, monkeypatch):
    paths, _ = obj
    drafts(rows())
    data = b.load_answers(PROJECT)
    if legacy:
        data.pop("remarks_file")
    if partial:
        data.update(partial=True, count=1, answers=data["answers"][:1])
    row = data["answers"][0]
    row.update(status="proposed", answer="Сверка завершена.")
    expected = row["remark"]
    row["remark"] = "Другой текст в таблице."
    b._save(PROJECT, data)
    monkeypatch.setattr(b, "_memorize", lambda *a: None)
    with pytest.raises(ValueError, match="текст замечаний"):
        b.set_decision(PROJECT, "31", status="accepted")
    assert b.load_answers(PROJECT) == data
    row["remark"] = expected
    b._save(PROJECT, data)
    assert b.set_decision(PROJECT, "31", status="accepted")["answers"][0]["status"] == "accepted"


@pytest.mark.parametrize("kind", ["changed", "moved", "saved"])
def test_accept_after_replacement(obj, kind):
    paths, _ = obj
    first = drafts(rows())
    current = Path(first["path"])
    data = b.load_answers(PROJECT)
    data["answers"][0].update(status="proposed", answer="Сверка завершена.")
    b._save(PROJECT, data)
    raw = book(["31", QUESTION, "6.1"])
    if kind == "saved":
        choose(raw, inspect(raw), archive="1")
    elif kind == "moved":
        current.rename(paths["root"] / current.name)
    else:
        current.write_bytes(raw)
    with pytest.raises(ValueError, match="Файл замечаний"):
        b.set_decision(PROJECT, "31", status="accepted")
    assert b.load_answers(PROJECT) == data


def test_second_pause(obj, monkeypatch):
    raw = rows()
    drafts(raw)
    edit(3, {"answer": "Здесь сохранена ручная правка."})
    pack = b._answer_pack

    def fail_second(*args):
        new = pack(*args)
        if new[0]["number"] == "32":
            new[0].update(needs_ai=True, error="Причина прошлого отказа")
        return new

    def pause_now(*args):
        monkeypatch.setattr(b, "_ans_stop_requested", lambda *a: True)
        return pack(*args)

    monkeypatch.setattr(b, "_answer_pack", fail_second)
    old = start(choose(raw, inspect(raw)))
    b.set_decision(PROJECT, "31", status="rejected")
    monkeypatch.setattr(b, "_answer_pack", pause_now)
    after = start(choose(raw, inspect(raw), archive="1"))
    assert after["partial"] and after["answers"][1:] == old["answers"][1:]
    assert after["answers"][1]["error"] == "Причина прошлого отказа"
    assert len(cards()) == 4


def test_retry_same_name_and_bytes(obj):
    paths, _ = obj
    drafts(rows())
    raw = book(["31", QUESTION, "6.1"])
    once = drafts(raw, archive="1")
    assert once["name"] == "Вопросы (2).xlsx"
    before = paths["answers"].read_bytes()
    again = inspect(raw)
    assert again["same"] and not again["rebind"]
    twice = drafts(raw)
    assert not twice["created"] and twice["path"] == once["path"]
    assert paths["answers"].read_bytes() == before and len(versions(paths["remarks_dir"])) == 2


@pytest.mark.parametrize("first", [True, False])
def test_failure_between_two_files(obj, monkeypatch, first):
    paths, _ = obj
    if not first:
        drafts(rows())
    old_files = versions(paths["remarks_dir"])
    before = b.load_answers(PROJECT)
    raw = book(["31", QUESTION, "6.1"])

    def no_space(*args):
        raise OSError("Закончилось место")

    monkeypatch.setattr(b, "_save", no_space)
    with pytest.raises(OSError):
        drafts(raw, archive="1")
    assert before == b.load_answers(PROJECT)
    assert versions(paths["remarks_dir"]) == old_files
    assert next(paths["remarks_dir"].glob("Незавершённый импорт */*.xlsx")).read_bytes() == raw
