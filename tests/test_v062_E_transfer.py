# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-13: «База в облако / из облака» — более новая копия не затирается без
подтверждения; оборванная выгрузка не принимается; страховка — в папку с датой; «Забрать» говорит,
что пропадёт; перенос запрещён во время генерации раздела."""
from __future__ import annotations

import json
from pathlib import Path

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    root = tmp_path / "данные ПК1"
    root.mkdir()
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.setenv("COMPUTERNAME", "PK1")
    from pmoos.core import transfer as T
    monkeypatch.setattr(T, "_acquire_qdrant", lambda: (type("L", (), {"close": lambda s: None})(), ""))
    cloud = tmp_path / "облако" / "STR.RAG_BASE"

    def w(rel, text, base=root):
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def r(rel, base=root):
        p = base / rel
        return p.read_text(encoding="utf-8") if p.exists() else None
    w("projects.json", json.dumps({"A": "A"}))
    w("projects/A/answers.json", '{"a": "v1"}')
    return T, root, cloud, w, r


def _other_pc_upload(T, cloud, w, text, monkeypatch, host="NOUT-PK2", time="31.12.2025 23:59"):
    """Выгрузка «с другого компьютера»: файлы и манифест в облаке."""
    w("projects/A/answers.json", text, cloud)
    nf, nb = T._measure(cloud)
    (cloud / T.MANIFEST_NAME).write_text(json.dumps(
        {"files": nf, "bytes": nb, "version": "0.61.0", "host": host, "time": time, "id": "pk2-" + text[-6:]},
        ensure_ascii=False), encoding="utf-8")


def test_d13_newer_foreign_upload_not_overwritten_without_confirm(env, monkeypatch):
    T, root, cloud, w, r = env
    ok, msg = T.sync_out(str(cloud))
    assert ok, msg
    _other_pc_upload(T, cloud, w, '{"a": "v2-PK2"}', monkeypatch)
    ok, msg = T.sync_out(str(cloud))
    assert not ok and msg.startswith(T.NEED_CONFIRM) and "NOUT-PK2" in msg
    assert r("projects/A/answers.json", cloud) == '{"a": "v2-PK2"}'        # работа ПК2 цела
    ok, msg = T.sync_out(str(cloud), force=True)                           # явное подтверждение
    assert ok, msg
    assert r("projects/A/answers.json", cloud) == '{"a": "v1"}'


def test_d13_normal_alternation_needs_no_confirm(env, monkeypatch):
    """ПК2 выгрузил → ПК1 забрал → ПК1 поработал и выгружает: вопрос не нужен."""
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    _other_pc_upload(T, cloud, w, '{"a": "v2-PK2"}', monkeypatch)
    ok, msg = T.sync_in(str(cloud))
    assert ok, msg
    assert r("projects/A/answers.json") == '{"a": "v2-PK2"}'
    w("projects/A/answers.json", '{"a": "v3-PK1"}')
    ok, msg = T.sync_out(str(cloud))
    assert ok, msg


def test_d13_interrupted_upload_is_not_accepted(env, monkeypatch):
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    w("projects/A/answers.json", '{"a": "X2"}')
    monkeypatch.setattr(T, "_robocopy", lambda s, d: (False, "robocopy code 11: файл занят"))
    ok, msg = T.sync_out(str(cloud))
    assert not ok and "НЕ завершена" in msg
    assert not (cloud / T.MANIFEST_NAME).exists()          # признак законченной выгрузки снят
    ok, msg = T.sync_in(str(cloud))
    assert not ok and "манифест" in msg.lower()


def test_d13_preview_and_confirm_for_lost_objects(env, monkeypatch):
    """Локально появился объект Б (в облаке его нет): «Забрать» без подтверждения не идёт и называет Б."""
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    w("projects.json", json.dumps({"A": "A", "B": "B"}))
    w("projects/B/answers.json", '{"b": "только локально"}')
    pv = T.sync_in_preview(str(cloud))
    assert pv["needs_confirm"] and pv["lost"] == ["B"] and "ПРОПАДУТ объекты" in pv["text"]
    ok, msg = T.sync_in(str(cloud))
    assert not ok and msg.startswith(T.NEED_CONFIRM) and "B" in msg
    assert r("projects/B/answers.json") == '{"b": "только локально"}'      # ничего не тронуто


def test_d13_backups_are_dated_and_not_overwritten(env, monkeypatch):
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    w("projects.json", json.dumps({"A": "A", "B": "B"}))
    w("projects/B/answers.json", '{"b": "только локально"}')
    ok, msg = T.sync_in(str(cloud), force=True)
    assert ok, msg
    first = T._backup_dir()
    assert r("projects/B/answers.json", first) == '{"b": "только локально"}'
    assert first.parent.name.endswith(".backups")
    # Повтор без изменений оставляет предыдущую страховочную копию.
    assert T.sync_in(str(cloud), force=True)[0]
    assert T._backup_dir() == first and r("projects/B/answers.json", first)
    w("projects/A/answers.json", '{"a": "новая правка"}')
    # доработка по проверке: копия ОДНА; сорвалась новая — прежняя цела, недоделанной папки нет
    real = T._robocopy
    monkeypatch.setattr(T, "_robocopy", lambda s, d: (False, "robocopy code 16: нет места")
                        if ".backups" in str(d) else real(s, d))
    ok, msg = T.sync_in(str(cloud), force=True)
    assert not ok and "не тронута" in msg
    assert [d.name for d in first.parent.iterdir()] == [first.name]
    assert r("projects/B/answers.json", first) == '{"b": "только локально"}'
    monkeypatch.setattr(T, "_robocopy", real)
    ok, msg = T.sync_in(str(cloud), force=True)
    assert ok, msg
    second = T._backup_dir()
    assert r("projects/A/answers.json", second) == '{"a": "новая правка"}'
    assert second != first and [d.name for d in first.parent.iterdir()] == [second.name]   # одна копия


def test_d13_local_changes_after_last_sync_reported(env, monkeypatch):
    import os
    import time
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    p = root / "projects" / "A" / "answers.json"
    p.write_text('{"a": "v3-после-выгрузки"}', encoding="utf-8")
    future = time.time() + 600
    os.utime(p, (future, future))
    pv = T.sync_in_preview(str(cloud))
    assert pv["needs_confirm"] and any("answers.json" in c for c in pv["changes"])


def test_d13_blocked_during_section_generation(env, monkeypatch):
    T, root, cloud, w, r = env
    from pmoos.projects import register_project
    from pmoos.pipeline import section_gen as G
    register_project("A")
    st = G.read_state("A")
    st.update({"status": "running", "pid": 1})
    G.write_state("A", st)                                                  # свежий пульс
    ok, msg = T.sync_out(str(cloud))
    assert not ok and "генерация" in msg


def test_d13_cli_asks_yes_no(env, monkeypatch, capsys):
    T, root, cloud, w, r = env
    assert T.sync_out(str(cloud))[0]
    _other_pc_upload(T, cloud, w, '{"a": "v2-PK2"}', monkeypatch)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert T.main(["out", str(cloud)]) == 2
    assert r("projects/A/answers.json", cloud) == '{"a": "v2-PK2"}'
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert T.main(["in", str(cloud)]) == 0
    out = capsys.readouterr().out
    assert "Придёт: выгрузка компьютера NOUT-PK2" in out
    assert r("projects/A/answers.json") == '{"a": "v2-PK2"}'
