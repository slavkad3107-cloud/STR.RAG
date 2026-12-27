"""Шапка, подпись, длина строк и обратимость печатной таблицы платы."""
import copy
import io
import xml.etree.ElementTree as ET
import zipfile

from docx import Document
from docx.oxml.ns import qn
import pytest

import pmoos
from pmoos.pipeline import section_gen as gen
from pmoos.output.section_cells import _payment_grid


def example():
    return [
        ["№ п.п.", "Наименование отходов", "Класс опасности", "Количество, т/период",
         "Ставка платы, руб./т", "Доп. коэффициент", "Плата, руб./период"],
        ["", "Период строительства. ТКО", "", "", "", "", ""],
        ["1", "Мусор от помещений", "4", "1,984", "-", "-", "-"],
        ["", "ИТОГО за размещение ТКО", "", "", "", "", "-"],
        ["", "Период строительства. Без ТКО", "", "", "", "", ""],
        ["2", "Лом покрытий", "4", "5170,0", "663,2", "1,19", "4080205,36"],
        ["3", "Лом бетона", "5", "13,4", "17,3", "1,19", "275,86"],
        ["", "ИТОГО за размещение прочих отходов", "", "", "", "", "4080481,22"],
        ["", "ИТОГО за период", "", "", "", "", "4080481,22"],
    ]


def xml(doc):
    buf = io.BytesIO()
    doc.save(buf)
    with zipfile.ZipFile(buf) as z:
        assert not z.testzip()
        return ET.fromstring(z.read("word/document.xml"))


def text(x):
    return "".join(t.text or "" for t in x.iter(qn("w:t")))


def test_one_paragraph_per_merged_cell_and_logical_values():
    rows = example()
    old = copy.deepcopy(rows)
    doc = Document()
    gen._add_table(doc, rows)
    out = xml(doc)
    grid = [int(x.get(qn("w:w"))) for x in out.iter(qn("w:gridCol"))]
    assert len(grid) == 7
    assert rows == old
    assert len(list(out.iter(qn("w:tblHeader")))) == 1
    assert len(list(out.iter(qn("w:cantSplit")))) == len(rows)
    table = doc.tables[0]
    assert not table.autofit
    for i, tr in enumerate(out.iter(qn("w:tr"))):
        cols = tr.findall(qn("w:tc"))
        assert all(len(list(c.iter(qn("w:p")))) == 1 for c in cols)
        assert sum(int(x.get(qn("w:w"))) for x in tr.iter(qn("w:tcW"))) == sum(grid)
        assert len(list(tr.iter(qn("w:tcMar")))) == len(cols)
        if i in (1, 4):
            assert [text(c) for c in cols] == [old[i][1]]
            assert next(tr.iter(qn("w:gridSpan"))).get(qn("w:val")) == "7"
        elif i in (3, 7, 8):
            assert [text(c) for c in cols] == [old[i][1], old[i][6]]
            assert next(tr.iter(qn("w:gridSpan"))).get(qn("w:val")) == "6"
        else:
            assert [text(c) for c in cols] == old[i]
        kept = i not in (3, 5, 8)
        assert table.cell(i, 0).paragraphs[0].paragraph_format.keep_with_next is kept


def test_caption_and_warning_remain_with_first_row():
    doc = Document()
    warning = "◈ ПРОВЕРИТЬ: плата за отходы, табл. 7.5 [ООС.pdf, стр. 108], строка № 6"
    caption = "Таблица 10.2.2 — Плата за размещение отходов, ПК 2"
    md = "\n".join("| " + " | ".join(r) + " |" for r in example())
    gen._write_body(doc, warning + "\n\n" + caption + "\n\n" + md, "10.2", 2)
    for value in (warning, caption):
        p, = [p for p in doc.paragraphs if p.text == value]
        assert p.paragraph_format.keep_with_next and p.paragraph_format.keep_together
        assert p.style.name == "Normal"
    assert doc.tables[0].cell(0, 0).paragraphs[0].runs[-1].bold


@pytest.mark.parametrize(("i", "j", "s"), [
    (0, 0, "Номер"), (0, 5, "Код ФККО"), (0, 6, "Плата, руб./год"),
    (1, 0, "Код"), (1, 1, "Другой текст"), (1, 2, "IV"), (1, 3, "0"), (1, 6, "1"),
    (3, 2, "5"), (3, 3, "0,1"), (3, 4, "0"), (3, 5, "1,19"),
    (4, 1, "Эксплуатация"), (4, 1, ""), (4, 1, "Период ◈ проверить"),
    (5, 0, "0030"), (5, 0, ""), (5, 1, "◈ источник"), (5, 1, ""),
    (5, 3, "1,234500E-09"), (5, 4, "663,20 руб."), (5, 5, "формула"),
    (6, 6, "12 345 678,91"), (7, 1, "Выводы"), (8, 6, ""), (8, 6, "◈ 123,45"),
])
def test_different_structure_or_long_values_use_standard_table(i, j, s):
    rows = example()
    rows[i][j] = s
    assert not _payment_grid(rows, 8305)
    doc = Document()
    gen._add_table(doc, rows)
    out = xml(doc)
    assert not list(out.iter(qn("w:gridSpan")))
    actual = [[text(c) for c in r.findall(qn("w:tc"))] for r in out.iter(qn("w:tr"))]
    assert actual == rows


def test_incomplete_or_narrow_table():
    rows = example()
    assert not _payment_grid(rows, 8000)
    assert not _payment_grid(rows[:2], 8300)
    assert not _payment_grid(rows[:-2], 8300)
    rows[2] = rows[2][:-1]
    assert not _payment_grid(rows, 8300)


def test_resume_same_checks_across_layout_change(monkeypatch):
    def signature(version, old=False, source="источник"):
        monkeypatch.setattr(pmoos, "__version__", version)
        return gen._partial_sig("OOS", "91", [], project="тест", indicators_t="", object_type="линейный",
                                source_sig=source, previous_layout=old)
    assert signature("0.118.0") == signature("0.117.0")
    assert signature("0.118.0", True) == signature("0.116.0")
    assert signature("0.118.0") != signature("0.118.0", True)
    assert signature("0.118.0") != signature("0.118.0", source="новый том")
    assert signature("0.118.0") != signature("99.0.0")
