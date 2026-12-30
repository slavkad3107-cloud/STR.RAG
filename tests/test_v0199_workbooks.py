"""Книга как материал проекта. Видимые данные, адреса и старый индекс."""

import hashlib
from unittest.mock import patch
from zipfile import ZipFile

import numpy as np
import openpyxl
import pytest

from pmoos.config import load_config
from pmoos.data import registry
from pmoos.excel_cells import PRINT_COLUMNS
from pmoos.index import embeddings, indexer, registry_sync, vectorstore
from pmoos.ingest import workbook
from pmoos.ingest.dedup import doc_fingerprint
from pmoos.ingest.loaders import extract_file
from pmoos.paths import project_paths
from pmoos.pipeline import volumes, section_gen, volume_tables
from pmoos.retrieval import hybrid


def _example(path, *, state="visible", copy="Для печати", original="Данные"):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = original
    ws.sheet_state = state
    ws.append(["Номер", "Адрес", "Комментарий"])
    ws.append([12, "Новый адрес", "Свежая редакция"])
    ws["A2"].number_format = "0000"
    snap = wb.create_sheet(copy)
    snap.append([original])
    snap.append(PRINT_COLUMNS)
    snap.append(["1\nB2", "Адрес", "Старая редакция"])
    wb.save(path)
    return wb


def _save(tmp_path, wb, suffix=".xlsx"):
    path = tmp_path / ("Форма" + suffix)
    wb.save(path)
    return path


def _text(pages):
    return "\n".join(p["text"] for p in pages)


@pytest.mark.parametrize("ext", [".xlsx", ".XLSM"])
@pytest.mark.parametrize("name", ["Для печати", "Архив", "Раздел 7"])
@pytest.mark.parametrize("hidden", ["visible", "hidden", "veryHidden"])
def test_snapshot_is_never_an_extra_source(tmp_path, ext, name, hidden):
    f = tmp_path / ("Пример" + ext)
    wb = _example(f, copy=name)
    wb[name].sheet_state = hidden
    wb.save(f)
    digest = hashlib.sha256(f.read_bytes()).digest()
    pages = extract_file(f)
    assert len(pages) == 1
    assert "0012 | Новый адрес | Свежая редакция" in _text(pages)
    assert "Старая редакция" not in _text(pages)
    assert name in pages[0]["excel_notes"][0]
    assert pages[0]["loc"] == "лист 'Данные', строки 1–2"
    assert digest == hashlib.sha256(f.read_bytes()).digest()


@pytest.mark.parametrize("status", ["hidden", "veryHidden", "renamed", "deleted", "empty", "only_formula"])
def test_original_must_be_visible_and_contain_data(tmp_path, status):
    f = tmp_path / "Форма.xlsx"
    wb = _example(f)
    ws = wb.active
    if status == "deleted":
        wb.remove(ws)
    elif status == "renamed":
        ws.title = "История"
    elif status in ("hidden", "veryHidden"):
        ws.sheet_state = status
    else:
        ws.delete_rows(1, 2)
        if status == "only_formula":
            ws["A1"] = "=1+2"
    wb.save(f)
    with pytest.raises(ValueError, match="видимый исходный лист"):
        extract_file(f)


@pytest.mark.parametrize("field", ["A2", "B2", "C2", "A1", "offset"])
def test_damaged_snapshot(tmp_path, field):
    f = tmp_path / "Листы.xlsx"
    wb = _example(f)
    if field == "offset":
        wb.worksheets[1].insert_rows(1)
    else:
        wb.worksheets[1][field] = "ошибка"
    wb.save(f)
    with pytest.raises(ValueError, match="печатн"):
        extract_file(f)


@pytest.mark.parametrize("title", ["Для печати", "Печать · Контроль", "Таблица 2"])
def test_legitimate_sheet_name_or_shared_headings(tmp_path, title):
    wb = openpyxl.Workbook()
    ws = wb.create_sheet(title)
    ws.append(["Технические параметры"])
    ws.append(["№ / ячейка", "Графа", "Проверено"])
    ws.append(["A7", "Показатель", "Сохраняется"])
    pages = extract_file(_save(tmp_path, wb))
    assert "Сохраняется" in _text(pages)
    assert "excel_notes" not in pages[0]


