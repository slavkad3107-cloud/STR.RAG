"""Предложения из индекса принадлежат конкретной карточке и не меняют её до выбора."""
import runpy
from pathlib import Path

import pytest

from app.gui import server
from pmoos.output import source_lookup, source_review
from pmoos.pipeline import block1_answers as block

helper = runpy.run_path(str(Path(__file__).with_name("test_v072_selection.py")))
case, start, saved, card = (helper[name] for name in ("case", "start", "saved", "card"))
QUERY = "Высота источника"


def call(body, **kw):
    return server.api_source_review({}, {**body, **kw})


def search(body, **kw):
    return call(body, **dict(dict(action="lookup", query=QUERY, mode="text"), **kw))


def proposal(case, **kw):
    body = start(case, **dict(dict(retrieved_sources=[]), **kw))
    before = (case.root / "answers.json").read_bytes()
    hit, = search(body)["items"]
    assert hit["file"] == case.file and hit["loc"] == "стр. 1" and "12,5" in hit["snippet"]
    body.update(ordinal=hit["ordinal"], lookup=hit["key"], pool="found")
    view = call(body, action="inspect_found")
    assert view["verified"] and view["found"]
    option, = [v for v in view["options"] if v["key"]]
    assert (case.root / "answers.json").read_bytes() == before
    return dict(body, action="add_found", stamp=view["stamp"], choice=option["key"],
                note="Сверены единицы и строка таблицы.")


@pytest.mark.parametrize("old", [False, True])
def test_add_only_requested_fragment(case, old):
    already = [case.other] if old else []
    body = proposal(case, retrieved_sources=already, force_apply={"*": True})
    assert call(body, file="Чужой.pdf", snippet="Подмена")["status"] == "draft"
    row = saved(case)
    assert row["flags_stale"] and row["status"] == "draft"
    assert row["retrieved_sources"][:-1] == already
    assert row["sources"][0]["attribution"] == "specialist"
    assert row["sources"][0]["file"] == case.file
    assert "12,5" in row["sources"][0]["snippet"]
    assert row["source_history"][-1]["lookup"] == "text"
    assert row["source_history"][-1]["found_ordinal"] == len(already)
    assert not row["source_issues"] and not row.get("force_apply")
    assert source_review._latest_sources(dict(row, flags_stale=False), "7") == row["sources"]
    assert search(card(case))["items"][0]["used"]
    with pytest.raises(ValueError):
        call(body)


@pytest.mark.parametrize("change", [
    {"lookup": ""}, {"lookup": None}, {"lookup": 1}, {"lookup": ["не ключ"]},
    {"ordinal": True}, {"ordinal": -1}, {"ordinal": 1}, {"ordinal": "0"},
    {"revision": "другая"}, {"stamp": "другая"}, {"choice": "другой"},
    {"action": "apply"}, {"number": "8"}, {"note": "  "},
])
def test_invalid_or_expired_proposal_never_writes(case, change):
    body = proposal(case)
    before = saved(case)
    with pytest.raises((ValueError, KeyError)):
        call(body, **change)
    assert saved(case) == before


@pytest.mark.parametrize("change", ["expired", "same_name_new_text", "other_project", "other_number", "answer"])
def test_scoped_to_project_index_and_card(case, monkeypatch, change):
    body = proposal(case)
    row = saved(case)
    if change == "expired":
        monkeypatch.setattr(source_lookup, "monotonic", lambda: float("inf"))
    if change == "same_name_new_text":
        case.corpus.texts[0] = "Место изменилось."
        case.save()
    if change == "answer":
        block._save(case.project, {"answers": [dict(row, answer="Обновлено")]})
    if change in ("other_project", "other_number"):
        other = {"project": "Здание"} if change == "other_project" else {"number": "8"}
        with pytest.raises(ValueError):
            source_lookup.candidate(row, dict(body, **other), body["ordinal"])
        return
    before = (case.root / "answers.json").read_bytes()
    with pytest.raises(ValueError):
        call(body)
    assert before == (case.root / "answers.json").read_bytes()


