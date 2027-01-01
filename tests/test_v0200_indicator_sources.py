"""Показатели проекта после смены редакции рабочей книги."""

import json
import os
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import openpyxl
import pytest

from app.gui import server
from pmoos.config import load_config
from pmoos.data import duration, indicator_sources, registry as R
from pmoos.index import embeddings, indexer, vectorstore
from pmoos.paths import project_paths
from pmoos.pipeline import section_gen, volumes
from pmoos.retrieval import hybrid

P = "Контроль редакции"
KEY = "area_build"


class Embed:
    def __init__(self, cfg):
        self.dim = 8

    def embed_documents(self, texts, **kwargs):
        return np.ones((len(texts), 8), dtype=np.float32)


def write(f, area=271, *, edition="А", second=False, hidden=False):
    book = openpyxl.Workbook()
    book.active.title = "Показатели"
    if second:
        book.create_sheet("Обоснование")
    for ws in book:
        ws.append([f"Площадь застройки {area} м²."])
        ws.append(["Срок строительства составляет 14 месяцев."])
        ws.append(["Редакция", edition])
        ws.row_dimensions[1].hidden = hidden
    book.save(f)


@pytest.fixture
def book(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(embeddings, "Embedder", Embed)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda *a, **kw: True)
    monkeypatch.setattr(hybrid, "_preload_ml", lambda *a, **kw: None)
    f = project_paths(P)["uploads"] / "ПОС том 5.1.xlsx"
    f.parent.mkdir(exist_ok=True, parents=True)
    write(f)
    try:
        yield f
    finally:
        vectorstore._close_all()


def run(rebuild=False, keep=True):
    cfg = load_config()
    cfg.set("storage.keep_sources", keep)
    cfg.set("qdrant.mode", "embedded")
    try:
        state = indexer.run_indexing(P, cfg, reindex=rebuild)
        assert state["status"] == "done", state["message"]
        return state
    finally:
        vectorstore._close_all()


def raw():
    return R.registry_path(P).read_bytes()


def row(key=KEY):
    return next(x for x in server.api_registry({"project": P}, {})["rows"] if x["key"] == key)


def choose(r, **extra):
    return server.api_reg_choose(
        {}, dict(project=P, key=r["key"], value=r["variants"][0]["value"], stamp=r["stamp"], **extra)
    )


def docs(key=KEY):
    return duration.for_documents(R.load_registry(P)["indicators"])[key]


@pytest.mark.parametrize("value,hidden", [(419, False), (271, False), (271, True)])
@pytest.mark.parametrize("key", [KEY, "duration"])
def test_before_and_after(book, key, value, hidden):
    run()
    choose(row(key))
    shown = row(key)
    assert shown["excel_text"] and "Редакция" in shown["excel_text"]
    old = raw()
    sig = section_gen._source_signature(P)
    write(book, value, edition="Б", hidden=hidden)
    assert section_gen._source_signature(P) != sig
    assert row(key)["excel_blocked"] and not row(key)["variants"]
    assert not docs(key)["value"]
    assert not section_gen._generation_indicators(P)[key]["value"]
    with pytest.raises(ValueError, match="изменился"):
        choose(shown)
    with pytest.raises(ValueError):
        server.api_scan(dict(project=P, key=key, stamp=shown["stamp"]), {})
    assert raw() == old
    run(True)
    now = row(key)
    assert now["excel_blocked"] and now["stamp"] != shown["stamp"] and not now["excel_text"]
    assert not docs(key)["value"]
    with pytest.raises(ValueError, match="изменился"):
        choose(shown)
    if hidden and key == KEY:
        assert not now["variants"]
    else:
        choose(now)
        assert docs(key)["value"] == ("14" if key == "duration" else str(value))
        assert not row(key)["excel_review"]


def test_identical_replacement_then_removed_upload(book):
    run()
    choose(row())
    old = raw()
    same = book.read_bytes()
    book.write_bytes(same)
    assert docs()["value"] == "271"
    book.unlink()
    assert docs()["value"] == "271"
    assert row()["excel_text"]
    assert raw() == old


