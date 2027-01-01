"""Первый поиск и безопасное восстановление без оригиналов и без запуска модели."""

import json
from unittest.mock import patch
import numpy as np
import pytest
from docx import Document
from pmoos.index import embeddings, indexer, vectorstore
from pmoos.config import load_config
from pmoos.output import source_lookup
from pmoos.paths import project_paths
from pmoos.retrieval import hybrid
from pmoos.versioning.versions import analyze_versions

P = "Навес"
QUERY = "контрольный участок"
TEXT = "На контрольный участок доставлено 651 изделие для испытаний поставщиком."


class Embed:
    def __init__(self, cfg):
        self.dim = 8

    def embed_documents(self, texts, **kwargs):
        return np.ones((len(texts), 8), dtype=np.float32)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(embeddings, "Embedder", Embed)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda *a, **kw: True)
    monkeypatch.setattr(hybrid, "_preload_ml", lambda *a, **kw: None)
    root = project_paths(P)
    root["uploads"].mkdir(parents=True, exist_ok=True)
    file = root["uploads"] / "Навес.docx"
    doc = Document()
    doc.add_paragraph(TEXT)
    doc.save(file)
    analyze_versions(P)
    try:
        yield file, root["root"] / "bm25_corpus.pkl"
    finally:
        vectorstore._close_all()


def run(keep=False, reindex=False):
    cfg = load_config()
    cfg.set("storage.keep_sources", keep)
    cfg.set("qdrant.mode", "embedded")
    try:
        return indexer.run_indexing(P, cfg, reindex=reindex)
    finally:
        vectorstore._close_all()


def first():
    data = source_lookup.search(
        {"status": "draft", "number": "1", "remark": "Сверить количество."},
        dict(mode="text", project=P, number="1", revision="сверка", query=QUERY),
    )
    assert data["items"]
    item = data["items"][0]
    assert item["file"] == "Навес.docx" and item["loc"] and "651" in item["snippet"]


@pytest.mark.parametrize("keep", [False, True])
@pytest.mark.parametrize("reindex", [False, True])
def test_first(setup, keep, reindex):
    file, cache = setup
    st = run(keep, reindex)
    assert st["status"] == "done" and cache.exists(), st["message"]
    assert file.exists() == keep
    first()


@pytest.mark.parametrize("bad", ["missing", "partial", "write", "index", "text", "project", "id", "loc"])
def test_failed_build_protects_sources(setup, bad, monkeypatch):
    file, cache = setup
    original = file.read_bytes()
    base = hybrid.HybridRetriever._corpus_from_store

    def damaged(store, project):
        corpus = base(store, project)
        if bad == "missing":
            return hybrid._Corpus()
        if bad == "partial":
            corpus.texts.clear()
        if bad == "index":
            corpus.payloads[0]["chunk_index"] = True
        if bad == "text":
            corpus.texts[0] = "Иной текст"
        if bad == "id":
            corpus.ids[0] = "0000"
        if bad == "project":
            corpus.payloads[0]["project"] = "Соседний проект"
        if bad == "loc":
            corpus.payloads[0]["loc"] = "стр. 9"
        return corpus

    with monkeypatch.context() as m:
        if bad == "write":
            m.setattr(
                hybrid.HybridRetriever, "_write_corpus", lambda *args: (_ for _ in ()).throw(OSError("Диск"))
            )
        else:
            m.setattr(hybrid.HybridRetriever, "_corpus_from_store", damaged)
        state = run()
    assert "текстовый поиск" in state["message"] and file.read_bytes() == original and not cache.exists()
    assert run()["status"] == "done"
    first()


