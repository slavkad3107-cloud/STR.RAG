"""Проверка сроков по печатному оригиналу без изменения карточки и без обращения к модели."""

from copy import deepcopy
import hashlib
from pathlib import Path
import runpy
import subprocess
from types import SimpleNamespace

import fitz
import pytest

from app.gui import server
from pmoos.output import duration_review as review, page_review, source_page as viewer
from pmoos.pipeline import block1_answers as answers


def fixture_file(name):
    return runpy.run_path(str(Path(__file__).with_name(name)))


citations = fixture_file("test_v075_noise_review.py")
books = fixture_file("test_v0151_source_books.py")
formula = fixture_file("test_v0214_duration_math.py")["formula"]
case = citations["case"]
book = books["case"]


def example(rotation=0):
    with fitz.open() as pdf:
        pdf.new_page()
        page = pdf.new_page(width=340, height=243)
        formula(page, numerator="1", denominator="8", printed="3,0")
        formula(page, numerator="1", denominator="9", y=127, printed="3,0")
        page.set_rotation(rotation)
        return pdf.tobytes()


def ready(c):
    c.upload.parent.mkdir(exist_ok=True)
    c.raw = example()
    c.sha = hashlib.sha256(c.raw).hexdigest()
    c.info["raw_sha"] = c.sha
    c.save()
    return dict(
        citations["previous"]["start"](c, retrieved_sources=[c.source]),
        page="2",
        check="duration",
        shown_sha=c.sha,
    )


@pytest.mark.parametrize("found", [False, True])
@pytest.mark.parametrize("stored", [False, True])
def test_review_against_real_pdf_leaves_card_and_files_intact(case, found, stored):
    q = ready(case)
    if found:
        q["pool"] = "found"
    if stored:
        case.upload.write_bytes(case.raw)
        # Появление локальной копии тоже меняет ревизию карточки.
        q.update(citations["previous"]["args"](case))
    else:
        assert server.api_source_page(q, b"")["missing"]
    before = citations["stamp"](case)
    result = server.api_source_page(q, b"" if stored else case.raw)
    assert result["sha256"] == case.sha and result["file"] == case.file
    assert result["page"] == result["pages"] == 2
    assert result["page_size"] == [340, 243]
    first, second = result["durations"]
    assert first["matches"] and not second["matches"]
    assert first["rounded"] == "3,0" and second["rounded"] == "2,9"
    assert first["bbox"][3] < second["bbox"][1]
    assert "original" not in first
    assert citations["stamp"](case) == before


@pytest.mark.parametrize(
    "change",
    [
        {"check": "durations"},
        {"shown_sha": ""},
        {"shown_sha": "f" * 64},
        {"shown_sha": None},
        {"page": "0"},
        {"page": "-1"},
        {"page": True},
        {"page": "02"},
        {"page": "1.0"},
        {"page": " 2"},
        {"revision": "old"},
        {"ordinal": "-1"},
        {"number": "18"},
        {"ordinal": "15"},
        {"table": "1"},
        {"nav": "0"},
        {"n": "1"},
    ],
)
def test_wrong_card_page_or_kind(case, monkeypatch, change):
    q = ready(case)
    monkeypatch.setattr(review, "analyze", lambda *a: pytest.fail("Не подтверждён источник"))
    with pytest.raises((ValueError, KeyError)):
        server.api_source_page(dict(q, **change), case.raw)


def test_wrong_copy(case, monkeypatch):
    q = ready(case)
    monkeypatch.setattr(review, "analyze", lambda *a: pytest.fail("Неверная копия"))
    with pytest.raises(ValueError, match="сумма"):
        server.api_source_page(q, case.raw + b"x")


@pytest.mark.parametrize("changed", ["card", "index", "file"])
def test_changed_during_analysis(case, monkeypatch, changed):
    q = ready(case)
    case.upload.write_bytes(case.raw)
    q.update(citations["previous"]["args"](case))
    result = review._review(case.raw, 2)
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
        return review.validate(result, case.raw, 2)

    monkeypatch.setattr(review, "analyze", change)
    with pytest.raises(ValueError):
        server.api_source_page(q, b"")
    assert observed == [True]


