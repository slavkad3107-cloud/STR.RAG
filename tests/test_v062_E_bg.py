# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-08: фоновый процесс умер при старте — причина видна, а не «Запуск…» 15 минут
и ложное «готовое сохранено»; кнопка «Журнал»; сообщения называют существующие кнопки."""
from __future__ import annotations

import ast
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def prj(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project("ФОН")
    return "ФОН"


def _crashing_popen(monkeypatch):
    """Ребёнок падает на импорте (как «No module named 'rank_bm25'» в настоящем журнале)."""
    real = subprocess.Popen

    def fake(args, **kw):
        kw.pop("creationflags", None)
        return real([sys.executable, "-c", "import rank_bm25_net_takogo_modulya"], **kw)
    monkeypatch.setattr(subprocess, "Popen", fake)


def _wait(pred, sec=8.0):
    t = time.time() + sec
    while time.time() < t:
        if pred():
            return True
        time.sleep(0.2)
    return pred()


def test_d08_answers_child_dead_at_start_is_error_with_log_tail(prj, monkeypatch):
    from pmoos.pipeline import block1_answers as B
    _crashing_popen(monkeypatch)
    pid = B.start_answers_background(prj)
    assert pid
    assert _wait(lambda: B.read_answers_state(prj).get("status") == "error"), B.read_answers_state(prj)
    msg = B.read_answers_state(prj)["message"]
    assert "ModuleNotFoundError" in msg and "Журнал" in msg
    assert "готовое сохранено" not in msg


def test_d08_gen_child_dead_at_start_is_error(prj, monkeypatch):
    from pmoos.pipeline import section_gen as G
    _crashing_popen(monkeypatch)
    assert G.start_background(prj)
    assert _wait(lambda: G.read_state(prj).get("status") == "error"), G.read_state(prj)
    assert "ModuleNotFoundError" in G.read_state(prj)["message"]


def test_d08_check_started_leaves_normal_quick_finish(tmp_path):
    """Ребёнок быстро и НОРМАЛЬНО закончил (сам записал done) — не трогаем."""
    from pmoos.core.bgcheck import check_started
    st = {"status": "done", "message": "Готово"}

    class P:
        pid = 1

        def poll(self):
            return 0
    assert check_started(P(), read_state=lambda: dict(st), write_state=lambda s: st.update(s),
                         log_path=tmp_path / "x.log", label="X", delay=0) is False
    assert st["status"] == "done"


def test_d08_check_started_alive_child_untouched(tmp_path):
    from pmoos.core.bgcheck import check_started
    st = {"status": "starting", "pid": 0}

    class P:
        pid = 1

        def poll(self):
            return None
    assert check_started(P(), read_state=lambda: dict(st), write_state=lambda s: st.update(s),
                         log_path=tmp_path / "x.log", label="X", delay=0.3) is False
    assert st["status"] == "starting"


def test_d08_stale_starting_without_pid_90s(prj):
    """«starting» без pid дольше 90 с — «процесс не запустился — см. журнал <путь>», статус error
    (раньше: 15 минут «Запуск…», затем «прервался — готовое сохранено»)."""
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    lp = B.answers_log_path(prj)
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text("ModuleNotFoundError: No module named 'rank_bm25'\n", encoding="utf-8")
    old = (datetime.now() - timedelta(seconds=120)).isoformat(timespec="seconds")
    st = {"status": "starting", "pid": 0, "updated_at": old, "heartbeat": old}
    out = S._stale_fix(dict(st), lambda s: None, "Поиск ответов", log=lp)
    assert out["status"] == "error"
    assert "не запустился" in out["message"] and str(lp) in out["message"]
    assert "rank_bm25" in out["message"]
    fresh = dict(st, updated_at=datetime.now().isoformat(timespec="seconds"),
                 heartbeat=datetime.now().isoformat(timespec="seconds"))
    assert S._stale_fix(dict(fresh), lambda s: None, "Поиск ответов", log=lp)["status"] == "starting"


def test_d08_log_tail_endpoint(prj):
    import app.gui.server as S
    from pmoos.pipeline import section_gen as G
    lp = G.log_path(prj)
    lp.parent.mkdir(parents=True, exist_ok=True)
    lp.write_text("\n".join(f"строка {i}" for i in range(300)) + "\n", encoding="utf-8")
    r = S.ROUTES_JSON["log_tail"]({"project": prj, "kind": "gen", "n": "5"}, {})
    assert r["exists"] and r["path"] == str(lp)
    assert r["lines"] == [f"строка {i}" for i in range(295, 300)]
    with pytest.raises(ValueError):
        S.ROUTES_JSON["log_tail"]({"project": prj, "kind": "../etc"}, {})


def _string_literals(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def test_d08_messages_name_existing_buttons():
    """Сообщения программы не зовут несуществующие «⏯ Продолжить» и «Журнал индексации»;
    названные кнопки есть на странице."""
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    bad = []
    for py in list((ROOT / "pmoos").rglob("*.py")) + [ROOT / "app" / "gui" / "server.py"]:
        for s in _string_literals(py):
            if "⏯" in s or "Журнал индексации" in s or "Журнале индексации" in s:
                bad.append(f"{py.relative_to(ROOT)}: {s[:60]}")
    assert not bad, bad
    # Имя в старой инструкции не доказывает, что в интерфейсе есть такая кнопка.
    import re
    assert re.search(r"""<button\b[^>]*\bonclick="ansCtl\('start'\)"[^>]*>\s*① Сверить и найти ответы\s*</button>""", html)
    for btn in ("① Сверить и найти ответы", "▶ Индексировать", "📄 Журнал", "🏗 Сформировать раздел ИИ"):
        assert btn in html, btn
    assert html.count("showLog('") >= 3