@pytest.mark.parametrize("ext", [".xlsx", ".xlsm"])
@pytest.mark.parametrize("state", ["hidden", "veryHidden"])
@pytest.mark.parametrize("mode", ["group", "filter", "manual", "height", "width", "format"])
def test_hidden_rows_cells_and_ranges_do_not_shift_values(tmp_path, ext, state, mode):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Таблица 19"
    ws.append(["Шифр", "B", None, "D", "Число"])
    ws["A7"] = 13
    ws["A7"].number_format = "0000"
    ws["E7"] = 0
    if mode in ("group", "width", "format"):
        for cell in ["B7", "C7", "D7"]:
            ws[cell] = "УСТАРЕЛО"
        if mode == "format":
            for cell in ["B7", "C7", "D7"]:
                ws[cell].number_format = ";;;"
        else:
            ws.column_dimensions.group("B", "D", hidden=mode == "group")
            if mode == "width":
                ws.column_dimensions["B"].width = 9
    else:
        ws["E3"] = "УСТАРЕЛО"
        if mode == "height":
            ws.row_dimensions[3].height = 13
        else:
            ws.row_dimensions[3].hidden = True
            if mode == "filter":
                ws.auto_filter.ref = "A1:E7"
    ws.row_dimensions[7].outlineLevel = 1
    ws.row_dimensions[7].collapsed = True
    hidden = wb.create_sheet("Ранее")
    hidden["A1"] = "НЕИСПОЛЬЗУЕМОЕ"
    hidden.sheet_state = state
    f = _save(tmp_path, wb, ext)
    # Excel пишет нули, openpyxl при сохранении нулевую высоту/ширину опускает.
    _rewrite(f, [(b'width="9"', b'width="0"'), (b'ht="13"', b'ht="0"'), (b"A1:E7", b"A1:A1")])
    pages = extract_file(f)
    assert pages[0]["loc"] == "лист 'Таблица 19', строки 1–7"
    assert "0013 |  |  |  | 0" in _text(pages)
    assert "УСТАРЕЛО" not in _text(pages) and "НЕИСПОЛЬЗУЕМОЕ" not in _text(pages)
    assert len(pages[0]["excel_notes"]) == 2


def _rewrite(f, changes):
    other = f.with_suffix(".tmp")
    with ZipFile(f) as old, ZipFile(other, "w") as new:
        for name in old.namelist():
            data = old.read(name)
            if name == "xl/worksheets/sheet1.xml":
                for src, dst in changes:
                    data = data.replace(src, dst)
            new.writestr(name, data)
    other.replace(f)


@pytest.mark.parametrize("kind", ["empty", "blank", "hidden", "formula", "error", "masked"])
def test_without_visible_data_never_success(tmp_path, kind):
    wb = openpyxl.Workbook()
    ws = wb.active
    if kind == "blank":
        ws["A1"] = " \n"
    if kind == "hidden":
        ws["C3"] = 56
        ws.column_dimensions["C"].hidden = True
    if kind == "formula":
        ws["A1"] = "=2+2"
    if kind == "error":
        ws["A1"] = "#DIV/0!"
    if kind == "masked":
        ws["B4"] = 17
        ws["B4"].number_format = ";;;"
    with pytest.raises(ValueError, match="видимых значений"):
        extract_file(_save(tmp_path, wb))


@pytest.mark.parametrize("cached", ["", "0", "17"])
def test_only_saved_formula_values_with_warnings(tmp_path, cached):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Проверка", "=3+14", "#REF!", False])
    path = _save(tmp_path, wb)
    _rewrite(path, [(b"<v></v>", f"<v>{cached}</v>".encode())])
    pages = extract_file(path)
    assert _text(pages) == f"Проверка | {cached} |  | False"
    note = pages[0]["excel_notes"][0]
    assert "ошибок Excel — 1" in note
    assert f"без результата — {int(not cached)}" in note


@pytest.mark.parametrize("other", ["Ведомость 2025", "Расчёт 2026", "Расчёт 2025"])
@pytest.mark.parametrize("row", [1, 17])
def test_fingerprint_uses_location(tmp_path, other, row):
    wb = openpyxl.Workbook()
    wb.active.title = "Расчёт 2025"
    wb.active["A1"] = "Одинаковые значения"
    a = extract_file(_save(tmp_path, wb))
    wb.active.title = other
    if row > 1:
        wb.active.insert_rows(1, row - 1)
    b = extract_file(_save(tmp_path, wb))
    assert _text(a) == _text(b)
    assert (doc_fingerprint(a) == doc_fingerprint(b)) == (other == "Расчёт 2025" and row == 1)


