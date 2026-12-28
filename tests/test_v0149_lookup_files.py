"""Видимые 12 строк не определяют список доступных книг."""
from collections import Counter
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_lookup as lookup, source_lookup_text as text

fx = runpy.run_path(str(Path(__file__).with_name("test_v0127_complex.py")))
A, B, C, Q, ANSWER, SOURCE, docs, setup, title = (fx[key] for key in
    ("A", "B", "C", "Q", "ANSWER", "SOURCE", "docs", "setup", "title"))


def many(n=21):
    return docs(**{B: [(1, title("II", "5.9"))] + [(i+2, SOURCE) for i in range(n)],
                   C: [(1, title("II", "8.2")), (2, SOURCE)]})


def refs(data):
    return [(v["file"], v["loc"], v["snippet"]) for v in data["items"]]


@pytest.mark.parametrize("original", [False, True])
def test_hidden_book_and_return_to_original_order(tmp_path, monkeypatch, original):
    ctx = many()
    body = dict(setup(tmp_path, monkeypatch, ctx), original_order=original)
    answer = deepcopy(ANSWER)
    result = lookup.search(answer, body)
    assert len(result["items"]) == 12
    assert result["selected_file"] == ""
    assert result["files"] == ([A, B] if original else [B, A])
    assert result["file_status"] == {A: "other", B: "same"}
    if not original:
        assert all(i["file"] == B for i in result["items"])
    for filename in (A, B):
        filtered = lookup.search(answer, dict(body, file=filename))
        assert filtered["files"] == [filename] and filtered["selected_file"] == filename
        partial = (*ctx[:2], {filename: ctx[2][filename]}, *ctx[3:])
        expected = text.text_lookup(body["project"], partial, Q)
        assert refs(filtered) == [(s["file"], s["loc"], s["snippet"]) for s in expected]
        first = filtered["items"][0]
        assert first["pk_status"] == filtered["file_status"][filename]
        candidate, mode = lookup.candidate(answer, dict(body, lookup=first["key"]), first["ordinal"])
        assert mode == "text" and candidate["retrieved_sources"] == [expected[0]]
        assert candidate["sources"] == []
    assert refs(lookup.search(answer, body)) == refs(result)
    assert answer == ANSWER


@pytest.mark.parametrize("delta", [dict(file=f) for f in (None, {}, [], 0, False, "", " ", "Нет.pdf",
                                                            "../"+A, A.upper(), A+" ", C)]
                         + [dict(mode=m, file=A) for m in ("target", "letters")])
def test_only_exact_active_document_from_related_books(tmp_path, monkeypatch, delta):
    body = setup(tmp_path, monkeypatch, many())
    with pytest.raises(ValueError, match="документ|Документ"):
        lookup.search(ANSWER, dict(body, **delta))


def test_does_not_include_unverified_or_inactive_books(tmp_path, monkeypatch):
    x, y = "Том 5.3.pdf", "Том 5.4.pdf"
    ctx = docs(**{x: [(3, SOURCE)], y: [(4, "Вопрос о другой установке.")], C: [(1, title("II", "8.2")), (2, SOURCE)]})
    body = setup(tmp_path, monkeypatch, ctx)
    ctx[3].add(A.casefold())
    ctx[1][x]["status"] = "error"
    data = lookup.search(ANSWER, body)
    assert data["files"] == [B]
    for f in (A, x, y, C):
        with pytest.raises(ValueError):
            lookup.search(ANSWER, dict(body, file=f))
    assert lookup.search(ANSWER, dict(body, query="варежки"))["files"] == []
    target = lookup.search(ANSWER, dict(body, mode="target"))
    assert target["preview_only"] and "files" not in target
    assert [s["file"] for s in target["items"]] == [C]


def test_book_after_twelfth_place_requires_first_verified_quote(tmp_path, monkeypatch):
    ctx = docs(**{A: [(1, title("I", "5.2"))] + [(i, SOURCE) for i in range(13, 30)],
                  B: [(1, title("II", "5.9"))] + [(i, SOURCE) for i in range(2, 42)]})
    params = setup(tmp_path, monkeypatch, ctx)
    attempts = Counter()
    original = text._proposal

    def counted(document, name, *rest):
        attempts[name] += 1
        if name == A and attempts[name] == 1:
            return None
        return original(document, name, *rest)

    monkeypatch.setattr(text, "_proposal", counted)
    result = lookup.search(ANSWER, params)
    assert result["files"] == [B, A]
    assert attempts == {B: 12, A: 2}


