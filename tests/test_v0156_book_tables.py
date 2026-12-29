"""Переход по адресу из замечания к оригиналу без изменения оснований ответа."""
import hashlib
from pathlib import Path
import runpy

import pymupdf as pdf
import pytest

from app.gui import server
from pmoos.output import book_tables as bt

books = runpy.run_path(str(Path(__file__).with_name("test_v0151_source_books.py")))
case = books["case"]
BOOK = "Раздел/ООС_Том 4.2.pdf"
REMARK = "Том 4.2, п.1 (лист 17; табл.2.7, табл.2.8); п.3 (табл.5.4)."


@pytest.mark.parametrize("file", [
    "Том 4.20.pdf", "Том 4.2.1.pdf", "Том 4.2–4.3.pdf", "Том 4.2 и Том 4.3.pdf",
    "Том 4.2б.pdf", "Том 4.2, 4.3.pdf", "Расчёт к табл. 4.2.pdf", "Том 4.2 ПК IV.pdf",
])
def test_wrong_or_ambiguous_volume(file):
    assert not bt.requested(REMARK, file)


@pytest.mark.parametrize("remark,wanted", [
    (REMARK + " ГОСТ, табл. 3.17; Том 5.3 (табл. 3.17).", {"2.7", "2.8", "5.4"}),
    ("Том 4.2, п.2; п.5 (табл. 3.11–3.13).", {"3.11", "3.12", "3.13"}),
    ("Том 4.2 (таблица 3.2; 3.4; 4.6).", {"3.2", "3.4", "4.6"}),
    ("Том 4.2 (табл. 3.8–3.6).", set()),
    ("Не том 4.2 (табл. 2.7), а том 5.2 (табл. 2.8).", set()),
    ("Том 4.2, п.4.3. Рекомендации, табл. 4.4.1.", set()),
    ("Том 4.2 (табл. 2.7) внешнего справочника.", set()),
    ("Том 4.2. Таблицы 5.11, 5.13 и 2 раза выше.", set()),
    ("Том 4.2.1 (табл. 2.7)", set()),
    ("Том 4.2, п.1.1, таблицы 2.7 и 2.8.", {"2.7", "2.8"}),
    ("Без привязки к тому, см. таблицу 2.7.", set()),
])
def test_address(remark, wanted):
    assert bt.requested(remark, BOOK) == wanted


def fixture(modes):
    rows = []
    with pdf.open() as doc:
        for i, mode in enumerate(modes, 1):
            page = doc.new_page()
            page.insert_font(fontname="Body", fontbuffer=pdf.Font("helv").buffer)
            area = pdf.Rect(20, 40, 130, 70)
            if mode in {"dark", "light"}:
                page.draw_rect(area, color=None, fill=(0,)*3 if mode=="dark" else (1,)*3)
            if mode == "list":
                page.insert_text((32, 27), "Перечень таблиц", fontname="Body")
            label = "Таблица 2.70." if mode=="long" else "Таблица 2.7."
            if mode == "text":
                label = "Выше дана таблица 2.7."
            page.insert_text((32, 56), label, fontname="Body",
                             color=(.998,)*3 if mode=="pale" else (0,)*3,
                             render_mode=3 if mode=="hidden" else 0)
            if mode == "mask":
                page.draw_rect(area, fill=(1,)*3)
            if mode == "strike":
                page.draw_line((22, 53), (110, 53))
            page.insert_text((380 if mode=="other" else 32, 76), "Исходные показатели", fontname="Body")
            if mode != "absent":
                rows.extend([(0, "Таблица 2.7.\nИсходные показатели", dict(page_number=i, is_table=False))]*2)
        return bt.hints(REMARK, BOOK, rows, len(doc), doc.tobytes())


@pytest.mark.parametrize("mode", [
    "dark", "hidden", "strike", "pale", "mask", "other", "absent", "text", "long", "list",
])
def test_no_misleading_heading(mode):
    result = fixture([mode])
    assert not result["tables"] and "2.7" in result["table_status"]


def test_repeated_number_and_identical_chunks():
    result = fixture(["light", "normal", "long"])
    assert [t["page"] for t in result["tables"]] == [1, 2]
    for hit in result["tables"]:
        assert hit["number"] == "2.7" and hit["title"] == "Исходные показатели" and hit["repeated"]
        x, y, r, b = hit["box"]
        assert 0 < x < r <= 1 and 0 < y < b <= 1
    assert "2.7" not in result["table_status"] and "2.8" in result["table_status"]


def test_noise_without_citation(case, monkeypatch):
    from pmoos.output import noise_review
    calls = []

    def analyze(data, number):
        calls.append((hashlib.sha256(data).hexdigest(), number))
        return dict(pages=2, tables=[])

    monkeypatch.setattr(noise_review, "analyze", analyze)
    q = dict(books["request"](case), check="noise", shown_sha=case.sha)
    for invalid in [dict(shown_sha=None), dict(shown_sha="9"*64), dict(check="unknown"),
                    dict(nav="1"), dict(ordinal=0), dict(action="add_found"), dict(lookup="abc")]:
        with pytest.raises(ValueError):
            server.api_source_page({**q, **invalid}, case.raw)
    with pytest.raises(ValueError):
        server.api_source_page(q, case.raw + b"x")
    assert not calls
    assert server.api_source_page(q, case.raw)["tables"] == []
    assert calls == [(case.sha, 1)] and not case.answer["sources"]
    assert case.answer["status"] == "draft"
