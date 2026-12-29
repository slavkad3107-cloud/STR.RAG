"""Назначение томов через API. Отдельная копия маленького учебного индекса для каждого случая."""
from pathlib import Path
import json
import runpy

import pytest

from app.gui import server
from pmoos.pipeline import block1_answers as block, destination_review as dest, reask

case = runpy.run_path(str(Path(__file__).with_name("test_v067_issue_sources.py")))["case"]


def read(c):
    return block.load_answers(c.project)["answers"][0]


def request(c):
    a = server.api_answers(dict(project=c.project), None)["answers"][0]
    return dict(project=c.project, number="7", revision=a["revision"])


def apply(c, **changes):
    return server.api_destination({}, {**c.body, **changes})


def registry(c):
    groups = {name: dict(versions=[dict(file=name, is_current=True)]) for name in c.index["files"]}
    (c.root/"versions.json").write_text(json.dumps(dict(groups=groups)), "utf-8")


@pytest.fixture
def books(case, monkeypatch):
    c = case
    for v in ("6.2", "6.3", "5.1.3"):
        c.index["files"][f"Том {v}.pdf"] = dict(c.info, section="POS" if v == "5.1.3" else "OOS")
    c.save()
    registry(c)
    c.a = dict(number="7", answer="Уточнено", remark="Указать перечень мер", status="accepted",
               edit_was="Прежний текст", edit_shall="Перечень мер уточнён.", edit_location="Том 6.1, п. 2",
               target_volumes=["6.1"], was_verified=True, placements={"6.1": {"was": "Прежний текст"}},
               force_apply={"*": True}, confirmed_requisites=["номер"], sources=[],
               expert_fields=["answer", "volume_edits.6.1.edit_shall"],
               volume_edits={"6.1": {"edit_shall": "Текст только для 6.1"}})
    c.path = block._save(c.project, dict(target="OOS", answers=[c.a, c.answers[1]]))
    c.before = c.path.read_bytes()
    c.q = request(c)
    c.view = server.api_destination({}, dict(c.q, action="inspect"))
    c.body = dict(c.q, action="apply", stamp=c.view["stamp"], targets=["6.3"],
                  review=["6.1", "6.3"], note="  По титульному листу III комплекса  ")
    monkeypatch.setattr(server, "_placement_previews", {})
    return c


def test_separate_check_and_write_preserve_decision_and_history(books):
    c = books
    assert [r["volume"] for r in c.view["items"]] == ["6.1", "6.2", "6.3"]
    assert c.path.read_bytes() == c.before
    assert apply(c)["status"] == "draft"
    a = read(c)
    assert a["review_volumes"] == ["6.1", "6.3"] and a["target_volumes"] == ["6.3"]
    assert a["source_target_files"] == ["Том 6.3.pdf"] and a["oos_volume"] == "Том 6.3.pdf"
    assert not a["volume_edits"] and a["expert_fields"] == ["answer"] and not a["was_verified"]
    assert not set(a) & {"confirmed_requisites", "force_apply", "placements"}
    assert a["flags_stale"] and a["edit_shall"] == c.a["edit_shall"]
    event, = a["destination_history"]
    assert event["before"]["volume_edits"] == c.a["volume_edits"]
    assert event["before"]["force_apply"] == {"*": True} and event["previous"] == ["6.1"]
    assert dest.summary(a)[0]["note"] == c.body["note"].strip()
    assert dest.problem(a) and not dest.problem(dict(a, edit_location="Том 6.3, раздел 7"))
    assert block.load_answers(c.project)["answers"][1] == c.answers[1]
    with pytest.raises(ValueError):
        apply(c)  # вторая вкладка со старой редакцией
    q = request(c)
    view = server.api_destination({}, dict(q, action="inspect"))
    apply(c, **q, stamp=view["stamp"], targets=["6.1", "6.3"])
    a = read(c)
    assert len(a["destination_history"]) == 2 and a["destination_history"][-1]["previous"] == ["6.3"]
    assert set(a["volume_edits"]) == {"6.1", "6.3"} and dest.problem(a)
    new = reask._draft(dict(before=a, candidate=dict(c.a, target_volumes=["6.2"])), False)
    assert new["target_volumes"] == a["target_volumes"]
    assert new["destination_history"] == a["destination_history"] and dest.problem(new)


