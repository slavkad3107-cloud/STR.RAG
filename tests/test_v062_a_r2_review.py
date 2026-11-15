# -*- coding: utf-8 -*-
"""v0.62, аудит A (ссылки): перепроверка доработки R_A («Перепроверка доработки» в R_A\\ПРОВЕРКА.md).

R2-01: у части томов ООС ПК по титулу есть, у других нет (титул — скан) — строка в журнал и в предпросмотр; ПК
распознаётся и внутри длинной строки названия на титуле («…км 52+000 (I пусковой комплекс)», «…, I пусковой
комплекс»), а фраза текста («в составе 1 пускового комплекса») на нетитульной странице ПК не даёт.
Мелочь: мягкая пометка «[? другой том — проверить ссылку]» — подсказка, а не пометка проверки (не исключает ответ из
«Принять все», не даёт «Программа сама её не внесла бы»)."""
import json
import pickle

import pytest


@pytest.fixture(autouse=True)
def _reset_current_project():
    yield
    from pmoos.pipeline import volumes as V
    getattr(V, "use_project", lambda project: None)(None)


def _project(tmp_path, monkeypatch, name, files: dict[str, dict[int, str]]):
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
F5 = lambda t: f"Раздел ПД №5_ООС_том {t}.pdf"         # noqa: E731
NAME = ("Реконструкция автомобильной дороги Опочка – Дубровка – граница с Республикой Белоруссия на участке "
        "км 35+200 – км 52+000 в Себежском районе Псковской области")


def test_r2_01_partial_pk_is_reported(tmp_path, monkeypatch, capsys):
    """S3d проверяющего: 5.1 — I ПК, у 5.2 титул — скан. Раньше pk_note пуст (предупреждение — только когда ПК нет ни у
    одного тома), фрагменты 5.2 молча шли в ответы к 5.1 как общие."""
    pp = _project(tmp_path, monkeypatch, "ЧАСТЬ-ПК", {
        F5("5.1"): {1: "ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ. Часть 1. I пусковой комплекс. Том 5.1", 9: BODY},
        F5("5.2"): {4: BODY, 9: BODY}, F5("5.3"): {5: BODY}})
    from pmoos.pipeline import volumes as V
    want = ("у томов 5.2, 5.3 пусковой комплекс по титулу не определён — задайте его в pk_scheme.json (или проверьте "
            "титулы)")
    assert V.pk_scheme("ЧАСТЬ-ПК")["volumes"] == {"5.1": "1"} and V.pk_note("ЧАСТЬ-ПК") == want
    assert want in capsys.readouterr().out                                   # строка в журнале
    (pp["root"] / "pk_scheme.json").write_text(json.dumps({"mode": "auto", "manual": {"5.3": ""}}), encoding="utf-8")
    V._PK_CACHE.clear()
    assert V.pk_note("ЧАСТЬ-ПК") == ("у тома 5.2 пусковой комплекс по титулу не определён — задайте его в "
                                     "pk_scheme.json (или проверьте титул)")   # 5.3 эксперт сам задал «без ПК»
    (pp["root"] / "pk_scheme.json").write_text(json.dumps({"mode": "auto", "manual": {"5.2": "2", "5.3": "3"}}),
                                               encoding="utf-8")
    V._PK_CACHE.clear()
    assert V.pk_note("ЧАСТЬ-ПК") == ""


def test_r2_01_partial_pk_note_in_correction_preview(tmp_path, monkeypatch):
    """Строка — и в предпросмотре корректировки (поле pk_note, его показывает «Проверить размещение»)."""
    _project(tmp_path, monkeypatch, "ЧАСТЬ-ПК2", {
        F5("5.1"): {1: "ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ. Часть 1. I пусковой комплекс. Том 5.1", 9: BODY}, F5("5.2"): {4: BODY}})
    from pmoos.output import docx_writer as DW
    out = DW.preview_corrections("ЧАСТЬ-ПК2", [])
    assert out["pk_note"].startswith("у тома 5.2 пусковой комплекс по титулу не определён")


