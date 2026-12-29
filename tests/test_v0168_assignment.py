"""Тома правки, исходные положения и основания должны проверяться раздельно."""
import json

import pytest

from app.gui import server
from pmoos.config import Config
from pmoos.output import source_review
from pmoos.paths import project_paths
from pmoos.pipeline import (block1_answers as b, legacy_destination, reask, source_scope,
                            volume_assignment as assignment, volumes)
from pmoos.projects import create_project

P = "Проверка комплекта"
BOOKS = {f"8.{i}": f"Раздел ООС том 8.{i}.pdf" for i in range(1, 4)}
REMARK = "Проверить перечень оборудования. Том 8.2, таблица 7.24."
QUOTE = "Таблица 7.24. Условия производства работ и перечень оборудования."


@pytest.mark.parametrize("line", [
    "Тома 8.1, 8.2 и 8.3.", "Тома 8.1–8.3.", "Тома 8.1/8.2/8.3.",
    "Том 8.1, том 8.2 и том 8.3.", "Тома 8.1 — 8.3.",
])
@pytest.mark.parametrize("count", [1, 2, 3])
def test_partial_list(line, count):
    subset = dict(list(BOOKS.items())[:count])
    plan = assignment.resolve(line + " Основание: Раздел 5, том 5.2.", subset)
    assert plan.required == list(BOOKS)
    assert plan.available == list(subset)
    assert plan.missing == list(BOOKS)[count:]
    assert plan.references == ["5.2"]
    assert bool(plan.problem) == (count != 3)


@pytest.mark.parametrize("line", ["Том 8.1 не править.", "Не изменять том 8.1.",
                                  "Сверить с томом 8.1.", "См. также том 8.1.",
                                  "Основание: том 8.1.", "По данным тома 8.1."])
def test_reference_does_not_replace_destination(line):
    text = REMARK + " " + line
    assert volumes.target_volumes(text, BOOKS) == ["8.2"]
    assert not volumes.target_volumes(text, {"8.1": BOOKS["8.1"]})
    assert "8.2" not in volumes.ref_volumes(text, {"8.1": BOOKS["8.1"]})


@pytest.mark.parametrize("line", ["томов 8.1 и 8.3", "тома 8.1 и тома 8.3", "томов 8.1/8.3"])
def test_reference_list(line):
    text = "По данным " + line + " проверить отметку."
    plan = assignment.resolve(text, BOOKS)
    assert plan.available == ["8.2"] and plan.references == ["8.1", "8.3"]
    assert assignment.required_references(text, plan.references) == plan.references


def test_exclusion_and_repeated_address():
    assert assignment.resolve("Тома 8.1 и 8.3 не править.", BOOKS).available == ["8.2"]
    assert assignment.resolve("Том 8.2. См. также том 8.2.", BOOKS).available == ["8.2"]
    text = "Том 8.2. Основание: тома 3.1–3.3."
    plan = assignment.resolve(text, BOOKS)
    assert assignment.required_references(text, plan.references) == ["3.1", "3.2", "3.3"]


def test_project_complex_from_title_only(monkeypatch):
    scheme = {"8.2": "1", "8.1": "2"}
    monkeypatch.setattr(volumes, "pk_of", lambda t, p: scheme.get(t))
    assert volumes.target_volumes("II пусковой комплекс. По данным тома 5.4.", BOOKS) == ["8.1"]
    assert volumes.target_volumes("Все подразделы", BOOKS) == list(BOOKS)
    plan = assignment.resolve("Том 8.2. II пусковой комплекс.", BOOKS)
    assert plan.available == ["8.2"] and "пусковой" in plan.problem
    blank = assignment.resolve("III пусковой комплекс.", BOOKS)
    assert not blank.available and blank.problem
    empty = assignment.resolve("II пусковой комплекс.", {})
    assert not empty.available and "пускового комплекса" in empty.problem


@pytest.mark.parametrize("other", ["8.1", "8.3"])
@pytest.mark.parametrize("attribution", ["quote", "fragment", ""])
def test_neighbour_is_not_a_proof(other, attribution):
    source = dict(file=BOOKS[other], snippet=QUOTE, attribution=attribution)
    row = dict(remark=REMARK, sources=[source], target_volumes=["8.2"])
    assert source_scope.scope_required(row)
    assert "другом томе" in source_scope.reason(row, source, legacy=True)
    assert not source_scope.reason(row, dict(source, file=BOOKS["8.2"]), legacy=True)
    assert not source_scope.reason(row, dict(source, file="ПОС том 5.1.pdf"), legacy=True)
    assert not source_scope.reason(dict(row, target_volumes=["8.2", other]), source, legacy=True)
    part = dict(row, remark=REMARK + " Участок 1.")
    assert not source_scope.reason(part, source, context="Участок 1. " + QUOTE, legacy=True)
    assert source_scope.reason(part, source, context="Участок 2. " + QUOTE, legacy=True)


def setup_catalog(books):
    create_project(P)
    rows = {name: dict(status="done", chunks=1, section="OOS") for name in books.values()}
    data = dict(files=rows, status="done")
    project_paths(P)["index_state"].write_text(json.dumps(data, ensure_ascii=False), "utf-8")


