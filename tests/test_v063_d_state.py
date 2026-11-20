# -*- coding: utf-8 -*-
"""v0.63, исполнитель D («тихие падения»): остатки находок D-01…D-18, не закрытые в v0.62.0.

D-18 — повреждённый answers.json восстанавливается из answers.json.bak кнопкой (раньше — только инструкцией «закройте
программу и замените файл»)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest


# ─────────────────────────── D-18: восстановление ответов из резервной копии ───────────────────────────
def _two_saves(project: str):
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    B._save(project, {"answers": [{"number": "1", "answer": "первый"}]})
    B._save(project, {"answers": [{"number": "1", "answer": "первый"}, {"number": "2", "answer": "второй"}]})
    return project_paths(project)["answers"]


def test_d18_restore_from_backup_by_button():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import data_root
    p = _two_saves("Д18")
    whole = p.read_bytes()
    assert S.ROUTES_JSON["answers_restore"] is S.api_answers_restore
    info = S.api_answers_backup({"project": "Д18"}, {})
    assert info["broken"] is False and info["backup"] is True and info["count"] == 1
    with pytest.raises(ValueError) as ei:                  # целый файл копией (она старше) не заменяется
        S.api_answers_restore({}, {"project": "Д18"})
    assert "восстанавливать нечего" in str(ei.value) and p.read_bytes() == whole
    broken = whole[: len(whole) // 2]
    p.write_bytes(broken)                                  # файл обрезан (сбой диска, синхронизация)
    with pytest.raises(B.AnswersFileBroken) as ei:
        B.load_answers("Д18")
    assert "Восстановить из резервной копии" in str(ei.value)   # сообщение называет кнопку
    info = S.api_answers_backup({"project": "Д18"}, {})
    assert info["broken"] is True and info["backup"] is True and info["count"] == 1 and info["when"]
    B.write_answers_state("Д18", {"status": "error", "message": "Ошибка: файл ответов answers.json повреждён (…)"})
    r = S.api_answers_restore({}, {"project": "Д18"})
    assert r["ok"] and r["count"] == 1
    assert [a["number"] for a in B.load_answers("Д18")["answers"]] == ["1"]
    assert p.with_name(r["kept"]).read_bytes() == broken   # повреждённый файл не удалён
    assert json.loads(p.with_name("answers.json.bak").read_text(encoding="utf-8"))   # копия осталась
    assert not list(p.parent.glob("*.tmp"))
    st = B.read_answers_state("Д18")
    assert st["status"] == "paused" and "восстановлены из резервной копии" in st["message"]
    assert "восстановлены из резервной копии" in (data_root() / "gui_server.log").read_text(encoding="utf-8")
    B._save("Д18", {"answers": [{"number": "1", "answer": "изменён"}]})      # дальше работа идёт как обычно
    assert B.load_answers("Д18")["answers"][0]["answer"] == "изменён"


def test_d18_restore_refused_without_backup_and_while_running():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    p = _two_saves("Д18б")
    p.write_text('{"answers": [', encoding="utf-8")
    bak = p.with_name("answers.json.bak")
    B.write_answers_state("Д18б", {"status": "running", "pid": 0,
                                   "heartbeat": datetime.now().isoformat(timespec="seconds")})
    with pytest.raises(RuntimeError) as ei:                # идёт поиск ответов — файл не трогаем
        S.api_answers_restore({}, {"project": "Д18б"})
    assert "идёт поиск ответов" in str(ei.value) and p.read_text(encoding="utf-8") == '{"answers": ['
    B.write_answers_state("Д18б", {"status": "idle"})
    bak.write_text("{обрыв", encoding="utf-8")             # копия тоже не читается
    info = S.api_answers_backup({"project": "Д18б"}, {})
    assert info["broken"] is True and info["backup"] is False
    with pytest.raises(ValueError) as ei:
        S.api_answers_restore({}, {"project": "Д18б"})
    assert "резервной копии" in str(ei.value) and p.read_text(encoding="utf-8") == '{"answers": ['
    assert not list(p.parent.glob("answers_повреждён_*"))  # отказ — ничего не создано
    with pytest.raises(ValueError):
        S.api_answers_backup({}, {})                       # объект не выбран


# ─────────────────────────── D-08: журнал программы (сбор показателей, выгрузка, запись томов) ───────────────────────────
def _serve():
    """Настоящий сервер интерфейса на свободном порту (каталог данных — песочница теста)."""
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    import app.gui.server as S
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"

    def call(name, body=None, **q):
        import urllib.error
        import urllib.parse
        url = base + name + ("?" + urllib.parse.urlencode(q) if q else "")
        req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode("utf-8"),
                                     method="GET" if body is None else "POST")
        try:
            with opener.open(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return json.loads(e.read().decode("utf-8"))
    return srv, call


def _server_log() -> str:
    from pmoos.paths import data_root
    p = data_root() / "gui_server.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def test_d08_request_errors_and_results_go_to_program_journal(monkeypatch):
    import time
    import app.gui.server as S
    import pmoos.data.registry as R
    from pmoos.projects import register_project
    register_project("Ж")
    monkeypatch.setattr(S, "_LAST_API_ERR", {"key": "", "t": 0.0})
    srv, call = _serve()
    try:
        r = call("export", {"project": "Ж", "kind": "нет-такой"})
        assert "неизвестная выгрузка" in r["error"]
        call("export", {"project": "Ж", "kind": "нет-такой"})          # та же ошибка подряд — одна строка журнала
        log = _server_log()
        assert log.count("ОШИБКА · выгрузка · объект «Ж»: ValueError: неизвестная выгрузка") == 1   # раньше — ничего
        assert datetime.now().strftime("%d.%m.%Y") in log               # с датой: журнал показывается в интерфейсе
        # сбой сбора показателей: причина с местом в коде — в журнале; на странице остаётся job.error
        def boom(project, cfg=None, **k):
            raise OSError("диск недоступен")
        monkeypatch.setattr(R, "extract_from_index", boom)
        assert call("collect", {"project": "Ж"})["ok"] is True
        for _ in range(100):
            job = call("registry", project="Ж")["job"]
            if not job.get("running"):
                break
            time.sleep(0.05)
        assert "диск недоступен" in job["error"]
        log = _server_log()
        assert "сбор показателей · объект «Ж»: запущен" in log
        assert "ОШИБКА · сбор показателей · объект «Ж»: OSError: диск недоступен | место: " in log
        # кнопка «Журнал» вкладок ДАННЫЕ / ВЫГРУЗКА / УПРЗА — журнал программы
        t = call("log_tail", project="Ж", kind="server", n=50)
        assert t["exists"] and t["path"].endswith("gui_server.log")
        assert any("диск недоступен" in ln for ln in t["lines"])
        assert "неизвестный журнал" in call("log_tail", project="Ж", kind="чужой")["error"]
        # длинный текст ошибки на странице обрезан с пометкой, в журнале — целиком
        long = "причина " * 120 + "ХВОСТ"
        monkeypatch.setitem(S.ROUTES_JSON, "export", lambda q, b: (_ for _ in ()).throw(RuntimeError(long)))
        e = call("export", {"project": "Ж", "kind": "draft"})["error"]
        assert "ХВОСТ" not in e and e.endswith("(полный текст — в журнале программы gui_server.log)")
        assert "ХВОСТ" in _server_log()
    finally:
        srv.shutdown()
        srv.server_close()


def test_d08_action_results_logged():
    import app.gui.server as S
    S._log_api_ok("corr_write", {}, {"project": "Ж2"}, {
        "names": ["6.1_КОРР.docx"], "failed": ["✗ том 6.3 не загружен — правки №5 не внесены"],
        "report": {"report_error": "нет места на диске"}, "reverify_error": ""})
    S._log_api_ok("export", {}, {"project": "Ж2", "kind": "deliverables"}, {
        "paths": {"a": "C:/x/out/Ответы.docx"}, "not_updated": ["файл «Таблица.xlsx» открыт в другой программе"]})
    S._log_api_ok("export", {}, {"project": "Ж2", "kind": "gaps"}, {"path": "C:/x/out/Ведомость.xlsx"})
    S._log_api_ok("answers", {"project": "Ж2"}, None, {"answers": []})      # опросы и чтение не пишутся
    S._log_api_ok("export", {}, None, None)                                 # журнал не роняет запрос
    log = _server_log()
    assert "запись откорректированного раздела · объект «Ж2»: готово частично — 6.1_КОРР.docx" in log
    assert "НЕ ЗАПИСАНО: ✗ том 6.3 не загружен" in log and "перечень изменений: нет места на диске" in log
    assert "выгрузка · объект «Ж2» (deliverables): готово частично — Ответы.docx · НЕ ОБНОВЛЕНЫ: файл «Таблица.xlsx»" in log
    assert "выгрузка · объект «Ж2» (gaps): готово — Ведомость.xlsx" in log
    assert "answers" not in log
