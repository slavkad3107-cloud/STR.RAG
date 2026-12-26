"""Назначение, строка перечня и согласованная правка — три разные проверки."""
from collections import Counter

import pytest
from openpyxl import load_workbook

from pmoos.output import issue_register as reg
from pmoos.output.docx_writer import _answers_key
from pmoos.output.manual_review import _digest


TOMS = ("6.1", "6.2", "6.3")


def answer(n=7, status="accepted", targets=("6.1",), **kwargs):
    a = dict(number=str(n), status=status, remark="Уточните статус данных.",
             answer="Работы предусмотрены в лесной зоне.",
             sources=[dict(file="Условия.pdf", loc="стр. 1", snippet="Лесная зона.")])
    if targets:
        a.update(target_volumes=list(targets), edit_location=", ".join(f"том {t}" for t in targets),
                 edit_was="Данные предварительные.", edit_shall="Данные согласованы.", was_verified=True)
    a.update(kwargs)
    return a


def inputs(answers, tokens=TOMS, *, skip=()):
    """Минимальный проверенный перечень без чтения файлов и обращения к профилю."""
    accepted = {a["number"]: _answers_key([a])[1] for a in answers if a["status"] in ("accepted", "edited")}
    rep = dict(volumes=[], accepted_keys=accepted, answers_key="snapshot", review_release="release")
    files = []
    for token in tokens:
        name = f"Том {token}.docx"
        rows, checks = [], []
        for a in answers:
            n = a["number"]
            if n not in accepted or token not in a.get("target_volumes", ()) or (n, token) in skip:
                continue
            rows.append(dict(number=n, mode="replace", answer_key=accepted[n], verified=True,
                             location=f"Том {token}", was=a["edit_was"], shall=a["edit_shall"],
                             review=dict(revision="review")))
            checks.append(dict(number=n, kind="auto", reason="Запись подтверждена."))
        rep["volumes"].append(dict(volume=name, rows=rows, returned=dict(revision="edition")))
        files.append(dict(token=token, volume=name, path=name, sha256="hash", source="original",
                          warning="", from_pdf=False, rows=checks))
    sources = {a["number"]: [dict(file="Условия.pdf", loc="стр. 1", text="Лесная зона.", verified=True)]
               for a in answers}
    return dict(data=dict(answers=answers), rep=rep, files=files, excluded=set(), context="object",
                checked_sources=sources, current={}, available={})


def result(args, approve=False):
    view, keys, _ = reg.evaluate(**args)
    events = [dict(number=n, key=k, decision="approve") for n, k in keys.items()] if approve else []
    reg.apply_events(view, keys, events)
    return view


def test_opochka_register_preserves_all_assignments_and_two_drafts(tmp_path):
    # Распределение из «Назначения_91.csv». Содержимое ответов для теста условное.
    common = {1, 5, *range(70, 76)}
    by_token = {"6.1": common | {2, *range(6, 27)}, "6.2": common | {3, *range(27, 50)},
                "6.3": common | {4, *range(50, 70)}}
    expected = Counter((str(n), t) for t, numbers in by_token.items() for n in numbers)
    answers = [answer(n, "draft" if n in (12, 25) else "accepted",
                      [t for t, numbers in by_token.items() if n in numbers]) for n in range(1, 76)]
    view = result(inputs(answers))
    cards = view["answers"]
    assert len(cards) == 75 and view["listed_rows"] == 89
    assert Counter((c["number"], p["token"]) for c in cards for p in c["parts"]) == expected
    assert not view["ready"] and not any(c["complete"] for c in cards)
    assert [(c["number"], p["token"]) for c in cards for p in c["parts"] if not p["listed"]] == [
        ("12", "6.1"), ("25", "6.1")]
    assert all(c["eligible"] for c in cards if c["number"] in ("7", "31", "73"))
    assert [len(c["parts"]) for c in cards if c["number"] == "73"] == [3]
    path = tmp_path / "Контроль.xlsx"
    reg.write_register(path, dict(view, project="Стенд"))
    wb = load_workbook(path, read_only=True)
    try:
        _, headers, *rows = wb.active.values
        assert headers[15:] == ("Статус ответа", "Строка в перечне")
        assert len(rows) == 91 and Counter((r[0], r[3]) for r in rows) == expected
        assert Counter(r[16] for r in rows) == {"Да": 89, "Нет": 2}
        for r in rows:
            if r[0] in ("12", "25"):
                assert r[15:] == ("Черновик", "Нет") and "Черновик" in r[10]
                assert not any((r[5], r[6], r[7], r[9])) and r[8] == "Данные согласованы."
    finally:
        wb.close()


