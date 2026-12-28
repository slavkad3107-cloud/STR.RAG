"""Полная цитата и точное место до принятия ответа, отбора примеров и переноса в том."""
import hashlib
import json
import os

import pytest

from app.gui import server
from pmoos import memory
from pmoos.ingest.chunking import deterministic_id
from pmoos.output import common, issue_sources, source_review, training_export
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block
from pmoos.retrieval.hybrid import HybridRetriever, _Corpus


P = "Контроль цитат"
F = "Проект организации строительства.pdf"
QUESTION = "Уточнить организацию проезда при реконструкции дороги."
CLAIM = "При реконструкции дороги предусмотрены временные проезды для строительного транспорта."
OTHER = "При реконструкции дороги сохраняются существующие проезды для строительного транспорта."
TEXT = CLAIM + " В ведомости указана протяжённость проезда 120,50 м."


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def book(paths, texts=(TEXT, OTHER), name=F, upload=None):
    c = _Corpus(tokens=[])
    sha = hashlib.sha256("\n".join(texts).encode()).hexdigest()
    for i, t in enumerate(texts):
        loc = f"стр. {126+i}"
        c.ids.append(deterministic_id(name, loc, str(i), t))
        c.texts.append(t)
        c.tokens.append(t.split())
        c.payloads.append(dict(file=name, project=P, loc=loc, page_number=126+i, doc_sha=sha,
                               section="POS", chunk_index=i))
    HybridRetriever._write_corpus(paths["cache"], c)
    info = dict(status="done", chunks=len(texts), doc_sha=sha, section="POS")
    if upload:
        p = paths["uploads"] / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(upload)
        info["raw_sha"] = hashlib.sha256(upload).hexdigest()
    save(paths["index_state"], dict(status="done", files={name: info}))
    return c


def row(n=27, snippet=CLAIM, status="proposed", **kw):
    src = dict(file=F, loc="стр. 126", section="POS", snippet=snippet)
    return dict(dict(number=str(n), remark=QUESTION, answer=CLAIM, sources=[src],
                     status=status, unsupported_entities_shall=[]), **kw)


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    pp = project_paths(P)
    pp["cache"] = pp["root"] / "bm25_corpus.pkl"
    book(pp)
    return pp


def screen(scan=True):
    return server.api_answers(dict(project=P, citations="1" if scan else "0"), {})


def decide(n=27, **kw):
    return server.api_decide({}, dict(dict(project=P, numbers=[str(n)], status="accepted",
                                           confirm_flags=True), **kw))


def invalid(path, defect):
    a = row()
    src = a["sources"][0]
    if defect == "other_place":
        src.update(loc="стр. 127")
    elif defect == "other_book":
        book(path, (OTHER, OTHER))
    elif defect == "number":
        book(path, (TEXT.replace("120,50", "102,50"), OTHER))
        src.update(snippet=TEXT)
    elif defect == "clip":
        src.update(snippet=TEXT[:-5])
    elif defect == "wrong_chunk":
        src.update(chunk_index=1)
    elif defect == "different_id":
        src.update(chunk_id="0"*32)
    elif defect == "wrong_page":
        src.update(page_number=127)
    elif defect == "no_cache":
        path["cache"].rename(path["root"] / "снятый")
    elif defect == "broken_cache":
        path["cache"].write_bytes(b"partial")
    elif defect == "hidden_gap":
        src.update(snippet=CLAIM[:40]+"…"+CLAIM[-18:])
    elif defect == "moved_part":
        book(path, (TEXT[:45], TEXT[45:]))
    elif defect == "two_sources":
        a["sources"].append(dict(src, loc="стр. 127"))
    elif defect == "reviewed_first":
        a["source_history"] = [dict(position=0, previous=dict(src, loc="стр. 128"), replacement=src)]
        a["sources"].append(dict(src, loc="стр. 127"))
    elif defect == "explicit_path":
        book(path, name="Раздел/"+F)
        src.update(file="Архив/"+F)
    else:
        raise AssertionError(defect)
    return a


@pytest.mark.parametrize("defect", "other_place other_book number clip wrong_chunk different_id wrong_page "
                                   "no_cache broken_cache hidden_gap moved_part two_sources reviewed_first "
                                   "explicit_path".split())
