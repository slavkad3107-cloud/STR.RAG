"""Проверка расчёта по открытой странице без правки карточки и без запроса к модели."""
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace

import fitz
import pytest

from app.gui import server
from pmoos.output import noise_review as review, source_page as viewer
from pmoos.pipeline import block1_answers as answers

previous = runpy.run_path(str(Path(__file__).with_name("test_v069_review.py")))
case = previous["case"]


def ready(case, **kwargs):
    case.upload.parent.mkdir(exist_ok=True)
    with fitz.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((20, 20), "Test page")
        case.raw = pdf.tobytes()
    case.sha = hashlib.sha256(case.raw).hexdigest()
    case.info["raw_sha"] = case.sha
    case.save()
    return dict(previous["start"](case, **kwargs), page="2", check="noise", shown_sha=case.sha)


def stamp(case):
    return {f.relative_to(case.root): hashlib.sha256(f.read_bytes()).digest()
            for f in case.root.rglob("*") if f.is_file()}


@pytest.mark.parametrize("found", [False, True])
@pytest.mark.parametrize("stored", [False, True])
def test_review_does_not_change_any_file_or_approve(case, monkeypatch, found, stored):
    q = ready(case, retrieved_sources=[case.source])
    if found:
        q["pool"] = "found"
    if stored:
        case.upload.write_bytes(case.raw)
        q.update(previous["args"](case))
    else:
        missing = server.api_source_page(q, b"")
        assert missing["missing"] and "tables" not in missing
    before = stamp(case)

    def simulate(raw, page):
        assert raw == case.raw and page == 2
        return dict(pages=2, tables=[dict(number="1.1", start=2)])

    monkeypatch.setattr(review, "analyze", simulate)
    monkeypatch.setattr(viewer, "_render", lambda *a: pytest.fail("Повторная отрисовка"))
    result = server.api_source_page(q, b"" if stored else case.raw)
    assert result["tables"] == [dict(number="1.1", start=2)]
    assert result["file"] == case.file and result["sha256"] == case.sha
    assert result["page"] == result["pages"] == 2 and "image" not in result
    assert stamp(case) == before


def test_worker_real_pdf_no_grid(case):
    q = ready(case)
    before = stamp(case)
    result = server.api_source_page(q, case.raw)
    assert result["tables"] == [] and result["pages"] == 2
    assert stamp(case) == before


@pytest.mark.parametrize("change", [
    {"check": "unknown"}, {"shown_sha": ""}, {"shown_sha": "f" * 64},
    {"shown_sha": None}, {"page": "0"}, {"page": "-9"}, {"revision": "old"},
    {"ordinal": "-1"}, {"number": "18"}, {"ordinal": "15"}, {"page": "2.5"},
])
def test_check_refused_before_analysis(case, monkeypatch, change):
    q = ready(case)
    monkeypatch.setattr(review, "analyze", lambda *a: pytest.fail("Не подтверждён источник"))
    with pytest.raises((ValueError, KeyError)):
        server.api_source_page(dict(q, **change), case.raw)


def test_same_name_new_file_fails_before_analysis(case, monkeypatch):
    q = ready(case)
    monkeypatch.setattr(review, "analyze", lambda *a: pytest.fail("Неверная копия"))
    with pytest.raises(ValueError, match="сумма"):
        server.api_source_page(q, case.raw + b"x")


@pytest.mark.parametrize("changed", ["card", "index", "file"])
def test_changed_during_analysis(case, monkeypatch, changed):
    q = ready(case)
    case.upload.write_bytes(case.raw)
    q.update(previous["args"](case))

    observed = []
    def change(*args):
        observed.append(True)
        if changed == "card":
            data = answers.load_answers(case.project)
            data["answers"][0]["answer"] = "Другая редакция"
            answers._save(case.project, data)
        elif changed == "index":
            case.index["index_generation"] = "new"
            case.save()
        else:
            case.upload.write_bytes(case.raw + b"x")
        return dict(pages=2, tables=[])

    monkeypatch.setattr(review, "analyze", change)
    with pytest.raises(ValueError):
        server.api_source_page(q, b"")
    assert observed == [True]


def test_regular_view_never_starts_review(case, monkeypatch):
    q = ready(case)
    monkeypatch.setattr(review, "analyze", lambda *a: pytest.fail("Без запроса"))
    del q["check"], q["shown_sha"]
    data = server.api_source_page(q, case.raw)
    assert data["image"].startswith("data:image/png;") and "tables" not in data


@pytest.mark.parametrize("page", [None, False, 0, -1, 1.0, "2", []])
def test_worker_requires_page_number(page):
    with pytest.raises(ValueError, match="страницу"):
        review.analyze(b"x", page)


@pytest.mark.parametrize("error", [
    subprocess.TimeoutExpired(["worker"], 1), OSError("private"), subprocess.CalledProcessError(1, ["private"]),
])
def test_worker_failure_is_explicit(monkeypatch, error):
    def fail(*args, **kw):
        raise error
    monkeypatch.setattr(review.subprocess, "run", fail)
    with pytest.raises(ValueError) as caught:
        review.analyze(b"x", 1)
    assert "вручную" in str(caught.value) and "private" not in str(caught.value)


@pytest.mark.parametrize("invalid", [
    None, [], {}, {"pages": True, "tables": []}, {"tables": {}}, {"pages": 1, "tables": []},
    {"pages": 2, "tables": [{}]}, {"pages": 2, "tables": "x"},
    {"pages": 3, "tables": [{"start": 1}]}, {"pages": 2, "tables": [], "image": "x"},
])
def test_invalid_worker_result(monkeypatch, invalid):
    raw = review._MARKER + json.dumps(invalid).encode()
    monkeypatch.setattr(review.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=raw))
    with pytest.raises(ValueError, match="вручную"):
        review.analyze(b"x", 2)


def test_worker_uses_bytes_and_no_pdf_name(monkeypatch):
    raw = b"%PDF-1.6\nfilename.pdf"
    data = dict(pages=8, tables=[dict(start=3, rows=[])])

    def worker(command, **kw):
        assert "filename.pdf" not in str(command)
        assert kw["input"] == raw and kw["check"] and kw["timeout"] > 0
        assert kw["cwd"] == Path(review.__file__).resolve().parents[2]
        assert "PROVIDER_API_KEY" not in kw["env"]
        return SimpleNamespace(stdout=b"library:\n" + review._MARKER + json.dumps(data).encode())
    monkeypatch.setenv("PROVIDER_API_KEY", "example")
    monkeypatch.setattr(review.subprocess, "run", worker)
    assert review.analyze(raw, 3) == data
