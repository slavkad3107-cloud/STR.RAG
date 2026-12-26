"""Ответы и решения остаются на месте до явного выбора специалиста."""
import copy
import hashlib
import json

import pytest

from app.gui import server as S
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as B, reask as R
from pmoos.projects import register_project


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    return Review(monkeypatch)


class Review:
    def __init__(self, patch):
        self.p = p = "Повторный поиск"
        register_project(p)
        self.files = paths = project_paths(p)
        self.answers = paths["answers"]
        self.docs, self.calls = {}, []
        data = {"answers": [], "count": 5, "object_type": "линейный", "custom": "Прочее"}
        idx = {"files": {}, "status": "done", "object_type": "линейный"}
        for n, status in (("31", "edited"), ("31.2", "draft"), ("32", "accepted"),
                          ("33", "rejected"), ("34", "proposed")):
            data["answers"].append(dict(number=n, remark="Уточнить исходные данные " + n,
                                        status=status, answer="Ответ программы", user_answer="Требуется уточнение.",
                                        edit_location="Том 6.2", edit_was="Выполнены работы.",
                                        edit_shall="Ручная редакция " + n, needs_ai=n == "34",
                                        expert_fields=["edit_shall"], placements={}, force_apply={"6.2": True},
                                        confirmed_requisites=["Решение специалиста"], sources=[]))
            if n in ("33", "34"):
                continue
            name = self.docs[n] = "ЗАМ№" + n + "_Данные_о_машинах.txt"
            paths["uploads"].mkdir(parents=True, exist_ok=True)
            content = ("Данные для " + n).encode()
            (paths["uploads"] / name).write_bytes(content)
            idx["files"][name] = dict(status="done", chunks=1, raw_sha=hashlib.sha256(content).hexdigest())
        paths["index_state"].write_text(json.dumps(idx), "utf-8")
        self.answers.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
        self.before = self.answers.read_bytes()
        self.original = copy.deepcopy(data)
        self.start_calls = []
        patch.setattr(B, "start_answers_background", self.spawn)
        patch.setattr(B, "_answer_pack", self.pack)

    def spawn(self, p, *, object_type, reask):
        self.start_calls.append((p, reask))
        return 429

    def pack(self, project, cfg, obj, pack, codes, callback, *, required_supplements):
        r, = pack
        assert required_supplements == {self.docs[r.number]}
        self.calls.append(r.number)
        return [dict(number=r.number, remark=r.text, answer="Ответ на основании новых данных.",
                     edit_shall="Уточнено.", edit_was="Исходный текст.", status="proposed",
                     edit_location="Том 6.2, раздел 3", sources=[], supplement_files=[self.docs[r.number]])]

    def rows(self):
        return {r["number"]: r for r in S.api_missing_docs({"project": self.p}, None)["items"]}

    def request(self, *numbers):
        rows = self.rows()
        return dict(project=self.p, action="start", numbers=list(numbers),
                    revisions={n: rows[n]["revision"] for n in numbers})

    def start(self, *numbers):
        result = S.api_reask({}, self.request(*numbers))
        assert result["pid"] == 429 and result["marked"] == len(numbers)
        self.job = result["job"]
        assert self.start_calls == [(self.p, self.job)]
        assert self.answers.read_bytes() == self.before

    def run(self):
        R.run(self.p, self.job)
        assert self.answers.read_bytes() == self.before

    def act(self, action="inspect", revision=None, number="31"):
        return S.api_reask({}, dict(project=self.p, action=action, number=number, revision=revision, job=self.job))


@pytest.mark.parametrize("number", ["31", "31.2", "32"])
def test_only_selected_and_explicit_choice_then_return_as_draft(case, number):
    case.start(number)
    case.run()
    assert case.calls == [number]
    assert case.rows()[number]["proposal"]["state"] == "ready"
    v = case.act(number=number)
    assert not v["problem"] and not v["restore"] and v["current"]["answer"] == "Требуется уточнение."
    assert v["option"]["answer"].startswith("Ответ на основании")
    assert case.answers.read_bytes() == case.before
    i = next(i for i, a in enumerate(case.original["answers"]) if a["number"] == number)
    old = case.original["answers"][i]
    case.act("choose", v["revision"], number)
    data = B.load_answers(case.p)
    a = data["answers"][i]
    assert a["status"] == "draft" and a["flags_stale"] and a["answer"] == v["option"]["answer"]
    assert a["edit_shall"] == "Уточнено." and not a.get("user_answer")
    assert not a.get("force_apply") and not a.get("confirmed_requisites")
    assert data["superseded_answers"] == [old]
    assert data["custom"] == "Прочее"
    assert all(r == case.original["answers"][j] for j, r in enumerate(data["answers"]) if j != i)
    with pytest.raises(ValueError):
        case.act("choose", v["revision"], number)
    view = case.act(number=number)
    assert view["restore"] and not view["problem"]
    assert view["option"]["edit_shall"] == old["edit_shall"]
    case.act("restore", view["revision"], number)
    back = B.load_answers(case.p)["answers"][i]
    assert back["status"] == "draft" and back["user_answer"] == old["user_answer"]
    assert back["edit_location"] == old["edit_location"] and back["edit_shall"] == old["edit_shall"]
    assert not back.get("confirmed_requisites") and not back.get("force_apply")
    assert case.rows()[number]["proposal"]["state"] == "restored"


