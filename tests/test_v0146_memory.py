"""Допуск старых подсказок к запросу по состоянию решений и книг проекта."""
import json
import os

import pytest

from pmoos import memory
from pmoos.memory import current
from pmoos.output import common
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as block


P, V = "Мост", "Сосед"
A, B = "Книга А.pdf", "Книга Б.pdf"
Q = "Проверить площадь застройки участка."
TITLE = "Уточнить площадь застройки участка."
MAIN = "Приведена площадь застройки по схеме моста."
OTHER = "Площадь застройки указана по схеме проезда."
CFG = {"memory.semantic": False}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def card(text=MAIN, book=A, **kw):
    return dict(dict(number="27", status="accepted", remark=TITLE, answer=text,
                     sources=[dict(file=book, loc="стр. 1", section="POS", snippet=text)]), **kw)


def editions(name=P, active=A):
    return dict(project=name, groups={"g": dict(current_file=active, versions=[
        dict(file=f, is_current=f == active) for f in (A, B)])})


def index(code="a"):
    return dict(status="done", files={f: dict(status="done", chunks=1, raw_sha=code*64) for f in (A, B)})


def setup(name=P, text=MAIN):
    from pmoos.ingest.chunking import deterministic_id
    from pmoos.retrieval.hybrid import _Corpus, HybridRetriever
    pp = project_paths(name)
    save(pp["versions"], editions(name))
    save(pp["index_state"], index())
    save(pp["answers"], dict(project=name, answers=[card(text)]))
    # У обеих редакций одинаковый фрагмент, история связывается с выбранной книгой.
    corpus = _Corpus(tokens=[])
    for file in (A, B):
        corpus.ids.append(deterministic_id(file, "стр. 1", "0", text))
        corpus.texts.append(text)
        corpus.payloads.append(dict(file=file, loc="стр. 1", project=name, section="POS",
                                    raw_sha="a"*64, doc_sha="c"*64, page_number=1, chunk_index=0))
        corpus.tokens.append(text.split())
    HybridRetriever._write_corpus(pp["root"] / "bm25_corpus.pkl", corpus)
    return pp


def remember(row, **kw):
    fields = dict(remark=row["remark"], answer=common.final_answer_text(row), project=P,
                  correction=row.get("correction", ""), number=row["number"], decision=row)
    return memory.record_one(**dict(fields, **kw))


def prompt(k=2):
    return memory.fewshot_block(Q, cfg=CFG, k=k)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


@pytest.fixture
def pair():
    main = setup()
    setup(V, OTHER)
    assert remember(card())
    assert memory.record_accepted(V) == 1
    assert MAIN in prompt(1) and OTHER in prompt()
    return main


