import pickle

import pytest
from docx import Document

from pmoos.output.answers_table import review_flags
from pmoos.output.docx_writer import plan_corrections
from pmoos.paths import project_paths
from pmoos.pipeline import volumes
from pmoos.table_refs import table_warnings, refresh_table_checks


TITLE = "Таблица 4.1. Источники выбросов"
ROWS = "ИЗА | Высота, м | Диаметр, м\n6001 | 25,00 | 2\n6002 | 10 | 25"
SNIPPET = TITLE + "\n" + ROWS
FILE = "Том 6.1.pdf"
TEXT = "По таблице 4.1 (том 6.1, стр. 42) высота ИЗА 6001 составляет 25 м."


def _record(claim=TEXT, snippet=SNIPPET, file=FILE):
    return {"number": "1", "answer": claim, "status": "accepted",
            "sources": [{"file": file, "snippet": snippet, "loc": "стр. 42 (таблица)"}]}


@pytest.mark.parametrize("old,new", [
    ("25 м", "10 м"), ("25 м", "2 м"), ("25 м", "25 мм"), ("25 м", "-25 м"),
    ("6001", "6002"), ("6001", "600"), ("4.1", "4.10"), ("стр. 42", "стр. 43"),
    ("6.1", "6.2"), ("высота", "диаметр"), ("25 м", "250 м"),
])
def test_wrong_cell_or_address(old, new):
    assert not table_warnings(_record())
    a = _record(TEXT.replace(old, new))
    assert any("сверить" in s for s in review_flags(a))


def test_no_borrowing_from_another_table_or_unattributed_search_hit():
    a = _record(snippet=SNIPPET.replace("25,00", "6") + "\nТаблица 5\n" + ROWS)
    a["retrieved_sources"] = _record()["sources"]
    assert table_warnings(a)
    a = _record(snippet="Значения приведены в таблице 4.1\n" + ROWS)
    assert table_warnings(a)
    a = _record(snippet=TITLE)
    assert any("25 м" in s for s in table_warnings(a))


def test_period_and_material_must_belong_to_same_cell():
    snippet = "Таблица 1\n| Материал | 2024, т/год | 2025, т/год |\n| Грунт | 12 | 40 |\n| Песок | 40 | 12 |"
    text = "В таблице 1 за 2024 год для грунта указано 12 т/год."
    assert not table_warnings(_record(text, snippet))
    for bad in (text.replace("2024", "2025"), text.replace("грунта", "песок"),
                text.replace("12", "40"), text.replace("т/год", "т/период")):
        assert table_warnings(_record(bad, snippet))


def test_cannot_join_different_units_across_cells():
    body = "Таблица 2\nВид | Объём, м³ | Масса, т\nГрунт | 200 | 4"
    good = "Табл. 2. Объём грунта 200 м³."
    assert not table_warnings(_record(good, body))
    assert table_warnings(_record(good.replace("200", "4"), body))
    assert table_warnings(_record(good.replace("м³", "м³/с"), body))
    assert table_warnings(_record(good.replace("200 м³", "200 м³ и 4 т"), body))


def test_table_index_proof_for_short_excerpts_is_bound_to_source_and_text():
    a = _record(snippet="начало таблицы обрезано")
    assert table_warnings(a)
    grid = {FILE: {(42, TITLE.lower()): {42: [ROWS]}}}
    assert refresh_table_checks(a, {"grid_tables": grid}) == 1
    assert not table_warnings(a)
    assert not refresh_table_checks(a, {"grid_tables": grid})
    a["user_answer"] = TEXT.replace("25 м", "10 м")
    assert table_warnings(a)
    a.pop("user_answer")
    a["sources"][0]["file"] = "Том 6.2.pdf"
    assert table_warnings(a)
    a["sources"][0]["file"] = FILE
    a["flags_stale"] = True
    assert table_warnings(a)
    a.pop("flags_stale")
    grid[FILE][(42, TITLE.lower())][42] = [ROWS.replace("25,00", "45")]
    assert refresh_table_checks(a, {"grid_tables": grid}) == 1
    assert table_warnings(a)


