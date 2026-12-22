"""Только временные DOCX. Проверка мест ручной правки без Word и без рабочих проектов."""
from __future__ import annotations

from copy import deepcopy
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement

from pmoos.output.docx_compare import compare_docx, text_blocks


OLD = "Высота трубы составляет 5,00 м."
NEW = "Высота трубы составляет 8,25 м."


def _row(was=OLD, shall=NEW, **extra):
    return {"mode": "manual", "was": was, "shall": shall, **extra}


def _doc(path, *texts):
    doc = Document()
    for t in texts:
        doc.add_paragraph(t)
    doc.save(path)
    return path


@pytest.mark.parametrize("kind", ["empty", "text", "picture", "two", "inside"])
def test_word_adds_one_empty_paragraph_after_final_table(tmp_path, kind):
    a, b = tmp_path / "source.docx", tmp_path / "edited.docx"
    doc = Document()
    doc.add_paragraph(OLD)
    cell = doc.add_table(rows=1, cols=1).cell(0, 0)
    cell.text = "Данные"
    doc.save(a)
    doc.paragraphs[0].text = NEW
    if kind == "inside":
        cell.add_paragraph()
    else:
        p = doc.add_paragraph("Другой текст" if kind == "text" else "")
        if kind == "picture":
            p.add_run()._r.append(OxmlElement("w:drawing"))
        if kind == "two":
            doc.add_paragraph()
    doc.save(b)
    if kind == "empty":
        assert compare_docx(a, b, [_row()])["rows"][0]["match"]
    else:
        with pytest.raises(ValueError, match="Структура"):
            compare_docx(a, b, [_row()])


def test_exact_fragment_and_results_in_input_order(tmp_path):
    a = _doc(tmp_path / "исходный.docx", "Том Б", OLD, "Окончание")
    b = tmp_path / "возврат.docx"
    doc = Document(a)
    doc.paragraphs[1].clear().add_run("Высота трубы ")
    doc.paragraphs[1].add_run("составляет 8,25 м.").bold = True
    doc.save(b)
    rows = [_row(mode="replace"), _row("5,00 м", "8,25 м"), _row("", NEW), _row(mode="skip")]
    saved = deepcopy(rows), a.read_bytes(), b.read_bytes()
    result = compare_docx(a, b, rows)
    assert result["blocks"] == 3 and result["changes"] == 1
    assert [r["match"] for r in result["rows"]] == [False, True, False, False]
    match = result["rows"][1]
    assert (match["before"], match["after"], match["place"]) == (OLD, NEW, "Абзац 2")
    assert all(r["reason"] and set(r) == {"before", "after", "reason", "match", "place"}
               for r in result["rows"])
    assert saved == (rows, a.read_bytes(), b.read_bytes())


@pytest.mark.parametrize("old,new,was,shall", [
    (OLD, NEW.replace("8,25", "8,250"), OLD, NEW),
    (OLD, NEW.replace("8,25", "8.25"), OLD, NEW),
    (OLD, NEW.replace("8,25", "8,26"), OLD, NEW),
    (OLD, NEW.replace("трубы", "канала"), "5,00", "8,25"),
    (OLD, NEW + OLD, OLD, NEW),
    (OLD, OLD, OLD, NEW),
    ("Высота 15 м.", "Высота 18 м.", "5 м", "8 м"),
    ("Высота 2,5 м.", "Высота 2,8 м.", "5 м", "8 м"),
    ("Высота 5,05 м.", "Высота 8,05 м.", "5", "8"),
    ("Высота 15 000 м.", "Высота 18 000 м.", "15", "18"),
    ("Температура: -5 °C.", "Температура: -7 °C.", "5", "7"),
    ("Температура: −5 °C.", "Температура: −7 °C.", "5", "7"),
    ("Температура: +5 °C.", "Температура: +7 °C.", "5", "7"),
    ("Высота 5 м и 5 м.", "Высота 8 м и 5 м.", "5 м", "8 м"),
])
def test_no_approximate_numbers_or_partial_agreement(tmp_path, old, new, was, shall):
    a = _doc(tmp_path / "a.docx", "Том 6.1", old)
    b = _doc(tmp_path / "b.docx", "Том 6.1", new)
    assert not compare_docx(a, b, [_row(was, shall)])["rows"][0]["match"]