@pytest.mark.parametrize("case", ["missing", "corrupt", "write", "incomplete", "reindex"])
def test_recover_empty_uploads(setup, case, monkeypatch):
    file, cache = setup
    state = run()
    assert not file.exists() and cache.is_file()
    before = state["files"]
    cache.unlink()
    if case == "corrupt":
        cache.write_bytes(b"broken")
    if case == "write":
        cache.write_bytes(b"prior")
        monkeypatch.setattr(
            hybrid.HybridRetriever, "_write_corpus", lambda *args: (_ for _ in ()).throw(OSError("Диск"))
        )
    if case == "incomplete":
        monkeypatch.setattr(hybrid.HybridRetriever, "_corpus_from_store", lambda *args: hybrid._Corpus())
    with patch.object(embeddings, "Embedder", side_effect=AssertionError("Модель не нужна")):
        after = run(reindex=case == "reindex")
    assert before == after["files"]
    if case == "reindex":
        assert not cache.exists()
    elif case in {"write", "incomplete"}:
        assert after["status"] == "error"
        assert cache.read_bytes() == b"prior" if case == "write" else not cache.exists()
    else:
        assert "восстановлен" in after["message"]
        first()


@pytest.mark.parametrize("kind", ["empty", "current", "conflict", "pending", "missing", "count"])
def test_do_not_attempt_invalid_restore(setup, kind):
    file, cache = setup
    run()
    state = json.loads(project_paths(P)["index_state"].read_text("utf8"))
    if kind == "empty":
        state["files"] = {}
    if kind == "current":
        state["current_file"] = file.name
    if kind == "conflict":
        state["edition_conflict"] = ["другая редакция"]
    if kind == "pending":
        state["files"][file.name].update(status="pending", chunks=0)
    if kind == "missing":
        state["registry_mismatch"] = dict(missing=["Иное.pdf"])
    if kind == "count":
        state["total_chunks"] += 1
    assert not indexer._can_restore_search(state)


@pytest.mark.parametrize("keep", [True, False])
def test_repeat_same_file_with_broken_cache(setup, keep):
    file, cache = setup
    data = file.read_bytes()
    before = run(keep=keep)
    if not keep:
        file.write_bytes(data)
    cache.write_bytes(b"broken")
    after = run(keep=keep)
    assert before["total_chunks"] == after["total_chunks"]
    assert after["status"] == "done" and file.exists() == keep
    first()


@pytest.mark.parametrize("query", [QUERY, "651", "492"])
def test_prior_edition_is_not_an_empty_search(setup, query):
    file, cache = setup
    data = file.read_bytes()
    first_doc = Document()
    first_doc.add_paragraph(TEXT.replace("651", "492"))
    first_doc.save(file)
    analyze_versions(P)
    run(keep=True)
    prior = cache.read_bytes()
    file.write_bytes(data)
    analyze_versions(P)
    run(keep=True, reindex=True)
    first()
    cache.write_bytes(prior)
    response = source_lookup.search(
        {"status": "draft", "number": "1", "remark": "Сверить количество."},
        dict(mode="text", project=P, number="1", revision="сверка", query=query),
    )
    assert response["items"] == [] and response["files"] == []
    assert "Индексировать" in response["search_warning"]
    run(keep=True)
    first()


def test_missing_document_with_a_valid_first_result(setup):
    file, cache = setup
    run(keep=True)
    old = cache.read_bytes()
    addition = Document()
    addition.add_paragraph("Материалы для подъезда. На площадку привезено 735 изделий по накладной.")
    addition.save(file.with_name("Подъезд.docx"))
    analyze_versions(P)
    run(keep=True)
    cache.write_bytes(old)
    row = {"status": "draft", "number": "1", "remark": "Сверить количество."}
    body = dict(mode="text", project=P, number="1", revision="сверка")
    for query in ("735", QUERY):
        response = source_lookup.search(row, dict(body, query=query))
        assert bool(response["items"]) == (query == QUERY)
        assert "Индексировать" in response["search_warning"]
    response = source_lookup.search(row, dict(body, query=QUERY, file=file.name))
    assert response["items"] and "search_warning" not in response
