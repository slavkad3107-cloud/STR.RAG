"""Выбор части вопросов по уже собранному проекту. Реальное построение запроса, без сети."""
import json
import os
import shutil

import pytest

from app.gui import server as S
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers as B, reask, volumes
from test_v067_issue_sources import Index
from test_v0104_review import book


@pytest.fixture
def idx(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    x = Index()
    x.upload.parent.mkdir(exist_ok=True, parents=True)
    x.upload.write_bytes(x.raw)
    paths = project_paths(x.project)
    x.sheet = paths["remarks_dir"] / "Ведомость.xlsx"
    x.sheet.parent.mkdir(exist_ok=True, parents=True)
    records = [("7", "Проверьте высоту."), ("31", "Требуется уточнить уровень шума."),
               ("31.2", "Приведите обоснование.")]
    x.sheet.write_bytes(book(*records))
    x.active = paths["answers"]
    x.data = dict(answers=[dict(number=n, remark=t, manual_start=True, answer="", status="draft")
                           for n, t in records])
    x.data["answers"][1].update(answer="Сохранённый текст.", status="accepted", manual_input=True)
    x.active.write_text(json.dumps(x.data), "utf-8")
    x.old = x.active.read_bytes()
    x.launched, x.prompts = [], []
    x.hits = [dict(id=cid, payload=pl, text=t) for cid, pl, t in
              zip(x.corpus.ids, x.corpus.payloads, x.corpus.texts)]

    def spawn(*a, **k):
        x.launched.append(k["reask"])
        return 234

    def send(cfg, jobs, **opts):
        x.prompts.extend(j[1]["content"] for j in jobs)
        return [dict(ok=True, result=dict(answer="Ответ программы.", used_sources=[])) for j in jobs]

    def collect(*args, **kwargs):
        return dict(hits_per=[x.hits], tv_by_idx={}, vol_hits_by_idx={}, oos_map={},
                    oos_files=[], oos_by_num={}, passport="", gaps={})

    monkeypatch.setattr(B, "start_answers_background", spawn)
    monkeypatch.setattr(B, "collect_context_hits", collect)
    monkeypatch.setattr(B, "batch_chat", send)
    monkeypatch.setattr(volumes, "use_project", lambda p: None)
    return x


def view(x, all_rows=True):
    return S.api_missing_docs(dict(project=x.project, selection="1" if all_rows else "0"), None)


def request(x, *numbers):
    v = view(x)
    return dict(project=x.project, mode="project", action="start", numbers=list(numbers or ["31"]),
                revisions={it["number"]: it["revision"] for it in v["items"]}, selection=v["selection"])


def run(x, *numbers):
    job = S.api_reask({}, request(x, *numbers))["job"]
    assert x.launched == [job] and x.active.read_bytes() == x.old
    reask.run(x.project, job, cfg={"memory.enabled": False})
    assert x.active.read_bytes() == x.old
    return dict(project=x.project, job=job, number="31", action="inspect")


def test_only_selected_and_return(idx):
    x = idx
    assert not view(x, False)["items"]
    assert [a["number"] for a in view(x)["items"]] == ["7", "31", "31.2"]
    body = run(x, "31", "7")
    assert len(x.prompts) == 2 and "уровень шума" in x.prompts[0] and "высоту" in x.prompts[1]
    assert all("Высота источника 12,5" in t and "Приведите обоснование." not in t for t in x.prompts)
    assert view(x)["items"][2]["proposal"] is None
    d = S.api_reask({}, body)
    assert d["files"] == [] and not d["problem"] and d["option"]["answer"] == "Ответ программы."
    S.api_reask({}, dict(body, action="choose", revision=d["revision"]))
    current = B.load_answers(x.project)
    assert current["answers"][::2] == x.data["answers"][::2]
    assert current["answers"][1]["status"] == "draft"
    assert current["superseded_answers"] == [x.data["answers"][1]]
    x.cache.write_bytes(b"changed")
    d = S.api_reask({}, body)
    assert d["restore"] and not d["problem"]
    S.api_reask({}, dict(body, action="restore", revision=d["revision"]))
    row = B.load_answers(x.project)["answers"][1]
    assert row["answer"] == "Сохранённый текст." and row["status"] == "draft"


@pytest.mark.parametrize("reason", ["selection", "copy", "index", "revision", "sheet", "old_sheet",
                                    "new_upload", "same_size", "missing", "bad_count", "changed",
                                    "registry", "empty", "wrong_action", "no_mode", "bad_label"])
def test_block_before_start(idx, reason):
    x = idx
    body = request(x)
    if reason == "selection":
        body.pop("selection")
    elif reason == "copy":
        tmp = x.root.with_name("Сохранённая копия")
        x.root.rename(tmp)
        shutil.copytree(tmp, x.root)
    elif reason == "index":
        x.index["status"] = "running"
        x.save()
        body = request(x)
    elif reason == "revision":
        body["revisions"]["31"] = "a" * 64
    elif reason == "sheet":
        x.sheet.with_name("Другая редакция.xlsx").write_bytes(book(("31", "Другое замечание.")))
        os.utime(x.sheet, (100, 100))
    elif reason == "old_sheet":
        x.sheet.write_bytes(book(("31", "Другое замечание.")))
        body = request(x)
    elif reason == "new_upload":
        (x.upload.parent / "ЗАМ№31_Справка.docx").write_bytes(b"new")
        body = request(x)
    elif reason == "same_size":
        stat = x.cache.stat()
        x.cache.write_bytes(b"x" * stat.st_size)
        os.utime(x.cache, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    elif reason == "missing":
        x.sheet.rename(x.root / "Резерв.xlsx")
        body = request(x)
    elif reason == "bad_count":
        x.info["chunks"] += 1
        x.save()
        body = request(x)
    elif reason == "changed":
        x.upload.write_bytes(b"wrong edition")
    elif reason == "registry":
        (x.root / "versions.json").write_text('{"groups":{}}', "utf-8")
        body = request(x)
    elif reason == "empty":
        body["numbers"] = []
    elif reason == "wrong_action":
        body["mode"] = "other"
    elif reason == "no_mode":
        body.pop("mode")
    else:
        body["numbers"] = ["31", "31"]
    with pytest.raises(ValueError):
        S.api_reask({}, body)
    assert x.active.read_bytes() == x.old and not x.prompts and not x.launched


@pytest.mark.parametrize("bad", ["empty", "foreign", "id", "text", "page", "part", "upload", "sheet"])
def test_block_before_inference(idx, monkeypatch, bad):
    x = idx
    hit = x.hits[0]
    if bad == "empty":
        x.hits.clear()
    elif bad == "foreign":
        hit["payload"] = dict(hit["payload"], file="ЗАМ№7_Задание.pdf")
        x.hits = [hit]
    elif bad == "id":
        hit["id"] = "other"
    elif bad == "text":
        hit["text"] += " Иная фраза."
    elif bad == "page":
        hit["payload"] = dict(hit["payload"], loc="стр. 15")
    elif bad == "part":
        hit["source_conflict"] = True
    else:
        collect = B.collect_context_hits

        def change(*a, **k):
            (x.upload if bad == "upload" else x.sheet).write_bytes(b"changed during retrieval")
            return collect(*a, **k)
        monkeypatch.setattr(B, "collect_context_hits", change)
    run(x)
    assert not x.prompts
    p = view(x)["items"][1]["proposal"]
    assert p["state"] == "failed" and p["message"]


def test_corpus_change_after_inspect(idx):
    x = idx
    body = run(x)
    d = S.api_reask({}, body)
    x.cache.write_bytes(b"other")
    with pytest.raises(ValueError):
        S.api_reask({}, dict(body, action="choose", revision=d["revision"]))
    assert x.active.read_bytes() == x.old



def test_foreign_supply_does_not_hide_own_materials(idx):
    x = idx
    h = x.hits[0]
    x.hits.insert(0, dict(h, text="Посторонняя справка", payload=dict(h["payload"], file="ЗАМ№7_Данные.pdf")))
    run(x)
    prompt, = x.prompts
    assert "Посторонняя справка" not in prompt and "Высота источника 12,5" in prompt


@pytest.mark.parametrize("reason", ["ok", "chunk_id", "project", "suffix", "between", "prefix",
                                    "part_id", "raw_sha", "version", "file_name", "ids", "truncated"])
def test_fragments_and_join(idx, reason):
    x = idx
    left, right = x.hits[:2]
    first = ("Лишние 150 кг" if reason == "prefix" else "") + left["text"]
    gap = "\n…\n" if reason != "between" else "\n999 кг\n"
    text = first + gap + right["text"]
    if reason == "suffix":
        text += "999 кг"
    parts = [dict(h["payload"], id=h["id"], start=start, end=start+len(h["text"]))
             for h, start in ((left, len(first)-len(left["text"])), (right, len(first)+len(gap)))]
    hit = dict(left, text=text, parts=parts, expanded_from=[left["id"], right["id"]])
    if reason in ("project", "chunk_id", "raw_sha", "version", "file_name"):
        hit["payload"] = {**left["payload"], reason: "другое"}
    elif reason == "part_id":
        parts[1]["chunk_id"] = "другой"
    elif reason == "ids":
        hit["expanded_from"].reverse()
    elif reason == "truncated":
        parts[1]["original_text"] = right["text"]
        parts[1]["end"] -= 10
        hit["text"] = text[:-10]
    x.hits = [hit]
    run(x)
    assert bool(x.prompts) == (reason == "ok")


def test_restore_needs_new_inspection_after_move(idx):
    x = idx
    body = run(x)
    before = S.api_reask({}, body)
    S.api_reask({}, dict(body, action="choose", revision=before["revision"]))
    restore = S.api_reask({}, body)
    tmp = x.root.with_name("Сохранённая копия")
    x.root.rename(tmp)
    shutil.copytree(tmp, x.root)
    old = x.active.read_bytes()
    with pytest.raises(ValueError):
        S.api_reask({}, dict(body, action="restore", revision=restore["revision"]))
    assert old == x.active.read_bytes()
    again = S.api_reask({}, body)
    assert again["restore"] and not again["problem"]
    S.api_reask({}, dict(body, action="restore", revision=again["revision"]))
    assert B.load_answers(x.project)["answers"][1]["answer"] == "Сохранённый текст."


def test_invalidated_during_json_retry(idx, monkeypatch):
    x = idx

    def send(cfg, jobs, **opts):
        x.prompts.extend(j[1]["content"] for j in jobs)
        x.sheet.write_bytes(b"other")
        return [dict(ok=True, result=None)]

    monkeypatch.setattr(B, "batch_chat", send)
    run(x)
    assert len(x.prompts) == 1
    assert view(x)["items"][1]["proposal"]["state"] == "failed"



@pytest.mark.parametrize("kind", ["full", "partial", "drop", "borrow"])
def test_multisheet_warning_survives_short_window(idx, monkeypatch, kind):
    from test_v063_c_search3 import _three_pages, _exp, _of, F
    from pmoos.pipeline.project_search import Corpus
    x = idx
    ch, corp, *_ = _three_pages()
    proof = object.__new__(Corpus)
    proof.records = {F: {c["payload"]["chunk_index"]: dict(c["payload"], text=c["text"],
                                                          id=c["id"], chunk_id=c["id"]) for c in ch}}
    hit = _exp(corp, _of(ch, "A")[0], table_chars=800 if kind != "full" else 6000)
    if kind == "drop":
        hit["text"] = hit["text"].rsplit("\n", 1)[0]
    elif kind == "borrow":
        other = _exp(corp, _of(ch, "D")[0])
        base = hit["text"].rsplit("\n", 1)[0] + "\n"
        hit["text"] = base + other["text"]
        hit["parts"].extend(dict(p, start=p["start"]+len(base), end=p["end"]+len(base))
                            for p in other["parts"])
        hit["expanded_from"].extend(other["expanded_from"])
    if kind in ("drop", "borrow"):
        with pytest.raises(ValueError):
            proof.evidence([hit], "31")
        return
    proof.evidence([hit], "31")
    if kind == "partial":
        x.hits = [hit]
        cfg = {"memory.enabled": False, "retrieval.table_snippet_chars": 800}
        B._answer_pack(x.project, cfg, "линейный", [B.Remark("31", "Проверить таблицу.", "", "")], [],
                       checked_corpus=proof)
        assert "таблица продолжается на стр. 110–111" in x.prompts[0]
