# -*- coding: utf-8 -*-
"""v0.62, исполнитель E: запуск и установка (D-10, D-11, D-12)."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _serve(handler_cls, port: int = 0):
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler_cls)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


class _Ours(BaseHTTPRequestHandler):
    server_version = "STRRAG"

    def log_message(self, *a):
        pass

    def do_GET(self):
        data = json.dumps({"version": "x"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class _Foreign(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        self.send_response(404)
        self.end_headers()


@pytest.fixture
def dead_proxy(monkeypatch):
    """Системный прокси «включён», но мёртв (как NekoBox, когда он выключен/завис)."""
    dead = f"http://127.0.0.1:{_free_port()}"
    for k in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("HTTP_PROXY", dead)
    monkeypatch.setenv("http_proxy", dead)
    return dead


# ───────────────────────────── D-10 ─────────────────────────────
def test_d10_probe_bypasses_system_proxy(dead_proxy):
    """D-10: при включённом системном прокси самопроверка шла через него и «не отвечала»
    никогда → повторный запуск убивал живой сервер. Теперь — мимо прокси."""
    import app.gui.server as S
    srv, port = _serve(_Ours)
    try:
        assert S._probe_port(port, attempts=1, timeout=3) == "ours"
        assert S._ours_on(port) is True
    finally:
        srv.shutdown()


def test_d10_probe_marker_not_python_word():
    """«наш» — по признаку в ответе (Server: STRRAG / version STR.RAG), чужая питон-программа — 'foreign'."""
    import app.gui.server as S
    srv, port = _serve(_Foreign)
    try:
        assert S._probe_port(port, attempts=1, timeout=3) == "foreign"
    finally:
        srv.shutdown()


def test_d10_probe_retries_then_silent(monkeypatch):
    """Несколько попыток; молчание всех — 'silent' (не ошибка и не «чужой»)."""
    import app.gui.server as S
    calls = []

    class _Op:
        def open(self, url, timeout=0):
            calls.append(timeout)
            raise TimeoutError("timed out")
    monkeypatch.setattr(S, "_no_proxy_opener", lambda: _Op())
    monkeypatch.setattr("time.sleep", lambda s: None)
    assert S._probe_port(1, attempts=3, timeout=5) == "silent"
    assert calls == [5, 5, 5]


def _run_main(monkeypatch, S, port):
    created, killed = [], []

    class _Dummy:
        def __init__(self, addr, handler):
            created.append(addr[1])

        def serve_forever(self):
            return
    monkeypatch.setattr(S, "ThreadingHTTPServer", _Dummy)
    monkeypatch.setattr(S, "startup_background", lambda: None)
    monkeypatch.setattr(S, "_kill_pid", lambda pid: killed.append(pid))
    monkeypatch.setattr(S, "_prev_instance_port", lambda me: None)
    monkeypatch.setattr(S, "_START_MSG", None)
    monkeypatch.setattr(sys, "argv", ["server.py", "--port", str(port), "--no-browser"])
    S.main(open_browser=False)
    return created, killed


def test_d10_busy_ours_never_killed(monkeypatch, tmp_path):
    """D-10: наш сервер не ответил 15 с (занят записью томов) — НЕ убивать, не запускать второй;
    сообщение пользователю. Раньше: taskkill /F по слову «python»."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import app.gui.server as S
    hold = socket.socket()
    hold.bind(("127.0.0.1", 0))
    hold.listen(5)                                 # порт занят, на HTTP никто не отвечает
    port = hold.getsockname()[1]
    try:
        monkeypatch.setattr(S, "_probe_port", lambda p, **k: "silent")
        monkeypatch.setattr(S, "_pid_on_port", lambda p: 999999)
        monkeypatch.setattr(S, "_is_python_pid", lambda pid: True)
        monkeypatch.setattr(S, "_owner_is_ours", lambda pid: True)
        created, killed = _run_main(monkeypatch, S, port)
        assert killed == [] and created == []
        assert S._START_MSG and "занят" in S._START_MSG[0]
    finally:
        hold.close()


def test_d10_silent_foreign_python_not_killed(monkeypatch, tmp_path):
    """Молчащая ЧУЖАЯ питон-программа на порту (командная строка не наша) — не трогаем, следующий порт."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import app.gui.server as S
    hold = socket.socket()
    hold.bind(("127.0.0.1", 0))
    hold.listen(5)
    port = hold.getsockname()[1]
    try:
        monkeypatch.setattr(S, "_probe_port", lambda p, **k: "silent")
        monkeypatch.setattr(S, "_pid_on_port", lambda p: 999999)
        monkeypatch.setattr(S, "_is_python_pid", lambda pid: True)
        monkeypatch.setattr(S, "_owner_is_ours", lambda pid: False)
        created, killed = _run_main(monkeypatch, S, port)
        assert killed == []
        assert created and created[0] != port      # свой сервер — на другом порту
    finally:
        hold.close()


def test_d10_ours_answering_through_proxy_opens_browser_not_kill(monkeypatch, tmp_path, dead_proxy):
    """Живой наш сервер + включённый системный прокси: «уже работает», без убийства и без второго."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import app.gui.server as S
    srv, port = _serve(_Ours)
    try:
        monkeypatch.setattr(S, "_pid_on_port", lambda p: 999999)
        monkeypatch.setattr(S, "_is_python_pid", lambda pid: True)
        created, killed = _run_main(monkeypatch, S, port)
        assert killed == [] and created == []
    finally:
        srv.shutdown()


