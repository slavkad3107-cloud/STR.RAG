"""Старые карточки без записанного target_volumes. На диске остаётся авторский текст."""
import copy
import json
from pathlib import Path

import pytest
from docx import Document

from pmoos.output import answer_changes, answers_table, docx_writer as writer
from pmoos.pipeline.legacy_destination import inferred, conflict
from pmoos.pipeline import source_scope


FILES = [Path(f"Раздел ООС том 6.{i}.docx") for i in range(1, 4)]
LOCATION = "Том 6.1, п. 7.3"
OLD = dict(remark="Уточнить программу мониторинга. Том 6.1, п. 7.3. Основание в п. 40.",
           oos_volume="Раздел ООС том 6.2.pdf", edit_location="Том ИЭИ, раздел 10.2",
           edit_shall="Проектом предусмотрено наблюдение за состоянием почв.",
           number="24", status="accepted", edit_was="Предлагается наблюдение за состоянием почв.")


def routes(a, files=FILES):
    return [writer._src_volume_token(f) for i, f in enumerate(files) if writer._volume_answers([a], files, i, f)]


@pytest.mark.parametrize("oos", ["Раздел ООС том 6.2.pdf", "6.2", "", "ООС.pdf", "том 6.2"])
@pytest.mark.parametrize("files", [[FILES[2]], FILES[1:], [FILES[1]], [Path("Неизвестный.docx")],
                                   [FILES[1], Path("неизвестный.docx")]])
def test_missing_does_not_redirect_to_first_available_volume(oos, files):
    a = dict(OLD, oos_volume=oos)
    assert routes(a, files) == []
    assert writer.unloaded_volumes([a], files)[0]["volume"] == "6.1"
    assert routes(a) == ["6.1"]


@pytest.mark.parametrize("remark,expected", [
    ("Том 6.1, п. 7.3. Сверить с томом 6.2.", ["6.1"]),
    ("Изменить том 6.1, раздел 7.", ["6.1"]),
    ("Исправить том 6.1, см. том 6.2.", ["6.1"]),
    ("В томе 6.1 уточнить данные из тома 6.3.", ["6.1"]),
    ("Уточнить. Том 6.1. См.\nТом 6.2.", ["6.1"]),
    ("Том 6.1. По материалам тома 6.2.", ["6.1"]),
    ("Том 6.1, п. 7.3. Том 5.1.1.1, п. 15.", ["6.1"]),
    ("Раздел 6, Том 6.1, Том 6.2, Том 6.3.", ["6.1", "6.2", "6.3"]),
    ("Тома 6.1/6.2.", ["6.1", "6.2"]),
    ("Тома 6.1 и 6.2.", ["6.1", "6.2"]),
    ("Том 6.1, 6.2 и том 6.3.", ["6.1", "6.2", "6.3"]),
    ("Уточнить сведения (том 6.1, п. 7.3).", ["6.1"]),
    ("Уточнить по данным (том 6.1, п. 7.3).", []),
    ("Тома 6.1–6.3.", ["6.1", "6.2", "6.3"]),
    ("Том 6.1, 6.2. См. том 6.3.", ["6.1", "6.2"]),
    ("См. том 6.1, п. 7.3.", []),
    ("Сведения см.\nТом 6.1.", []),
    ("Проверить по данным тома 6.1.", []),
    ("Источник — том 6.3.", []),
    ("Уточнить данные. Том 5.1.1.1, п. 15.", []),
    ("Таблица 6.1 в разделе 7.3. Пункт 40.", []),
])
def test_address_is_distinct_from_a_reference(remark, expected):
    a = dict(OLD, remark=remark)
    assert inferred(a) == expected
    if expected:
        assert routes(a) == expected


@pytest.mark.parametrize("location", ["Том 6.2, п. 7.3", "Том ИЭИ, раздел 10.2", "",
                                      "П. 7.3 тома 10.2. См. том 6.1",
                                      "Том 10.2, п. 7.3. Основание — том 6.1."])
