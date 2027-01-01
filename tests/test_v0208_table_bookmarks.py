"""Закладки на исправляемый том не заменяют источники. Все данные учебные."""

from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import noise_review, source_review, table_bookmarks as marks

pytest.importorskip("fitz")
_make = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_tables.py")))

FILE = "Учебный/Том 4.2.pdf"
SHA = "1" * 64
TICKET = "2" * 64
ADDR = "4.2", "7", "18", {"7.12"}
BOOK = dict(file=FILE, book="a" * 64, sha256=SHA, target=True, copy=False)


@pytest.fixture
def sample(monkeypatch):
    answer = dict(
        number=4,
        remark="Шум при совместной работе техники.",
        status="draft",
        sources=[],
        retrieved_sources=[dict(file=FILE, loc="PDF 1", snippet="Фрагмент")],
        missing_data=["График"],
        target_volumes=["4.2"],
    )
    data = noise_review._review(_make["_pdf"](), 1)
    items = marks.options(answer, ADDR, FILE, SHA, data["tables"], 1)
    assert len(items) == 1
    data.update(
        page=1,
        file=FILE,
        sha256=SHA,
        noise_request="Проверьте значения",
        table_bookmarks=items,
        noise_ticket=TICKET,
    )
    body = dict(
        action="table_bookmarks",
        project="Учебный",
        number="4",
        revision="r1",
        page=1,
        ticket=TICKET,
        keys=[items[0]["key"]],
    )
    monkeypatch.setattr(marks.source_books, "_snapshot", lambda *_: ([BOOK],))
    monkeypatch.setattr(marks.source_lookup, "selection_stamp", lambda *_: (1, 2))

    def read(q, original, raw):
        assert original is answer and not raw
        assert set(q) == {"project", "number", "revision", "book", "page", "shown_sha", "check"}
        assert q["book"] == BOOK["book"] and q["shown_sha"] == SHA and q["check"] == "noise"
        return data

    monkeypatch.setattr(marks.source_books, "read", read)
    return answer, data, body


def test_exact_printed_row_not_calculated_level_and_no_approval(sample):
    answer, data, body = sample
    before = deepcopy(answer)
    assert source_review.missing_basis(before)
    notes, proof = marks.change(answer, body)
    assert answer == before
    marks.put(answer, body, notes, proof)
    (entry,) = marks.entries(answer)
    assert entry["label"] == "La сумм, дБА"
    assert entry["row"] == "3" and entry["page"] == 1
    assert entry["value"] == "51" and data["tables"][0]["calculated"] != "51"
    assert entry["caption"] == _make["CAP"] and entry["file"] == FILE
    assert source_review.missing_basis(answer) == source_review.missing_basis(before)
    assert answer == dict(before, table_bookmarks=notes)
    remove = {k: v for k, v in body.items() if k not in ("page", "ticket")}
    remove["action"] = "remove_bookmarks"
    marks.put(answer, remove, *marks.change(answer, remove))
    assert answer == before


@pytest.mark.parametrize(
    "change",
    [
        {"number": "7.13"},
        {"total_page": 2},
        {"total_page": True},
        {"total_page": None},
        {"issues": ["Скрытый текст"]},
        {"status": "uncertain"},
        {"total": "5 или 6"},
        {"total_ordinal": "4"},
        {"total_label": "Итог из другого столбца"},
        {"caption": None},
    ],
)
def test_bad_row_cannot_be_saved(sample, change):
    answer, data, _ = sample
    t = dict(data["tables"][0], **change)
    assert not marks.options(answer, ADDR, FILE, SHA, [t], 1)


@pytest.mark.parametrize(
    "change",
    [
        {"ticket": "c" * 64},
        {"keys": []},
        {"keys": ["1" * 64]},
        {"keys": ["1" * 64] * 2},
        {"keys": [False]},
        {"page": True},
        {"page": 2},
        {"file": "Копия.pdf"},
        {"value": "3"},
        {"note": "Свой текст"},
        {"raw": "любой файл"},
        {"confirmed": True},
    ],
)
def test_client_cannot_replace_row_or_source(sample, change):
    answer, _, body = sample
    before = deepcopy(answer)
    with pytest.raises(ValueError):
        marks.change(answer, dict(body, **change))
    assert answer == before


@pytest.mark.parametrize("status", ["edited", "accepted", "rejected"])
def test_decisions_are_not_changed(sample, status):
    answer, _, body = sample
    with pytest.raises(ValueError):
        marks.change(dict(answer, status=status), body)


@pytest.mark.parametrize(
    "change",
    [
        {"file": "Чужой.pdf"},
        {"sha256": "f" * 64},
        {"noise_request": ""},
        {"noise_ticket": ""},
        {"table_bookmarks": []},
        {"missing": True},
    ],
)
def test_altered_report_is_rejected(sample, change):
    answer, data, body = sample
    data.update(change)
    with pytest.raises(ValueError):
        marks.change(answer, body)


@pytest.mark.parametrize("books", [[], [dict(BOOK, copy=True)], [BOOK, BOOK], [dict(BOOK, target=False)]])
def test_require_one_current_target(sample, monkeypatch, books):
    answer, _, body = sample
    monkeypatch.setattr(marks.source_books, "_snapshot", lambda *_: (books,))
    with pytest.raises(ValueError):
        marks.change(answer, body)


