"""Изолированная проверка приостановки примеров и обучения графа."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos import memory
from pmoos.graph import knowledge
from pmoos.output import source_review
from pmoos.pipeline import block1_answers as answers


review = runpy.run_path(str(Path(__file__).with_name("test_v069_review.py")))
case = review["case"]
PROJECT = "Испытание"
QUERY = "Уточнить площадь застройки"
OFFLINE = {"memory.semantic": False}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def row(n=7, status="accepted", **changes):
    return {**dict(number=str(n), remark="Проверить площадь застройки участка",
                   answer="Уточнённая площадь участка.", status=status), **changes}


def save(*rows):
    answers._save(PROJECT, {"answers": list(rows)})


def examples(query=QUERY):
    return memory.fewshot_block(query, exclude_project="Соседний проект", cfg=OFFLINE)


def test_source_review_apply_removes_example_from_other_projects(case):
    # Изначально решение действительно. Прежняя заготовка начинала со
    # страницы 2 вместо 1, такую запись запрещено использовать уже до правки.
    case.answers[0].update(status="accepted", remark="Проверить площадь застройки участка",
                           answer="Высота 12,5 м.")
    answers._save(case.project, dict(answers=case.answers[:1]))
    assert memory.record_accepted(case.project) == 1
    assert "Высота 12,5 м." in examples()
    body = review["start"](case, remark="Проверить площадь застройки участка")
    assert not examples()
    server.api_source_review({}, review["choice"](body))
    assert review["saved"](case)["status"] == "draft"
    assert not examples()  # Ещё до нового запуска обучения.
    assert memory.record_accepted(case.project) == 0
    assert memory.kb_size() == 0 and not examples() and memory.list_kb(False) == []
    entry, = memory.list_kb()
    assert entry["suspended"] and not entry.get("retracted")
    memory._invalidate_cache()
    assert not examples()


@pytest.mark.parametrize("change", [
    dict(status="draft"), dict(status="proposed"), dict(status="rejected"), dict(status="unknown"),
    dict(flags_stale=True), dict(needs_ai=True), dict(checks_failed=["таблица"]),
    dict(source_history=[]), dict(error="сбой"),
])
def test_suspension_only_affects_one_project_and_number(change):
    save(row(), row(8, answer="Другой номер."))
    assert memory.record_accepted(PROJECT) == 2
    memory.record_one(project="Другой объект", number=7, remark=row()["remark"], answer="Чужой номер.")
    save(row(**change), row(8, answer="Другой номер."))
    assert memory.kb_size() == 2
    assert {(r["project"], r["number"]) for r in memory.list_kb(False)} == {
        (PROJECT, "8"), ("Другой объект", "7")}
    assert row()["answer"] not in examples()
    assert not memory.record_one(project=PROJECT, number=7, remark=row()["remark"], answer="Поздняя запись.")
    save(row(status="edited", user_answer="Новый текст специалиста."), row(8, answer="Другой номер."))
    assert memory.kb_size() == 3
    current, = [r for r in memory.list_kb(False) if r["project"] == PROJECT and r["number"] == "7"]
    assert current["answer"] == "Новый текст специалиста." and not current.get("suspended")


def test_manual_retraction_is_independent_of_reapproval_and_undo():
    save(row())
    assert memory.record_accepted(PROJECT) == 1 and memory.retract(PROJECT, 7)
    save(row(status="proposed"))
    r, = memory.list_kb()
    assert r["retracted"] and r["suspended"]
    save(row(status="edited", user_answer="Ответ после повторной сверки."))
    assert memory.record_accepted(PROJECT) == 0
    r, = memory.list_kb()
    assert r["retracted"] and not r.get("suspended") and not examples()
    save(row(status="draft"))
    assert memory.unretract(PROJECT, "7") and not examples()
    save(row())
    assert row()["answer"] in examples()


def test_deleted_or_ambiguous_decision_cannot_serve_as_an_example():
    save(row())
    memory.record_accepted(PROJECT)
    save()
    assert not examples()
    save(row(), row(status="draft"))
    with pytest.raises(ValueError, match="Повторяющиеся"):
        memory.record_accepted(PROJECT)
    assert not examples() and len(memory.list_kb()) == 1
    save(row())
    assert examples()


def test_old_draft_loaded_without_save_also_suspends_example(monkeypatch):
    memory.record_many(PROJECT, [row()])
    monkeypatch.setattr(answers, "load_answers", lambda p: {"answers": [row(status="draft")]})
    assert examples() and memory.record_accepted(PROJECT) == 0
    assert not examples()


@pytest.mark.parametrize("manual", [False, True])
def test_legacy_duplicate_with_mixed_flags_cannot_hide_active_copy(manual):
    p = memory._store_path()
    old = dict(row(), project=PROJECT)
    dup = dict(old, number=7, suspended=True, retracted=manual)
    p.write_text("".join(json.dumps(r) + "\n" for r in (old, dup)), encoding="utf-8")
    pending = row(status="draft")
    assert memory.sync_decisions(PROJECT, [row()], [pending]) == 1
    assert not examples() and len(memory.list_kb()) == 2
    memory.sync_decisions(PROJECT, [pending], [row()])
    assert memory.kb_size() == (0 if manual else 1)
    assert len(memory.list_kb()) == 2
    if manual:
        assert memory.unretract(PROJECT, 7)
        assert memory.kb_size() == 1
    memory.sync_decisions(PROJECT, [row()], [pending])
    assert not examples()


def test_batch_of_75_reviewed_answers_scans_once_and_isolates_failures(case, monkeypatch):
    rows = []
    for n in range(1, 76):
        source = dict(case.source)
        history = [dict(position=0, previous=dict(source, loc="стр. 2"), replacement=source)]
        rows.append(row(n, sources=[source], source_history=history))
    pending = [dict(a, status="draft") for a in rows]
    original = source_review.corpus.inspect_sources
    visits = []

    def inspect(project, batch, *args):
        visits.append(len(batch))
        return original(project, batch, *args)

    monkeypatch.setattr(source_review.corpus, "inspect_sources", inspect)
    memory.record_many("Другой проект", rows)
    assert memory.sync_decisions(case.project, pending, rows) == 0 and not visits
    memory.record_many(case.project, rows)
    assert memory.sync_decisions(case.project, rows, pending) == 75 and not visits
    assert memory.sync_decisions(case.project, pending, rows) == 75 and visits == [75]
    assert memory.sync_decisions(case.project, rows, rows) == 0 and visits == [75]
    assert memory.sync_decisions(case.project, rows, pending) == 75
    rows[11]["source_history"] = []
    rows[24]["sources"][0]["loc"] = "стр. 999"
    assert memory.sync_decisions(case.project, pending, rows) == 73 and visits == [75, 74]
    assert {r["number"] for r in memory.list_kb() if r.get("suspended")} == {"12", "25"}
    problems = source_review.current_source_problems(case.project, rows)
    assert set(problems) == {"12", "25"}
    with pytest.raises(ValueError) as error:
        source_review.require_current_sources(case.project, rows)
    assert str(error.value) == problems["12"] == (
        "№12. История замен не соответствует источникам. Сверьте ответ и журнал ссылок.")


def test_batch_index_failure_does_not_hide_unaffected_answers(case):
    source = dict(case.source)
    event = dict(position=0, previous={}, replacement=source)
    rows = [row(n, sources=[source], source_history=[event]) for n in (3, 10)] + [row(20)]
    (case.root / "index_state.json").write_text("{", encoding="utf-8")
    errors = source_review.current_source_problems(case.project, rows)
    assert list(errors) == ["3", "10"]
    assert all(f"№{n}. Не удалось проверить изменённые ссылки" in text for n, text in errors.items())
    with pytest.raises(ValueError) as error:
        source_review.require_current_sources(case.project, rows)
    assert str(error.value) == errors["3"]


def test_graph_learning_excludes_drafts_but_direct_graph_analysis_still_runs():
    save(row(status="draft", answer="Для работ нужны экскаватор и бульдозер."))
    assert memory.record_accepted(PROJECT) == 0
    assert not knowledge.projects_with_entity("экскаватор")
    assert not knowledge.stats()["by_kind"].get("equipment")
    assert knowledge.update_from_project(PROJECT)["entities"] == 2
    assert knowledge.projects_with_entity("экскаватор") == [PROJECT]


def test_graph_uses_same_checked_snapshot_and_final_answer(monkeypatch):
    calls = []

    def read(project):
        calls.append(project)
        return dict(answers=[row(answer="Бульдозер.", status="edited", user_answer="Экскаватор."),
                             row(8, status="rejected", answer="Бульдозер."),
                             row(9, status="draft", correction="Бульдозер.")])

    monkeypatch.setattr(answers, "load_answers", read)
    assert memory.record_accepted(PROJECT) == 1 and calls == [PROJECT]
    assert memory.list_kb(False)[0]["answer"] == "Экскаватор."
    assert knowledge.projects_with_entity("экскаватор") == [PROJECT]
    assert not knowledge.projects_with_entity("бульдозер")


def test_semantic_search_drops_snapshot_if_cancelled_during_embedding(monkeypatch):
    import numpy as np
    from pmoos.index import embeddings

    save(row())
    memory.record_accepted(PROJECT)

    class Local:
        def __init__(self, cfg):
            pass

        def embed(self, texts):
            if texts == [QUERY]:
                save(row(status="draft"))
            return np.ones((len(texts), 2))

    monkeypatch.setattr(embeddings, "Embedder", Local)
    cfg = {"memory.semantic": True}
    assert not memory.fewshot_block(QUERY, cfg=cfg)
    assert not memory.fewshot_block("Проверить площадь земельного участка", cfg=cfg)


def test_concurrent_updates_do_not_lose_other_projects_or_duplicate_answers():
    def worker(i):
        memory.record_many(PROJECT, [row(i), row(i)])
        memory.record_one(project="Соседний", number=i, remark=row()["remark"], answer=row()["answer"])
        memory.sync_decisions(PROJECT, [row(i)], [row(i, status="draft")])

    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(worker, range(16)))
    assert len(memory.list_kb()) == 32 and memory.kb_size() == 16
    assert {r["project"] for r in memory.list_kb(False)} == {"Соседний"}


def test_failed_replace_does_not_truncate_memory(monkeypatch):
    memory.record_many(PROJECT, [row()])
    file = memory._store_path()
    before = file.read_bytes()

    def fail(*args):
        raise OSError("Ошибка записи")

    monkeypatch.setattr(answers, "_replace_atomic", fail)
    with pytest.raises(OSError):
        memory.retract(PROJECT, 7)
    assert file.read_bytes() == before and not list(file.parent.glob("*.tmp"))
    assert examples()
