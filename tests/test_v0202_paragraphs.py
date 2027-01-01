"""Документ Word. Проверяем место, полный текст замены, одинаковые и похожие повторы."""

import runpy
from pathlib import Path

from docx import Document
import pytest

from pmoos.output import docx_writer as writer

fixture = runpy.run_path(str(Path(__file__).with_name("test_v073_shape.py")))
OLD, NEW = fixture["OLD"], fixture["NEW"]
volume, answer, project = (fixture[k] for k in ("_volume", "_answer", "_project"))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))


@pytest.mark.parametrize(
    "old,new",
    [
        ("две", "три"),
        ("июня", "июля"),
        ("Десна", "Весна"),
        ("левого", "правого"),
        ("приложение А", "приложение Б"),
        ("с учётом", "без учёта"),
        ("10 дней", "11 дней"),
    ],
)
def test_small_changes_even_with_high_similarity(old, new):
    prefix = "В период строительства предусмотрены меры по снижению шума в пределах зоны обследования. " * 3
    assert not writer._same_text(prefix + old, prefix + new)
    assert writer._same_text(prefix + old, prefix + old)


def record(root, doc, row):
    name, src = project(root, doc, row)
    data = src.read_bytes()
    (item,) = writer.preview_corrections(name, [src])["volumes"][0]["changes"]
    files, errors = writer.write_corrected_volumes(name, [src])
    assert not errors and src.read_bytes() == data
    (corrected,) = [f for f in files if f.name.endswith("_КОРР.docx")]
    return item, [p.text for p in writer._all_paragraphs(Document(corrected))]


@pytest.mark.parametrize("kind", ["title", "contents", "table", "repeat", "another_word"])
def test_match_scope(tmp_path, kind):
    doc, target = volume()
    entry = answer()
    if kind == "title":
        doc.paragraphs[1].style = "Normal"
        doc.paragraphs[3].text = OLD
        entry.update(edit_location="Том 6.2")
    elif kind == "contents":
        doc.paragraphs[7].insert_paragraph_before("Содержание")
        doc.paragraphs[8].insert_paragraph_before(OLD)
    elif kind == "table":
        doc.tables[0].cell(2, 1).text = OLD
        entry.update(remark="При строительстве уточнить количество точек наблюдения.")
    else:
        text = (
            "В период проведения строительных работ контроль качества окружающего воздуха производится "
            "на границе ближайшего жилого дома и в санитарной зоне. " + OLD
        )
        target.text = text
        doc.add_paragraph(text if kind == "repeat" else text.replace("две", "три"))
        entry.update(edit_was=text, edit_shall=NEW)
    item, result = record(tmp_path, doc, entry)
    if kind == "table":
        assert item["mode"] == "manual" and not item["replacements"]
        assert result.count(OLD) == 2 and NEW not in result
    elif kind in ("title", "contents"):
        assert result.count(OLD) == result.count(NEW) == 1
        assert item["replacements"][0]["paragraph"] == result.index(NEW) + 1
    else:
        assert len(item["replacements"]) == (2 if kind == "repeat" else 1)
        if kind == "another_word":
            assert text.replace("две", "три") in result
        for change in item["replacements"]:
            assert change["after"] == result[change["paragraph"] - 1] == NEW


def test_preview_is_the_saved_paragraph(tmp_path):
    doc, target = volume()
    before = target.text = "Соседнее предложение. " + OLD + " Важное уточнение."
    item, result = record(tmp_path, doc, answer())
    (place,) = item["replacements"]
    assert place["before"] == before
    assert place["after"] == result[place["paragraph"] - 1] == before.replace(OLD, NEW)


def test_user_proposal_is_not_cut_to_3000(tmp_path):
    doc, target = volume()
    text = "В пределах участка контролируется качество окружающего воздуха. " * 54 + OLD
    target.text = text
    item, result = record(tmp_path, doc, answer(text, text.replace(OLD, NEW)))
    assert item["was_full"] == text and item["mode"] != "skip"
    assert result[9] in (text, text.replace(OLD, NEW))


@pytest.mark.parametrize("kind", ["normal", "two_centered", "style", "page_break_before"])
def test_plain_cover_with_volume_label_is_not_body(tmp_path, kind):
    from docx.enum.style import WD_STYLE_TYPE
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    doc, _ = volume()
    doc.paragraphs[1].style = "Normal"
    doc.paragraphs[3].text = OLD
    for p in doc.paragraphs[2 if kind == "two_centered" else 0 : 4]:
        p.alignment = None
    if kind == "style":
        st = doc.styles.add_style("Строки титульного листа", WD_STYLE_TYPE.PARAGRAPH)
        st.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
        for p in doc.paragraphs[:4]:
            p.style = st
    elif kind == "page_break_before":
        doc.paragraphs[4].paragraph_format.page_break_before = True
    row = answer()
    row["edit_location"] = "Том 6.2"
    item, result = record(tmp_path, doc, row)
    assert [p["paragraph"] for p in item["replacements"]] == [10]
    assert result[3] == OLD and result[9] == NEW


@pytest.mark.parametrize("title", ["Содержание", "ОГЛАВЛЕНИЕ"])
def test_cell_label_does_not_protect_the_rest_of_the_volume(tmp_path, title):
    doc, _ = volume("cell")
    doc.tables[0].cell(0, 0).text = title
    item, result = record(tmp_path, doc, answer())
    assert item["mode"] == "replace" and result[11] == title and result[14] == NEW
    assert item["replacements"][0]["paragraph"] == 15


def test_unstyled_heading_repeated_after_contents():
    doc = Document()
    for line in (
        "Содержание",
        "1. Общие сведения .......... 2",
        "2. Контроль шума",
        "при строительстве .......... 3",
        "2. Контроль шума",
        "при строительстве",
        OLD,
    ):
        doc.add_paragraph(line)
    ix = writer._Index(doc)
    assert ix.form == {0, 1, 2, 3}


@pytest.mark.parametrize(
    "previous,proposed",
    [
        ("100\nлитров в сутки", "литров в сутки"),
        ("100 \r\nм³ в сутки", "м³ в сутки"),
        ("100 \r\nЛитров в сутки", "Литров в сутки"),
        ("100\nЛИТРОВ в сутки", "ЛИТРОВ в сутки"),
        ("10\nмг/л", "20\nмг/л"),
        ("Использован прибор АБ-В", "Использован прибор А-БВ"),
        ("Станция АБ-В", "Станция АБВ"),
        ("Условие ПДК > ПДУ", "Условие ПДК < ПДУ"),
    ],
)
def test_must_not_skip_quantity_or_identifier(previous, proposed):
    assert not writer._same_text(previous, proposed)
    assert not writer._same_text(proposed, previous)


def test_preview_shows_real_paragraph_numbers_not_pages(tmp_path):
    doc, target = volume()
    target.text = OLD[:29]
    doc.paragraphs[10].insert_paragraph_before(OLD[29:])
    item, result = record(tmp_path, doc, answer())
    (place,) = item["replacements"]
    assert (place["paragraph"], place["end"]) == (10, 11)
    assert "10–11" in item["placed"] and "стр." not in item["placed"]
    assert place["before"] == OLD[:29] + "\n" + OLD[29:]
    assert place["after"] == result[9] == NEW