@pytest.mark.parametrize(
    "mode", ["navigation", "noise", "waste", "mass", "tkr", "staff", "wash", "wash_pos", "fee"]
)
def test_one_kind_only(case, mode):
    ready(case)
    with pytest.raises(ValueError, match="один вид"):
        viewer.read_page(case.project, case.file, case.sha, 1, case.raw, duration=True, **{mode: True})


@pytest.mark.parametrize(
    "change", [{}, {"shown_sha": "0" * 64}, {"nav": "0"}, {"table": "3.1"}, {"ordinal": "1"}]
)
def test_duration_from_book(book, change):
    q = dict(books["request"](book), check="duration", shown_sha=book.sha)
    before = deepcopy(book.answer)
    if change:
        with pytest.raises(ValueError):
            server.api_source_page(dict(q, **change), book.raw)
    else:
        assert server.api_source_page(q, book.raw)["durations"] == []
    assert book.answer == before


@pytest.mark.parametrize("page", [1, 2])
def test_result_corresponds_only_to_requested_page(page):
    raw = example()
    response = review.analyze(raw, page)
    assert len(response["durations"]) == (2 if page == 2 else 0)


@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_page_is_not_given_unrotated_boxes(angle):
    with pytest.raises(ValueError):
        review.analyze(example(angle), 2)


@pytest.mark.parametrize("page", [None, 0, -1, True, 1.0, "1", 3])
def test_bad_page(page):
    with pytest.raises(ValueError):
        review.analyze(example(), page)


@pytest.fixture(scope="module")
def result_pair():
    raw = example()
    return raw, review._review(raw, 2)


@pytest.mark.parametrize(
    "field,value",
    [
        ("page_size", [True, 100]),
        ("page_size", [7201, 40]),
        ("page_size", None),
        ("pages", False),
        ("pages", 1),
        ("digest", ""),
        ("page", 1),
        ("durations", [None]),
        ("durations", {}),
        ("durations", [{}] * 13),
    ],
)
def test_bad_result_is_not_a_check(result_pair, field, value):
    raw, result = result_pair
    with pytest.raises(ValueError):
        review.validate(dict(result, **{field: value}), raw, 2)


@pytest.mark.parametrize(
    "field,value",
    [
        ("rounded", "3"),
        ("matches", 1),
        ("matches", False),
        ("computed", "3,2"),
        ("places", True),
        ("numerator", "0"),
        ("denominator", "0"),
        ("printed", "3,1"),
        ("coefficient", "<b>"),
        ("bbox", [-1, 90, 100, 110]),
        ("bbox", [0, 0, 500, 500]),
        ("bbox", [1, 1, 1, 1]),
        ("bbox", [True, 1, 2, 2]),
        ("bbox", [1, 1, float("nan"), 4]),
    ],
)
def test_recheck_worker_arithmetic_and_frame(result_pair, field, value):
    raw, result = result_pair
    response = deepcopy(result)
    response["durations"][0][field] = value
    with pytest.raises(ValueError):
        review.validate(response, raw, 2)


def test_worker_uses_bytes_and_hides_credentials(result_pair, monkeypatch):
    raw, result = result_pair

    def job(command, **kw):
        assert command[-2:] == ["pmoos.output.duration_review", "2"]
        assert kw["input"] == raw and kw["timeout"] > 0
        assert kw["env"]["STRRAG_LOCAL_ONLY"] == "1"
        assert "SERVICE_TOKEN" not in kw["env"]
        raise subprocess.TimeoutExpired(command, 1)

    monkeypatch.setenv("SERVICE_TOKEN", "example")
    monkeypatch.setattr(page_review.subprocess, "run", job)
    with pytest.raises(ValueError, match="времени"):
        review.analyze(raw, 2)


@pytest.mark.parametrize("payload", [b"", b"{}", b"null", b"[]", b"false"])
def test_partial_worker_output_is_unavailable(result_pair, monkeypatch, payload):
    raw, _ = result_pair
    monkeypatch.setattr(
        page_review.subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=page_review._MARKER + payload)
    )
    with pytest.raises(ValueError, match="сроки"):
        review.analyze(raw, 2)
