"""Проверки изменения состава цитат через те же команды, что и в карточке."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_ledger as ledger, source_review as review
from pmoos.pipeline.source_context import current_issues

helpers = runpy.run_path(str(Path(__file__).with_name("test_v072_selection.py")))
register = runpy.run_path(str(Path(__file__).with_name("test_v070_register.py")))
case, start, card, saved, call, select, denied = (
    helpers[k] for k in ("case", "start", "card", "saved", "call", "select", "denied"))
NOTE = "Исключён нерелевантный фрагмент."
RESTORE = "Сверить по подлиннику повторно."


def seed(case, **kw):
    return start(case, **dict(dict(sources=[case.source, case.other], source_selection_issues=[],
                                   source_issues=[], low_support=False, sources_unverified=False), **kw))


def remove(body, **kw):
    return dict(dict(body, action="exclude", note=NOTE, confirmed=True), **kw)


def undo(case, slot=0):
    current = saved(case)
    old = ledger.read(current).hidden[slot]
    return dict(card(case, slot), action="restore", undo=old["index"], confirmed=True, note=RESTORE)


def test_exclude_and_restore_exact_revision(case):
    body = seed(case, force_apply={"*": True}, confirmed_requisites=["старый номер"],
                placements={"6.1": {"was": "Было"}, "_orig_was": "Вариант"}, edit_was="Было",
                user_answer="По проекту высота источника 12,5 м.", attachments=["Справка"])
    before = saved(case)
    assert all(r["verified"] for r in call(body, action="check_set")["checks"])
    assert before == saved(case)
    request = remove(body)
    call(request)
    row = saved(case)
    assert row["status"] == "draft" and row["flags_stale"] and row["source_issues"]
    assert row["edit_was"] == "Вариант" and row["sources"] == [case.other]
    assert ledger.evidence(row) == [case.other] and row["retrieved_sources"] == before["retrieved_sources"]
    assert all(row[k] == before[k] for k in ("answer", "user_answer", "attachments", "remark"))
    event, = row["source_history"]
    assert event["position"] == 0 and event["previous"] == case.source and event["note"] == NOTE
    assert event["status"] == "accepted" and event["confirmed"]
    for field in ("placements", "force_apply", "confirmed_requisites"):
        assert field not in row and event[field] == before[field]
    denied(case, request)
    denied(case, remove(card(case)))
    back = undo(case)
    call(back)
    final = saved(case)
    assert final["sources"] == before["sources"] and not final["source_issues"]
    assert final["status"] == "draft" and final["flags_stale"] and not ledger.read(final).hidden
    assert final["source_history"][0] == event and final["source_history"][1]["note"] == RESTORE
    assert not any(final.get(k) for k in ("force_apply", "placements", "confirmed_requisites"))
    denied(case, back)
    with pytest.raises(ValueError):
        review.require_current_sources(case.project, [final])
    review.require_current_sources(case.project, [dict(final, flags_stale=False)])


@pytest.mark.parametrize("kw", [
    dict(note=x) for x in (None, {}, "", " ", "\u200b", "…", "а"*2001)
] + [dict(ordinal=x) for x in (-1, 2, "0", True, None, 0.0)]
  + [dict(confirmed=x) for x in (None, 1, False, "true")]
  + [dict(action="unknown"), dict(revision=""), dict(lookup="old"), dict(action="restore", undo=0)])
def test_bad_request_keeps_file(case, kw):
    denied(case, remove(seed(case), **kw))


@pytest.mark.parametrize("status", ["rejected", "unknown", ""])
def test_wrong_state_is_not_a_reopen_command(case, status):
    denied(case, remove(seed(case, status=status)))


def test_cannot_remove_last_or_unselected_search_item(case):
    denied(case, remove(seed(case, sources=[case.source])))
    denied(case, remove(seed(case, sources=[])))


def test_hidden_add_found_and_return_selection_warning(case):
    start(case, sources=[case.other])
    call(select(card(case, 0)))
    first = saved(case)["source_history"][0]
    call(remove(card(case, 1)))
    row = saved(case)
    assert helpers["ISSUE"] in row["source_selection_issues"]
    view = call(card(case), action="inspect_found")
    assert "Вернуть" in view["warning"] and not any(opt["key"] for opt in view["options"])
    denied(case, dict(card(case), action="add_found", choice="old", stamp=view["stamp"], note=NOTE))
    call(undo(case, 1))
    row = saved(case)
    assert row["source_history"][0] == first
    assert not current_issues(row)
    assert review._latest_sources(dict(row, flags_stale=False), "7") == row["sources"]


def test_stable_positions_when_middle_hidden_and_new_reference_added(case):
    temp = dict(case.source, snippet="Температура -5 °C.")
    wrong = dict(case.source, loc="стр. 4")
    seed(case, sources=[case.other, temp, wrong], retrieved_sources=[case.source, temp, case.other])
    call(remove(card(case, 1)))
    a = card(case, 1)
    view = call(a, action="inspect")
    opt, = [v for v in view["options"] if v["key"]]
    call(a, action="apply", stamp=view["stamp"], choice=opt["key"], note="Сверен адрес.")
    assert saved(case)["source_history"][-1]["position"] == 2
    assert len(call(card(case, 1), action="inspect")["history"]) == 1
    call(undo(case, 1))
    assert saved(case)["sources"][2]["loc"] == "стр. 1"
    assert len(call(card(case, 2), action="inspect")["history"]) == 1
    assert len(call(card(case, 1), action="inspect")["history"]) == 2
    call(remove(card(case, 1)))
    call(remove(card(case)))
    assert ledger.read(saved(case)).slots == [2]
    call(undo(case, 1))
    call(undo(case))
    assert ledger.read(saved(case)).slots == [0, 1, 2]
    assert len(saved(case)["sources"]) == 3


def test_new_selection_appended_after_removed_slot(case):
    temp = dict(case.source, snippet="Температура -5 °C.")
    seed(case, sources=[case.other, temp])
    call(remove(card(case)))
    call(select(card(case)))
    a = saved(case)
    assert ledger.read(a).slots == [1, 2]
    assert [v["position"] for v in a["source_history"]] == [0, 2]
    call(undo(case))
    assert ledger.read(saved(case)).slots == [0, 1, 2]
    review.require_current_sources(case.project, [dict(saved(case), flags_stale=False)])


def test_cannot_retarget_to_same_active_reference(case):
    seed(case, sources=[case.source, dict(case.source, loc="стр. 15")])
    body = card(case, 1)
    view = call(body, action="inspect")
    assert any("лишнюю" in o["kind"] for o in view["options"])
    assert not any(o["key"] for o in view["options"])
    denied(case, dict(body, action="apply", choice="?", stamp=view["stamp"], note=NOTE))


def test_new_edition_can_be_selected(case):
    assert not review.already_used(dict(sources=[dict(case.source, raw_sha="a"*64)]),
                                   dict(case.source, raw_sha="b"*64))


def test_all_untouched_sources_also_rechecked_after_exclusion(case):
    seed(case, sources=[dict(case.other, loc="стр. 18"), case.source, case.other])
    call(remove(card(case, 2)))
    checks = call(card(case), action="check_set")["checks"]
    assert [r["verified"] for r in checks] == [False, True]
    with pytest.raises(ValueError, match="подтверждена"):
        review.require_current_sources(case.project, [dict(saved(case), flags_stale=False)])


@pytest.mark.parametrize("key,value", [
    ("position", False), ("position", 8), ("previous", {}), ("action", "unknown"),
    ("confirmed", 1), ("note", ""), ("old_loc", "стр. 17"), ("at", None),
])
def test_damaged_exclusion_invalid_even_after_copy(case, key, value):
    body = seed(case)
    call(remove(body))
    row = deepcopy(saved(case))
    row["source_history"][0][key] = value
    ledger.seal(row)
    with pytest.raises(ValueError, match="История"):
        ledger.read(row)


@pytest.mark.parametrize("change", ["lose_marker", "lose_event", "lose_history", "change_text",
                                   "wrong_undo", "drop_source", "unknown_action", "reorder"])
def test_loss_and_truncation_detected(case, change):
    call(remove(seed(case)))
    call(undo(case))
    row = deepcopy(saved(case))
    if change == "lose_marker":
        del row["source_journal"]
    elif change == "lose_event":
        row["source_history"].pop()
    elif change == "lose_history":
        del row["source_history"]
    elif change == "wrong_undo":
        row["source_history"][-1]["undo"] = 1
        ledger.seal(row)
    elif change == "change_text":
        row["sources"][1]["text"] += " подмена"
    elif change == "drop_source":
        row["sources"].pop()
    elif change == "unknown_action":
        row["source_history"][0]["action"] = "rename"
    elif change == "reorder":
        row["sources"].reverse()
    assert any("История" in reason for reason in current_issues(row))
    with pytest.raises(ValueError, match="История"):
        review.require_current_sources(case.project, [dict(row, flags_stale=False)])


@pytest.mark.parametrize("fault", ["empty", "orphan", "unknown", "lost"])
def test_issue_register_cannot_approve_bad_history(fault):
    row = register["answer"]()
    good = register["result"](register["inputs"]([row], tokens=["6.1"]), approve=True)
    assert good["answers"][0]["eligible"] and good["ready"]
    if fault == "empty":
        row["source_history"] = []
    elif fault == "orphan":
        row["sources"][0]["attribution"] = "specialist"
    elif fault == "lost":
        row["source_journal"] = "old"
    else:
        row["source_history"] = [dict(position=0, action="other", previous={}, replacement=row["sources"][0])]
    bad = register["result"](register["inputs"]([row], tokens=["6.1"]), approve=True)
    assert not bad["answers"][0]["eligible"] and not bad["ready"]
