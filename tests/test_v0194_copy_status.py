"""Статус фрагмента в Word и границы его подтверждения. Учебные проекты."""

import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import load_workbook
from test_v066_issue_package import Object
from test_v073_delivery import _issued, _pdf

from pmoos.output import answers_table as answers
from pmoos.output import changes_table as changes
from pmoos.output import docx_writer as writer
from pmoos.output import issue_register as register
from pmoos.output import manual_review as review
from pmoos.output import returned_docx as returned
from pmoos.output.working_copy import mark_pdf_copy

NOTICE = "Исходный PDF не исправлен"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))


def strings(path):
    if path.suffix == ".docx":
        doc = Document(path)
        return "\n".join(
            [p.text for p in doc.paragraphs]
            + [c.text for table in doc.tables for row in table.rows for c in row.cells]
        )
    book = load_workbook(path, read_only=True)
    try:
        return "\n".join(str(c) for ws in book for row in ws.values for c in row if c)
    finally:
        book.close()


def status(obj):
    report = writer.volume_statuses(obj.name)
    return report["7"]["6.1"]


def mark(obj, tmp_path):
    _issued(obj, _pdf(tmp_path / "Схема.pdf"))


@pytest.mark.parametrize("kind", ["auto", "manual", "open"])
@pytest.mark.parametrize("flag", ["field", "state", "name", "both", "plain"])
def test_fragments_are_separate_from_completion(kind, flag):
    state = {}
    evidence = dict(
        place="Абзац 8",
        filename="Работы.docx",
        before="Первый",
        after="Второй",
        kind=kind,
        reason="Внесение подтверждено в проверенном томе.",
    )
    if flag in ("field", "both"):
        evidence["from_pdf"] = True
    if flag in ("state", "both"):
        state["from_pdf"] = True
    if flag == "name":
        evidence["filename"] = "01_Том 6.1_КОРР_РАБОЧАЯ_КОПИЯ_ИЗ_PDF.docx"
    a = dict(
        number="1",
        status="accepted",
        remark="Уточнить решение.",
        answer="Изменения внесены.",
        edit_location="Том 6.1",
        target_volumes=["6.1"],
        edit_was="Первый",
        edit_shall="Второй",
        was_verified=True,
    )
    d = dict(complete=True, volumes={"6.1": evidence})
    issue = answers._issue_decision(a, d, {"6.1": state}, {}, rows=[], check_materials=False)
    part = issue.parts[0]
    assert issue.complete == (flag == "plain" and kind != "open")
    assert part["confirmed"] == (kind != "open")
    assert (NOTICE in part["label"]) == (flag != "plain")
    if flag != "plain":
        assert "Том 6.1. Исходный PDF не исправлен." in answers._issue_body(a, issue).splitlines()
    if flag != "plain" and kind != "open":
        assert "только в рабочей копии Word из PDF" in part["label"]
        assert "в проверенном томе" not in part["reason"]
        assert "В файле «Второй»" in answers._issue_body(a, issue)
        evidence["reason"] = "Отдельно сверьте нумерацию листов."
        updated = answers._issue_decision(a, d, {"6.1": state}, {}, rows=[], check_materials=False)
        assert evidence["reason"] in updated.parts[0]["reason"]


@pytest.mark.parametrize("key", ["flag", "dict", "pdf", "suffix", "source", "book"])
def test_old_report_metadata(key):
    v = dict(volume="Том 6.1.docx", output="Итог.docx")
    rep = {}
    if key == "flag":
        v["from_pdf"] = True
    if key == "dict":
        v["pdf"] = dict(output="Копия.pdf")
    if key == "pdf":
        v["volume"] = "Том 6.1.PDF"
    if key == "suffix":
        v["output"] = "Том 6.1_рабочая_копия.docx"
    if key == "source":
        rep["source_keys"] = {"ТОМ 6.1.pdf": "abc"}
    assert returned.pdf_metadata(rep, v) == (key != "book")