def test_approval_and_learning_share_the_final_evidence(paths, defect):
    a = invalid(paths, defect)
    save(paths["answers"], dict(answers=[a]))
    original = paths["answers"].read_bytes()
    item, = screen()["answers"]
    assert item["source_issues"] and item["source_warning"]
    assert screen()["citations"]["affected"] == 1
    assert paths["answers"].read_bytes() == original
    with pytest.raises(ValueError):
        decide(revision=item["revision"])
    with pytest.raises(ValueError):
        decide()
    with pytest.raises(ValueError):
        block.set_decision(P, "27", status="accepted")
    with pytest.raises(ValueError):
        block.edit_answer(P, "27", {"answer": CLAIM + " Правка."}, force_changes={"*": True})
    assert paths["answers"].read_bytes() == original
    a["status"] = "accepted"
    save(paths["answers"], dict(answers=[a]))
    with pytest.raises(ValueError):
        common.checked_answers(P, {"answers": [a]})
    assert not common.checked_answers(P, {"answers": [a]}, examples=True)
    for mode in (False, True):
        assert not training_export.build_triples(P, accepted_only=mode)
    assert not memory.record_accepted(P) and not memory.kb_size()
    assert decide(status="rejected")["count"] == 1


@pytest.mark.parametrize("clip", [False, True])
def test_valid_single_chunk_and_archive_window(paths, clip):
    text = CLAIM+" " + "Проверка расчёта. "*17 + "Оставлено без изменений."
    book(paths, (text, OTHER))
    save(paths["answers"], dict(answers=[row(snippet=text[:300] if clip else text)]))
    report = screen()
    assert report["citations"] == dict(available=True, total=1, matched=1, affected=0)
    assert not report["answers"][0]["source_issues"]
    assert decide(revision=report["answers"][0]["revision"])["count"] == 1
    assert memory.kb_size() == 1


def test_reopen_only_the_unconfirmed_card_does_not_move_the_citation(paths):
    first, second = row(status="accepted"), row(28, status="accepted")
    second["sources"][0]["loc"] = "стр. 127"
    save(paths["answers"], dict(answers=[first, second]))
    report = screen()
    a, b = report["answers"]
    assert report["citations"] == dict(available=True, total=2, matched=1, affected=1)
    assert not a["source_issues"] and "стр. 126" in b["source_issues"][0]
    assert "стр. 127" in b["source_issues"][0] and b["revision"] == screen(False)["answers"][1]["revision"]
    req = dict(status="proposed", reopen_sources=True, revisions={"27": a["revision"], "28": b["revision"]})
    with pytest.raises(ValueError):
        decide(**req)
    assert decide(28, **req)["count"] == 1
    unchanged, draft = block.load_answers(P)["answers"]
    assert unchanged == first and draft["status"] == "draft"
    assert draft["sources"] == second["sources"] and draft["reopen_history"][0]["issues"]


def test_bulk_keeps_only_the_bad_card_and_preserves_a_valid_neighbor(paths):
    bad = row(28)
    bad["sources"][0].update(loc="стр. 127")
    save(paths["answers"], dict(answers=[row(), bad]))
    a, b = screen(False)["answers"]
    value = decide(bulk=True, numbers=["27", "28"], revisions={"27": a["revision"], "28": b["revision"]})
    assert value["kept"] == ["28"] and value["count"] == 1
    assert [r["status"] for r in block.load_answers(P)["answers"]] == ["accepted", "proposed"]
    assert [r["number"] for r in memory.list_kb(False)] == ["27"]
    assert [t["remark_number"] for t in training_export.build_triples(P, accepted_only=False)] == ["27"]


