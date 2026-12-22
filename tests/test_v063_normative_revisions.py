"""Нормативы. Изоляция реестра, различение документов и нумерация ПП №87."""
import json
from collections import Counter

import pytest
import yaml

from pmoos.ingest import inventory
from pmoos.ingest.chunking import build_chunks
from pmoos.ingest.sections import (
    CURRENT_SCHEME, LEGACY_SCHEME, classify_filename, required_sections, section_num,
)
from pmoos.normatives import engine
from pmoos.paths import project_paths


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    for cached in (engine._registry, engine._canon_index, engine._method_names):
        cached.cache_clear()
    yield
    for cached in (engine._registry, engine._canon_index, engine._method_names):
        cached.cache_clear()


def test_all_shipped_ids():
    items = yaml.safe_load(engine._APP_YAML.read_text(encoding="utf-8"))["normatives"]
    assert len(items) == engine.registry_size() >= 179
    expected = Counter()
    actual = Counter()
    for item in items:
        ref = item["id"]
        result = engine.check_text(ref)
        assert result["found"] == [ref], ref
        assert result["unknown"] == [], ref
        if ref == "Федеральный закон № 52-ФЗ":
            assert not result["ok"] and result["problems"][0]["status"] == "ambiguous"
            ref += " от " + item["date"]
            result = engine.check_text(ref)
        assert result["matched"] == {ref: item["id"]}, result
        if item["status"] in ("replaced", "cancelled"):
            expected[item["status"]] += 1
            assert not result["ok"]
            problem, = result["problems"]
            assert problem["status"] == item["status"] and problem["replaced_by"] == item.get("replaced_by", "")
            actual[problem["status"]] += 1
        else:
            assert result["ok"], ref
    assert expected == actual


@pytest.mark.parametrize("ref,ending", [
    ("Приказ Минприроды России от 28.11.2019 № 811", "№811"),
    ("Приказ Минприроды № 811", "№811"),
    ("Приказом Минприроды РФ № 811", "№811"),
    ("Приказом Минсельхоза России от 13 декабря 2016 г. № 552", "№ 552"),
    ("Постановление Правительства РФ от 16.02.2008 N 87", "87"),
    ("Распоряжение Правительства Российской Федерации от 01.09.2025 № 2409-р", "2409-р"),
    ("Федеральный закон от 24.04.1995 № 52-ФЗ", "«О животном мире»"),
    ('52-ФЗ "О животном мире"', "«О животном мире»"),
    ("Федерального закона от 30.03.1999 № 52-ФЗ", "№ 52-ФЗ"),
    ("52-ФЗ «О санитарно-эпидемиологическом благополучии населения»", "№ 52-ФЗ"),
    ("74-ФЗ", "(74-ФЗ)"),
    ("СН 2.2.4/2.1.8.562–96", "562-96"),
])
def test_full_reference(ref, ending):
    result = engine.check_text(ref)
    assert result["matched"][ref].endswith(ending)


@pytest.mark.parametrize("ref", [
    "Приказ Минприроды России от 29.11.2019 № 811",
    "Приказ Минсельхоза России № 811",
    "Приказ МЧС России № 811",
    "Приказ Минприроды России № 536/пр",
    "Федеральный закон от 30.03.1999 № 52-ФЗ «О животном мире»",
    "52-ФЗ от 24.04.1996",
    "ПП РФ № 87876",
    "ГОСТ Р 99999999-2025",
    "СП 131.13330.2018/м",
])
def test_unlisted_document_not_marked_ok(ref):
    result = engine.check_text(ref)
    assert result["unknown"] == [ref]
    assert not result["matched"] and not result["ok"] and not result["problems"]


def test_edition_distinct_from_unknown():
    result = engine.check_text("СП 131.13330.2025 и СП 131.13330.2022")
    assert result["matched"] == {"СП 131.13330.2025": "СП 131.13330.2025"}
    assert result["problems"][0]["status"] == "edition_mismatch"
    assert not result["ok"]


def test_one_warning_per_affected_occurrence():
    from pmoos.output.docx_writer import stale_normatives_at
    valid = "Приказ Минприроды России от 28.11.2019 № 811"
    text = valid + ". Приказ Минприроды России № 811 от 16.02.2020."
    (start, end, _, _), = stale_normatives_at(text)
    assert 0 <= start < end <= len(valid)


@pytest.mark.parametrize("kind,codes", [
    ("линейный", "PZ PPO TKR ZSS POS OOS PB SAFE SM OTHER"),
    ("площадной", "PZ PZU AR KR IOS IOS_TH POS OOS PB SAFE ODI SM OTHER"),
])
def test_all_numbered_sections(kind, codes):
    catalog = [s for s in required_sections(kind) if not s.get("parent")]
    assert [s["code"] for s in catalog] == codes.split()
    for i, code in enumerate(codes.split(), 1):
        assert section_num(code, kind) == str(i)
        assert classify_filename(f"Раздел ПД №{i}_том.pdf", kind)[0]["code"] == code
        assert classify_filename(f"Раздел {i}. {catalog[i - 1]['name']}.pdf", kind)[0]["code"] == code


