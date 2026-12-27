"""Архив после смены ведомости не заменяет историю индивидуального переспроса."""
import json

import pytest

from app.gui import server
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as b
from pmoos.projects import create_project


def answer(**changes):
    return dict(dict(number="12", status="accepted", remark="Укажите срок работ. Том 6.2.",
                     target_volumes=["6.2"], answer="Текущий ответ.", edit_location="Пункт 5",
                     edit_was="До изменения.", edit_shall="Текущий текст.",
                     sources=[], force_apply={"6.2": True}, confirmed_requisites=["номер"],
                     placements={"6.2": {"was": "До изменения."}, "_orig_was": "В исходнике."}),
                **changes)


def prior(**changes):
    return answer(**dict(dict(status="edited", answer="Ответ программы.",
                              user_answer="Написано специалистом.", edit_shall="Исправленный текст.",
                              expert_fields=["answer", "edit_shall"], sources=[dict(file="Прежний.docx")]),
                         **changes))


class Archive:
    def __init__(self):
        self.p = "Сравнение"
        create_project(self.p)
        self.paths = project_paths(self.p)
        self.file = self.paths["answers"]
        self.put()

    def put(self, old=None, now=None, **extra):
        data = dict(answers=[answer(), answer(number="15")] if now is None else now,
                    superseded_answers=[prior()] if old is None else old, **extra)
        self.file.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        return data

    def call(self, action="list", **keys):
        return server.api_answer_archive({}, dict(project=self.p, action=action, **keys))

    def open(self, i=0):
        self.key = self.call()["items"][i]["key"]
        data = self.call("inspect", key=self.key)
        self.rev = data["revision"]
        return data

    def save(self, fields=None, **args):
        body = dict(key=self.key, revision=self.rev, confirm=True,
                    fields=["answer"] if fields is None else fields)
        body.update(args)
        return self.call("restore", **body)

    def state(self):
        return {p.name: p.read_bytes() for p in self.paths["root"].rglob("*") if p.is_file()}


@pytest.fixture
def case():
    return Archive()


def test_restore_marked_text_only_and_keep_every_other_answer(case):
    old = case.put()
    state = case.state()
    d = case.open()
    assert not d["problem"] and d["revision"]
    assert {f["key"] for f in d["fields"] if not f["reason"]} == {"answer", "edit_shall"}
    assert state == case.state()
    assert case.save()["status"] == "draft"
    actual = b.load_answers(case.p)
    a, other = actual["answers"]
    assert other == old["answers"][1]
    assert actual["superseded_answers"] == [prior(), old["answers"][0]]
    assert a["status"] == "draft" and a["answer"] == a["user_answer"] == prior()["user_answer"]
    assert a["edit_shall"] == answer()["edit_shall"] and a["sources"] == []
    assert not any(a.get(k) for k in ("confirmed_requisites", "placements", "force_apply"))
    assert a["archive_returns"][0]["fields"] == ["answer"]
    assert a["archive_returns"][0]["key"] == case.key
    audit = json.loads(case.paths["decisions"].read_text("utf8").splitlines()[-1])
    assert audit["status"] == "draft"
    with pytest.raises(ValueError):
        case.save()


def test_distinct_prior_versions_are_selectable(case):
    case.put(old=[prior(), prior(user_answer="Другая редакция."), prior(number="33")])
    entries = case.call()["items"]
    assert len({row["key"] for row in entries}) == 3
    assert entries[0]["missing"]
    case.open(1)
    case.save(["answer", "edit_shall"])
    a = b.load_answers(case.p)["answers"][0]
    assert a["user_answer"] == "Другая редакция."
    assert a["edit_shall"] == prior()["edit_shall"]


@pytest.mark.parametrize("attribute", [
    {"number": "999"}, {"number": "12 "}, {"remark": "Другое требование."},
    {"remark": "Укажите срок работ. Том 6.1."}, {"target_volumes": ["6.1"]},
    {"review_volumes": ["6.1", "6.2"]}, {"expert_fields": []},
    {"expert_fields": ["edit_was", "attachments"]}, {"remark": ""}])
def test_read_only_for_changed_or_unknown_origin(case, attribute):
    case.put(old=[prior(**attribute)])
    state = case.state()
    d = case.open()
    assert d["problem"] and not d["revision"]
    with pytest.raises(ValueError):
        case.save()
    assert case.state() == state