@pytest.mark.parametrize("ext", [".xlsx", ".XLSM"])
@pytest.mark.parametrize("neighbors", [0, 2])
@pytest.mark.parametrize("merge", [False, True])
@pytest.mark.parametrize("idx", [0, 1, 2])
def test_adjacent_sheets_or_row_groups_are_not_concatenated(ext, neighbors, merge, idx):
    file = "Том" + ext
    index = {}
    for i, loc in enumerate(
        ("лист 'Итог 2025', строка 1", "лист 'Смета 2025', строка 1", "лист 'Смета 2025', строка 8")
    ):
        index[file, i] = dict(
            id=str(i), text=str(i), is_table=True, payload=dict(file=file, loc=loc, chunk_index=i)
        )
        assert section_gen._page_key(loc) == loc
    assert hybrid._neighbors(index, file, idx, neighbors, merge, set(), set()) == {idx}


@pytest.mark.parametrize("state", ["no_record", "old", "current"])
@pytest.mark.parametrize("point", ["old", "current", "unknown"])
def test_legacy_excel_cannot_be_confirmed_by_hash_alone(state, point):
    name = "Книга.xlsx"
    info = dict(status="done", chunks=1, doc_sha="a" * 64)
    item = dict(file=name, doc_sha=info["doc_sha"])
    if state == "current":
        info["excel_rule"] = workbook.RULE
    if point == "current":
        item["excel_rule"] = workbook.RULE
    if point == "unknown":
        item["excel_rule"] = "bad"
    st = {"files": {} if state == "no_record" else {name: info}}
    assert registry_sync.matching_points(st, [item]) == (state == "current" and point == "current")
    assert bool(workbook.notices(st)) == (state == "old")


def test_excel_no_fallback_to_old_snippet_even_without_cache():
    a = dict(sources=[dict(file="Книга.xlsx", loc="лист 'Итог'", snippet="ЗАПРЕЩЕНО")])
    assert volumes.source_texts(None, a) == []


class _Embed:
    def __init__(self, cfg):
        self.dim = 8

    def embed_documents(self, texts, **kwargs):
        data = np.zeros((len(texts), 8), dtype=np.float32)
        for i, t in enumerate(texts):
            data[i, 1 if "Новый адрес" in t else 0] = 1
        return data


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(embeddings, "Embedder", _Embed)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda *a, **kw: True)
    monkeypatch.setattr(hybrid, "_preload_ml", lambda *a, **kw: None)
    cfg = load_config()
    cfg.set("storage.keep_sources", False)
    cfg.set("qdrant.mode", "embedded")
    project = "Учебный проект"
    root = project_paths(project)
    f = root["uploads"] / "Книга.xlsx"
    f.parent.mkdir(parents=True, exist_ok=True)
    wb = _example(f, original="Адреса 2025")
    ws = wb.create_sheet("Смета 2025")
    ws.append(["Затраты", "Показатель"])
    ws.append([12, "Соседняя вкладка"])
    wb.save(f)
    try:
        yield project, cfg, f
    finally:
        vectorstore._close_all()


def _run(p, cfg, reset=False):
    with (
        patch.object(registry, "extract_from_index", return_value={}),
        patch.object(registry, "summary", return_value={"заполнено": 0}),
    ):
        try:
            return indexer.run_indexing(p, cfg, reindex=reset)
        finally:
            vectorstore._close_all()


