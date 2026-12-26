"""Незавершённые ответы не попадают в память подсказок и примеры поиска."""
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Barrier

import pytest

from pmoos import memory
from pmoos.graph import knowledge
from pmoos.output import training_export
from pmoos.pipeline import block1_answers as answers

PROJECT = "Учебный том"
PROMISE = "Информация о составе одновременно работающей техники будет уточнена."
FINAL = "Одновременная работа крана и экскаватора не предусмотрена."
REMARK = "Уточнить состав одновременно работающей техники."
QUERY = "Проверить состав одновременно работающей техники."
OFFLINE = {"memory.semantic": False}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def card(n=31, **fields):
    src = dict(file=f"Расчёт {n}.pdf", loc="стр. 1", snippet=f"Строка {n}.", section="OOS")
    evidence = dict(src, loc="стр. 2", snippet=FINAL)
    return dict(dict(number=str(n), remark=REMARK, status="accepted", answer=FINAL, sources=[src, evidence]), **fields)


def examples():
    return memory.fewshot_block(QUERY, cfg=OFFLINE, exclude_project="Соседний проект")


@pytest.mark.parametrize("changes", [
    {"answer": "Будет уточнена."}, {"user_answer": PROMISE},
    {"answer": "Замечание принято к сведению."},
    {"missing_data": "Подтверждённый график работы машин.", "edit_shall": "Текст изменён."},
    {"sources": []}, {"sources": [], "retrieved_sources": card()["sources"]},
])
def test_automatic_decision_and_manual_batch_do_not_publish_incomplete_rows(changes):
    item = card(**changes)
    answers._memorize(PROJECT, {"answers": [item]}, "31")
    assert memory.record_many(PROJECT, [item]) == 0
    assert memory.list_kb() == []
    assert not examples()


def test_manual_legacy_entries_are_read_without_rewriting_history():
    store = memory._store_path()
    rows = [dict(project=PROJECT, number=str(n), remark=REMARK, answer=a)
            for n, a in enumerate((PROMISE, FINAL, "Требуется исходная ведомость."), 1)]
    rows.append(dict(rows[1], number="4", sources=[]))
    rows.append(dict(rows[1], number="5", user_answer=PROMISE))
    original = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode()
    store.write_bytes(original)
    assert memory.kb_size() == 1
    assert memory.list_kb(False) == [rows[1]]
    assert len(memory.list_kb()) == len(rows)
    assert FINAL in examples() and PROMISE not in examples()
    assert not memory.record_one(remark=REMARK, answer=PROMISE, number="2", project=PROJECT)
    assert store.read_bytes() == original
    memory._invalidate_cache()
    assert FINAL in examples() and PROMISE not in examples()
    assert store.read_bytes() == original


def test_semantic_search_does_not_embed_or_return_hidden_examples(monkeypatch):
    import numpy as np
    from pmoos.index import embeddings

    records = [card(31, answer=PROMISE, remark="Не показывать"), card(32, answer=PROMISE, user_answer=FINAL)]
    memory._store_path().write_text("".join(json.dumps(r) + "\n" for r in records), "utf-8")
    requests = []

    class Local:
        def __init__(self, cfg):
            pass

        def embed(self, texts):
            requests.append(texts)
            return np.ones((len(texts), 2))

    monkeypatch.setattr(embeddings, "Embedder", Local)
    for _ in range(2):
        hit, = memory.similar_past(QUERY, cfg={"memory.semantic": True})
        assert hit["answer"] == FINAL and hit["number"] == "32"
    assert requests == [[REMARK], [QUERY], [QUERY]]


def test_explicit_training_excludes_pending_from_memory_and_graph(monkeypatch):
    rows = [card(), card(32, user_answer=PROMISE), card(33, sources=[]),
            card(34, missing_data="Расчёт режимов работы")]
    answers._save(PROJECT, dict(answers=rows))
    seen = []
    monkeypatch.setattr(knowledge, "update_from_project", lambda p, answers: seen.extend(answers))
    assert memory.record_accepted(PROJECT) == 1
    assert seen == rows[:1]
    assert [r["number"] for r in memory.list_kb(False)] == ["31"]


@pytest.mark.parametrize("accepted_only", [True, False])
def test_export_filters_both_positives_and_negatives_before_sampling(accepted_only):
    rows = [card(30), card(31, answer=PROMISE), card(32, missing_data="Нужен график работ."),
            card(33, answer=PROMISE, user_answer=FINAL)]
    answers._save(PROJECT, dict(answers=rows))
    result = training_export.export_triples(PROJECT, accepted_only=accepted_only)
    triples = [json.loads(s) for s in result["path"].read_text("utf-8").splitlines()]
    assert [(t["remark_number"], t["positive"], t["negative"]) for t in triples] == [
        ("30", "Строка 30.", "Строка 33."), ("33", "Строка 33.", "Строка 30.")]
    assert ("global" in result) == accepted_only
    if accepted_only:
        assert len(result["global"].read_text("utf-8").splitlines()) == 2


