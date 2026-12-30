"""Вёрстка листа ручных правок. Пагинацию Word дополнительно сверяем на печатном виде."""
import json

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.shared import Mm, Pt

from pmoos.output import docx_writer as writer


def _entry(**values):
    return dict(number="7", mode="manual", location="Том 4.1, п. 2.1",
                was="Точка наблюдения расположена на границе участка.",
                shall="Точка наблюдения расположена на северной границе участка.") | values


def _volume():
    doc = Document()
    doc.add_paragraph("2.1 Места отбора проб")
    doc.add_paragraph("В контрольной точке производственного участка измеренный показатель составляет "
                      "−12,5 °C по данным лаборатории.")
    return doc


def _render(tmp_path, plan, *, append=False):
    doc = _volume()
    original = doc._element.xml
    aux = None if append else Document()
    stats = writer._apply_plan(doc, plan, writer._Index(doc), aux_doc=aux)
    if not append and not stats["replace"]:
        assert doc._element.xml == original
    elif not append:
        assert doc.paragraphs[-1].text == plan[0]["shall"]
        assert len(doc.paragraphs) == 2
    path = tmp_path / "Листы.docx"
    (doc if append else aux).save(path)
    return Document(path), stats


def _check_flow(doc):
    assert not doc._element.xpath('.//w:br[@w:type="page"]')
    assert all(p.text.strip() for p in doc.paragraphs)