def test_file_identity_includes_its_subfolder(tmp_path, monkeypatch):
    other = "Приложения/"+A
    ctx = docs(**{other: [(1, title("II", "5.2")), (7, SOURCE)]})
    body = setup(tmp_path, monkeypatch, ctx)
    assert set(lookup.search(ANSWER, body)["files"]) == {B, A, other}
    for f, page in [(A, "стр. 9"), (other, "стр. 7")]:
        result = lookup.search(ANSWER, dict(body, file=f))
        assert result["files"] == [f]
        assert result["file_status"][f] == "conflict"
        assert refs(result) == [(f, page, SOURCE)]
    ctx[3].add(other.casefold())
    with pytest.raises(ValueError):
        lookup.search(ANSWER, dict(body, file=other))
    assert refs(lookup.search(ANSWER, dict(body, file=A))) == [(A, "стр. 9", SOURCE)]


case = runpy.run_path(str(Path(__file__).with_name("test_v067_issue_sources.py")))["case"]


@pytest.mark.parametrize("by_name", [False, True])
def test_old_choice_of_a_renamed_copy_cannot_be_approved_or_restored(case, by_name):
    from pmoos.output import source_review
    target = "Том 8.2.pdf"
    case.index["files"][target] = dict(case.info, raw_sha=case.sha.upper())
    import json
    case.save()
    groups = {f: dict(versions=[dict(file=f, is_current=True)]) for f in case.index["files"]}
    (case.root / "versions.json").write_text(json.dumps(dict(groups=groups)), "utf8")
    answer = dict(case.answers[0], number="7", status="draft", sources=[case.source],
                  retrieved_sources=[case.source], target_volumes=["8.2"] if not by_name else [],
                  source_target_files=[target] if by_name else [])
    checks = lookup.corpus.inspect_sources(case.project, [answer], case.index, set())
    assert not checks["7"][0]["verified"] and "копия" in checks["7"][0]["reason"]
    for found in (False, True):
        checking = dict(answer, sources=[] if found else answer["sources"])
        view, choices = source_review.inspect(case.project, checking, 0, found=found)
        assert not choices and not view["verified"]
        assert not any(o["key"] for o in view["options"])
        assert "копия" in view["warning"]
    assert "7" in source_review.current_source_problems(case.project, [answer])


@pytest.mark.parametrize("decision", [True, False])
def test_copy_stays_out_of_search_even_before_destination_decision(tmp_path, monkeypatch, decision):
    ctx = many()
    protected = ctx[1][C]["raw_sha"]
    ctx[1][B]["raw_sha"] = protected
    for _, _, pl in ctx[2][B]:
        pl["raw_sha"] = protected
    req = setup(tmp_path, monkeypatch, ctx)
    a = deepcopy(ANSWER)
    if decision:
        a.update(destination_choice={"files": {"8.2": [C, protected]}, "targets": ["8.2"]})
    data = lookup.search(a, req)
    # A совпадает по doc_sha и контрольной фразе, но это отдельный файл.
    assert data["files"] == [A] and data["excluded_copies"] == 1
    assert {s["file"] for s in data["items"]} == {A}
    with pytest.raises(ValueError):
        lookup.search(a, dict(req, file=B))
    assert {s["file"] for s in lookup.search(a, dict(req, mode="target"))["items"]} == {C}


def test_filter_opens_only_one_document_and_rechecks_it_each_time(tmp_path, monkeypatch):
    ctx = many()
    body = setup(tmp_path, monkeypatch, ctx)
    accessed = []
    original = lookup.corpus._document

    def track(project, name, context):
        accessed.append(name)
        return original(project, name, context)

    monkeypatch.setattr(lookup.corpus, "_document", track)
    assert lookup.search(ANSWER, body)["files"] == [B, A]
    # Книгу C каждый раз проверяем для определения ПК.
    assert accessed == [C, B, A]
    accessed.clear()
    q = dict(body, file=A)
    assert lookup.search(ANSWER, q)["files"] == [A]
    assert accessed == [C, A]
    ctx[1][A]["status"] = "error"
    with pytest.raises(ValueError):
        lookup.search(ANSWER, q)
    assert accessed == [C, A, C, A]



def test_only_current_complex_is_offered_after_changing_the_target_title(tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    before = lookup.search(ANSWER, body)
    assert before["file_status"] == {A: "other", B: "same"}
    setup(tmp_path, monkeypatch, docs(**{C: [(1, title("I", "8.2"))]}))
    single = lookup.search(ANSWER, dict(body, file=A))
    assert single["file_status"] == {A: "same"}
    assert all(r["pk_status"] == "same" for r in single["items"])
    assert lookup.search(ANSWER, body)["file_status"] == {A: "same", B: "other"}
    # Список названий остаётся, а старые отметки ПК из него брать нельзя.
    html = (Path(lookup.__file__).resolve().parents[2] / "app/gui/index.html").read_text("utf8")
    selector = html.split("function lookupDocumentPicker(", 1)[1].split("async function lookupSources(", 1)[0]
    assert "data.file_status" in selector and "catalog.file_status" not in selector
