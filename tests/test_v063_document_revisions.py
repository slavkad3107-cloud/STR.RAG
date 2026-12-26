"""Проверка цепочки от решения эксперта до содержимого DOCX и статуса в XLSX."""
import json
import os
from pathlib import Path

import pytest
from docx import Document
from openpyxl import load_workbook

from app.gui import server
from pmoos.output import docx_writer as writer
from pmoos.output.changes_table import build_changes_xlsx
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block


PROJECT = "Проверка редакций"
BEFORE = "Отходы передаются специализированной организации по договору на оказание услуг по обращению с отходами."
ORG = "ООО «ЭкоТранс-Сервис»"
REQ = "№ 77-О от 01.02.2025"
AFTER = f"Отходы передаются {ORG} по договору {REQ} на оказание услуг по обращению с отходами."
# В этих сценариях проверяем замену уже согласованного текста и историю тома.
# Формулировки с обещанием отдельно проверяются в test_v076_pending.
TEXT = "В проектной документации указан согласованный порядок вывоза отходов."
LOCATION = "Том 6.1, п. 5.3"
OLD = "Отходы передаются на обезвреживание лицензированной организации с обязательным оформлением документов."
NEW = "Отходы поступают на утилизацию лицензированной организации с оформлением актов согласно договору."


@pytest.fixture
def case(monkeypatch, tmp_path):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(writer, "_LAST_WRITTEN", {})
    monkeypatch.setattr(writer, "_PLAN_CACHE", {})
    monkeypatch.setattr(writer, "_PLAN_PROJECT", {})
    src = server._corr_dir(PROJECT) / "Том 6.1.docx"
    doc = Document()
    filler = "Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома."
    for text in ("1. Общие сведения", filler, "5.3. Обращение с отходами", filler, BEFORE, filler):
        doc.add_paragraph(text)
    doc.save(src)
    row = dict(number="1", status="edited", expert_fields=["answer"], answer=TEXT, user_answer=TEXT,
               remark="Указать организацию и договор на передачу отходов.", edit_location=LOCATION,
               edit_was=BEFORE, edit_shall=AFTER, target_volumes=["6.1"], sources=[], attachments=[],
               was_verified=True, unsupported_entities_shall=[REQ, ORG], force_apply={"6.1": True},
               confirmed_requisites=[key for entity in (REQ, ORG)
                                     for key in writer.req_keys(writer.req_text(AFTER), entity)])
    _save(row)
    return src, row


def _save(row):
    project_paths(PROJECT)["answers"].write_text(
        json.dumps({"project": PROJECT, "answers": [row]}, ensure_ascii=False), encoding="utf-8")


def _write():
    result = server.api_corr_write({}, {"project": PROJECT})
    assert not result["failed"] and not result["reverify_error"]
    return Path(result["outputs"][0])


def test_revoke_after_preview(case):
    assert server.api_corr_preview({}, {"project": PROJECT})["stats"]["replace"] == 1
    result = server.set_requisite_confirmed(PROJECT, "1", REQ, False)
    assert not result["confirmed"]
    assert server.api_corr_preview({}, {"project": PROJECT})["stats"]["manual"] == 1
    assert Document(_write()).paragraphs[4].text == BEFORE
    assert writer.last_report(PROJECT)["stats"]["replace"] == 0


def test_newly_accepted_requires_rewrite(case):
    from pmoos.output.changes_table import changes_rows
    _, row = case
    second = dict(row, number="2", status="proposed")
    project_paths(PROJECT)["answers"].write_text(
        json.dumps({"project": PROJECT, "answers": [row, second]}, ensure_ascii=False), encoding="utf-8")
    _write()
    block.set_decision(PROJECT, "2", status="accepted")
    meta = writer.volume_statuses_meta(PROJECT)
    assert meta["stale"] and meta["changed"] == ["2"]
    assert "перезапишите тома" in changes_rows(PROJECT)[1]["vol_status"]


