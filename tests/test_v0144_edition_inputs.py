"""Одна редакция для источников, указателя и цитаты в работающем проекте."""
import json
import os
import pickle
from pathlib import Path

import pytest

from pmoos import file_revision as rev
from pmoos.paths import project_paths
from pmoos.pipeline import volumes as v, table_location as tl
from pmoos.retrieval.hybrid import HybridRetriever
from pmoos.versioning import versions

P = "Проверка издания"
A, B = "Том 6.3_А.pdf", "Том 6.3_Б.pdf"
QUOTE = "Очищенная вода возвращается в систему оборотного водоснабжения объекта."
CARD = dict(number="4", remark="Уточнить сведения о мойке.", target_volumes=["6.3"],
            edit_location="Том 6.3, п. 5.1, таблица 5.5", edit_was=QUOTE)


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def registry(active):
    return {"groups": {"g": {"current_file": active,
                              "versions": [{"file": name, "is_current": name == active} for name in (A, B)]}}}


def book(name, first, quote=7, table=9):
    pages = {1: "1.1 Первый раздел", 2: "2.1 Второй раздел", 3: "3.1 Третий раздел",
             4: "4.1 Четвёртый раздел", 5: "4.2 Объект работ", 6: "5.1 Оборотное водоснабжение",
             quote: QUOTE, table: "Таблица 5.5 – Мойка", 10: "5.2 Водоотведение",
             first: "Приложение 1 Протокол"}
    return [(pages.get(pg, "Промежуточный текст"), dict(
        file=name, page_number=pg, chunk_index="3" if pg == 4 else pg-1)) for pg in range(1, 13)]


def write(fp, entries):
    texts, payloads = zip(*entries)
    fp.write_bytes(pickle.dumps(dict(payloads=list(payloads), texts=list(texts),
                                     count=len(texts), ids=list(map(str, range(len(texts)))))))