@pytest.mark.parametrize("target", ["cache", "upload", "subfolder"])
def test_warm_examples_and_revision_are_invalidated_even_when_mtime_is_restored(paths, target):
    name = "Книга/"+F if target == "subfolder" else F
    book(paths, name=name, upload=b"old" if target != "cache" else None)
    a = row(status="accepted")
    save(paths["answers"], dict(answers=[a]))
    assert memory.record_accepted(P) == 1 and memory.kb_size() == 1
    state = screen()["answers"][0]
    file = paths["cache"] if target == "cache" else paths["uploads"] / name
    old = file.stat()
    original = file.read_bytes()
    file.write_bytes(b"!"*len(original))
    os.utime(file, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert not memory.kb_size()
    after = screen()["answers"][0]
    assert after["source_issues"] and after["revision"] != state["revision"]
    file.write_bytes(original)
    assert memory.kb_size() == 1


def test_screen_only_counts_chosen_sources_and_skips_rejected(paths):
    rejected = row(28, status="rejected")
    found = row(29, sources=[], retrieved_sources=row()["sources"])
    save(paths["answers"], dict(answers=[row(), found, rejected]))
    assert screen()["citations"] == dict(available=True, total=1, matched=1, affected=0)
    assert "citations" not in screen(False)


def test_review_does_not_downgrade_duplicate_ledger_errors(paths):
    bad = row(status="accepted", source_history=[])
    assert "История" in source_review.current_source_problems(P, [bad])["27"]
    with pytest.raises(ValueError):
        common.checked_answers(P, dict(answers=[bad]), examples=True)



@pytest.mark.parametrize("operation", ["scan", "accept", "force", "memory"])
@pytest.mark.parametrize("target", ["cache", "upload", "versions"])
def test_inputs_changed_during_verification(paths, monkeypatch, operation, target):
    book(paths, upload=b"old")
    save(paths["answers"], dict(answers=[row(status="accepted" if operation == "memory" else "proposed")]))
    before = paths["answers"].read_bytes()
    check = issue_sources._verify
    calls = []

    def interrupted(*args):
        check(*args)
        if not calls:
            calls.append(1)
            if target == "cache":
                paths["cache"].write_bytes(b"partial")
            elif target == "upload":
                (paths["uploads"] / F).write_bytes(b"new")
            else:
                save(paths["root"] / "versions.json", {"groups": {}})

    monkeypatch.setattr(issue_sources, "_verify", interrupted)
    if operation == "scan":
        response = screen()
        assert response["citations"]["matched"] == 0
        assert "во время сверки" in response["answers"][0]["source_issues"][0]
    elif operation == "memory":
        assert not memory.record_accepted(P)
    else:
        with pytest.raises(ValueError, match="во время сверки"):
            if operation == "force":
                block.edit_answer(P, "27", {"answer": CLAIM + " Правка."}, force_changes={"*": True})
            else:
                decide()
    assert calls and paths["answers"].read_bytes() == before


@pytest.mark.parametrize("remainder", ["version", "chunk", "sha"])
def test_lost_index_is_not_a_standalone_sheet(paths, remainder):
    item = row()
    if remainder == "version":
        save(paths["root"] / "versions.json", {"groups": {}})
    elif remainder == "chunk":
        item["sources"][0]["chunk_index"] = 0
    else:
        item["sources"][0]["raw_sha"] = "0"*64
    paths["cache"].rename(paths["root"] / "копия")
    paths["index_state"].rename(paths["root"] / "опись")
    save(paths["answers"], dict(answers=[item]))
    assert screen()["citations"]["affected"] == 1
    with pytest.raises(ValueError):
        decide()


@pytest.mark.parametrize("old", [dict(section="OOS"), dict(page_number=127), dict(verified=False), {}])
def test_review_corrects_invalid_reference_without_duplicating_valid_one(paths, old):
    record = row()
    source = record["sources"][0]
    record["retrieved_sources"] = [dict(source, page_number=126)]
    source.update(old)
    save(paths["answers"], dict(answers=[record]))
    args = dict(project=P, number="27", ordinal=0, revision=screen()["answers"][0]["revision"])
    inspect = server.api_source_review({}, dict(args, action="inspect_found"))
    keys = [o["key"] for o in inspect["options"] if o.get("key")]
    assert inspect["verified"]
    if not old:
        assert not keys
        return
    assert len(keys) == 1
    server.api_source_review({}, dict(args, action="add_found", stamp=inspect["stamp"],
                                       choice=keys[0], note="Сверено по источнику"))
    current = screen()
    assert current["citations"]["affected"] == 1 and current["citations"]["matched"] == 1
    server.api_source_review({}, dict(args, action="exclude", confirmed=True, note="Исключена неверная ссылка",
                                       revision=current["answers"][0]["revision"]))
    reviewed, = block.load_answers(P)["answers"]
    assert reviewed["status"] == "draft"
    assert [s["action"] for s in reviewed["source_history"]] == ["add_found", "exclude"]
    assert reviewed["source_history"][1]["previous"] == source
    assert screen()["citations"] == dict(available=True, total=1, matched=1, affected=0)
