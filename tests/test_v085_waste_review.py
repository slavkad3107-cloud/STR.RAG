"""Проверка расчёта на тех же байтах, что в открытом PDF."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace

import pytest

from app.gui import server
from pmoos.output import page_review, source_page, waste_review
from pmoos.pipeline import block1_answers as answers

shared = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_review.py")))
case = shared["case"]
stamp = shared["stamp"]
pdf = runpy.run_path(str(Path(__file__).with_name("test_v085_waste_tables.py")))["_pdf"]


def ready(case, **options):
    case.upload.parent.mkdir(exist_ok=True)
    case.raw = pdf(**options)
    case.sha = case.info["raw_sha"] = hashlib.sha256(case.raw).hexdigest()
    case.save()
    q = shared["previous"]["start"](case, retrieved_sources=[case.source])
    return dict(q, page="1", shown_sha=case.sha, check="waste")


@pytest.mark.parametrize("found,stored", [(False, False), (True, True)])
def test_real_page_matched_without_changes(case, found, stored):
    q = ready(case)
    if found:
        q["pool"] = "found"
    if stored:
        case.upload.write_bytes(case.raw)
        q.update(shared["previous"]["args"](case))
    else:
        assert server.api_source_page(q, b"")["missing"]
    before = stamp(case)
    result = server.api_source_page(q, b"" if stored else case.raw)
    assert (result["file"], result["sha256"], result["page"], result["pages"]) == (case.file, case.sha, 1, 1)
    assert "image" not in result
    t, = result["tables"]
    assert t["number"] == "12.30" and t["start"] == 1
    assert t["page_size"] == [750, 610] and len(t["checks"]) >= 12
    assert all(c["ok"] for c in t["checks"])
    assert t["rows"][1]["K_raw"] == "120/240=0,50"
    assert t["rows"][0]["V"] == "1,650" and t["total"]["M"] == "0,343"
    assert len(t["rows"][0]["cell_boxes"]) == 7 and len(t["total"]["cell_boxes"]) == 3
    assert stamp(case) == before


def test_wrong_total_and_mass_flagged_independently(case):
    q = ready(case, changes={(2, 6): "0,222", (4, 5): "8,111\n(0,024 м3 в день)"})
    before = stamp(case)
    t, = server.api_source_page(q, case.raw)["tables"]
    diff = {(c["printed"], c["calculated"]) for c in t["checks"] if not c["ok"]}
    assert {("0,222", "0,223"), ("8,111", "2,850"), ("0,343", "0,342")} <= diff
    assert stamp(case) == before


@pytest.mark.parametrize("options", [dict(mode="white"), dict(caption="Объём работ"), dict(skip=4)])
def test_no_guessing_if_table_unclear(case, options):
    q = ready(case, **options)
    assert server.api_source_page(q, case.raw)["tables"] == []


@pytest.mark.parametrize("input_change", [
    {"check": "unknown"}, {"shown_sha": ""}, {"shown_sha": "f" * 64},
    {"ordinal": "-1"}, {"page": "0"}, {"revision": "old"}, {"number": "18"},
])
def test_bad_request_never_starts_worker(case, monkeypatch, input_change):
    q = ready(case)
    monkeypatch.setattr(waste_review, "analyze", lambda *a: pytest.fail("Запуск без подтверждения"))
    with pytest.raises((ValueError, KeyError)):
        server.api_source_page(dict(q, **input_change), case.raw)


@pytest.mark.parametrize("changed", ["card", "index", "file"])
def test_stale_review_refused(case, monkeypatch, changed):
    q = ready(case)
    case.upload.write_bytes(case.raw)
    q.update(shared["previous"]["args"](case))
    observed = []

    def replace(raw, page):
        observed.append(True)
        if changed == "card":
            data = answers.load_answers(case.project)
            data["answers"][0]["answer"] = "Изменено во время расчёта"
            answers._save(case.project, data)
        elif changed == "index":
            case.index["index_generation"] = "new"
            case.save()
        else:
            case.upload.write_bytes(raw + b"X")
        return dict(pages=1, tables=[])
    monkeypatch.setattr(waste_review, "analyze", replace)
    with pytest.raises(ValueError):
        server.api_source_page(q, b"")
    assert observed == [True]


def test_one_confirmed_file_and_mode_only(case, monkeypatch):
    q = ready(case)
    monkeypatch.setattr(waste_review, "analyze", lambda *a: pytest.fail("Не запрошено или заменён PDF"))
    assert "image" in server.api_source_page(dict(q, check=""), case.raw)
    with pytest.raises(ValueError, match="сумма"):
        server.api_source_page(q, case.raw + b"x")
    with pytest.raises(ValueError, match="один вид"):
        source_page.read_page(case.project, case.file, case.sha, 1, case.raw, noise=True, waste=True)


@pytest.mark.parametrize("row", [None, [], {}, {"start": True}, {"start": 2}, {"start": 1},
                                  {"start": 1, "page": 1, "number": "1", "issues": ["?"]}])
def test_invalid_worker_result(monkeypatch, row):
    out = page_review._MARKER + json.dumps(dict(pages=1, tables=[row])).encode()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    with pytest.raises(ValueError, match="вручную"):
        waste_review.analyze(b"x", 1)


def test_isolated_worker_timeout(monkeypatch):
    def timeout(args, **kw):
        assert "pmoos.output.waste_review" in args
        assert "PROVIDER_API_KEY" not in kw["env"] and kw["env"]["STRRAG_LOCAL_ONLY"] == "1"
        assert kw["input"] == b"PDF" and 0 < kw["timeout"] <= 30
        raise subprocess.TimeoutExpired(args, kw["timeout"])
    monkeypatch.setenv("PROVIDER_API_KEY", "example")
    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ValueError, match="вручную"):
        waste_review.analyze(b"PDF", 1)


@pytest.mark.parametrize("change", [
    lambda t: t["rows"].pop(),
    lambda t: t["raw"].append(t["raw"][-1]),
    lambda t: t["rows"][0].update(boxes=t["rows"][1]["boxes"]),
    lambda t: t["rows"][0].update(people="99"),
    lambda t: t["rows"][1].update(line=3),
    lambda t: t["total"].update(V="2,111"),
    lambda t: t.update(number="5.1"),
])
def test_worker_rows_still_correspond_to_grid(monkeypatch, change):
    import fitz
    from pmoos.output import waste_tables
    with fitz.open(stream=pdf(), filetype="pdf") as doc:
        t, = waste_tables.extract(doc, 1)
    change(t)
    out = page_review._MARKER + json.dumps(dict(pages=1, tables=[dict(start=1, **t)])).encode()
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    with pytest.raises(ValueError, match="вручную"):
        waste_review.analyze(b"x", 1)