def test_location_only_is_not_a_manual_answer(case):
    case.put(old=[prior(edit_location="Пункт 5.1", expert_fields=["edit_location"])])
    view = case.open()
    assert [f["key"] for f in view["fields"] if not f["reason"]] == ["edit_location"]
    with pytest.raises(ValueError):
        case.save(["answer"])
    case.save(["edit_location"])
    a = b.load_answers(case.p)["answers"][0]
    assert a["answer"] == answer()["answer"] and a["edit_location"] == "Пункт 5.1"


@pytest.mark.parametrize("fields", [[], "answer", [{}], ["answer", "answer"], ["volume_edits"],
                                    ["edit_was"], ["placements"], ["sources"], ["force_apply"],
                                    ["attachments"], ["answer", "nonexistent"]])
def test_only_selected_available_fields(case, fields):
    case.open()
    old = case.state()
    with pytest.raises(ValueError):
        case.save(fields)
    assert case.state() == old


@pytest.mark.parametrize("what", ["partial", "none", "two", "other", "running", "card",
                                  "history", "confirm", "source", "revision", "key"])
def test_stale_and_ambiguous(case, what, monkeypatch):
    if what == "partial":
        case.put(partial=True)
    if what == "none":
        case.put(now=[])
    if what == "two":
        case.put(now=[answer(), answer()])
    case.open()
    args = {}
    if what == "other":
        create_project("Второй")
        args["key"] = server.api_answer_archive({}, dict(project="Второй", action="list"))["items"] or "other"
    if what == "running":
        monkeypatch.setattr(b, "answers_running", lambda p: True)
    if what == "card":
        case.put(now=[answer(answer="Параллельная правка.")])
    if what == "history":
        case.put(old=[prior(), prior(number="16")])
    if what == "confirm":
        args["confirm"] = False
    if what == "source":
        case.paths["index_state"].write_text('{"files":{}}', "utf8")
    if what in ("revision", "key"):
        args[what] = "incorrect"
    prev = case.state()
    with pytest.raises(ValueError):
        case.save(**args)
    assert case.state() == prev


def test_no_effect_of_client_supplied_text(case):
    case.open()
    case.save(answer="Подмена.")
    assert b.load_answers(case.p)["answers"][0]["answer"] == prior()["user_answer"]



def test_preview_describes_effect_on_quote(case):
    d = case.open()
    assert d["released"] == [dict(volume="", before="До изменения.", after="В исходнике.")]
    case.save()
    assert b.load_answers(case.p)["answers"][0]["edit_was"] == "В исходнике."


@pytest.mark.parametrize("old,new", [
    ({"target_volumes": [], "volume_edits": {"6.1": {}}},
     {"target_volumes": [], "volume_edits": {"6.2": {}}}),
    ({"destination_choice": {"section": "IEI"}}, {"destination_choice": {"section": "OOS"}}),
    ({"destination_choice": {"files": {"6.2": ["том", "a"*64]}}},
     {"destination_choice": {"files": {"6.2": ["том", "b"*64]}}})])
def test_old_volume_section_or_edition(case, old, new):
    case.put(old=[prior(**old)], now=[answer(**new)])
    assert case.open()["problem"]
    with pytest.raises(ValueError):
        case.save()


def test_explicit_foreign_address(case):
    case.put(old=[prior(edit_location="Том 6.1, п. 2", expert_fields=["edit_location"])])
    assert case.open()["problem"]
    with pytest.raises(ValueError):
        case.save(["edit_location"])


def test_returned_requisite_requires_check(case):
    from pmoos.output.docx_writer import req_by_expert
    reference = "№ 013-А от 02.03.2025"
    old = prior(edit_shall="Для работ использовать договор "+reference,
                ai_shall={"edit_shall": "Применить договор "+reference})
    case.put(old=[old])
    case.open()
    case.save(["edit_shall"])
    a = b.load_answers(case.p)["answers"][0]
    assert not req_by_expert(a, "edit_shall", reference)
    assert a["edit_shall"] == old["edit_shall"]


def test_unselected_field_does_not_change_other_provenance(case):
    from pmoos.output.docx_writer import req_by_expert
    reference = "№ 013-А от 02.03.2025"
    now = answer(edit_shall="Проверено "+reference, ai_shall={"edit_shall": "Проверено."},
                 expert_fields=["edit_shall"])
    old = prior(ai_shall={"edit_shall": "Применить договор "+reference})
    assert req_by_expert(now, "edit_shall", reference)
    case.put(old=[old], now=[now])
    case.open()
    case.save(["answer"])
    assert req_by_expert(b.load_answers(case.p)["answers"][0], "edit_shall", reference)
