"""После загрузки одной партии счётчики отражают весь реестр. Реальный временный Qdrant."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.index import indexer
from pmoos.paths import project_paths

helper = runpy.run_path(str(Path(__file__).with_name("test_v063_index_switch.py")))
run = helper["_run"]
put = helper["_put"]
project = "Догрузка"
first = helper["VOLUME"]
second = "Том 7.1.txt"


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    return project_paths(project)["index_state"]


def test_add_then_empty(local, monkeypatch):
    factory = helper["_cfg"]

    def discard(dim):
        cfg = factory(dim)
        cfg.set("storage.keep_sources", False)
        return cfg

    monkeypatch.setitem(run.__globals__, "_cfg", discard)
    for count, name in enumerate((first, second), 1):
        p = put(project, "Лесная" if count == 1 else "Дачная", name)
        state = run(project)
        assert not p.exists() and state["status"] == "done"
        assert state["batch_files"] == 1
        assert state["total_files"] == state["done_files"] == len(state["files"]) == count
        assert state["total_chunks"] == state["done_chunks"] == count

    for background in (True, False):
        if background:
            # Пустые загрузки и целая база теперь запускают восстановление
            # поиска. Ждём свой дочерний процесс и сверяем итоговые счётчики.
            import subprocess
            from unittest.mock import patch
            launched = []
            popen = subprocess.Popen

            def start(*args, **kwargs):
                proc = popen(*args, **kwargs)
                launched.append(proc)
                return proc

            cache = local.parent / "bm25_corpus.pkl"
            cache.unlink()
            with patch.object(subprocess, "Popen", start):
                pid = indexer.start_background(project)
            worker, = [proc for proc in launched if proc.pid == pid]
            assert worker.wait(timeout=60) == 0
            assert cache.is_file()
            assert indexer.read_state(project)["status"] == "done"
        else:
            run(project)
        status = server.api_index_state(dict(project=project), None)
        assert status["batch_files"] == 0
        assert status["registry_documents"] == status["done_files"] == status["total_files"] == 2
        assert status["registry_chunks"] == status["total_chunks"] == 2


@pytest.mark.parametrize("old", [None, 0, 23813])
def test_read_old_without_rewriting(local, old):
    put(project, "Лесная")
    state = run(project)
    state["message"] = "Индексация завершена: файлов 55/55, чанков 27344. Проверьте неполные страницы."
    if old is None:
        del state["done_chunks"]
    else:
        state["done_chunks"] = old
    indexer.write_state(project, state)
    before = local.read_bytes()
    summary = indexer.progress_summary(project)
    assert summary["chunks_done"] == 1 and summary["count_warning"]
    api = server.api_index_state(dict(project=project), None)
    assert api["count_warning"]
    for msg in [summary["message"], api["message"]]:
        assert "55/55" not in msg and "27344" not in msg and "неполные страницы" in msg
    assert local.read_bytes() == before
    result = run(project)
    assert result["total_chunks"] == result["done_chunks"] == 1


@pytest.mark.parametrize("outcome", ["done", "skipped", "empty"])
def test_failed_registry_replace_does_not_count_twice(local, monkeypatch, outcome):
    if outcome == "skipped":
        put(project, "Лесная", first)
        assert run(project)["status"] == "done"
    p = put(project, "Лесная", second)
    if outcome == "empty":
        p.write_text("", encoding="utf8")
    original = Path.replace
    attempts = []

    def interrupted(path, dest):
        if not attempts and dest == local and path.name.endswith(".json.tmp"):
            state = json.loads(path.read_bytes())
            if state.get("files", {}).get(second, {}).get("status") == outcome:
                attempts.append(state["done_files"])
                raise OSError("Имитируем недоступность файла состояния")
        return original(path, dest)

    monkeypatch.setattr(Path, "replace", interrupted)
    state = run(project)
    assert attempts and state["status"] == "error"
    assert state["files"][second]["status"] == outcome
    assert state["done_files"] == attempts[0] <= state["total_files"]
    assert p.exists()
    assert indexer.progress_summary(project)["percent"] <= 100
    if outcome == "empty":
        put(project, "Лесная", second)
    result = run(project)
    assert result["status"] == "done"
    assert result["total_chunks"] == result["done_chunks"] == 1
    assert result["files"][second]["status"] == ("skipped" if outcome == "skipped" else "done")


def test_do_not_conceal_difference_or_missing_file():
    state = dict(status="done", files={"А": dict(status="done", chunks=1)}, total_chunks=2,
                 done_chunks=2, total_files=2, done_files=1, registry_mismatch=dict(missing=["Б"]))
    saved = deepcopy(state)
    view = indexer.display_counts(state)
    assert state == saved and view["count_warning"]
    assert view["registry_chunks"] == 1 and view["total_chunks"] == 2
    indexer._finish_counts(state, 0)
    assert state["total_files"] == state["total_chunks"] == 2
    assert state["done_files"] == 1


@pytest.mark.parametrize("background", [False, True])
def test_interrupted_without_input(local, background):
    indexer.write_state(project, dict(status="paused", current_file=second, files={}, pid=0))
    if background:
        indexer.start_background(project)
    else:
        run(project)
    st = indexer.read_state(project)
    assert st["status"] == "paused" and st["current_file"] == second


@pytest.mark.parametrize("damaged", [None, "1", True, -1])
def test_bad_count_prevents_upload(local, damaged):
    put(project, "Лесная")
    state = run(project)
    state["total_chunks"] = damaged
    indexer.write_state(project, state)
    p = put(project, "Дачная", second)
    result = run(project)
    assert result["status"] == "error" and p.exists() and second not in result["files"]
    assert result["files"] == state["files"]
    assert result["total_chunks"] == damaged


@pytest.mark.parametrize("drop", [False, True])
def test_missing_or_zero_chunk_count(local, drop):
    put(project, "Лесная")
    state = run(project)
    if drop:
        del state["total_chunks"]
    else:
        state["total_chunks"] = 0
    indexer.write_state(project, state)
    p = put(project, "Дачная", second)
    result = run(project)
    assert result["status"] == "paused" and p.exists() and second not in result["files"]
    assert indexer.display_counts(result)["count_warning"]


@pytest.mark.parametrize("status", ["paused", "error", "running"])
def test_other_input_keeps_unfinished_file_visible(local, status):
    indexer.write_state(project, dict(status=status, current_file=second, files={}, pid=0))
    put(project, "Лесная")
    result = run(project)
    assert result["files"][second]["status"] == "error"
    assert result["done_files"] == 1 and result["total_files"] == 2


def test_conflict_after_missing_record(local):
    put(project, "Лесная")
    put(project, "Дачная", second)
    state = run(project)
    assert state["total_chunks"] == 2
    del state["files"][second]
    indexer.write_state(project, state)
    for street in ("Лесная с изменением", "Лесная"):
        put(project, street)
        st = run(project)
        assert st["total_chunks"] == 2 and st["status"] == "paused"
        assert indexer.display_counts(st)["count_warning"]
        assert second not in st["files"]


@pytest.mark.parametrize("value", [None, 0, "1", True, -2, 1.0])
def test_unconfirmed_legacy_file_keeps_original(local, monkeypatch, value):
    p = put(project, "Лесная")
    state = run(project)
    if value is None:
        del state["files"][first]["chunks"]
    else:
        state["files"][first]["chunks"] = value
    state["total_chunks"] = 0
    indexer.write_state(project, state)
    assert server.api_index_state(dict(project=project), None)["count_warning"]
    before = p.read_bytes()
    factory = helper["_cfg"]

    def discard(dim):
        cfg = factory(dim)
        cfg.set("storage.keep_sources", False)
        return cfg

    monkeypatch.setitem(run.__globals__, "_cfg", discard)
    result = run(project)
    assert result["status"] == "paused" and p.read_bytes() == before
    assert indexer.display_counts(result)["count_warning"]
    assert result["files"] == state["files"] and "сохранены" in result["message"]


@pytest.mark.parametrize("name", [first, second])
def test_imported_duplicate_is_not_an_owner(local, monkeypatch, name):
    from pmoos.index import registry_sync
    p = put(project, "Лесная", name)
    sha = indexer._file_sha256(p)
    state = dict(zip_registry=dict(files={
        first: dict(status="done", chunks=1, raw_sha=sha),
        second: dict(status="skipped", chunks=0, raw_sha=sha),
    }))
    registry_sync.reconcile(state, {})
    assert set(state["files"]) == {second} and indexer._raw_sha_owner(state, sha) == ""
    indexer.write_state(project, state)
    factory = helper["_cfg"]

    def discard(dim):
        cfg = factory(dim)
        cfg.set("storage.keep_sources", False)
        return cfg

    monkeypatch.setitem(run.__globals__, "_cfg", discard)
    result = run(project)
    assert result["status"] == "done"
    assert result["files"][name]["status"] == "done" and result["total_chunks"] == 1
    assert indexer._raw_sha_owner(result, sha) == name
    from pmoos.index.vectorstore import VectorStore
    store = VectorStore(factory(), 8)
    try:
        assert store.count(project) == 1
    finally:
        store.close()


@pytest.mark.parametrize("mixed", [False, True])
def test_unverified_store_never_cleans_repeated_original(local, monkeypatch, mixed):
    p = put(project, "Лесная")
    sha = indexer._file_sha256(p)
    state = dict(status="done", files={first: dict(status="done", chunks=1, raw_sha=sha)},
                 total_files=1, done_files=1, total_chunks=1, done_chunks=1)
    indexer.write_state(project, state)
    files = [p]
    if mixed:
        files.append(put(project, "Дачная", second))
    factory = helper["_cfg"]

    def discard(dim):
        cfg = factory(dim)
        cfg.set("storage.keep_sources", False)
        return cfg

    monkeypatch.setitem(run.__globals__, "_cfg", discard)
    result = run(project)
    assert result["status"] == "paused" and all(path.exists() for path in files)
    assert "сохранены" in result["message"]