@pytest.mark.parametrize("event", [
    "edition", "wrong_owner", "broken", "missing_registry", "changed_registry_and_index",
    "changed_digest", "missing_index", "missing_answers", "broken_answers", "missing_number",
    "duplicate", "changed_question", "changed_correction", "changed_text", "changed_page",
    "foreign_answers", "stale", "checks", "no_sources", "rejected", "pending", "bad_history",
])
def test_unavailable_never_wins_first_place_or_trains_automatically(pair, event):
    before = memory._store_path().read_bytes()
    pp = pair
    saved = {k: pp[k].read_bytes() for k in ("answers", "versions", "index_state")}
    if event == "edition":
        save(pp["versions"], editions(active=B))
    elif event == "wrong_owner":
        save(pp["versions"], editions(V))
    elif event == "broken":
        pp["versions"].write_bytes(b"{")
    elif event.startswith("missing_") and event != "missing_number":
        pp[{"missing_registry": "versions", "missing_answers": "answers",
            "missing_index": "index_state"}[event]].rename(pp["root"] / "held.json")
    elif event.startswith("changed_digest") or event == "changed_registry_and_index":
        save(pp["index_state"], index("b"))
        if event == "changed_registry_and_index":
            save(pp["versions"], editions(active=B))
    elif event == "broken_answers":
        pp["answers"].write_bytes(b'{"answers":[')
    else:
        changes = dict(changed_question=dict(remark=TITLE+" См. пояснения."),
                       changed_correction=dict(correction="Проверена схема."),
                       changed_text=dict(user_answer="Изменённый ответ специалиста."),
                       changed_page=dict(sources=[dict(card()["sources"][0], loc="стр. 2")]),
                       stale=dict(flags_stale=True), checks=dict(checks_failed=["правка"]),
                       no_sources=dict(sources=[]), rejected=dict(status="rejected"),
                       pending=dict(user_answer="Будет уточнена."), bad_history=dict(source_history=[]))
        rows = [card(**changes.get(event, {}))]
        if event == "duplicate":
            rows += [card(status="draft")]
        save(pp["answers"], dict(project=V if event == "foreign_answers" else P,
                                 answers=[] if event == "missing_number" else rows))
    for _ in range(2):
        assert memory.kb_size() == 1 and OTHER in prompt(1) and MAIN not in prompt()
        assert [r["project"] for r in memory.list_kb(False)] == [V]
        assert not remember(card())
        memory._invalidate_cache()
    assert memory._store_path().read_bytes() == before and len(memory.list_kb()) == 2
    for k, data in saved.items():
        pp[k].write_bytes(data)
    assert memory.kb_size() == 2 and MAIN in prompt()


@pytest.mark.parametrize("fields", [dict(number="28"), dict(remark="Чужой текст"),
                                    dict(answer="Принято."), dict(correction="Чужая правка")])
def test_invalid_arguments_never_fall_back_to_manual_insert(fields):
    setup()
    assert not remember(card(), **fields)
    assert memory.list_kb() == []


def test_repeated_check_does_not_read_unchanged_project_or_trust_restored_timestamp(pair, monkeypatch):
    inspected = []
    original = current._inspect

    def trace(name, *args):
        inspected.append(name)
        return original(name, *args)

    monkeypatch.setattr(current, "_inspect", trace)
    assert MAIN in prompt() and MAIN in prompt() and not inspected
    path = pair["versions"]
    old = path.stat()
    save(path, editions(active=B))
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert path.stat().st_size == old.st_size
    assert OTHER in prompt(1) and MAIN not in prompt() and inspected == [P]


def test_archive_is_read_only_orphan_hidden_manual_preserved():
    pp = setup()
    base = dict(project=P, number="27", remark=TITLE, answer=MAIN, ts="2026-09-10", section="POS")
    old = dict(base, project="Архив", answer="Текст из другого объекта.")
    manual = dict(base, project="", answer=OTHER)
    raw = "".join(json.dumps(r)+"\n" for r in [base, old, manual]).encode()
    memory._store_path().write_bytes(raw)
    assert memory.kb_size() == 2 and MAIN in prompt()
    save(pp["versions"], editions(active=B))
    assert memory.kb_size() == 1 and OTHER in prompt() and MAIN not in prompt()
    pp["root"].rename(pp["root"].with_name("Резерв"))
    assert OTHER in prompt() and not pp["root"].exists()
    assert memory._store_path().read_bytes() == raw and len(memory.list_kb()) == 3


def test_new_source_same_text_requires_new_approval(pair):
    save(pair["versions"], editions(active=B))
    save(pair["answers"], dict(answers=[card(book=B)]))
    assert MAIN not in prompt() and not remember(card()) and not memory.record_many(P, [card()])
    assert MAIN not in prompt() and remember(card(book=B)) and MAIN in prompt()
    save(pair["index_state"], index("b"))
    # С новым отпечатком нужен соответствующий ему корпус.
    from pmoos.retrieval.hybrid import HybridRetriever
    from pmoos.output.issue_sources import _records
    from pmoos.retrieval.hybrid import _Corpus
    cache = pair["root"] / "bm25_corpus.pkl"
    saved = _records(cache.read_bytes())
    for payload in saved["payloads"]:
        payload.update(raw_sha="b"*64)
    HybridRetriever._write_corpus(cache, _Corpus(**{k: saved[k] for k in ("texts", "ids", "tokens", "payloads")}))
    block._memorize(P, dict(answers=[card(book=B)]), "27")
    assert not memory.sync_decisions(P, [], [card(book=B)])
    assert MAIN not in prompt()
    assert memory.record_accepted(P) == 1 and MAIN in prompt()


