"""Отказ выбора модели и медленный диск. Два окна локального HTTP, без запросов к ИИ."""

from concurrent.futures import ThreadPoolExecutor
from http.client import RemoteDisconnected
import json
from threading import Event

import pytest

from app.gui import server
from pmoos import config
from pmoos.core import health
import test_v0202_model_selection as model_checks
import test_v0204_response_status as http_checks


request_api = http_checks.request_api
profile = model_checks.profile


@pytest.mark.parametrize("conflict", [False, True])
def test_log_does_not_hold_response_or_next_window(request_api, profile, monkeypatch, conflict):
    provider, first, second = profile
    monkeypatch.setattr(server, "_LAST_API_ERR", {})
    monkeypatch.setattr(health, "read_health", lambda: {provider: {"ok": False}})
    entered, release, done = Event(), Event(), Event()
    recorded = []

    def slow_log(line):
        entered.set()
        if release.wait(5):
            recorded.append(line)
        done.set()

    monkeypatch.setattr(server, "_log", slow_log)
    body = {"mode": "auto"}
    if conflict:
        body["expected_selection"] = "old"
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(request_api, "ai_select", json.dumps(body))
        try:
            assert entered.wait(2)
            code, result = future.result(timeout=2)
            assert code == (409 if conflict else 500)
            assert ("другом окне" if conflict else "рабочего провайдера") in result["error"]
            assert config.load_config().model_for(provider) == first
            change = dict(mode="manual", provider=provider, model=second)
            assert request_api("ai_select", json.dumps(change))[0] == 200
            assert not done.is_set()
        finally:
            release.set()
            assert done.wait(2)
    assert len(recorded) == 1 and result["error"] in recorded[0]
    assert config.load_config().model_for(provider) == second


def test_disconnect_still_logs_selection_error(request_api, monkeypatch):
    done, recorded = Event(), []
    monkeypatch.setattr(server, "_LAST_API_ERR", {})

    def record(line):
        recorded.append(line)
        done.set()

    def gone(*args):
        raise ConnectionResetError

    monkeypatch.setattr(server, "_log", record)
    monkeypatch.setattr(server.Handler, "send_response", gone)
    with pytest.raises(RemoteDisconnected):
        request_api("ai_select", b'{"mode":"manual","expected_selection":"old"}')
    assert done.wait(2)
    assert len(recorded) == 1 and "другом окне" in recorded[0]


def test_refused_save_is_not_an_early_success(request_api, profile, monkeypatch):
    provider, first, second = profile
    entered, release = Event(), Event()

    def refuse(*args):
        entered.set()
        release.wait(5)
        raise RuntimeError("Учебный отказ записи")

    monkeypatch.setattr(config.Config, "_write", refuse)
    body = dict(mode="manual", provider=provider, model=second)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(request_api, "ai_select", json.dumps(body))
        try:
            assert entered.wait(2)
            assert not future.done()
            assert config.load_config().model_for(provider) == first
        finally:
            release.set()
        assert future.result(timeout=2) == (500, {"error": "Учебный отказ записи"})
    assert config.load_config().model_for(provider) == first