@pytest.mark.parametrize("status,expected", [
    ("draft", "Черновик"), ("proposed", "не принято"), ("rejected", "отклонён"),
    ("unknown", "неизвестен"), (None, "неизвестен"),
    ("accepted", "нет строки"), ("edited", "нет строки"),
])
def test_missing_row_explains_status_without_granting_approval(status, expected):
    args = inputs([answer(73, status, TOMS)], skip={("73", t) for t in TOMS})
    v = result(args, approve=True)
    c, = v["answers"]
    assert not c["eligible"] and not c["complete"] and not v["ready"] and not c["no_change"]
    assert c["status"] == (status or "") and v["listed_rows"] == 0
    assert [p["token"] for p in c["parts"]] == list(TOMS)
    for p in c["parts"]:
        assert p["kind"] == "open" and p["listed"] is False
        assert expected in p["reason"] and "примите" not in p["reason"].lower()
        assert all(not p[k] for k in ("place", "filename", "before", "after"))
    assert expected in c["reason"]


@pytest.mark.parametrize("problem", [dict(needs_ai=True), dict(error="сбой")])
def test_unfinished_answer_needs_verification(problem):
    args = inputs([answer(status="draft", **problem)])
    c, = result(args, approve=True)["answers"]
    assert "не завершена" in c["parts"][0]["reason"] and not c["eligible"]
    c, = result(inputs([answer(**problem)]), approve=True)["answers"]
    assert c["parts"][0]["listed"] and not c["complete"]


@pytest.mark.parametrize("tokens,reason", [
    (("6.2",), "не загружен"), (("6.1", "6.1"), "Несколько файлов"),
    (("",), "по именам файлов"),
])
def test_volume_problems_are_distinct_from_answer_status(tokens, reason):
    v = result(inputs([answer(), answer(12, "draft")], tokens), approve=True)
    assert not v["ready"]
    for card in v["answers"]:
        p, = card["parts"]
        assert reason in p["reason"] and not card["eligible"] and p["kind"] == "open"
    assert "Черновик" in v["answers"][1]["reason"]
    assert "Черновик" in v["answers"][1]["parts"][0]["reason"]


def test_missing_volume_report_wins_over_an_apparently_confirmed_row():
    args = inputs([answer()])
    args["rep"]["missing_volumes"] = [dict(volume="6.1", numbers=[7], text="Том 6.1 не загружен.")]
    card, = result(args, approve=True)["answers"]
    part, = card["parts"]
    assert part["listed"] and part["kind"] == "open" and "не загружен" in part["reason"]
    assert not part["filename"] and not card["eligible"]


def test_duplicate_row_and_one_missing_volume_do_not_cancel_each_other():
    args = inputs([answer(73, targets=TOMS)], skip={("73", "6.3")})
    for v in (args["rep"]["volumes"][0], args["files"][0]):
        v["rows"].append(dict(v["rows"][0]))
    view = result(args, approve=True)
    card, = view["answers"]
    assert not view["ready"] and not card["eligible"] and view["listed_rows"] == len(card["parts"]) == 3
    a, b, c = card["parts"]
    assert a["listed"] and "несколько строк" in a["reason"] and a["kind"] == "open"
    assert b["listed"] and b["kind"] == "auto"
    assert not c["listed"] and "нет строки" in c["reason"]