def test_obsolete_manual_file_preserved_outside_delivery(case):
    server.set_requisite_confirmed(PROJECT, "1", REQ, False)
    folder = _write().parent
    aux, = folder.glob("*_РУЧНЫЕ_ПРАВКИ.docx")
    assert aux.name in writer.last_report(PROJECT)["output_keys"]
    assert not writer.volume_statuses_meta(PROJECT)["stale"]
    aux.write_bytes(b"edited by hand")
    assert writer.volume_statuses_meta(PROJECT)["stale"]
    server.set_requisite_confirmed(PROJECT, "1", REQ, True)
    _write()
    assert not aux.exists()
    report = writer.last_report(PROJECT)
    assert (Path(report["archive"]) / aux.name).read_bytes() == b"edited by hand"
    assert report["stats"]["manual"] == 0 and not writer.volume_statuses_meta(PROJECT)["stale"]


def test_new_manual_file_locked_mid_publication(case, monkeypatch):
    folder = _write().parent
    previous = {f.name: f.read_bytes() for f in folder.iterdir()}
    server.set_requisite_confirmed(PROJECT, "1", REQ, False)
    real = Path.replace

    def interrupt(path, destination):
        if "РУЧНЫЕ_ПРАВКИ" in path.name:
            raise PermissionError("locked")
        return real(path, destination)

    monkeypatch.setattr(Path, "replace", interrupt)
    with pytest.raises(RuntimeError, match="РУЧНЫЕ_ПРАВКИ"):
        _write()
    assert previous == {f.name: f.read_bytes() for f in folder.iterdir()}
    assert writer.volume_statuses_meta(PROJECT)["stale"]


def test_source_changed_from_pdf_to_docx(case):
    import fitz
    src, _ = case
    original = src.parent / "_orig" / f"{src.stem}.pdf"
    original.parent.mkdir(exist_ok=True)
    with fitz.open() as pdf:
        pdf.new_page().insert_text((50, 50), "Fixture page 1")
        pdf.save(original)
    result = _write()
    assert result.name.endswith("_РАБОЧАЯ_КОПИЯ.docx")
    marked = result.parent / f"{src.stem}_ПРАВКИ.pdf"
    assert marked.name in writer.last_report(PROJECT)["output_keys"]
    with fitz.open(marked) as pdf:
        assert pdf.page_count >= 1
    assert not writer.volume_statuses_meta(PROJECT)["stale"]
    marked.write_bytes(b"edited")
    assert writer.volume_statuses_meta(PROJECT)["stale"]
    original.unlink()
    assert _write().name.endswith("_КОРР.docx")
    archive = Path(writer.last_report(PROJECT)["archive"])
    assert not result.exists() and not marked.exists()
    assert (archive / marked.name).read_bytes() == b"edited"
    assert (archive / result.name).exists()
    assert not writer.volume_statuses_meta(PROJECT)["stale"]


def test_full_text_in_report_including_long_changes(case):
    src, row = case
    was = ("Материалы инженерных изысканий передаются заказчику в полном объёме. " * 22).strip() + " КОНЕЦ БЫЛО."
    shall = ("Объёмы изысканий определяются заданием на проектирование и программой работ. " * 36).strip() + " КОНЕЦ СТАЛО."
    row.update(edit_was=was, edit_shall=shall, was_verified=False,
               force_apply={}, confirmed_requisites=[], unsupported_entities_shall=[])
    _save(row)
    _, failed = writer.write_corrected_volumes(PROJECT, [src])
    assert not failed
    report = writer.last_report(PROJECT)
    entry, = report["volumes"][0]["rows"]
    assert entry["was"] == was and entry["shall"] == shall
    doc = Document(report["report_docx"])
    cells = doc.tables[0].rows[1].cells
    assert cells[3].text == was and cells[4].text == shall
    assert doc.sections[0].page_width > doc.sections[0].page_height
    assert "tblHeader" in doc.tables[0].rows[0]._tr.xml
    assert "ручн" in " ".join(p.text for p in doc.paragraphs)
    _check_table_widths(doc)


def _check_table_widths(doc):
    page = doc.sections[0]
    space = page.page_width.mm - page.left_margin.mm - page.right_margin.mm
    table = doc.tables[0]
    grid = [c.width.mm for c in table.columns]
    assert not table.autofit and abs(space - sum(grid)) < 0.1
    for row in table.rows:
        assert [c.width.mm for c in row.cells] == pytest.approx(grid, abs=0.1)