def test_same_size_and_mtime(book):
    run()
    stat = book.stat()
    b = bytearray(book.read_bytes())
    b[-8] ^= 1
    book.write_bytes(b)
    os.utime(book, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert row()["previous_value"] == "271"
    assert not docs()["value"]


def test_manual_separate_from_filtered_display(book):
    run()
    choose(row())
    before = json.loads(raw())["indicators"][KEY]
    write(book, 499)
    R.set_value(P, "duration", "36", note="Уточнение")
    assert json.loads(raw())["indicators"][KEY] == before
    assert docs("duration")["value"] == "36"
    assert row("duration")["manual"] and not row("duration")["excel_blocked"]
    run(True)
    assert docs("duration")["note"] == "Уточнение"
    assert not docs()["value"]
    R.set_value(P, KEY, "333", stamp=row()["stamp"])
    assert docs()["value"] == "333"


@pytest.mark.parametrize(
    "field",
    [
        "excel_text",
        "raw_sha",
        "doc_sha",
        "chunk_index",
        "loc",
        "chunk_id",
        "excel_rule",
        "excel_proof",
        "section",
        "file",
        "quote",
        "value",
        "unit",
    ],
)
def test_proof_fields(book, field):
    run()
    choose(row())
    data = json.loads(raw())
    rec = data["indicators"][KEY]
    (rec if field in {"value", "unit"} else rec["provenance"])[field] = "другое"
    R.save_registry(P, data)
    assert not docs()["value"]
    assert row()["excel_blocked"]
    assert row()["variants"]


@pytest.mark.parametrize(
    "field",
    [
        "raw_sha",
        "doc_sha",
        "chunks",
        "section",
        "excel_rule",
        "status",
        "error",
        "missing",
        "pending",
        "conflict",
        "broken",
    ],
)
def test_state_changes(book, field):
    run()
    p = project_paths(P)["index_state"]
    data = json.loads(p.read_bytes())
    if field == "missing":
        data["files"].pop(book.name)
    elif field == "conflict":
        data["edition_conflict"] = True
    elif field == "pending":
        from pmoos.index import registry_sync

        with patch.object(registry_sync, "pending", return_value=True):
            assert not docs()["value"] and not row()["variants"]
        return
    else:
        data["files"][book.name][field] = "ошибка"
    p.write_text("[" if field == "broken" else json.dumps(data), "utf-8")
    assert not docs()["value"]
    assert not row()["variants"]


def test_inactive_and_io_failure(book):
    run()
    with patch("pmoos.versioning.versions.inactive_files", return_value={book.name}):
        assert not docs()["value"]
    with patch.object(indicator_sources, "_digest", side_effect=PermissionError()):
        assert not docs()["value"]
    with patch.object(indicator_sources, "_digest", wraps=indicator_sources._digest) as digest:
        assert docs()["value"] == "271"
        assert digest.call_count == 1


@pytest.mark.parametrize("index", [None, True, False, -1, 2, "1", 0.0, 0, 1])
def test_identical_values_two_addresses(book, index):
    write(book, second=True)
    run()
    visible = row()
    (variant,) = visible["variants"]
    assert len(variant["evidence"]) == 2 and all(e["excel_text"] for e in variant["evidence"])
    with pytest.raises(ValueError):
        server.api_scan(dict(project=P, key=KEY, vi="0", stamp=visible["stamp"]), {})
    if type(index) is not int or index not in (0, 1):
        before = raw()
        with pytest.raises(ValueError):
            choose(visible, source_index=index)
        assert raw() == before
    else:
        choose(visible, source_index=index)
        assert row()["source"] == variant["evidence"][index]["src"]
        assert row()["excel_text"] == variant["evidence"][index]["excel_text"]


@pytest.mark.parametrize("case", ["missing", "replaced", "old", "wrong", "failed"])
def test_collection_refuses_to_replace_good_registry(book, case, monkeypatch):
    run()
    before = raw()
    prov = docs()["provenance"]
    payload = dict(prov, project=P, text=prov["excel_text"])
    if case == "wrong":
        payload["text"] += " подмена"
    if case == "old":
        payload.pop("raw_sha")
    if case == "replaced":
        write(book, 700)
    points = [] if case == "missing" else [SimpleNamespace(id=prov["chunk_id"], payload=payload)]
    store = SimpleNamespace(client=lambda: store, scroll=lambda **kw: (points, None), close=lambda: None)
    if case == "failed":
        with patch.object(R, "extract_from_index", side_effect=OSError()):
            state = run(True, keep=False)
        assert "Не удалось собрать показатели" in state["message"] and book.exists()
    else:
        monkeypatch.setattr(vectorstore, "VectorStore", lambda cfg, dim: store)
        with pytest.raises(ValueError):
            R.extract_from_index(P, cfg=object())
    assert raw() == before


@pytest.mark.parametrize("mode", ["manual", "chosen", "auto"])
def test_legacy_rule_without_binding(book, mode):
    run()
    data = json.loads(raw())
    rec = data["indicators"][KEY]
    rec["source"] = mode
    rec["provenance"].pop("excel_proof")
    rec["variants"][0]["sources"][0].pop("excel_proof")
    R.save_registry(P, data)
    assert not row()["variants"]
    assert bool(docs()["value"]) == (mode == "manual")


def test_two_complexes_and_same_number(monkeypatch, book):
    run()
    monkeypatch.setattr(volumes, "pk_of", lambda token, project: {"5.1": "1", "5.2": "2"}.get(token))
    a = {"file": "ПОС том 5.1.pdf", "section": "POS", "loc": "Лист 1"}
    b = dict(a, loc="Лист 2")
    c = dict(a, file="ПОС том 5.2.pdf")
    alt = dict(a, file="ПОС том 5.1.pdf")
    variants = [dict(value="45", sources=[a, b]), dict(value="98", sources=[c, alt], count=4)]
    rec = dict(value="45", source="chosen", provenance=b, variants=variants)
    assert volumes.passport(P, indicators={"workers": rec})["1"]["workers"]["loc"] == "Лист 2"
    a["file"] = b["file"] = book.name
    indicator_sources.review(P, {"indicators": {"workers": rec}})
    pp = volumes.passport(P, indicators={"workers": rec})
    assert "1" not in pp and pp["2"]["workers"]["value"] == "98"
    records = duration.for_documents({"workers": rec})
    records["workers"]["variants"] = []
    assert not volumes.passport(P, indicators=records)


@pytest.mark.parametrize("with_indicators", [True, False])
def test_changed_upload_blocks_search_and_new_generation(book, with_indicators):
    from pmoos.index.registry_sync import check_search

    run()
    if not with_indicators:
        R.registry_path(P).unlink()
    original = book.read_bytes()
    write(book, 712)
    with pytest.raises(ValueError, match="другая редакция"):
        check_search(P)
    with pytest.raises(ValueError, match="другая редакция"):
        section_gen.run_section_gen(
            P, retrieve=lambda *args: pytest.fail("поиск"), chat=lambda *args: pytest.fail("запрос")
        )
    book.write_bytes(original)
    assert check_search(P)["files"][book.name]["status"] == "done"


def test_exact_selected_volume_not_first_one(book, monkeypatch):
    from pmoos.versioning.versions import analyze_versions

    write(book.with_name("ПОС том 5.2.xlsx"), edition="Второй")
    run()
    analyze_versions(P)
    r = row()
    source = r["variants"][0]["evidence"][1]
    choose(r, source_index=1)
    assert section_gen._generation_indicators(P)[KEY]["value"] == "271"
    monkeypatch.setattr(
        section_gen,
        "_single_pk",
        lambda files, valid: ("2", volumes.volume_token(files[0])) if len(files) == 1 else (None, ""),
    )
    selected = next(d for d in section_gen.indicator_records(P) if d["key"] == KEY)
    assert source["src"].startswith(selected["file"])
    assert selected["pk"] == "2" and selected["tok"] == volumes.volume_token(selected["file"])


def test_search_reuses_read_but_recognizes_new_file(book):
    from pmoos.index.registry_sync import check_search

    run()
    indicator_sources._read_book.cache_clear()
    check_search(P)
    check_search(P)
    info = indicator_sources._read_book.cache_info()
    assert info.hits >= 1 and info.misses == 1
    write(book, 723)
    with pytest.raises(ValueError, match="другая редакция"):
        check_search(P)
    assert indicator_sources._read_book.cache_info().misses == 2


@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize(
    "case", ["book", "manual", "answer", "uprza", "changed", "fail", "corrupt", "normal"]
)
def test_draft_rechecks_snapshot_and_preserves_original(book, tmp_path, monkeypatch, case, old):
    from docx import Document
    from docx.document import Document as Word
    from pmoos.output import section_draft, uprza_import
    from zipfile import BadZipFile

    run()
    choose(row())
    dest = tmp_path / "Каркас.docx"
    if old:
        dest.write_bytes(b"prior")
    save = Word.save

    def writing(doc, path):
        save(doc, path)
        if case == "book":
            write(book, 499)
        elif case == "manual":
            R.set_value(P, KEY, "939")
        elif case == "answer":
            project_paths(P)["answers"].write_text(
                json.dumps({"answers": [{"number": "4", "status": "accepted"}]}), "utf8"
            )
        elif case == "uprza":
            result = uprza_import.results_path(P)
            result.parent.mkdir(parents=True, exist_ok=True)
            result.write_text('{"rows":[]}', "utf8")
        elif case == "changed":
            dest.write_bytes(b"edited")
        elif case == "fail":
            raise OSError("сбой")
        elif case == "corrupt":
            from pathlib import Path

            Path(path).write_bytes(b"broken")

    monkeypatch.setattr(Word, "save", writing)
    if case == "normal":
        out = section_draft.build_section_draft(P, out_path=dest)
        assert out == dest and "271" in {r.cells[1].text for r in Document(out).tables[0].rows}
    else:
        expected = {"fail": OSError, "corrupt": BadZipFile}.get(case, ValueError)
        with pytest.raises(expected):
            section_draft.build_section_draft(P, out_path=dest)
        if case == "changed":
            assert dest.read_bytes() == b"edited"
        elif old:
            assert dest.read_bytes() == b"prior"
        else:
            assert not dest.exists()
    assert not list(tmp_path.glob("*.tmp.docx"))


@pytest.mark.parametrize("space", [" ", "\u00a0", "\u202f"])
def test_pdf_spaces(space):
    text = space.join(["Численность", "работающих", "64", "чел."])
    assert R._scan_text(text, R._BY_KEY["workers"]) == ["64"]


@pytest.mark.parametrize("pdf_first", [True, False])
def test_mixed_book_and_pdf_keep_exact_page(book, monkeypatch, pdf_first):
    run()
    prov = docs()["provenance"]
    page = SimpleNamespace(
        id="pdf",
        payload=dict(file="ПОС том 5.3.pdf", section="POS", loc="стр. 1", text="Площадь застройки 271 м²."),
    )
    excel = SimpleNamespace(id=prov["chunk_id"], payload=dict(prov, project=P, text=prov["excel_text"]))
    points = [page, excel] if pdf_first else [excel, page]
    store = SimpleNamespace(client=lambda: store, scroll=lambda **kw: (points, None), close=lambda: None)
    monkeypatch.setattr(vectorstore, "VectorStore", lambda cfg, dim: store)
    monkeypatch.setattr(R, "render_source_page", lambda p, f, loc: b"page" if f.endswith(".pdf") else None)
    R.extract_from_index(P, cfg=object())
    monkeypatch.setattr(R, "render_source_page", lambda *a: None)
    shown = row()
    index = 0 if pdf_first else 1
    assert (
        server.api_scan(dict(project=P, key=KEY, vi="0", si=str(index), stamp=shown["stamp"]), {})[1]
        == b"page"
    )
    choose(shown, source_index=index)
    assert server.api_scan(dict(project=P, key=KEY, stamp=row()["stamp"]), {})[1] == b"page"
    assert docs()["exact_source"]


@pytest.mark.parametrize(
    "part", ["word/document.xml", "word/styles.xml", "word/_rels/document.xml.rels", "[Content_Types].xml"]
)
def test_well_packed_invalid_xml_preserves_draft(book, tmp_path, monkeypatch, part):
    from docx.document import Document as Word
    from docx import Document
    from pmoos.output.section_draft import build_section_draft
    from zipfile import ZipFile

    target = tmp_path / "Каркас.docx"
    doc = Document()
    doc.add_paragraph("Сохранённый документ")
    doc.save(target)
    prior = target.read_bytes()
    save = Word.save

    def damaged(doc, path):
        save(doc, path)
        with ZipFile(path) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        assert part in parts
        parts[part] = b"<incomplete"
        with ZipFile(path, "w") as z:
            for n, data in parts.items():
                z.writestr(n, data)
        with ZipFile(path) as z:
            assert not z.testzip()

    monkeypatch.setattr(Word, "save", damaged)
    with pytest.raises(ValueError, match="не читается"):
        build_section_draft(P, out_path=target)
    assert target.read_bytes() == prior
    assert Document(target).paragraphs[0].text == "Сохранённый документ"
    assert not list(tmp_path.glob("*.tmp.docx"))