@pytest.fixture()
def data(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(v, "_PROJECT_KEYS", {})
    paths = project_paths(P)
    paths["root"].mkdir(parents=True, exist_ok=True)
    save(paths["versions"], registry(A))
    save(paths["index_state"], {"files": {A: {"section": "OOS"}, B: {"section": "OOS"}}})
    paths["fp"] = paths["root"] / "bm25_corpus.pkl"
    write(paths["fp"], book(A, 6) + book(B, 11))
    return paths


def choose(name):
    versions.set_current_version(P, "g", name)


def test_switch_and_restore_with_old_index(data):
    for name in (A, B, A, B):
        previous = v.volume_address_index(P)
        choose(name)
        expect = name == B
        extent = (11 if expect else 6, 12)
        assert v.volume_appendix_ranges(P)["6.3"]["1"] == extent
        assert v.volume_address_index(P)["6.3"]["apps"]["1"] == extent
        assert bool(tl.detect(P, CARD, previous)) is expect
        assert bool(tl.reason(P, CARD)) is expect
        assert {file for file, _ in v._project_corpus(P)["pages"]} == {name}
        if expect:
            with pytest.raises(ValueError, match="Сверьте таблицу и цитату"):
                tl.require(P, CARD, ["6.3"])
            assert "стр. 9 PDF" in v.location_struct_check(P, CARD, previous)["6.3"]
        else:
            tl.require(P, CARD, ["6.3"])


def test_change_during_lookup(data, monkeypatch):
    original = v.volume_address_index

    def change(project):
        index = original(project)
        choose(B)
        return index

    monkeypatch.setattr(v, "volume_address_index", change)
    with pytest.raises(ValueError, match="сменилась редакция"):
        tl.require(P, CARD, ["6.3"])


def test_same_data_after_other_project(data, monkeypatch):
    original = v.volume_address_index

    def evict(project):
        index = original(project)
        v._PROJECT_KEYS.clear()
        return index

    monkeypatch.setattr(v, "volume_address_index", evict)
    tl.require(P, CARD, ["6.3"])


@pytest.mark.parametrize("atomic", [False, True])
@pytest.mark.parametrize("key", ["fp", "index_state", "versions"])
def test_same_length_and_date(data, atomic, key):
    path = data[key]
    if key == "index_state":
        data["versions"].unlink()
        save(path, {"files": {A: {"section": "OOS"}, B: {"section": "POS"}}})
    if key == "fp":
        write(path, book(A, 11, table=8))
    assert not tl.reason(P, CARD)
    old = path.stat()
    dest = path.with_suffix(".other") if atomic else path
    if key == "fp":
        write(dest, book(A, 11, table=9))
    elif key == "index_state":
        save(dest, {"files": {B: {"section": "OOS"}, A: {"section": "POS"}}})
    else:
        save(dest, registry(B))
    os.utime(dest, ns=(old.st_atime_ns, old.st_mtime_ns))
    if atomic:
        dest.replace(path)
    assert path.stat().st_size == old.st_size
    assert path.stat().st_mtime_ns == old.st_mtime_ns
    assert "стр. 9 PDF" in tl.reason(P, CARD)
    if key == "index_state":
        assert set(v._project_corpus(P)["files"]) == {A}


@pytest.mark.parametrize("with_corpus", [True, False])
@pytest.mark.parametrize("field", ["sources", "retrieved_sources"])
def test_disabled_snippet_is_not_evidence(data, with_corpus, field):
    if not with_corpus:
        data["fp"].unlink()
    answer = {field: [{"file": name, "loc": "стр. 7", "snippet": name} for name in [A, B]]}
    for name in (A, B, A):
        choose(name)
        assert v.source_texts(P, answer, include_grids=True) == [
            (Path(name).stem + ", стр. 7", QUOTE if with_corpus else name)]
        assert len(answer[field]) == 2


def test_disabled_source_subdirectory_and_case(data):
    item = {"file": "Книги\\" + B.upper(), "snippet": QUOTE}
    write(data["fp"], [(QUOTE, dict(file=item["file"], page_number=1))])
    assert not v.source_texts(P, {"retrieved_sources": [item]})
    assert not v._project_corpus(P)["files"]


def test_unlisted_oos_is_not_independent(data):
    name = "Раздел ПД №6_ООС_том 6.1.pdf"
    write(data["fp"], book(name, 6) + [("Данные ПОС", dict(file="ПОС.pdf", page_number=3))])
    rec = v._project_corpus(P)
    assert rec["text"] == "Данные ПОС"
    assert rec["pages"][name, 7] == [QUOTE]
    assert not v.volume_appendix_ranges(P)


def test_heartbeat_does_not_reload(data):
    rec = v._project_corpus(P)
    for n in range(3):
        state = json.loads(data["index_state"].read_text("utf8"))
        save(data["index_state"], dict(state, heartbeat=n))
        assert rec is v._project_corpus(P)


def test_change_between_attempts(data, monkeypatch):
    read = v._read_project_corpus
    attempts = []

    def changed(*args):
        result = read(*args)
        if not attempts:
            choose(B)
        attempts.append(result)
        return result

    monkeypatch.setattr(v, "_read_project_corpus", changed)
    assert "стр. 9 PDF" in tl.reason(P, CARD)
    assert len(attempts) == 2


def test_corpus_error_cannot_grant_permission(data):
    data["fp"].write_bytes(b"partial")
    with pytest.raises(ValueError, match="Повторите"):
        tl.require(P, CARD, ["6.3"])
    write(data["fp"], book(A, 11))
    assert "стр. 9 PDF" in tl.reason(P, CARD)


def test_original_registry_preserved_on_permanent_lock(data, monkeypatch):
    old = data["versions"].read_bytes()
    real = Path.replace

    def replace(src, target):
        if target == data["versions"]:
            raise PermissionError("Том занят")
        return real(src, target)

    monkeypatch.setattr(Path, "replace", replace)
    with pytest.raises(PermissionError):
        choose(B)
    assert data["versions"].read_bytes() == old
    assert not list(data["root"].glob(".versions-*"))


@pytest.mark.parametrize("concurrent", [False, True])
def test_retry_does_not_overwrite_new_choice(data, monkeypatch, concurrent):
    real = Path.replace
    calls = []

    def replace(src, target):
        if target == data["versions"] and not calls:
            calls.append(1)
            if concurrent:
                save(target, dict(registry(A), updated=True))
            raise PermissionError("Том занят")
        return real(src, target)

    monkeypatch.setattr(Path, "replace", replace)
    if concurrent:
        with pytest.raises(ValueError, match="Редакции изменились"):
            choose(B)
        assert versions.inactive_files(P) == {B}
        assert json.loads(data["versions"].read_text("utf8"))["updated"]
    else:
        choose(B)
        assert versions.inactive_files(P) == {A}


@pytest.mark.parametrize("fallback", [False, True])
def test_hybrid_replaces_unchanged_date(data, monkeypatch, fallback):
    fp = data["fp"]
    if fallback:
        monkeypatch.setattr(rev, "_change", lambda *_: None)
    old = fp.stat()
    key = HybridRetriever._corpus_stamp(fp)
    write(fp, book(B, 6) + book(A, 11))
    os.utime(fp, ns=(old.st_atime_ns, old.st_mtime_ns))
    assert fp.stat().st_size == old.st_size
    assert key and key != HybridRetriever._corpus_stamp(fp)


def test_restored_index_bom(data):
    choose(B)
    fp = data["index_state"]
    raw = fp.read_text("utf8")
    fp.write_text(raw, encoding="utf-8-sig")
    for mode in ("utf-8-sig", "utf-8"):
        fp.write_text(raw, encoding=mode)
        assert "стр. 9 PDF" in tl.reason(P, CARD)
        assert v.oos_volumes(P)["6.3"] == B
