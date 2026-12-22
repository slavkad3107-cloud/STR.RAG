"""Регрессии на границе повторной проверки и выпуска корректировки. Только синтетика."""
import json
import os

import pytest
from docx import Document

from app.gui import server
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block, volumes as V

PROJECT = "Проверка перед записью"
OLD = "Высота источника выбросов загрязняющих веществ в атмосферный воздух составляет 5 м."
NEW = "Высота источника выбросов загрязняющих веществ в атмосферный воздух составляет 8 м."


@pytest.fixture
def case():
    pp = project_paths(PROJECT)
    source = server._corr_dir(PROJECT) / "Том 6.1.docx"
    doc = Document()
    for para in ("1. Общие положения", OLD, "Описание всех мероприятий по охране окружающей среды. " * 7):
        doc.add_paragraph(para)
    doc.save(source)
    entry = dict(number="1", status="accepted", remark="Уточнить высоту источника выбросов.",
                 answer="Высота уточнена.", edit_location="Том 6.1", target_volumes=["6.1"],
                 edit_was=OLD, edit_shall=NEW, was_verified=True, sources=[])
    pp["answers"].write_text(json.dumps({"answers": [entry]}, ensure_ascii=False), encoding="utf-8")
    pp["out"].mkdir(exist_ok=True)
    (pp["out"] / "Том 6.1_КОРР.docx").write_bytes(source.read_bytes())
    return pp, source


def output(pp):
    return {f.name: f.read_bytes() for f in pp["out"].iterdir()}


def write():
    return server.api_corr_write({}, {"project": PROJECT})


@pytest.mark.parametrize("reason", ["exception", "missing", "new", "deleted", "edited", "same_number"])
def test_failed_reverification_keeps_previous_outputs(case, monkeypatch, reason):
    pp, source = case
    old = output(pp)
    verify = V.reverify_answers

    def during(project, work):
        if reason == "exception":
            raise RuntimeError("том не читается")
        result = verify(project, work)
        data = block.load_answers(project)
        if reason == "new":
            data["answers"].append(dict(data["answers"][0], number="2"))
        elif reason == "deleted":
            data["answers"].clear()
        elif reason == "edited":
            data["answers"][0]["confirmed_requisites"] = ["подтверждено экспертом"]
        elif reason == "same_number":
            data["answers"][0]["remark"] = "Совсем другое замечание"
        block._save(project, data)
        return result

    if reason == "missing":
        monkeypatch.setattr(V, "volume_texts", lambda project: {})
    monkeypatch.setattr(V, "reverify_answers", during)
    response = write()
    assert response["failed"] and response["reverify_error"]
    assert not any(response[k] for k in ("names", "outputs", "report"))
    assert output(pp) == old and source.is_file()
    if reason == "edited":
        row = block.load_answers(PROJECT)["answers"][0]
        assert row["confirmed_requisites"] == ["подтверждено экспертом"]
    if reason == "same_number":
        assert block.load_answers(PROJECT)["answers"][0]["remark"] == "Совсем другое замечание"


@pytest.mark.parametrize("reason", ["answers", "source"])
def test_changed_between_verification_and_write(case, monkeypatch, reason):
    pp, source = case
    old = output(pp)
    verify = block.reverify_answers_locked

    def after(project):
        result = verify(project)
        if reason == "answers":
            block.set_decision(project, "1", status="rejected")
        else:
            doc = Document(source)
            doc.paragraphs[1].text = NEW
            doc.save(source)
        return result

    monkeypatch.setattr(block, "reverify_answers_locked", after)
    with pytest.raises(RuntimeError, match="За время проверки изменились"):
        write()
    assert output(pp) == old


def test_caches_follow_content_even_if_date_and_text_length_match(case):
    pp, source = case
    first = V.volume_texts(PROJECT)
    before = V._vol_key("6.1", first)
    assert "5" in V._vol_num_index("6.1", first["6.1"])
    times = source.stat()
    doc = Document(source)
    doc.paragraphs[1].text = NEW
    doc.save(source)
    os.utime(source, ns=(times.st_atime_ns, times.st_mtime_ns))
    second = V.volume_texts(PROJECT)
    assert NEW in second["6.1"] and len(second["6.1"]) == len(first["6.1"])
    assert V._vol_key("6.1", second) != before
    idx = V._vol_num_index("6.1", second["6.1"])
    assert "8" in idx and "5" not in idx
    assert write()["names"] == ["Том 6.1_КОРР.docx"]

