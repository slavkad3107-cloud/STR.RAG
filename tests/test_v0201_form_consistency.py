"""Ведомость Excel, ввод специалиста и повторная сверка обеих записанных форм."""

from __future__ import annotations

from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import load_workbook

from pmoos.ingest.remark_tables import read_tables
from pmoos.ingest.remarks import table_remarks
from pmoos.output import answer_form as form
from test_v0195_answer_form import HEAD, PROJECT, ROWS, create, save, sha


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "Данные"))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)


MAIN = "xl/worksheets/sheet1.xml"
PRINT = "xl/worksheets/sheet2.xml"
WORD = "word/document.xml"


def rewrite(path, part, change):
    """Перезапись с корректными контрольными суммами контейнера."""
    with ZipFile(BytesIO(path.read_bytes())) as src, ZipFile(path, "w") as out:
        assert part in src.namelist()
        for info in src.infolist():
            raw = src.read(info)
            if info.filename == part:
                revised = change(raw)
                assert revised != raw
                raw = revised
            out.writestr(info, raw)
    with ZipFile(path) as book:
        assert book.testzip() is None


def resize(file, paths, data, size):
    tag = b'<dimension ref="A1:F3"/>'
    new = tag.replace(b"A1:F3", size.encode()) if size else b""
    rewrite(file, MAIN, lambda raw: raw.replace(tag, new))
    data["remarks_file"]["sha256"] = sha(file)
    save(paths, data)


def matrix(release):
    doc, xls = (form.open_file(PROJECT, release["revision"], fmt) for fmt in ("docx", "xlsx"))
    book = load_workbook(xls)
    try:
        table = [[c.text for c in r.cells] for r in Document(doc).tables[0].rows]
        assert table == [[c or "" for c in row] for row in book.active.values]
        return table
    finally:
        book.close()


@pytest.mark.parametrize("dimension", ["A1", "A1:B2", "A1:D3", "A1:F2", "A1:F5", "", "A1:XFD1048576"])
def test_read_real_rows_and_columns(dimension):
    paths, file, data = create()
    resize(file, paths, data, dimension)
    before = sha(file), sha(paths["answers"])
    imported = table_remarks(file)
    assert [(r.number, r.text) for r in imported] == [(a["number"], a["remark"]) for a in data["answers"]]
    result = form.build(PROJECT)
    assert result["total"] == result["drafts"] == 2
    table = matrix(result)
    assert table[0] == HEAD
    assert [r[:4] for r in table[1:]] == [r[:4] for r in ROWS]
    assert before == (sha(file), sha(paths["answers"]))


def test_old_incomplete_import_no_longer_covers_whole_sheet():
    paths, file, data = create()
    data.update(count=1, answers=data["answers"][:1])
    resize(file, paths, data, "A1:F2")
    with pytest.raises(ValueError, match="в ответах"):
        form.build(PROJECT)
    assert not list(paths["out"].glob("Форма_*"))


@pytest.mark.parametrize("address", ["B3", "C3", "D2", "E2", "F3"])
@pytest.mark.parametrize("formula", ["=1+2", "#REF!"])
def test_formula_and_error_outside_declared_range(address, formula):
    paths, file, data = create(change=lambda sheet: sheet.__setitem__(address, formula))
    resize(file, paths, data, "A1:B1")
    if address[0] in "BCD":
        with pytest.raises(ValueError, match="формула"):
            table_remarks(file)
    with pytest.raises(ValueError, match="формула"):
        form.build(PROJECT)


@pytest.mark.parametrize("column", ["E", "F"])
def test_preexisting_specialist_text_outside_dimension(column):
    paths, file, data = create(change=lambda sheet: sheet.__setitem__(column + "3", "Прежняя запись."))
    resize(file, paths, data, "A1:D3")
    original = file.read_bytes()
    with pytest.raises(ValueError, match="уже заполнены"):
        form.build(PROJECT)
    assert file.read_bytes() == original


def test_sparse_rows_keep_order_empty_details_and_number():
    def layout(sheet):
        sheet["A2"].value = 4
        sheet["A2"].number_format = "000"
        sheet.insert_rows(3, 10)

    rows = [ROWS[0][:2], ROWS[1][:4]]
    _, file, data = create(rows=rows, change=layout)
    assert [(r.number, r.text) for r in table_remarks(file)] == [
        (a["number"], a["remark"]) for a in data["answers"]
    ]
    table = matrix(form.build(PROJECT))
    assert table[1][:4] == rows[0] + ["", ""]
    assert table[2][:4] == rows[1]