@pytest.mark.parametrize("with_pdf", [False, True])
def test_separate_file_starts_with_work_on_same_page(tmp_path, monkeypatch, with_pdf):
    """Проба 178 в Microsoft Word — первая страница содержала только инструкцию."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    project = "Служебный лист"
    paths = writer.project_paths(project)
    src = tmp_path / "Том 4.1.docx"
    _volume().save(src)
    if with_pdf:
        import fitz
        pdf = src.parent / "_orig" / src.with_suffix(".pdf").name
        pdf.parent.mkdir()
        with fitz.open() as f:
            f.new_page().insert_text((45, 80), "2.1 Recording point")
            f.save(pdf)
    original = src.read_bytes()
    source = Document(src).paragraphs[1].text
    was = source.replace("−12,5", "+12,5")
    shall = was.replace("лаборатории", "испытательной лаборатории")
    row = dict(number="1", status="accepted", remark="Уточнить измеренный показатель.",
               edit_location="Том 4.1, п. 2.1", edit_was=was, edit_shall=shall, was_verified=True,
               target_volumes=["4.1"], attachments=[])
    paths["answers"].write_text(json.dumps({"answers": [row]}, ensure_ascii=False), encoding="utf-8")
    outputs, failures = writer.write_corrected_volumes(project, [str(src)])
    assert outputs and not failures and original == src.read_bytes()
    assert [p.text for p in Document(outputs[0]).paragraphs] == [p.text for p in Document(src).paragraphs]
    doc = Document(paths["out"] / "Том 4.1_РУЧНЫЕ_ПРАВКИ.docx")
    _check_flow(doc)
    assert abs(doc.sections[0].page_width - Mm(210)) < Mm(1)
    assert abs(doc.sections[0].page_height - Mm(297)) < Mm(1)
    title, heading, change = doc.paragraphs
    assert "Том 4.1" in title.text and title.paragraph_format.keep_with_next
    if with_pdf:
        assert "номер страницы PDF-файла" in title.text and "не номер листа в штампе" in title.text
        assert "PDF: " in change.text
    assert "РУЧНОГО РАЗМЕЩЕНИЯ" in heading.text and heading.paragraph_format.keep_with_next
    assert all(not p.paragraph_format.page_break_before for p in doc.paragraphs)
    assert "удалить этот раздел" not in heading.text
    assert change.text.startswith("№1. Куда: Том 4.1, п. 2.1\n")
    assert change.text.count("Расхождение в числе") == 1 and "−12,5" in change.text
    assert ".)." not in change.text and f"\nБЫЛО: {was}\nСТАЛО: {shall}" in change.text
    for label in ("Куда: ", "БЫЛО: ", "СТАЛО: "):
        assert any(r.bold and r.text.endswith(label) and r.font.size >= Pt(11) for r in change.runs)
    assert any(r.text == shall and r.font.highlight_color == WD_COLOR_INDEX.YELLOW for r in change.runs)


@pytest.mark.parametrize("append", [False, True])
@pytest.mark.parametrize("manual", [False, True])
def test_attachment_pages_and_legacy_append(tmp_path, append, manual):
    if manual:
        plan = [_entry(attachments=["Акт обследования"])]
    else:
        # Зарезервировано только приложение, сама замена прошла по точной цитате.
        doc = _volume()
        old = doc.paragraphs[-1].text
        row = dict(number="7", status="accepted", remark="Уточнить организацию.",
                   edit_location="Том 4.1, п. 2.1", edit_was=old,
                   edit_shall=old.replace("лаборатории", "испытательной лаборатории"),
                   was_verified=True, attachments=["Акт обследования"])
        plan, _ = writer.plan_corrections(doc, [row], "4.1")
        assert plan[0]["mode"] == "replace"
    doc, stats = _render(tmp_path, plan, append=append)
    _check_flow(doc)
    assert stats["manual"] == int(manual) and stats["reserved"] == 1
    headings = [p for p in doc.paragraphs if p.text.startswith(("ПРАВКИ ПО", "ПРИЛОЖЕНИЯ"))]
    assert len(headings) == 1 + int(manual)
    assert all(bool(p.paragraph_format.page_break_before) == append for p in headings)
    assert all(p.paragraph_format.keep_with_next for p in headings)
    title, slot = doc.paragraphs[-2:]
    assert "Акт обследования" in title.text and "№ 7" in title.text and title.paragraph_format.keep_with_next
    assert not slot.paragraph_format.keep_with_next
    assert slot.text.startswith("МЕСТО ДЛЯ ВСТАВКИ") and slot.runs[0].font.highlight_color == WD_COLOR_INDEX.YELLOW


def test_long_fields_and_instruction_not_cut_or_repeated(tmp_path):
    text = "Проверить характеристики оборудования и паспортные данные " * 12 + "до начала работ."
    was = "Старая строка.\n" * 60 + "Последняя ячейка таблицы."
    shall = "Новая строка.\n" * 110 + "Конец предлагаемого текста."
    task = "Проверить расход воды. " * 25 + "Расчёт приложить."
    entry = _entry(was=was, shall=shall, calc_task=task, instr_removed=[text, text],
                   hint="Проверить место; Проверить место", pdf_page=64,
                   pdf_sheet=" (лист 63)", pdf_note="выноска у таблицы 2.1")
    doc, _ = _render(tmp_path, [entry])
    p = doc.paragraphs[-1]
    assert not p.paragraph_format.keep_together and not p.paragraph_format.keep_with_next
    assert p.text.count(text) == 1 and p.text.count("Проверить место") == 1
    assert f"БЫЛО: {was}\nСТАЛО: {shall}" in p.text and task in p.text
    assert "стр. 64 (лист 63)" in p.text and "выноска у таблицы 2.1" in p.text


def test_table_stays_under_own_record_without_spacer_page(tmp_path):
    table = "| Показатель | Значение |\n|----|----|\n| Высота | 15 м |"
    rows = [_entry(was="", shall=table, is_table=True, attachments=["Карта"]),
            _entry(number="8", attachments=["Карта", "Схема"])]
    doc, stats = _render(tmp_path, rows)
    _check_flow(doc)
    assert stats["reserved"] == 2
    p = doc.paragraphs[1]
    assert "СТАЛО: (таблица ниже)" in p.text and "БЫЛО:" not in p.text
    assert p.paragraph_format.keep_with_next and p._p.getnext() is doc.tables[0]._tbl
    assert doc.tables[0].cell(1, 1).text == "15 м"
    assert doc.paragraphs[2].text.startswith("№8. Куда:")
    assert any("Карта" in p.text and "№ 7, 8" in p.text for p in doc.paragraphs)
    assert sum(p.text.startswith("МЕСТО ДЛЯ ВСТАВКИ") for p in doc.paragraphs) == 2
