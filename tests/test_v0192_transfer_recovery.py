"""Проверки восстановления относятся только к отдельным учебным профилям."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from pmoos import paths
from pmoos.core import transfer as t
from pmoos.core import transfer_recovery as r
from pmoos.core import transfer_session as session
from pmoos.core import transfer_snapshot as snap
from scripts import start_checked as launcher

ANSWER = Path("projects/Demo/answers.json")
MARK = "Профиль.txt"
RECEIPT = "_transfer/receiving.json"
PREVIOUS = "1020304050607080"
FOLDER = "_transfer/folder.json"
LAST = '{\r\n "name":"Версия до получения"\r\n}\r\n'
OLD = '{\r\n "folder":"Выбранная папка"\r\n}\r\n'


def put(root, name, value):
    f = root / name
    f.parent.mkdir(exist_ok=True, parents=True)
    f.write_bytes(value.encode())
    return f


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / "Рабочая база"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.setenv("STRRAG_NO_MSGBOX", "1")
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1")
    put(root, MARK, "A")
    put(root, "projects.json", '{"Demo":"Demo"}')
    put(root, ANSWER, "первый")
    put(root, "config.yaml", "ai:\n  local_only: true\n")
    put(root, t.LAST_NAME, LAST)
    put(root, FOLDER, OLD)
    put(root, "_answer_input/generation", PREVIOUS)
    return root


def prepare(root):
    backup = root.with_name(root.name + t.BACKUPS_SUFFIX) / "2026-10-12_11-12-13_2"
    source = snap.capture(root)
    for k in source:
        dst = backup / k
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copy2(root / k, dst)
    record = r.begin(root, backup, source, PREVIOUS)
    return backup, record


@pytest.fixture
def interrupted(local):
    root = local
    backup, record = prepare(root)
    put(root, ANSWER, "второй")
    put(root, "_answer_input/generation", "a" * 16)
    put(root, FOLDER, '{"pending":true}')
    put(root, t.LAST_NAME, "{}")
    return root, backup, record


def verify(root):
    assert paths.data_root() == root
    assert (root / ANSWER).read_text("utf8") == "первый"
    assert (root / t.LAST_NAME).read_bytes() == LAST.encode()
    assert (root / FOLDER).read_bytes() == OLD.encode()
    assert (root / "_answer_input/generation").read_text() == PREVIOUS
    assert (root / MARK).read_text() == "A"
    assert not r.pending(root)
    assert not session.use_default_key_source()
    launcher.profile_check(root, "A")


@pytest.mark.parametrize(
    "event", ["normal", "check", "server", "session", "out", "in", "command", "unnamed", "answer"]
)
def test_profile_closed(interrupted, event, monkeypatch):
    root, backup, record = interrupted
    dest = root.parent / "Обмен"
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("Профиль ещё нельзя использовать"))
    monkeypatch.setattr(t, "_robocopy", lambda *a: pytest.fail("Запрещено новое копирование"))
    if event == "command":
        assert t.main(["out", str(dest)]) == 1 and t.main(["in"]) == 1
    elif event in ("in", "out"):
        ok, reason = getattr(t, "sync_" + event)(str(dest), force=True)
        assert not ok and "не завершено" in reason
    else:
        with pytest.raises(paths.TransferPending):
            if event == "check":
                launcher.profile_check(root, "A")
            elif event == "server":
                r.on_start(root, False)
            elif event == "unnamed":
                r.on_start(root, True)
            elif event == "session":
                session.settings()
            elif event == "answer":
                paths.project_dir("Demo")
            else:
                paths.data_root()
    assert not dest.exists() and r.pending(root)
    assert (root / ANSWER).read_text("utf8") == "второй"
    assert (backup / ANSWER).read_text("utf8") == "первый"


@pytest.mark.parametrize(
    "issue",
    [
        "absent",
        "bad",
        "old",
        "proof",
        "id",
        "root",
        "extra",
        "torn",
        "lost",
        "path",
        "generation",
        "future",
        "number",
        "other",
        "config",
        "replaced",
        "previous",
        "order",
        "short",
        "settings",
    ],
)
def test_bad_proof_stays_closed(interrupted, issue):
    root, backup, record = interrupted
    receipt = root / RECEIPT
    if issue == "absent":
        (backup / t.LAST_NAME).unlink()
    elif issue == "bad":
        receipt.write_bytes(b"{")
    elif issue == "old":
        put(backup, t.LAST_NAME, json.dumps(dict(backup_digest=record["digest"])))
    elif issue == "proof":
        put(backup, t.LAST_NAME, "[]")
    elif issue == "id":
        put(root, MARK, "B")
    elif issue == "root":
        (root / MARK).unlink()
    elif issue == "extra":
        put(backup, "x", "x")
    elif issue == "torn":
        put(backup, "_transfer/last.json", "{}")
    elif issue == "lost":
        (backup / ANSWER).unlink()
    elif issue == "previous":
        (backup / "_transfer/last.json").unlink()
    elif issue == "config":
        put(backup, "config.yaml", "")
    elif issue == "replaced":
        data = backup / ANSWER
        before = data.stat()
        data.write_bytes("второй".encode())
        os.utime(data, ns=(before.st_atime_ns, before.st_mtime_ns))
    else:
        field, value = {
            "path": ("backup", ".."),
            "generation": ("generation", "x"),
            "future": ("schema", 8),
            "number": ("backup", 9),
            "other": ("profile", ["other"]),
            "order": ("backup", "2027-01-02_11-11-11"),
            "short": ("digest", "0"),
            "settings": ("settings", False),
        }[issue]
        record[field] = value
        receipt.write_text(json.dumps(record), "utf8")
    before = snap.capture(root)
    ok, _ = r.recover(root, lambda x: pytest.fail("Не предлагать неподтверждённую копию"))
    assert not ok and r.pending(root) and snap.capture(root) == before


@pytest.mark.parametrize("value", [None, False, 1, "да", 0, {}, [], True])
def test_explicit_decision_only(interrupted, value):
    root, backup, record = interrupted
    seen = []

    def choose(message):
        seen.append(message)
        return value

    ok, note = r.recover(root, choose)
    assert len(seen) == 1 and str(backup) in seen[0] and str(root) in seen[0]
    assert ok is (value is True)
    if ok:
        verify(root)
        assert "Прервано-" in note
    else:
        assert r.pending(root)
        assert (root / ANSWER).read_text("utf8") == "второй"
        assert not list(backup.parent.glob("Прервано-*"))


@pytest.mark.parametrize("choice", ["n", "Y", "yes", "Д", "да", "y", "", "подтверждаю"])
def test_command_confirmation(interrupted, monkeypatch, choice):
    root, backup, record = interrupted
    monkeypatch.setattr("builtins.input", lambda text: choice)
    yes = choice.lower() in ("yes", "да", "д", "y")
    assert (t.main(["recover"]) == 0) is yes
    assert r.pending(root) is not yes
    if yes:
        verify(root)
        assert t.main(["recover"]) == 1


@pytest.mark.parametrize(
    "what",
    [
        "decline",
        "review",
        "active",
        "writer",
        "full",
        "no_space",
        "input",
        "changed",
        "changed_backup",
        "retry",
        "saved",
        "rollback",
    ],
)
def test_repeat_after_failure(interrupted, monkeypatch, what):
    root, backup, record = interrupted
    real = t._verified_copy

    def fake(a, b, files):
        if (what == "saved" and a == root) or (what == "rollback" and b == root):
            return False, "test"
        ok, reason = real(a, b, files)
        if what == "retry" and b == root:
            raise OSError("test")
        return ok, reason

    def decide(_):
        if what == "changed":
            put(root, "extra", "new")
        if what == "changed_backup":
            put(backup, ANSWER, "changed")
        return what != "decline"

    from contextlib import nullcontext

    with monkeypatch.context() as m:
        if what == "review":
            m.setenv("STRRAG_REVIEW_PROJECT", "Demo")
        if what == "full":
            m.setattr(snap, "atomic_text", lambda *a: (_ for _ in ()).throw(OSError("test")))
        if what == "no_space":
            m.setattr(shutil, "disk_usage", lambda p: type("Stats", (), {"free": 0})())
        if what == "input":
            put(root, "_answer_input/" + PREVIOUS + "a" * 48 + "/31.json", "{}")
        m.setattr(t, "_verified_copy", fake)
        guard = (
            t.application_lock(root)
            if what == "active"
            else (r.writer(root) if what == "writer" and os.name == "nt" else nullcontext())
        )
        with guard:
            ok, note = r.recover(root, decide)
    if what == "input" or (what == "writer" and os.name != "nt"):
        assert ok
        if what == "input":
            assert "_answer_input" in note
    else:
        assert not ok and r.pending(root)
        if what == "changed_backup":
            put(backup, ANSWER, "первый")
        ok, note = r.recover(root, lambda _: True)
        assert ok and "Прервано-" in note
    verify(root)
    assert any(
        (folder / ANSWER).exists() and (folder / ANSWER).read_text("utf8") == "второй"
        for folder in backup.parent.glob("Прервано-*")
    )


def test_select_exact_backup_and_keep_environment(interrupted):
    root, backup, record = interrupted
    newest = backup.with_name("2029-01-02_12-00-00")
    put(newest, ANSWER, "wrong")
    put(root, "models/data", "models")
    put(root, "_answer_input/keep", "abc")
    put(root, "projects/Demo/tmp_uploads/a", "temp")
    (root / "projects.json").unlink()
    ok, note = r.recover(root, lambda _: True)
    assert ok and newest.is_dir()
    verify(root)
    for key, text in [
        ("models/data", "models"),
        ("_answer_input/keep", "abc"),
        ("projects/Demo/tmp_uploads/a", "temp"),
    ]:
        assert (root / key).read_text() == text
    assert not list(backup.parent.glob("Прервано-*/projects.json"))


def test_restore_no_previous_state(local):
    root = local
    (root / FOLDER).unlink()
    (root / t.LAST_NAME).unlink()
    backup, record = prepare(root)
    put(root, FOLDER, "{}")
    put(root, t.LAST_NAME, "{}")
    assert r.recover(root, lambda _: True)[0]
    assert not (root / FOLDER).exists() and not (root / t.LAST_NAME).exists()
    assert not session.use_default_key_source()
    session.remember(root, root.parent, False)
    assert not session.use_default_key_source()


@pytest.mark.parametrize("mode", ["write", "prune", "generation"])
def test_no_success_with_unverified_backup(local, mode):
    root = local
    backup, record = prepare(root)
    before = snap.capture(root)
    if mode == "write":
        put(backup, ANSWER, "другое")
    elif mode == "prune":
        put(root, ANSWER, "другое")
    else:
        put(backup, "_transfer/last.json", "{}")
    with pytest.raises(snap.Incomplete):
        r.finish(root, record, installed=before)
    assert r.pending(root)


@pytest.mark.parametrize("folder", ["_transfer", "_answer_input", "_Transfer", "_ANSWER_INPUT"])
def test_reserved_folders_cannot_be_files(tmp_path, folder):
    put(tmp_path, folder, "x")
    with pytest.raises(snap.Incomplete):
        snap.capture(tmp_path)


def test_refuse_before_reading_any_settings(interrupted):
    root, backup, record = interrupted
    snippet = """import sys,os