@pytest.mark.parametrize("params", [dict(mode="нет"), dict(query=""), dict(query="."), dict(query=[]),
                                    dict(query="а"*161), dict(mode="letters"), dict(mode="letters",query="скрытый")])
def test_bad_query_never_updates_anything(case, params):
    body = start(case)
    before = saved(case)
    with pytest.raises(ValueError):
        search(body, **params)
    assert saved(case) == before


@pytest.mark.parametrize("fields", [
    {"target_volumes": ["6.1"]}, {"source_target_files": ["Том 6.1.pdf"]},
    {"volume_edits": {"6.1": {"edit_shall": "Заменить"}}},
    {"sources": [{"file": "Том 6.1.pdf", "tag": "ТОМ-АДРЕСАТ 6.1"}]},
])
def test_no_confirmation_by_target(case, fields):
    assert search(start(case, **fields))["items"] == []


def test_preview_page_is_scoped_to_same_verified_hit(case, monkeypatch):
    body = proposal(case)
    before = saved(case)
    calls = []
    def read(project, name, sha, page, **kwargs):
        calls.append((project, name, sha, page))
        return {"ok": True}
    monkeypatch.setattr("pmoos.output.source_page.read_page", read)
    assert server.api_source_page(dict(body, ordinal="0", page="1"), b"") == {"ok": True}
    for params in ({"pool": ""}, {"lookup": "нет"}, {"ordinal": "1"}):
        with pytest.raises(ValueError):
            server.api_source_page(dict(body, **params), b"")
    assert calls == [(case.project, case.file, case.sha, 1)]
    assert saved(case) == before



def test_target_read_only_even_if_browser_requests_addition(case):
    body = start(case, target_volumes=["6.1"], retrieved_sources=[])
    before = saved(case)
    result = search(body, mode="target")
    assert result["preview_only"]
    item, = result["items"]
    assert item["file"] == case.file
    body.update(lookup=item["key"], ordinal=item["ordinal"], pool="found")
    view = call(body, action="inspect_found")
    assert view["verified"] and view["options"]
    assert not any(v["key"] for v in view["options"])
    with pytest.raises(ValueError, match="только просмотреть"):
        call(body, action="add_found", mode="text", choice="выбор", stamp=view["stamp"], note="Том проверен")
    assert saved(case) == before


def test_unknown_target_is_not_a_project_wide_search(case):
    body = start(case, target_volumes=["9.3"])
    with pytest.raises(ValueError, match="не найден"):
        search(body, mode="target")



@pytest.mark.parametrize("file", ["cache", "upload", "signatures"])
def test_inputs_changed_while_inspecting(case, monkeypatch, file):
    if file == "upload":
        case.upload.parent.mkdir(exist_ok=True, parents=True)
        case.upload.write_bytes(case.raw)
    body = proposal(case)
    before = (case.root / "answers.json").read_bytes()
    inspect = source_review.inspect
    def changed(*args, **kwargs):
        result = inspect(*args, **kwargs)
        getattr(case, file).write_bytes(b"updated")
        return result
    monkeypatch.setattr(source_review, "inspect", changed)
    with pytest.raises(ValueError):
        call(body)
    assert (case.root / "answers.json").read_bytes() == before


def test_old_location_without_target_list(case):
    body = start(case, edit_location="Том 6.1, раздел 3", target_volumes=[])
    assert not search(body)["items"]
    assert search(body, mode="target")["items"]
    view = call(body, action="inspect_found")
    assert view["verified"] and "исправляемый" in view["warning"]
    assert not any(o["key"] for o in view["options"])


def test_same_title_in_other_volume(case):
    from pmoos.pipeline import source_scope
    from pmoos.pipeline.source_context import current_issues
    row = dict(edit_location="Том 2.6", remark="Уточнить таблицу 8.7 для участка В")
    nearby = dict(file="Том 2.5.pdf", snippet="Таблица 8.7", attribution="specialist")
    assert "другом томе" in source_scope.reason(row, nearby)
    assert current_issues(dict(row, sources=[nearby]))
    assert "Участок" in source_scope.reason(row, nearby, "Участок А. Таблица 8.7")
    assert not source_scope.reason(row, dict(nearby, file="Расчёт.pdf"), "Участок В. Таблица 8.7")
    assert not source_scope.reason(row, dict(nearby, file="Том 5.2.pdf"))
    assert not source_scope.reason(row, dict(nearby, snippet="Сведения приведены в ведомости."))