def test_wrong_answer_key_manual_and_skipped_edits_cannot_confirm():
    args = inputs([answer(73, targets=TOMS)])
    args["rep"]["volumes"][0]["rows"][0]["answer_key"] = "alien"
    args["files"][1]["rows"][0]["kind"] = "manual"
    args["rep"]["volumes"][2]["rows"][0]["mode"] = "skip"
    card, = result(args, approve=True)["answers"]
    assert not card["eligible"] and all(p["listed"] and p["kind"] == "open" for p in card["parts"])
    assert "не привязана" in card["parts"][0]["reason"]
    assert "ручная правка" in card["parts"][1]["reason"]
    assert "не подтверждена" in card["parts"][2]["reason"]


def test_repeated_number_and_row_for_draft_rejected():
    with pytest.raises(ValueError, match="повторяющиеся"):
        result(inputs([answer(), answer()]))
    args = inputs([answer(12, "draft")])
    for v in (args["rep"]["volumes"][0], args["files"][0]):
        v["rows"].append(dict(number="12"))
    with pytest.raises(ValueError, match="принятым ответом"):
        result(args)


def test_explanation_requires_real_answer_and_expert_decision():
    args = inputs([answer(status="edited", targets=())])
    v = result(args)
    card, = v["answers"]
    assert card["no_change"] and not card["parts"] and card["eligible"] and not v["ready"]
    assert result(args, approve=True)["ready"]
    for invalid in (dict(answer="Внесены изменения в текст."), dict(status="draft"), dict(needs_ai=True)):
        c, = result(inputs([answer(targets=(), **invalid)]), approve=True)["answers"]
        assert not c["no_change"] and not c["eligible"] and not c["complete"]


def test_presentation_does_not_change_previous_basis_or_approved_attachment(monkeypatch):
    a = answer(12, "draft", attachments=["Протокол измерений"])
    args = inputs([a])
    prior = dict(token="6.1", kind="open", filename="", place="", proposed=a["edit_shall"],
                 before="", after="", reason="Нет строки в перечне. Проверьте назначение тома.")
    basis = _digest(["release", "object", a, args["checked_sources"]["12"], [prior], []])
    view, _, bases = reg.evaluate(**args)
    assert bases["12"] == basis
    attachment, = view["answers"][0]["attachments"]
    slot = attachment["slot"]
    args["current"][slot] = dict(name="Акт.pdf", size=100, sha256="a"*64, revision="v", basis=basis,
                                 action="attachment_accept", at="today", comment="Сверено.")
    args["available"][slot] = True
    view, keys, _ = reg.evaluate(**args)
    assert view["answers"][0]["attachments"][0]["verified"]
    monkeypatch.setattr(reg, "_outside_plan", lambda _: "Пояснение изменилось.")
    next_view, next_keys, next_bases = reg.evaluate(**args)
    assert next_bases == bases and next_keys == keys
    assert next_view["answers"][0]["attachments"][0]["verified"]
    a["edit_shall"] = "Новая редакция."
    changed, changed_keys, new_bases = reg.evaluate(**args)
    assert changed_keys != keys and new_bases != bases
    assert not changed["answers"][0]["attachments"][0]["verified"]


def test_existing_approval_kept_only_for_same_answer_and_document():
    a = answer()
    args = inputs([a])
    view, keys, bases = reg.evaluate(**args)
    part, = view["answers"][0]["parts"]
    old_part = {k: v for k, v in part.items() if k != "listed"}
    proof = [(_digest(["hash", "edition"]), "review")]
    basis = _digest(["release", "object", a, args["checked_sources"]["7"], [old_part], proof])
    key = _digest([basis, [], []])
    assert bases["7"] == basis and keys["7"] == key
    prior = [dict(number="7", key=key, decision="approve")]
    reg.apply_events(view, keys, prior)
    assert view["ready"]
    args["files"][0]["sha256"] = "new_hash"
    changed, new_keys, _ = reg.evaluate(**args)
    reg.apply_events(changed, new_keys, prior)
    assert changed["answers"][0]["eligible"] and not changed["ready"]
