"""Подтверждённое место и индивидуальная правка относятся к своему тому."""
from copy import deepcopy
import hashlib
import json

import pytest

from pmoos.pipeline import block1_answers as answers

OLD = "Общий текст исходной редакции."
TEXT = "Подтверждённый абзац из конкретного тома."
BODY = "Описание внесённых изменений."


@pytest.fixture
def entry(monkeypatch, tmp_path):
    a = dict(number="4", status="accepted", answer=BODY, edit_was=OLD,
             edit_shall=BODY, target_volumes=["6.3"], was_verified=False)
    state = {"answers": [a]}
    writes = []
    log = tmp_path / "decisions.jsonl"
    monkeypatch.setattr(answers, "load_answers", lambda project: state)
    monkeypatch.setattr(answers, "_save", lambda project, data: writes.append(deepcopy(data)))
    monkeypatch.setattr(answers, "project_paths", lambda project: {"decisions": log})
    return a, writes, log


def place(token, mode="replace", text=TEXT, heading="7.1"):
    return answers.accept_placement("Учебный", "4", token, text, mode, heading)


@pytest.mark.parametrize("mode", ["replace", "insert"])
@pytest.mark.parametrize("volume", ["6.1", "6.2", "6.30", "5.1.3", "", "*", "_orig_was"])
def test_other_volume_has_no_effect_even_with_old_edit(entry, volume, mode):
    card, writes, log = entry
    card.update(volume_edits={"6.1": {"edit_shall": BODY}}, review_volumes=["6.1", "6.2", "6.3"],
                placements={"6.3": {"insert_after": "3.1"}}, force_apply={"6.1": True})
    before = deepcopy(card)
    with pytest.raises(ValueError, match="том"):
        place(volume, mode)
    assert not writes and not log.exists() and card == before


@pytest.mark.parametrize("mode", ["replace", "insert"])
def test_legacy_address_from_remark_beats_search_hit(entry, mode):
    card, writes, log = entry
    card.pop("target_volumes")
    card.update(remark="Том 6.3, раздел 7.1. Сверить сведения.",
                oos_volume="Том 6.1.pdf", edit_location="Том 6.3, п. 7.1")
    with pytest.raises(ValueError, match="6.3"):
        place("6.1", mode)
    assert not writes and not log.exists()
    result = place("6.3", mode)
    assert len(writes) == 1 and log.is_file()
    assert result["placements"]["6.3"].get("was", "") == (TEXT if mode == "replace" else "")
    assert result["edit_was"] == (TEXT if mode == "replace" else OLD)


@pytest.mark.parametrize("mode", ["replace", "insert"])
def test_destination_choice_needs_separate_approval(entry, mode):
    card, writes, log = entry
    card.update(status="draft", destination_choice={"reason": "Уточнение адреса"})
    with pytest.raises(ValueError, match="примите ответ"):
        place("6.3", mode)
    assert not writes and not log.exists() and "placements" not in card


@pytest.mark.parametrize("mode, text, heading", [
    ("replace", "Кратко", "7.1"), ("insert", TEXT, " "), ("remove", TEXT, "7.1")
])
def test_bad_request_does_not_create_empty_placement(entry, mode, text, heading):
    card, writes, log = entry
    with pytest.raises(ValueError):
        place("6.3", mode, text, heading)
    assert not writes and not log.exists() and "placements" not in card


def test_replacement_is_local_when_there_are_two_targets(entry):
    card, writes, log = entry
    card.update(target_volumes=["6.2", "6.3"], volume_edits={"6.2": {"edit_was": "Его текст."},
                                                          "6.3": {"edit_was": "Другой текст."}})
    first = deepcopy(card["volume_edits"]["6.2"])
    result = place("6.3")
    assert result["edit_was"] == OLD and not result["was_verified"]
    assert result["placements"]["6.3"]["was"] == TEXT
    assert result["volume_edits"]["6.2"] == first
    assert result["volume_edits"]["6.3"]["edit_was"] == TEXT
    assert result["volume_edits"]["6.3"]["was_verified"]
    assert len(writes) == 1 and "6.3" in log.read_text("utf-8")


@pytest.mark.parametrize("mode", ["replace", "insert"])
def test_no_address_in_old_archive_still_allows_review(entry, mode):
    card, writes, log = entry
    card.pop("target_volumes")
    result = place("6.3", mode)
    assert result["placements"]["6.3"]
    assert writes and log.exists()


@pytest.mark.parametrize("legacy", [False, True])
def test_stale_individual_edit_is_not_an_authorization(entry, legacy):
    card, _, _ = entry
    if legacy:
        card.pop("target_volumes")
        card.update(remark="Том 6.3, раздел 7.1. Сверить сведения.", oos_volume="Том 6.1.pdf")
    card.update(volume_edits={"6.1": {"edit_shall": OLD}})
    warnings = []
    changed, fields = answers._merge_volume_edits(
        card, {"6.1": {"edit_shall": TEXT}, "6.3": {"edit_shall": TEXT}},
        lambda x, y: x == y, warnings)
    assert any("6.1" in w for w in warnings)
    assert card["volume_edits"]["6.1"] == {"edit_shall": OLD}
    assert card["volume_edits"]["6.3"]["edit_shall"] == TEXT
    assert changed == {"6.3": ""} and fields == ["volume_edits.6.3.edit_shall"]


def test_stale_edit_cannot_grant_force(entry):
    card, writes, log = entry
    card.update(volume_edits={"6.1": {"edit_shall": OLD}})
    before = deepcopy(card)
    with pytest.raises(ValueError, match="6.1"):
        answers.edit_answer("Учебный", "4", {"edit_shall": TEXT}, force_changes={"6.1": True})
    assert not writes and not log.exists() and card == before