def test_ambiguous_excerpt_needs_explicit_full_block(tmp_path):
    a = _doc(tmp_path / "a.docx", OLD, "", OLD, "Итог")
    b = _doc(tmp_path / "b.docx", OLD, "", NEW, "Итог")
    assert text_blocks(a)[2] == ("Абзац 3", OLD)
    for row in (_row(), _row(_target_index=0), _row(_target_index=-2),
                _row(_target_index=2.0), _row(_target_index=999), _row("5,00", "8,25", _target_index=2)):
        assert not compare_docx(a, b, [row])["rows"][0]["match"]
    result = compare_docx(a, b, [_row(_target_index=2)])["rows"][0]
    assert result["match"] and result["place"] == "Абзац 3"


def test_repeated_result_and_conflicting_rows(tmp_path):
    a = _doc(tmp_path / "a.docx", "Том Б", OLD, "Заключение")
    b = _doc(tmp_path / "b.docx", "Том Б", NEW, "Заключение")
    conflict = [_row(), _row("5,00", "8,25"), _row(_target_index=1)]
    assert not any(r["match"] for r in compare_docx(a, b, conflict)["rows"])
    c = _doc(tmp_path / "c.docx", "Том Б", NEW, NEW)
    assert not compare_docx(a, c, [_row()])["rows"][0]["match"]


def test_wrong_cell_or_second_paragraph_never_proves_replacement(tmp_path):
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    doc = Document()
    doc.add_paragraph("Проверяемая таблица")
    t = doc.add_table(rows=2, cols=2)
    t.cell(0, 0).text = "Колонка"
    t.cell(0, 1).text = "Значение"
    t.cell(1, 0).text = "Описание"
    t.cell(1, 1).text = "Данные проекта"
    p = t.cell(1, 1).add_paragraph(OLD)
    doc.save(a)
    assert text_blocks(a)[-1] == ("Таблица 1, строка 2, ячейка 2, абзац 2", OLD)
    t.cell(1, 0).text = NEW
    doc.save(b)
    assert not compare_docx(a, b, [_row()])["rows"][0]["match"]
    t.cell(1, 0).text = "Описание"
    p.text = NEW
    doc.save(b)
    assert compare_docx(a, b, [_row()])["rows"][0]["match"]


@pytest.mark.parametrize("kind", ["hidden", "hidden_style", "hidden_base_style", "inserted", "deleted",
                                  "moveTo", "field", "locked", "property_change"])
def test_hidden_or_tracked_changes_do_not_count(tmp_path, kind):
    a = _doc(tmp_path / "a.docx", "Том 6.1", OLD)
    doc = Document(a)
    p = doc.paragraphs[1]
    p.text = NEW
    run = p.runs[0]
    if kind == "hidden":
        run.font.hidden = True
    elif kind.startswith("hidden_"):
        style = doc.styles.add_style("Invisible", WD_STYLE_TYPE.CHARACTER)
        style.font.hidden = True
        if kind == "hidden_base_style":
            derived = doc.styles.add_style("AlsoInvisible", WD_STYLE_TYPE.CHARACTER)
            derived.base_style = style
            style = derived
        run.style = style
    elif kind == "property_change":
        run._r.get_or_add_rPr().append(OxmlElement("w:rPrChange"))
    elif kind == "field":
        run._r.append(OxmlElement("w:fldChar"))
    else:
        tag = {"inserted": "ins", "deleted": "del", "locked": "sdt", "moveTo": "moveTo"}[kind]
        element = OxmlElement("w:" + tag)
        element.append(run._r)
        p._p.append(element)
    b = tmp_path / "b.docx"
    doc.save(b)
    assert not compare_docx(a, b, [_row()])["rows"][0]["match"]


