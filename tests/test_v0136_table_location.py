"""Место цитаты проверяется отдельно от номера таблицы в том же пункте."""
from copy import deepcopy

from docx import Document
import pytest

from pmoos.output import docx_writer as dw
from pmoos.pipeline import volumes as v, table_location as tl

FIRST = "Количество твёрдых остатков после обработки воды на установке определяется по формуле."
LOC = "Том 8.3, п. 4.1, таблица 4.7 (стр. 38)"
BOOK = "Книга 8.3.pdf"
PRJ = "Место в рабочей копии"


@pytest.fixture
def sample(monkeypatch):
    ix = {"8.3": dict(ok=True, tables={"4.7": [42]}, items={"4.1": (35, 44)}, table_nums={"4.7"},
                      item_nums={"4.1"}, app_nums=set(), apps={})}
    monkeypatch.setattr(v, "volume_address_index", lambda project: ix)
    monkeypatch.setattr(v, "oos_volumes", lambda *args: {"8.3": BOOK})
    monkeypatch.setattr(v, "_was_start_pages", lambda project, was, file: [38] if was == FIRST and file == BOOK else [])
    monkeypatch.setattr(dw, "_PLAN_PROJECT", {"name": PRJ})
    return dict(number="16", remark="Уточнить данные по установке. Том 8.3, п. 4.1.", target_volumes=["8.3"],
                edit_location=LOC, edit_was=FIRST, was_verified=True, status="edited", answer="Сверено.",
                edit_shall=FIRST.replace("определяется по формуле", "определяется по следующей расчётной формуле"),
                sources=[], attachments=[])


def test_location_and_quote_independent(sample):
    original = deepcopy(sample)
    problem = tl.reason(PRJ, sample)
    assert all(phrase in problem for phrase in ("8.3", "4.1", "4.7", "стр. 38", "стр. 42", "Было"))
    assert problem in v.location_struct_check(PRJ, sample)["8.3"]
    assert tl.describe(LOC, problem).endswith(LOC)
    assert tl.describe(tl.describe(LOC, problem), problem).count(problem) == 1
    assert tl.reason(PRJ, sample, "8.2") == ""
    assert tl.reason(PRJ, sample, "*") == problem
    assert sample == original


@pytest.mark.parametrize("changes", [
    {"edit_location": "Том 8.3, п. 4.1"}, {"edit_location": "Проверить таблицу 4.7"},
    {"edit_location": "Том 8.3, п. 4.1, таблицы 4.7 и 4.8"},
    {"edit_location": "Том 8.3, п. 4.1, п. 4.2, таблица 4.7"},
    {"edit_location": "Том 8.3, п. 4.1, табл. 4.7, приложение 3.1"},
    {"edit_location": "Том 8.4, п. 4.1, таблица 4.7 (стр. 38)"},
    {"edit_was": "Вторая редакция"}, {"edit_was": ""},
    {"edit_location": "Том 8.3, п. 4.1, до таблицы 4.7"},
    {"edit_location": "Том 8.3, п. 4.1. Для сравнения также см. таблицу 4.7"},
    {"edit_location": "Том 8.3, п. 4.1. Для сравнения см. также таблицу 4.7"},
    {"remark": "Сверить таблицу 4.7. Том 8.3, п. 4.1."},
    {"remark": "Том 8.3, п. 4.1, таблицы 4.7 и 4.8."},
])
def test_do_not_extend_to_other_cases(sample, changes):
    assert not tl.detect(PRJ, dict(sample, **changes))


@pytest.mark.parametrize("pages", [[], [37], [38], [39], [34], [45], [38, 42], [42, 43]])
def test_neighbour_continuation_repeat_or_other_section(sample, pages):
    v.volume_address_index(PRJ)["8.3"]["tables"]["4.7"] = pages
    assert not tl.reason(PRJ, sample)


@pytest.mark.parametrize("pages", [[], None, [38, 40], [45], [33], [42]])
def test_not_a_unique_start_in_this_section(monkeypatch, sample, pages):
    monkeypatch.setattr(v, "_was_start_pages", lambda *args: pages)
    sample["edit_was_src"] = {"file": BOOK, "loc": "стр. 38", "page_ok": True}
    assert not tl.detect(PRJ, sample)


def test_dont_invent_pages(monkeypatch, sample):
    assert not tl.detect(None, sample)
    assert not tl.detect(PRJ, sample, {})
    v.volume_address_index(PRJ)["8.3"]["ok"] = False
    assert not tl.detect(PRJ, sample)
    monkeypatch.setattr(v, "oos_volumes", lambda *args: {"8.3": "Книга 8.3.docx"})
    assert not tl.detect(PRJ, sample)


@pytest.mark.parametrize("field", ["edit_location", "volume_edits.8.3.edit_location"])
def test_location_by_volume_and_expert_can_correct(sample, field):
    if field.startswith("volume"):
        sample.update(volume_edits={"8.3": dict(edit_location=LOC, edit_was=FIRST, edit_shall=sample["edit_shall"])},
                      edit_location="")
    sample["expert_fields"] = [field]
    with pytest.raises(ValueError, match="стр. 42"):
        tl.require(PRJ, sample, ["8.3"])
    tl.require(PRJ, sample, ["8.1"])
    edited = sample["volume_edits"]["8.3"] if "volume_edits" in sample else sample
    edited["edit_location"] = "Том 8.3, п. 4.1, текст перед формулой"
    tl.require(PRJ, sample, ["*"])
    assert not v.location_struct_check(PRJ, sample)


