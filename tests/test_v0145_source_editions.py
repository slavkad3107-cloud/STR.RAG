"""Выбор редакции при повреждении, удалении дубля и возврате копии объекта."""
import json
from types import SimpleNamespace
import zipfile

import pytest

from app.gui import server
from pmoos.output import issue_sources, source_review, training_export
from pmoos.output.common import checked_answers
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as answers, section_gen, volume_tables
from pmoos.projects import register_project, import_project
from pmoos.retrieval.hybrid import HybridRetriever
from pmoos.versioning import selection, versions


P = "Макет дорожного объекта"
A, B = "Книга А.pdf", "Книга Б.pdf"
TEXT = "Протяжённость рассматриваемого участка реконструкции автомобильной дороги составляет 5,92 км."
ROW = dict(number="27", status="proposed", remark="Уточнить протяжённость участка.", answer=TEXT,
           sources=[dict(file=A, loc="стр. 94", snippet=TEXT)], edit_was="", edit_shall="", edit_location="")
INFO = dict(status="done", chunks=1, doc_sha="a"*64, raw_sha="b"*64)


def registry(active=A, names=(A, B)):
    return {"project": P, "groups": {"g": {"current_file": active,
            "versions": [{"file": name, "is_current": name == active} for name in names]}}}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8-sig")


def index(pp, names=(A, B)):
    # С 0.147 согласование требует и самих текстов по указанным страницам.
    from pmoos.ingest.chunking import deterministic_id
    from pmoos.retrieval.hybrid import _Corpus
    corpus = _Corpus(tokens=[])
    files = {}
    for name in names:
        pages = [(1, TEXT), (94, TEXT)] if name.endswith(A) else [(2, TEXT.replace("5,92", "6,01"))]
        files[name] = dict(INFO, chunks=len(pages))
        for i, (page, text) in enumerate(pages):
            loc = f"стр. {page}"
            corpus.ids.append(deterministic_id(name, loc, str(i), text))
            corpus.texts.append(text)
            corpus.payloads.append(dict(file=name, project=P, loc=loc, page_number=page,
                                        doc_sha=INFO["doc_sha"], chunk_index=i))
            corpus.tokens.append(text.split())
    HybridRetriever._write_corpus(pp["root"] / "bm25_corpus.pkl", corpus)
    save(pp["index_state"], dict(status="done", files=files))


def store(*rows):
    answers._save(P, dict(project=P, answers=list(rows)))


def card():
    return server.api_answers(dict(project=P), {})["answers"][0]


