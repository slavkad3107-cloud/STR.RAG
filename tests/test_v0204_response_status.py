"""Понятные отказы при смене настроек и повреждении текста."""

from http.client import HTTPConnection
import json
import threading

import pytest

from app.gui import server
from pmoos.core.transfer_session import TransferSession
from pmoos.output import word_preview


@pytest.fixture
def request_api(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    for key in ("STRRAG_REVIEW_PROJECT", "STRRAG_REVIEW_MANIFEST"):
        monkeypatch.delenv(key, raising=False)
    session = TransferSession()
    monkeypatch.setattr(server, "_TRANSFER", session)
    monkeypatch.setattr(server, "_log", lambda *_: None)
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, args=(0.03,))
    thread.start()

    def post(name, payload):
        port = httpd.server_address[1]
        conn = HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            headers = {"Origin": f"http://127.0.0.1:{port}", "X-STRRAG-Session": session.instance}
            conn.request("POST", f"/api/{name}", payload, headers)
            reply = conn.getresponse()
            return reply.status, json.loads(reply.read())
        finally:
            conn.close()

    try:
        yield post
    finally:
        httpd.shutdown()
        thread.join(timeout=3)
        httpd.server_close()


@pytest.mark.parametrize("name", ["ai_select", "ai_probe"])
@pytest.mark.parametrize("field", ["expected_selection", "expected_mode"])
def test_other_window_is_a_conflict(request_api, name, field):
    code, data = request_api(name, json.dumps({field: "old", "mode": "manual"}))
    assert code == 409 and "в другом окне" in data["error"]


@pytest.mark.parametrize("name", ["corr_return", "corr_compare"])
def test_unreadable_fragment_is_a_document_problem(request_api, monkeypatch, name):
    def invalid(*args):
        word_preview.editable("Значение \ufffd.")

    monkeypatch.setattr(server, "_returned_action", invalid)
    code, data = request_api(name, b"{}")
    assert code == 422 and word_preview.READ_ONLY in data["error"]


def test_unexpected_error_is_still_server_error(request_api, monkeypatch):
    def invalid(*args):
        raise ValueError("Внутренний сбой")

    monkeypatch.setattr(server, "_returned_action", invalid)
    code, data = request_api("corr_return", b"{}")
    assert code == 500 and data["error"] == "Внутренний сбой"