def test_manual_claim_visible_in_both_answer_formats(case):
    from pmoos.output import answers_table as table
    _, row = case
    row["user_answer"] = "В разделе проекта уточнены сведения об организации."
    _save(row)
    server.set_requisite_confirmed(PROJECT, "1", REQ, False)
    _write()
    before = project_paths(PROJECT)["answers"].read_bytes()
    doc = Document(table.build_answers_table_docx(PROJECT))
    _check_table_widths(doc)
    sheet = load_workbook(table.build_answers_table_xlsx(PROJECT)).active
    word = doc.tables[0].rows[1].cells
    for text, status in ((word[4].text, word[6].text), (sheet["E2"].value, sheet["G2"].value)):
        assert text.startswith("⚠ ВНЕСЕНИЕ ПРАВКИ НЕ ПОДТВЕРЖДЕНО")
        assert "ручного размещения" in text and row["user_answer"] in text
        assert "внесение правки в тома не подтверждено" in status
    change_status = load_workbook(build_changes_xlsx(PROJECT)).active["F2"].value
    assert "внесение правки в тома не подтверждено" in change_status
    assert project_paths(PROJECT)["answers"].read_bytes() == before


@pytest.mark.parametrize("states,answer,flag", [
    ({}, "Сведения уточнены.", True),
    ({"1": {"mode": "skip", "status": "пропуск"}}, "Исправили текст.", True),
    ({"1": {"mode": "replace", "status": "✗ НЕ ВНЕСЕНО"}}, "Изменения внесены.", True),
    ({"1": {"mode": "manual"}}, "Раздел будет дополнен.", False),
    ({"1": {"mode": "manual"}}, "Показатели не уточнены.", False),
    ({"1": {"mode": "manual"}}, "Показатели приведены в источнике.", False),
    ({"1": {"mode": "insert", "status": "✓ вставлено"}}, "Сведения уточнены.", True),
    ({"1": {"mode": "insert", "status": "✓ вставлено", "verified": True}}, "Сведения уточнены.", False),
    ({"1": {"mode": "manual"}, "2": {"mode": "replace", "status": "✓ заменено", "verified": True}},
     "Исправлено.", False),
])
def test_unconfirmed_edit_claim_is_tied_to_actual_report(states, answer, flag):
    from pmoos.output import answers_table as table
    row = {"number": "18", "answer": answer, "status": "accepted"}
    assert bool(table._with_corr(row, {"18": states}).get("_corr_unapplied")) is flag
    assert "_corr_unapplied" not in table._with_corr(row, {})
    assert "_corr_unapplied" not in row


@pytest.mark.parametrize("side", ["sources", "answers"])
def test_unverified_revision_rejected(case, side):
    src, row = case
    verified = writer._source_keys([src])
    answers = writer._answers_key([row])
    if side == "sources":
        src.write_bytes(b"changed")
    else:
        server.set_requisite_confirmed(PROJECT, "1", REQ, False)
    with pytest.raises(RuntimeError, match="За время проверки изменились"):
        writer.write_corrected_volumes(PROJECT, [src], verified_sources=verified, verified_answers=answers)
    assert not writer.last_report(PROJECT)


@pytest.mark.parametrize("change", ["confirmed_requisites", "checks_failed", "volume_edits", "ai_shall",
                                    "expert_fields", "attachments", "flags_stale"])
def test_key_includes_safety_inputs(case, change):
    _, row = case
    assert writer._answers_key([row]) != writer._answers_key([dict(row, **{change: ["изменение"]})])


def test_only_volume_text_changed(case):
    _, row = case
    row.update(edit_shall="Общее пояснение.", expert_fields=["answer", "volume_edits.6.1.edit_shall"],
               volume_edits={"6.1": dict(edit_was=BEFORE, edit_shall=OLD, edit_location=LOCATION)})
    for field in ("confirmed_requisites", "force_apply", "unsupported_entities_shall"):
        row.pop(field)
    _save(row)
    output = _write()
    assert Document(output).paragraphs[4].text == OLD
    assert not writer.volume_statuses_meta(PROJECT)["stale"]
    block.edit_answer(PROJECT, "1", {"volume_edits": {"6.1": {"edit_shall": NEW}}})
    assert writer.volume_statuses_meta(PROJECT)["changed"] == ["1"]
    ws = load_workbook(build_changes_xlsx(PROJECT)).active
    assert ws["D2"].value == NEW
    assert "✓ заменено" not in ws["F2"].value and "перезапишите тома" in ws["F2"].value
    assert Document(output).paragraphs[4].text == OLD
    assert Document(_write()).paragraphs[4].text == NEW
    assert "✓ заменено" in load_workbook(build_changes_xlsx(PROJECT)).active["F2"].value