def test_d10_prev_instance_port_first(monkeypatch, tmp_path):
    """Прошлый экземпляр на том же каталоге данных слушает НЕ первый порт — его находят первым,
    второй сервер не стартует (иначе close_stale_sessions второго закрыл бы первый)."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    import app.gui.server as S
    srv, ours_port = _serve(_Ours)
    free = _free_port()
    try:
        created, killed = [], []

        class _Dummy:
            def __init__(self, addr, handler):
                created.append(addr[1])

            def serve_forever(self):
                return
        monkeypatch.setattr(S, "ThreadingHTTPServer", _Dummy)
        monkeypatch.setattr(S, "startup_background", lambda: None)
        monkeypatch.setattr(S, "_kill_pid", lambda pid: killed.append(pid))
        monkeypatch.setattr(S, "_prev_instance_port", lambda me: ours_port)
        monkeypatch.setattr(sys, "argv", ["server.py", "--port", str(free), "--no-browser"])
        S.main(open_browser=False)
        assert created == [] and killed == []
    finally:
        srv.shutdown()


def test_d10_session_guard_keeps_listening_instance(tmp_path, monkeypatch):
    """close_stale_sessions: прошлый экземпляр жив и СЛУШАЕТ порт — не убивать."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.core import session_guard as SG
    (tmp_path / "session.pid").write_text("424242", encoding="ascii")
    ran = []
    monkeypatch.setattr(SG, "_cmdline", lambda pid: "python.exe app\\gui\\server.py")
    monkeypatch.setattr(SG, "_listening_ports", lambda pid: [8747])
    monkeypatch.setattr(SG.subprocess, "run",
                        lambda cmd, **k: ran.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    notes = SG.close_stale_sessions()
    assert not any("taskkill" in c for c in ran if isinstance(c, list))
    assert any("не закрыт" in n for n in notes)


def test_d10_listening_ports_parses_netstat():
    from pmoos.core import session_guard as SG
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    try:
        assert s.getsockname()[1] in SG._listening_ports(os.getpid())
    finally:
        s.close()


# ───────────────────────────── D-11 ─────────────────────────────
def test_d11_launcher_checks_python_before_start():
    """СТРОЙРАГ.bat: перед start проверяет, что питон окружения запускается; при отказе —
    русское сообщение и пауза (общая метка FAIL, «голый» pause по-прежнему один)."""
    txt = (ROOT / "СТРОЙРАГ.bat").read_bytes().decode("cp866")
    lines = txt.splitlines()
    i_check = next(i for i, l in enumerate(lines) if l.startswith('"%PYC%" -c "import sys"'))
    i_start = next(i for i, l in enumerate(lines) if l.lower().startswith("start "))
    assert i_check < i_start
    assert lines[i_check + 1].strip().lower() == "if errorlevel 1 goto broken"
    assert any("не запускается" in l for l in lines)
    assert lines[i_start + 1].strip().lower() == "exit /b 0"          # нормальный путь — без pause
    # генератор и файл совпадают
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_bats
    assert make_bats.build().encode("cp866") == (ROOT / "СТРОЙРАГ.bat").read_bytes()


def test_d11_install_bat_gates_stamp_on_import_check():
    """install.bat: pip только через питон venv; штамп и «готово» — только после проверки импорта;
    при провале — сообщение и выход с кодом 1."""
    raw = (ROOT / "install.bat").read_bytes()
    lines = [l.strip() for l in raw.split(b"\n")]
    text = raw.decode("cp866", errors="replace")
    assert b'if not exist "%VPY%" goto VENVFAIL' in lines
    for l in lines:
        low = l.lower()
        if b"pip install" in low and not low.startswith(b"echo"):
            assert l.startswith(b'"%VPY%" -m pip install'), l
    i_dep = lines.index(b":DEPSOK")
    i_imp = next(i for i, l in enumerate(lines) if l.startswith(b'"%VPY%" -c "import torch, qdrant_client, fitz, docx, yaml, sentence_transformers'))
    i_gate = lines.index(b"if errorlevel 1 goto DEPSFAIL")
    i_stamp = next(i for i, l in enumerate(lines) if b"requirements.sha256" in l and l.startswith(b"if defined REQHASH"))
    i_done = next(i for i, l in enumerate(lines) if "готово".encode("cp866") in l)
    assert i_dep < i_imp < i_gate < i_stamp < i_done
    assert b":DEPSFAIL" in lines and b":VENVFAIL" in lines
    assert "Установка НЕ завершена" in text
    assert lines.count(b"exit /b 1") >= 2


def test_d11_start_failure_message_when_no_port(tmp_path):
    """Сервер вышел, не запустившись (все порты заняты чужими) — пользователь получает окно с
    причиной (под проверкой — текст в stderr и строка в gui_server.log), а не тишину."""
    holders, servers = [], []
    base = None
    for _ in range(30):                       # 10 подряд свободных портов
        cand = _free_port()
        try:
            for p in range(cand, cand + 10):
                srv, _ = _serve(_Foreign, p)
                servers.append(srv)
            base = cand
            break
        except OSError:
            for s in servers:
                s.shutdown()
                s.server_close()
            servers.clear()
    assert base
    try:
        env = {k: v for k, v in os.environ.items() if k.upper() not in ("PYTHONPATH",)}
        env.update(PMOOS_DATA_DIR=str(tmp_path), STRRAG_NO_MSGBOX="1", PYTHONIOENCODING="utf-8",
                   PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, str(ROOT / "app" / "gui" / "server.py"), "--port", str(base),
                            "--no-browser"], cwd=str(ROOT), env=env, capture_output=True, timeout=120)
        err = r.stderr.decode("utf-8", "replace")
        assert "не запустился" in err and "заняты" in err
        log = (tmp_path / "gui_server.log").read_text(encoding="utf-8")
        assert "ОКНО ПОЛЬЗОВАТЕЛЮ" in log
    finally:
        for s in servers:
            s.shutdown()
            s.server_close()