def test_frame_follows_body_iter_order_with_no_duplicate_text(tmp_path):
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    doc = Document()
    parent = doc.add_paragraph("Сведения о выбросах")
    inner = OxmlElement("w:txbxContent")
    nested = OxmlElement("w:p")
    run = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = OLD
    run.append(t)
    nested.append(run)
    inner.append(nested)
    parent._p.append(inner)
    doc.add_paragraph("")
    doc.save(a)
    t.text = NEW
    doc.save(b)
    assert [t for _, t in text_blocks(a)] == ["Сведения о выбросах", OLD, ""]
    row = compare_docx(a, b, [_row(_target_index=1)])["rows"][0]
    assert row["match"] and "Рамка" in row["place"]


@pytest.mark.parametrize("change", ["swap_rows", "column", "hidden_label", "tracked_row", "correct"])
def test_selected_repeated_value_requires_same_table_context(tmp_path, change):
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    doc = Document()
    for heading in ("Том 6.1", "Охрана атмосферного воздуха", "Источники выбросов"):
        doc.add_paragraph(heading)
    tab = doc.add_table(rows=3, cols=2)
    for i, labels in enumerate((("ИЗА", "Высота"), ("6001", "2,00"), ("6002", "2,00"))):
        for j, text in enumerate(labels):
            tab.cell(i, j).text = text
    doc.save(a)
    index = next(i for i, (_, t) in enumerate(text_blocks(a)) if t == "2,00")
    tab.cell(1, 1).text = "3,00"
    if change == "swap_rows":
        tab.cell(1, 0).text, tab.cell(2, 0).text = "6002", "6001"
    if change == "column":
        tab.cell(0, 1).text = "Диаметр"
    if change == "hidden_label":
        tab.cell(1, 0).paragraphs[0].runs[0].font.hidden = True
    if change == "tracked_row":
        tab.rows[1]._tr.get_or_add_trPr().append(OxmlElement("w:ins"))
    doc.save(b)
    row = compare_docx(a, b, [_row("2,00", "3,00", _target_index=index)])["rows"][0]
    assert row["match"] is (change == "correct")


def test_swapped_labels_around_chosen_paragraph(tmp_path):
    a = _doc(tmp_path / "a.docx", "Том Б", "Участок А", OLD, "Участок Б", OLD)
    b = _doc(tmp_path / "b.docx", "Том Б", "Участок Б", NEW, "Участок А", OLD)
    assert not compare_docx(a, b, [_row(_target_index=2)])["rows"][0]["match"]


@pytest.mark.parametrize("distance", [0, 100])
def test_unstructured_table_in_pdf_copy_does_not_match_another_source(tmp_path, distance):
    items = ["Расчёт выбросов", "Показатели", "Высота источника, м", "ИЗА", "X", "Y", "Высота",
             "6001", "220", "255", *(["Дополнительная графа"] * distance), "2,00", "6002", "230", "267", "2,00"]
    a = _doc(tmp_path / "a.docx", *items)
    target = 10 + distance
    row = _row("2,00", "3,00", _target_index=target)
    items[target] = "3,00"
    b = _doc(tmp_path / "b.docx", *items)
    assert compare_docx(a, b, [row])["rows"][0]["match"]
    items[7] = "6011"
    c = _doc(tmp_path / "c.docx", *items)
    result = compare_docx(a, c, [row])
    assert result["changes"] == 2 and not result["rows"][0]["match"]
    assert "источник" in result["rows"][0]["reason"]