@pytest.mark.parametrize("change", ["answer", "source", "new_source"])
def test_changes_during_assembly_keep_previous_outputs(case, change, monkeypatch):
    src, _ = case
    _write()
    folder = project_paths(PROJECT)["out"]
    previous = {f.name: f.read_bytes() for f in folder.iterdir()}
    real = writer.verify_corrected

    def interrupt(*args, **kwargs):
        if change == "answer":
            server.set_requisite_confirmed(PROJECT, "1", REQ, False)
        else:
            doc = Document(src)
            doc.add_paragraph("Добавленный абзац")
            doc.save(src if change == "source" else src.with_name("Том 6.2.docx"))
        return real(*args, **kwargs)

    monkeypatch.setattr(writer, "verify_corrected", interrupt)
    with pytest.raises(RuntimeError, match="изменились исходные тома или решения"):
        _write()
    assert previous == {f.name: f.read_bytes() for f in folder.iterdir()}
    assert writer.volume_statuses_meta(PROJECT)["stale"]


@pytest.mark.parametrize("side", ["original", "output"])
def test_document_changes_with_preserved_mtime_invalidate_status(case, side):
    src, _ = case
    output = _write()
    changed = src if side == "original" else output
    times = changed.stat()
    doc = Document(changed)
    doc.paragraphs[4].text = NEW
    doc.save(changed)
    os.utime(changed, ns=(times.st_atime_ns, times.st_mtime_ns))
    assert writer.volume_statuses_meta(PROJECT)["stale"]
    assert writer.volume_statuses(PROJECT)["1"]["6.1"]["stale"]
    assert "перезапишите тома" in load_workbook(build_changes_xlsx(PROJECT)).active["F3"].value


@pytest.mark.parametrize("recipient", [
    "ООО УК «Вельмира»", "ООО СК «Вельмира»", "ООО ТК Вельмира", "ГБУ Псковской области «Вельмира»",
    "Обществу с ограниченной ответственностью «Вельмира»", "государственному бюджетному учреждению «Вельмира»",
    'на полигон ТКО "Вельмира"', "на полигон ТБО «Вельмира»", "ФКУ Упрдор «Вельмира»",
    "МУП г. Опочка «Вельмира»", "OOO «Вельмира»", "региональному оператору по обращению с ТКО «Вельмира»",
    "ФГБУ «Вельмира и областной институт исследования объектов лесного фонда на территории Северного региона»",
    *[f"{form} «Вельмира»" for form in "ФКУ МКУ МП МБУ МАУ ГБУЗ НИИ АО НПП НПО АНО Фонд филиал карьер АБЗ".split()],
])
def test_unconfirmed_recipient_is_not_written_even_with_force(case, recipient):
    src, row = case
    shall = f"Отходы передаются {recipient} по договору на оказание услуг по обращению с отходами."
    entities = writer._novel_entities(shall, BEFORE)
    assert any("Вельмира" in entity for entity in entities)
    assert not writer._novel_entities(shall, BEFORE + " " + recipient)
    row.update(edit_shall=shall, confirmed_requisites=[], unsupported_entities_shall=entities)
    plan, _ = writer.plan_corrections(Document(src), [row], "6.1")
    assert plan[0]["mode"] == "manual" and plan[0].get("force_failed")
    assert "Вельмира" not in plan[0]["shall"]


def test_places_and_titles_are_not_legal_entities():
    text = "В составе СП «Себеж» и МО «Северное». Раздел «Охрана окружающей среды». УПРЗА «Эколог»."
    assert not writer._novel_entities(text, BEFORE)
