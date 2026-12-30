"""Воспроизведение ошибок переноса на независимых учебных папках."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from pmoos.core import transfer as t

ANSWER = Path("projects/A/answers.json")


@pytest.fixture
def pair(tmp_path, monkeypatch):
    root, folder = tmp_path / "Данные", tmp_path / "Копия & тест !"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.setenv("COMPUTERNAME", "LOCAL")
    for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(t, "_acquire_qdrant", lambda: (type("Lock", (), {"close": lambda s: None})(), ""))
    (root / ANSWER).parent.mkdir(parents=True)
    (root / ANSWER).write_bytes(b"AAAA")
    (root / "projects.json").write_text('{"A":"A"}', encoding="utf-8")
    return root, folder


@pytest.fixture
def uploaded(pair):
    root, folder = pair
    ok, msg = t.sync_out(str(folder))
    assert ok, msg
    return root, folder


def rewrite(path, data):
    when = path.stat().st_mtime_ns
    path.write_bytes(data)
    os.utime(path, ns=(when, when))


@pytest.mark.parametrize("receive", [False, True])
def test_same_size_time(uploaded, receive):
    root, folder = uploaded
    rewrite(root / ANSWER, b"BBBB")
    assert (root / ANSWER).stat().st_mtime_ns == (folder / ANSWER).stat().st_mtime_ns
    ok, msg = (t.sync_in if receive else t.sync_out)(str(folder), force=True)
    assert ok, msg
    assert (root / ANSWER).read_bytes() == (folder / ANSWER).read_bytes() == (b"AAAA" if receive else b"BBBB")
    if receive:
        assert (t._backup_dir() / ANSWER).read_bytes() == b"BBBB"


@pytest.mark.parametrize("when", [None, 1, 30, 61])
@pytest.mark.parametrize("action", ["edit", "delete", "add"])
def test_prompt_for_changed_project(uploaded, when, action):
    root, folder = uploaded
    path = root / ANSWER
    if action == "edit":
        rewrite(path, b"BBBB")
    elif action == "delete":
        path.unlink()
    else:
        path = path.with_name("second.json")
        path.write_bytes(b"CCCC")
    if when and path.exists():
        stamp = t._man_time(t._read_json(root / t.LAST_NAME)).timestamp() + when
        os.utime(path, (stamp, stamp))
    preview = t.sync_in_preview(str(folder))
    assert preview["needs_confirm"] and path.name in preview["text"]
    ok, msg = t.sync_in(str(folder))
    assert not ok and msg.startswith(t.NEED_CONFIRM)


@pytest.mark.parametrize(
    "bad",
    [
        "size",
        "bytes",
        "names",
        "split",
        "swap",
        "missing",
        "invalid",
        "relabel",
        "empty",
        "float",
        "bad_id",
        "digest",
        "stripped",
        "schema",
        "version",
        "time",
        "host",
    ],
)
def test_mixed_or_invalid_never_installed(uploaded, monkeypatch, bad):
    root, folder = uploaded
    path = folder / t.MANIFEST_NAME
    man = t._read_json(path)
    if bad == "size":
        (folder / ANSWER).write_bytes(b"XX")
    elif bad == "bytes":
        rewrite(folder / ANSWER, b"BBBB")
    elif bad == "names":
        (folder / ANSWER).rename(folder / ANSWER.with_name("new.json"))
    elif bad == "split":
        (folder / ANSWER).write_bytes(b"XX")
        (folder / "projects.json").write_bytes((folder / "projects.json").read_bytes() + b"  ")
    elif bad == "swap":
        a, b = folder / ANSWER, folder / "projects.json"
        left, right = a.read_bytes(), b.read_bytes()
        a.write_bytes(right)
        b.write_bytes(left)
    elif bad == "missing":
        path.unlink()
    elif bad == "invalid":
        path.write_bytes(b"[")
    else:
        if bad == "stripped":
            man.pop("content_sha256")
            man.pop("schema")
        elif bad == "empty":
            man = []
        else:
            man.update(
                {
                    "float": {"files": 2.0},
                    "bad_id": {"id": False},
                    "relabel": {"files": "x"},
                    "digest": {"content_sha256": "a" * 64},
                    "schema": {"schema": 2.0},
                    "version": {"version": None},
                    "time": {"time": []},
                    "host": {"host": {}},
                }[bad]
            )
        path.write_text(json.dumps(man), encoding="utf-8")
    monkeypatch.setattr(t, "_robocopy", lambda *a: pytest.fail("Замена не должна начаться"))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("Ошибка должна предшествовать вопросу"))
    assert not t.sync_in(str(folder), force=True)[0]
    assert t.main(["in", str(folder)]) == 1
    assert (root / ANSWER).read_bytes() == b"AAAA"
    assert not t._backup_dir().exists()


@pytest.mark.parametrize("v", ["0.47.0", "0.61.0", "0.62.0", "0.189.0"])
def test_legacy_warning(uploaded, v):
    root, folder = uploaded
    path = folder / t.MANIFEST_NAME
    man = t._read_json(path)
    man.pop("content_sha256")
    man.pop("schema")
    if v in ("0.47.0", "0.61.0"):
        man.pop("id")
        (folder / "_trash").mkdir()
        (folder / "_trash" / "ignored").write_bytes(b"_")
        man["files"], man["bytes"] = t._measure(folder, legacy=True)
    man["version"] = v
    path.write_text(json.dumps(man), encoding="utf-8")
    assert "нет контрольных сумм" in t.sync_in_preview(str(folder))["text"]
    ok, msg = t.sync_in(str(folder))
    assert ok and "нет контрольных сумм" in msg
    assert not (root / "_trash").exists()


@pytest.mark.parametrize(
    "name", [".backup", ".backups", ".backups/Обмен", ".backup/Обмен", "", "/projects", "/../Данные/ответы"]
)
def test_overlap_excluded(pair, name):
    root, folder = pair
    for op in (t.sync_in, t.sync_out):
        assert not op(str(root) + name, force=True)[0]
        assert not op(str(root.parent), force=True)[0]
    assert (root / ANSWER).read_bytes() == b"AAAA"


@pytest.mark.parametrize("marker", [t.INFO_NAME, t.MANIFEST_NAME, "projects.json"])
def test_unrelated_folder(pair, marker):
    root, folder = pair
    (folder / "projects").mkdir(parents=True)
    (folder / marker).write_bytes(b"{}")
    (folder / "report").write_bytes(b"safe")
    ok, msg = t.sync_out(str(folder), force=True)
    assert not ok and "не пустая" in msg
    assert (folder / "report").read_bytes() == b"safe"


@pytest.mark.parametrize("location", ["root", "folder"])
def test_linked_files_refused(uploaded, location):
    root, folder = uploaded
    outside = root.parent / "important"
    outside.write_bytes(b"safe")
    os.link(outside, (root if location == "root" else folder) / "note")
    for op in (t.sync_in, t.sync_out):
        assert not op(str(folder), force=True)[0]
    assert outside.read_bytes() == b"safe"


@pytest.mark.parametrize("direction", ["out", "in"])
@pytest.mark.parametrize("change", ["stamp", "copy", "local"])
@pytest.mark.parametrize("when", ["dialog", "checkpoint"])
def test_accept_only_what_user_saw(uploaded, monkeypatch, direction, change, when):
    root, folder = uploaded

    def alter():
        if change == "stamp":
            path = folder / t.MANIFEST_NAME
            path.write_text(json.dumps(dict(t._read_json(path), id="newer")), encoding="utf-8")
        else:
            rewrite((root if change == "local" else folder) / ANSWER, b"BBBB")

    def confirm(*_):
        if when == "dialog":
            alter()
        return "да"

    if when == "checkpoint":
        monkeypatch.setattr(t, "_checkpoint_sqlite", alter)
    monkeypatch.setattr("builtins.input", confirm)
    assert t.main([direction, str(folder)]) == 1
    assert (root / ANSWER).read_bytes() == (b"BBBB" if change == "local" else b"AAAA")
    assert (folder / ANSWER).read_bytes() == (b"BBBB" if change == "copy" else b"AAAA")
    assert (folder / t.MANIFEST_NAME).exists()


@pytest.mark.parametrize("target", ["backup", "installed", "source", "header", "local"])
def test_false_success_preserves_previous(uploaded, monkeypatch, target):
    root, folder = uploaded
    rewrite(root / ANSWER, b"1111")
    assert t.sync_in(str(folder), force=True)[0]
    saved = t._backup_dir()
    rewrite(root / ANSWER, b"2222")
    copy = t._robocopy

    def fake(source, dest):
        ok, msg = copy(source, dest)
        if source == root:
            if target == "backup":
                (dest / ANSWER).write_bytes(b"partial")
            if target == "local":
                rewrite(root / ANSWER, b"3333")
        if source == folder:
            if target == "installed":
                (root / ANSWER).write_bytes(b"partial")
            if target == "source":
                rewrite(folder / ANSWER, b"CCCC")
            if target == "header":
                (folder / t.MANIFEST_NAME).write_text("{}")
        return ok, msg

    monkeypatch.setattr(t, "_robocopy", fake)
    ok, msg = t.sync_in(str(folder), force=True)
    assert not ok
    if target in {"installed", "source", "header"}:
        assert "ВОССТАНОВЛЕНА" in msg
    assert (root / ANSWER).read_bytes() == (b"3333" if target == "local" else b"2222")
    assert (saved / ANSWER).read_bytes() == b"1111"


@pytest.mark.parametrize("target", ["source", "dest"])
def test_partial_upload_does_not_publish_manifest(uploaded, monkeypatch, target):
    root, folder = uploaded
    copy = t._robocopy

    def fake(source, dest):
        ok, msg = copy(source, dest)
        ((source if target == "source" else dest) / ANSWER).write_bytes(b"partial")
        return ok, msg

    monkeypatch.setattr(t, "_robocopy", fake)
    assert not t.sync_out(str(folder), force=True)[0]
    assert not (folder / t.MANIFEST_NAME).exists()
    assert not t.sync_in(str(folder), force=True)[0]
    monkeypatch.setattr(t, "_robocopy", copy)
    assert t.sync_out(str(folder))[0]


def test_preserve_other_folders(uploaded):
    root, folder = uploaded
    base = root.with_name(root.name + t.BACKUPS_SUFFIX)
    paths = [base / "Мои файлы", base / "2026-03-21_00-00-00", root.with_name(root.name + t.BACKUP_SUFFIX)]
    for p in paths:
        p.mkdir(parents=True)
        (p / "file").write_bytes(b"user")
    assert t.sync_in(str(folder), force=True)[0]
    assert t._backup_dir() not in paths
    assert all((p / "file").read_bytes() == b"user" for p in paths)


@pytest.mark.parametrize("version", ["0.62.0", "0.189.0"])
def test_missing_project_not_compensated_by_trash(uploaded, version):
    root, folder = uploaded
    path = folder / t.MANIFEST_NAME
    man = t._read_json(path)
    man.pop("content_sha256")
    man.pop("schema")
    man["version"] = version
    path.write_text(json.dumps(man), encoding="utf-8")
    (folder / "_trash").mkdir()
    (folder / ANSWER).rename(folder / "_trash" / "answer")
    assert not t.sync_in(str(folder), force=True)[0]
    assert (root / ANSWER).read_bytes() == b"AAAA"


def test_includes_corrections_excludes_temp_files(pair):
    root, folder = pair
    doc = ANSWER.parent / "corr_sources/_orig/Документ.docx"
    (root / doc).parent.mkdir(parents=True)
    (root / doc).write_bytes(b"sample")
    for item in ["venv", "_answer_input", "projects/A/tmp_uploads", "models", "pip-cache"]:
        (root / item).mkdir(parents=True)
        (root / item / "local").write_bytes(b"keep")
    assert t.sync_out(str(folder))[0]
    assert (folder / doc).read_bytes() == b"sample"
    assert not list(folder.rglob("local"))
    assert t.sync_in(str(folder), force=True)[0]
    assert len(list(root.rglob("local"))) == 5


@pytest.mark.parametrize("user", ["n", "да", ""])
def test_local_path_and_privacy(pair, monkeypatch, user, capsys):
    root, folder = pair
    (root / ".env").write_bytes(b"private-sample")
    inputs = iter(['"' + str(folder) + '"', user])
    monkeypatch.setattr("builtins.input", lambda *args: next(inputs))
    assert t.main(["out"]) == (0 if user == "да" else 2)
    visible = capsys.readouterr().out
    assert str(root) in visible and str(folder) in visible and ".env" in visible
    assert "private-sample" not in visible
    if user == "да":
        assert (folder / ".env").read_bytes() == b"private-sample"
        assert b"private-sample" not in (folder / t.MANIFEST_NAME).read_bytes()
        assert b"private-sample" not in (root / t.LAST_NAME).read_bytes()
    else:
        assert not folder.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Командные файлы Windows")
@pytest.mark.parametrize(
    "mode,command,answer,rc",
    [
        ("out", "normal", "N", 2),
        ("out", "extra", "Y", 1),
        ("out", "input", "Y", 0),
        ("in", "normal", "N", 2),
        ("in", "missing", "Y", 1),
        ("in", "normal", "Y", 0),
    ],
)
def test_windows_commands(uploaded, mode, command, answer, rc):
    root, folder = uploaded
    file = "база_в_облако.bat" if mode == "out" else "база_из_облака.bat"
    cwd = Path(__file__).resolve().parents[1]
    rewrite(root / ANSWER, b"BBBB")
    args = str(folder) if command != "missing" else str(folder.parent / "Новая")
    text = f'{file} "{args}"'
    if command == "extra":
        text += ' "extra"'
    if command == "input":
        text = file
        answer = f'"{folder}"\n' + answer
    env = dict(os.environ, STRRAG_NO_PAUSE="1", STRRAG_PYTHON=sys.executable, PYTHONIOENCODING="utf8")
    done = subprocess.run(
        f'cmd.exe /d /v:off /s /c "{text}"',
        cwd=cwd,
        env=env,
        input=(answer + "\n").encode(),
        capture_output=True,
        timeout=60,
    )
    assert done.returncode == rc, (
        done.stdout.decode("utf8", "replace"),
        done.stderr.decode("utf8", "replace"),
    )
    assert (root / ANSWER).read_bytes() == (b"AAAA" if not rc and mode == "in" else b"BBBB")
    assert (folder / ANSWER).read_bytes() == (b"BBBB" if not rc and mode == "out" else b"AAAA")


def test_changed_during_generation(uploaded, monkeypatch):
    from pmoos.pipeline import input_recovery as ir

    root, folder = uploaded
    rewrite(root / ANSWER, b"BBBB")
    before = ir.generation(root)
    real = ir.new_generation

    def race(*args):
        result = real(*args)
        if len(args) == 1:
            rewrite(root / ANSWER, b"CCCC")
        return result

    monkeypatch.setattr(ir, "new_generation", race)
    assert not t.sync_in(str(folder), force=True)[0]
    assert (root / ANSWER).read_bytes() == b"CCCC"
    assert ir.generation(root) == before


@pytest.mark.parametrize("reason", ["interrupt", "header", "broken"])
def test_rollback_after_replacement(uploaded, monkeypatch, reason):
    root, folder = uploaded
    rewrite(root / ANSWER, b"1111")
    assert t.sync_in(str(folder), force=True)[0]
    saved = t._backup_dir()
    rewrite(root / ANSWER, b"2222")
    real = t._robocopy

    def fail(source, dest):
        result = real(source, dest)
        if source == folder:
            if reason == "interrupt":
                raise KeyboardInterrupt
            if reason == "header":
                (folder / t.MANIFEST_NAME).write_text("{}")
            if reason == "broken":
                return False, "read failed"
        return result

    monkeypatch.setattr(t, "_robocopy", fail)
    ok, msg = t.sync_in(str(folder), force=True)
    assert not ok and "ВОССТАНОВЛЕНА" in msg
    assert (root / ANSWER).read_bytes() == b"2222"
    assert t._backup_dir() == saved
    assert list(saved.parent.iterdir()) == [saved]


def test_broken_last(uploaded):
    root, folder = uploaded
    path = root / t.LAST_NAME
    path.write_text(json.dumps(dict(t._read_json(path), project_files={"answers.json": "broken"})))
    assert t.sync_in_preview(str(folder))["needs_confirm"]


def test_repeated_does_not_require_backup_space(uploaded, monkeypatch):
    root, folder = uploaded
    rewrite(root / ANSWER, b"BBBB")
    assert t.sync_in(str(folder), force=True)[0]
    prior = t._backup_dir()
    monkeypatch.setattr(t, "_backup_space_problem", lambda: "disk full")
    ok, msg = t.sync_in(str(folder), force=True)
    assert ok and str(prior) in msg and (prior / ANSWER).read_bytes() == b"BBBB"


def test_reject_empty_registry(uploaded):
    root, folder = uploaded
    (root / ANSWER).unlink()
    (root / "projects.json").write_text("{}")
    assert not t.sync_out(str(folder), force=True)[0]
    assert (folder / ANSWER).read_bytes() == b"AAAA"


def test_inspection_does_not_clean(pair):
    root, folder = pair
    item = root / "projects/draft/versions.json"
    item.parent.mkdir()
    item.write_bytes(b"{}")
    assert t.sync_out(str(folder))[0]
    assert item.exists() and (folder / item.relative_to(root)).read_bytes() == b"{}"


@pytest.mark.parametrize("fallback", [True, False])
def test_unavailable_cloud(pair, monkeypatch, fallback):
    root, folder = pair
    missing = root.parent / "missing"
    monkeypatch.setenv("OneDrive", str(missing))
    if fallback:
        folder.mkdir()
        monkeypatch.setenv("OneDriveConsumer", str(folder))
    assert t.default_dest() == (str(folder / t.SUBDIR) if fallback else "")
    assert not missing.exists()


def test_preserve_personal_data_around_backups(uploaded):
    root, folder = uploaded
    saved = root.with_name(root.name + t.BACKUPS_SUFFIX) / "2000-01-01_09-20-45" / "projects"
    older = root.with_name(root.name + t.BACKUP_SUFFIX) / "projects"
    for path in [saved, older]:
        path.mkdir(parents=True)
        (path / "keep").write_bytes(b"safe")
    rewrite(root / ANSWER, b"BBBB")
    assert t.sync_in(str(folder), force=True)[0]
    for path in [saved, older]:
        assert (path / "keep").read_bytes() == b"safe"