@pytest.mark.parametrize("reset", [False, True])
def test_local_sqlite_search_and_reopening(project, reset):
    p, cfg, f = project
    before = f.read_bytes()
    st = _run(p, cfg)
    if reset:
        st = _run(p, cfg, True)
    assert st["status"] == "done", st.get("message")
    assert st["files"][f.name]["excel_rule"] == workbook.RULE
    assert st["files"][f.name]["chunks"] == 2
    assert f.read_bytes() == before
    assert "печатная копия" in workbook.notices(st)[0]
    for _ in range(2):
        store = vectorstore.VectorStore(cfg, 8)
        ret = hybrid.HybridRetriever(cfg, embedder=_Embed(cfg), store=store, reranker=object())
        try:
            corp = ret._load_corpus(p)
            assert all(
                pl["excel_rule"] == workbook.RULE and pl.get("page_number") is None for pl in corp.payloads
            )
            assert "Старая редакция" not in "\n".join(corp.texts)
            assert registry_sync.base_documents(store, p)[f.name]["excel_rule"] == workbook.RULE
            assert not workbook.unverified(p, corp.payloads)
            assert len(volume_tables.volume_chunks(p, [f.name], corp)) == 2
            key = "лист 'Адреса 2025', строки 1–2"
            a = {"sources": [dict(file=f.name, loc=key, snippet="Старая редакция")]}
            texts = volumes.source_texts(p, a)
            assert len(texts) == 1
            assert "Новый адрес" in texts[0][1]
            assert "Соседняя вкладка" not in texts[0][1]
            q = _Embed(cfg).embed_documents(["Новый адрес"])[0]
            assert "Новый адрес" in store.search(p, q)[0]["text"]
        finally:
            ret.close()


@pytest.mark.parametrize("scenario", ["identical", "duplicate", "broken", "incomplete"])
def test_old_index_requires_review_and_safe_replacement(project, scenario):
    p, cfg, f = project
    st = _run(p, cfg)
    assert st["status"] == "done"
    st["files"][f.name].pop("excel_rule")
    st["files"][f.name].pop("excel_notes")
    indexer.write_state(p, st)
    if scenario == "duplicate":
        f.with_name("Другая.xlsx").write_bytes(f.read_bytes())
    if scenario == "incomplete":
        _example(f, state="hidden")
    if scenario == "broken":
        f.write_bytes(b"broken")
    digests = {x.name: x.read_bytes() for x in f.parent.glob("*.xlsx")}
    with pytest.raises(ValueError, match="Обновите индекс Excel"):
        registry_sync.check_search(p)
    with pytest.raises(ValueError, match="Обновите индекс Excel"):
        registry.extract_from_index(p, cfg)
    blocked = _run(p, cfg)
    assert blocked["status"] == "paused" and f.name in blocked["message"]
    assert {x.name: x.read_bytes() for x in f.parent.glob("*.xlsx")} == digests
    final = _run(p, cfg, True)
    if scenario in ("broken", "incomplete"):
        assert final["status"] in ("paused", "error")
        assert final["files"][f.name] == st["files"][f.name]
        assert f.exists()
    else:
        assert final["status"] == "done", final.get("message")
        assert not workbook.old_books(registry_sync.check_search(p))
        assert f.exists()
        assert {x.name: x.read_bytes() for x in f.parent.glob("*.xlsx")} == digests


@pytest.mark.parametrize("mode", ["manual", "chosen", "auto"])
def test_legacy_indicator_not_used_as_new_evidence(project, mode):
    p, cfg, f = project
    prov = {"file": f.name, "loc": "лист 'Ранее'"}
    rec = dict(source=mode, value="123", provenance=prov, variants=[dict(value="123", sources=[prov])])
    registry.save_registry(p, {"indicators": {"duration": rec}})
    path = registry.registry_path(p)
    before = path.read_bytes()
    current = registry.load_registry(p)["indicators"]["duration"]
    assert current["value"] == ("" if mode == "auto" else "123")
    assert not current["variants"]
    assert current["excel_review"]
    assert path.read_bytes() == before


@pytest.mark.parametrize("old", [None, "manual", "chosen", "auto"])
def test_collection_reads_visible_cell_and_keeps_expert_decision(project, old):
    p, cfg, f = project
    wb = openpyxl.load_workbook(f)
    wb.active["C3"] = "Срок строительства составляет 14 месяцев."
    wb.active["C4"] = "Срок строительства составляет 71 месяц."
    wb.active.row_dimensions[4].hidden = True
    wb.worksheets[1]["C4"] = "Срок строительства составляет 91 месяц."
    wb.save(f)
    assert _run(p, cfg)["status"] == "done"
    if old:
        prov = dict(file=f.name, loc="лист 'Для печати'")
        registry.save_registry(p, {"indicators": {"duration": dict(source=old, value="32", provenance=prov)}})
    try:
        registry.extract_from_index(p, cfg)
    finally:
        vectorstore._close_all()
    rec = registry.load_registry(p)["indicators"]["duration"]
    assert rec["value"] == ("32" if old in ("manual", "chosen") else "14")
    assert [v["value"] for v in rec["variants"]] == ["14"]
    assert rec["variants"][0]["sources"][0]["excel_rule"] == workbook.RULE
    if old in ("chosen", "manual"):
        assert "новыми вариантами" in rec["excel_review"]
        registry.choose_variant(p, "duration", "14", stamp=registry.row_stamp(rec))
        chosen = registry.load_registry(p)["indicators"]["duration"]
        assert chosen["value"] == "14" and "excel_review" not in chosen


