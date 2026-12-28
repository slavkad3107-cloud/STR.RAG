"""Пусковые комплексы проверяются до отсечения цитат, без изменения проекта."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_complex as pc, source_lookup as lookup, source_lookup_text as text

context = runpy.run_path(str(Path(__file__).with_name("test_v078_lookup_text.py")))["_context"]
legacy = runpy.run_path(str(Path(__file__).with_name("test_v078_lookup.py")))
case = legacy["case"]
A, B, C = "Том 5.2.pdf", "Том 5.9.pdf", "Том 8.2.pdf"
Q = "Установка крана"
SOURCE = "Установка крана на строительной площадке предусмотрена."
ANSWER = dict(number="7", remark="Том 8.2, проверить схему.", target_volumes=["8.2"],
              status="draft", sources=[], retrieved_sources=[])


def title(pk, token):
    return f"Проектная документация\n{pk} пусковой комплекс\nТом {token}"


def book(*pages, name=A, manual=None):
    rows = context(**{name: list(enumerate(pages, 1))})[2][name]
    return pc._read_book(name, rows, manual or {})


def docs(**extra):
    result = context(**{
        C: [(1, title("II", "8.2"))], A: [(1, title("I", "5.2")), (9, SOURCE)],
        B: [(1, title("II", "5.9")), (8, SOURCE)], **extra})
    # Этот стенд содержит разные документы. У задания и оснований должны
    # различаться контрольные суммы, даже если на странице есть общий текст.
    from hashlib import sha256
    for name, info in result[1].items():
        info["raw_sha"] = sha256(name.encode()).hexdigest()
        for _, _, pl in result[2][name]:
            pl["raw_sha"] = info["raw_sha"]
    return result


def setup(tmp_path, monkeypatch, ctx):
    monkeypatch.setattr(lookup.corpus, "_root", lambda p: tmp_path)
    monkeypatch.setattr(lookup.corpus, "_read_json", lambda *a: {})
    monkeypatch.setattr(lookup.corpus, "_index", lambda *a: ctx)
    monkeypatch.setattr(lookup, "inactive_files", lambda p: set())
    return dict(project="Учебный", number="7", revision="R", query=Q, mode="text")


@pytest.mark.parametrize("pk,value", [("I", "1"), ("II", "2"), ("III", "3"), ("2", "2")])
@pytest.mark.parametrize("token", ["5.9", "8.1.1.2", "3.7"])
def test_by_title_not_suffix(pk, value, token):
    b = book(title(pk, token), title(pk, token), name="Том "+token+".pdf")
    assert b.pk == value and b.basis == "титул PDF 1, 2" and not b.conflict


@pytest.mark.parametrize("line", ["Том 5.3", "Том 5.3.", "Раздел 5. Том 5.3", "Основания. Том 5.3",
                                  "Том\n5.3", "том № 5‑3"])
def test_wrong_token(line):
    b = book(title("I", "5.2").replace("Том 5.2", line))
    assert not b.pk and "5.3" in b.conflict and "5.2" in b.conflict


@pytest.mark.parametrize("text1,text2", [
    (title("I", "5.2"), title("II", "5.2")),
    (title("I", "5.2")+"\nII пусковой комплекс", title("II", "5.2")),
    (title("II", "5.2"), title("II", "5.3")),
    (title("II", "5.2")+"\n101/27-П-3/ПОС", "Содержание\n101/27-П-2/ПОС-С"),
    (title("II", "5.2")+"\n101/27-П-3/ТКР.Э", title("II", "5.2")+"\n101/27-П-2/ТКР.Э"),
])
def test_conflicting_pages(text1, text2):
    b = book(text1, text2)
    assert b.conflict and not b.pk


@pytest.mark.parametrize("body", ["В тексте указан I пусковой комплекс", "ПК 73+00",
                                  "Км 35+200 – 52+000", "ПК 14 + 50", "ПК2+65", "от ПК2 + 65 до ПК4 + 30", "ПК 1 – 14", "101/27-П-2/ПОС-С", "Лист 3"])
def test_no_guess(body):
    assert not book("Проектная документация\n"+body+"\nТом 5.2").pk
    assert not book("Содержание", "ПК 73+00", "Введение", title("I", "5.2")).pk


def test_select_scope(monkeypatch, tmp_path):
    body = setup(tmp_path, monkeypatch, docs())
    answer = deepcopy(ANSWER)
    state = lookup.search(answer, body)
    x, y = state["items"]
    assert x["file"] == B and x["pk_status"] == "same"
    assert y["file"] == A and y["pk_status"] == "other" and "Другой" in y["pk_note"]
    assert x["ordinal"] == y["ordinal"] and x["key"] != y["key"]
    assert state["pk_prioritized"]
    for found in (x, y):
        new, mode = lookup.candidate(answer, dict(body, lookup=found["key"]), found["ordinal"])
        source, = new["retrieved_sources"]
        assert source["file"] == found["file"] and source["snippet"] == SOURCE
        assert mode == "text" and not any(k.startswith("pk_") for k in source)
    default = lookup.search(answer, dict(body, original_order=True))
    assert [r["file"] for r in default["items"]] == [A, B] and not default["pk_prioritized"]
    assert answer == ANSWER and not any(tmp_path.iterdir())


@pytest.mark.parametrize("fields", [
    {"target_volumes": ["8.2", "8.3"]}, {"target_volumes": ["8.2", "5.2"]},
    {"remark": "Том 8.3, раздел 1"}, {"target_volumes": ["3.9"]}])
def test_unresolved_target(tmp_path, monkeypatch, fields):
    body = setup(tmp_path, monkeypatch, docs())
    result = lookup.search(dict(ANSWER, **fields), body)
    assert result["pk_summary"] and not result["pk_available"]
    assert all(r["pk_status"] == "listed" for r in result["items"])


def test_preview_is_unchanged(tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    result = lookup.search(ANSWER, dict(body, mode="target", query="комплекс"))
    hit, = result["items"]
    assert result["preview_only"] and hit["file"] == C and "pk_status" not in hit


def test_legacy_first_hit_is_not_a_destination(tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    old = dict(ANSWER, target_volumes=[], oos_volume="ООС том 8.1.pdf")
    x, y = lookup.search(old, body)["items"]
    assert x["file"] == B and y["file"] == A


@pytest.mark.parametrize("suffix", ["авто", "auto", "по титулам"])
@pytest.mark.parametrize("value,status", [(None, "neutral"), ("", "neutral"), ("II", "conflict"), (1, "other")])
def test_manual_setting(suffix, value, status, tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    p = tmp_path/pc.vol.PK_SCHEME_FILE
    p.write_text(json.dumps({"mode": suffix, "manual": {"5.2": value}}), "utf-8")
    before = p.read_bytes()
    item = next(i for i in lookup.search(ANSWER, body)["items"] if i["file"] == A)
    assert item["pk_status"] == status and p.read_bytes() == before


@pytest.mark.parametrize("contents", ["{", "2", "[]", '{"mode":"broken"}', '{"manual":{"8.2":21}}',
                                      '{"manual":[]}', '{"mode":"нет"}', '{"mode":"off"}', '{"mode":"none"}'])
def test_unavailable_settings_no_priority(contents, tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    p = tmp_path/pc.vol.PK_SCHEME_FILE
    p.write_text(contents, "utf-8")
    result = lookup.search(ANSWER, body)
    assert [r["file"] for r in result["items"]] == [A, B] and not result["pk_available"]
    assert all("pk_note" not in r for r in result["items"])
    assert p.read_text("utf-8") == contents


def test_duplicate_edition_and_disabled(tmp_path, monkeypatch):
    duplicate = "архив/"+A
    ctx = docs(**{duplicate: [(1, title("II", "5.2")), (9, SOURCE)]})
    body = setup(tmp_path, monkeypatch, ctx)
    assert [r["pk_status"] for r in lookup.search(ANSWER, body)["items"]] == ["same", "conflict", "conflict"]
    ctx[3].add(duplicate.casefold())
    assert [r["pk_status"] for r in lookup.search(ANSWER, body)["items"]] == ["same", "other"]


@pytest.mark.parametrize("n", [11, 12, 14, 35])
def test_rank_before_cutoff(n, tmp_path, monkeypatch):
    ctx = docs(**{A: [(1, title("I", "5.2"))]+[(i+2, SOURCE) for i in range(n)]})
    body = setup(tmp_path, monkeypatch, ctx)
    out = lookup.search(ANSWER, body)
    assert len(out["items"]) == 12 and out["items"][0]["file"] == B
    assert len({r["key"] for r in out["items"]}) == 12
    first = lookup.search(ANSWER, dict(body, original_order=True))["items"][0]
    assert first["file"] == A


def test_exact_before_scattered(tmp_path, monkeypatch):
    ctx = docs(**{B: [(1, title("II", "5.9")), (9, "Установка башенного крана на площадке.")]})
    body = setup(tmp_path, monkeypatch, ctx)
    assert [r["file"] for r in lookup.search(ANSWER, body)["items"]] == [A, B]


@pytest.mark.parametrize("path", ["index_state.json", "versions.json", "bm25_corpus.pkl", "content_sigs.json",
                                  "pk_scheme.json", "tmp_uploads/"+C])
def test_change_invalidates_key(path, tmp_path, monkeypatch):
    body = setup(tmp_path, monkeypatch, docs())
    hit = lookup.search(ANSWER, body)["items"][0]
    p = tmp_path/path
    p.parent.mkdir(exist_ok=True)
    p.write_text('{"mode":"none"}', "utf-8")
    with pytest.raises(ValueError, match="Повторите поиск"):
        lookup.candidate(ANSWER, dict(body, lookup=hit["key"]), hit["ordinal"])


@pytest.mark.parametrize("where", ["ranking", "packing"])
def test_setting_changed_before_delivery(tmp_path, monkeypatch, where):
    body = setup(tmp_path, monkeypatch, docs())
    module, field = (text, "text_lookup") if where == "ranking" else (lookup.source_review, "already_used")
    original = getattr(module, field)

    def switch(*args, **kw):
        (tmp_path/"pk_scheme.json").write_text('{"mode":"off"}', "utf-8")
        return original(*args, **kw)
    monkeypatch.setattr(module, field, switch)
    with pytest.raises(ValueError, match="Повторите поиск"):
        lookup.search(ANSWER, body)


@pytest.mark.parametrize("action", ["inspect_found", "add_found"])
def test_changed_scheme_does_not_change_card(case, action):
    body = legacy["proposal"](case)
    saved = (case.root/"answers.json").read_bytes()
    (case.root/"pk_scheme.json").write_text('{"manual":{"8.2":"III"}}', "utf-8")
    with pytest.raises(ValueError, match="Повторите поиск"):
        legacy["call"](body, action=action)
    assert (case.root/"answers.json").read_bytes() == saved


@pytest.mark.parametrize("heading", ["ПК2", "ПК-2", "II ПК", "ПК № 2", "2-й пусковой комплекс"])
def test_standalone_heading(heading):
    assert book("Проектная документация\n"+heading+"\nТом 5.2").pk == "2"
