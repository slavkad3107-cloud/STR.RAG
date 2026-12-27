"""v0.86. Один адресат правки допускает ровно один подходящий исходный том."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from docx import Document

from pmoos.output import docx_writer as writer
from pmoos.paths import project_paths


WAS = "Контроль за состоянием атмосферного воздуха, подземных и поверхностных вод нецелесообразен."
FIRST = WAS[:-1] + ", с учётом требований законодательства."
SECOND = WAS[:-1] + ", с учётом условий эксплуатации."
COMMON = WAS[:-1] + " только по общему описанию."
BOOKS = ("Том 6.1.docx", "Том 6.2.docx", "Том 6.3.docx")
UNKNOWN = "Без номера.docx"


def _answer(**fields):
    a = dict(number="4", status="accepted", remark="Уточнить формулировку.", answer="Формулировка уточнена.",
             edit_was=WAS, edit_shall=FIRST, was_verified=True, confidence="high", sources=[])
    a.update(fields)
    return a


def _text(path):
    return "\n".join(p.text for p in Document(path).paragraphs)


def _check(answer, names, *, confirm=False):
    """Файлы открываем повторно с диска. Данные и исходные тома должны сохраниться побайтно."""
    project = "Проверка 086"
    p = project_paths(project)
    sources = []
    for name in names:
        path = p["root"] / "corr_sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = Document()
        doc.add_paragraph("1. Общие положения")
        for _ in range(3):
            doc.add_paragraph("Текст раздела с описанием проектных решений и мероприятий, достаточно длинный для тела тома.")
        doc.add_paragraph(WAS)
        doc.save(path)
        sources.append(path)
    if confirm:
        from pmoos.output.placement_source import binding, edition
        place = answer["placements"]["6.1"]
        place["edition"] = binding(edition(sources[0]), "6.1", place)
    p["answers"].write_text(json.dumps({"answers": [answer]}, ensure_ascii=False), encoding="utf-8")
    if choice := answer.get("destination_choice"):
        files = {name: dict(section=choice["section"], status="done", chunks=2, raw_sha=sha)
                 for name, sha in choice["files"].values()}
        (p["root"] / "index_state.json").write_text(json.dumps(dict(status="done", files=files)), encoding="utf-8")
        groups = {name: dict(versions=[dict(file=name, is_current=True)]) for name in files}
        (p["root"] / "versions.json").write_text(json.dumps(dict(groups=groups)), encoding="utf-8")
    original = {f: f.read_bytes() for f in [*sources, p["answers"]]}
    preview = writer.preview_corrections(project, sources)
    outs, failed = writer.write_corrected_volumes(project, sources)
    assert all(f.read_bytes() == data for f, data in original.items())
    report = writer.last_report(project)
    assert report["missing_volumes"] == preview["missing_volumes"]
    assert failed == [item["text"] for item in preview["missing_volumes"]]
    report_body = _text(report["report_docx"])
    assert all(line in preview["warnings"] and line in report_body for line in failed)
    assert {out.name for out in outs} == {f.stem + "_КОРР.docx" for f in sources}
    texts = {name: _text(p["out"] / (Path(name).stem + "_КОРР.docx")) for name in names}
    assert [v["volume"] for v in preview["volumes"]] == list(names)
    assert [v["volume"] for v in report["volumes"]] == list(names)
    for planned, written in zip(preview["volumes"], report["volumes"]):
        assert [(r["number"], r["mode"]) for r in planned["changes"]] == [
            (r["number"], r["mode"]) for r in written["rows"]]
    return preview, report, texts


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("names,reason", [
    ([UNKNOWN], "unrecognized"),
    ([BOOKS[0], UNKNOWN], "unrecognized"),
    (["Тома 6.3 и 6.1.docx"], "unrecognized"),
    (["ООС ред. 6.3.docx"], "unrecognized"),
    ([BOOKS[0]], None),
    ([BOOKS[2], "Вторая редакция том 6.3.docx"], "duplicate"),
])
def test_no_fallback_to_foreign_or_duplicate(legacy, names, reason):
    a = _answer(edit_location="Том 6.3", placements={"6.1": {"was": WAS}}, force_apply={"6.1": True},
                volume_edits={"6.1": {"edit_shall": SECOND}}, review_volumes=["6.1", "6.3"])
    if legacy:
        a.update(remark="Том 6.3. Уточнить формулировку.")
    else:
        a.update(target_volumes=["6.3"])
    assert writer._addressed_tokens(a) == ["6.3"]
    plan, _, texts = _check(a, names)
    assert plan["total"] == 0
    missing, = plan["missing_volumes"]
    assert missing["numbers"] == ["4"] and missing["volume"] == "6.3" and missing.get("reason") == reason
    assert "не внесен" in missing["text"]
    assert "не внесена" in writer.unwritten_volumes("Проверка 086")["6.3"]
    assert all(WAS in s and FIRST not in s and SECOND not in s for s in texts.values())


@pytest.mark.parametrize("last", ["Том 6.3.docx", "Раздел ООС_том 6-3.docx", "ООС 6.3.docx"])
def test_stale_details_do_not_add_a_second_volume(last):
    a = _answer(edit_location="Том 6.3", target_volumes=["6.3"], review_volumes=["6.1", "6.3"],
                placements={"6.1": {"was": WAS}}, force_apply={"6.1": True},
                volume_edits={"6.1": {"edit_shall": SECOND}})
    plan, _, texts = _check(a, [BOOKS[0], last])
    assert not plan["missing_volumes"] and plan["stats"]["replace"] == 1
    assert FIRST in texts[last] and WAS not in texts[last]
    assert WAS in texts[BOOKS[0]] and FIRST not in texts[BOOKS[0]] and SECOND not in texts[BOOKS[0]]


def test_a_duplicate_does_not_block_an_independent_target():
    a = _answer(edit_location="Тома 6.1, 6.3", target_volumes=["6.1", "6.3"])
    plan, _, texts = _check(a, [BOOKS[0], BOOKS[2], "Другой том 6.3.docx"])
    assert plan["stats"]["replace"] == 1 and FIRST in texts[BOOKS[0]]
    assert all(WAS in text and FIRST not in text for name, text in texts.items() if name != BOOKS[0])
    missing, = plan["missing_volumes"]
    assert missing["volume"] == "6.3" and missing["reason"] == "duplicate"


@pytest.mark.parametrize("names", [[UNKNOWN], [BOOKS[0]], ["Том 5.1.3.docx", BOOKS[0]]])
def test_adjacent_section_needs_user_choice(names):
    a = _answer(oos_volume="Раздел ПД №6_ООС_том 6.1.pdf", edit_location="Том 5.1.3, п. 24",
                remark="Проверить согласование с документами ПОС.", force_apply={"5.1.3": True, "6.1": True})
    plan, _, texts = _check(a, names)
    assert plan["total"] == 0 and not writer._addressed_tokens(a)
    missing, = plan["missing_volumes"]
    assert missing["reason"] == "adjacent" and missing["numbers"] == ["4"]
    assert "«Ответы» → «Выбрать тома»" in missing["text"]
    assert all(WAS in s and FIRST not in s for s in texts.values())


def _chosen():
    targets = ["6.1", "6.2"]
    review = [*targets, "6.3"]
    choice = dict(targets=targets, section="OOS", note="Титулы трёх книг сверены.",
                  files={t: [f"Том {t}.pdf", "a" * 64] for t in review})
    return _answer(destination_choice=choice, target_volumes=targets, review_volumes=review,
                   edit_shall=COMMON, correction=COMMON, edit_location="Тома 6.1, 6.2",
                   volume_edits={"6.1": dict(edit_shall=FIRST, edit_was=WAS, edit_location="Том 6.1"),
                                 "6.2": dict(edit_shall=SECOND, edit_was=WAS, edit_location="Том 6.2")})


@pytest.mark.parametrize("missing", [None, "", "см. поле edit_shall", "см. общее"])
def test_explicit_choice_never_reuses_common_text(missing):
    a = _chosen()
    a["force_apply"] = {"6.2": True}
    if missing is None:
        del a["volume_edits"]["6.2"]
    else:
        a["volume_edits"]["6.2"]["edit_shall"] = missing
    plan, report, texts = _check(a, BOOKS)
    assert not plan["missing_volumes"] and plan["stats"]["manual"] == 2
    assert not plan["volumes"][2]["changes"]
    row, = report["volumes"][1]["rows"]
    assert row["mode"] == "manual" and not row["forced"] and not row["shall"]
    assert "отдельный текст «Стало» для тома 6.2" in row["note"]
    assert all(WAS in s and COMMON not in s and FIRST not in s and SECOND not in s for s in texts.values())
    assert COMMON not in _text(Path(report["report_docx"]).parent / "Том 6.2_РУЧНЫЕ_ПРАВКИ.docx")


def test_explicit_choice_writes_only_individual_changes():
    plan, _, texts = _check(_chosen(), BOOKS)
    assert not plan["missing_volumes"] and plan["stats"]["replace"] == 2
    assert not plan["volumes"][2]["changes"]
    assert FIRST in texts[BOOKS[0]] and SECOND not in texts[BOOKS[0]]
    assert SECOND in texts[BOOKS[1]] and FIRST not in texts[BOOKS[1]]
    assert WAS in texts[BOOKS[2]] and FIRST not in texts[BOOKS[2]] and SECOND not in texts[BOOKS[2]]
    assert all(COMMON not in s for s in texts.values())


def test_old_unspecified_single_volume_is_still_supported():
    plan, _, texts = _check(_answer(), [UNKNOWN])
    assert not plan["missing_volumes"] and plan["stats"]["replace"] == 1
    assert FIRST in texts[UNKNOWN] and WAS not in texts[UNKNOWN]


def test_same_output_name_is_refused_before_any_file_is_replaced():
    project = "Совпадение имён"
    p = project_paths(project)
    a = _answer(target_volumes=["6.3"], edit_location="Том 6.3")
    p["answers"].write_text(json.dumps({"answers": [a]}), encoding="utf-8")
    names = [p["root"] / "один" / "Том 6.3.docx", p["root"] / "два" / "ТОМ 6.3.docx"]
    for path in names:
        path.parent.mkdir(parents=True, exist_ok=True)
        doc = Document()
        doc.add_paragraph(WAS)
        doc.save(path)
    old = p["out"] / "Том 6.3_КОРР.docx"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(names[0].read_bytes())
    for operation in (writer.preview_corrections, writer.write_corrected_volumes):
        with pytest.raises(ValueError, match="несколько файлов с одним именем"):
            operation(project, names)
        assert old.read_bytes() == names[0].read_bytes()


def test_empty_source_set_still_lists_each_needed_volume():
    a = _answer(target_volumes=["6.1", "6.3"])
    assert [(m["volume"], m["numbers"]) for m in writer.unloaded_volumes([a], [])] == [
        ("6.1", ["4"]), ("6.3", ["4"])]


@pytest.mark.parametrize("section,name,foreign", [
    ("OOS", "ИЭИ том 6.1.docx", True),
    ("OOS", "ПОС том 6.1.docx", True),
    ("OOS", "Раздел ПД №6_ОOС_ТКР_том 6.1.docx", True),
    ("OOS", "IEI_Том 6.1.docx", True),
    ("OOS", "ПОС1_ООС_том 6.1.docx", True),
    ("IEI", "Раздел ПД №6_ООС_том 6.1.docx", True),
    ("IEI", "ИЭИ том 6.1.docx", False),
    ("OOS", "Раздел ПД №6_ПМООС_том 6.1.docx", False),
    ("OOS", "Том 6.1.docx", False),
])
def test_selected_section_is_checked_even_when_volume_number_matches(section, name, foreign):
    choice = dict(targets=["6.1"], section=section, note="Титул сверен.",
                  files={"6.1": ["Том 6.1.pdf", "a" * 64]})
    a = _answer(destination_choice=choice, target_volumes=["6.1"], review_volumes=["6.1"],
                edit_location="Том 6.1, п. 1", force_apply={"6.1": True}, placements={"6.1": {"was": WAS}})
    assert writer._match_volume(a, Path(name)) is not foreign
    plan, _, texts = _check(a, [name], confirm=True)
    if foreign:
        assert plan["total"] == 0 and WAS in texts[name] and FIRST not in texts[name]
        missing, = plan["missing_volumes"]
        assert missing["volume"] == "6.1" and missing["numbers"] == ["4"]
        assert missing["reason"] == "foreign_section" and name in missing["text"] and "Сверьте титул" in missing["text"]
    else:
        assert not plan["missing_volumes"] and plan["stats"]["replace"] == 1
        assert FIRST in texts[name] and WAS not in texts[name]