@pytest.mark.parametrize("correction", [False, True])
def test_disagreement_is_visible_and_force_cannot_change_volume(location, correction):
    a = dict(OLD, edit_location=location, force_apply={"6.1": True, "6.2": True})
    if correction:
        a["correction"], a["edit_shall"] = a["edit_shall"], ""
    original = copy.deepcopy(a)
    assert routes(a) == ["6.1"] and writer._addr_core(a, {"6.1", "6.2"}) == ["6.1"]
    assert source_scope.volumes(a) == {"6.1"}
    assert answers_table.oos_volume_label(a) == "том 6.1"
    assert "Где править" in conflict(a)
    assert conflict(a) in answer_changes.issues(a)
    assert conflict(a) in answers_table.review_flags(a)
    doc = Document()
    doc.add_paragraph(a["edit_was"])
    plan, ix = writer.plan_corrections(doc, [a], "6.1")
    assert plan[0]["mode"] == "manual" and "6.1" in plan[0]["hint"]
    assert "Прежняя запись" in plan[0]["location"] or not location
    writer._apply_plan(doc, plan, ix, Document())
    assert doc.paragraphs[0].text == OLD["edit_was"] and a == original


@pytest.mark.parametrize("location", [LOCATION, LOCATION + ". См. том 6.2.", LOCATION + ". Источник — том 5.1.1.1."])
def test_correcting_the_address_removes_warning_but_keeps_service_field(location):
    a = dict(OLD, edit_location=location)
    assert not conflict(a)
    assert a["oos_volume"] == OLD["oos_volume"]
    assert answers_table.volume_parts(a)[0]["volumes"] == ["6.1"]
    assert answers_table.oos_volume_label(a) == "том 6.1"
    assert routes(a) == ["6.1"]


def test_explicit_target_is_not_replaced_by_legacy_rule():
    a = dict(OLD, target_volumes=["6.2", "6.3"])
    assert not inferred(a) and not conflict(a)
    assert routes(a) == ["6.2", "6.3"]
    assert answers_table.oos_volume_label(a) == "тома 6.2, 6.3"
    assert answers_table.oos_volume_label(dict(a, target_volumes=["6.1"])) == "том 6.1"
    assert answers_table.oos_volume_label(dict(a, target_volumes=["6.2"])) == a["oos_volume"]


def test_section_draft_keeps_disputed_text_in_the_card(tmp_path, monkeypatch):
    from pmoos.projects import register_project
    from pmoos.paths import project_paths
    from pmoos.output.section_draft import build_section_draft
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    name = "Проверка размещения"
    register_project(name)
    path = project_paths(name)["answers"]
    path.parent.mkdir(parents=True, exist_ok=True)
    for location, resolved in ((OLD["edit_location"], False), (LOCATION, True)):
        data = json.dumps(dict(answers=[dict(OLD, edit_location=location)]), ensure_ascii=False)
        path.write_text(data, encoding="utf-8")
        result = Document(build_section_draft(name, "OOS"))
        text = "\n".join(p.text for p in result.paragraphs)
        assert ("Уточнить адрес до переноса правки" in text) is not resolved
        assert text.count("№24") == 1 and (OLD["edit_shall"] in text) is resolved
        assert path.read_text("utf-8") == data


@pytest.mark.parametrize("filename", ["ООС (ред. 6.1).docx", "ООС версия 6.1.docx",
                                      "ООС изм. 6.1.docx", "ООС_v6.1.docx"])
def test_revision_is_not_a_volume(filename):
    a = dict(OLD, edit_location=LOCATION)
    assert not writer._src_volume_token(Path(filename))
    assert not routes(a, [Path(filename)])
    assert writer.unloaded_volumes([a], [Path(filename)])[0]["volume"] == "6.1"
    assert routes(a, [Path("Том 6.1 (ред. 6.2).docx")]) == ["6.1"]


