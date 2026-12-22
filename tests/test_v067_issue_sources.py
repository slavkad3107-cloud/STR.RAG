"""Проверка использованных источников. Локальный корпус учебного проекта без запуска векторной базы."""
import hashlib
import json
import os
import pickle
from datetime import date

import pytest

from pmoos.ingest.chunking import build_chunks, deterministic_id
from pmoos.ingest.dedup import doc_fingerprint
from pmoos.output.issue_sources import input_stamp, inspect_sources
from pmoos.paths import project_paths
from pmoos.projects import create_project
from pmoos.retrieval.hybrid import HybridRetriever, _Corpus


class Index:
    def __init__(self):
        self.project = "Учебный индекс 067"
        create_project(self.project)
        paths = project_paths(self.project)
        self.root = paths["root"]
        self.cache = self.root / "bm25_corpus.pkl"
        self.signatures = self.root / "content_sigs.json"
        self.file = "Том 6.1.pdf"
        self.upload = paths["uploads"] / self.file
        self.raw = b"example document"
        self.sha = hashlib.sha256(self.raw).hexdigest()
        self.pages = [
            dict(loc="стр. 1", text="Высота источника 12,5 м. Температура -5 °C. Дополнительные данные."),
            dict(loc="стр. 2", text="Обоснование решения на территории площадки. Дополнительный текст."),
            dict(loc="стр. 2 (таблица)", text="Источник | Высота, м\nИЗА 6001 | 12,50", is_table=True),
        ]
        self.doc_sha = doc_fingerprint(self.pages)
        chunks = build_chunks(project=self.project, file_rel=self.file, section_code="OOS",
                              doc_sha=self.doc_sha, pages=self.pages, min_chunk=1)
        self.corpus = _Corpus(ids=[c["id"] for c in chunks], texts=[c["text"] for c in chunks],
                              payloads=[dict(c["payload"], text=c["text"]) for c in chunks],
                              tokens=[c["text"].lower().split() for c in chunks])
        self.info = dict(status="done", chunks=len(chunks), raw_sha=self.sha, section="OOS", version="Б")
        self.index = dict(status="done", files={self.file: self.info}, done_chunks=len(chunks))
        self.save()
        self.source = dict(file=self.file, loc="стр. 1", section="OOS", snippet="Высота источника 12,5 м.")
        self.other = dict(file=self.file, loc="стр. 2 (таблица)", text="ИЗА 6001 | 12,50")
        self.answers = [dict(number=7, sources=[self.source, self.other]),
                        dict(number="9", retrieved_sources=[self.source])]

    def save(self):
        HybridRetriever._write_corpus(self.cache, self.corpus)
        self.signatures.write_text(json.dumps({self.file: {"doc_sha": self.doc_sha}}), "utf-8")
        (self.root / "index_state.json").write_text(json.dumps(self.index), "utf-8")

    def inspect(self, excluded=()):
        rows = inspect_sources(self.project, self.answers, self.index, set(excluded))
        assert list(rows) == ["7", "9"] and rows["9"] == []
        return rows["7"]

    def stamp(self):
        return input_stamp(self.project, self.answers)

    def rejected(self):
        rows = self.inspect()
        assert rows and all(not row["verified"] and row["reason"] for row in rows)


@pytest.fixture
def case(monkeypatch, tmp_path):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    return Index()


def test_original_normally_removed_corpus_and_location_remain_proven(case):
    assert not case.upload.exists()
    before = case.stamp()
    first, second = case.inspect()
    assert first["verified"] and first["proof"] and "не хранится" in first["proof"]
    assert second["verified"] and second["text"] == case.other["text"] and "таблица" in second["loc"]
    assert first["file"] == case.file and first["sha256"] == case.sha
    assert first["text"] == case.source["snippet"]
    assert before == case.stamp()
    assert not case.upload.exists()


