"""Вход в программу подтверждают свой сервер и, при обычном запуске, первая вкладка."""

import os
import threading
import pytest
from app.gui import server as app
from pmoos import VERSION


@pytest.fixture
def ready(tmp_path, monkeypatch):
    folder = tmp_path / "start-ABcd_876"
    folder.mkdir()
    root = tmp_path / "Приложение"
    root.mkdir()
    monkeypatch.setattr(app, "APP_ROOT", root)
    monkeypatch.setattr(app, "_WAITING_FOR_WINDOW", True)
    monkeypatch.setattr(app, "_PAGE_RENDERED", threading.Event())
    monkeypatch.setattr(app, "_SERVER_VERIFIED", threading.Event())
    monkeypatch.setattr(app, "_profile_id", lambda: "example")
    monkeypatch.setattr(app, "_review_project", lambda: "test")
    monkeypatch.setattr(app, "_log", lambda s: None)
    monkeypatch.setenv("STRRAG_START_CONFIRM", folder.name)
    monkeypatch.setattr("time.sleep", lambda s: None)
    return folder / "ready"


def payload():
    return dict(version=VERSION, profile_id="example", review_project="test")


@pytest.mark.parametrize("when", ["early", "late", "headless"])
@pytest.mark.parametrize("delays", [0, 1, 7, 39])
def test_wait_for_own_server(when, delays, ready, monkeypatch):
    calls = []

    def response(port):
        calls.append(port)
        return "busy" if len(calls) <= delays else ""

    monkeypatch.setattr(app, "_instance_problem", response)
    if when == "early":
        assert app.api_window_ready({}, payload()) == {"ok": True}
    if when == "headless":
        monkeypatch.setattr(app, "_WAITING_FOR_WINDOW", False)
    assert not ready.exists()
    assert app._verify_start(8901)
    assert calls == [8901] * (delays + 1)
    if when == "late":
        assert not ready.exists()
        assert app.api_window_ready({}, payload()) == {"ok": True}
    assert ready.read_text("ascii") == f"{os.getpid()} {os.getppid()}"
    before = ready.stat().st_mtime_ns
    app._confirm_start()
    assert ready.stat().st_mtime_ns == before


@pytest.mark.parametrize("key", ["version", "profile_id", "review_project"])
@pytest.mark.parametrize("value", ["", None, "wrong"])
def test_different_program_or_profile_never_confirmed(ready, key, value):
    app._SERVER_VERIFIED.set()
    sample = payload()
    sample[key] = value
    with pytest.raises(ValueError):
        app.api_window_ready({}, sample)
    assert not app._PAGE_RENDERED.is_set()
    assert not ready.exists()


@pytest.mark.parametrize(
    "bad",
    ["", "missing", "start-x", "start-missing", "start-AAAA/BBB", "../start-ABcd_876", r"..\start-ABcd_876"],
)
def test_marker_has_no_external_path(ready, monkeypatch, bad):
    monkeypatch.setenv("STRRAG_START_CONFIRM", bad)
    assert app._start_folder() is None
    app._SERVER_VERIFIED.set()
    app._PAGE_RENDERED.set()
    app._confirm_start()
    assert not ready.exists()


def test_exhausted_retries_do_not_open_page(ready, monkeypatch):
    calls = []
    monkeypatch.setattr(app, "_instance_problem", lambda p: calls.append(p) or "failed")
    monkeypatch.setattr(app, "_initialize_profile", lambda: None)
    monkeypatch.setattr(app, "_preload_word", lambda: None)
    monkeypatch.setattr(app, "startup_background", lambda: None)
    monkeypatch.setattr(
        app,
        "_TRANSFER",
        type("Session", (), {"request": lambda self: __import__("contextlib").nullcontext()})(),
    )
    messages = []
    opened = []
    monkeypatch.setattr(app, "_start_box", lambda text: messages.append(text))
    monkeypatch.setattr(app, "_log_file", lambda: "log")
    monkeypatch.setattr(os, "startfile", lambda url: opened.append(url), raising=False)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    monkeypatch.setattr(
        app, "ThreadingHTTPServer", lambda *a: type("Server", (), {"serve_forever": lambda self: None})()
    )

    class Immediate:
        def __init__(self, target, daemon, args=()):
            self.run = lambda: target(*args)

        def start(self):
            self.run()

    monkeypatch.setattr(app.threading, "Thread", Immediate)
    app._run_application(True)
    assert len(calls) == 40 and not opened and len(messages) == 1
    assert not ready.exists() and not app._SERVER_VERIFIED.is_set()