def test_independent_explicit_changes_in_pdf_copy(tmp_path):
    a = _doc(tmp_path / "a.docx", "Пункт первый", "6001", "2,00", "Второй пункт", "6002", "2,00")
    b = _doc(tmp_path / "b.docx", "Пункт первый", "6001", "3,00", "Второй пункт", "6002", "4,00")
    result = compare_docx(a, b, [_row("2,00", "3,00", _target_index=2), _row("2,00", "4,00", _target_index=5)])
    assert all(r["match"] for r in result["rows"])


def test_number_with_sign_is_a_valid_whole_value(tmp_path):
    a = _doc(tmp_path / "a.docx", "Том Б", "Температура: -5 °C.")
    b = _doc(tmp_path / "b.docx", "Том Б", "Температура: -7 °C.")
    assert compare_docx(a, b, [_row("-5", "-7")])["rows"][0]["match"]


def test_volume_identity_not_just_number_of_unchanged_blocks(tmp_path):
    a = _doc(tmp_path / "a.docx", "Том 6.1", OLD, "Итого", "Сведения о приложениях")
    b = _doc(tmp_path / "b.docx", "Том 6.2", NEW, "Итого", "Сведения о приложениях")
    with pytest.raises(ValueError, match="том"):
        compare_docx(a, b, [_row()])


def test_verify_active_word_part_before_comparing_text(tmp_path):
    a = _doc(tmp_path / "a.docx", OLD)
    b = tmp_path / "b.docx"
    with ZipFile(a) as source, ZipFile(b, "w") as out:
        for info in source.infolist():
            contents = source.read(info)
            if info.filename == "_rels/.rels":
                contents = contents.replace(b"word/document.xml", b"word/other.xml")
            out.writestr(info, contents)
    with pytest.raises(ValueError, match="основной документ Word"):
        text_blocks(b)


def test_same_number_of_blocks_is_not_enough(tmp_path):
    a = _doc(tmp_path / "a.docx", "Объект А", OLD, "Наименование водотока")
    b = _doc(tmp_path / "b.docx", "Объект Б", NEW, "Защита почв")
    with pytest.raises(ValueError, match="том"):
        compare_docx(a, b, [_row()])
    c = _doc(tmp_path / "c.docx", "Объект А", NEW, "", "Наименование водотока")
    with pytest.raises(ValueError, match="Структура"):
        compare_docx(a, c, [_row()])
    doc = Document()
    doc.add_paragraph("Объект А")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = NEW
    doc.add_paragraph("Наименование водотока")
    doc.save(c)
    with pytest.raises(ValueError, match="Структура"):
        compare_docx(a, c, [_row()])


def test_damaged_file_is_not_docx(tmp_path):
    file = tmp_path / "файл.docx"
    file.write_bytes(b"not a zip")
    with pytest.raises(ValueError, match="DOCX"):
        text_blocks(file)


def test_fifty_thousand_paragraphs(tmp_path):
    # Генерация XML одним проходом, чтобы измерялось чтение, а не работа редактора.
    template = _doc(tmp_path / "template.docx", OLD)
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    with ZipFile(template) as src:
        head, xml = src.read("word/document.xml").split(b"<w:body>")
        _, tail = xml.split(b"</w:body>")
        lines = b"".join(f"<w:p><w:r><w:t>Описательная часть раздела {i}</w:t></w:r></w:p>".encode()
                         for i in range(49999))
        for path, last in ((a, OLD), (b, NEW)):
            with ZipFile(path, "w", ZIP_DEFLATED) as out:
                for name in src.namelist():
                    if name != "word/document.xml":
                        out.writestr(name, src.read(name))
                out.writestr("word/document.xml", head + b"<w:body>" + lines +
                             f"<w:p><w:r><w:t>{last}</w:t></w:r></w:p></w:body>".encode() + tail)
    assert text_blocks(a)[-1] == ("Абзац 50000", OLD)
    result = compare_docx(a, b, [_row(_target_index=49999)] + [_row(f"нет текста {i}") for i in range(75)])
    assert result["changes"] == 1 and result["blocks"] == 50000 and result["rows"][0]["match"]
