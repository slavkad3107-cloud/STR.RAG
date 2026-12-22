"""Проверка фактического текста в выпущенных документах Word."""
import json
import os
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest
from docx import Document

from pmoos.output import answers_table, docx_writer as writer
from pmoos.paths import project_paths


PROJECT = "Проверка размещения"
P_OLD = "Сбор отходов на площадке осуществляется в открытые контейнеры с последующей передачей на утилизацию."
P_NEW = "Отходы на площадке собирают раздельно в закрытые контейнеры и передают на утилизацию."
C_OLD = "Сточные воды отводятся в накопительный резервуар на срок до начала следующего этапа производства работ."
C_NEW = ("Сточные воды отводятся в герметичный накопительный резервуар на срок до начала следующего этапа "
         "производства работ.")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    for k in ("_PLAN_PROJECT", "_PLAN_CACHE", "_LAST_WRITTEN"):
        monkeypatch.setattr(writer, k, {})
    pp = project_paths(PROJECT)
    src = pp["root"] / "corr_sources" / "Том 6.1.docx"
    src.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    for line in ("1. Общие сведения", "В составе проекта разработки предусмотрен раздел по охране окружающей среды.",
                 "5.3. Обращение с отходами", P_OLD, "5.4. Сточные воды"):
        doc.add_paragraph(line)
    table = doc.add_table(rows=2, cols=2)
    for i, labels in enumerate((("Наименование", "Решение"), ("Отведение стоков", C_OLD))):
        for j, value in enumerate(labels):
            table.cell(i, j).text = value
    doc.add_paragraph("Пояснения по смежным разделам приведены в приложении.")
    doc.save(src)
    rows = [dict(number=str(i), status="accepted", remark=remark, edit_location=f"Том 6.1, п. {sec}",
                 answer="Исправления внесены.", target_volumes=["6.1"], edit_was=before, edit_shall=after,
                 was_verified=True)
            for i, (before, after, remark, sec) in enumerate((
                (P_OLD, P_NEW, "Уточнить порядок сбора отходов на площадке.", "5.3"),
                (C_OLD, C_NEW, "Уточнить порядок отведения сточных вод.", "5.4")), 1)]
    pp["answers"].write_text(json.dumps({"project": PROJECT, "answers": rows}, ensure_ascii=False), encoding="utf-8")
    return src, rows


def _release(project):
    (out,), failed = writer.write_corrected_volumes(PROJECT, [project[0]])
    assert not failed
    return out, writer.last_report(PROJECT)


def test_release_confirms_real_paragraph_and_cell_and_unique_id(project):
    src, _ = project
    before = src.read_bytes()
    out, report = _release(project)
    doc = Document(out)
    assert src.read_bytes() == before and Document(src).paragraphs[3].text == P_OLD
    assert Document(src).tables[0].cell(1, 1).text == C_OLD
    assert doc.paragraphs[3].text == P_NEW and doc.tables[0].cell(1, 1).text == C_NEW
    assert doc.tables[0].cell(1, 0).text == "Отведение стоков"
    assert all(r["verified"] for r in report["volumes"][0]["rows"])
    assert report["output_keys"][out.name] == writer._file_key(out)
    assert not writer.volume_statuses_meta(PROJECT)["stale"]
    assert UUID(report["release_id"]).version == 4
    _, second = _release(project)
    assert second["release_id"] != report["release_id"]


@pytest.mark.parametrize("cell", [False, True])
@pytest.mark.parametrize("problem", ["wrong_text", "wrong_place", "old_kept"])
def test_comment_does_not_confirm_wrong_replacement(project, cell, problem):
    src, answers = project
    doc = Document(src)
    plan, ix = writer.plan_corrections(doc, answers)
    assert [r["mode"] for r in plan] == ["replace", "replace"]
    writer._apply_plan(doc, plan, ix)
    out = src.parent / "проверка.docx"
    doc.save(out)
    doc = Document(out)
    target = doc.tables[0].cell(1, 1).paragraphs[0] if cell else doc.paragraphs[3]
    other = doc.tables[0].cell(1, 0).paragraphs[0] if cell else doc.paragraphs[-1]
    old, new = (C_OLD, C_NEW) if cell else (P_OLD, P_NEW)
    if problem == "wrong_text":
        next(run for run in target.runs if new in run.text).text = old
        other.text = new
    elif problem == "wrong_place":
        # Даже точный текст с настоящим примечанием Word в другом месте не засчитываем.
        other._p.getparent().replace(other._p, deepcopy(target._p))
        target.text = "Другая запись"
    else:
        if cell:
            doc.tables[0].cell(1, 1).add_paragraph(old)
        else:
            doc.paragraphs[4].insert_paragraph_before(old)
    doc.save(out)
    rows = writer.verify_corrected(out, plan)
    assert rows[int(cell)]["status"].startswith("✗")
    assert rows[int(cell)]["verified"] is False
    assert rows[int(not cell)]["verified"] is True