def test_unaddressed_old_edit_still_editable(entry):
    card, _, _ = entry
    card.pop("target_volumes")
    card.update(volume_edits={"6.1": {"edit_shall": OLD}})
    warnings = []
    changed, _ = answers._merge_volume_edits(
        card, {"6.1": {"edit_shall": TEXT}}, lambda x, y: x == y, warnings)
    assert not warnings and changed == {"6.1": OLD}


@pytest.mark.parametrize("volume", ["5.1.3", "6.1", "6.3", ""])
@pytest.mark.parametrize("mode", ["insert", "replace"])
def test_adjacent_section_needs_oos_choice(entry, volume, mode):
    card, writes, log = entry
    card.pop("target_volumes")
    card.update(remark="III пусковой комплекс. Раздел 5, том 5.1.3, п. 24.",
                oos_volume="Раздел ПД №6_ООС_том 6.1.pdf", edit_location="Том 5.1.3, п. 24.",
                volume_edits={"5.1.3": {"edit_shall": "Прежняя запись."}})
    before = deepcopy(card)
    with pytest.raises(ValueError, match="Выбрать тома"):
        place(volume, mode)
    assert card == before and not writes and not log.exists()


def test_legacy_location_cannot_redirect_force_in_same_request(entry):
    card, writes, log = entry
    card.pop("target_volumes")
    card.update(edit_location="Том 6.3, п. 2", remark="Уточнить описание.")
    before = deepcopy(card)
    with pytest.raises(ValueError, match="адрес"):
        answers.edit_answer("Учебный", "4", {"edit_location": "Том 6.1, п. 2"}, force_changes={"6.3": True})
    assert not writes and not log.exists() and card == before


@pytest.fixture
def chosen(entry, tmp_path, monkeypatch):
    from pmoos.output import issue_sources
    from pmoos.pipeline import destination_review
    from pmoos.versioning import versions

    card, _, _ = entry
    monkeypatch.setattr(issue_sources, "_root", lambda project: tmp_path)
    monkeypatch.setattr(versions, "inactive_files", lambda project: set())
    docs = tmp_path / "tmp_uploads"
    docs.mkdir()
    files = {}
    for token in ("6.2", "6.3"):
        name = f"Том {token}.pdf"
        data = f"Материалы тома {token}.".encode("utf-8")
        (docs / name).write_bytes(data)
        files[name] = dict(section="OOS", status="done", chunks=1, raw_sha=hashlib.sha256(data).hexdigest())
    (tmp_path / "index_state.json").write_text(json.dumps(dict(files=files, status="done")), "utf-8")
    groups = {name: dict(versions=[dict(file=name, is_current=True)]) for name in files}
    (tmp_path / "versions.json").write_text(json.dumps(dict(groups=groups)), "utf-8")
    card.update(edit_location="Том 6.3, раздел 7.1",
                sources=[dict(file="Приложение.pdf", loc="стр. 1", snippet=BODY)])
    view = destination_review.inspect("Учебный", card, "OOS", "r")
    destination_review.apply("Учебный", card, "OOS", dict(
        note="Выбор по титулу", stamp=view["stamp"], revision="r", targets=["6.3"], review=["6.2", "6.3"]))
    card.update(status="accepted", flags_stale=False)
    return docs


def test_confirmed_destination_not_excluded(entry, chosen, monkeypatch):
    from pmoos.output import issue_sources
    def checked(project, rows, index, excluded):
        assert rows[0]["sources"][0]["file"] == "Приложение.pdf"
        return {"4": [dict(verified=True)]}
    monkeypatch.setattr(issue_sources, "inspect_sources", checked)
    card, writes, log = entry
    result = place("6.3")
    assert result["was_verified"] and result["edit_was"] == TEXT
    assert writes and log.exists()


def test_missing_old_citation_blocks_placement(entry, chosen):
    card, writes, log = entry
    before = deepcopy(card)
    with pytest.raises(ValueError, match="ссылка"):
        place("6.3")
    assert not writes and not log.exists() and card == before


def test_bulk_cannot_silently_accept_manual_choice(entry, chosen):
    card, writes, log = entry
    card["status"] = "proposed"
    before = deepcopy(card)
    with pytest.raises(ValueError, match="отдельно"):
        answers.set_decisions("Учебный", [{"number": "4", "status": "accepted"},
                                         {"number": "5", "status": "accepted"}])
    assert not writes and not log.exists() and card == before


@pytest.mark.parametrize("volume", ["6.2", "6.3"])
def test_new_source_edition_invalidates_placement(entry, chosen, volume):
    card, writes, log = entry
    before = deepcopy(card)
    (chosen / f"Том {volume}.pdf").write_bytes(b"new")
    with pytest.raises(ValueError, match="Выбрать тома"):
        place("6.3")
    assert not writes and not log.exists() and card == before


def test_review_volume_does_not_authorize_placement(entry, chosen):
    card, writes, log = entry
    before = deepcopy(card)
    with pytest.raises(ValueError, match="6.3"):
        place("6.2")
    assert not writes and not log.exists() and card == before


def test_approved_manual_destination_with_stale_checks_still_refused(entry, chosen):
    card, writes, log = entry
    card.update(flags_stale=True)
    before = deepcopy(card)
    with pytest.raises(ValueError, match="Проверка"):
        place("6.3")
    assert not writes and not log.exists() and card == before


def test_missing_destination_after_choice_does_not_restore_legacy_guess(entry):
    card, writes, log = entry
    card.update(destination_choice={"reason": "Уточнение адреса"}, target_volumes=[],
                edit_location="Том 6.3", remark="Уточнение текста.")
    with pytest.raises(ValueError, match="Уточните тома"):
        place("6.3")
    assert not writes and not log.exists() and "placements" not in card