sys.path.insert(0,sys.argv[1])
from pmoos.paths import TransferPending
try:
 import pmoos.config
except TransferPending:
 assert not os.environ.get('STRRAG_FROM_PARTIAL')
else:
 raise AssertionError('Данные доступны')
"""
    put(root, ".env", "STRRAG_FROM_PARTIAL=1")
    process = subprocess.run(
        [sys.executable, "-I", "-B", "-c", snippet, str(paths.APP_ROOT)], capture_output=True, timeout=30
    )
    assert process.returncode == 0, process.stderr


@pytest.mark.parametrize("answer", [True, False])
def test_interactive_confirmation_at_start(interrupted, monkeypatch, answer):
    if os.name != "nt":
        pytest.skip("Запуск Windows")
    root, backup, record = interrupted
    monkeypatch.delenv("STRRAG_NO_MSGBOX", raising=False)
    dialogs = []

    def ask(text, question=False):
        dialogs.append(question)
        return answer

    monkeypatch.setattr(r, "_message", ask)
    if answer:
        r.on_start(root, True)
        verify(root)
        assert dialogs == [True, False]
    else:
        with pytest.raises(paths.TransferPending):
            r.on_start(root, True)
        assert dialogs == [True]
        assert r.pending(root)


@pytest.mark.parametrize("folder", [".env", "answers", "config", "registry"])
def test_journal_never_embeds_payload(local, folder):
    value = "test_file_text_192"
    put(local, folder, value)
    prepare(local)
    assert value not in (local / RECEIPT).read_text("utf8")


@pytest.mark.parametrize("stage", ["generation", "settings", "last", "backup", "profile", "answer", "ok"])
def test_verify_after_long_final_check(local, monkeypatch, stage):
    root = local
    backup, record = prepare(root)
    new_value = "112231007777ffaa"
    put(root, "_answer_input/generation", new_value)
    current = snap.capture(root)
    real = snap.capture

    def changed(path, *args, **kwargs):
        result = real(path, *args, **kwargs)
        if path == backup:
            if stage == "generation":
                put(root, "_answer_input/generation", PREVIOUS)
            if stage == "last":
                put(root, t.LAST_NAME, "{}")
            if stage == "settings":
                put(root, FOLDER, "{}")
            if stage == "profile":
                put(root, MARK, "X")
            if stage == "answer":
                put(root, ANSWER, "third")
            if stage == "backup":
                put(backup, ANSWER, "первый_другой")
                result = real(path, *args, **kwargs)
        return result

    monkeypatch.setattr(snap, "capture", changed)
    if stage == "ok":
        r.finish(root, record, installed=current, next_generation=new_value)
        assert not r.pending(root)
    else:
        with pytest.raises(snap.Incomplete):
            r.finish(root, record, installed=current, next_generation=new_value)
        assert r.pending(root)


@pytest.mark.parametrize("when", ["settings", "last", "generation", "root"])
def test_final_guard_on_return(interrupted, monkeypatch, when):
    root, backup, record = interrupted
    put(root, ANSWER, "первый")
    real = snap.atomic_text

    def modify(path, text):
        real(path, text)
        if path.name == "restored.json":
            put(
                root,
                {
                    "settings": FOLDER,
                    "last": t.LAST_NAME,
                    "generation": "_answer_input/generation",
                    "root": ANSWER,
                }[when],
                "other",
            )

    monkeypatch.setattr(snap, "atomic_text", modify)
    with pytest.raises(snap.Incomplete):
        r.finish(root, record, restored=True)
    assert r.pending(root)


@pytest.mark.parametrize("which", ["last", "journal", "proof", "gen", "missing"])
def test_begin_failure_blocks_first_write(local, monkeypatch, which):
    root = local
    real = snap.atomic_text

    def modify(path, text):
        if (
            (which == "last" and path.name == "last.json")
            or (which == "proof" and path.name == t.LAST_NAME)
            or (which == "journal" and path.name == "receiving.json")
        ):
            text = "{}"
        if which == "missing" and path.name == "receiving.json":
            raise OSError()
        real(path, text)

    before = snap.capture(root)
    monkeypatch.setattr(snap, "atomic_text", modify)
    if which == "gen":
        backup, record = prepare(root)
        with pytest.raises(snap.Incomplete):
            r.finish(root, record, installed=before, next_generation=PREVIOUS)
    else:
        with pytest.raises((snap.Incomplete, OSError)):
            prepare(root)
    assert (root / t.LAST_NAME).read_bytes() == LAST.encode()
    assert snap.capture(root) == before


@pytest.mark.parametrize("name", ["_transfer", "_answer_input", "_private"])
def test_required_exclusions(local, tmp_path, name):
    folder = tmp_path / "копия"
    (folder / name).mkdir(parents=True)
    assert str(folder / name) in t._xd_paths(local, folder)
    if name != "_private":
        assert str(local / name) in t._xd_paths(local, folder)


def test_historical_only_folder_does_not_prompt(local):
    put(local, "_transfer/folder.json", '{"pending":true}')
    put(local.with_name(local.name + t.BACKUPS_SUFFIX), "2025-01-01_01-01-01/projects/file", "historic")
    assert not r.pending(local)
    assert not r.recover(local, lambda x: pytest.fail("Нет достоверного журнала"))[0]
    assert paths.data_root() == local
    assert not session.use_default_key_source()


def test_writer_process_blocks_even_after_parent_context_closes(local):
    if os.name != "nt":
        pytest.skip("Дескриптор Windows")
    (local / "_transfer").mkdir(exist_ok=True)
    with r.writer(local) as handles:
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "import sys;sys.stdin.read()"],
            stdin=subprocess.PIPE,
            **handles,
        )
    try:
        assert child.poll() is None
        with pytest.raises(snap.Incomplete):
            with r.writer(local):
                pytest.fail("Живой процесс не должен разрешать вторую запись")
    finally:
        child.communicate(input=b"\n", timeout=10)
    with r.writer(local):
        assert child.returncode == 0


def test_loaded_before_paths_refresh(interrupted):
    """Проверяем повторный импорт в дочернем процессе, сохраняя изоляцию остальных тестов."""
    root, backup, record = interrupted
    probe = """import sys, importlib
sys.path.insert(0,sys.argv[1])
from pmoos import paths
from pmoos.core import transfer as t, transfer_recovery as recovery
importlib.reload(paths)
root=paths.profile_location()
assert recovery.pending(root)
assert not t.sync_out(str(root.parent/'exchange'))[0]
assert t.main(['out',str(root.parent/'exchange')])==1
assert recovery.recover(root,lambda x:True)[0]
assert not recovery.pending(root)
"""
    subprocess.run(
        [sys.executable, "-B", "-I", "-X", "utf8", "-c", probe, str(paths.APP_ROOT)], check=True, timeout=45
    )
    verify(root)