@pytest.mark.parametrize("changes", [
    dict(action="clear"), dict(revision=""), dict(stamp="old"), dict(note=" "), dict(note="я"*2001),
    dict(targets=[]), dict(targets="6.3"), dict(targets=["6.3"]*2), dict(targets=[None]),
    dict(review=[]), dict(review=["6.1"]), dict(review=["5.1.3", "6.3"]), dict(targets=["6.2"]),
    dict(targets=["5.1.3"], review=["5.1.3"]), dict(review=["6.3"]*2),
])
def test_bad_request_does_not_change_any_answers(books, changes):
    with pytest.raises(ValueError):
        apply(books, **changes)
    assert books.path.read_bytes() == books.before


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("change", ["sha", "duplicate", "unfinished", "missing", "section", "uploads", "orig"])
def test_verify_every_reviewed_document(books, change, when):
    c = books
    if when == "after":
        apply(c)
    old = c.path.read_bytes()
    files = c.index["files"]
    if change == "sha":
        c.info["raw_sha"] = "0"*64
    elif change == "duplicate":
        files["Том 6.1.docx"] = dict(c.info)
    elif change == "unfinished":
        c.info["chunks"] = 0
    elif change == "missing":
        del files[c.file]
    elif change == "section":
        c.info["section"] = "POS"
    else:
        folder = c.root / ("tmp_uploads" if change == "uploads" else "corr_sources/_orig")
        folder.mkdir(parents=True, exist_ok=True)
        (folder/c.file).write_bytes(b"other edition")
    c.save()
    registry(c)
    with pytest.raises(ValueError):
        apply(c) if when == "before" else dest.require_current(c.project, read(c))
    assert c.path.read_bytes() == old
    if change in ("duplicate", "unfinished"):
        view = dest.inspect(c.project, read(c), "OOS", c.q["revision"])
        assert not view["items"][0]["eligible"] and view["items"][0]["reason"]
        if when == "before":
            with pytest.raises(ValueError):
                apply(c, stamp=view["stamp"])


@pytest.mark.parametrize("delta", [dict(volume="6.3"), dict(text="Другой абзац"), dict(heading="10"),
                                    dict(mode="insert"), dict(revision="old"), dict(revision=None),
                                    "blocked", "replaced", "valid"])
def test_placement_bound_to_actual_preview(books, delta):
    c = books
    directory = server._corr_dir(c.project)
    # Для положительного сценария помимо места нужна действительная цитата.
    # При неверных параметрах запрос должен отклоняться и с такой цитатой.
    data = block.load_answers(c.project)
    data["answers"][0]["sources"] = [c.source]
    # Цитата из того же тома подтверждает исходное положение. Новое число
    # в правке теперь требует независимого основания (отдельный тест отказа).
    data["answers"][0]["volume_edits"]["6.1"]["edit_shall"] = "Уточнён перечень мероприятий."
    block._save(c.project, data)
    c.before = c.path.read_bytes()
    (directory/"Том 6.1.docx").write_bytes(b"edition 1")
    c.q = request(c)
    candidate = dict(mode="replace", text="Точный текст найденного в томе абзаца.")
    change = dict(number=7, volume_token="6.1", candidate=candidate, candidate_blocked=delta == "blocked")
    req = dict(c.q, volume="6.1", **candidate)
    with pytest.raises(ValueError):
        server.api_corr_accept({}, req)
    req["preview_id"] = server._remember_placements(
        c.project, server._corr_revision(directory), {"7": c.q["revision"]}, [dict(changes=[change])])
    if delta == "replaced":
        (directory/"Том 6.1.docx").write_bytes(b"new")
    if delta == "valid":
        assert server.api_corr_accept({}, req)["ok"]
        assert read(c)["placements"]["6.1"]["was"] == candidate["text"]
    else:
        with pytest.raises(ValueError):
            server.api_corr_accept({}, {**req, **(delta if isinstance(delta, dict) else {})})
        assert c.path.read_bytes() == c.before


@pytest.mark.parametrize("folder", ["tmp_uploads", "corr_sources/_orig"])
def test_issue_rechecks_review_only_book_without_citation(books, folder):
    from pmoos.output import issue_package
    from pmoos.paths import project_paths
    c = books
    f = c.root / folder / c.file
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(c.raw)
    apply(c)
    data = block.load_answers(c.project)
    data["answers"][0]["status"] = "accepted"
    block._save(c.project, data)
    assert not read(c)["sources"] and read(c)["target_volumes"] == ["6.3"]
    paths = project_paths(c.project)
    before = issue_package._inputs(c.project, paths)
    f.write_bytes(b"X"*len(c.raw))
    with pytest.raises(ValueError, match="№7"):
        issue_package._inputs(c.project, paths)
    view = issue_package.process(c.project, dict(action="inspect"))
    assert view["blocked"] and "№7" in view["warnings"][0]
    f.write_bytes(c.raw)
    assert issue_package._inputs(c.project, paths) == before
    f.unlink()
    assert issue_package._inputs(c.project, paths) != before