@pytest.mark.parametrize("targets", [[], ["8.1"], ["8.2"], ["8.1", "8.2"]])
def test_recheck_previous_assignment(targets):
    setup_catalog({"8.1": BOOKS["8.1"]})
    row = dict(number="7", remark=REMARK, status="accepted", answer="Состав уточнён.",
               target_volumes=targets, oos_volume=BOOKS["8.1"])
    b._save(P, dict(project=P, answers=[row]))
    path = project_paths(P)["answers"]
    before = path.read_bytes()
    item, = server.api_answers(dict(project=P), {})["answers"]
    assert "8.2" in item["volume_problem"] and item["pending_reason"]
    task, = server.api_missing_docs(dict(project=P), {})["items"]
    assert task["pending_reason"] == item["pending_reason"]
    assert task["revision"] == reask.revision(row, [])
    assert "8.2" in source_review.current_source_problems(P, [row])["7"]
    with pytest.raises(ValueError):
        server.api_decide({}, dict(project=P, numbers=["7"], status="accepted", revision=item["revision"]))
    assert path.read_bytes() == before


def test_reask_does_not_move_a_draft_across_books():
    candidate = dict(number="7", remark=REMARK, target_volumes=["8.2"], answer=QUOTE)
    old = dict(candidate, destination_choice={"targets": ["8.1"]}, target_volumes=["8.1"])
    item = dict(candidate=candidate, before=old)
    with pytest.raises(ValueError, match="других томов"):
        reask._validate("7", item, candidate)
    assert reask._draft(item, True)["status"] == "draft"


@pytest.mark.parametrize("status", ["proposed", "edited", "accepted"])
def test_old_mismatch_needs_review(status):
    row = dict(number="7", remark=REMARK, status=status, answer=QUOTE, target_volumes=["8.1"])
    assert "8.2" in legacy_destination.conflict(row)
    assert not legacy_destination.conflict(dict(row, target_volumes=["8.2"]))


@pytest.mark.parametrize("text", ["Высота ИЗА 12,7 м.", "Высота источника 7 м.", "Количество ИЗА 8.",
                                  "Количество ИЗА 8 шт.", "Число источников 12."])
def test_value_needs_independent_proof(text):
    from pmoos.pipeline import source_context as sc
    row = dict(answer=text, remark=REMARK, sources=[dict(file=BOOKS["8.2"], snippet=text)])
    assert any("исправляемом томе" in s for s in sc.current_issues(row))
    row["sources"][0]["file"] = "ПОС том 5.2.pdf"
    assert not sc.current_issues(row)


def test_identifier_is_not_a_height():
    from pmoos.pipeline import source_context as sc
    text = "Сведения об ИЗА 6001 представлены."
    row = dict(answer=text, remark=REMARK, sources=[dict(file=BOOKS["8.2"], snippet=text)])
    assert not sc.current_issues(row)


@pytest.mark.parametrize("bad", [dict(chunks=0), dict(status="pending"), dict(status="failed"),
                                 dict(error="ошибка обработки")])
def test_unready_book_is_not_available(bad):
    setup_catalog(BOOKS)
    p = project_paths(P)["index_state"]
    data = json.loads(p.read_bytes())
    data["files"][BOOKS["8.2"]].update(bad)
    p.write_text(json.dumps(data), "utf-8")
    a = dict(number="7", remark=REMARK, target_volumes=["8.2"], answer=QUOTE)
    assert "8.2" not in volumes.oos_volumes(P)
    assert "8.2" in assignment.availability(P, [a])["7"]


def test_new_catalog_and_old_solution():
    setup_catalog(BOOKS)
    a = dict(number="7", remark=REMARK, target_volumes=[], answer="", needs_ai=True, status="proposed",
             missing_volumes=["8.2"], required_volumes=["8.2"], volume_problem="загрузить том 8.2")
    b._save(P, dict(project=P, answers=[a]))
    before = project_paths(P)["answers"].read_bytes()
    item, = server.api_answers(dict(project=P), {})["answers"]
    assert item["books_restored"] and not item["missing_volumes"]
    assert "загрузить" not in item["volume_problem"]
    task, = server.api_missing_docs(dict(project=P), {})["items"]
    assert task["pending_reason"] == item["volume_problem"]
    assert project_paths(P)["answers"].read_bytes() == before


def test_batch_keeps_order_and_skips_failed_assignments(monkeypatch):
    setup_catalog(BOOKS)
    cfg = Config({"memory": {"enabled": False}, "ai": {"local_only": True}})
    list_of_remarks = ["Том 8.2.", "Тома 8.4 и 8.5.", "Том 8.3."]
    plans = {i: assignment.resolve(r, BOOKS) for i, r in enumerate(list_of_remarks)}
    query = dict(hits_per=[[], [], []], tv_by_idx={i: p.available for i, p in plans.items()},
                 vol_hits_by_idx={}, oos_map=BOOKS, oos_files=set(BOOKS.values()),
                 oos_by_num={}, passport="", assignments=plans)
    monkeypatch.setattr(b, "collect_context_hits", lambda *args: query)
    sent = []

    def send(cfg, jobs, processor, **kw):
        sent.extend(jobs)
        return [dict(ok=True, result=processor(json.dumps(dict(answer=t)))) for t in ("первый", "третий")]

    monkeypatch.setattr(b, "batch_chat", send)
    items = [b.Remark(str(i+1), r) for i, r in enumerate(list_of_remarks)]
    rows = b._answer_pack(P, cfg, "linear", items, ["OOS"])
    assert [a["answer"] for a in rows] == ["первый", "", "третий"]
    assert rows[1]["missing_volumes"] == ["8.4", "8.5"] and rows[1]["needs_ai"]
    assert not rows[1].get("error") and not b.generation_notice(rows[1])
    assert len(sent) == 2 and list_of_remarks[1] not in str(sent)
    sent.clear()
    query.update(assignments={0: plans[1]}, hits_per=[[]], tv_by_idx={0: []})
    row, = b._answer_pack(P, cfg, "linear", [items[1]], ["OOS"])
    assert row["volume_problem"] and not sent