@pytest.mark.parametrize("file,kind,code", [
    ("Раздел 7 ПМООС.docx", "линейный", "OOS"),
    ("Раздел 7 Мероприятия по охране окружающей среды.docx", "линейный", "OOS"),
    ("Раздел 8 ПБ.pdf", "линейный", "PB"),
    ("Раздел 6 ПОС.docx", "площадной", "POS"),
    ("Раздел 7 ПОД.pdf", "площадной", "POD"),
    ("Раздел 6.1.2.pdf", "линейный", "OOS"),
    ("Раздел 5.4.pdf", "площадной", "IOS_OV"),
])
def test_explicit_and_partial_sections(file, kind, code):
    assert classify_filename(file, kind)[0]["code"] == code


def test_inventory_current():
    paths = project_paths("Проверка")
    name = "Раздел 5.3.docx"
    paths["uploads"].mkdir()
    (paths["uploads"] / name).write_bytes(b"fixture")
    inv = inventory.build_inventory("Проверка", object_type="площадной")
    assert inv["section_scheme"] == CURRENT_SCHEME
    assert inv["sections_present"] == ["IOS_VO"]
    assert set(inv["sections_conditional"]) == {"IOS_TH", "SM", "OTHER"}
    assert not ({"IOS", "IOS_VK", "IOS_TH", "SM", "OTHER", "POD", "EE"} & set(inv["sections_missing"]))
    assert "OOS" in inv["sections_missing"]
    inv = inventory.set_file_section("Проверка", name, "OOS")
    assert "OOS" not in inv["sections_missing"] and "IOS" in inv["sections_missing"]
    assert inventory.build_inventory("Проверка")["sections_present"] == ["OOS"]


def test_legacy_inventory_and_versions():
    from pmoos.versioning.versions import analyze_versions
    paths = project_paths("Архив")
    paths["uploads"].mkdir()
    paths["inventory"].write_text(json.dumps({"object_type": "линейный", "files": [{}],
                                               "organization": "Заказчик"}), encoding="utf-8")
    (paths["uploads"] / "Раздел 7.pdf").write_bytes(b"fixture")
    inv = inventory.build_inventory("Архив")
    assert inv["organization"] == "Заказчик" and inv["section_scheme"] == LEGACY_SCHEME
    assert inv["sections_present"] == ["OOS"]
    assert next(item for item in inventory.section_overview("Архив") if item["code"] == "OOS")["num"] == "7"
    groups = analyze_versions("Архив", object_type="линейный")["groups"]
    assert list(groups.values())[0]["section"] == "OOS"


@pytest.mark.parametrize("kind,scheme,number", [
    ("линейный", CURRENT_SCHEME, "6"), ("линейный", LEGACY_SCHEME, "7"), ("площадной", CURRENT_SCHEME, "8"),
])
def test_chunk_metadata(kind, scheme, number):
    chunks = build_chunks(project="Проект", file_rel="ООС.docx", section_code="OOS", doc_sha="1",
                          pages=[{"loc": "стр. 1", "text": "Расчёт выполнен по СП 131.13330.2025."}],
                          min_chunk=1, object_type=kind, scheme=scheme)
    assert chunks[0]["payload"]["section_num"] == number


def test_final_verdict_unknown_in_volume(monkeypatch):
    from pmoos.pipeline import block3_final as final
    paths = project_paths("Проверка")
    state = {"object_type": "линейный", "section_scheme": CURRENT_SCHEME,
             "files": {"Раздел 6.pdf": {"status": "done", "section": "OOS"},
                       "Раздел 7.pdf": {"status": "error", "section": "PB"}}}
    paths["index_state"].write_text(json.dumps(state), encoding="utf-8")
    ref = "СП 667788.333.2033"
    answer = {"number": "1", "status": "accepted", "answer": "Исправлено.", "edit_was": "СП 131.13330.2018",
              "volume_edits": {"6.1": {"edit_shall": ref}}}
    msgs = []
    monkeypatch.setattr(final, "load_answers", lambda p: {"answers": [answer]})
    monkeypatch.setattr(final, "chat_json", lambda cfg, msg, **kw: msgs.append(msg) or {"ready": "yes"})
    result = final.run_block3("Проверка", {"object_type": "площадной"})
    assert result["normatives"]["unknown"] == [ref] and not result["normatives"]["problems"]
    assert ref in msgs[0][-1]["content"] and ref in result["open_issues"][0]
    assert result["ready"] == "with_conditions"
    missing = {s["code"] for s in result["missing_required_sections"]}
    assert {"PB", "SAFE", "TKR"} <= missing
    assert not ({"OOS", "SM", "OTHER"} & missing)
