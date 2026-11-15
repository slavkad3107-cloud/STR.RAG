# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки), A-10: привязки к нумерации томов Опочки.

Синтетические «вторые объекты»: (1) один том ООС «том 8» без точки; (2) книги 8.1 (текст) и 8.2 (приложения) одного
объекта без пусковых комплексов; (3) объект с двумя ПК в томах 5.1/5.2. Плюс один разборщик номера тома (volnum) и
схема ПК объекта по титулам томов (pk_scheme.json, ручная настройка)."""
import json
import pickle
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _reset_pk_mode():
    """Схема ПК включается в потоке (use_project) — после теста снять, чтобы не влиять на другие тесты."""
    yield
    from pmoos.pipeline import volumes as V
    V.use_project(None)


def _project(tmp_path, monkeypatch, name, files: dict[str, dict[int, str]]):
    """Проект с томами ООС (index_state) и кэшем страниц (bm25_corpus.pkl): files = {имя файла: {страница: текст}}."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    pp = project_paths(name)
    pp["index_state"].write_text(json.dumps({"files": {f: {"section": "OOS"} for f in files}}, ensure_ascii=False),
                                 encoding="utf-8")
    texts, pls = [], []
    for f, pages in files.items():
        for ci, (pg, t) in enumerate(sorted(pages.items())):
            texts.append(t)
            pls.append({"file": f, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": ci, "is_table": False})
    with (pp["root"] / "bm25_corpus.pkl").open("wb") as fh:
        pickle.dump({"count": len(texts), "ids": [str(i) for i in range(len(texts))], "texts": texts, "payloads": pls,
                     "tokens": None}, fh)
    V._PROJECT_KEYS.clear()
    V._PK_CACHE.clear()
    return pp


BODY = "Текст раздела с описанием мероприятий по охране окружающей среды, достаточно длинный для страницы тома."


# ───────────── один разборщик номера тома ─────────────
def test_a10_volume_numbers_parser():
    from pmoos.pipeline.volnum import volume_numbers, file_volume_token
    assert volume_numbers("Том 8, п. 3.1") == ["8"]
    assert volume_numbers("Тома 6.1–6.3, п. 2.1.4") == ["6.1", "6.2", "6.3"]
    assert volume_numbers("в томах 6.1 и 6.2; томом 3.1.2") == ["6.1", "6.2", "3.1.2"]
    assert volume_numbers("Том 6.1, 6.2, 6.3, п. 4.4") == ["6.1", "6.2", "6.3"]
    assert volume_numbers("Раздел ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 24") == ["3.1.3"]
    assert volume_numbers("потом 6.1 и автоматом 2") == []           # «том» внутри слова — не том
    assert volume_numbers("толщина том 8,5 м") == []                  # дробь — не номер тома
    assert volume_numbers("Том 8, 5 мест") == ["8"]                   # в перечне — только номера с точками
    assert file_volume_token("Раздел ПД №8_ООС_том 8.pdf") == "8"
    assert file_volume_token("ООС_Том_8.pdf") == "8"
    assert file_volume_token("Раздел ПД №6_ООС_том 6.1.pdf") == "6.1"
    assert file_volume_token("Том 5.1.1.1_717-14-15-П-1-ПОС1.pdf") == "5.1.1.1"
    assert file_volume_token("Раздел ПД №5_ПОС3.1_том 5.3.1.2.pdf") == "5.3.1.2"
    assert file_volume_token("ООС 8.1 от 12.03.2025.pdf") == "8.1"
    assert volume_numbers("т" * 50000 + " том 6.1") == ["6.1"]       # длинный ввод — линейно


# ───────────── (1) один том ООС «том 8» без точки ─────────────
def test_a10_single_volume_without_dot(tmp_path, monkeypatch):
    F8 = "Раздел ПД №8_ООС_том 8.pdf"
    _project(tmp_path, monkeypatch, "ОДИН-ТОМ", {F8: {1: "Раздел 8. Мероприятия по охране окружающей среды. Том 8",
                                                      5: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    om = V.oos_volumes("ОДИН-ТОМ")
    assert om == {"8": F8}                                           # раньше {} — том не попадал в список томов ООС
    assert V.target_volumes("Уточнить. Том 8, п. 3.1.", om) == ["8"]
    assert DW._volume_tokens("Том 8, п. 3.1") == {"8"}
    assert DW._src_volume_token(Path("Раздел ПД №8_ООС_том 8.docx")) == "8"
    a = {"remark": "Уточнить. Том 8, п. 3.1.", "edit_location": "Том 8, п. 3.1", "target_volumes": ["8"]}
    assert V.location_check(a, {}) == ""
    assert V.pk_scheme("ОДИН-ТОМ")["mode"] == "none" and V.pk_of("8") is None


# ───────────── (2) книги 8.1 (текст) и 8.2 (приложения) без пусковых комплексов ─────────────
F81, F82 = "ООС_Том_8.1_текст.pdf", "ООС_Том_8.2_приложения.pdf"


def test_a10_books_without_pk_are_not_launch_complexes(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, "КНИГИ", {
        F81: {1: "Раздел 8. Перечень мероприятий по охране окружающей среды. Книга 1. Текстовая часть. Том 8.1",
              2: "Содержание", 10: BODY},
        F82: {1: "Раздел 8. Перечень мероприятий по охране окружающей среды. Книга 2. Приложения. Том 8.2", 7: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    from pmoos.pipeline import section_gen as G
    sc = V.use_project("КНИГИ")
    assert sc["mode"] == "none" and "не назван" in sc["why"]
    assert V.pk_of("8.1") is None and V.pk_of("8.2") is None
    hits = [{"id": "a", "payload": {"file": F81}}, {"id": "b", "payload": {"file": F82}}]
    assert [h["id"] for h in V.pk_filter(hits, V.pk_of("8.1"), {F81, F82})] == ["a", "b"]   # приложения не выброшены
    assert DW._own_pk("8.2") == ""
    assert G._pk_from_token("8.1", G._valid_pks("КНИГИ")) is None
    saved = json.loads((tmp_path / "projects" / "КНИГИ" / "pk_scheme.json").read_text(encoding="utf-8"))
    assert saved["mode"] == "auto" and saved["detected"]["mode"] == "none"   # итог — в проекте
    # ручная настройка: эксперт задал «по номеру тома»
    (tmp_path / "projects" / "КНИГИ" / "pk_scheme.json").write_text(json.dumps({"mode": "by_number"}), encoding="utf-8")
    assert V.use_project("КНИГИ")["mode"] == "by_number" and V.pk_of("8.2") == "2"


# ───────────── (3) два пусковых комплекса в томах 5.1/5.2 ─────────────
F51, F52 = "Раздел ПД №5_ООС_том 5.1.pdf", "Раздел ПД №5_ООС_том 5.2.pdf"


def test_a10_two_launch_complexes_in_volumes_5_1_and_5_2(tmp_path, monkeypatch):
    _project(tmp_path, monkeypatch, "ДВА-ПК", {
        F51: {1: "Мероприятия по охране окружающей среды. Часть 1. I пусковой комплекс. Том 5.1", 9: BODY},
        F52: {1: "Мероприятия по охране окружающей среды. Часть 2. II пусковой комплекс. Том 5.2",
              3: "Состав проекта: Часть 1. I пусковой комплекс; Часть 2. II пусковой комплекс", 9: BODY}})
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline import section_gen as G
    sc = V.use_project("ДВА-ПК")
    assert sc["mode"] == "by_number" and sc["volumes"] == {"5.1": "1", "5.2": "2"}
    assert V.pk_of("5.2") == "2"
    hits = [{"id": "a", "payload": {"file": F51}}, {"id": "b", "payload": {"file": F52}}]
    assert [h["id"] for h in V.pk_filter(hits, V.pk_of("5.2"), {F51, F52})] == ["b"]
    assert G._pk_from_token("5.2", G._valid_pks("ДВА-ПК")) == "2"        # раньше None: ПК — только у томов 2.x/6.x


def test_a10_title_pk_differs_from_volume_number_is_not_guessed(tmp_path, monkeypatch):
    """Титул называет ПК, но не тот, что последняя цифра тома, — угадывать нельзя: ПК не применяются, причина названа."""
    _project(tmp_path, monkeypatch, "НЕ-ТОТ", {
        F81: {1: "Часть 2. II пусковой комплекс. Том 8.1", 5: BODY},
        F82: {1: "Часть 1. I пусковой комплекс. Том 8.2", 5: BODY}})
    from pmoos.pipeline import volumes as V
    sc = V.use_project("НЕ-ТОТ")
    assert sc["mode"] == "none" and "не совпадает с номером тома" in sc["why"] and V.pk_of("8.1") is None


def test_a10_no_page_cache_keeps_previous_rule(tmp_path, monkeypatch):
    """Кэша страниц нет — сверить нечем: прежнее правило, файл схемы не пишется; без use_project — тоже прежнее."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.pipeline import volumes as V
    V._PK_CACHE.clear()
    sc = V.use_project("БЕЗ-КЭША")
    assert sc["mode"] == "by_number" and not sc["checked"] and V.pk_of("6.2") == "2"
    assert not (tmp_path / "projects" / "БЕЗ-КЭША" / "pk_scheme.json").exists()
    V.use_project(None)
    assert V.active_pk_mode() is None and V.pk_of("6.2") == "2"


def test_a10_title_pks_forms():
    from pmoos.pipeline.volumes import title_pks
    assert title_pks("Часть 3. III пусковой комплекс") == {"3"}
    assert title_pks("2-й пусковой комплекс") == {"2"}
    assert title_pks("Пусковой комплекс № 4") == {"4"}
    assert title_pks("Книга 1. Текстовая часть") == set()
