"""После правки ссылки проверяем именно согласуемую редакцию до замены файлов."""
import json
import os
import runpy
from pathlib import Path

import pytest
from docx import Document

from app.gui import server
from pmoos.output import docx_writer, source_review
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as answers


review = runpy.run_path(str(Path(__file__).with_name("test_v069_review.py")))
case, saved, args = (review[name] for name in ("case", "saved", "args"))
WAS = "В ходе испытаний предусмотрены две контрольные точки наблюдения."
SHALL = "В ходе испытаний предусмотрены три контрольные точки наблюдения."


def correct(case, answer="Указано исходное положение по высоте."):
    source = server._corr_dir(case.project) / "Том 6.1.docx"
    doc = Document()
    doc.add_paragraph("Том 6.1")
    doc.add_heading("1. Введение", 1)
    doc.add_paragraph(WAS)
    doc.save(source)
    card = review["start"](case, target_volumes=["6.1"], answer=answer, edit_was=WAS, edit_shall=SHALL,
                           edit_location="Том 6.1, раздел 1.", was_verified=True)
    server.api_source_review({}, review["choice"](card))
    return source


def accept(case, **kwargs):
    body = dict(args(case), numbers=["7"], status="accepted", confirm_flags=True)
    return server.api_decide({}, dict(body, **kwargs))


def invalidate(case):
    # Размер и время не меняются. Статистика файла не заменяет сверку с индексом.
    before = case.signatures.stat()
    case.signatures.write_text(json.dumps({case.file: {"doc_sha": "9" * 64}}), "utf-8")
    os.utime(case.signatures, ns=(before.st_atime_ns, before.st_mtime_ns))


def test_stale_cannot_be_confirmed_or_promoted_by_placement(case):
    correct(case)
    before = saved(case)
    assert accept(case, bulk=True)["kept"] == ["7"]
    for action in (lambda: accept(case), lambda: server.api_decide({}, dict(project=case.project, numbers=[7])),
                   lambda: answers.set_decision(case.project, "7", status="accepted"),
                   lambda: answers.accept_placement(case.project, "7", "6.1", WAS),
                   lambda: server.api_corr_force({}, dict(args(case), volume="6.1", on=True))):
        with pytest.raises(ValueError):
            action()
        assert saved(case) == before
    assert not project_paths(case.project)["decisions"].exists()


def refresh_card(case):
    before = saved(case)
    plan = server.api_corr_preview({}, dict(project=case.project))
    assert saved(case) == before and before["flags_stale"]
    with pytest.raises(ValueError):
        accept(case)
    server.api_save_check({}, dict(args(case), preview_id=plan["preview_id"], check_token=plan["check_tokens"]["7"]))


def test_reviewed_reference_to_the_same_book_does_not_prove_a_value(case):
    correct(case, answer="Высота 12,5 м.")
    refresh_card(case)
    before = saved(case)
    with pytest.raises(ValueError, match="Только в исправляемом томе.*12,5 м"):
        accept(case)
    assert saved(case) == before


def test_current_approval_rechecks_real_source_even_for_fresh_card(case):
    correct(case)
    refresh_card(case)
    card = args(case)
    before = saved(case)
    assert before["status"] == "draft" and not before.get("flags_stale")
    invalidate(case)
    assert args(case)["revision"] != card["revision"]
    with pytest.raises(ValueError, match="изменил"):
        accept(case, revision=card["revision"])
    with pytest.raises(ValueError, match="ссылка не подтверждена"):
        accept(case)
    with pytest.raises(ValueError, match="ссылка не подтверждена"):
        answers.set_decision(case.project, "7", status="accepted")
    assert saved(case) == before
    case.save()
    assert accept(case)["count"] == 1
    assert saved(case)["status"] == "accepted"


def test_saved_approval_rechecked_before_and_during_writing(case, monkeypatch):
    src = correct(case)
    refresh_card(case)
    assert accept(case)["count"] == 1
    output = project_paths(case.project)["out"]
    output.mkdir(parents=True, exist_ok=True)
    sentinel = output / "Том 6.1_КОРР.docx"
    sentinel.write_bytes(b"old")
    initial = {p.name: p.read_bytes() for p in output.iterdir() if p.is_file()}
    invalidate(case)
    result = server.api_corr_write({}, dict(project=case.project))
    assert result["failed"] and not result["outputs"] and "ссылка" in result["reverify_error"]
    with pytest.raises(ValueError, match="ссылка"):
        docx_writer.write_corrected_volumes(case.project, [src])
    case.save()
    original = docx_writer._prepare_volumes

    def replace_index(*a, **kw):
        res = original(*a, **kw)
        invalidate(case)
        return res

    monkeypatch.setattr(docx_writer, "_prepare_volumes", replace_index)
    with pytest.raises(ValueError, match="ссылка"):
        docx_writer.write_corrected_volumes(case.project, [src])
    assert {p.name: p.read_bytes() for p in output.iterdir() if p.is_file()} == initial