@pytest.mark.parametrize("missing", ["records", "rule", "conflict", "pending", "payload", "wrong", "other"])
def test_persistent_corpus_requires_current_rules(project, missing):
    p, cfg, f = project
    state = _run(p, cfg)
    store = vectorstore.VectorStore(cfg, 8)
    ret = hybrid.HybridRetriever(cfg, embedder=_Embed(cfg), store=store, reranker=object())
    try:
        corp = ret._load_corpus(p)
        assert "Новый адрес" in volumes._project_corpus(p)["text"]
        if missing == "records":
            state["files"] = {}
        elif missing == "rule":
            state["files"][f.name].pop("excel_rule")
        elif missing == "conflict":
            state["edition_conflict"] = {"issue": [f.name]}
        elif missing == "pending":
            state["zip_registry"] = {}
        elif missing == "payload":
            corp.payloads[0].pop("excel_rule")
        elif missing == "wrong":
            state["files"][f.name]["raw_sha"] = "0" * 64
        elif missing == "other":
            corp.payloads[0]["project"] = "Сосед"
        indexer.write_state(p, state)
        assert f.name in workbook.unverified(p, corp.payloads)
        if missing == "conflict":
            from pmoos.versioning.selection import EditionError

            with pytest.raises(EditionError, match="Поиск приостановлен"):
                volume_tables.volume_chunks(p, [f.name], corp)
        else:
            assert not volume_tables.volume_chunks(p, [f.name], corp)
        if missing not in ("other", "payload"):
            assert "Новый адрес" not in volumes._project_corpus(p)["text"]
        if missing in ("records", "pending", "conflict", "wrong"):
            ret.close()
            with pytest.raises(ValueError):
                registry.extract_from_index(p, cfg)
    finally:
        ret.close()


@pytest.mark.parametrize("case", ["missing", "changed", "deleted"])
def test_pasted_values_identify_snapshot_without_links(tmp_path, case):
    p = tmp_path / "Форма.xlsx"
    wb = _example(p)
    ws = wb.worksheets[1]
    ws.append(["1\nC2", "Комментарий", "Старые сведения"])
    if case == "missing":
        ws.delete_rows(2, 1)
    if case == "changed":
        ws["A2"] = "Номер"
        ws["C2"] = "Содержимое"
    if case == "deleted":
        ws["A2"] = None
        ws["C2"] = None
    wb.save(p)
    with pytest.raises(ValueError, match="печатной"):
        extract_file(p)


@pytest.mark.parametrize("key", ["area", "duration"])
@pytest.mark.parametrize("method", ["manual", "chosen", "auto"])
def test_stale_selection_is_not_new_evidence(key, method):
    src = {"file": "До.xlsx", "loc": "лист 'Прежний'"}
    rec = dict(value="17", source=method, provenance=src, variants=[])
    copy = registry.duration.for_documents({key: rec})
    assert copy[key]["value"] == ("17" if method == "manual" else "")
    assert rec["value"] == "17" and rec["provenance"] == src


def test_old_index_lookup_reports_why_it_is_blocked(project):
    from pmoos.output import source_lookup

    p, cfg, f = project
    indexer.write_state(p, dict(files={f.name: dict(status="done", chunks=1)}, status="done"))
    with pytest.raises(ValueError, match="Обновите индекс Excel"):
        source_lookup.search(dict(status="draft"), dict(mode="text", project=p, query="Архив"))


