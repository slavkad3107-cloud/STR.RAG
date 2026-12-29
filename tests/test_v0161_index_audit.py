"""Сверка на локальных копиях. Ни один вызов диагностики не должен создать каталог."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import runpy

import pytest

from pmoos.index import index_audit as audit, vectorstore
from pmoos.paths import project_dir
from pmoos.projects import register_project

fx = runpy.run_path(str(Path(__file__).with_name("test_v063_index_switch.py")))
project, volume = fx["MAIN"], fx["VOLUME"]


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    register_project(project)
    path = fx["_put"](project, fx["OLD"])
    try:
        assert fx["_run"](project)["status"] == "done"
        fx["_verify"](project, fx["OLD"])
        vectorstore._close_all()
        root = project_dir(project)
        entry = dict(file=volume, is_current=True)
        write(root / "versions.json", dict(project=project, groups={"1": dict(current_file=volume, versions=[entry])}))
        yield root, path
    finally:
        vectorstore._close_all()


def tree(path):
    return {p.relative_to(path): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).digest()
                                  if p.is_file() else None) for p in path.rglob("*")}


def test_read_only(sample, tmp_path, monkeypatch):
    before = tree(tmp_path)
    with monkeypatch.context() as mp:
        mp.setattr(Path, "mkdir", lambda *_a, **_kw: pytest.fail("Запрошено создание папки"))
        result = audit.inspect_project(project)
    assert result["status"] == "checked", result
    assert result["vectors"]["status"] == "match" and not result["notices"], result
    assert result["files"] == result["verified"] == result["originals"] == 1
    assert tree(tmp_path) == before


def test_empty(tmp_path, monkeypatch):
    profile = tmp_path / "нет профиля"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(profile))
    assert audit.inspect_project(project)["status"] == "unknown"
    assert not profile.exists()


def test_single_check(sample):
    with audit._BUSY:
        assert audit.inspect_project(project)["status"] == "busy"
    assert audit.inspect_project(project)["status"] == "checked"


def test_same_size_and_date(sample):
    _, path = sample
    before = path.stat()
    path.write_bytes(path.read_bytes().replace(fx["OLD"].encode(), "Садовник".encode()))
    assert path.stat().st_size == before.st_size
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    report = audit.inspect_project(project)
    assert report["status"] == "review" and report["originals"] == 0


@pytest.mark.parametrize("filename", ["versions.json", "inventory.json", "index_state.json"])
def test_other_project(sample, filename):
    root, _ = sample
    path = root / filename
    data = read(path) if path.exists() else {}
    write(path, dict(data, project="Другой"))
    assert audit.inspect_project(project)["status"] in ("review", "unknown")


@pytest.mark.parametrize("kind", ["duplicate", "uppercase", "extra", "text", "disabled"])
def test_edition(sample, kind):
    root, _ = sample
    path = root / "versions.json"
    data = read(path)
    group = next(iter(data["groups"].values()))
    row = group["versions"][0]
    if kind == "text":
        row["doc_sha"] = "b" * 64
    elif kind == "disabled":
        row["is_current"] = False
    else:
        other = deepcopy(group)
        name = {"duplicate": volume, "uppercase": volume.upper(), "extra": "Иной.txt"}[kind]
        other["current_file"] = other["versions"][0]["file"] = name
        data["groups"]["extra"] = other
    write(path, data)
    report = audit.inspect_project(project)
    if kind == "disabled":
        assert "Отключён" in str(report["notices"])
    else:
        assert report["status"] == "review", report


@pytest.mark.parametrize("kind", ["empty", "wrong", "no", "different"])
def test_original(sample, kind):
    root, path = sample
    other = root / "corr_sources" / "_orig" / volume
    other.parent.mkdir(parents=True, exist_ok=True)
    if kind == "different":
        other.write_bytes(b"other")
    else:
        path.unlink()
        if kind != "no":
            other.write_bytes(b"" if kind == "empty" else b"old")
    report = audit.inspect_project(project)
    assert report["originals"] == 0
    assert report["rows"][0]["original"] == ("Нет оригинала" if kind == "no" else "Не подтверждён")


@pytest.mark.parametrize("key", ["done_files", "done_chunks"])
def test_legacy(sample, key):
    root, _ = sample
    path = root / "index_state.json"
    data = read(path)
    data[key] = 51
    write(path, data)
    report = audit.inspect_project(project)
    assert report["status"] == "checked" and "51" in str(report["notices"])
    assert report["chunks"] != 51 and read(path)[key] == 51


@pytest.mark.parametrize("key, expected", [("zip_registry", "pending"), ("edition_conflict", "conflict"),
                                            ("registry_lost", "pending"), ("imported_without_base", "pending")])
def test_interrupted(sample, key, expected):
    root, _ = sample
    path = root / "index_state.json"
    write(path, {**read(path), key: {"files": {}} if key == "zip_registry" else [volume]})
    assert audit.inspect_project(project)["status"] == expected


@pytest.mark.parametrize("suffix", ["-wal", "-journal", "-shm", "meta", "sqlite"])
def test_late_change(sample, monkeypatch, suffix):
    root, _ = sample
    _, meta, db, _ = audit._storage(root, project)
    original = audit._vectors

    def change(*args):
        result = original(*args)
        assert result["status"] == "match"
        target = {"meta": meta, "sqlite": db}.get(suffix, db.with_name(db.name+suffix))
        target.write_bytes(b"changed")
        return result

    monkeypatch.setattr(audit, "_vectors", change)
    assert audit.inspect_project(project)["status"] == "unknown"


@pytest.mark.parametrize("file", ["index_state.json", "bm25_corpus.pkl", "versions.json", "content_sigs.json"])
def test_missing_or_damaged(sample, file):
    root, _ = sample
    path = root / file
    path.write_bytes(b"?")
    assert audit.inspect_project(project)["status"] in ("unknown", "review")
    path.unlink()
    report = audit.inspect_project(project)
    assert report["status"] != "checked" or report["notices"]
    assert not path.exists()


@pytest.mark.parametrize("filename", ["versions.json", "inventory.json", "index_state.json"])
@pytest.mark.parametrize("key", ["edition_conflict", "zip_registry"])
def test_foreign_partial_state(sample, key, filename):
    root, _ = sample
    state = root / "index_state.json"
    name = "Чужой.txt"
    data = read(state)
    data.pop("project", None)
    data[key] = {name: "different"} if key == "edition_conflict" else {"files": {name: {}}}
    write(state, data)
    path = root / filename
    write(path, dict(read(path) if path.exists() else {}, project="Другой"))
    result = audit.inspect_project(project)
    assert result["status"] == "unknown" and name not in str(result)


@pytest.mark.parametrize("key", ["done_files", "edition_conflict", "registry_mismatch", "total_chunks"])
def test_invalid_fields_do_not_reveal_paths(sample, key):
    root, _ = sample
    path = root / "index_state.json"
    name = "C:/Другой/Чужой.txt"
    options = dict(done_files=name, edition_conflict={name: "mixed"},
                   registry_mismatch={"missing": [name]}, total_chunks=True)
    write(path, {**read(path), "project": project, key: options[key]})
    result = audit.inspect_project(project)
    assert result["status"] == "unknown" and "Чужой" not in str(result)