@pytest.mark.parametrize("damage", ["order", "position", "chain", "missing", "corpus"])
def test_changed_positions_must_still_match_history(case, damage):
    correct(case)
    a = saved(case)
    a.pop("flags_stale")
    first = a["source_history"][0]
    source_review.require_current_sources(case.project, [a])
    if damage == "order":
        a["sources"].reverse()
    elif damage == "position":
        first["position"] = False
    elif damage == "chain":
        a["source_history"].append(dict(first))
    elif damage == "missing":
        a["source_history"] = []
    else:
        case.cache.write_bytes(b"bad")
    with pytest.raises(ValueError, match="№7"):
        source_review.require_current_sources(case.project, [a])


def test_repeated_edits_and_reopening_do_not_promote_source_review(case):
    correct(case)
    a = args(case)
    new = server.api_answer_edit({}, dict(a, fields={"missing_data": "Приложение 1"}))
    assert new["status"] == "draft"
    with pytest.raises(ValueError, match="Приложение 1"):
        accept(case)
    server.api_answer_edit({}, dict(args(case), fields={"missing_data": ""}))
    assert accept(case)["count"] == 1
    server.api_corr_force({}, dict(args(case), volume="6.1", on=True))
    assert saved(case)["force_apply"] == {"6.1": True}
    answers.set_decision(case.project, "7", status="edited", user_answer="Написано вручную.")
    now = saved(case)
    assert now["status"] == "draft" and "force_apply" not in now
    assert now["answer"] == now["user_answer"] == "Написано вручную."
    answers.set_decision(case.project, "7", status="rejected")
    answers.set_decision(case.project, "7", status="proposed")
    assert accept(case, bulk=True)["kept"] == ["7"]
    assert accept(case)["count"] == 1


@pytest.mark.parametrize("changes", [dict(noop="x"), dict(answer="Высота 12,5 м."), dict(answer="  "),
                                     dict(missing_data="Только справка"), dict(attachments=7),
                                     dict(volume_edits={"9": dict(edit_shall="Чужой том")})])
def test_failed_combined_edit_never_commits_partial_approval(case, changes):
    review["start"](case, status="proposed", target_volumes=["6.1"])
    before = saved(case)
    fields = dict(changes, force_apply={"6.1": True})
    with pytest.raises(ValueError):
        server.api_answer_edit({}, dict(project=case.project, number="7", fields=fields))
    assert saved(case) == before and not project_paths(case.project)["decisions"].exists()


@pytest.mark.parametrize("on", [True, False])
def test_legacy_text_and_mark_change_are_one_write(case, monkeypatch, on):
    review["start"](case, location="стр. 1", status="accepted", target_volumes=["6.1"],
                    answer="Указано исходное положение по высоте.",
                    force_apply={"6.1": True} if not on else {})
    before = saved(case)
    calls = []

    def failure(project, data):
        calls.append(data["answers"][0])
        raise OSError("Запись недоступна")

    monkeypatch.setattr(answers, "_save", failure)
    fields = dict(edit_shall=SHALL, force_apply={"6.1": on})
    with pytest.raises(OSError, match="недоступна"):
        server.api_answer_edit({}, dict(project=case.project, number="7", fields=fields))
    assert len(calls) == 1 and calls[0]["edit_shall"] == SHALL
    assert bool(calls[0].get("force_apply")) is on
    assert saved(case) == before and not project_paths(case.project)["decisions"].exists()


def test_replacement_does_not_spread_a_volume_placement(case):
    card = review["start"](case, target_volumes=["6.1", "6.2"], force_apply=True,
                           placements={"_orig_was": "Общий текст", "6.1": {"was": WAS}},
                           edit_was=WAS, was_verified=True, edit_was_src=case.other,
                           volume_edits={"6.1": {"edit_was": WAS, "was_verified": True}})
    new = server.api_answer_edit({}, dict(card, fields=dict(edit_shall=SHALL, force_apply={})))
    assert "заново" in " ".join(new["warnings"])
    now = saved(case)
    assert now["edit_was"] == "Общий текст" and not now["was_verified"]
    assert not now["volume_edits"]["6.1"]["was_verified"]
    assert not {"force_apply", "placements", "edit_was_src"}.intersection(now)


def test_real_manual_replacement_archives_generation_error_and_requires_consent(case):
    correct(case)
    review["start"](case, location="стр. 1", status="proposed", answer="", needs_ai=True, error="Ошибка ИИ",
                    target_volumes=["6.1"], edit_was=WAS, edit_shall=SHALL,
                    edit_location="Том 6.1, раздел 1.", was_verified=True)
    server.api_answer_edit({}, dict(args(case), fields=dict(missing_data="Только справка")))
    assert saved(case)["error"] == "Ошибка ИИ" and saved(case)["needs_ai"]
    server.api_answer_edit({}, dict(args(case), fields=dict(answer="Ответ специалиста.")))
    now = saved(case)
    assert now["status"] == "draft" and not now["needs_ai"] and not now.get("error")
    assert now["generation_errors"][0]["error"] == "Ошибка ИИ"
    assert server.api_corr_preview({}, dict(project=case.project))["stats"]["replace"] == 0
    with pytest.raises(ValueError, match="Только справка"):
        accept(case)
    server.api_answer_edit({}, dict(args(case), fields={"missing_data": ""}))
    assert accept(case)["count"] == 1
    assert server.api_corr_preview({}, dict(project=case.project))["stats"]["replace"] == 1


