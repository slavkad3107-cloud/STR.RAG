"""Несохранённый ввод не подменяет карточки, их согласование или источники."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from unittest.mock import patch
from uuid import uuid4

import pytest

from app.gui import server as gui
from pmoos.paths import data_root, project_paths
from pmoos.pipeline import block1_answers as b, input_recovery as recovery
from pmoos.projects import create_project, export_project

PROJECT = "Проба"
NOTE = "Сверить состав и режимы работы техники."


def read(project=PROJECT):
    return gui.api_answers({"project": project}, {})


def call(action, entry, **args):
    return gui.api_answer_input({}, dict(entry, action=action, **args))


def make(project=PROJECT, pos=0, fields=None):
    info = read(project)
    a = info["answers"][pos]
    m = info["recovery"]
    return dict(project=project, key=uuid4().hex, scope=m["scope"],
                item=dict(number=str(a["number"]), revision=a["revision"], remark=a["remark"],
                          sheet=m["sheet"], fields=fields or {"missing_data": NOTE}))


def submit(entry):
    e = entry["item"]
    return gui.api_answer_edit({}, dict(project=entry["project"], number=e["number"],
                               revision=e["revision"], fields=e["fields"], track_input=True,
                               scope=entry["scope"], sheet=e["sheet"]))


def open_copy(entry):
    item = entry["item"]
    return call("restore", entry, number=item["number"], revision=item["revision"])


@pytest.fixture
def project():
    create_project(PROJECT)
    b._save(PROJECT, dict(project=PROJECT, answers=[
        dict(number=str(n), remark="Том 6.2. Уточнить результаты.", status="draft",
             answer="", manual_start=True, sources=[], volume_edits={"6.2": {"edit_shall": "Фраза."}})
        for n in (31, 32)]))
    return project_paths(PROJECT)


@pytest.mark.parametrize("fields", [
    {"answer": "Строка 1\nСтрока 2"}, {"edit_location": "Том 6.2"},
    {"edit_was": "«Цитата»"}, {"edit_shall": ""}, {"attachments": "Письмо"},
    {"missing_data": NOTE}, {"volume_edits": {"6.2": {"edit_shall": "Фраза 2."}}},
    {"edit_was": "<script>", "edit_shall": "</textarea>"},
    {"correction": "Описание правки — строка для ведомости."},
])
def test_review_only(project, fields):
    old = project["answers"].read_bytes()
    e = make(fields=fields)
    e.update(call("save", e))
    assert read()["recovery"]["items"][0]["number"] == "31"
    assert call("view", e)["current"] and open_copy(e)["item"]["fields"] == fields
    assert project["answers"].read_bytes() == old
    assert not project["decisions"].exists()
    call("discard", e)
    assert not read()["recovery"]["items"]
    with pytest.raises(ValueError):
        open_copy(e)


@pytest.mark.parametrize("bad", [
    {"status": "accepted"}, {"force_apply": "да"}, {"confirmed_requisites": "да"},
    {"attachments": ["Том"]}, {"answer": None}, {"missing_data": "\x00"},
    {"volume_edits": {"6.2": {"status": "accepted"}}}, {"volume_edits": []},
    {"volume_edits": {"6.1": {}}}, {"answer": "ы" * 1050000},
])
def test_reject_non_editor_data(project, bad):
    with pytest.raises(ValueError):
        call("save", make(fields=bad))
    assert not read()["recovery"]["items"]


@pytest.mark.parametrize("key", ["../draft", "D:\\file", "not-a-key", "", None, 1])
def test_private_names(project, key):
    with pytest.raises(ValueError):
        call("save", make(), key=key)


def test_two_windows_and_conflicting_updates(project):
    e, other = make(), make(fields={"answer": "Другой текст."})
    with ThreadPoolExecutor(2) as pool:
        a, c = pool.map(lambda x: call("save", x), [e, other])
    e.update(a)
    other.update(c)
    assert len(read()["recovery"]["items"]) == 2
    old = deepcopy(e)
    e["item"]["fields"] = {"answer": "Обновление."}
    e.update(call("save", e))
    for action in ("view", "save", "discard"):
        with pytest.raises(ValueError):
            call(action, old)
    assert open_copy(e)["item"]["fields"] == {"answer": "Обновление."}
    call("discard", e)
    assert open_copy(other)["item"]["fields"] == other["item"]["fields"]


@pytest.mark.parametrize("how", ["question", "attachment", "index", "sheet", "removed", "answer"])
def test_stale_copy(project, how):
    f = project["root"] / "tmp_uploads" / "документы" / "ПОС.pdf"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"old")
    data = b.load_answers(PROJECT)
    data["answers"][0]["sources"] = [{"file": "документы/ПОС.pdf", "loc": "лист 1"}]
    b._save(PROJECT, data)
    e = make()
    e.update(call("save", e))
    assert open_copy(e)["current"]
    if how == "attachment":
        f.write_bytes(b"other")
    elif how == "index":
        (project["root"] / "versions.json").write_text("{}", encoding="utf8")
    elif how == "sheet":
        project["remarks_dir"].mkdir(exist_ok=True)
        (project["remarks_dir"] / "Новая.txt").write_text("Новые вопросы.", encoding="utf8")
    else:
        if how == "removed":
            data["answers"].pop(0)
        elif how == "question":
            data["answers"][0]["remark"] = "Другой вопрос."
        else:
            data["answers"][0]["answer"] = "Другая запись."
        b._save(PROJECT, data)
    before = project["answers"].read_bytes()
    result = call("view", e)
    assert not result["current"] and result["item"]["fields"]["missing_data"] == NOTE
    with pytest.raises(ValueError):
        open_copy(e)
    with pytest.raises((ValueError, KeyError)):
        submit(e)
    assert before == project["answers"].read_bytes()


def test_replacement_same_name(project):
    e = make()
    e.update(call("save", e))
    data = b.load_answers(PROJECT)
    project["root"].rename(project["root"].with_name("Предыдущий"))
    b._save(PROJECT, data)
    assert read()["answers"][0]["revision"] == e["item"]["revision"]
    assert not read()["recovery"]["items"]
    with pytest.raises(ValueError):
        call("view", e)
    with pytest.raises(ValueError):
        submit(e)


def test_official_save_requires_new_revision(project):
    e = make()
    e.update(call("save", e))
    old = b.load_answers(PROJECT)
    result = submit(e)
    new = b.load_answers(PROJECT)
    assert result["status"] == "draft" and result["saved_revision"] == read()["answers"][0]["revision"]
    assert new["answers"][0]["missing_data"] == NOTE and new["answers"][1] == old["answers"][1]
    assert not call("view", e)["current"]
    with pytest.raises(ValueError):
        open_copy(e)
    call("discard", e)
    assert b.load_answers(PROJECT) == new


def test_newer_neighbor_during_validation(project, monkeypatch):
    e = make()
    e.update(call("save", e))

    def inject(*args):
        d = b.load_answers(PROJECT)
        d["answers"][1]["answer"] = "Принципиально новая запись."
        project["answers"].write_text(json.dumps(d), encoding="utf8")

    monkeypatch.setattr(b, "_novol_added_flags", inject)
    with pytest.raises(ValueError, match="изменились ответы"):
        submit(e)
    saved = b.load_answers(PROJECT)
    assert saved["answers"][1]["answer"] == "Принципиально новая запись."
    assert not saved["answers"][0].get("missing_data") and call("view", e)["item"]["fields"]["missing_data"]


def test_corrupt_or_unwritable(project):
    e = make()
    e.update(call("save", e))
    path = data_root() / "_answer_input" / e["scope"] / (e["key"] + ".json")
    before = path.read_bytes()
    change = deepcopy(e)
    change["item"]["fields"]["answer"] = "Добавить."
    with patch.object(recovery.os, "replace", side_effect=OSError("Нет места")):
        with pytest.raises(OSError):
            call("save", change)
    assert path.read_bytes() == before and not list(path.parent.glob("*.tmp"))
    assert open_copy(e)["item"] == e["item"]
    path.write_text("{}", encoding="utf8")
    assert read()["recovery"]["damaged"] == 1
    with pytest.raises(ValueError):
        call("view", e)
    assert len(read()["answers"]) == 2


def test_no_input_in_export(project):
    from zipfile import ZipFile
    e = make()
    call("save", e)
    with ZipFile(export_project(PROJECT)) as z:
        assert not any(e["key"] in k or "_answer_input" in k for k in z.namelist())



@pytest.mark.parametrize("event", ["in", "cancel", "rollback", "no_space"])
def test_new_database_same_folder(tmp_path, monkeypatch, event):
    from pmoos.core import transfer
    root = tmp_path / "Данные"
    root.mkdir()
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    monkeypatch.setattr(transfer, "_acquire_qdrant", lambda: (type("Lock", (), {"close": lambda s: None})(), ""))
    create_project(PROJECT)
    b._save(PROJECT, dict(project=PROJECT, answers=[
        dict(number="31", remark="Том 6.2.", status="draft", answer="", sources=[])]))
    entry = make()
    entry.update(call("save", entry))
    dest = str(tmp_path / "Папка" / "STR.RAG_BASE")
    assert transfer.sync_out(dest)[0]
    assert open_copy(entry)["current"]
    preview = transfer.sync_in_preview(dest)
    assert preview["needs_confirm"] and "незавершённый ввод" in preview["text"]
    if event == "no_space":
        monkeypatch.setattr(recovery, "_write_bytes", lambda *args: (_ for _ in ()).throw(OSError("Нет места")))
    if event == "rollback":
        real = transfer._robocopy
        monkeypatch.setattr(transfer, "_robocopy",
                            lambda src, dst: (False, "Остановка") if str(src) == dest else real(src, dst))
    ok, msg = transfer.sync_in(dest, force=event != "cancel")
    if event == "in":
        assert ok, msg
        assert not read()["recovery"]["items"]
        with pytest.raises(ValueError):
            open_copy(entry)
        with pytest.raises(ValueError):
            submit(entry)
        assert not recovery.has_input(root)
    else:
        assert not ok and open_copy(entry)["current"]
        if event == "rollback":
            assert "ВОССТАНОВЛЕНА" in msg