@pytest.mark.parametrize("failure", ["placeholder", "exception", "missing", "different", "empty", "wrong_number"])
def test_no_loss_when_ai_fails_and_other_selected_can_finish(case, monkeypatch, failure):
    def fail(*args, **kwargs):
        pack = case.pack(*args, **kwargs)
        if pack[0]["number"] == "32":
            return pack
        if failure == "exception":
            raise RuntimeError("Обрыв")
        if failure == "placeholder":
            pack[0]["needs_ai"] = True
        if failure == "missing":
            pack[0]["supplement_files"] = []
        if failure == "different":
            pack[0]["remark"] = "Другой текст замечания"
        if failure == "empty":
            pack.clear()
        if failure == "wrong_number":
            pack[0]["number"] = "32"
        return pack

    monkeypatch.setattr(B, "_answer_pack", fail)
    case.start("31", "32")
    case.run()
    assert case.calls == ["31", "32"]
    assert case.rows()["31"]["proposal"]["state"] == "failed"
    assert case.rows()["32"]["proposal"]["state"] == "ready"
    with pytest.raises(ValueError):
        case.act()


def test_interrupted_job_keeps_all_unprocessed_cards(case, monkeypatch):
    case.start("31", "31.2", "32")
    monkeypatch.setattr(B, "_ans_stop_requested", lambda project: bool(case.calls))
    case.run()
    assert case.calls == ["31"]
    assert case.rows()["31"]["proposal"]["state"] == "ready"
    assert case.rows()["32"]["proposal"]["state"] == "stopped"
    assert B.read_answers_state(case.p)["status"] == "paused"


@pytest.mark.parametrize("reason", ["second_start", "changed_index", "placement", "multiple"])
def test_restore_text_even_after_later_events(case, monkeypatch, reason):
    phrase = "Проверенный специалистом абзац исходного тома."
    old = case.original["answers"][0]["edit_was"]
    if reason in ("placement", "multiple"):
        if reason == "multiple":
            data = B.load_answers(case.p)
            data["answers"][0]["target_volumes"] = ["6.1", "6.2"]
            B._save(case.p, data)
        B.accept_placement(case.p, "31", "6.2", phrase)
        case.before = case.answers.read_bytes()
    case.start("31")
    case.run()
    case.act("choose", case.act()["revision"])
    if reason == "second_start":
        monkeypatch.setattr(B, "start_answers_background", lambda *a, **k: 0)
        with pytest.raises(RuntimeError):
            S.api_reask({}, case.request("31"))
        row = case.rows()["31"]
        assert row["proposal"]["state"] == "failed"
        assert row["previous_job"] == case.job
    elif reason == "changed_index":
        case.files["index_state"].write_text("{}", "utf-8")
    v = case.act()
    assert v["restore"] and not v["problem"]
    case.act("restore", v["revision"])
    a = B.load_answers(case.p)["answers"][0]
    assert v["option"]["edit_was"] == a["edit_was"] == (phrase if reason == "placement" else old)
    assert not a["was_verified"] and not a.get("placements") and a["flags_stale"]
    assert a["status"] == "draft"


def test_restore_cannot_discard_later_expert_draft(case):
    case.start("31")
    case.run()
    case.act("choose", case.act()["revision"])
    stamp = case.act()["revision"]
    data = B.load_answers(case.p)
    data["answers"][0]["edit_shall"] = "Новая ручная редакция"
    B._save(case.p, data)
    assert case.act()["problem"]
    with pytest.raises(ValueError):
        case.act("restore", stamp)
    assert B.load_answers(case.p)["answers"][0]["edit_shall"] == "Новая ручная редакция"