@pytest.mark.parametrize("mark", [{}, {"*": True}, {"8.3": True}])
@pytest.mark.parametrize("placed", [False, True])
def test_old_check_cannot_force_mismatched_target(sample, mark, placed):
    doc = Document()
    for part in ("4.1. Образование отходов", "Исходные показатели технологической схемы.", FIRST,
                 "М = 0,003 × 100 = 0,3 т.", "Таблица 4.7 — другой материал", "Итоги расчётов."):
        doc.add_paragraph(part)
    original = [p.text for p in doc.paragraphs]
    sample.update(force_apply=mark, _place_accepted=placed)
    plan = dw.plan_corrections(doc, [sample], "8.3")[0]
    assert len(plan) == 1
    item = plan[0]
    assert item["mode"] == "manual" and not item.get("forced") and not item["place_accepted"]
    assert item["force_failed"] == bool(mark)
    assert "стр. 42" in item["hint"] and "стр. 38" in item["hint"]
    assert item["hint"].count("Сверьте таблицу") == 1
    assert item["location"] == LOC and item["was"] == FIRST
    assert original == [p.text for p in doc.paragraphs]


def test_stored_note_kept_if_index_unavailable(sample, monkeypatch):
    note = tl.reason(PRJ, sample)
    sample["location_struct"] = v.location_struct_check(PRJ, sample)
    monkeypatch.setattr(v, "volume_address_index", lambda _: {})
    assert v.location_struct_check(PRJ, sample) == sample["location_struct"]
    assert tl.reason(PRJ, sample, "8.3") == note
    assert tl.reason(None, sample, "8.3") == note
    with pytest.raises(ValueError, match="Сверьте"):
        tl.require(PRJ, sample, ["*"])


def test_failure_cannot_allow_force(sample, monkeypatch):
    def fail(*args):
        raise OSError("Индекс открылся не полностью")
    monkeypatch.setattr(v, "volume_address_index", fail)
    with pytest.raises(ValueError, match="Повторите"):
        tl.require(PRJ, sample, ["8.3"])


def test_output_copy_only(sample):
    from pmoos.output import gaps, answers_table
    sample["missing_data"] = "Требуется паспорт."
    raw = deepcopy(sample)
    g = gaps.collect_gaps(PRJ, answers=[sample])
    for row in g["rows"] + g["tasks"]:
        assert "стр. 42" in row["location"] and "стр. 38" in row["location"]
    marked = tl.report_copy(PRJ, sample)
    note = tl.reason(PRJ, sample)
    assert note and answers_table._edit_block(marked).count(note) == 1
    assert sample == raw


@pytest.mark.parametrize("changes", [
    {"target_volumes": []}, {"remark": "Том 8.3, п. 4.1. Ещё см. таблицу 2.2."},
    {"volume_edits": {"8.3": {}}}, {"volume_edits": {"8.3": {"edit_location": "п. 4.1"}}},
    {"volume_edits": {"8.3": {"edit_shall": "Текст тома", "edit_was": FIRST}}, "edit_was": "Общий текст"},
    {"volume_edits": {"8.3": {"edit_shall": "см. поле edit_shall"}}},
    {"placements": {"_orig_was": FIRST, "8.3": {"was": "Другое место"}}, "edit_was": "Другое место"},
    {"placements": {"8.3": {"previous_was": FIRST}}, "edit_was": "Другой текст",
     "volume_edits": {"8.3": {"edit_was": "Другой текст", "edit_shall": "Новое значение"}}},
])
def test_actual_volume_fields(sample, changes):
    a = dict(sample, **changes)
    with pytest.raises(ValueError, match="стр. 42"):
        tl.require(PRJ, a, ["8.3"])
    assert "стр. 42" in v.location_struct_check(PRJ, a)["8.3"]


def test_no_duplication_after_recheck(sample):
    from pmoos.output import answers_table
    sample.update(location_struct=v.location_struct_check(PRJ, sample))
    a = tl.report_copy(PRJ, sample)
    assert not tl.other_struct(a)["location_struct"]
    assert answers_table._edit_block(a).count("Сверьте таблицу") == 1
    sample["location_struct"]["8.3"] = sample["location_struct"]["8.3"].replace(
        "Сверьте", "в томе нет приложения 8.5; Сверьте")
    text = answers_table._edit_block(tl.report_copy(PRJ, sample))
    assert text.count("Сверьте таблицу") == text.count("нет приложения 8.5") == 1
    sample["edit_location"] = "Том 8.3, п. 4.1"
    assert not tl.reason(PRJ, sample)


def test_other_volume_has_no_warning(sample):
    from pmoos.output import answers_table
    own = dict(edit_was=FIRST, edit_shall=sample["edit_shall"])
    sample.update(target_volumes=["8.3", "8.4"], volume_edits={
        "8.3": dict(own, edit_location=LOC), "8.4": dict(own, edit_location="Том 8.4, п. 4.1")})
    a = tl.report_copy(PRJ, sample)
    assert tl.report_note(a, ["8.3"]) and not tl.report_note(a, ["8.4"])
    assert answers_table._edit_block(a).count("Сверьте таблицу") == 1


def test_prior_evidence_preserved_but_cannot_complete(sample):
    from pmoos.output import answers_table as at
    data = {"kind": "manual", "before": FIRST, "after": sample["edit_shall"],
            "place": "абз. 4", "filename": "Правка.docx"}
    decision = dict(complete=True, volumes={"8.3": data})
    def issue(a):
        return at._issue_decision(tl.report_copy(PRJ, a), decision, {}, {}, rows=[], check_materials=False)
    blocked = issue(sample)
    assert not blocked.complete and "стр. 42" in blocked.reason
    assert blocked.parts[0]["confirmed"] and blocked.parts[0]["after"] == sample["edit_shall"]
    assert at._issue_body(tl.report_copy(PRJ, sample), blocked).count("Сверьте таблицу") == 1
    assert issue(dict(sample, edit_location="Том 8.3, п. 4.1")).complete