@pytest.mark.parametrize("stale", [False, True])
def test_legacy_form_cannot_transfer_force_to_another_text(case, stale):
    review["start"](case, status="accepted", force_apply={"6.1": True}, flags_stale=stale)
    body = dict(project=case.project, number="7", fields={"edit_shall": "Совершенно другой текст эксперта."})
    server.api_answer_edit({}, body)
    assert "force_apply" not in saved(case)


@pytest.mark.parametrize("invalid", [dict(needs_ai=True, error="Ошибка старой версии"),
                                     dict(needs_ai=True), dict(error="сбой")])
def test_old_failed_answer_never_replaces_text_in_volume(case, invalid):
    source = correct(case)
    review["start"](case, status="accepted", target_volumes=["6.1"], edit_was=WAS, edit_shall=SHALL,
                    edit_location="Том 6.1, раздел 1.", was_verified=True, **invalid)
    with pytest.raises(ValueError, match="№7"):
        server.api_corr_preview({}, dict(project=case.project))
    result = server.api_corr_write({}, dict(project=case.project))
    assert result["failed"] and not result["outputs"] and "№7" in result["reverify_error"]
    with pytest.raises(ValueError, match="№7"):
        docx_writer.write_corrected_volumes(case.project, [source])
    assert not list(project_paths(case.project)["out"].glob("*КОРР*.docx"))


def test_force_must_name_one_of_the_assigned_volumes(case):
    card = review["start"](case, location="стр. 1", status="accepted", target_volumes=["6.1"],
                           answer="Указано исходное положение по высоте.")
    before = saved(case)
    for action in (lambda: server.api_corr_force({}, dict(card, on=True, volume="6.3")),
                   lambda: server.api_answer_edit({}, dict(card, fields={"force_apply": {"6.1": True, "6.3": True}})),
                   lambda: server.set_force_apply(case.project, "7", "6.3", True)):
        with pytest.raises(ValueError, match="6.3"):
            action()
        assert saved(case) == before
    assert not project_paths(case.project)["decisions"].exists()


@pytest.mark.parametrize("old", ["Старый фрагмент.", ""])
def test_explicit_clearing_does_not_restore_hidden_old_location(case, old):
    source = correct(case)
    previous = dict(edit_was=old, edit_was_unverified=WAS, edit_was_candidates=[{"was": WAS}],
                    edit_was_src=case.source, was_verified=False)
    card = review["start"](case, status="accepted", target_volumes=["6.1"], **previous,
                           answer="Указано исходное положение по высоте.",
                           edit_location="Том 6.1, раздел 1.", edit_shall=SHALL,
                           volume_edits={"6.1": dict(previous, edit_shall=SHALL)})
    fields = dict(edit_was="", volume_edits={"6.1": dict(edit_was="")})
    server.api_answer_edit({}, dict(card, fields=fields))
    for row in (saved(case), saved(case)["volume_edits"]["6.1"]):
        assert not row.get("edit_was_unverified") and not row.get("edit_was_candidates")
        assert not row.get("edit_was_src") and not row.get("was_verified")
    assert server.api_corr_preview({}, dict(project=case.project))["stats"]["replace"] == 0
    before = saved(case)
    declined = server.api_corr_write({}, dict(project=case.project))
    assert declined["failed"] and not declined["outputs"] and saved(case) == before
    assert WAS in [p.text for p in Document(source).paragraphs]
    server.api_source_review({}, review["choice"](args(case)))
    refresh_card(case)
    assert accept(case)["count"] == 1
    result = server.api_corr_write({}, dict(project=case.project))
    assert result["outputs"]
    content = [p.text for p in Document(result["outputs"][0]).paragraphs]
    assert WAS in content


@pytest.mark.parametrize("update", [dict(answer=" "), dict(needs_ai=True), dict(flags_stale=True),
                                    dict(checks_failed=["ошибка"]), dict(error="сбой")])
def test_pipeline_refusal_is_atomic_even_when_last_item_is_invalid(case, update):
    valid = dict(number="4", status="proposed", answer="Ранее подготовленный ответ.")
    other = dict(valid, **update, number="7")
    data = dict(answers=[valid, other])
    answers._save(case.project, data)
    with pytest.raises(ValueError, match="№7"):
        answers.set_decisions(case.project, [dict(number=n, status="accepted") for n in ("4", "7")])
    assert answers.load_answers(case.project)["answers"] == [valid, other]
    assert not project_paths(case.project)["decisions"].exists()