@pytest.mark.parametrize("kind", ["flag", "renamed", "only_source", "docx", "both"])
def test_legacy_provenance_after_verification(tmp_path, kind):
    obj = Object()
    volume = obj.rep["volumes"][0]
    if kind == "flag":
        volume["from_pdf"] = True
    if kind in ("renamed", "both"):
        mark(obj, tmp_path)
    if kind in ("only_source", "both"):
        folder = obj.paths["root"] / "corr_sources"
        folder.mkdir(exist_ok=True)
        doc = Document()
        doc.add_paragraph(obj.before)
        mark_pdf_copy(doc, _pdf(tmp_path / "Схема.pdf"))
        doc.save(folder / volume["volume"])
        obj.rep["source_keys"] = writer._source_keys([folder / volume["volume"]])
    obj.save()
    old = obj.report.read_bytes()
    view = review.report_view(obj.name)
    assert view["review_release"] == review.release_key(obj.name, json.loads(old))
    copy = kind != "docx"
    assert bool(view["volumes"][0].get("from_pdf")) == copy
    assert bool(status(obj).get("from_pdf")) == copy
    assert obj.report.read_bytes() == old


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize(
    "mode,label",
    [("manual", "вручную"), ("skip", "пропуск"), ("replace", "✓ заменено"), ("insert", "✓ вставлено")],
)
def test_changes_never_describe_pdf_as_corrected(mode, label, stale):
    state = dict(mode=mode, status=label, stale="перепроверить" if stale else "", verified=not stale)
    value = changes._vol_status(dict(state, from_pdf=True))
    assert NOTICE in value and "в томе: ✓" not in value
    assert (label in value) == (not stale or mode in ("manual", "skip"))
    assert NOTICE not in changes._vol_status(state)


@pytest.mark.parametrize("mode", ["replace", "insert"])
@pytest.mark.parametrize("other", [False, True])
def test_mixed_claim(mode, other):
    state = dict(verified=True, mode=mode, status="✓ заменено" if mode == "replace" else "✓ вставлено")
    required = ["6.1", "6.2"] if other else ["6.1"]
    states = {k: dict(state) for k in required}
    a = dict(target_volumes=required)
    assert not answers._unapplied_reason(a, states, {})
    states["6.1"]["from_pdf"] = True
    assert "PDF" in answers._unapplied_reason(a, states, {})


@pytest.mark.parametrize("kind", ["regular", "marked"])
@pytest.mark.parametrize("action", ["accept", "revoke", "damaged", "unaccepted"])
def test_working_status_rechecks_manual_decision(tmp_path, kind, action):
    obj = Object(answer="Изменения внесены.")
    if kind == "marked":
        mark(obj, tmp_path)
    if action != "unaccepted":
        obj.change()
    if action == "revoke":
        obj.change(revoke=True)
    if action == "damaged":
        path = next((obj.paths["root"] / "manual_returns").rglob("*.docx"))
        path.write_bytes(b"bad")
    before = obj.report.read_bytes()
    row = status(obj)
    assert bool(row.get("returned_place")) == (action == "accept"), row
    value = changes._vol_status(row)
    result = answers._with_corr(obj.a, {"7": {"6.1": row}}, meta={})
    assert (NOTICE in value) == (kind == "marked")
    assert (NOTICE in answers._status_ru(result)) == (kind == "marked")
    assert ("принята в возвращённом Word" in value) == (action == "accept")
    if action == "accept":
        assert "Текст оставлен для ручного размещения" not in result.get("_corr_unapplied", "")
        assert "принята в возвращённом Word" in answers._status_ru(result)
    assert obj.report.read_bytes() == before


@pytest.mark.parametrize("kind", ["regular", "marked", "mixed"])
def test_actual_files(tmp_path, kind):
    obj = Object(names=("6.1", "6.2") if kind == "mixed" else ("6.1",), answer="Изменения внесены.")
    copy = kind != "regular"
    if copy:
        mark(obj, tmp_path)
    for i in range(len(obj.rep["volumes"])):
        obj.change(i)
    current = obj.call()
    card = current["answers"][0]
    assert card["eligible"] != copy
    first = card["parts"][0]
    assert (NOTICE in first["reason"]) == copy
    assert first["kind"] == "manual"
    if kind == "mixed":
        assert not card["parts"][1].get("from_pdf")
        assert NOTICE not in card["parts"][1]["reason"]
    saved = tmp_path / "register.xlsx"
    register.write_register(saved, current)
    book = load_workbook(saved)
    try:
        assert (NOTICE in book["Тома"]["C2"].value) == copy
        assert (NOTICE in book.active["K3"].value) == copy
        assert ("копии Word из PDF" in book.active["E3"].value) == copy
        if kind == "mixed":
            assert book["Тома"]["C3"].value == "Проверено"
            assert NOTICE not in book.active["K4"].value
    finally:
        book.close()
    rep = review.report_view(obj.name)
    result = review.export_review(obj.name, dict(release=rep["review_release"]))
    assert (NOTICE in strings(Path(result["path"]))) == copy
    work = answers.build_deliverables(obj.name, tmp_path / "work")
    for which in ("answers_docx", "answers_xlsx", "changes"):
        body = strings(work[which])
        assert (NOTICE in body) == copy
        assert "принята в возвращённом Word" in body
        assert "Текст оставлен для ручного размещения" not in body
    if not copy:
        current = obj.approve()
        assert current["ready"]
    built = obj.call("build", current)
    folder = Path(obj.call("open", built, id=built["created"])["path"])
    for file in ("КОНТРОЛЬ_КОМПЛЕКТА.xlsx", "ТАБЛИЦА_изменений.xlsx"):
        path = next(folder.rglob(file))
        assert (NOTICE in strings(path)) == copy
        with ZipFile(path) as archive:
            assert archive.testzip() is None


