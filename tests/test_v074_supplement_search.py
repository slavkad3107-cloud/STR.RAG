"""Проверяется фактический запрос после отбора фрагментов, отдельно от выбора цитат ИИ."""

import hashlib
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as answers
from pmoos.retrieval.hybrid import HybridRetriever, expand_hits


PROJECT = "Учебная_догрузка"
FILE = "ЗАМ№31_справка_по_шуму.txt"
QUOTE = "Приложенная справка содержит результаты осмотра территории."
OTHER = "Общий документ содержит описание участка."


def _hit(rel, key, text, ci=0):
    return dict(id=key, text=text, payload=dict(file=rel, chunk_index=ci, page_number=1,
                                             loc="стр. 1", section="POS", doc_sha="a"*64))


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    paths = project_paths(PROJECT)
    paths["uploads"].mkdir(parents=True, exist_ok=True)
    state = dict(status="done", files={})
    indexed, returns, calls, prompts = {}, {}, [], []
    general = [_hit("Общий.txt", "common", OTHER)]

    def add(rel, text=QUOTE, *, status="done"):
        key = f"doc-{len(indexed)}"
        hit = _hit(rel, key, text)
        path = paths["uploads"] / rel.replace("\\", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        state["files"][rel] = dict(section="POS", status=status, chunks=1,
                                   raw_sha=hashlib.sha256(path.read_bytes()).hexdigest())
        paths["index_state"].write_text(json.dumps(state), "utf-8")
        indexed[rel] = [hit]
        returns[rel] = [deepcopy(hit)]
        return returns[rel][0]

    class Retriever:
        def __init__(self, *args, **kwargs):
            pass

        def close(self):
            pass

        def file_chunks(self, project, name):
            return [dict(h["payload"], text=h["text"], id=h["id"]) for h in indexed.get(name, [])]

        def batch_search(self, project, queries, **kwargs):
            if kwargs.get("files"):
                name, = kwargs["files"]
                calls.append((name, kwargs.get("chunks")))
                result = returns[name]
                if isinstance(result, Exception):
                    raise result
            else:
                result = [] if kwargs.get("sections") == ["OOS"] else general
            return [deepcopy(result[:kwargs["top"]]) for _ in queries]

    def reply(cfg, jobs, **kwargs):
        prompts.extend(job[1]["content"] for job in jobs)
        # Задание о поступлении файла в контекст не гарантирует выбор источника моделью.
        return [dict(ok=True, result=dict(answer="Осмотр выполнен.", used_sources=[])) for _ in jobs]

    monkeypatch.setattr(answers, "HybridRetriever", Retriever)
    monkeypatch.setattr(answers, "batch_chat", reply)

    def run(*numbers, required=None, **settings):
        remarks = [SimpleNamespace(number=n, text="Проверить материалы обследования площадки.",
                                   category="Правка по источникам") for n in numbers or ("31",)]
        cfg = {"memory.enabled": False, "retrieval.top_k": 2, "answers.context_min_general": 1, **settings}
        return answers._answer_pack(PROJECT, cfg, "линейный", remarks, ["POS"], required_supplements=required)

    return SimpleNamespace(add=add, run=run, paths=paths, general=general, calls=calls, prompts=prompts,
                           indexed=indexed, returns=returns)


def test_remark_with_no_supplements_keeps_general_search(case):
    row, = case.run()
    assert not case.calls and not row["supplement_files"] and not row.get("context_gaps")
    assert OTHER in case.prompts[0]


def test_same_hit_from_general_is_promoted_and_keeps_its_tag_under_budget(case):
    case.general.append(case.add(FILE))
    first, second = case.run("31", "32", **{"answers.context_max_chars": 300})
    assert first["supplement_files"] == [FILE] and not first.get("context_gaps")
    assert first["retrieved_sources"][0]["tag"] == "ДОЗАГРУЖЕНО для №31"
    assert first["sources"] == [] and first["sources_unverified"]
    assert "[1] {ДОЗАГРУЖЕНО для №31}" in case.prompts[0]
    assert case.prompts[0].count(QUOTE) == 1 and OTHER in case.prompts[0]
    assert second["supplement_files"] == [] and not second.get("context_gaps")
    assert "{ДОЗАГРУЖЕНО для №31}" not in case.prompts[1]
    assert "_tag" not in case.general[-1]["payload"]


def test_separate_attempts_for_four_documents_and_full_rel(case):
    names = [r"Папка\ЗАМ№3.1_один_отчёт.txt", r"Другая\ЗАМ№3.1_два.txt",
             "ЗАМ№3.1_три.txt", "ЗАМ№3.1_четыре.txt"]
    for name in names:
        case.add(name, "Проверенный материал " + name)
    row, = case.run("3.1")
    assert sorted(row["supplement_files"]) == sorted(names) and not row.get("context_gaps")
    assert len(case.calls) == 4 and all(chunks == {(name, 0)} for name, chunks in case.calls)
    assert all("Проверенный материал " + name in case.prompts[0] for name in names)


@pytest.mark.parametrize("reason", ["empty", "error", "name", "id", "project", "raw_sha", "doc_sha",
                                    "text", "conflict", "blank", "clipped"])
def test_no_claim_of_delivery_for_one_failed_document(case, reason):
    other = "ЗАМ№31_вторая.txt"
    case.add(other, "Дополнительная выписка с подтверждением.")
    hit = case.add(FILE)
    settings = {}
    if reason == "empty":
        case.returns[FILE] = []
    elif reason == "error":
        case.returns[FILE] = RuntimeError("Учебный сбой поиска")
    elif reason == "name":
        hit["payload"]["file"] = "другая/" + FILE
    elif reason == "id":
        hit["id"] = "foreign"
    elif reason == "project":
        hit["payload"]["project"] = "Другой объект"
    elif reason in ("raw_sha", "doc_sha"):
        hit["payload"][reason] = "b"*64
    elif reason in ("text", "blank"):
        hit["text"] = " " if reason == "blank" else "Текст из другого файла."
    elif reason == "conflict":
        hit["source_conflict"] = True
    elif reason == "clipped":
        settings["retrieval.snippet_chars"] = 16
        hit["text"] = case.indexed[FILE][0]["text"] = "Сверхдлинноесловобезграниц"*20
    row, = case.run(**settings)
    assert row["supplement_files"] == [other]
    assert any(FILE in message for message in row["context_gaps"])
    assert "Текст из другого файла." not in case.prompts[0]
    if reason == "error":
        assert "Учебный сбой поиска" in " ".join(row["context_gaps"])


def test_no_automatic_inference_from_a_duplicate_or_failed_index(case):
    case.add(FILE, status="skipped")
    row, = case.run()
    assert row["supplement_files"] == [] and row["context_gaps"] and not case.calls


def test_source_card_without_text_in_the_prompt_is_not_delivery(case, monkeypatch):
    case.add(FILE)
    formatter = answers._format_context

    def clipped(*args, **kwargs):
        text, cards = formatter(*args, **kwargs)
        return text.replace(QUOTE, ""), cards

    monkeypatch.setattr(answers, "_format_context", clipped)
    row, = case.run()
    assert row["retrieved_sources"][0]["file"] == FILE
    assert row["supplement_files"] == [] and FILE in " ".join(row["context_gaps"])


@pytest.mark.parametrize("reason", ["empty", "error", "dropped", "added"])
def test_reask_checks_all_files_before_sending(case, monkeypatch, reason):
    extra = "ЗАМ№31_дополнение.txt"
    case.add(extra, "Ещё одно поступившее приложение.")
    case.add(FILE)
    if reason == "empty":
        case.returns[FILE] = []
    elif reason == "error":
        case.returns[FILE] = RuntimeError("Учебный сбой поиска")
    elif reason == "dropped":
        formatter = answers._format_context

        def partial(*args, **kwargs):
            text, cards = formatter(*args, **kwargs)
            # Те же слова есть и в общем источнике, но не под меткой нужного документа.
            return text.replace(QUOTE, "").replace(OTHER, QUOTE), cards

        monkeypatch.setattr(answers, "_format_context", partial)
    with pytest.raises(ValueError) as err:
        case.run(required={FILE} if reason == "added" else {FILE, extra})
    assert ("Состав" if reason == "added" else FILE) in str(err.value)
    assert not case.prompts


@pytest.mark.parametrize("damage", [False, True])
def test_reask_validates_the_context_of_the_json_retry(case, monkeypatch, damage):
    case.add(FILE)

    def first_reply_not_parsed(cfg, jobs, **kwargs):
        case.prompts.append(jobs[0][1]["content"])
        if len(case.prompts) == 1:
            if damage:
                jobs[0][1]["content"] = jobs[0][1]["content"].replace(QUOTE, "")
            return [dict(ok=True, result={})]
        assert kwargs["use_cache"] is False
        return [dict(ok=True, result=dict(answer="Осмотр выполнен.", used_sources=[]))]

    monkeypatch.setattr(answers, "batch_chat", first_reply_not_parsed)
    if damage:
        with pytest.raises(ValueError, match=FILE):
            case.run(required={FILE})
        assert len(case.prompts) == 1
    else:
        row, = case.run(required={FILE})
        assert row["supplement_files"] == [FILE] and len(case.prompts) == 2
    assert all(QUOTE in text for text in case.prompts)


def test_unindexed_upload_has_a_reason_but_not_for_other_remarks(case):
    case.add(FILE)
    case.paths["index_state"].write_text(json.dumps({"status": "done", "files": {}}), "utf-8")
    first, second = case.run("31", "32")
    assert not first["supplement_files"] and FILE in " ".join(first["context_gaps"])
    assert not second["supplement_files"] and not second.get("context_gaps")
    assert not case.calls


@pytest.mark.parametrize("damage", ["", "neighbour", "own", "signature"])
def test_ordinary_expansion_requires_the_same_document_and_text(case, damage):
    main = case.add(FILE)
    neighbour = _hit(FILE, "other", "Продолжение документа на следующем листе.", ci=1)
    neighbour["payload"].update(page_number=2, loc="стр. 2")
    case.indexed[FILE].append(neighbour)
    state = json.loads(case.paths["index_state"].read_text("utf-8"))
    state["files"][FILE]["chunks"] = 2
    case.paths["index_state"].write_text(json.dumps(state), "utf-8")
    expanded, = expand_hits([main], {(FILE, 0): main, (FILE, 1): neighbour})
    assert len(expanded["parts"]) == 2
    if damage == "neighbour":
        expanded["parts"][1]["id"] = "stale"
    elif damage == "own":
        expanded["text"] = expanded["text"].replace("справка", "подмена")
    elif damage == "signature":
        (case.paths["root"] / "content_sigs.json").write_text(json.dumps({FILE: {"doc_sha": "b"*64}}), "utf-8")
    case.returns[FILE] = [expanded]
    row, = case.run()
    if damage:
        assert not row["supplement_files"] and FILE in " ".join(row["context_gaps"])
        assert "подмена" not in case.prompts[0]
    else:
        assert row["supplement_files"] == [FILE] and not row.get("context_gaps")
        assert QUOTE in case.prompts[0] and neighbour["text"] in case.prompts[0]


def test_skip_superseded_version_even_if_seen_in_common_search(case):
    current = "ЗАМ№31_актуальная.txt"
    case.general.append(case.add(FILE, "Устаревший текст из первой редакции."))
    case.add(current)
    registry = {"groups": {"doc": {"current_file": current, "versions": [
        {"file": FILE, "is_current": False}, {"file": current, "is_current": True}]}}}
    case.paths["versions"].write_text(json.dumps(registry), "utf-8")
    row, = case.run()
    assert row["supplement_files"] == [current] and not row.get("context_gaps")
    assert "Устаревший текст" not in case.prompts[0] and QUOTE in case.prompts[0]


def test_real_hybrid_search_beyond_global_pool(case, monkeypatch):
    """Поиск по files отрезал 97-ю строку ещё до фильтрации, а совпадений по словам нет."""
    doc = case.add(FILE)
    base = [_hit(f"Общий-{i}.txt", str(i), OTHER) for i in range(96)] + [doc]
    # И реестр, и имитируемая выдача содержат те же 97 документов одной редакции.
    index = json.loads(case.paths["index_state"].read_bytes())
    for item in base:
        payload = item["payload"]
        info = index["files"].setdefault(payload["file"], dict(status="done", chunks=1, section="POS"))
        info["doc_sha"] = payload["doc_sha"]
    case.paths["index_state"].write_text(json.dumps(index), "utf-8")
    corpus = SimpleNamespace(n_grid=0, by_index={(FILE, 0): dict(doc, pos=96)},
                             bm25=SimpleNamespace(get_scores=lambda q: [0]*len(base)),
                             texts=[x["text"] for x in base], ids=[x["id"] for x in base],
                             payloads=[x["payload"] for x in base])

    class Local(HybridRetriever):
        def __init__(self, *args, **kwargs):
            self.cfg = {"retrieval.use_rerank": False, "retrieval.expand_context": False,
                        "retrieval.use_query_expansion": False}
            self._load_corpus = lambda project: corpus
            self._inactive = lambda project: set()
            self.embedder = SimpleNamespace(embed_queries=lambda q: [[1., 0.]]*len(q),
                                            embed_documents=lambda d: [[1., 0.]]*len(d))
            self.store = SimpleNamespace(search=lambda project, qv, top, **kw:
                                         [] if kw.get("sections") else deepcopy(base[:top]))

        def close(self):
            pass

    assert Local().batch_search(PROJECT, ["учебный"], files=[FILE], top=3, candidates=24) == [[]]
    monkeypatch.setattr(answers, "HybridRetriever", Local)
    row, = case.run()
    assert row["supplement_files"] == [FILE] and QUOTE in case.prompts[0]