def test_the_only_available_volume_cannot_replace_the_actual_address():
    a = dict(OLD, remark="Уточнить сведения, см. том 6.1.", edit_location="Том 6.2, п. 4.")
    assert not inferred(a)
    assert routes(a) == ["6.2"]
    assert not routes(a, [FILES[2]])
    assert source_scope.volumes(a) == {"6.2"}
    assert writer.unloaded_volumes([a], [FILES[2]])[0]["volume"] == "6.2"


def test_archive_message_requires_matching_archive_and_exact_text():
    from pmoos.output.issue_register import _report_messages
    name = "Архив_корректировок_j5e26k0v"
    note = f"Предыдущие файлы сохранены в папке «{name}»."
    other = "Номер тома не определён."
    report = dict(archive=str(Path("out") / name), warnings=[note, other])
    assert _report_messages(report) == ([other], [note])
    assert report["warnings"] == [note, other]
    for bad in ["", name + "b", "Архив_корректировок_00000000"]:
        assert _report_messages(dict(report, archive=bad)) == ([note, other], [])
    fake = note + " Нет тома."
    assert _report_messages(dict(report, warnings=[fake])) == ([fake], [])


@pytest.mark.parametrize("remark", [
    "Исправить в томе 6.1, а не в томе 6.2.",
    "Уточнить в томе 6.1 п. 7.3.",
    "Уточнить сведения в томе 6.1, п. 7.3.",
    "Внести корректировку в том 6.1.",
    "Исправить: том 6.1.",
    "Том 6.1. См. в томе 6.2.",
    "Том 6.1. Том 6.2 не править.",
    "Том 6.1. Том 6.2 — не менять.",
])
def test_directive_overrides_previous_location(remark):
    a = dict(OLD, remark=remark, edit_location="Том 6.2, п. 7.3.")
    assert routes(a) == ["6.1"] and conflict(a)


@pytest.mark.parametrize("service", ["", "ООС.pdf", "том 6.2.pdf"])
def test_legacy_location_may_mention_another_source(service):
    a = dict(OLD, remark="Уточнить условия.", oos_volume=service,
             edit_location="Том 6.2, п. 7.3. Сведения см. том 6.1.")
    assert routes(a) == ["6.2"]
    assert source_scope.volumes(a) == {"6.2"}
    assert not routes(a, [FILES[2]])


def test_unrelated_service_file_does_not_override_explicit_location_family():
    a = dict(OLD, oos_volume="ИЭИ том 10.2.pdf", edit_location="Том 6.2, п. 7.3.")
    assert inferred(a) == ["6.1"] and routes(a) == ["6.1"]
    assert conflict(a) and not routes(a, FILES[1:])
    fixed = dict(a, edit_location=LOCATION)
    assert routes(fixed) == ["6.1"] and not conflict(fixed)


def test_see_also_is_not_a_second_destination():
    a = dict(OLD, edit_location=LOCATION + " (см. также том 6.2).")
    assert routes(a) == ["6.1"] and not conflict(a)


def test_legacy_prohibited_or_unrelated_section_cannot_be_applied():
    a = dict(OLD, remark="Том 6.2 не править.", edit_location="Том 6.2, п. 7.3.")
    assert "запрет" in conflict(a)
    assert conflict(dict(OLD, oos_volume="Том 6.1.pdf"))


def test_individual_replacement_keeps_warning_about_disputed_route():
    a = dict(OLD, edit_location="Том 6.2", volume_edits={"6.1": dict(
        edit_shall=OLD["edit_shall"], edit_was=OLD["edit_was"], edit_location=LOCATION)})
    before = copy.deepcopy(a)
    item, = writer._volume_answers([a], FILES, 0, FILES[0])
    assert conflict(a) and conflict(item) == conflict(a)
    assert a == before
    doc = Document()
    doc.add_paragraph(OLD["edit_was"])
    plan, _ = writer.plan_corrections(doc, [item], "6.1")
    assert plan[0]["mode"] == "manual" and "Где править" in plan[0]["hint"]
