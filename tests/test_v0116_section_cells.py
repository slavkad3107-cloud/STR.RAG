"""Печать числовых значений в таблицах раздела без подмены текста."""
import io

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml.ns import qn
from docx.table import Table

import pmoos
from pmoos.pipeline import section_gen as gen


def make_cell(text):
    doc = Document()
    gen._add_table(doc, [["Имя", "Значение"], ["Строка", text]])
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    cell = Document(buf).tables[0].cell(1, 1)
    assert cell.text == text
    return cell


def margins(cell):
    return cell._tc.findall(qn("w:tcPr") + "/" + qn("w:tcMar"))


@pytest.mark.parametrize("number", [
    "1,5856000E-08", "5,000400E-07", "2,7336000E-08", "1,3793000E-08",
    "2,3779000E-08", "7,3787000E-09", "1,2721000E-08", "4080205,36", "4310260,61",
    "-001,400", "−3.000е−12", "+7.400E+02", "5.1000e-04", "5,010Е-09",
    "00000001", "11,17437519",
])
def test_long_value(number):
    cell = make_cell(number)
    (margin,) = margins(cell)
    assert [side.tag for side in margin] == [qn("w:left"), qn("w:right")]
    assert all(side.get(qn("w:type")) == "dxa" and side.get(qn("w:w")) == "30" for side in margin)
    assert not list(cell._tc.iter(qn("w:fitText")))
    assert not list(cell._tc.iter(qn("w:noWrap")))
    assert not list(cell._tc.iter(qn("w:sz")))


@pytest.mark.parametrize("value", [
    "", "0", "0,001", "0703", "1000,00", "1,0000e", "1,0000e-",
    "12.34.56", "2026-10-10", "x=4310260,61", "0,100000 т", "8 22 201 01 21 5",
    "12:12:1234:765", "12:12:123456789:12", "9" * 35 + "а", "код" + "9" * 36,
    "Х " + "9" * 37 + " шт.", "ABC-12\nXYZ", "3,1200–3,1400",
])
def test_ordinary_cells(value):
    cell = make_cell(value)
    assert not margins(cell)
    assert not list(cell._tc.iter(qn("w:fitText")))


@pytest.mark.parametrize("code", ["7" * 36, "12:01:123456:456", "33:02:0123456:01"])
@pytest.mark.parametrize("tail", ["", " ◈ проверить", " (показатель ПК 2)"])
def test_code_in_description(code, tail):
    before = "В источнике\u202f" + code + "\u202f[ТЗ, таблица 1]"
    cell = make_cell(before + tail)
    runs = cell.paragraphs[0].runs
    if ":" in code:
        assert [x.get(qn("w:w")) for x in margins(cell)[0]] == ["38", "38"]
        selected = [r for r in runs if list(r._r.iter(qn("w:fitText")))]
    else:
        assert not margins(cell)
        selected = [r for r in runs if list(r._r.iter(qn("w:w")))]
    assert [r.text for r in selected] == [code]
    assert [r.text for r in runs if r.font.highlight_color == WD_COLOR_INDEX.YELLOW] == (
        [tail.lstrip()] if tail else []
    )


def test_each_code_is_a_separate_fit_group():
    codes = ["01:02:000000:11", "12:02:0123456:98", "12:01:123456:456"]
    cell = make_cell(" / ".join(codes))
    groups = list(cell._tc.iter(qn("w:fitText")))
    assert [g.get(qn("w:id")) for g in groups] == ["1", "2", "3"]
    assert [r.text for r in cell.paragraphs[0].runs if r.text.strip(" /")] == codes


@pytest.mark.parametrize("count", [5, 6, 8])
def test_fixed_width_never_exceeds_column(count):
    doc = Document()
    value = "Кадастровый номер 33:22:1111111:21"
    gen._add_table(doc, [["Адрес"] * count, [value] + ["текст"] * (count - 1)])
    table = doc.tables[0]
    cell = table.cell(1, 0)
    assert cell.text == value
    if count == 5:
        assert not table.autofit
        fit, = cell._tc.iter(qn("w:fitText"))
        assert int(fit.get(qn("w:val"))) + 100 <= cell.width.twips
    else:
        assert table.autofit
        assert not list(cell._tc.iter(qn("w:fitText")))
        scale, = cell._tc.iter(qn("w:w"))
        assert scale.get(qn("w:val")) == "80"


def test_mixed_long_codes_keep_autofit():
    doc = Document()
    row = ["ИКЗ " + "1" * 36, "Адрес 22:01:123456:987"]
    gen._add_table(doc, [["Закупка", "Участок"], row])
    table = doc.tables[0]
    assert table.autofit
    assert not list(table._tbl.iter(qn("w:fitText")))
    assert [c.text for c in table.rows[1].cells] == row


def test_keep_warning_separate():
    value = "7,3787000E-09"
    warning = "◈ проверить код " + "2" * 36
    cell = make_cell(value + " " + warning)
    assert len(margins(cell)) == 1
    assert not list(cell._tc.iter(qn("w:fitText")))
    assert cell.paragraphs[0].runs[-1].text == warning
    assert cell.paragraphs[0].runs[-1].font.highlight_color == WD_COLOR_INDEX.YELLOW


def test_large_table_preserves_short_and_repeated_rows(monkeypatch):
    def no_random_access(*args):
        pytest.fail("Повторный обход всей сетки таблицы")
    doc = Document()
    data = [["№", "Материал", "Плата"]] + [
        [str(i), "Бетон", "4310260,61"] if i % 2 else [str(i), "Лом"] for i in range(150)
    ]
    monkeypatch.setattr(Table, "cell", no_random_access)
    gen._add_table(doc, data)
    table = doc.tables[0]
    assert [[cell.text for cell in row.cells] for row in table.rows] == [
        row + [""] * (3 - len(row)) for row in data
    ]
    assert len(list(table._tbl.iter(qn("w:cantSplit")))) == len(data)
    assert len(list(table._tbl.iter(qn("w:tblHeader")))) == 1
    assert len(list(table._tbl.iter(qn("w:tcMar")))) == 75


def test_resume_on_layout_change_only(monkeypatch):
    def sig(v, source="input", indicators="91"):
        monkeypatch.setattr(pmoos, "__version__", v)
        return gen._partial_sig("OOS", indicators, [], project="пауза", indicators_t="",
                                object_type="линейный", source_sig=source)
    old = sig("0.114.0")
    assert sig("0.115.0") == sig("0.116.0") == old
    assert sig("0.116.0", "изменилась версия тома") != old
    assert sig("0.116.0", indicators="92") != old
    assert sig("99.0.0") != old