@pytest.mark.parametrize("flag", [0, 1, "False", "True", "", [], {}, None])
def test_unreliable_flag_cannot_prove_pdf_or_word(flag):
    obj = Object()
    obj.rep["volumes"][0]["from_pdf"] = flag
    obj.save()
    expected = obj.report.read_bytes()
    vol = review.report_view(obj.name)["volumes"][0]
    assert "происхождение Word" in vol["origin_warning"]
    assert not vol.get("from_pdf")
    assert not obj.call()["ready"]
    assert obj.report.read_bytes() == expected


@pytest.mark.parametrize("kind", ["auto", "manual"])
@pytest.mark.parametrize("copy", [False, True])
@pytest.mark.parametrize("other", ["open", "missing", "ok"])
def test_claim_preserves_each_volume(kind, copy, other):
    first = dict(from_pdf=copy)
    if kind == "manual":
        first.update(mode="manual", returned_place="Абзац 8")
    else:
        first.update(mode="replace", status="✓ заменено", verified=True)
    states = {"6.1": first}
    if other == "ok":
        states["6.2"] = dict(mode="insert", verified=True, status="✓ вставлено")
    if other == "open":
        states["6.2"] = dict(mode="manual", status="вручную")
    item = dict(number="1", status="accepted", target_volumes=["6.1", "6.2"], answer="Изменения внесены.")
    body = answers._with_corr(item, {"1": states}, meta={})
    scope = body.get("_corr_scope", "")
    warning = body.get("_corr_unapplied", "")
    assert bool(warning) == (copy or other != "ok")
    assert ("6.2" in warning) == (other != "ok")
    assert ("PDF" in warning) == copy
    assert (NOTICE in scope) == copy
    assert ("возвращённом Word" in scope) == (kind == "manual")
    assert "6.2" not in scope and "6.1" not in warning


def test_reapproval_does_not_change_returned_place(tmp_path):
    obj = Object()
    obj.change()
    before = review.report_view(obj.name)
    first = status(obj)
    assert first["returned_place"]
    result = obj.approve()
    assert result["ready"]
    assert status(obj) == first
    obj.change(revoke=True)
    assert not obj.call()["ready"]
    assert "returned_place" not in status(obj)
    assert review.report_view(obj.name)["review_release"] == before["review_release"]


@pytest.mark.parametrize("stale", ["", "перезапишите тома"])
@pytest.mark.parametrize("claim", ["Изменения внесены.", "Требуется сверка."])
def test_origin_warning_once_without_losing_revision_warning(stale, claim):
    warning = "Не удалось проверить происхождение Word."
    state = dict(origin_warning=warning, stale=stale, status="✓ заменено", mode="replace")
    item = dict(number="1", status="accepted", answer=claim)
    body = answers._with_corr(item, {"1": {"6.1": state, "6.2": state}}, meta={})
    text = " ".join((body.get("_corr_scope", ""), body.get("_corr_unapplied", "")))
    assert text.count(warning) == (1 if not stale or claim.startswith("Изменения") else 0)
    from pmoos.output.changes_table import _vol_status

    status_text = _vol_status(state)
    assert warning in status_text and stale in status_text


def test_word_keeps_short_pdf_notice_with_volume_number(tmp_path):
    scope = "Том 6.2 — рабочая копия Word из PDF. " + NOTICE + "."
    answer = ("Подробное разъяснение. " * 120) + NOTICE + "."
    item = dict(number="7", status="accepted", remark="Уточнить.", answer=answer, _corr_scope=scope)
    out = answers._write_answers_docx("Тест", tmp_path / "answer.docx", [item], "")
    cell = Document(out).tables[0].cell(1, 4)
    header = next(p for p in cell.paragraphs if p.text == scope)
    body = next(p for p in cell.paragraphs if len(p.text) > 500)
    assert header.paragraph_format.keep_together
    assert not body.paragraph_format.keep_together
    assert "Подробное разъяснение." in body.text