@pytest.fixture
def pp(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project(P)
    paths = project_paths(P)
    save(paths["versions"], registry())
    index(paths)
    store(ROW)
    return paths


def broken(kind):
    data = registry()
    group = data["groups"]["g"]
    old, new = group["versions"]
    if kind == "owner":
        data["project"] = "Другой объект"
    elif kind == "empty":
        data["groups"] = {}
    elif kind == "partial":
        data = registry(A, (A,))
    elif kind == "two":
        new["is_current"] = True
    elif kind == "none":
        group.pop("current_file")
        old["is_current"] = False
    elif kind == "flag":
        old["is_current"] = 1
    elif kind == "file":
        new["file"] = A.lower()
    elif kind == "pointer":
        group["current_file"] = B
    elif kind == "folder":
        new["file"] = "..\\Файл"
    elif kind == "hash":
        old["raw_sha"] = "c"*64
    elif kind == "group":
        group["versions"] = []
    elif kind == "repeat":
        return '{"groups": {}, ' + json.dumps(data)[1:]
    elif kind == "bytes":
        return "{"
    elif kind == "absent":
        return None
    return json.dumps(data)


@pytest.mark.parametrize("kind", "owner empty partial two none flag file pointer folder hash group repeat bytes absent".split())
def test_unreadable_selection_does_not_authorize_an_ordinary_answer(pp, kind):
    good = card()
    assert not good.get("edition_blocked")
    raw = broken(kind)
    if raw is None:
        pp["versions"].unlink()
    else:
        pp["versions"].write_text(raw, encoding="utf8")
    before = pp["answers"].read_bytes()
    item = card()
    assert item["edition_blocked"] and item["review_flags"] and item["revision"] != good["revision"]
    assert item["answer"] == good["answer"]
    body = dict(project=P, numbers=["27"], revision=item["revision"], status="accepted")
    with pytest.raises(ValueError):
        server.api_decide({}, dict(body, confirm_flags=True))
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")
    with pytest.raises(ValueError):
        server.api_decide({}, dict(body, revision=good["revision"]))
    assert server.api_decide({}, dict(body, bulk=True))["kept"] == ["27"]
    with pytest.raises(ValueError):
        checked_answers(P, dict(answers=[dict(ROW, status="accepted")]))
    with pytest.raises(ValueError):
        section_gen._base_files(P)
    with pytest.raises(ValueError):
        HybridRetriever.__new__(HybridRetriever)._inactive(P)
    with pytest.raises(ValueError):
        volume_tables.volume_chunks(P, [A, B])
    proof = issue_sources.inspect_sources(P, [ROW], json.loads(pp["index_state"].read_bytes()), set())["27"][0]
    assert not proof["verified"] and proof["reason"] in item["review_flags"]
    assert pp["answers"].read_bytes() == before
    assert (pp["versions"].read_text("utf8") if pp["versions"].exists() else None) == raw
    assert server.api_decide({}, dict(body, status="rejected"))["count"] == 1


@pytest.mark.parametrize("bad", ["removed", "folder", "nested", "hash", "text", "raw", "edition", "error", "zero"])
def test_removed_or_replaced_book(pp, bad):
    src = dict(ROW["sources"][0])
    info = dict(INFO, version="1")
    if bad == "removed":
        save(pp["versions"], registry(B, (B,)))
        index(pp, (B,))
    else:
        path = "Раздел/" + A if bad == "nested" else A
        if bad in ("folder", "nested"):
            src["file"] = "Иное/" + A
        if bad == "error":
            info["status"] = "error"
        if bad == "zero":
            info["chunks"] = 0
        if bad in ("hash", "text", "raw", "edition"):
            src[dict(hash="sha256", text="doc_sha", raw="raw_sha", edition="version")[bad]] = "d"*64
        save(pp["index_state"], dict(status="done", files={path: info, B: INFO}))
    store(dict(ROW, sources=[src]))
    assert card()["edition_blocked"]
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")


def test_preserve_old_disable_on_missing_registry(pp):
    index(pp, (A,))
    pp["versions"].unlink()
    store(dict(ROW, inactive_sources=[A]))
    assert card()["edition_blocked"]
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")
    save(pp["versions"], registry(A, (A,)))
    assert not card().get("edition_blocked")


@pytest.mark.parametrize("legacy", ["single", "no_flag", "no_owner", "no_pointer", "folder", "uppercase"])
def test_legacy_and_active_editions_still_work(pp, legacy):
    data = registry(A, (A,))
    if legacy == "no_flag":
        data["groups"]["g"]["versions"][0].pop("is_current")
    if legacy == "no_owner":
        data.pop("project")
    if legacy == "no_pointer":
        data["groups"]["g"].pop("current_file")
    if legacy == "uppercase":
        store(dict(ROW, sources=[dict(ROW["sources"][0], raw_sha="B"*64, doc_sha="A"*64)]))
        data["groups"]["g"]["versions"][0]["raw_sha"] = "B"*64
    save(pp["versions"], data)
    index(pp, ("Раздел/" + A if legacy == "folder" else A,))
    if legacy == "single":
        pp["versions"].unlink()
    assert not card().get("edition_blocked")
    assert not source_review.current_source_problems(P, [ROW])
    answers.set_decision(P, "27", status="accepted")
    assert card()["status"] == "accepted"


@pytest.mark.parametrize("damage", [False, True])
def test_draft_and_old_edit_cannot_reapprove(pp, damage):
    versions.set_current_version(P, "g", B)
    if damage:
        pp["versions"].write_text("{", encoding="utf8")
    assert card()["edition_blocked"]
    before = pp["answers"].read_bytes()
    with pytest.raises(ValueError):
        answers.accept_placement(P, "27", "6.2", "Текст исходного абзаца проекта.")
    with pytest.raises(ValueError):
        answers.edit_answer(P, "27", {"answer": TEXT+" См. проект."}, force_changes={"*": True})
    assert pp["answers"].read_bytes() == before
    answers.edit_answer(P, "27", {"answer": TEXT+" См. проект."})
    assert card()["status"] == "draft" and "См. проект." in card()["answer"]
    save(pp["versions"], registry())
    assert not card().get("edition_blocked")
    assert card()["status"] == "draft"


@pytest.mark.parametrize("accepted_only", [True, False])
def test_example_neither_positive_nor_negative(pp, accepted_only):
    old = dict(ROW, status="accepted")
    revised = TEXT.replace("5,92", "6,01")
    new = dict(old, number="28", answer=revised, sources=[dict(file=B, loc="стр. 2", snippet=revised)])
    store(old, new)
    for book, number in ((A, "27"), (B, "28"), (A, "27")):
        versions.set_current_version(P, "g", book)
        triples = training_export.build_triples(P, accepted_only=accepted_only)
        assert [(x["remark_number"], x["negative"]) for x in triples] == [(number, "")]
    pp["versions"].write_text("{", encoding="utf8")
    assert training_export.build_triples(P, accepted_only=accepted_only) == []


def test_nested_case_and_slashes_in_tables_and_search(pp):
    one, two = "Отдел/" + A.lower(), "Раздел/" + B
    index(pp, (one, two))
    versions.set_current_version(P, "g", B)
    extra = one.upper().replace("/", "\\")
    corpus = SimpleNamespace(texts=["1", "2", "3"], payloads=[dict(file=n) for n in (one, two, extra)])
    assert [r["text"] for r in volume_tables.volume_chunks(P, [one, two, extra], corpus=corpus)] == ["2"]
    assert section_gen._base_files(P) == {two}
    assert one in HybridRetriever.__new__(HybridRetriever)._inactive(P)
    assert card()["edition_blocked"]


@pytest.mark.parametrize("owner", [P, "Иной объект"])
@pytest.mark.parametrize("rename", [None, "Новое имя"])
def test_import_only_relabels_the_confirmed_owner(pp, tmp_path, owner, rename):
    archive = tmp_path / "перенос.zip"
    data = dict(registry(B), project=owner)
    with zipfile.ZipFile(archive, "w") as out:
        for name in ("_project.json", "inventory.json"):
            out.writestr(name, json.dumps({"project": P}))
        out.writestr("versions.json", json.dumps(data))
        out.write(pp["index_state"], "index_state.json")
    before = archive.read_bytes()
    copy = import_project(archive, name=rename)
    assert copy != P and archive.read_bytes() == before
    assert selection.read(P).disabled == {B}
    if owner == P:
        assert selection.read(copy, check_index=True).disabled == {A}
    else:
        with pytest.raises(selection.EditionError):
            selection.read(copy, check_index=True)


@pytest.mark.parametrize("flag", [dict(verified=False), dict(inactive=True), dict(source_conflict=True),
                                  dict(status="deleted"), dict(error="сбой")])
def test_unusable_source_even_when_answer_has_no_figures(pp, flag):
    item = dict(ROW, answer="Ответ по исходным данным.", sources=[dict(ROW["sources"][0], **flag)])
    store(item)
    assert card()["edition_blocked"]
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")
    with pytest.raises(issue_sources._Unconfirmed, match="ошибка"):
        issue_sources._verify(item["sources"][0], {}, ({}, {}, "", False))


def test_disabled_singleton_with_name_keeps_unrelated_group_usable(pp):
    data = registry(A, (A,))
    data["groups"]["other"] = dict(current_file=B, versions=[dict(file=B, is_current=False)])
    save(pp["versions"], data)
    assert selection.read(P, check_index=True).disabled == {B}
    assert not card().get("edition_blocked")
    answers.set_decision(P, "27", status="accepted")
    store(dict(ROW, sources=[dict(ROW["sources"][0], file=B)]))
    assert card()["edition_blocked"]


@pytest.mark.parametrize("reason", ["missing_name", "running", "missing_book"])
def test_unfinished_check_cannot_approve(pp, reason):
    if reason == "running":
        save(pp["index_state"], dict(status="running", files={A: INFO, B: INFO}))
    elif reason == "missing_name":
        store(dict(ROW, sources=[dict(ROW["sources"][0], file="")]))
    else:
        pp["index_state"].unlink()
        save(pp["versions"], registry(B, (B,)))
    assert card()["edition_blocked"]
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")


def test_legacy_generation_only_with_distinct_numbered_volumes(pp):
    a, b = "ООС Том 6.1.pdf", "ООС Том 6.3.pdf"
    pp["versions"].unlink()
    save(pp["index_state"], {"files": {name: {"section": "OOS"} for name in [a, b]}})
    assert section_gen._base_files(P) == {a, b}
    with pytest.raises(selection.EditionError):
        selection.read(P, check_index=True)
    save(pp["index_state"], {"files": {name: {"section": "OOS"} for name in [a, "Копия ООС Том 6.1.pdf"]}})
    with pytest.raises(ValueError):
        section_gen._base_files(P)


@pytest.mark.parametrize("kind", ["restored", "no_marker", "busy", "incomplete"])
def test_rollback_allows_reading_but_not_new_approval(pp, kind):
    state = dict(status="error", rollback_generation="d"*32, files={A: INFO, B: INFO}, pid=0)
    if kind == "no_marker":
        state.pop("rollback_generation")
    if kind == "busy":
        state.update(status="running", pid=42)
    if kind == "incomplete":
        state["files"][A] = dict(INFO, status="error")
    save(pp["index_state"], state)
    retriever = HybridRetriever.__new__(HybridRetriever)
    if kind == "restored":
        assert retriever._inactive(P) == {B}
        assert section_gen._base_files(P) == {A}
    else:
        with pytest.raises(ValueError):
            retriever._inactive(P)
        with pytest.raises(ValueError):
            section_gen._base_files(P)
    assert card()["edition_blocked"]
    with pytest.raises(ValueError):
        answers.set_decision(P, "27", status="accepted")