def test_refusal_after_search_before_prompt_preserves_neighbor(pair, monkeypatch):
    find = memory.similar_past

    def intervene(*args, **kw):
        items = find(*args, **kw)
        assert memory.retract(P, 27)
        return items

    monkeypatch.setattr(memory, "similar_past", intervene)
    message = prompt()
    assert MAIN not in message and OTHER in message


@pytest.mark.parametrize("method", ["embedding", "ranking", "prompt"])
def test_changed_during_query_never_returns_previous_edition(pair, monkeypatch, method):
    import numpy as np
    from pmoos.index import embeddings
    changes = []

    def change():
        save(pair["versions"], editions(active=B))
        changes.append(True)

    class Local:
        def __init__(self, cfg):
            pass

        def embed(self, texts):
            if texts == [Q]:
                change()
            return np.ones((len(texts), 2))

    monkeypatch.setattr(embeddings, "Embedder", Local)
    original = current.review
    visits = []

    def read(project):
        if project == V:
            visits.append(project)
            if len(visits) == (3 if method == "prompt" else 2) and method != "embedding":
                change()
        return original(project)

    monkeypatch.setattr(current, "review", read)
    message = memory.fewshot_block(Q, cfg={"memory.semantic": method == "embedding"})
    assert changes == [True] and MAIN not in message and OTHER in message
    assert OTHER in prompt(1)


def test_late_sync_and_refusal_cannot_hide_new_decision(pair):
    fixed = card(remark=TITLE+" Уточнить границы.")
    block._save(P, dict(answers=[fixed]))
    assert fixed["remark"] in prompt()
    before = memory._store_path().read_bytes()
    assert not memory.sync_decisions(P, [], [card()])
    assert not memory.sync_decisions(P, [card()], [card(status="rejected")])
    assert not remember(card())
    assert memory._store_path().read_bytes() == before and fixed["remark"] in prompt()


def test_loss_between_check_and_write_does_not_create_manual_example(monkeypatch):
    from pmoos.graph import knowledge
    pp = setup()
    calls = []
    checked = common.checked_answers

    def interrupt(*args, **kw):
        rows = checked(*args, **kw)
        pp["answers"].rename(pp["root"] / "Исходник.json")
        return rows

    monkeypatch.setattr(common, "checked_answers", interrupt)
    monkeypatch.setattr(knowledge, "update_from_project", lambda *a, **k: calls.append(True))
    assert memory.record_accepted(P) == 0
    assert not calls and not memory.list_kb() and not prompt()
    save(pp["answers"], dict(answers=[card(status="rejected")]))
    assert not prompt()


def test_autonomous_pair_preserved_under_unrelated_number():
    assert memory.record_one(project=P, remark=TITLE, number="93", answer=OTHER)
    pp = setup()
    assert memory.record_accepted(P) == 1
    assert memory.kb_size() == 2
    save(pp["answers"], dict(answers=[]))
    assert memory.record_accepted(P) == 0
    assert OTHER in prompt() and MAIN not in prompt()


def test_reapproval_does_not_revoke_manual_withdrawal(pair):
    assert memory.retract(P, 27)
    new = card(user_answer="Текст после проверки.", status="edited")
    block._save(P, dict(answers=[new]))
    assert not remember(new) and not memory.record_accepted(P)
    assert memory.kb_size() == 1 and OTHER in prompt()
    assert memory.unretract(P, 27) and new["user_answer"] in prompt()
