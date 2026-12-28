"""Найденное и выбранное. Ручная сверка прежней правки и безопасный перенос."""
import json
from pathlib import Path
import runpy

import pytest
from docx import Document

from app.gui import server
from pmoos import memory
from pmoos.output import docx_writer, source_review, training_export
from pmoos.pipeline import block1_answers as block

fixtures = runpy.run_path(str(Path(__file__).with_name("test_v0147_citations.py")))
paths, P, save, row, screen, decide = (fixtures[name] for name in
                                     ("paths", "P", "save", "row", "screen", "decide"))
BEFORE = "Временные проезды для строительного транспорта на площадке не предусмотрены."
AFTER = "Временные проезды для строительного транспорта на площадке предусмотрены."


def empty(**kw):
    return row(remark="Уточнить, предусмотрены ли временные проезды для строительного транспорта на площадке.",
               edit_was=BEFORE, edit_shall=AFTER, was_verified=True, target_volumes=["6.2"],
               edit_location="Том 6.2, п. 3.5.2", sources=[], **kw)


def book(paths):
    doc = Document()
    for t in ("Том 6.2", "3.5.2. Организация движения", BEFORE, "3.6. Охрана труда"):
        doc.add_paragraph(t)
    folder = paths["root"] / "corr_sources"
    folder.mkdir(exist_ok=True)
    file = folder / "Том 6.2 ООС.docx"
    doc.save(file)
    return file


@pytest.mark.parametrize("kind", ["found", "both", "none", "low", "selection", "manual", "ai", "section", "indexed"])
def test_empty_choice_is_not_consent(paths, kind):
    a = empty()
    if kind == "found":
        a.pop("sources")
        a.update(retrieved_sources=row()["sources"])
    if kind == "both":
        a.update(retrieved_sources=row()["sources"], sources_unverified=False)
    if kind == "none":
        a.update(retrieved_sources=[])
    if kind == "selection":
        a.update(source_selection_issues=[])
    if kind in ("ai", "section", "low"):
        a.pop("sources")
        a.update({"ai": dict(ai_text={"answer": AFTER}),
                  "section": dict(category="Правка по источникам"),
                  "low": dict(low_support=True)}[kind])
    if kind == "manual":
        a.update(manual_start=True, status="draft", user_answer=AFTER)
    save(paths["answers"], dict(answers=[a]))
    original = paths["answers"].read_bytes()
    response = screen()
    card, = response["answers"]
    assert card["basis_missing"] and card["sources"] == []
    assert len(card["found_sources"]) == int(kind in ("both", "found"))
    assert response["citations"]["total"] == response["citations"]["matched"] == 0
    with pytest.raises(ValueError):
        decide(revision=card["revision"])
    with pytest.raises(ValueError):
        decide()
    with pytest.raises(ValueError):
        block.set_decision(P, "27", status="accepted")
    with pytest.raises(ValueError):
        block.accept_placement(P, "27", "6.2", BEFORE, "replace", "")
    assert paths["answers"].read_bytes() == original
    a["status"] = "accepted"
    save(paths["answers"], dict(answers=[a]))
    with pytest.raises(ValueError):
        server.set_force_apply(P, "27", "*", True, recheck=False)
    assert memory.record_accepted(P) == 0 and not memory.kb_size()
    assert not training_export.build_triples(P, accepted_only=False)
    assert decide(status="rejected")["count"] == 1


@pytest.mark.parametrize("force", [False, True])
def test_old_consent_cannot_reverse_a_statement_in_the_volume(paths, force):
    file = book(paths)
    original = file.read_bytes()
    a = empty(status="accepted", force_apply={"*": force}, retrieved_sources=row()["sources"])
    save(paths["answers"], dict(answers=[a]))
    original_answer = paths["answers"].read_bytes()
    outputs, failed = docx_writer.write_corrected_volumes(P, [file])
    report = server.api_corr_report(dict(project=P), {})
    assert not failed and report["stats"]["manual"] == 1
    assert report["stats"]["replace"] == report["stats"]["insert"] == 0
    output = Path(report["volumes"][0]["output_path"])
    assert output != file
    paragraphs = [p.text for p in Document(output).paragraphs]
    assert BEFORE in paragraphs and AFTER not in paragraphs
    assert file.read_bytes() == original and paths["answers"].read_bytes() == original_answer


def test_manual_reopen_keeps_text_and_returns_only_unconfirmed_number(paths):
    current = empty(status="edited", retrieved_sources=row()["sources"], user_answer="Ручная проверка.",
                    force_apply={"*": True})
    other = row(28, status="accepted")
    save(paths["answers"], dict(answers=[current, other]))
    a, b = screen(False)["answers"]
    assert a["basis_missing"] and not b.get("basis_missing")
    assert decide(status="proposed", reopen_sources=True, revisions={"27": a["revision"]})["count"] == 1
    draft, untouched = json.loads(paths["answers"].read_bytes())["answers"]
    assert draft["status"] == "draft" and draft["user_answer"] == current["user_answer"]
    assert not draft.get("force_apply") and draft["reopen_history"][0]["issues"]
    assert draft["retrieved_sources"] == current["retrieved_sources"] and untouched == other


