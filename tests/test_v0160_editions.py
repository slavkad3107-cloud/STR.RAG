"""Одного совпадения пути и числа фрагментов недостаточно для очистки загрузки."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.index import indexer, registry_sync, vectorstore

fixture = runpy.run_path(str(Path(__file__).with_name("test_v063_index_switch.py")))
run, put, name = (fixture[k] for k in ("_run", "_put", "VOLUME"))
project = "Восстановление"


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    yield
    vectorstore._close_all()


def cleanup(monkeypatch):
    factory = fixture["_cfg"]

    def discard(dim):
        cfg = factory(dim)
        cfg.set("storage.keep_sources", False)
        return cfg

    monkeypatch.setitem(run.__globals__, "_cfg", discard)


def actual():
    store = vectorstore.VectorStore(fixture["_cfg"](), 8)
    try:
        return registry_sync.base_documents(store, project)
    finally:
        store.close()


@pytest.mark.parametrize("same_text", [False, True])
def test_mixed_backup_preserves_original(isolated, monkeypatch, same_text):
    path = put(project, "Лесная")
    before = path.read_bytes()
    old = run(project)
    if same_text:
        path.write_bytes(before+b"   ")
    else:
        put(project, "Полевая")
    new = run(project, reindex=True)
    assert old["total_chunks"] == new["total_chunks"] == 1
    assert old["files"][name]["raw_sha"] != new["files"][name]["raw_sha"]
    path.write_bytes(before)
    indexer.write_state(project, old)
    cleanup(monkeypatch)
    result = run(project)
    assert path.is_file() and path.read_bytes() == before
    assert result["status"] == "paused" and "редакци" in result["message"].lower()


@pytest.mark.parametrize("replace", [False, True])
def test_same_edition_still_cleans(isolated, monkeypatch, replace):
    path = put(project, "Лесная")
    state = run(project)
    if replace:
        state = run(project, reindex=True)
    info = state["files"][name]
    record = actual()[name]
    assert record["raw_sha"] == info["raw_sha"] == indexer._file_sha256(path)
    assert record["doc_sha"] == info["doc_sha"] and record["raw_sha"] != record["doc_sha"]
    cleanup(monkeypatch)
    assert run(project)["status"] == "done"
    assert not path.exists()



@pytest.mark.parametrize("source", ["raw_sha", "doc_sha", "both", "mixed", "unknown"])
def test_import_mismatch_never_attaches_other_edition(source):
    entry = dict(chunks=2, section="OOS", raw_sha="a"*64, doc_sha="b"*64)
    state = dict(zip_registry=dict(files={name: dict(entry, status="done")}))
    doc = dict(entry)
    if source == "mixed":
        doc["mixed"] = True
    elif source == "unknown":
        doc.pop("doc_sha")
    else:
        for key in ["raw_sha", "doc_sha"]:
            if source in (key, "both"):
                doc[key] = "c"*64
    report = registry_sync.reconcile(state, {name: doc})
    assert not report["clean"] and name not in report["confirmed"]
    assert state["status"] == "paused" and name in state["edition_conflict"]


@pytest.mark.parametrize("key", ["doc_sha", "raw_sha"])
@pytest.mark.parametrize("other", ["", "c"*64])
@pytest.mark.parametrize("reversed_rows", [False, True])
def test_each_point_is_verified(key, other, reversed_rows):
    from types import SimpleNamespace
    entry = dict(section="OOS", raw_sha="a"*64, doc_sha="b"*64)
    point = dict(entry, file=name)
    modified = dict(point, **{key: other})
    points = [point, modified]
    if reversed_rows:
        points.reverse()
    client = SimpleNamespace(
        get_collections=lambda: SimpleNamespace(collections=[SimpleNamespace(name=vectorstore.collection_name(project))]),
        scroll=lambda offset, **kwargs: ([SimpleNamespace(payload=points[offset or 0])], None if offset else 1))
    found = registry_sync.base_documents(SimpleNamespace(client=lambda: client), project)
    assert found[name]["mixed"] and found[name]["chunks"] == 2


def test_background_conflict_survives_empty_retry_and_full_replacement(isolated):
    state = dict(files={})
    registry_sync.pause_editions(state, {name: "different"})
    indexer.write_state(project, state)
    for reindex in (False, True):
        assert indexer.start_background(project, reindex=reindex) == 0
        assert indexer.read_state(project)["status"] == "paused"
        with pytest.raises(ValueError, match="редакции"):
            registry_sync.check_search(project)
    put(project, "Лесная")
    assert run(project)["status"] == "paused"
    assert run(project, reindex=True)["status"] == "done"
    assert not registry_sync.check_search(project).get("edition_conflict")


@pytest.mark.parametrize("same_bytes", [True, False])
def test_deduplication_does_not_remove_distinct_bytes(isolated, monkeypatch, same_bytes):
    cleanup(monkeypatch)
    a = put(project, "Лесная")
    b = put(project, "Лесная", "Том 6.2.txt")
    if not same_bytes:
        b.write_bytes(a.read_bytes()+b"    ")
    content = b.read_bytes()
    for _ in range(2):
        b.write_bytes(content)
        state = run(project)
        assert state["status"] == "done" and state["total_chunks"] == 1
        assert not a.exists()
        if same_bytes:
            assert not b.exists()
        else:
            assert b.read_bytes() == content and "разными исходниками" in state["message"]


def test_old_bm25_rebuilt_with_same_point_count(isolated):
    from pmoos.paths import project_paths
    verify = fixture["_verify"]
    put(project, fixture["OLD"])
    run(project)
    verify(project, fixture["OLD"])
    cache = project_paths(project)["root"] / "bm25_corpus.pkl"
    old = cache.read_bytes()
    put(project, fixture["NEW"])
    assert run(project, reindex=True)["status"] == "done"
    cache.write_bytes(old)
    verify(project, fixture["NEW"])
    assert cache.read_bytes() != old



def test_recover_known_hashes_from_points():
    state = dict(registry_lost="copy")
    doc = dict(chunks=2, section="OOS", raw_sha="a"*64, doc_sha="b"*64)
    assert registry_sync.reconcile(state, {name: doc})["restored"]
    assert all(state["files"][name][k] == v for k, v in doc.items())


@pytest.mark.parametrize("with_signature", [True, False])
def test_legacy_search_needs_matching_text_without_cache(isolated, monkeypatch, with_signature):
    from pmoos.versioning import versions
    doc = dict(status="done", chunks=1, raw_sha="a"*64)
    indexer.write_state(project, dict(files={name: doc}, status="done"))
    monkeypatch.setattr(versions, "load_content_sigs", lambda p: {name: {"doc_sha": "b"*64}} if with_signature else {})
    state = registry_sync.check_search(project)
    for code in ("b", "c"):
        payload = dict(file=name, doc_sha=code*64)
        assert registry_sync.matching_points(state, [payload]) == (with_signature and code == "b")
    assert "doc_sha" not in indexer.read_state(project)["files"][name]


def test_legacy_namesakes_are_not_trusted(monkeypatch):
    from pmoos.versioning import versions
    monkeypatch.setattr(versions, "load_content_sigs", lambda p: {name: {"doc_sha": "c"*64}})
    state = dict(files={root+name: dict(status="done", chunks=1) for root in ("Папка/", "Другая\\")})
    registry_sync.legacy_signatures(project, state)
    assert not any(info.get("doc_sha") for info in state["files"].values())
