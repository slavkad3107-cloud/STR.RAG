"""Связь пункта с редакцией норматива. Искусственные коды, без внешнего реестра."""

from pathlib import Path
import runpy

from docx import Document
import pytest

from pmoos.output import docx_writer as w, normative_links


fixtures = runpy.run_path(str(Path(__file__).with_name("test_v059c_apply.py")))
doc, answer, project = (fixtures[name] for name in ("_doc", "_ans", "_project"))
OLD, NEW = fixtures["W"], fixtures["S"]
CODE = "ГОСТ 123456-2024"
POINT = "п. 5.2 " + CODE


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(w, "_PLAN_PROJECT", {"name": ""})


def record(ref=POINT, source="", **kw):
    row = answer("7", OLD, NEW + f" Расчёт выполнен по {ref}.", force_apply={"6.1": True})
    if source:
        row["sources"] = [{"file": "Учебный источник", "snippet": source}]
    row.update(kw)
    return row


def plan(row):
    rows, _ = w.plan_corrections(doc(), [row], "6.1")
    return rows[0]


@pytest.mark.parametrize(
    "ref,source",
    [
        (CODE, ""),
        (CODE, "ГОСТ 123456-2025."),
        (CODE, "ГОСТ Р 123456-2024."),
        (CODE, "ГОСТ 123456-20241."),
        (CODE, "ГОСТ 123456-2024.1"),
        ("СП 123456.2024", CODE),
        ("СанПиН 1.2.9999-33", ""),
        ("ГОСТ 123456 — 2024", ""),
        (POINT, CODE),
        (POINT, "п. 5.20 " + CODE),
        (POINT, "п. 5.1 " + CODE),
        (POINT, CODE + ", п. 5.1"),
        (POINT, "п. 5.2 ГОСТ 123456-2025. Упомянут " + CODE),
        ("п 5.2 " + CODE, "п. 5.1 " + CODE),
        (CODE + ", п. 5.2", "п. 5.1 " + CODE),
        ("п. 5.2 СП 51.13330.2011", "СП 51.13330.2011"),
        (CODE, CODE + " отменён, не применяется."),
        (CODE, CODE + " (отменён)."),
        (CODE, CODE + " — утратил силу."),
        (CODE, "Не применять " + CODE + "."),
        (CODE, "Исключить недействующий " + CODE + "."),
        (CODE, "Исправить неверную ссылку на " + CODE),
        (CODE, "Подтвердить актуальность " + CODE),
        (CODE, "Упомянут " + CODE + ". Позднее " + CODE + " отменён."),
    ],
)
def test_unconfirmed_code_is_not_written(ref, source):
    row = record(ref, source)
    assert w._novel_entities(row["edit_shall"], source) == [ref]
    (item,) = w.requisite_checks(row)
    assert item["ent"] == ref and item["state"] == "ai" and item["kind"] == "norm"
    assert w.force_shall_blocked(row)["6.1"] == [ref]
    for rechecked in (True, False):
        if not rechecked:
            row.pop("unsupported_entities_shall")
        entry = plan(row)
        assert entry["mode"] == "manual" and entry["force_failed"] and not entry.get("forced")
        assert ref in entry["hint"] and "реквизит верен" in entry["hint"]


@pytest.mark.parametrize(
    "request_text",
    [
        "Исключить ссылку на ",
        "Исправить неверную ссылку на ",
        "Подтвердить актуальность ",
        "Указан ",
    ],
)
def test_request_alone_is_not_source(request_text):
    row = record(CODE, remark=request_text + CODE)
    for existing in (True, False):
        if not existing:
            row.pop("unsupported_entities_shall")
        assert w.requisite_checks(row)[0]["ent"] == CODE
        assert w.force_shall_blocked(row)["6.1"] == [CODE]
        assert plan(row)["force_failed"]


@pytest.mark.parametrize(
    "ref,source",
    [
        (CODE, CODE),
        (CODE, "В таблице указан ГОСТ 123456‑2024."),
        (POINT, POINT),
        (POINT, CODE + ", п. 5.2"),
        (POINT, "пункт 5.2 " + CODE),
        (POINT, "п 5.2 " + CODE),
        (CODE + ", п. 5.2", POINT),
        ("СП 51.13330.2011", ""),
    ],
)
def test_confirmed_reference_works_without_manual_override(ref, source):
    row = record(ref, source, force_apply={})
    assert not w._novel_entities(row["edit_shall"], source)
    assert not w.requisite_checks(row)
    entry = plan(row)
    assert entry["mode"] == "replace" and not entry.get("forced")


def test_same_document_code_is_not_confirmation_of_new_point():
    row = record()
    old = row["edit_shall"].replace("5.2", "5.1")
    row["confirmed_requisites"] = w.req_keys(old, "п. 5.1 " + CODE)
    assert row["confirmed_requisites"] and plan(row)["force_failed"]
    assert not w.req_keys(row["edit_shall"], "п. 5.1 " + CODE)
    row["confirmed_requisites"] = w.req_keys(row["edit_shall"], POINT)
    assert plan(row)["forced"] and not w.force_shall_blocked(row)["6.1"]
    for change in (
        POINT.replace("5.2", "5.3"),
        POINT.replace("2024", "2025"),
        POINT.replace("ГОСТ", "ГОСТ Р"),
    ):
        newer = dict(row, edit_shall=row["edit_shall"].replace(POINT, change))
        assert plan(newer)["force_failed"]