@pytest.mark.parametrize("blank_number", [False, True])
def test_plain_addresses_after_deleting_headers(tmp_path, blank_number):
    f = tmp_path / "Книга.xlsx"
    wb = _example(f)
    sheet = wb.worksheets[1]
    if blank_number:
        sheet["A3"] = "B2"
        sheet.append(["C2", "Другое поле", "Старая цифра"])
        sheet.delete_rows(2, 1)
    else:
        sheet["A1"] = "Другое название"
        sheet["C2"] = "Снимок"
        sheet.append(["2\nB3", "Адрес", "Старая цифра"])
    wb.save(f)
    with pytest.raises(ValueError, match="печатной"):
        extract_file(f)


@pytest.mark.parametrize("marker", ["point", "registry"])
def test_vector_export_also_checks_excel_rules(marker):
    from types import SimpleNamespace
    from pmoos.output import uprza_index

    f = "Ранее.xlsm"
    data = dict(file=f)
    record = {}
    (data if marker == "point" else record)["excel_rule"] = workbook.RULE
    with patch.object(vectorstore, "VectorStore") as store:
        store.return_value.client.return_value.scroll.return_value = ([SimpleNamespace(payload=data)], None)
        with pytest.raises(uprza_index.ExportSourceError, match="Обновите индекс Excel"):
            uprza_index._vectors("Проект", {}, [f], {f: record})
        store.return_value.close.assert_called_once()


@pytest.mark.parametrize(
    "title,first", [("Для печати", "Показатели"), ("Отчёт", "Показатели"), ("Для печати", "Измерения")]
)
@pytest.mark.parametrize("codes", [("NO2", "CO2", "CH4"), ("A1", "B2", "C3")])
def test_substance_codes_are_not_excel_print_coordinates(tmp_path, title, first, codes):
    wb = openpyxl.Workbook()
    wb.active.title = "Показатели"
    wb.active.append(["Объект"])
    ws = wb.create_sheet(title)
    ws.append([first])
    ws.append(["Вещество", "Значение", "Единица измерения"])
    for code in codes:
        ws.append([code, "0,004", "мг/м³"])
    text = _text(extract_file(_save(tmp_path, wb)))
    assert all(f"{code} | 0,004 | мг/м³" in text for code in codes)


@pytest.mark.parametrize("count", [1, 6])
@pytest.mark.parametrize("prefix", ["Тех. 02\n", ""])
def test_one_address_on_damaged_print_tab(tmp_path, count, prefix):
    path = tmp_path / "Форма.xlsx"
    wb = _example(path)
    ws = wb.worksheets[1]
    ws.delete_rows(2, 2)
    for i in range(count):
        ws.append([prefix + "B2", f"Поле\n{i + 1} из {count}", "Прежнее значение"])
    wb.save(path)
    with pytest.raises(ValueError, match="печатной"):
        extract_file(path)


def test_first_manual_search_before_any_model_query(project):
    from pmoos.output import source_lookup

    p, cfg, f = project
    st = _run(p, cfg)
    assert st["status"] == "done", st.get("message")
    assert (project_paths(p)["root"] / "bm25_corpus.pkl").is_file(), st["message"]

    def items(query):
        return source_lookup.search(
            dict(status="draft", number="1"),
            dict(mode="text", project=p, query=query, number="1", revision="checked"),
        )["items"]

    assert not items("Старая редакция")
    matches = items("Новый адрес")
    assert len(matches) == 1 and matches[0]["loc"] == "лист 'Адреса 2025', строки 1–2"


@pytest.mark.parametrize("failure", ["short", "write"])
def test_failed_manual_index_preserves_workbook_and_retries(project, failure):
    p, cfg, f = project
    wb = openpyxl.Workbook()
    wb.active.append(["Вещество", "Показатель"])
    wb.active.append(["CO2", 12])
    wb.save(f)
    original = f.read_bytes()
    target = project_paths(p)["root"] / "bm25_corpus.pkl"
    bad = (
        patch.object(hybrid.HybridRetriever, "_corpus_from_store", return_value=hybrid._Corpus())
        if failure == "short"
        else patch.object(hybrid.HybridRetriever, "_write_corpus", side_effect=OSError())
    )
    with bad:
        st = _run(p, cfg)
    assert "Не удалось подготовить текстовый поиск" in st["message"]
    assert f.read_bytes() == original and not target.exists()
    assert _run(p, cfg)["status"] == "done"
    assert target.is_file()