def test_repeated_inputs_return_results_in_source_order(case):
    case.answers[0]["sources"] = [case.other, {}, case.source, case.other]
    rows = case.inspect()
    assert [r["verified"] for r in rows] == [True, False, True, True]
    assert [r["loc"] for r in rows] == [case.other["loc"], "", case.source["loc"], case.other["loc"]]


def test_both_edition_hashes_are_not_interchangeable(case):
    case.signatures.unlink()
    case.rejected()
    case.info["doc_sha"] = case.sha
    case.save()
    case.rejected()
    case.info["doc_sha"] = case.doc_sha
    case.save()
    case.signatures.unlink()
    assert all(r["verified"] for r in case.inspect())


def test_upload_content_in_stamp_even_if_file_date_and_size_match(case):
    empty_stamp = case.stamp()
    case.upload.parent.mkdir(exist_ok=True)
    case.upload.write_bytes(case.raw)
    stamp = case.stamp()
    assert stamp != empty_stamp and "сумма" in case.inspect()[0]["proof"]
    ts = case.upload.stat().st_mtime_ns
    case.upload.write_bytes(b"x" * len(case.raw))
    os.utime(case.upload, ns=(ts, ts))
    assert stamp != case.stamp()
    case.rejected()
    case.upload.write_bytes(b"")
    case.rejected()
    case.upload.unlink()
    assert case.stamp() == empty_stamp and case.inspect()[0]["verified"]


def test_removed_upload_with_recovered_state_without_raw_hash(case):
    case.info.pop("raw_sha")
    case.save()
    first = case.inspect()[0]
    assert first["verified"] and first["sha256"] == ""
    case.upload.parent.mkdir(exist_ok=True)
    case.upload.write_bytes(case.raw)
    case.rejected()


@pytest.mark.parametrize("data", [
    {"loc": "стр. 2"}, {"loc": ""}, {"loc": "стр. 10"}, {"file": "Другой.pdf"},
    {"section": "POS"}, {"version": "Д"}, {"raw_sha": "f"*64}, {"doc_sha": "b"*64},
    {"chunk_index": 1}, {"page_number": 3}, {"error": "файл недоступен"}, {"snippet": ""},
    {"snippet": "…"}, {"snippet": "Температура 5 °C."}, {"snippet": "5 °C."},
    {"snippet": "12"}, {"snippet": "2,5 м."}, {"snippet": "Высота источника 12,50 м."},
    {"snippet": "Высота…м."}, {"snippet": "12.5 м."},
    {"file": "..\\Том 6.1.pdf"}, {"file": "//server/private.pdf"}, {"file": "c:\\private.pdf"},
])
def test_bad_used_source_cannot_borrow_another_page_or_number(case, data):
    case.source.update(data)
    bad, good = case.inspect()
    assert not bad["verified"] and bad["reason"]
    assert good["verified"]


def test_table_is_not_a_page_with_the_same_number(case):
    case.other["loc"] = "стр. 2"
    assert not case.inspect()[1]["verified"]


def test_exclusion_and_current_edition_checked_even_with_matching_text(case):
    assert not case.inspect([case.file.upper()])[0]["verified"]
    version = {"versions": [{"file": case.file, "is_current": False},
                            {"file": "следующая.pdf", "is_current": True}], "current_file": "следующая.pdf"}
    (case.root / "versions.json").write_text(json.dumps({"groups": {"источник": version}}), "utf-8")
    case.rejected()


@pytest.mark.parametrize("part", ["deleted", "state", "global", "unreadable", "signatures",
                                  "pending", "skipped", "empty", "wrong_hash", "wrong_count",
                                  "wrong_section", "wrong_project", "page", "other_edition", "incomplete"])
