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
