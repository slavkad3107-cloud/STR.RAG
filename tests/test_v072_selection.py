"""Выбор источника специалистом через API карточки и локальный индекс учебного проекта."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import source_review
from pmoos.pipeline import block1_answers as answers


case = runpy.run_path(str(Path(__file__).with_name("test_v067_issue_sources.py")))["case"]
ISSUE = "[2] ИИ указал номер без точной цитаты. Нужно уточнить место."
NOTE = "Сверены заголовок, строка и единицы измерения."


def saved(case):
    return answers.load_answers(case.project)["answers"][0]


def card(case, ordinal=0):
    row = server.api_answers(dict(project=case.project), None)["answers"][0]
    return dict(project=case.project, number="7", revision=row["revision"], ordinal=ordinal)


def start(case, **kw):
    row = dict(number=7, status="accepted", remark="Сверьте высоту источника.",
               answer="Высота источника 12,5 м.", sources=[], retrieved_sources=[case.source, case.other],
               source_selection_issues=[ISSUE], source_issues=[ISSUE], sources_unverified=True,
               low_support=True, source_target_files=[])
    row.update(kw)
    answers._save(case.project, dict(answers=[row]))
    return card(case)


def call(body, **kw):
    return server.api_source_review({}, dict(body, **kw))


def inspect(body):
    return call(body, action="inspect_found")


def select(body):
    view = inspect(body)
    options = [opt for opt in view["options"] if opt["key"]]
    assert view["verified"] and len(options) == 1
    return dict(body, action="add_found", stamp=view["stamp"], choice=options[0]["key"], note=NOTE)


def denied(case, change):
    before = saved(case)
    with pytest.raises((ValueError, KeyError)):
        call(change)
    assert saved(case) == before


def test_first_source_preserves_original_answer_and_search_and_reopens(case):
    body = start(case, user_answer="По проекту высота источника 12,5 м.",
                 confirmed_requisites=["номер"], force_apply=True,
                 placements={"_orig_was": "Общий текст", "6.1": {"was": "Местная правка"}},
                 edit_was="Местная правка", was_verified=True, attachments=["Запрос сведений"],
                 volume_edits={"6.1": {"edit_was": "Местная правка", "was_verified": True}})
    before = saved(case)
    change = select(body)
    assert before == saved(case)
    call(change)
    row = saved(case)
    for field in ("answer", "user_answer", "remark", "retrieved_sources", "attachments"):
        assert row[field] == before[field]
    assert row["status"] == "draft" and row["flags_stale"]
    assert not {"confirmed_requisites", "force_apply", "placements"}.intersection(row)
    assert row["edit_was"] == "Общий текст" and not row["was_verified"]
    assert not row["volume_edits"]["6.1"]["was_verified"]
    source, = row["sources"]
    assert source["attribution"] == "specialist"
    assert source["file"] == case.file and source["snippet"] == case.source["snippet"]
    assert source["loc"] == "стр. 1" and source["chunk_index"] == 0
    assert source["chunk_id"] == case.corpus.ids[0]
    assert source["raw_sha"] == case.sha and source["doc_sha"] == case.doc_sha
    event, = row["source_history"]
    assert event["position"] == 0 and event["replacement"] == source
    assert event["action"] == "add_found" and event["found_ordinal"] == 0
    assert event["previous"] == before["retrieved_sources"][0]
    assert event["note"] == NOTE and event["at"] and event["status"] == "accepted"
    assert event["source_selection_issues"] == [ISSUE]
    assert not row["source_selection_issues"] and not row["source_issues"]
    assert not row["sources_unverified"]
    assert card(case)["revision"] != body["revision"]
    assert call(card(case), action="inspect")["verified"]
    with pytest.raises(ValueError):
        source_review.require_current_sources(case.project, [row])
    source_review.require_current_sources(case.project, [dict(row, flags_stale=False)])
    denied(case, change)


def test_fifth_found_candidate_is_independent_of_used_sources_and_skips_non_dicts(case):
    attributed = dict(case.source, attribution="quote", n=4)
    found = [None, case.source, case.source, "строка", case.source, case.source, None, case.other]
    start(case, sources=[attributed], retrieved_sources=found)
    body = card(case, 4)
    before = saved(case)
    assert inspect(body)["loc"] == case.other["loc"]
    assert call(card(case), action="inspect")["loc"] == case.source["loc"]
    call(select(body))
    after = saved(case)
    assert after["retrieved_sources"] == before["retrieved_sources"] == found
    old, new = after["sources"]
    assert old == attributed and new["attribution"] == "specialist"
    assert new["loc"] == case.other["loc"] and new["chunk_id"] == case.corpus.ids[2]
    assert new["snippet"] == case.other["text"]
    event, = after["source_history"]
    assert event["position"] == 1 and event["replacement"] == new
    assert event["found_ordinal"] == 4 and event["previous"] == case.other
    assert event["source_selection_issues"] == [ISSUE]


def test_second_selection_keeps_first_and_rechecks_values_from_user_text(case):
    second = dict(case.source, snippet="Температура -5 °C.")
    body = start(case, status="proposed", retrieved_sources=[case.source, second],
                 answer="Высота источника 99,9 м.",
                 user_answer="Высота источника 12,5 м. Температура -5 °C.")
    stale = select(card(case, 1))
    call(select(body))
    first = saved(case)
    assert first["source_issues"] and ISSUE not in first["source_issues"]
    assert first["sources_unverified"] and first["low_support"]
    denied(case, stale)
    call(select(card(case, 1)), note="По той же странице подтверждена температура.")
    now = saved(case)
    assert now["status"] == "draft" and now["flags_stale"]
    assert now["answer"] == first["answer"] and now["user_answer"] == first["user_answer"]
    assert not now["source_issues"] and not now["sources_unverified"]
    assert [s["snippet"] for s in now["sources"]] == [case.source["snippet"], second["snippet"]]
    assert [h["position"] for h in now["source_history"]] == [0, 1]
    assert now["source_history"][0] == first["source_history"][0]
    assert now["source_history"][1]["replacement"] == now["sources"][1]
    source_review.require_current_sources(case.project, [dict(now, flags_stale=False)])


def test_old_fallback_and_mass_requests_cannot_apply_selection(case):
    body = start(case)
    old = call(body, action="inspect")
    assert old["fallback"] and not any(opt["key"] for opt in old["options"])
    change = select(body)
    denied(case, dict(change, action="apply"))
    denied(case, dict(change, action="add_all"))
    denied(case, dict(change, ordinal=[0, 1]))
    denied(case, dict(change, choice=[change["choice"]]))
    denied(case, dict(change, stamp=old["stamp"]))


@pytest.mark.parametrize("difference", [dict(ordinal=False), dict(ordinal=-1), dict(ordinal="0"),
                                        dict(ordinal=1), dict(ordinal=2), dict(ordinal=None),
                                        dict(number="9"), dict(revision=""), dict(stamp=""),
                                        dict(choice="недействительный ключ"), dict(note="  "),
                                        dict(note="т"*2001), dict(note=False)])
def test_invalid_or_mismatched_selection_does_not_write(case, difference):
    change = select(start(case))
    denied(case, dict(change, **difference))


def test_no_repeat_after_refresh_even_if_the_same_hit_has_another_rank(case):
    other_rank = dict(case.source, n=17, score=0.1, tag="Повтор запроса")
    change = select(start(case, retrieved_sources=[case.source, other_rank]))
    call(change)
    for ordinal in (0, 1):
        body = card(case, ordinal)
        view = inspect(body)
        # Допустимы запрет при просмотре и окончательный отказ при сохранении.
        key = next((o["key"] for o in view["options"] if o["key"]), change["choice"])
        denied(case, dict(body, stamp=view["stamp"], action="add_found", choice=key, note=NOTE))
    assert len(saved(case)["source_history"]) == 1


def test_client_cannot_inject_text_document_address_or_extra_links(case):
    change = select(start(case))
    forged = dict(case.source, snippet="Высота источника 99,9 м.", file="Чужой.pdf", loc="стр. 300")
    before = saved(case)
    try:
        call(change, source=forged, sources=[case.other, forged], text=forged["snippet"], **forged)
    except ValueError:
        assert saved(case) == before
    else:
        row = saved(case)
        item, = row["sources"]
        assert item["snippet"] == case.source["snippet"] and item["file"] == case.file
        assert item["loc"] == "стр. 1" and item["chunk_id"] == case.corpus.ids[0]
        assert row["answer"] == before["answer"] and row["retrieved_sources"] == before["retrieved_sources"]


@pytest.mark.parametrize("change", [dict(doc_sha="b"*64), dict(raw_sha="a"*64), dict(sha256="c"*64),
                                     dict(version="А"), dict(section="POS"), dict(verified=False),
                                     dict(error="сбой"), dict(file="Иной том.pdf"), dict(loc="стр. 2"),
                                     dict(page_number=2), dict(chunk_id="архив"), dict(chunk_index=1),
                                     dict(snippet="Высота источника 99,9 м."), dict(snippet="Высота источника 12")])
def test_unconfirmed_hit_or_text_from_another_address_cannot_be_added(case, change):
    valid = select(start(case))
    body = start(case, retrieved_sources=[dict(case.source, **change)])
    before = saved(case)
    view = inspect(body)
    assert not any(opt["key"] for opt in view["options"])
    assert saved(case) == before
    denied(case, dict(valid, **body, stamp=view["stamp"]))


@pytest.mark.parametrize("damage", ["corpus", "signatures", "upload", "version", "card"])
def test_revalidate_selection_after_preview_and_before_write(case, damage):
    case.source.update(raw_sha=case.sha, doc_sha=case.doc_sha, version="Б")
    change = select(start(case))
    if damage == "corpus":
        case.cache.write_bytes(b"bad")
    elif damage == "signatures":
        case.signatures.unlink()
    elif damage == "upload":
        case.upload.parent.mkdir(exist_ok=True)
        case.upload.write_bytes(b"other document")
    elif damage == "version":
        case.info["version"] = "В"
        case.save()
    else:
        row = saved(case)
        row["user_answer"] = "Сохранённая правка из другой открытой карточки."
        answers._save(case.project, dict(answers=[row]))
    denied(case, change)


@pytest.mark.parametrize("damage", ["first", "last", "all", "replacement", "order",
                                    "wrong_hit", "previous", "note", "action"])
def test_each_specialist_selection_needs_its_own_intact_history_at_review(case, damage):
    call(select(start(case)))
    call(select(card(case, 1)))
    checked = dict(saved(case), flags_stale=False)
    source_review.require_current_sources(case.project, [checked])
    damaged = deepcopy(checked)
    if damage == "first":
        damaged["source_history"].pop(0)
    elif damage == "last":
        damaged["source_history"].pop()
    elif damage == "all":
        del damaged["source_history"]
    elif damage == "replacement":
        damaged["source_history"][1]["replacement"]["loc"] = "стр. 1"
    elif damage == "wrong_hit":
        damaged["source_history"][1]["found_ordinal"] = 0
    elif damage == "previous":
        damaged["source_history"][1]["previous"]["file"] = "Чужой.pdf"
    elif damage == "note":
        damaged["source_history"][1]["note"] = " "
    elif damage == "action":
        del damaged["source_history"][1]["action"]
    else:
        damaged["sources"].reverse()
    with pytest.raises(ValueError):
        source_review.require_current_sources(case.project, [damaged])


def test_existing_unconfirmed_ai_reference_cannot_be_approved_by_adding_one_valid_reference(case):
    invalid = dict(case.other, loc="стр. 13", attribution="quote")
    call(select(start(case, sources=[invalid])))
    row = saved(case)
    assert row["sources"][0] == invalid and row["sources"][1]["attribution"] == "specialist"
    with pytest.raises(ValueError):
        source_review.require_current_sources(case.project, [dict(row, flags_stale=False)])


@pytest.mark.parametrize("status", ["rejected", "unknown"])
def test_answer_outside_review_cannot_gain_sources(case, status):
    valid = select(start(case))
    body = start(case, status=status)
    view = inspect(body)
    assert not any(opt["key"] for opt in view["options"])
    denied(case, dict(valid, **body, stamp=view["stamp"]))


def test_proof_cannot_be_reused_after_edition_label_changes_on_same_filename(case):
    # Старые поисковые карточки могут не содержать номера редакции.
    change = select(start(case))
    case.info["version"] = "В"
    case.save()
    denied(case, change)


def test_original_address_must_be_used_before_separate_manual_change(case):
    # Фрагмент есть и на второй странице. При добавлении адрес не меняется.
    from pmoos.ingest.chunking import deterministic_id
    phrase = case.source["snippet"]
    text = phrase + " Здесь начинается следующая часть расчёта."
    case.corpus.texts[1] = case.corpus.payloads[1]["text"] = text
    case.corpus.ids[1] = deterministic_id(case.file, "стр. 2", "1", text)
    case.save()
    body = start(case)
    assert [o["loc"] for o in inspect(body)["options"] if o["key"]] == ["стр. 1"]
    call(select(body))
    added = saved(case)
    assert added["sources"][0]["loc"] == "стр. 1"
    body = card(case)
    view = call(body, action="inspect")
    place, = [opt for opt in view["options"] if opt["key"] and opt["loc"] == "стр. 2"]
    call(body, action="apply", stamp=view["stamp"], choice=place["key"], note="Сверено по другой странице.")
    changed = saved(case)
    assert changed["sources"][0]["loc"] == "стр. 2" and changed["flags_stale"]
    first, second = changed["source_history"]
    assert first == added["source_history"][0] and first["replacement"] == second["previous"]
    assert second["replacement"] == changed["sources"][0]
    source_review.require_current_sources(case.project, [dict(changed, flags_stale=False)])


def test_legacy_answer_without_ai_citations_still_rechecks_user_values(case):
    row = dict(number=7, status="draft", remark="Сверить высоту.", answer="", error="Модель недоступна.",
               user_answer="Высота источника 27,8 м.", retrieved_sources=[case.source])
    answers._save(case.project, dict(answers=[row]))
    call(select(card(case)))
    result = saved(case)
    assert not result["answer"] and result["user_answer"] == row["user_answer"]
    assert result["status"] == "draft" and result["flags_stale"]
    assert result["sources_unverified"] and result["source_issues"]
    assert result["source_history"][0]["source_selection_issues"] == []


def test_synthetic_join_across_table_and_page_may_only_be_viewed(case):
    snippet = "Дополнительный текст. … Источник | Высота, м"
    body = start(case, retrieved_sources=[dict(case.source, loc="стр. 2", snippet=snippet)])
    view = inspect(body)
    assert not view["verified"] and not any(opt["key"] for opt in view["options"])
    denied(case, dict(body, action="add_found", stamp=view["stamp"], choice="1", note=NOTE))


@pytest.mark.parametrize("kind", ["indexing", "answering"])
def test_active_work_blocks_save_without_consuming_a_choice(case, monkeypatch, kind):
    from pmoos.index import indexer
    change = select(start(case))
    with monkeypatch.context() as m:
        module, attr = (indexer, "is_running") if kind == "indexing" else (answers, "answers_running")
        m.setattr(module, attr, lambda project: True)
        denied(case, change)
    call(change)
    assert len(saved(case)["sources"]) == 1


def test_added_source_does_not_authorize_bulk_confirmation_or_placement(case):
    call(select(start(case)))
    row = saved(case)
    body = dict(card(case), numbers=["7"], status="accepted", confirm_flags=True)
    assert server.api_decide({}, dict(body, bulk=True))["kept"] == ["7"]
    with pytest.raises(ValueError):
        server.api_decide({}, body)
    with pytest.raises(ValueError):
        answers.accept_placement(case.project, "7", "6.1", "Место в проектной документации.")
    assert saved(case) == row



@pytest.mark.parametrize("state", ["empty", "wrong_group"])
def test_empty_version_list_and_unregistered_source_never_clear_previous_exclusion(case, state):
    import json
    call(select(start(case)))
    row = saved(case)
    path = case.root / "versions.json"
    groups = {} if state == "empty" else {"g": {"versions": [{"file":"Другая.pdf", "is_current":True}]}}
    path.write_text(json.dumps({"groups":groups}), encoding="utf-8")
    assert not any(opt["key"] for opt in inspect(card(case, 1))["options"])
    with pytest.raises(ValueError):
        source_review.require_current_sources(case.project, [dict(row, flags_stale=False)])


def test_same_replacement_in_two_fields_cannot_substitute_another_valid_quote(case):
    call(select(start(case)))
    row = saved(case)
    alternative = select(card(case, 1))
    call(alternative)
    added = saved(case)["sources"][-1]
    row["sources"][0] = added
    row["source_history"][0]["replacement"] = added
    with pytest.raises(ValueError):
        source_review.require_current_sources(case.project, [dict(row, flags_stale=False)])