@pytest.mark.parametrize("file", ["Том 6.1, том 6.2.pdf", "ПОС Том 6.1.pdf"])
def test_ambiguous_or_foreign_filename_in_index(books, file):
    c = books
    c.index["files"][file] = c.index["files"].pop(c.file)
    c.save()
    registry(c)
    view = dest.inspect(c.project, read(c), "OOS", c.q["revision"])
    assert not view["items"][0]["eligible"] and view["items"][0]["reason"]
    with pytest.raises(ValueError):
        apply(c, stamp=view["stamp"])


@pytest.mark.parametrize("text", ["", "  ", "см. поле edit_shall"])
def test_empty_individual_text_must_not_hide_foreign_general_address(books, text):
    apply(books)
    a = read(books)
    a["volume_edits"] = {"6.3": dict(edit_location="Том 6.3, п. 2", edit_shall=text)}
    assert dest.problem(a)
    a["volume_edits"]["6.3"]["edit_shall"] = "Исправленный текст"
    assert not dest.problem(a)


@pytest.mark.parametrize("address", ["ИЭИ, раздел 10.2", "ПОС, п. 7", "Том 6.3 не править", "Том 6.2"])
def test_multiple_explicitly_foreign_address(books, address):
    apply(books, targets=["6.1", "6.3"])
    a = read(books)
    for v in a["target_volumes"]:
        a["volume_edits"][v].update(edit_shall="Правка "+v, edit_location="п. 7.3")
    assert not dest.problem(a)
    a["volume_edits"]["6.3"]["edit_location"] = address
    assert dest.problem(a)


@pytest.mark.parametrize("name,sha", [("Папка/Том 6.3.pdf", None), ("Старое имя.pdf", "same")])
def test_previously_automatic_citation_is_not_independent(books, name, sha):
    from pmoos.pipeline.source_context import current_issues, refresh
    from pmoos.pipeline.source_scope import targets
    apply(books)
    a = read(books)
    phrase = "Протяжённость дороги составляет 5,92 км."
    source = dict(file=name, snippet=phrase, loc="стр. 1")
    if sha:
        source["raw_sha"] = books.sha
    a.update(sources=[source], source_selection_issues=[], answer=phrase, edit_shall=phrase)
    assert name in targets(a, [name])
    refresh(a)
    assert a["sources_unverified"] and current_issues(a)
    source.update(file="Письмо.pdf", raw_sha="1"*64)
    refresh(a)
    assert not current_issues(a)


def test_renamed_identical_file_rejected_even_without_sha_in_auto_citation(books):
    from pmoos.output.issue_sources import inspect_sources
    c = books
    apply(c)
    a = read(c)
    a["sources"] = [c.source]
    # Учебный индекс 6.1 имеет те же байты, что и адресат 6.3.
    checked, = inspect_sources(c.project, [a], c.index, set())["7"]
    assert not checked["verified"] and "исправляемый том" in checked["reason"]


def test_same_volume_number_cannot_validate_placement(books):
    """Изначальный пример 0.86 с точной цитатой 12,5 м из исправляемой книги."""
    c = books
    data = block.load_answers(c.project)
    data["answers"][0]["sources"] = [c.source]
    data["answers"][0]["volume_edits"]["6.1"]["edit_shall"] = c.source["snippet"]
    block._save(c.project, data)
    directory = server._corr_dir(c.project)
    (directory/"Том 6.1.docx").write_bytes(b"edition 1")
    q = request(c)
    candidate = dict(mode="replace", text="Точный текст найденного в томе абзаца.")
    change = dict(number=7, volume_token="6.1", candidate=candidate, candidate_blocked=False)
    preview = server._remember_placements(c.project, server._corr_revision(directory),
                                         {"7": q["revision"]}, [dict(changes=[change])])
    before = c.path.read_bytes()
    with pytest.raises(ValueError, match="исправляемом томе"):
        server.api_corr_accept({}, dict(q, volume="6.1", preview_id=preview, **candidate))
    assert c.path.read_bytes() == before