def test_two_choices_preserve_route_back_after_automatic_checks(case):
    history = []
    for i in range(2):
        case.before = case.answers.read_bytes()
        case.start_calls.clear()
        case.start("31")
        history.append(case.job)
        case.run()
        case.act("choose", case.act()["revision"])
    for job in reversed(history):
        data = B.load_answers(case.p)
        data["answers"][0].update(flags_stale=False, was_verified=True, was_score=0.93)
        B._save(case.p, data)
        assert case.rows()["31"]["previous_job"] == job
        case.job = job
        v = case.act()
        assert v["restore"] and not v["problem"]
        case.act("restore", v["revision"])
    assert B.load_answers(case.p)["answers"][0]["user_answer"] == "Требуется уточнение."


def test_duplicate_number_with_spaces_is_ambiguous(case):
    data = B.load_answers(case.p)
    data["answers"].append(dict(data["answers"][0], number=" 31 "))
    B._save(case.p, data)
    with pytest.raises(ValueError, match="повторяется"):
        S.api_reask({}, case.request("31"))
    assert not case.start_calls


def test_detect_scheme_before_recording_context(case, monkeypatch):
    from pmoos.pipeline import volumes

    def persist(name):
        path = project_paths(name)["root"] / "pk_scheme.json"
        if not path.exists():
            path.write_text('{"volumes":{}}', "utf-8")

    monkeypatch.setattr(volumes, "use_project", persist)
    case.start("31")
    case.run()
    assert case.calls == ["31"] and not case.act()["problem"]


@pytest.mark.parametrize("key", ["edit_was", "edit_shall", "edit_location"])
def test_nested_verification_metadata_is_not_a_manual_change(key):
    a = {"volume_edits": {"6.2": {"edit_was": "А", "edit_shall": "Б", "edit_location": "В"}}}
    original = R._content_stamp(a)
    a["volume_edits"]["6.2"].update(was_verified=True, edit_was_unverified="")
    assert R._content_stamp(a) == original
    a["volume_edits"]["6.2"][key] += " новая редакция"
    assert R._content_stamp(a) != original


@pytest.mark.parametrize("change", ["document", "decision", "index", "revision", "job"])
def test_stale_review_and_forged_ids_do_not_replace_answer(case, change):
    case.start("31")
    case.run()
    view = case.act()
    if change == "document":
        (case.files["uploads"] / case.docs["31"]).write_text("Другие данные", "utf-8")
    if change == "decision":
        current = B.load_answers(case.p)
        current["answers"][0]["edit_shall"] = "Новая ручная правка"
        B._save(case.p, current)
    if change == "index":
        case.files["index_state"].write_text("{}", "utf-8")
    if change == "revision":
        view["revision"] = "не та редакция"
    if change == "job":
        case.job = "../answers"
    current = case.answers.read_bytes()
    with pytest.raises(ValueError):
        case.act("choose", view["revision"])
    assert case.answers.read_bytes() == current


def test_change_during_inference_keeps_specialist_edit(case, monkeypatch):
    def change(*args, **kwargs):
        current = B.load_answers(case.p)
        current["answers"][0]["edit_shall"] = "Новая ручная правка"
        B._save(case.p, current)
        return case.pack(*args, **kwargs)
    monkeypatch.setattr(B, "_answer_pack", change)
    case.start("31")
    R.run(case.p, case.job)
    assert B.load_answers(case.p)["answers"][0]["edit_shall"] == "Новая ручная правка"
    assert "candidate" not in R._read(case.p, case.job)["items"]["31"]


@pytest.mark.parametrize("why", ["empty", "duplicate", "stale", "no_doc", "busy", "bad_index", "no_start"])
def test_refuse_before_changing_decision(case, monkeypatch, why):
    req = case.request("31")
    if why == "empty":
        req["numbers"] = []
    elif why == "duplicate":
        req["numbers"].append("31")
    elif why == "stale":
        req["revisions"]["31"] = ""
    elif why == "no_doc":
        req = case.request("33")
    elif why == "busy":
        monkeypatch.setattr(B, "answers_running", lambda p: True)
    elif why == "bad_index":
        case.files["index_state"].write_text("{}", "utf-8")
    elif why == "no_start":
        monkeypatch.setattr(B, "start_answers_background", lambda *a, **k: 0)
    with pytest.raises((ValueError, RuntimeError)):
        S.api_reask({}, req)
    assert not case.start_calls and case.answers.read_bytes() == case.before
