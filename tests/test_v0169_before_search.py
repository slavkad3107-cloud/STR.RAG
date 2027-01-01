"""Проверка редакций сразу после индексации, до построения BM25."""
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.index import index_audit as audit
from pmoos.paths import project_dir
from pmoos.projects import register_project
from pmoos.versioning import recovery

audit_cases = runpy.run_path(str(Path(__file__).with_name("test_v0161_index_audit.py")))
fx, project, volume = (audit_cases[k] for k in ("fx", "project", "volume"))
read, write, tree = (audit_cases[k] for k in ("read", "write", "tree"))


@pytest.fixture
def ready(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project(project)
    fx["_put"](project, fx["OLD"])
    fx["_put"](project, fx["NEW"], "Том 6.2.txt")
    assert fx["_run"](project)["status"] == "done"
    root = project_dir(project)
    # Новая индексация создаёт корпус сразу. Воспроизводим старый проект
    # без него и по-прежнему проверяем режим чтения без записи на диск.
    cache = root / "bm25_corpus.pkl"
    assert cache.is_file()
    cache.unlink()
    assert not cache.exists()
    assert not (root/"versions.json").exists()
    return root


def inspect():
    return server.api_version_recovery({}, dict(project=project, action="inspect"))


def restore(view, **kwargs):
    body = dict(project=project, action="apply", stamp=view["stamp"], selections={},
                confirm=True, note="Титулы и номера томов сверены.")
    return server.api_version_recovery({}, dict(body, **kwargs))


def test_read_only_and_confirm(ready, tmp_path, monkeypatch):
    before = tree(tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(Path, "mkdir", lambda *_a, **_kw: pytest.fail("Проверка создаёт папки"))
        view = inspect()
        assert view["available"] and view["verified"] == view["files"] == 2, view
        assert view["notices"] and "без кэша" in view["notices"][0]
        assert inspect() == view
        report = audit.inspect_project(project)
        assert report["status"] == "checked" and report["verified"] == 2, report
        assert report["vectors"]["local_text"] is True
    assert tree(tmp_path) == before
    for changes in (dict(confirm=False), dict(note=""), dict(stamp=""), dict(selections={"1": volume})):
        with pytest.raises(ValueError):
            restore(view, **changes)
    assert not (ready/"versions.json").exists()
    assert not (ready/"versions_history").exists()
    result = restore(view)
    assert result["ok"] and result["files"] == result["groups"] == 2 and not result["inactive"]
    assert read(ready/result["backup"]/"review.json") == view
    assert not inspect()["available"]
    with pytest.raises(ValueError):
        restore(view)
    assert not (ready/"bm25_corpus.pkl").exists()
    after = tree(tmp_path)
    # При явном подтверждении общий замок индексатора записывает PID и время.
    assert not [k for k, v in before.items() if v[1] is not None and after.get(k) != v
                and k != Path("qdrant/.reindex.lock")]


@pytest.mark.parametrize("target", ["db", "meta", "-journal", "-wal", "-shm", "cache", "upload",
                                    "project", "section", "raw_sha", "doc_sha", "chunks", "sig", "generation"])
def test_stale_review(ready, target):
    view = inspect()
    _, meta, db, _ = audit._storage(ready, project)
    if target == "meta":
        meta.write_bytes(meta.read_bytes()+b"\n")
    elif target == "db":
        # Даже если SQLite вернёт те же записи, изменён снимок, представленный специалисту.
        db.write_bytes(db.read_bytes()+b"\x00")
    elif target.startswith("-"):
        db.with_name(db.name+target).write_bytes(b"busy")
    elif target == "cache":
        (ready/"bm25_corpus.pkl").write_bytes(b"?")
    elif target == "upload":
        fx["_put"](project, "Другая редакция")
    elif target == "sig":
        path = ready/"content_sigs.json"
        data = read(path)
        data[volume]["raw_sha"] = "0"*64
        write(path, data)
        assert not inspect()["available"]
    else:
        path = ready/"index_state.json"
        data = read(path)
        if target == "project":
            data["project"] = "Чужой"
        elif target == "generation":
            data["index_generation"] = "новая"
        else:
            data["files"][volume][target] = {"section": "Другое", "chunks": 0}.get(target, "1"*64)
        write(path, data)
    with pytest.raises((ValueError, RuntimeError)):
        restore(view)
    assert not (ready/"versions.json").exists() and not (ready/"versions_history").exists()


@pytest.mark.parametrize("field,value", [
    ("zip_registry", {}), ("registry_lost", True), ("imported_without_base", True),
    ("edition_conflict", [volume]), ("status", "running"), ("state_broken", True),
    ("registry_mismatch", {"missing": [volume]}), ("registry_mismatch", {"changed": [[volume, 3, 5]]}),
    ("registry_mismatch", {"extra": [volume]}),
])
def test_pending_import(ready, field, value):
    path = ready/"index_state.json"
    write(path, dict(read(path), **{field: value}))
    with pytest.raises((ValueError, RuntimeError)):
        inspect()
    assert not (ready/"versions.json").exists()


def test_broken_cache_is_not_skipped(ready):
    (ready/"bm25_corpus.pkl").write_bytes(b"broken")
    with pytest.raises(ValueError, match="повреждён"):
        inspect()
    assert audit.inspect_project(project)["status"] != "checked"


def test_storage_changed_during_check(ready, monkeypatch):
    read_points = audit._read_points
    _, meta, _, _ = audit._storage(ready, project)

    def replace(*args):
        result = read_points(*args)
        meta.write_bytes(meta.read_bytes()+b"\n")
        return result

    monkeypatch.setattr(audit, "_read_points", replace)
    with pytest.raises(ValueError, match=recovery.STALE):
        inspect()


def test_local_source_not_used_for_server(ready, tmp_path):
    (tmp_path/"config.yaml").write_text("qdrant:\n  mode: server\n", encoding="utf-8")
    before = tree(tmp_path)
    with pytest.raises(ValueError, match="локальной"):
        inspect()
    assert tree(tmp_path) == before


@pytest.mark.parametrize("stage", ["inspect", "apply"])
def test_valid_cache_with_substituted_collection(ready, stage):
    fx["_verify"](project, fx["OLD"])
    view = inspect()
    assert view["available"]
    _, meta, db, _ = audit._storage(ready, project)
    if stage == "apply":
        meta.write_bytes(meta.read_bytes()+b"\n")
        with pytest.raises(ValueError):
            restore(view)
    else:
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(str(db))) as con:
            con.execute("DELETE FROM points WHERE rowid=(SELECT min(rowid) FROM points)")
            con.commit()
        with pytest.raises(ValueError):
            inspect()
    assert not (ready/"versions.json").exists()


@pytest.mark.parametrize("when", ["temporary", "retry"])
@pytest.mark.parametrize("part", ["meta", "versions", "backup", "review", "temp", "index"])
def test_last_check_at_publication(ready, monkeypatch, when, part):
    view = inspect()
    _, meta, _, _ = audit._storage(ready, project)
    path = ready/"versions.json"
    written = Path.write_text
    replace = Path.replace
    events = []

    def change(temp):
        folder, = (ready/"versions_history").iterdir()
        target = {"meta": meta, "versions": path, "backup": folder/"versions.after.json",
                  "review": folder/"review.json", "temp": temp, "index": ready/"index_state.json"}[part]
        events.append(target.name)
        target.write_bytes(b'{"other":true}')

    def save(tmp, *args, **kwargs):
        result = written(tmp, *args, **kwargs)
        if when == "temporary" and tmp.name.startswith(".versions-"):
            change(tmp)
        return result

    def publish(tmp, target):
        if when == "retry" and target == path and not events:
            change(tmp)
            raise PermissionError("Занят")
        return replace(tmp, target)

    monkeypatch.setattr(Path, "write_text", save)
    monkeypatch.setattr(Path, "replace", publish)
    with pytest.raises((ValueError, RuntimeError)):
        restore(view)
    assert len(events) == 1
    if part == "versions":
        assert path.read_bytes() == b'{"other":true}'
    else:
        assert not path.exists()
    assert not list(ready.glob(".versions-*"))