def test_changes_during_save_and_after_reload(sample, monkeypatch):
    answer, _, body = sample
    notes, proof = marks.change(answer, body)
    monkeypatch.setattr(marks.source_lookup, "selection_stamp", lambda *_: (3, 4))
    with pytest.raises(ValueError):
        marks.put(answer, body, notes, proof)
    assert not marks.entries(answer)
    saved = dict(answer, table_bookmarks=notes)
    assert not marks.entries(dict(saved, number="9"))
    assert not marks.entries(dict(saved, remark="Изменённый текст"))
    assert not marks.entries(dict(saved, table_bookmarks=[dict(notes[0], page=4)]))


def _repair(body):
    return dict(
        action="clean_bookmarks", project=body["project"], number=body["number"], revision=body["revision"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"page": True},
        {"page": 0},
        {"page": 2},
        {"pages": 0},
        {"end": 0},
        {"start": 2},
        {"row": None},
        {"file": ""},
        {"volume": "1 or 2"},
        {"number": []},
        {"caption": False},
        {"label": "Итого, руб."},
        {"value": "Уточнить"},
        {"sha256": None},
        {"point": None},
        {"leaf": ""},
    ],
)
def test_damage_does_not_hide_valid_note_or_change_manual_input(sample, bad):
    answer, data, body = sample
    answer.update(answer="Моя правка", user_answer="Моя правка")
    before = deepcopy(answer)
    note = data["table_bookmarks"][0]
    other = dict(note, **bad)
    other.pop("key")
    other["key"] = marks._key(other, answer)
    answer["table_bookmarks"] = [note, other]
    assert marks.entries(answer) == [note]
    repair = _repair(body)
    marks.put(answer, repair, *marks.change(answer, repair))
    assert answer == dict(before, table_bookmarks=[note])
    with pytest.raises(ValueError):
        marks.change(answer, repair)


def test_ambiguous_duplicates_removed_only_after_confirmation(sample):
    answer, data, body = sample
    before = deepcopy(answer)
    note = data["table_bookmarks"][0]
    answer["table_bookmarks"] = [note, note]
    assert marks.entries(answer) == []
    with pytest.raises(ValueError):
        marks.change(answer, body)
    repair = _repair(body)
    with pytest.raises(ValueError):
        marks.change(dict(answer, status="accepted"), repair)
    with pytest.raises(ValueError):
        marks.change(answer, dict(repair, keys=[]))
    assert answer["table_bookmarks"] == [note, note]
    marks.put(answer, repair, *marks.change(answer, repair))
    assert answer == before


@pytest.mark.parametrize("changed", [False, True])
def test_repeat_read_and_write_under_same_project_lock(sample, monkeypatch, changed):
    from app.gui import server
    from pmoos.index import indexer
    from pmoos.pipeline import block1_answers as answers
    from contextlib import contextmanager

    answer, data, body = sample
    events = []
    saved = []

    @contextmanager
    def lock(project):
        assert project == body["project"]
        events.append("lock")
        try:
            yield
        finally:
            events.append("release")

    def read(request):
        events.append("check")
        if changed and "lock" in events:
            raise server._CardChanged("Сохранена другая редакция")
        return {"answers": [answer]}, answer

    def write(project, payload):
        assert project == body["project"]
        events.append("save")
        saved.append(deepcopy(payload))

    monkeypatch.setattr(answers, "answer_write_lock", lock)
    monkeypatch.setattr(answers, "_save", write)
    monkeypatch.setattr(server, "_citation_card", read)
    monkeypatch.setattr(answers, "answers_running", lambda project: False)
    monkeypatch.setattr(indexer, "is_running", lambda project: False)
    if changed:
        with pytest.raises(server._CardChanged):
            server.api_source_review({}, body)
        assert not saved and "table_bookmarks" not in answer
        assert events == ["check", "lock", "check", "release"]
    else:
        response = server.api_source_review({}, body)
        assert events == ["check", "lock", "check", "save", "release"]
        assert (
            response["table_bookmarks"]
            == saved[0]["answers"][0]["table_bookmarks"]
            == data["table_bookmarks"]
        )


@pytest.mark.parametrize("count", [7, 8, 12, 45])
def test_excess_damaged_records_do_not_discard_real_bookmarks(sample, count):
    answer, data, body = sample
    note = data["table_bookmarks"][0]
    other = dict(note, number="7.13")
    other.pop("key")
    other["key"] = marks._key(other, answer)
    bad = dict(note, page=note["page"] + 1)
    before = deepcopy(answer)
    answer["table_bookmarks"] = [note, *([bad] * count), other]
    assert marks.entries(answer) == [note, other]
    repair = _repair(body)
    marks.put(answer, repair, *marks.change(answer, repair))
    assert answer == dict(before, table_bookmarks=[note, other])


def test_repeated_record_does_not_remove_other_numbers(sample):
    answer, data, body = sample
    note = data["table_bookmarks"][0]
    other = dict(note, number="7.13")
    other.pop("key")
    other["key"] = marks._key(other, answer)
    answer["table_bookmarks"] = [note, note, other]
    assert marks.entries(answer) == [other]
    repair = _repair(body)
    marks.put(answer, repair, *marks.change(answer, repair))
    assert answer["table_bookmarks"] == [other]