def test_distant_cell_does_not_expand_other_rows():
    _, file, _ = create(change=lambda sheet: sheet.__setitem__("XFD150", "=1+2"))
    (grid,) = read_tables(file)
    assert grid.formulas == {(149, 16383)}
    assert len(grid.rows[0]) <= 8 and len(grid.rows[-1]) == 16384
    with pytest.raises(ValueError):
        form.build(PROJECT)


@pytest.mark.parametrize(
    "old,new",
    [
        (b'<row r="3"', b'<row r="2"'),
        (b'<row r="3"', b'<row r="1048577"'),
        (b'r="E2"', b'r="E3"'),
        (b'r="F3"', b'r="C3"'),
        (b'r="F3"', b'r="XFE3"'),
        (b'r="F3"', b'r="E3"'),
    ],
)
def test_invalid_or_repeated_addresses_never_hide_records(old, new):
    paths, file, data = create()
    rewrite(file, MAIN, lambda raw: raw.replace(old, new))
    data["remarks_file"]["sha256"] = sha(file)
    save(paths, data)
    with pytest.raises(ValueError, match="адреса"):
        table_remarks(file)
    with pytest.raises(ValueError):
        form.build(PROJECT)


@pytest.mark.parametrize("newline", ["\n", "\r", "\r\n", "\n\n"])
def test_same_breaks_in_manual_reply_and_inventory(newline):
    rows = [list(row) for row in ROWS]
    rows[0][3] = "Первое." + newline + "Второе."
    paths, file, data = create(rows=rows)
    data["answers"][0].update(status="edited", user_answer="Ручная" + newline + "редакция.")
    data["answers"][1]["status"] = "rejected"
    save(paths, data)
    original = sha(file), sha(paths["answers"])
    table = matrix(form.build(PROJECT, expected=form.revision(data)))
    expected = newline.replace("\r\n", "\n").replace("\r", "\n")
    assert table[1][3] == "Первое." + expected + "Второе."
    assert table[1][4].endswith("Ручная" + expected + "редакция.")
    assert "Отклонённый текст" in table[2][4]
    assert original == (sha(file), sha(paths["answers"]))


def test_long_text_kept_in_both_files_and_in_print_sections():
    paths, _, data = create()
    text = "Выбранный текст. " * 1790 + "Конец."
    data["answers"][0].update(status="edited", user_answer=text)
    save(paths, data)
    result = form.build(PROJECT)
    table = matrix(result)
    assert table[1][4].endswith(text)
    book = load_workbook(form.open_file(PROJECT, result["revision"], "xlsx"))
    try:
        parts = [v for a, _, v in book["Для печати"].values if a and a.endswith("\nE2")]
        assert len(parts) > 50 and "".join(parts) == table[1][4]
    finally:
        book.close()


@pytest.mark.parametrize(
    "part,fault",
    [
        (WORD, "text"),
        (MAIN, "text"),
        (PRINT, "text"),
        (WORD, "xml"),
        (MAIN, "xml"),
        (PRINT, "xml"),
        ("word/styles.xml", "xml"),
        ("xl/theme/theme1.xml", "xml"),
        ("word/_rels/document.xml.rels", "xml"),
        (MAIN, "size"),
    ],
)
def test_bad_files_not_offered_even_with_valid_zip(monkeypatch, part, fault):
    paths, _, data = create()
    data["answers"][0].update(user_answer="EARLY — текст специалиста.", status="edited")
    save(paths, data)
    prior = form.build(PROJECT)
    old = paths["out"] / prior["folder"]
    hashes = {p.name: sha(p) for p in old.iterdir()}
    fn = "_word" if part.startswith("word/") else "_excel"
    real = getattr(form, fn)

    def wrong(path, *args):
        snapshot = real(path, *args)
        if fault == "xml":
            rewrite(path, part, lambda raw: b"<broken")
        elif fault == "size":
            rewrite(path, part, lambda raw: raw.replace(b"A1:F3", b"A1:F2"))
        else:
            rewrite(path, part, lambda raw: raw.replace(b"EARLY", b"LATER"))
        return snapshot

    monkeypatch.setattr(form, fn, wrong)
    with pytest.raises(ValueError, match="сверить"):
        form.build(PROJECT)
    assert {p.name: sha(p) for p in old.iterdir()} == hashes
    assert list(paths["out"].glob("Форма_*")) == [old]
    assert not list(paths["out"].glob("~form*"))
    assert "EARLY" in matrix(prior)[1][4]


def test_change_after_verification_still_stops_publication(monkeypatch):
    paths, _, _ = create()
    real = form._check_pair

    def change(folder, *args):
        real(folder, *args)
        form._file(folder, "xlsx").write_bytes(b"partial")

    monkeypatch.setattr(form, "_check_pair", change)
    with pytest.raises(ValueError, match="изменились"):
        form.build(PROJECT)
    assert not list(paths["out"].glob("Форма_*"))