def test_preview_explicitly_skips_unanswered_cards_and_no_global_export():
    rows = [card(1, status="draft", answer=PROMISE), card(2, status="draft", answer=""),
            card(3, needs_ai=True), card(4, error="Не удалось получить ответ")]
    answers._save(PROJECT, dict(answers=rows))
    result = training_export.export_triples(PROJECT, accepted_only=False)
    assert not result["count"] and not result["path"].read_bytes() and "global" not in result


@pytest.mark.parametrize("changes", [
    {"answer": "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: сверить документ.\nЧерновик ответа: " + FINAL},
    {"user_answer": "Правка не завершена — требуется: заполнить поля."},
    {"answer_overclaims": True}, {"not_ready": True},
    {"edit_shall": "Значение ____ требуется для расчёта."},
    {"edit_shall": "Расстояние 150 м.", "shall_unverified": True},
])
def test_unfinished_change_does_not_teach_even_when_its_answer_is_substantive(changes):
    row = card(**changes)
    answers._save(PROJECT, dict(answers=[row]))
    answers._memorize(PROJECT, {"answers": [row]}, "31")
    assert not memory.record_accepted(PROJECT)
    assert not memory.record_many(PROJECT, [row])
    assert not training_export.build_triples(PROJECT)
    assert not training_export.build_triples(PROJECT, accepted_only=False)
    path = memory._store_path()
    path.write_text(json.dumps(row) + "\n", "utf-8")
    original = path.read_bytes()
    assert not memory.list_kb(False) and not examples()
    assert path.read_bytes() == original


def test_user_correction_replaces_old_prefix_after_recheck():
    row = card(answer="ПРАВКА НЕ ЗАВЕРШЕНА — требуется: исходный текст.", user_answer=FINAL,
               answer_overclaims=False, status="edited")
    answers._save(PROJECT, dict(answers=[row]))
    assert memory.record_accepted(PROJECT) == 1
    assert FINAL in examples() and "НЕ ЗАВЕРШЕНА" not in examples()
    assert len(training_export.build_triples(PROJECT)) == 1


def test_sync_suspends_previous_example_then_restores_only_corrected_answer():
    current = card()
    answers._save(PROJECT, dict(answers=[current]))
    assert memory.record_accepted(PROJECT) == 1
    assert FINAL in examples()
    answers._save(PROJECT, dict(answers=[card(user_answer=PROMISE)]))
    assert not examples()
    old, = memory.list_kb()
    assert old["suspended"] and old["answer"] == FINAL
    assert not memory.record_one(project=PROJECT, number=31, remark=REMARK, answer=FINAL)
    answers._save(PROJECT, dict(answers=[card(status="edited", answer=PROMISE, user_answer=FINAL)]))
    assert FINAL in examples() and PROMISE not in examples()
    assert memory.kb_size() == 1 and len(memory.list_kb()) == 1


def test_parallel_projects_do_not_lose_good_examples_or_publish_pending_ones():
    start = Barrier(6)

    def publish(i):
        start.wait(timeout=10)
        good = card(i)
        assert memory.record_many(PROJECT, [good, card(i + 100, answer=PROMISE)]) == 1
        assert memory.record_one(project="Другой", number=i, remark=REMARK, answer=FINAL)
        assert memory.sync_decisions(PROJECT, [good], [card(i, user_answer=PROMISE)]) == 1
        assert not memory.record_one(project=PROJECT, number=i, remark=REMARK, answer=FINAL)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(publish, range(1, 13)))
    assert {(r["project"], r["number"]) for r in memory.list_kb(False)} == {
        ("Другой", str(i)) for i in range(1, 13)}
    assert len(memory.list_kb()) == 24 and not memory.fewshot_block(QUERY, cfg=OFFLINE, exclude_project="Другой")
    assert not list(memory._store_path().parent.glob("*.tmp"))


def test_lexical_search_does_not_return_example_revoked_while_ranking(monkeypatch):
    row = card()
    assert memory.record_many(PROJECT, [row]) == 1
    tokens = memory._tokens
    paused = Barrier(2, timeout=10)

    class QueryTokens(set):
        def __and__(self, other):
            paused.wait()
            paused.wait()
            return super().__and__(other)

    monkeypatch.setattr(memory, "_tokens", lambda s: QueryTokens(tokens(s)) if s == QUERY else tokens(s))
    with ThreadPoolExecutor(max_workers=1) as pool:
        reading = pool.submit(examples)
        paused.wait()
        assert memory.sync_decisions(PROJECT, [row], [card(user_answer=PROMISE)]) == 1
        paused.wait()
        assert not reading.result()