@pytest.mark.parametrize("problem", ["deleted", "substituted", "lost_key", "legacy"])
def test_invalid_or_untracked_output_does_not_confirm(project, problem):
    out, rep = _release(project)
    if problem == "deleted":
        out.unlink()
    elif problem == "substituted":
        stamp = out.stat()
        out.write_bytes(project[0].read_bytes())
        os.utime(out, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    else:
        if problem == "lost_key":
            rep["output_keys"].pop(out.name)
        else:
            rep.pop("output_keys")
            rep.pop("release_id", None)
            for r in rep["volumes"][0]["rows"]:
                r.pop("verified", None)
        (out.parent / (writer._REPORT_NAME + ".json")).write_text(json.dumps(rep), encoding="utf-8")
    meta = writer.volume_statuses_meta(PROJECT)
    assert meta["stale"] and meta["report"]["volumes"]
    assert meta["report"]["volumes"][0]["rows"][1]["verified"] is False
    assert writer.last_report(PROJECT)["volumes"][0]["rows"][1]["status"].startswith("✓")
    status = writer.volume_statuses(PROJECT, meta=meta)["2"]["6.1"]
    assert status["stale"] and not status["status"].startswith("✓") and status["verified"] is False
    assert answers_table._delivery_rows(PROJECT)[0][1].get("_corr_unapplied")


def _edited_release(project):
    out, rep = _release(project)
    review = Path(rep["report_docx"])
    assert writer._file_key(review) == rep["report_docx_key"]
    for path in (out, review):
        doc = Document(path)
        doc.add_paragraph("Ручная пометка проверяющего")
        doc.save(path)
    return out, review


def test_archive_keeps_edits_both_in_volume_and_review(project):
    paths = _edited_release(project)
    saved = {p.name: p.read_bytes() for p in paths}
    _, rep = _release(project)
    archive = Path(rep["archive"])
    for p in paths:
        assert (archive / p.name).read_bytes() == saved[p.name]
        assert p.read_bytes() != saved[p.name]
    assert writer._file_key(paths[1]) == rep["report_docx_key"]


def test_legacy_with_hashes_readable_but_exact_placement_not_verified(project):
    out, rep = _release(project)
    rep.pop("release_id")
    for row in rep["volumes"][0]["rows"]:
        row.pop("verified")
    (out.parent / (writer._REPORT_NAME + ".json")).write_text(json.dumps(rep), encoding="utf-8")
    status = writer.volume_statuses(PROJECT)["2"]["6.1"]
    assert not status.get("stale") and status["verified"] is False
    assert "не подтверждено" in status["status"]
    assert writer.last_report(PROJECT) == rep
    from pmoos.output.manual_review import report_view
    view = report_view(PROJECT)
    assert not view["stale"] and all(row["requires_review"] for row in view["volumes"][0]["rows"])


def test_generated_table_cells_must_match_by_position(tmp_path):
    doc = Document()
    doc.add_paragraph("5.3. Обращение с отходами")
    doc.add_paragraph("Данные приведены в таблице.")
    entry = dict(number="7", mode="insert", idx=0, is_table=True,
                 shall="Показатели\n| Раздел | Значение |\n|---|---|\n| Первый | 1,25 |\n| Второй | 1,52 |")
    writer._apply_plan(doc, [entry], writer._Index(doc))
    out = tmp_path / "результат.docx"
    doc.save(out)
    assert writer.verify_corrected(out, [entry])[0]["verified"] is True
    reopened = Document(out)
    table = reopened.tables[0]
    table.cell(1, 1).text, table.cell(2, 1).text = table.cell(2, 1).text, table.cell(1, 1).text
    reopened.save(out)
    assert writer.verify_corrected(out, [entry])[0]["verified"] is False


def test_current_text_in_exact_place_is_not_reported_as_replacement(project):
    source, answers = project
    before = "Высота источника выбросов загрязняющих веществ в атмосферный воздух составляет 5 м."
    current = before.replace("5 м.", "8 м.")
    doc = Document(source)
    doc.paragraphs[3].text = current
    doc.save(source)
    answers[0].update(edit_was=before, edit_shall=current, remark="Уточнить высоту источника выбросов.")
    project_paths(PROJECT)["answers"].write_text(json.dumps({"answers": answers}), encoding="utf-8")
    out, rep = _release(project)
    first, second = rep["volumes"][0]["rows"]
    assert first["mode"] == "skip" and not first.get("verified")
    assert second["verified"] is True and rep["stats"]["replace"] == 1
    assert Document(out).paragraphs[3].text == current


@pytest.mark.parametrize("problem", ["review_docx", "review_json", "substitution"])
def test_publication_failure_restores_whole_release(project, monkeypatch, problem):
    out, review = _edited_release(project)
    saved = {p.name: p.read_bytes() for p in out.parent.iterdir() if p.is_file()}
    real_replace = Path.replace
    real_json = writer._atomic_save

    def replace(src, target):
        if target == review and problem == "review_docx":
            raise PermissionError("locked")
        if target == out and problem == "substitution":
            src.write_bytes(project[0].read_bytes())
        return real_replace(src, target)

    def save(path, write):
        if path.suffix == ".json" and problem == "review_json":
            raise OSError("Переполнение диска")
        return real_json(path, write)

    monkeypatch.setattr(Path, "replace", replace)
    monkeypatch.setattr(writer, "_atomic_save", save)
    if problem == "review_json":
        paths, failed = writer.write_corrected_volumes(PROJECT, [project[0]])
        assert not paths and "Переполнение диска" in failed[-1]
    else:
        with pytest.raises(RuntimeError, match="открыт|изменился"):
            _release(project)
    assert {p.name: p.read_bytes() for p in out.parent.iterdir() if p.is_file()} == saved


def test_invalid_cell_verification_prevents_publication(project, monkeypatch):
    out, _ = _release(project)
    before = {p.name: p.read_bytes() for p in out.parent.iterdir() if p.is_file()}
    verify = writer.verify_corrected

    def corrupt(path, plan, aux):
        doc = Document(path)
        paragraph = doc.tables[0].cell(1, 1).paragraphs[0]
        next(run for run in paragraph.runs if C_NEW in run.text).text = C_OLD
        doc.save(path)
        return verify(path, plan, aux)

    monkeypatch.setattr(writer, "verify_corrected", corrupt)
    with pytest.raises(RuntimeError, match="не подтверждено.*№2"):
        _release(project)
    assert {p.name: p.read_bytes() for p in out.parent.iterdir() if p.is_file()} == before
