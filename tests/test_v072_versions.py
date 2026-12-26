"""После индексации временные оригиналы могут быть удалены или догружены лишь частично."""
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.gui import server
from pmoos.paths import project_paths
from pmoos.projects import register_project
from pmoos.versioning import versions


FILES = ("ПЗ.pdf", "ПЗ_корр.pdf", "ИЭИ.pdf")
REMAINS = [
    pytest.param((), id="empty"),
    pytest.param(("ПЗ_корр.pdf",), id="inactive-only"),
    pytest.param(("ПЗ.pdf", "ПЗ_корр.pdf"), id="missing-whole-group"),
    pytest.param(("ПЗ.pdf", "ПЗ_изм2.pdf"), id="partial-plus-new-edition"),
    pytest.param(("Смета.pdf",), id="new-file-only"),
]


def snapshot(path):
    return path.read_bytes(), path.stat().st_mtime_ns


@pytest.fixture
def indexed(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    project = "Учебный проект редакций"
    register_project(project)
    paths = project_paths(project)
    up = paths["uploads"]
    assert up.resolve().is_relative_to(tmp_path.resolve())
    up.mkdir(parents=True, exist_ok=True)
    for name in FILES:
        (up / name).write_bytes(name.encode())
    paths["inventory"].write_text("{}", encoding="utf-8")
    group, = [g for g in server.api_versions({"project": project}, None)["groups"] if g["multi"]]
    assert [v["file"] for v in group["versions"] if v["is_current"]] == ["ПЗ_корр.pdf"]
    server.api_version_set({}, dict(project=project, group=group["key"], file="ПЗ.pdf"))
    files = {f: dict(status="done", chunks=1, section="PZ" if f.startswith("ПЗ") else "IEI")
             for f in FILES}
    paths["index_state"].write_text(json.dumps(dict(status="done", files=files, done_chunks=len(files))),
                                    encoding="utf-8")
    assert versions.inactive_files(project) == {"ПЗ_корр.pdf"}
    vp = paths["versions"]
    earlier = vp.stat().st_mtime_ns - 30_000_000_000
    os.utime(vp, ns=(earlier, earlier))
    return SimpleNamespace(project=project, key=group["key"], uploads=up, path=vp,
                           index=paths["index_state"], data=json.loads(vp.read_text("utf-8")))


def leave_only(indexed, remaining):
    for name in FILES:
        if name not in remaining:
            (indexed.uploads / name).unlink()
    for name in set(remaining).difference(FILES):
        (indexed.uploads / name).write_bytes(b"new")


def track_writes(monkeypatch, path):
    # В прежней реализации файл могли перезаписать, затем восстановить байты и mtime.
    calls = []
    original_open = Path.open
    original_replace = os.replace

    def watch_open(self, mode="r", *args, **kwargs):
        if self == path and any(flag in mode for flag in "wax+"):
            calls.append(mode)
        return original_open(self, mode, *args, **kwargs)

    def watch_replace(src, dst, *args, **kwargs):
        if Path(dst) == path:
            calls.append("replace")
        return original_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(Path, "open", watch_open)
    monkeypatch.setattr(os, "replace", watch_replace)
    return calls


@pytest.mark.parametrize("remaining", REMAINS)
def test_open_indexed_project_does_not_replace_saved_groups(indexed, remaining, monkeypatch):
    leave_only(indexed, remaining)
    before = snapshot(indexed.path)
    index = snapshot(indexed.index)
    writes = track_writes(monkeypatch, indexed.path)
    for _ in range(2):
        view = server.api_versions({"project": indexed.project}, None)
        assert snapshot(indexed.path) == before and not writes
        assert snapshot(indexed.index) == index
        groups = {g["key"]: g["versions"] for g in view["groups"]}
        assert groups == {k: g["versions"] for k, g in indexed.data["groups"].items()}
        assert [v["file"] for v in groups[indexed.key] if v["is_current"]] == ["ПЗ.pdf"]
        assert set(view["inactive"]) == versions.inactive_files(indexed.project) == {"ПЗ_корр.pdf"}


@pytest.mark.parametrize("remaining", REMAINS)
def test_analyze_incomplete_uploads_preserves_manual_choice_and_file(indexed, remaining, monkeypatch):
    leave_only(indexed, remaining)
    before = snapshot(indexed.path)
    writes = track_writes(monkeypatch, indexed.path)
    data = versions.analyze_versions(indexed.project)
    assert snapshot(indexed.path) == before and not writes
    assert data["groups"] == indexed.data["groups"]
    assert data["groups"][indexed.key]["current_file"] == "ПЗ.pdf"
    assert versions.inactive_files(indexed.project) == {"ПЗ_корр.pdf"}


def test_manual_switch_stays_available_after_upload_cleanup(indexed):
    leave_only(indexed, ())
    server.api_versions({"project": indexed.project}, None)
    server.api_version_set({}, dict(project=indexed.project, group=indexed.key, file="ПЗ_корр.pdf"))
    chosen = snapshot(indexed.path)
    view = server.api_versions({"project": indexed.project}, None)
    assert snapshot(indexed.path) == chosen
    assert set(view["inactive"]) == versions.inactive_files(indexed.project) == {"ПЗ.pdf"}
    group, = [g for g in view["groups"] if g["key"] == indexed.key]
    assert [v["file"] for v in group["versions"] if v["is_current"]] == ["ПЗ_корр.pdf"]


def test_index_without_inventory_or_uploads_still_shows_saved_groups(indexed, monkeypatch):
    leave_only(indexed, ())
    indexed.uploads.rmdir()
    project_paths(indexed.project)["inventory"].unlink()
    before = snapshot(indexed.path)
    writes = track_writes(monkeypatch, indexed.path)
    view = server.api_versions({"project": indexed.project}, None)
    assert {g["key"] for g in view["groups"]} == set(indexed.data["groups"])
    assert set(view["inactive"]) == {"ПЗ_корр.pdf"}
    assert versions.analyze_versions(indexed.project)["groups"] == indexed.data["groups"]
    assert snapshot(indexed.path) == before and not writes


def test_open_does_not_promote_pending_upload_over_complete_index(indexed, monkeypatch):
    (indexed.uploads / "ПЗ_изм2.pdf").write_bytes(b"not indexed yet")
    before = snapshot(indexed.path)
    writes = track_writes(monkeypatch, indexed.path)
    view = server.api_versions({"project": indexed.project}, None)
    assert snapshot(indexed.path) == before and not writes
    assert {v["file"] for g in view["groups"] for v in g["versions"]} == set(FILES)
    assert set(view["inactive"]) == versions.inactive_files(indexed.project) == {"ПЗ_корр.pdf"}



def test_after_indexing_new_file_update_only_complete_groups(indexed):
    new = "ПЗ_изм2.pdf"
    state = json.loads(indexed.index.read_text("utf-8"))
    state["files"][new] = dict(state["files"][FILES[0]])
    indexed.index.write_text(json.dumps(state), encoding="utf-8")
    before = snapshot(indexed.path)
    q = {"project": indexed.project}
    assert server.api_versions(q, None)["warnings"]
    assert snapshot(indexed.path) == before
    (indexed.uploads / new).write_bytes(b"indexed")
    view = server.api_versions(q, None)
    assert {v["file"] for g in view["groups"] for v in g["versions"]} == set(FILES) | {new}
    assert new not in view["inactive"]
    assert set(view["inactive"]) == set(FILES[:2])


def test_registry_with_bom_keeps_excluded_and_supports_manual_change(indexed):
    indexed.path.write_text(json.dumps(indexed.data), encoding="utf-8-sig")
    before = snapshot(indexed.path)
    assert server.api_versions({"project": indexed.project}, None)["inactive"] == [FILES[1]]
    assert snapshot(indexed.path) == before
    versions.set_current_version(indexed.project, indexed.key, FILES[1])
    assert versions.inactive_files(indexed.project) == {FILES[0]}


@pytest.mark.parametrize("lost", [True, False])
def test_never_rebuild_lost_decision_silently(indexed, lost):
    if lost:
        indexed.path.unlink()
    else:
        indexed.path.write_text('{"groups":{}}', encoding="utf-8")
    view = server.api_versions({"project": indexed.project}, None)
    assert view["warnings"] and not view["groups"]
    assert indexed.path.exists() == (not lost)