@pytest.mark.parametrize("title,pk", [
    (f"ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ\n{NAME} (I пусковой комплекс)\nТом 5.1", "1"),
    (f"ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ\n{NAME}, II пусковой комплекс\nТом 5.2", "2"),
    (f"Раздел 8. Перечень мероприятий по охране окружающей среды. {NAME} (Пусковой комплекс № 3). Том 8.3", "3"),
])
def test_r2_01_pk_inside_long_title_line(tmp_path, monkeypatch, title, pk):
    """ПК в скобках или после запятой длинной строки названия объекта на титуле — раньше не распознавался."""
    from pmoos.pipeline import volumes as V
    assert V.title_pks(title) == set()                                       # строгое правило строк — как было
    assert V._is_title_page(title) and V.title_pks(title, title_page=True) == {pk}
    f = "Раздел ПД №8_ООС_том 9.1.pdf"
    _project(tmp_path, monkeypatch, "ДЛИННЫЙ", {f: {1: title, 7: BODY}})
    assert V.pk_of("9.1", "ДЛИННЫЙ") == pk


def test_r2_01_no_pk_from_text_phrases(tmp_path, monkeypatch):
    """Фразы текста («в составе 1 пускового комплекса», перенос строки «1 пускового комплекса автодороги») на стр. 2–3
    тома без обложки — не титул: ПК нет. Страница с основной надписью листа («Изм.», «Кол.уч») — не титул."""
    from pmoos.pipeline import volumes as V
    body2 = ("Строительство ведётся\nв составе 1 пускового комплекса\nавтодороги. Сроки строительства\n"
             "1 пускового комплекса автодороги\nприняты по ПОС (см. том 5.1).")
    stamp3 = "Изм. Кол.уч Лист №док Подп. Дата\nЧасть 1. I пусковой комплекс\nТом 8.1"
    assert not V._is_title_page(stamp3)
    assert V.title_pks("Мост (в составе 1 пускового комплекса)", title_page=True) == set()   # не именительный
    f81, f82 = "Раздел ПД №8_ООС_том 8.1.pdf", "Раздел ПД №8_ООС_том 8.2.pdf"
    _project(tmp_path, monkeypatch, "ФРАЗЫ", {f81: {1: "Раздел 8. ООС. Книга 1", 2: body2, 3: stamp3, 9: BODY},
                                              f82: {1: "Раздел 8. ООС. Книга 2. Том 8.2", 7: BODY}})
    assert V.pk_scheme("ФРАЗЫ")["volumes"] == {} and V.pk_note("ФРАЗЫ") == V.PK_NONE_NOTE


def test_r2_soft_foreign_volume_is_a_hint_not_a_review_flag(monkeypatch):
    """Мягкая пометка — подсказка: review_flags пуст (ответ идёт в «Принять все», подтверждение «Проверено — внести» с
    фразой «Программа сама её не внесла бы» не показывается: интерфейс берёт их из review_flags), правка не в ручные."""
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as AT, docx_writer as DW
    sc = {"mode": "auto", "volumes": {}, "detected": {}, "manual": {}, "note": V.PK_NONE_NOTE, "problem": ""}
    monkeypatch.setattr(V, "pk_scheme", lambda project=None: sc)
    a = {"number": "2", "status": "proposed", "target_volumes": ["8.1"], "remark": "Том 8.1, п. 3.1. Привести расчёт.",
         "answer": "Результаты приведены в Приложении 5 (том 8.2).",
         "edit_shall": "Результаты приведены в Приложении 5 (том 8.2).", "edit_location": "Том 8.1, п. 3.1"}
    V._reflag("КНИГИ", [a], {"8.1": "Текст тома 8.1 достаточно длинный. " * 5,
                             "8.2": "Текст тома 8.2 достаточно длинный. " * 5})
    assert a.get("foreign_volume_soft") == ["8.2"] and not a.get("foreign_volume_refs")
    assert AT.review_flags(a) == [] and AT.review_flags(a, any_status=True) == []
    assert AT.MARK_FVOL_SOFT in AT.mark_text(a["answer"], a)                # подсказка у ссылки в тексте осталась
    assert DW._fvol_reason(a, a["edit_shall"], "8.1") == ""
