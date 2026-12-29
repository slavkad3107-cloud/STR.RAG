"""Сохранённые редакции одного поля. Восстановление — обычная ручная правка."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from types import SimpleNamespace

import pytest

from app.gui import server
from pmoos.answer_fields import request_text
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as b
from pmoos.pipeline import input_recovery, request_history as hist
from pmoos.projects import register_project

P = "Учебный проект"
FIRST = "Оборудование\nПроверить срок\nРежим работы"
SECOND = FIRST.replace("Проверить срок", "Подтвердить число дней")
TASK = "Уточнить исходные условия"


def row(n, **kwargs):
    return {**dict(number=n, remark="Указать основания расчёта.", answer="Перечень представлен.",
                   attachments=["Описание", "Схема"], missing_data=FIRST, calc_task=TASK,
                   edit_was="Описание", edit_shall="Замена", status="accepted", sources=[],
                   edit_location="Том 6.1", target_volumes=["6.1"]), **kwargs}


@pytest.fixture(autouse=True)
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    register_project(P)
    b._save(P, dict(project=P, answers=[row("1"), row("2")]))


def data():
    return b.load_answers(P)


def current():
    return data()["answers"][0]


def body(n="1"):
    response = server.api_answers({"project": P}, {})
    a = next(a for a in response["answers"] if a["number"] == n)
    meta = response["recovery"]
    return dict(project=P, number=n, revision=a["revision"], sheet=meta["sheet"], scope=meta["scope"])


def view(args=None, **kw):
    return server.api_answer_requests({}, dict(args or body(), **kw))


def save(value, args=None, **other):
    return server.api_answer_edit({}, dict(args or body(), track_input=True, fields=dict(missing_data=value, **other)))


def store(**changes):
    d = data()
    d["answers"][0].update(changes)
    b._save(P, d)


def records():
    return next(iter(data()[hist.FIELD].values()))


def test_single_field_return_after_other_question_and_another_save():
    path = project_paths(P)["answers"]
    initial = path.read_bytes()
    assert view() == {"items": [], "current": FIRST}
    assert path.read_bytes() == initial
    middle = FIRST.replace("Проверить срок", "Промежуточный текст")
    save(middle)
    save(SECOND)
    save("Нужна схема", body("2"))
    latest = path.read_bytes()
    other = data()["answers"][1]
    result = view()
    assert len(result["items"]) == 2 and result["current"] == SECOND
    assert result["selected"]["text"] == middle
    assert view(selected=result["items"][1]["id"])["selected"]["text"] == FIRST
    assert path.read_bytes() == latest
    assert middle not in str(server.api_answers({"project": P}, {}))
    assert middle not in str(server.api_missing_docs({"project": P}, {}))
    assert middle not in str(data()["answers"])
    assert middle not in project_paths(P)["decisions"].read_text("utf8")
    keep = ("answer", "attachments", "calc_task", "edit_was", "edit_shall", "edit_location",
            "target_volumes", "sources", "ai_text")
    before = current()
    save(result["selected"]["text"])
    assert current()["missing_data"] == middle and current()["status"] == "draft"
    assert all(current().get(key) == before.get(key) for key in keep)
    assert current()["ai_text"]["missing_data"] == FIRST
    assert data()["answers"][1] == other
    assert view()["selected"]["text"] == SECOND
    assert len(view()["items"]) == 3 and len(view(body("2"))["items"]) == 1
    assert len(project_paths(P)["decisions"].read_text("utf8").splitlines()) == 4


@pytest.mark.parametrize("old", [None, "", [], {}, ["Запрос\nпо строкам", "", "Знак ; внутри"],
                                 {"Б": "Текст", "А": "Другой"}, ["Один", "Один"],
                                 "А\n\nБ", "А\r\nБ", "Описание\u00a0схемы", "<img src=x>", "Экран «№1»"])
def test_save_preserves_previous_raw_value_and_displays_only_request(old):
    store(missing_data=old)
    save(SECOND)
    assert records()[0]["value"] == old
    assert records()[0]["present"] is True
    entry = view()["selected"]
    assert entry["text"] == request_text(old)
    assert entry["structured"] is isinstance(old, (list, dict))
    save(entry["text"])
    assert request_text(current()["missing_data"]) == request_text(old)
    assert view()["selected"]["text"] == SECOND


def test_initial_absence_and_clear_are_different():
    d = data()
    del d["answers"][0]["missing_data"]
    b._save(P, d)
    save(FIRST)
    assert not records()[0]["present"] and records()[0]["value"] is None
    save("")
    save(SECOND)
    assert records()[2]["present"] and records()[2]["value"] == ""
    assert view()["selected"]["text"] == ""


@pytest.mark.parametrize("raw", [None, ["Текст", "Список"], {"Схема": "Старый вариант"}, [], "Запрос"])
def test_adjacent_change_does_not_replace_raw_request(raw):
    store(missing_data=raw)
    save(request_text(raw), edit_was="Соседняя правка")
    assert current()["missing_data"] == raw and hist.FIELD not in data()


@pytest.mark.parametrize("next_value", [FIRST, FIRST.replace("\n", "\r\n"), FIRST + " ",
                                         FIRST.replace(" ", "   "), FIRST.replace(" ", "\u00a0")])
def test_no_change(next_value):
    old = data()
    assert save(next_value)["unchanged"]
    assert data() == old


@pytest.mark.parametrize("value", [FIRST.replace("\n", " "), FIRST.replace("\n", "\n\n"),
                                   FIRST.replace(" ", "\n"), ""])
def test_line_boundaries_clear_approvals(value):
    store(force_apply={"6.1": True})
    save(value)
    assert not current().get("force_apply")
    assert current()["status"] == "draft" and view()["selected"]["text"] == FIRST
    assert records()[0]["value"] == FIRST


@pytest.mark.parametrize("field", ["number", "revision", "sheet", "scope", "project"])
@pytest.mark.parametrize("invalid", [False, "", None])
def test_requires_full_identity(field, invalid):
    saved = data()
    args = body()
    args[field] = invalid
    with pytest.raises(ValueError):
        view(args)
    del args[field]
    with pytest.raises(ValueError):
        view(args)
    assert saved == data()


def test_no_cross_card_and_no_client_changes():
    save(SECOND)
    token = view()["selected"]["id"]
    before = data()
    for injected in ({"action": "restore"}, {"value": "Ввод"}, {"selected": {}}, {"selected": "stale"}):
        with pytest.raises(ValueError):
            view(**injected)
    with pytest.raises(ValueError):
        view(body("2"), selected=token)
    with pytest.raises(ValueError):
        server.api_answer_edit({}, dict(body(), fields={hist.FIELD: {}}))
    assert before == data()


@pytest.mark.parametrize("change", [dict(remark="Новый вопрос"), dict(oos_volume="6.3"),
                                    dict(target_volumes=["6.2"]), dict(volume_edits={"6.3": {}})])
def test_wrong_context_hides_old_versions(change):
    save(SECOND)
    args = body()
    token = view()["selected"]["id"]
    store(**change)
    assert view()["items"] == []
    with pytest.raises(ValueError):
        view(args, selected=token)
    with pytest.raises(ValueError):
        view(selected=token)
    assert records()[0]["value"] == FIRST


def test_changed_sheet_and_new_scope_hide_versions(monkeypatch):
    save(SECOND)
    args = body()
    sheet = project_paths(P)["remarks_dir"]
    sheet.mkdir(exist_ok=True, parents=True)
    (sheet / "Замечания.docx").write_bytes(b"other")
    with pytest.raises(ValueError):
        view(args)
    assert view()["items"] == []
    monkeypatch.setattr(input_recovery, "_sheet", lambda *a: (args["sheet"], True))
    assert view()["selected"]["text"] == FIRST
    monkeypatch.setattr(input_recovery, "scope", lambda p: "different")
    assert view()["items"] == []
    with pytest.raises(ValueError):
        view(args)



@pytest.mark.parametrize("part", [True, False])
def test_same_sheet_registered_after_manual_edit_and_background_merge(part):
    from pmoos.pipeline.remark_review import _file_id
    folder = project_paths(P)["remarks_dir"]
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / "Замечания.docx"
    file.write_bytes(b"same")
    save(SECOND)
    previous = deepcopy(data())
    items = {a["number"]: a for a in previous["answers"]}
    remarks = [SimpleNamespace(number=n, text=a["remark"]) for n, a in items.items()]
    b._save_merged(P, remarks, deepcopy(items), {}, "линейный", partial=part,
                   initial=items, remarks_file=_file_id(file))
    assert view()["selected"]["text"] == FIRST
    assert data()[hist.FIELD] == previous[hist.FIELD]
    file.write_bytes(b"else")
    with pytest.raises(ValueError):
        view()
    with pytest.raises(ValueError):
        save(FIRST)
    assert data()[hist.FIELD] == previous[hist.FIELD]


def test_volume_detail_for_same_target_does_not_change_context():
    save(SECOND)
    save("Проверить новый документ", volume_edits={"6.1": {"edit_shall": "Уточнено."}})
    assert len(view()["items"]) == 2
    assert view()["selected"]["text"] == SECOND


def test_same_set_of_volume_details_but_new_target():
    store(volume_edits={"6.1": {}, "6.2": {}})
    save(SECOND)
    store(target_volumes=["6.2"])
    assert view()["items"] == []


@pytest.mark.parametrize("bad", [None, {"value": "Восстановить без проверки"}, "Вместо списка", [],
                                 {"a" * 64: "не список"}, {"a" * 64: []}, {"кратко": [{}]}])
def test_unknown_format_does_not_allow_overwrite(bad):
    save(SECOND)
    d = data()
    d[hist.FIELD] = bad
    b._save(P, d)
    old = data()
    with pytest.raises(ValueError):
        view()
    with pytest.raises(ValueError):
        save("Третья правка")
    assert data() == old
    save(SECOND, edit_location="Том 6.1 п. 2")
    assert data()[hist.FIELD] == bad


@pytest.mark.parametrize("field,value", [("value", "Другой текст"), ("at", "Сейчас"), ("id", "123"), ("present", 1)])
def test_bad_entry(field, value):
    save(SECOND)
    d = data()
    next(iter(d[hist.FIELD].values()))[0][field] = value
    b._save(P, d)
    with pytest.raises(ValueError):
        view()
    with pytest.raises(ValueError):
        save("Третья правка")
    assert data() == d


def test_limit_and_write_failure_leave_both_intact(monkeypatch):
    save(SECOND)
    before = data()
    with monkeypatch.context() as m:
        m.setattr(hist, "LIMIT", len(hist._encode(records())) + 1)
        with pytest.raises(ValueError, match="2 МБ"):
            save(FIRST)
    assert data() == before

    def fail(source, target):
        if target == project_paths(P)["answers"]:
            raise OSError("Запись прервана")
        return original(source, target)

    original = b._replace_atomic
    monkeypatch.setattr(b, "_replace_atomic", fail)
    with pytest.raises(OSError):
        save("Третья правка")
    assert data() == before


def test_no_change_if_input_generation_damaged():
    args = body()
    folder = project_paths(P)["root"].parents[1] / "_answer_input"
    folder.mkdir(exist_ok=True)
    (folder / "generation").write_text("?", "ascii")
    before = data()
    with pytest.raises(ValueError, match="Скопируйте ввод"):
        b.edit_answer(P, "1", dict(missing_data=SECOND))
    with pytest.raises(ValueError):
        view(args)
    assert "Скопируйте ввод" in server.api_answers({"project": P}, {})["recovery"]["warning"]
    assert before == data()


def test_save_before_decision_log_failure_preserves_history(monkeypatch):
    from pathlib import Path
    orig = Path.open
    decisions = project_paths(P)["decisions"]

    def fail(path, *args, **kw):
        if path == decisions and args and args[0] == "a":
            raise OSError("Отказ журнала")
        return orig(path, *args, **kw)

    args = body()
    with monkeypatch.context() as m:
        m.setattr(Path, "open", fail)
        response = save(SECOND, args)
        assert response["ok"] and "журнал решений" in response["warnings"][0]
        assert response["saved_revision"] == body()["revision"]
    assert current()["missing_data"] == SECOND and view()["selected"]["text"] == FIRST
    with pytest.raises(ValueError):
        save(SECOND, args)
    assert len(records()) == 1


@pytest.mark.parametrize("cut", ["last", "context", "history", "reference", "another"])
def test_truncated_history_does_not_offer_an_older_request(cut):
    save(SECOND)
    save("Третий запрос")
    save("Четвёртый запрос")
    d = data()
    key = next(iter(d[hist.FIELD]))
    if cut == "last":
        d[hist.FIELD][key].pop()
    elif cut == "context":
        del d[hist.FIELD][key]
    elif cut == "history":
        del d[hist.FIELD]
    elif cut == "another":
        d["answers"][0]["request_revision"]["last"] = "0" * 64
    else:
        d["answers"][0]["request_revision"] = None
    b._save(P, d)
    with pytest.raises(ValueError, match="историю"):
        view()
    with pytest.raises(ValueError, match="историю"):
        save("Пятый запрос")
    assert data() == d


def test_stale_edit_after_two_changes_even_in_the_same_second(monkeypatch):
    from datetime import datetime

    class Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 1, 1, 12, 0, 0, tzinfo=tz)

    monkeypatch.setattr(b, "datetime", Fixed)
    monkeypatch.setattr(hist, "datetime", Fixed)
    save(SECOND)
    args = body()
    save(FIRST)
    save(SECOND)
    assert args["revision"] != body()["revision"]
    with pytest.raises(ValueError):
        save("Запоздалая запись", args)
    with pytest.raises(ValueError):
        view(args)
    assert len(records()) == 3 and len({r["id"] for r in records()}) == 3


def test_concurrent_submission_preserves_one_history_item():
    args = body()

    def attempt(text):
        try:
            save(text, args)
        except ValueError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, [SECOND, "Другой запрос"])) == 1
    assert len(records()) == 1 and view()["selected"]["text"] == FIRST


def test_reask_choose_and_restore_keep_request_chain(monkeypatch):
    from pathlib import Path
    import runpy
    case = runpy.run_path(str(Path(__file__).with_name("test_v074_reask.py")))["Review"](monkeypatch)
    d = b.load_answers(case.p)
    d["answers"][0]["missing_data"] = FIRST
    b._save(case.p, d)
    b.edit_answer(case.p, "31", dict(missing_data=SECOND), renew_approval=True)
    case.before = case.answers.read_bytes()
    case.start("31")
    case.run()
    case.act("choose", case.act()["revision"])
    chosen = b.load_answers(case.p)
    assert hist.preview(case.p, chosen, chosen["answers"][0])["selected"]["text"] == SECOND
    case.act("restore", case.act()["revision"])
    restored = b.load_answers(case.p)
    assert restored["answers"][0]["missing_data"] == SECOND
    review = hist.preview(case.p, restored, restored["answers"][0])
    assert len(review["items"]) == 3 and review["selected"]["text"] == ""


def test_complete_reset_does_not_resurrect_history():
    save(SECOND)
    b.reset_answers(P)
    assert hist.FIELD not in data()
    b._save(P, dict(project=P, answers=[row("1")]))
    assert view()["items"] == []
