"""Сверка с редакцией ведомости и исходного тома. Без моделей и реальных данных."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from zipfile import ZipFile, ZipInfo

import pytest

from app.gui import server as gui
from pmoos import projects
from pmoos.ingest.remark_files import versions
from pmoos.output import diesel_protocol as journal, diesel_review as dr
from pmoos.paths import data_root, project_paths
from pmoos.pipeline import block1_answers as b
from pmoos.pipeline.remark_review import _file_id

PROJECT = "Отчёт участка"
PDF = "ООС том 8.2.pdf"
RAW = b"%PDF-1.6 test"
QUESTION = ("Уточнить принятый в расчёте рассеивания загрязняющих веществ в приземном слое атмосферы "
            "на период реконструкции объекта объём газовоздушной смеси для ДЭС (ИЗА № 5200, № 5201) "
            "согласно данным расчёта источников выбросов в атмосферу (приложение 3.1). "
            "Том 8.2, приложение 4.2. Том 8.2, приложение 3.1.")
NOTE = "Режимы не сверены\n0,21\u202fм³/с <проверить>."


def dump(path, val):
    path.write_text(json.dumps(val, ensure_ascii=False), encoding="utf-8")


def analyze(raw, page=1):
    assert raw == RAW
    return dict(pages=30, title=dict(token="8.2", pk="2", count=1, code="УЧ/ООС2"),
                hits=[dict(role=r, page=n, lines=["Строка", "Объект 2 этап"], image="PNG")
                      for n, r in enumerate(dr._ROLES, 10)],
                calc=dict(source="5200", flow="0,123", standard="ГОСТ Р 11111-2010", matches=True,
                          site="1", shop="2", page=10),
                rows=[dict(source=s, sign="+", site="1", shop="2", flow="0,21")
                      for s in ("5200", "5201")])


@pytest.fixture
def obj(monkeypatch):
    projects.create_project(PROJECT)
    paths = project_paths(PROJECT)
    paths["remarks_dir"].mkdir(exist_ok=True)
    sheet = paths["remarks_dir"] / "Лист (2).pdf"
    sheet.write_bytes(b"sheet")
    a = dict(number="7", remark=QUESTION, target_volumes=["8.2"], oos_volume=PDF, sources=[],
             answer="Нужен расчёт.", status="accepted", calc_task="Пересчитать по ГОСТ Р 11111-2020")
    b._save(PROJECT, dict(project=PROJECT, count=1, answers=[a], remarks_file=_file_id(sheet)))
    dump(paths["versions"], dict(groups={"8.2": dict(current_file=PDF, versions=[
        dict(file=PDF, is_current=True)])}))
    dump(paths["index_state"], dict(status="done", files={PDF: dict(
        status="done", raw_sha=hashlib.sha256(RAW).hexdigest())}, index_generation="demo"))
    original = paths["root"] / "corr_sources" / "_orig" / PDF
    original.parent.mkdir(exist_ok=True, parents=True)
    original.write_bytes(RAW)
    monkeypatch.setattr(dr, "analyze", analyze)
    return dict(paths, sheet=sheet, pdf=original, log=paths["root"] / "diesel_checks")


def revision(project=PROJECT):
    answers = b.load_answers(project)["answers"]
    return gui._answer_card(answers[0], gui._answer_context(project, answers))[1]


def request(action, project=PROJECT, **args):
    body = dict(project=project, number="7", action="diesel_" + action)
    if action != "history":
        body["revision"] = revision(project)
    return gui.api_source_review({}, {**body, **args})


def preview(project=PROJECT):
    return request("preview", project)["protocol"]


def record(token, **kw):
    return request("record", token=token, **kw)


def state(obj):
    return {f.relative_to(obj["root"]): f.read_bytes() for f in obj["root"].rglob("*")
            if f.is_file() and obj["log"] not in f.parents}


def test_read_record_reopen(obj):
    before, rev = state(obj), revision()
    result = preview()
    assert result["token"] and result["history"] == [] and not obj["log"].exists()
    first = record(result["token"], note=NOTE)
    assert first["saved"] and len(first["history"]) == 1
    entry = first["history"][0]
    assert entry["current"] and entry["note"] == NOTE
    report = entry["basis"]["report"]
    assert [s["page"] for s in report["sheets"]] == list(range(10, 15))
    assert "PNG" not in repr(entry) and report["rows"][0]["different"]
    assert report["rows"][1]["coverage"] == "none"
    assert any("не подтверждён" in s for s in report["notes"])
    assert preview()["history"] == first["history"]
    old = request("history")["history"][0]
    assert not old["current"] and old["reason"] and old["basis"] == entry["basis"]
    assert not record(result["token"], note=NOTE)["saved"]
    assert record(result["token"])["saved"]
    assert request("history")["total"] == 2
    assert revision() == rev and state(obj) == before


def test_identical_tabs(obj):
    token = preview()["token"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        flags = list(pool.map(lambda _: record(token, note="одна запись")["saved"], range(2)))
    assert sorted(flags) == [False, True] and len(list(obj["log"].iterdir())) == 1


@pytest.mark.parametrize("invalid", [
    {"number": ""}, {"project": ""}, {"revision": None}, {"revision": ""}, {"token": "e"*64},
    {"token": ""}, {"token": {}}, {"note": "х"*1001}, {"note": "текст\0"}, {"note": False},
    {"calc": {"flow": "0,25"}}, {"rows": []}, {"notes": []}, {"current": True}, {"offset": 1},
])
def test_bad_request(obj, invalid):
    body = dict(project=PROJECT, number="7", action="diesel_record", revision=revision(),
                token=preview()["token"])
    with pytest.raises(ValueError):
        gui.api_source_review({}, {**body, **invalid})
    assert not obj["log"].exists()


def test_legacy_without_link(obj):
    data = b.load_answers(PROJECT)
    data.pop("remarks_file")
    b._save(PROJECT, data)
    view = request("preview")
    assert len(view["hits"]) == 5 and not view["protocol"]["token"]
    assert "ведомост" in view["protocol"]["warning"]
    with pytest.raises(ValueError):
        record("a"*64)
    assert not obj["log"].exists()


@pytest.mark.parametrize("change", ["calc_task", "user_answer", "edit_was_unverified",
                                     "source_journal", "status", "target_volumes"])
def test_different_card(obj, change):
    rev, token = revision(), preview()["token"]
    record(token)
    data = b.load_answers(PROJECT)
    data["answers"][0][change] = {"target_volumes": ["9.9"], "source_journal": [],
                                  "status": "edited"}.get(change, "Другая запись")
    b._save(PROJECT, data)
    with pytest.raises(ValueError):
        record(token, revision=rev)
    with pytest.raises(ValueError):
        record(token)
    if change != "target_volumes":
        view = preview()
        assert view["token"] != token and not view["history"][0]["current"]
    assert request("history")["total"] == 1


@pytest.mark.parametrize("field", ["sheet", "pdf", "version", "uploads", "index", "gone"])
def test_change_before_publish(obj, monkeypatch, field):
    token = preview()["token"]
    record(token)
    old = journal.verify_pdf

    def change_file(project, current):
        old(project, current)
        if field in ("sheet", "pdf"):
            path = obj[field]
            t = path.stat()
            path.write_bytes(path.read_bytes()[:-1]+b"X")
            os.utime(path, ns=(t.st_atime_ns, t.st_mtime_ns))
        elif field == "version":
            dump(obj["versions"], {})
        elif field == "index":
            dump(obj["index_state"], {"status": "busy"})
        elif field == "gone":
            obj["pdf"].unlink()
        else:
            obj["uploads"].mkdir(exist_ok=True)
            (obj["uploads"] / PDF).write_bytes(b"wrong")

    monkeypatch.setattr(journal, "verify_pdf", change_file)
    with pytest.raises(ValueError):
        record(token, note=NOTE)
    assert request("history")["total"] == 1
    assert not list(data_root().glob("diesel-*"))


def test_damaged_and_failed_write(obj, monkeypatch):
    token = preview()["token"]
    record(token)
    first, = obj["log"].iterdir()
    first.write_bytes(b'{"broken":')
    with pytest.raises(ValueError, match="повреждена"):
        record(token)
    with monkeypatch.context() as mp:
        def fail(fd):
            raise OSError("disk full")
        mp.setattr(journal.os, "fsync", fail)
        with pytest.raises(ValueError, match="записать"):
            record(token, note=NOTE)
    assert not list(data_root().glob("diesel-*"))
    assert first.read_bytes() == b'{"broken":'
    assert record(token, note=NOTE)["saved"]
    log = request("history")
    assert log["warning"] and log["total"] == 1 and log["history"][0]["note"] == NOTE


def test_same_number_different_objects(obj):
    record(preview()["token"])
    projects.create_project("Другой")
    project_paths("Другой")
    assert request("history", project="Другой")["history"] == []
    assert not project_paths("Другой")["answers"].exists()
    assert request("history", number="8")["history"] == []
    with pytest.raises((ValueError, FileNotFoundError)):
        request("history", project="Удалён")
    assert not (data_root() / "projects" / "Удалён").exists()


@pytest.mark.parametrize("offset", [-1, True, 0.1, "1"])
def test_bad_offset(obj, offset):
    with pytest.raises(ValueError):
        request("history", offset=offset)


def test_archive_order_reimport(obj, monkeypatch):
    monkeypatch.setattr(journal, "_LIMIT", 2)
    token = preview()["token"]
    for s in ("первая", "вторая", "третья"):
        record(token, note=s)
    duplicate = record(token, note="первая")
    assert not duplicate["saved"] and duplicate["offset"] == 2
    assert duplicate["history"][0]["note"] == "первая"
    old = obj["remarks_dir"] / "Лист.pdf"
    old.write_bytes(b"old")
    t = obj["sheet"].stat().st_mtime_ns
    os.utime(old, ns=(t-500_000, t-500_000))
    assert versions(obj["remarks_dir"])[0] == obj["sheet"]
    other = projects.import_project(projects.export_project(PROJECT))
    assert other != PROJECT
    view = preview(other)
    assert view["token"] != token and all(i["current"] for i in view["history"])
    assert view["more"] and [i["note"] for i in view["history"]] == ["третья", "вторая"]
    assert request("history", other, offset=2)["history"][0]["note"] == "первая"
    assert not request("history", other)["history"][0]["current"]
    assert request("history", other, offset=3)["history"] == []


def test_zip_does_not_reactivate_old_form(obj):
    record(preview()["token"])
    new = obj["remarks_dir"] / "А.pdf"
    new.write_bytes(b"new")
    after = obj["sheet"].stat().st_mtime + 10
    os.utime(new, (after, after))
    other = projects.import_project(projects.export_project(PROJECT))
    assert versions(project_paths(other)["remarks_dir"])[0].name == "А.pdf"
    assert not preview(other)["token"]
    assert request("history", other)["total"] == 1


def test_zip_without_original(obj):
    record(preview()["token"])
    obj["pdf"].unlink()
    other = projects.import_project(projects.export_project(PROJECT))
    with pytest.raises(ValueError):
        preview(other)
    assert request("history", other)["history"][0]["reason"]


def test_zip_legacy_dates(obj):
    path = obj["root"].parent.parent / "прежний.zip"
    with ZipFile(path, "x") as z:
        z.writestr("_project.json", '{"project":"Дорога"}')
        for n, year in (("А.pdf", 2021), ("Б.pdf", 2020)):
            z.writestr(ZipInfo("remarks/" + n, (year, 1, 1, 0, 0, 0)), b"form")
    other = projects.import_project(path)
    assert versions(project_paths(other)["remarks_dir"])[0].name == "А.pdf"


@pytest.mark.parametrize("order", [["a"], [["../Лист.pdf", 1]], [["Лист.pdf", -1]], [["a", True]], {}])
def test_zip_invalid_order(obj, order):
    path = obj["root"].parent.parent / "испорчен.zip"
    with ZipFile(path, "x") as z:
        z.writestr("_project.json", json.dumps(dict(project="Новый", remarks_order=order)))
        z.writestr("remarks/Лист.pdf", b"form")
    with pytest.raises(ValueError, match="порядок"):
        projects.import_project(path)
    assert not (obj["root"].parent / "Новый").exists()


@pytest.mark.parametrize("pick", ["А новая.pdf", "Я Прежняя + 15%.pdf"])
def test_old_zip_tied_forms_require_explicit_choice(obj, pick, monkeypatch):
    zpath = obj["root"].parent.parent / "старый.zip"
    names = ["А новая.pdf", "Я Прежняя + 15%.pdf"]
    with ZipFile(zpath, "x") as z:
        z.writestr("_project.json", '{"project":"Новый"}')
        for name in names:
            z.writestr(ZipInfo("remarks/" + name, (2022, 1, 1, 0, 0, 0)), name.encode())
        z.writestr(ZipInfo("remarks/Давний.pdf", (2019, 1, 1, 0, 0, 0)), b"older")
    monkeypatch.setattr(gui, "_import_base_note", lambda project: "")
    raw = zpath.read_bytes()
    with pytest.raises(projects.RemarkChoiceRequired):
        projects.import_project(zpath)
    view = gui.api_project_import({}, raw)
    assert view["ok"] is False and view["choices"] == names
    options = dict(remark_choice=pick, archive_sha=view["archive_sha"])
    with pytest.raises(ValueError, match="Архив изменился"):
        gui.api_project_import(options, raw + b"!")
    assert not gui.api_project_import(dict(options, remark_choice="Давний.pdf"), raw)["ok"]
    assert not (data_root() / "projects" / "Новый").exists()
    created = gui.api_project_import(options, raw)["project"]
    assert created == "Новый"
    forms = versions(project_paths(created)["remarks_dir"])
    assert len(forms) == 3 and forms[0].name == pick and forms[0].read_bytes() == pick.encode()
    other = projects.import_project(projects.export_project(created))
    assert versions(project_paths(other)["remarks_dir"])[0].name == pick