def test_damage_or_switching_always_fails_closed(case, part):
    if part == "deleted":
        case.cache.unlink()
    elif part == "state":
        case.index["status"] = "paused"
    elif part == "global":
        case.index["files"] = {}
    elif part == "unreadable":
        case.cache.write_bytes(b"not a corpus")
    elif part == "signatures":
        case.signatures.write_text(json.dumps({case.file: {"doc_sha": "4"*64}}), "utf-8")
    elif part == "pending":
        q = case.root.parent.parent / "qdrant"
        q.mkdir(exist_ok=True)
        (q / ".reindex-pending.json").write_text("{}", "utf-8")
    elif part in ("skipped", "empty"):
        case.info["status"] = part
        case.save()
    elif part == "wrong_hash":
        case.corpus.ids[0] = "incorrect"
        case.save()
    elif part == "wrong_count":
        case.info["chunks"] += 1
        case.save()
    elif part == "wrong_section":
        case.info["section"] = "POS"
        case.save()
    elif part == "wrong_project":
        case.corpus.payloads[0]["project"] = "Другой"
        case.save()
    elif part == "page":
        case.corpus.payloads[1]["page_number"] = 5
        case.save()
    elif part == "other_edition":
        case.corpus.payloads[0]["doc_sha"] = "8"*64
        case.save()
    else:
        case.corpus.payloads.pop()
        case.save()
    case.rejected()


def test_stamp_and_verification_ignore_neither_cache_nor_signatures(case):
    assert case.inspect()[0]["verified"]
    before = case.stamp()
    ts = case.cache.stat().st_mtime_ns
    raw = case.cache.read_bytes()
    altered = raw.replace(b"12,5", b"17,5")
    assert raw != altered and len(raw) == len(altered)
    case.cache.write_bytes(altered)
    os.utime(case.cache, ns=(ts, ts))
    assert case.stamp() != before
    case.rejected()
    other = case.stamp()
    case.signatures.unlink()
    assert case.stamp() != other


def test_cache_holds_data_only_no_objects_or_trailing_bytes(case):
    # Даже безобидный объект даты требует восстановления класса Python.
    raw = case.cache.read_bytes()
    for data in (raw[:-1], raw + b"suffix", pickle.dumps(date(2026, 12, 1))):
        case.cache.write_bytes(data)
        case.rejected()


def test_long_snippet_window_matches_without_inventing_its_ends(case):
    t = "Вступление. " + "Рассмотрена высота сооружения 12,5 м. " * 16
    case.corpus.payloads[0]["text"] = case.corpus.texts[0] = t
    case.corpus.ids[0] = deterministic_id(case.file, "стр. 1", "0", t)
    case.save()
    case.source["snippet"] = "…" + t[20:319]
    assert case.inspect()[0]["verified"]
    case.source["snippet"] = case.source["snippet"].replace("12,5", "12,6", 1)
    assert not case.inspect()[0]["verified"]


def test_removed_live_index_never_uses_stale_argument(case):
    (case.root / "index_state.json").unlink()
    case.rejected()
    assert not (case.root / "index_state.json").exists()


def test_unknown_project_read_does_not_create_directory(monkeypatch, tmp_path):
    home = tmp_path / "home"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(home))
    answers = [dict(number="1", sources=[dict(file="Том.pdf", loc="стр. 1", snippet="Цитата")])]
    result = inspect_sources("нет", answers, {}, set())
    assert not result["1"][0]["verified"]
    assert input_stamp("нет", answers)
    assert not home.exists()


@pytest.mark.parametrize("tag,allowed", [(0x9000001A, True), (0x9000F01A, True), (0xA000000C, False),
                                         (0xA0000003, False), (0, False)])
def test_cloud_file_tags_are_not_symbolic_links(case, monkeypatch, tag, allowed):
    from pathlib import Path
    from types import SimpleNamespace
    real = Path.lstat

    def tagged(path):
        info = real(path)
        if path == case.upload:
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0x400, st_reparse_tag=tag)
        return info

    case.upload.parent.mkdir(exist_ok=True)
    case.upload.write_bytes(case.raw)
    monkeypatch.setattr(Path, "lstat", tagged)
    assert case.inspect()[0]["verified"] is allowed
