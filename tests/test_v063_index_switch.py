"""Переиндексация встроенного Qdrant с отказами записи и аварийным выходом процесса.

Только временные данные. Реальные локальные SQLite, Qdrant и кэш BM25,
вместо загрузки нейросети — детерминированные тестовые векторы.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import numpy as np
import pytest

from pmoos.config import load_config
from pmoos.data import registry
from pmoos.index import embeddings, indexer, safe_reindex, vectorstore
from pmoos.paths import data_root, project_paths, qdrant_dir
from pmoos.retrieval import hybrid

MAIN, NEIGHBOUR = "Порт", "Порт второй"
OLD, NEW, OTHER = "Сосновая", "Берёзовая", "Рябиновая"
VOLUME = "Том 6.1.txt"


class FakeEmbedder:
    def __init__(self, cfg):
        self.dim = cfg.get("qa.dim", 8)

    def embed_documents(self, texts, **kwargs):
        v = np.zeros((len(texts), self.dim), dtype=np.float32)
        for i, t in enumerate(texts):
            v[i, 1 if NEW in t else 0] = 1.0
        return v


def _cfg(dim=8):
    cfg = load_config()
    cfg.set("storage.keep_sources", True)
    cfg.set("qa.dim", dim)
    cfg.set("qdrant.mode", "embedded")
    return cfg


def _put(project, street, name=VOLUME):
    path = project_paths(project)["uploads"] / name
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(f"Выполняется обследование. Улица {street}, участок 24. " * 7, encoding="utf-8")
    return path


def _run(project, *, reindex=False, dim=8):
    with patch.object(embeddings, "Embedder", FakeEmbedder), patch.object(indexer, "_hf_model_cached", return_value=True), \
         patch.object(registry, "extract_from_index", return_value={}), patch.object(registry, "summary", return_value={"заполнено": 0}):
        try:
            return indexer.run_indexing(project, _cfg(dim), reindex=reindex)
        finally:
            vectorstore._close_all()


def _verify(project, street, dim=8):
    st = indexer.read_state(project)
    assert any(name.casefold() == VOLUME.casefold() and info["status"] == "done" for name, info in st["files"].items())
    cfg = _cfg(dim)
    store = vectorstore.VectorStore(cfg, dim)
    with patch.object(hybrid, "_preload_ml"):
        ret = hybrid.HybridRetriever(cfg, embedder=FakeEmbedder(cfg), store=store, reranker=object())
    try:
        assert store.existing_files(project) == {n for n, fi in st["files"].items() if fi["status"] == "done"}
        assert store.count(project) == st["total_chunks"] == st["done_chunks"]
        corpus = ret._load_corpus(project)
        assert any(street in text for text in corpus.texts)
        assert len(corpus.texts) == st["total_chunks"]
        q = ret.embedder.embed_documents([street])[0]
        hits = store.search(project, q)
        assert any(street in hit["text"] and hit["score"] > .99 for hit in hits)
        assert {hit["id"] for hit in hits} == set(corpus.ids)
        assert all(hit["payload"]["project"] == project for hit in hits)
        if street == NEW:
            assert all(OLD not in hit["text"] for hit in hits)
    finally:
        ret.close()


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    (tmp_path / "synthetic-only").write_bytes(b"ready")
    for project, street in ((MAIN, OLD), (NEIGHBOUR, OTHER)):
        _put(project, street)
        assert _run(project)["status"] == "done"
        _verify(project, street)
    old = indexer.read_state(MAIN)
    _put(MAIN, NEW)
    yield old
    vectorstore._close_all()


def test_verified_replacement_changes_same_count_and_dimension(scenario):
    from pmoos.pipeline.volumes import _project_corpus
    cfg = _cfg()
    with patch.object(hybrid, "_preload_ml"):
        ret = hybrid.HybridRetriever(cfg, embedder=FakeEmbedder(cfg), reranker=object())
    assert OLD in ret._load_corpus(MAIN).texts[0]
    assert OLD in _project_corpus(MAIN)["text"]
    ret.close()
    result = _run(MAIN, reindex=True, dim=12)
    assert result["status"] == "done", result["message"]
    assert result["total_chunks"] == scenario["total_chunks"]
    assert result["files"][VOLUME]["raw_sha"] != scenario["files"][VOLUME]["raw_sha"]
    assert NEW in _project_corpus(MAIN)["text"]
    try:
        assert NEW in ret._load_corpus(MAIN).texts[0]
    finally:
        ret.close()
    _verify(MAIN, NEW, 12)
    _verify(NEIGHBOUR, OTHER)


@pytest.mark.parametrize("kind", ["after_upsert", "silent_partial", "late_change", "unknown_format"])
def test_failed_staging_preserves_search_registry_and_cache(scenario, monkeypatch, kind):
    original = vectorstore.VectorStore.upsert_chunks
    root = project_paths(MAIN)["root"]
    cache = {name: (root / name).read_bytes() for name in ("bm25_corpus.pkl", "content_sigs.json")}
    _put(MAIN, OTHER, "Том 6.2.txt")
    if kind == "unknown_format":
        folder = qdrant_dir() / "collection" / vectorstore.collection_name(MAIN)
        (folder / "not-managed.sqlite").write_bytes(b"keep")

    def fail(store, project, chunks, vectors):
        if kind == "silent_partial":
            return
        original(store, project, chunks, vectors)
        if kind == "after_upsert":
            raise RuntimeError("искусственный обрыв после первой записи")
        if kind == "late_change":
            _put(MAIN, "Изменённая во время записи")

    monkeypatch.setattr(vectorstore.VectorStore, "upsert_chunks", fail)
    result = _run(MAIN, reindex=True)
    assert result["status"] == "error" and "база не стёрта" in result["message"]
    assert result["files"] == scenario["files"]
    assert all((root / n).read_bytes() == v for n, v in cache.items())
    if kind == "unknown_format":
        assert (folder / "not-managed.sqlite").read_bytes() == b"keep"
    _verify(MAIN, OLD)
    _verify(NEIGHBOUR, OTHER)


def _interrupt(phase, project):
    assert (data_root() / "synthetic-only").read_bytes() == b"ready"
    real = os.replace
    targets = safe_reindex._paths(project)

    def stop_after(src, dest):
        real(src, dest)
        if Path(dest) == targets[phase] and (qdrant_dir() / safe_reindex._PENDING).exists():
            os._exit(73)

    with patch.object(os, "replace", stop_after):
        _run(project, reindex=True, dim=12)


def _crash(phase, project=MAIN):
    call = "import runpy,sys; runpy.run_path(sys.argv[1])['_interrupt'](sys.argv[2], sys.argv[3])"
    proc = subprocess.run([sys.executable, "-B", "-c", call, __file__, phase, project],
                          cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=70)
    assert proc.returncode == 73, (proc.stdout, proc.stderr)
    marker = qdrant_dir() / safe_reindex._PENDING
    assert marker.is_file()
    return marker


@pytest.mark.parametrize("phase", ["db", "meta", "cache", "sigs", "state"])
def test_reopen_after_terminated_process_is_repeatable(scenario, phase):
    marker = _crash(phase)
    journal = marker.read_bytes()
    # Другой объект может первым открыть Qdrant и запустить восстановление всей базы.
    if phase == "db":
        s = vectorstore.VectorStore(_cfg(), 8)
        try:
            assert s.existing_files(NEIGHBOUR) == {VOLUME}
        finally:
            s.close()
    if phase == "state":
        _verify(MAIN, NEW, 12)
        _put(MAIN, "Дополнительная", "Том 6.9.txt")
        assert _run(MAIN, dim=12)["status"] == "done"
        marker.write_bytes(journal)   # завершённую транзакцию нельзя откатывать поверх новых документов
        _verify(MAIN, NEW, 12)
        assert "Том 6.9.txt" in indexer.read_state(MAIN)["files"]
    else:
        _verify(MAIN, OLD)
        assert indexer.read_state(MAIN)["files"] == scenario["files"]
        assert _run(MAIN, reindex=True)["status"] == "done"
        _verify(MAIN, NEW)
    assert not marker.exists()
    _verify(NEIGHBOUR, OTHER)



def test_previous_collection_available_while_building_and_busy_cache_is_safe(scenario, monkeypatch):
    old = vectorstore.VectorStore.upsert_chunks
    seen = []

    def during(store, project, chunks, vectors):
        old(store, project, chunks, vectors)
        _verify(project, OLD)
        seen.append(project)

    monkeypatch.setattr(vectorstore.VectorStore, "upsert_chunks", during)
    corpus = project_paths(MAIN)["root"] / "bm25_corpus.pkl"
    real = os.replace

    def busy(src, dst):
        if Path(dst) == corpus and Path(src).name == "bm25":
            raise PermissionError("cache busy")
        return real(src, dst)

    with patch.object(os, "replace", busy):
        result = _run(MAIN, reindex=True)
    assert seen == [MAIN] and result["status"] == "error" and result["files"] == scenario["files"]
    assert corpus.name in result["message"]
    _verify(MAIN, OLD)
    _verify(NEIGHBOUR, OTHER)


def test_same_retriever_rebuilds_invalid_cache(scenario):
    cfg = _cfg()
    with patch.object(hybrid, "_preload_ml"):
        ret = hybrid.HybridRetriever(cfg, embedder=FakeEmbedder(cfg), reranker=object())
    try:
        corp = ret._load_corpus(MAIN)
        cache = project_paths(MAIN)["root"] / "bm25_corpus.pkl"
        cache.write_bytes(b"broken")
        new = ret._load_corpus(MAIN)
        assert corp is not new and new.ids == corp.ids and OLD in new.texts[0]
        assert cache.read_bytes() != b"broken"
    finally:
        ret.close()


def test_server_path_not_disabled_and_warning_precedes_replacement(tmp_path, monkeypatch):
    # Никаких внешних обращений. Серверный клиент полностью заменён двойником.
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    cfg = _cfg()
    cfg.set("qdrant.mode", "server")
    _put(MAIN, NEW)
    events = []

    class Server:
        def __init__(self, cfg, dim):
            self.dim = dim

        def existing_files(self, project):
            return set()

        def existing_doc_shas(self, project):
            return set()

        def drop_collection(self, project):
            assert "Внешний сервер" in indexer.read_state(project)["message"]
            events.append("drop")
            return True

        def ensure_collection(self, project):
            pass

        def upsert_chunks(self, project, chunks, vectors):
            events.append("write")

        def close(self):
            pass

    monkeypatch.setattr(vectorstore, "VectorStore", Server)
    monkeypatch.setattr(embeddings, "Embedder", FakeEmbedder)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda _: True)
    monkeypatch.setattr(registry, "extract_from_index", lambda *args: {})
    monkeypatch.setattr(registry, "summary", lambda *args: {"заполнено": 0})
    result = indexer.run_indexing(MAIN, cfg, reindex=True)
    assert result["status"] == "done" and events == ["drop", "write"]


@pytest.mark.parametrize("reason", ["failed_reindex", "old_registry", "renamed_case"])
def test_resume_cannot_discard_replacement_with_same_name(scenario, monkeypatch, reason):
    path = project_paths(MAIN)["uploads"] / VOLUME
    if reason == "failed_reindex":
        with patch.object(vectorstore.VectorStore, "upsert_chunks", side_effect=RuntimeError("отказ Qdrant")):
            assert _run(MAIN, reindex=True)["status"] == "error"
    elif reason == "old_registry":
        scenario["files"][VOLUME].pop("raw_sha")
        indexer.write_state(MAIN, scenario)
    elif reason == "renamed_case":
        path = path.rename(path.with_name(VOLUME.upper()))
    cfg = _cfg()
    cfg.set("storage.keep_sources", False)
    monkeypatch.setitem(globals(), "_cfg", lambda *args: cfg)
    result = _run(MAIN)
    assert result["status"] == "paused" and "Переиндексировать заново" in result["message"]
    assert path.is_file() and NEW in path.read_text(encoding="utf-8")
    _verify(MAIN, OLD)
    assert _run(MAIN, reindex=True)["status"] == "done"
    assert not path.exists()
    _verify(MAIN, NEW)



@pytest.mark.parametrize("first", ["delete", "export", "tables", "pages", "legacy"])
def test_recovery_before_other_project_operations(scenario, monkeypatch, first):
    import pickle
    import zipfile
    from pmoos import projects
    from pmoos.pipeline import section_gen, volume_tables

    if first == "legacy":
        # У перенесённого объекта имя не всегда удаётся восстановить из имени папки.
        project = "Площадка 1/2"
        _put(project, OLD)
        assert _run(project)["status"] == "done"
        _verify(project, OLD)
        _put(project, NEW)
        assert not (data_root() / "projects.json").exists()
        marker = _crash("cache", project)
        names = projects.list_projects()
        assert not marker.exists() and "Площадка_1_2" in names
        projects.register_project("Площадка_1_2")
    else:
        projects.register_project(MAIN)
        marker = _crash("cache")
        if first == "delete":
            import pmoos.config
            cfg = _cfg()
            monkeypatch.setattr(pmoos.config, "load_config", lambda: cfg)
            result = projects.delete_project(MAIN)
            assert result["ok"] and not result.get("warning")
            assert not projects.collection_listed(MAIN)
            assert json.loads((Path(result["trashed"]) / "index_state.json").read_bytes())["status"] == "error"
        elif first == "export":
            with zipfile.ZipFile(projects.export_project(MAIN)) as z:
                assert OLD in pickle.loads(z.read("bm25_corpus.pkl"))["texts"][0]
                assert json.loads(z.read("index_state.json"))["files"] == scenario["files"]
        elif first == "tables":
            assert OLD in volume_tables.volume_chunks(MAIN, [VOLUME])[0]["text"]
        elif first == "pages":
            assert OLD in str(section_gen._corpus_pages(MAIN))
        assert not marker.exists()
    _verify(NEIGHBOUR, OTHER)
    if first != "delete":
        _verify(MAIN, OLD)
