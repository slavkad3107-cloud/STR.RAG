"""Проверка позднего сбоя автономного комплекта без браузера и реальных данных."""

from types import SimpleNamespace
import pytest
from scripts import start_checked as runner


@pytest.mark.parametrize(
    "mode",
    [
        "started",
        "busy",
        "bad",
        "another",
        "expired",
        "read_error",
        "failed_replace",
        "denied",
        "reuse",
        "check",
    ],
)
@pytest.mark.parametrize("no_browser", [False, True])
def test_keep_valid_selection_until_ready(tmp_path, monkeypatch, mode, no_browser):
    work = tmp_path / "комплект"
    work.mkdir()
    cache = tmp_path / "библиотеки"
    old = cache / "env-1"
    old.mkdir(parents=True)
    (old / "config").write_bytes(b"old")
    selector = cache / "python311-abc.txt"
    selector.write_bytes(b"env-1")
    created = []
    calls = []

    def prepare(kit, work, ver, *, allocate, **kwargs):
        env = {"PMOOS_DATA_DIR": "test", "STRRAG_START_CONFIRM": "old"}
        target = old if mode == "reuse" else allocate(cache, selector)
        if target != old:
            created.append(target)
        return work, target / "python.exe", env

    class Process:
        pid = 124
        status = None

        def __init__(self, command, cwd, env):
            assert mode not in ("check", "reuse")
            assert ("--no-browser" in command) == no_browser
            assert selector.read_bytes() == b"env-1"
            assert created[0].is_dir()
            folder = work / env["STRRAG_START_CONFIRM"]
            assert folder.is_dir() and folder.parent == work and not list(folder.iterdir())
            calls.append(command)
            if mode == "denied":
                raise PermissionError("locked")
            if mode in ("busy", "bad"):
                self.status = int(mode == "bad")
            if mode in ("started", "failed_replace", "another"):
                (folder / "ready").write_bytes(b"492 124" if mode != "another" else b"77 12")
            if mode == "read_error":
                (folder / "ready").mkdir()

        def poll(self):
            return self.status

        def wait(self, timeout=None):
            if timeout is not None:
                assert mode == "another"
                self.status = 2
            elif self.status is None:
                assert not selector.with_suffix(".preparing").exists()
                assert created[0].is_dir()
                assert (selector.read_text("ascii") == created[0].name) == (mode == "started")
                self.status = 0
            return self.status

    def reuse(command, cwd, env):
        assert mode == "reuse" and "STRRAG_START_CONFIRM" not in env
        calls.append(command)
        return 0

    monkeypatch.setattr(runner, "prepare", prepare)
    monkeypatch.setattr(runner.subprocess, "Popen", Process)
    monkeypatch.setattr(runner.subprocess, "call", reuse)
    if mode == "expired":
        monkeypatch.setattr(runner, "_wait_for_start", lambda p, f: False)
    if mode == "failed_replace":

        def fail(*args):
            raise PermissionError("disk")

        monkeypatch.setattr(runner, "_select", fail)
    args = SimpleNamespace(
        check=mode == "check", no_browser=no_browser, review=False, expected="1.2.3", port=8080
    )
    if mode == "denied":
        with pytest.raises(PermissionError, match="locked"):
            runner._launch(work, work, args)
    else:
        assert runner._launch(work, work, args) == dict(bad=1, another=2).get(mode, 0)
    assert len(calls) == int(mode != "check")
    assert (old / "config").read_bytes() == b"old"
    kept = {selector, old}
    if mode in ("started", "check"):
        kept.add(created[0])
        assert selector.read_text("ascii") == created[0].name
    else:
        assert selector.read_bytes() == b"env-1"
    assert set(cache.iterdir()) == kept


@pytest.mark.parametrize(
    "stamp",
    [
        b"1014",
        b"10130 46",
        b"1013",
        b"0 1013",
        b"1013 0",
        b" 1013",
        b"1013 24\n",
        b"1013 0x24",
        b"1014 12",
        b"0 1013 12",
        b"-1013 495",
        b"1014 1013?",
        b"1013 12345678901",
    ],
)
def test_stale_notification_cannot_select_an_environment(tmp_path, stamp):
    p = SimpleNamespace(pid=1013, poll=lambda: None)
    (tmp_path / "ready").write_bytes(stamp)
    assert not runner._wait_for_start(p, tmp_path, timeout=0)


@pytest.mark.parametrize("stamp", [b"781 552", b"552 440"])
def test_real_python_and_windows_venv_both_signal(tmp_path, stamp):
    p = SimpleNamespace(pid=552, poll=lambda: None)
    (tmp_path / "ready").write_bytes(stamp)
    assert runner._wait_for_start(p, tmp_path, timeout=0)