def test_target_paths_and_legacy_placeholder():
    from pmoos.pipeline.source_scope import targets
    a, b = "Объект/Расчёт.pdf", "Приложения/Расчёт.pdf"
    assert targets({"source_target_files": [a]}, [a, b]) == {a}
    assert targets({"source_target_files": ["Расчёт.pdf"]}, [a]) == {a}
    assert not targets({"volume_edits": {"8.3": {"edit_was": "раньше"}}}, ["Том 8.3.pdf"])


@pytest.mark.parametrize("heading,ok", [
    ("Участок А", False),
    ("Участок Б", True),
    ("Участок А Таблица 3.32 Шум Участок Б", True),
    ("Участок Б Таблица 3.32 Шум Участок А", False),
    ("Участок А Таблица 3.33 Высота Участок Б", False),
])
def test_local_table_heading_and_same_number(heading, ok):
    from pmoos.pipeline.source_scope import with_context
    answer = dict(remark="Для участка Б сверить таблицу 3.33", edit_location="том 6.2")
    source = dict(file="Том 6.1.pdf", snippet="Таблица 3.33 Высота", attribution="specialist",
                  loc="стр. 1", chunk_id="f", chunk_index=1)
    document = ({"стр. 1": [("f", heading + " " + source["snippet"], {"chunk_index": 1})]},)
    assert bool(with_context(answer, source, document)) is not ok


def test_repeated_selection_checks_all_candidates_and_old_archive(case):
    from pmoos.ingest.chunking import deterministic_id
    from pmoos.output import issue_sources
    for i, area in enumerate("БАБ"):
        loc = f"стр. {i+1}"
        text = f"Участок {area}. " + case.source["snippet"]
        case.corpus.texts[i] = text
        case.corpus.payloads[i].update(text=text, loc=loc, page_number=i+1, is_table=False)
        case.corpus.ids[i] = deterministic_id(case.file, loc, str(i), text)
    case.save()
    body = start(case, remark="Сверить высоту для участка Б.")
    initial = call(body, action="inspect_found")
    option, = [v for v in initial["options"] if v["key"]]
    call(body, action="add_found", choice=option["key"], note="Сверено.", stamp=initial["stamp"])
    after = card(case)
    view = call(after, action="inspect")
    current, wrong, valid = view["options"]
    assert current["loc"] == "стр. 1"
    assert wrong["loc"] == "стр. 2" and not wrong["key"] and "Участок" in wrong["kind"]
    assert valid["loc"] == "стр. 3" and valid["key"]
    call(after, action="apply", choice=valid["key"], note="Повторно сверено.", stamp=view["stamp"])
    row = dict(saved(case), flags_stale=False)
    assert not source_review.current_source_problems(case.project, [row])
    bad = dict(row["sources"][0], loc="стр. 2", chunk_index=1, page_number=2, chunk_id=case.corpus.ids[1])
    row["sources"][0] = bad
    row["source_history"][-1].update(replacement=bad, new_loc=bad["loc"])
    assert "Участок" in source_review.current_source_problems(case.project, [row])["7"]
    old, = issue_sources.inspect_sources(case.project, [row], case.index, set())["7"]
    assert not old["verified"] and not old["proof"] and "Участок" in old["reason"]
    row.pop("source_history")
    bad.pop("attribution")
    for has_id in (True, False):
        if not has_id:
            bad.pop("chunk_index")
            bad.pop("chunk_id")
        assert "Участок" in source_review.current_source_problems(case.project, [row])["7"]
        row["sources"] = [dict(case.source)]
        assert not source_review.current_source_problems(case.project, [row])
        row["sources"] = [bad]
