"""Проверка редакции на границе браузера и локального сервера."""

from contextlib import nullcontext
import json

import pytest

from app.gui import server
from pmoos.output import quote_location
from pmoos.pipeline import block1_answers
import test_v0204_response_status as http_checks

request_api = http_checks.request_api


@pytest.fixture
def saved(monkeypatch):
    data = {"answers": [{"number": "7", "answer": "Новая редакция"}]}
    monkeypatch.setattr(block1_answers, "load_answers", lambda project: data)
    monkeypatch.setattr(block1_answers, "answer_write_lock", lambda project: nullcontext())
    monkeypatch.setattr(block1_answers, "set_decisions", lambda *a, **k: pytest.fail("Запись решения"))
    monkeypatch.setattr(server, "_answer_context", lambda *args: {})
    monkeypatch.setattr(quote_location, "reviewer", lambda project: None)
    monkeypatch.setattr(server, "_answer_card", lambda raw, context: (raw, "new"))
    return data


@pytest.mark.parametrize(
    "route, extra",
    [
        ("answer_edit", {"revision": "old"}),
        ("answer_edit", {"revision": ""}),
        ("decide", {"revision": "old"}),
        ("decide", {"revisions": {"7": "old"}}),
        ("decide", {"revisions": {}}),
    ],
)
def test_changed_card_conflicts_before_writing(request_api, saved, route, extra):
    body = {"project": "example", "number": "7", "numbers": ["7"], "status": "rejected", **extra}
    code, data = request_api(route, json.dumps(body))
    assert code == 409 and "Ответ №7" in data["error"] and "изменились" in data["error"]
    assert saved == {"answers": [{"number": "7", "answer": "Новая редакция"}]}


@pytest.mark.parametrize("extra", [{}, {"revision": "new"}])
def test_current_and_legacy_card_retain_access(saved, extra):
    assert server._verify_card({"project": "example", **extra}, saved, "7") is saved["answers"][0]


def test_unexpected_error_is_not_a_revision_conflict(request_api, saved, monkeypatch):
    def fail(*args):
        raise ValueError("Ошибка чтения карточки")

    monkeypatch.setattr(server, "_answer_card", fail)
    code, data = request_api("answer_edit", b'{"project":"example","number":"7","revision":"old"}')
    assert code == 500 and data["error"] == "Ошибка чтения карточки"