def test_mixed_bulk_and_search_do_not_mark_used_until_choice(paths):
    a = row(27, sources=[], retrieved_sources=row()["sources"])
    save(paths["answers"], dict(answers=[a, row(28)]))
    left, right = screen()["answers"]
    assert left["basis_missing"] and not left["found_sources"][0]["used"]
    result = decide(bulk=True, numbers=["27", "28"], revisions={"27": left["revision"], "28": right["revision"]})
    assert result["count"] == 1 and result["kept"] == ["27"]
    assert block.load_answers(P)["answers"][0] == a
    query = dict(project=P, number="27", ordinal=0, revision=screen()["answers"][0]["revision"])
    view = server.api_source_review({}, dict(query, action="inspect_found"))
    key, = [v["key"] for v in view["options"] if v["key"]]
    action = dict(query, action="add_found", stamp=view["stamp"], choice=key, note="Сверено по месту.")
    server.api_source_review({}, action)
    with pytest.raises(ValueError):
        server.api_source_review({}, action)
    selected, neighbor = screen()["answers"]
    assert selected["status"] == "draft" and not selected.get("basis_missing")
    assert len(selected["sources"]) == 1 and selected["found_sources"][0]["used"]
    assert neighbor["status"] == "accepted"


def test_legacy_standalone_records_without_a_search_keep_their_own_review():
    assert not source_review.missing_basis({"remark": "Проверка.", "answer": "Индивидуальный ответ."})
    assert not source_review.missing_basis({"edit_was": BEFORE, "sources": []})
    assert source_review.missing_basis({"sources": [], "retrieved_sources": []})


@pytest.mark.parametrize("broken", [[{}], [None], [{"file": "Том.pdf", "loc": "стр. 126"}],
                                    {"file": "Том.pdf", "loc": "стр. 126"}])
def test_broken_reference_without_database_cannot_stand_in_for_choice(broken):
    a = empty(retrieved_sources=row()["sources"])
    a["sources"] = broken
    plan, _ = docx_writer.plan_corrections(Document(), [a], "6.2")
    assert source_review.missing_basis(a).startswith("Неполная ссылка.")
    assert plan[0]["mode"] == "manual" and "Неполная ссылка" in plan[0]["hint"]


def test_manual_text_with_lost_lists_in_indexed_project(paths):
    a = empty(status="accepted", user_answer=AFTER, ai_text={"answer": BEFORE}, expert_fields=["answer"])
    del a["sources"]
    save(paths["answers"], dict(answers=[a]))
    assert screen(False)["answers"][0]["basis_missing"]
    assert "27" in source_review.current_source_problems(P, [a])
    assert not memory.record_accepted(P)


@pytest.mark.parametrize("reverse", [False, True])
def test_unconfirmed_change_cannot_claim_approved_neighbours_paragraph(paths, reverse):
    file = book(paths)
    original = file.read_bytes()
    uncertain = empty(status="accepted", retrieved_sources=row()["sources"], force_apply={"*": True})
    approved = dict(uncertain, number="28", sources=row()["sources"], force_apply={},
                    edit_shall="На площадке предусмотрены временные проезды для строительного транспорта.")
    rows = [approved, uncertain] if reverse else [uncertain, approved]
    save(paths["answers"], dict(answers=rows))
    _, failed = docx_writer.write_corrected_volumes(P, [file])
    report = server.api_corr_report(dict(project=P), {})
    assert not failed and report["stats"]["manual"] == report["stats"]["replace"] == 1
    paragraphs = [p.text for p in Document(report["volumes"][0]["output_path"]).paragraphs]
    assert approved["edit_shall"] in paragraphs and BEFORE not in paragraphs and AFTER not in paragraphs
    assert file.read_bytes() == original


def test_prior_machine_text_still_needs_a_source_after_rewording(monkeypatch, tmp_path):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    directory = fixtures["project_paths"](P)
    a = empty(status="accepted", ai_text={"answer": BEFORE})
    del a["sources"]
    save(directory["answers"], dict(answers=[a]))
    assert screen(False)["answers"][0]["basis_missing"]
    result = block.edit_answer(P, "27", dict(answer="Организация проездов уточнена."))
    assert result["status"] == "draft"
    assert screen(False)["answers"][0]["basis_missing"]


def test_index_arrives_during_legacy_standalone_write(monkeypatch, tmp_path):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    directory = fixtures["project_paths"](P)
    directory["cache"] = directory["root"] / "bm25_corpus.pkl"
    file = book(directory)
    original = file.read_bytes()
    save(directory["answers"], dict(answers=[empty(status="accepted")]))
    prepare = docx_writer._prepare_volumes

    def change(*args, **kw):
        result = prepare(*args, **kw)
        assert result[2]["stats"]["replace"] == 1
        fixtures["book"](directory)
        return result

    monkeypatch.setattr(docx_writer, "_prepare_volumes", change)
    with pytest.raises(RuntimeError, match="Источник не выбран"):
        docx_writer.write_corrected_volumes(P, [file])
    assert file.read_bytes() == original and not list(directory["out"].glob("*.docx"))