@pytest.mark.parametrize(
    "proposal",
    [
        "См. " + POINT,
        "По " + CODE + ", п. 5.2",
        "Применить ГОСТ 123456‑2024.",
    ],
)
def test_adjacent_expert_edits_do_not_confirm_ai_link(proposal):
    row = record(expert_fields=["edit_shall"], ai_shall={"edit_shall": proposal})
    assert plan(row)["force_failed"] and w.requisite_checks(row)[0]["state"] == "ai"
    row["ai_shall"] = {"edit_shall": NEW}
    assert w.requisite_checks(row)[0]["state"] == "expert"
    assert plan(row)["forced"] and not plan(row).get("force_failed")


def test_preview_matches_saved_volume_and_report(tmp_path, monkeypatch):
    row = record()
    for approved in (False, True):
        if approved:
            row["confirmed_requisites"] = w.req_keys(row["edit_shall"], POINT)
        _, sources = project(tmp_path, monkeypatch, [row])
        source = Path(sources[0])
        before = source.read_bytes()
        preview = w.preview_corrections("Т", [source])["volumes"][0]["changes"][0]
        files, errors = w.write_corrected_volumes("Т", [source])
        assert not errors and before == source.read_bytes()
        (copy,) = [f for f in files if f.name.endswith("_КОРР.docx")]
        body = Document(copy).paragraphs[4].text
        record_in_report = w.last_report("Т")["volumes"][0]["rows"][0]
        assert preview["forced"] == record_in_report["forced"] == approved
        assert body == (row["edit_shall"] if approved else OLD)
        if approved:
            assert preview["replacements"][0]["after"] == body
            assert POINT in record_in_report["note"]
        else:
            assert not preview["replacements"] and POINT in preview["hint"]
            assert "реквизит верен" in preview["hint"]


def test_project_evidence_is_cached_for_multiple_cards(monkeypatch):
    from pmoos.pipeline import volumes

    corpus = ("Общие положения. " * 12000) + "Ссылка на " + POINT + "."
    monkeypatch.setattr(volumes, "project_text_tokens", lambda name: "слова")
    monkeypatch.setattr(w, "_raw_of_tokens", lambda tokens: corpus)
    normative_links._project_evidence.cache_clear()
    for _ in range(10):
        assert not w.requisite_checks(record(), project="Учебный")
    info = normative_links._project_evidence.cache_info()
    assert info.misses == 1 and info.hits == 9


@pytest.mark.parametrize(
    "ref",
    [
        "ст. 91 ВК РФ",
        "ст. 8 ВК РФ",
        "Федеральный закон № 9811-ФЗ",
        "Федеральный закон № 9811‑ФЗ",
        "приказ № 578932 от 01.02.2025",
    ],
)
def test_cached_empty_check_does_not_authorize_an_article_or_act(ref):
    row = record(ref)
    for cached in (True, False):
        if not cached:
            row.pop("unsupported_entities_shall")
        (entry,) = w.requisite_checks(row)
        assert entry["kind"] == "norm" and entry["state"] == "ai"
        assert entry["ent"] in w.force_shall_blocked(row)["6.1"]
        assert plan(row)["force_failed"]
        keys = w.req_keys(row["edit_shall"], entry["ent"])
        checked = dict(row, confirmed_requisites=keys)
        assert plan(checked)["forced"]
        if "ВК РФ" in ref:
            checked["edit_shall"] = checked["edit_shall"].replace("ВК РФ", "ЛК РФ")
            assert plan(checked)["force_failed"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("ст. 91 ВК РФ", "ст. 91 ЛК РФ"),
        ("статья 91 Водного кодекса РФ", "статья 91 Лесного кодекса РФ"),
        ("ст. 91.2 ВК РФ", "ст. 91.2 ЛК РФ"),
    ],
)
def test_article_with_different_code_needs_its_own_confirmation(old, new):
    row = record(new, edit_was=OLD + " Применена " + old)
    (entry,) = w.requisite_checks(row)
    assert entry["ent"] == new and entry["state"] == "ai"
    assert new in w.force_shall_blocked(row)["6.1"]
    row["confirmed_requisites"] = w.req_keys(old, old)
    assert w.requisite_checks(row)[0]["state"] == "ai"
    row["confirmed_requisites"] = w.req_keys(new, new)
    assert w.requisite_checks(row)[0]["state"] == "confirmed"


def test_identical_article_numbers_in_different_codes_are_separate():
    first, second = "ст. 91 ВК РФ", "ст. 91 ЛК РФ"
    row = record(first + " и " + second)
    text = row["edit_shall"]
    assert not w.req_keys(text, "ст. 91")
    row["confirmed_requisites"] = w.req_keys(text, first)
    states = {c["ent"]: c["state"] for c in w.requisite_checks(row)}
    assert states == {first: "confirmed", second: "ai"}
    assert plan(row)["force_failed"]
    row["confirmed_requisites"].extend(w.req_keys(text, second))
    assert plan(row)["forced"]


def test_order_quoted_in_remarks_still_needs_evidence():
    ref = "приказ № 1027"
    row = record(ref, remark="классы опасности по ФККО, " + ref)
    row.pop("unsupported_entities_shall", None)
    row.pop("force_apply", None)
    assert w.requisite_checks(row)[0]["state"] == "ai"
    assert plan(row)["mode"] == "manual"
    row["sources"] = [{"file": "Учебный том", "snippet": "Основание по ФККО — приказ № 1027."}]
    assert not w.requisite_checks(row)
    assert plan(row)["mode"] == "replace"