def test_recheck_uses_grid_from_project_and_clears_obsolete_result():
    project = "Сетка"
    pp = project_paths(project)
    pp["root"].mkdir(exist_ok=True, parents=True)
    corpus = pp["root"] / "bm25_corpus.pkl"
    rows = ["Описание источников", SNIPPET]
    pl = [{"file": FILE, "page_number": 42, "table_src": kind} for kind in ("", "grid")]
    corpus.write_bytes(pickle.dumps(dict(count=2, texts=rows, payloads=pl)))
    a = _record(snippet=TITLE)
    volumes._PROJECT_KEYS.clear()
    try:
        volumes._reflag(project, [a], {"6.1": SNIPPET})
        assert not table_warnings(a) and a["table_checks"]
        rows[1] = SNIPPET.replace("25,00", "35,00")
        corpus.write_bytes(pickle.dumps(dict(count=2, texts=rows, payloads=pl)))
        volumes._PROJECT_KEYS.clear()
        volumes._reflag(project, [a], {"6.1": rows[1]})
        assert table_warnings(a)
    finally:
        volumes.use_project(None)
        volumes._PROJECT_KEYS.clear()


def test_caption_in_target_doc_cannot_override_wrong_cell():
    doc = Document()
    doc.add_paragraph(TITLE)
    old = "Высота трубы выброса определяется техническими условиями заказчика."
    doc.add_paragraph(old)
    a = dict(_record(), edit_was=old, edit_shall=TEXT.replace("25 м", "10 м"), was_verified=True)
    plan, _ = plan_corrections(doc, [a], "6.1")
    assert plan[0]["mode"] == "manual" and "10 м" in plan[0]["hint"]


def test_other_volume_must_not_approve_edit():
    a = dict(_record(), volume_edits={"6.2": {"edit_shall": "Данные в таблице 4.1."}})
    assert table_warnings(a) == ["таблица 4.1 (том 6.2)"]
    a["volume_edits"]["6.2"]["edit_shall"] = "Данные в таблице 4.1 тома 6.1."
    assert not table_warnings(a)


@pytest.mark.parametrize("claim,table", [
    ("Выброс диоксида азота по таблице 4.1 равен 25 г/с.", "Вещество | Выброс, г/с\nСажа | 25"),
    ("Высота ИЗА 6001 по таблице 4.1 — 25 м.", "ИЗА | Высота, тыс. м\n6001 | 25"),
    ("Высота ИЗА 6001 по таблице 4.1 — 25 м.", "ИЗА | Высота, млн м\n6001 | 25"),
    ("Высота ИЗА 6001 по таблице 4.1 — 25 см.", ROWS),
    ("Высота ИЗА 6001 по таблице 4.1 — 25 дм.", ROWS),
    ("Высота ИЗА 6001 по таблице 4.1 — 25 м.", "ИЗА | Высота, м | Код\n6002 | 25 | 6001"),
    ("Высота ИЗА 6001 составляет 10 м. См. таблицу 4.1.", ROWS),
    ("Таблица 4.1а.", ROWS),
    ("Таблицы 4.1 и 4.2.", ROWS),
    ("Таблицы 4.1–4.4.", ROWS),
    ("Таблица 4.1, высота ИЗА 6001 составляет 25 ºС.", ROWS),
])
def test_independent_review_cases(claim, table):
    assert table_warnings(_record(claim, TITLE + "\n" + table))


def test_only_captions_can_establish_number():
    assert table_warnings(_record("См. таблицу 4.1.", "Таблицу 4.1 см. в томе 6.2."))
    assert table_warnings(_record("См. таблицу 4.1.", "Таблица 4.1а"))
    assert not table_warnings(_record("См. таблицу 4.1а.", "Таблица 4.1а"))


def test_stale_snippet_does_not_replace_changed_index():
    a = _record()
    a["edit_shall"] = TEXT
    data = {FILE: {(42, TITLE.lower()): {42: [ROWS]}}}
    refresh_table_checks(a, {"grid_tables": data})
    assert not table_warnings(a, text=TEXT, vol_token="6.1")
    for file, page, title in ((FILE, 42, "Таблица 4.3"), (FILE, 14, TITLE), ("Том 6.3.pdf", 42, TITLE)):
        refresh_table_checks(a, {"grid_tables": {file: {(page, title): {page: [ROWS]}}}})
        assert table_warnings(a, text=TEXT, vol_token="6.1")


def test_continuation_can_reuse_header_from_same_table():
    text = TEXT.replace("стр. 42", "стр. 43").replace("25 м", "1500 м")
    a = _record(text, TITLE)
    grid = {FILE: {(42, TITLE.lower()): {42: [ROWS], 43: ["6001 | 1 500 | 10"]}}}
    refresh_table_checks(a, {"grid_tables": grid})
    assert not table_warnings(a)
