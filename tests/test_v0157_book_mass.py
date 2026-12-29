"""Допуск сверки по выбранному заголовку без изменения карточки и локальная сборка."""
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import book_tables, mass_review, source_books
from scripts import build_release

books = runpy.run_path(str(Path(__file__).with_name("test_v0151_source_books.py")))
case = books["case"]


def test_caption_and_code():
    title = "Лом бетонных изделий, отходы бетона в кусковой форме (8 22 201 01 21 5)"
    assert mass_review.matches_heading("5.5", title)
    for wrong in (title[:-2]+"4)", title.split("(")[0], title+" продолжение",
                  title.replace("бетона", "металла")):
        assert not mass_review.matches_heading("5.5", wrong)


@pytest.fixture
def prepared(case, monkeypatch):
    case.answer["remark"] = "Том 2, п.1 (табл.5.5)."
    case.query = dict(books["request"](case), check="mass", table="5.5", shown_sha=case.sha)
    case.hits = [dict(number="5.5", page=1, mass=True)]
    case.rows = [dict(number="5.5", start=1)]
    monkeypatch.setattr(source_books.corpus, "_index", lambda *a: (None, {}, {case.name: []}))
    monkeypatch.setattr(source_books.corpus, "_document", lambda *a: None)

    def fake_hints(remark, name, rows, pages, data):
        assert name == case.name and data == case.raw and pages == 2
        return dict(tables=case.hits)

    def fake_mass(data, page):
        assert data == case.raw and page == 1
        return dict(pages=2, tables=case.rows)

    monkeypatch.setattr(book_tables, "hints", fake_hints)
    monkeypatch.setattr(mass_review, "analyze", fake_mass)
    return case


def test_read_only(prepared):
    doc = prepared
    doc.rows.append(dict(number="5.4", start=1))
    before = repr(doc.answer)
    result = server.api_source_page(doc.query, doc.raw)
    assert result["tables"] == [doc.rows[0]]
    assert repr(doc.answer) == before


@pytest.mark.parametrize("reason", ["wrong_page", "wrong_table", "wrong_hash", "wrong_code",
                                    "wrong_hit", "ambiguous", "duplicate", "other_start",
                                    "no_table", "other_title", "no_target", "mixed", "other_bytes"])
def test_stale_or_ambiguous(prepared, reason):
    doc = prepared
    if reason == "wrong_page":
        doc.hits[0]["page"] = 2
    if reason == "wrong_table":
        doc.query["table"] = "5.4"
    if reason == "wrong_hash":
        doc.query["shown_sha"] = "a"*64
    if reason == "wrong_code":
        doc.hits[0].pop("mass")
    if reason == "wrong_hit":
        doc.hits[0]["number"] = "5.4"
    if reason == "ambiguous":
        doc.hits *= 2
    if reason == "duplicate":
        doc.rows *= 2
    if reason == "other_start":
        doc.rows[0]["start"] = 2
    if reason == "no_table":
        del doc.query["table"]
    if reason == "other_title":
        doc.rows[0]["number"] = "5.4"
    if reason == "no_target":
        doc.answer["target_volumes"] = ["3"]
    if reason == "mixed":
        doc.query["nav"] = "0"
    with pytest.raises(ValueError):
        server.api_source_page(doc.query, doc.raw + (b"x" if reason == "other_bytes" else b""))


def test_build_path(tmp_path, monkeypatch):
    cloud = tmp_path / "Sync"
    monkeypatch.setenv("OneDrive", str(cloud))
    monkeypatch.setenv("STRRAG_RELEASES_DIR", str(cloud / "Try"))
    with pytest.raises(SystemExit):
        build_release._destination()
    assert not cloud.exists()
    monkeypatch.delenv("STRRAG_RELEASES_DIR")
    monkeypatch.setattr(build_release, "APP", tmp_path / "Код")
    (tmp_path / "Проверки").mkdir()
    assert build_release._destination() == tmp_path.resolve() / "Проверки" / "Сборки" / "releases"
