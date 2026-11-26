# -*- coding: utf-8 -*-
"""v0.63, линза A (ссылки), A-13 п. 3: ссылка ИИ «том X, стр. N» в тексте ответа сверяется с самой страницей.

Опочка, №3: «В том 6.2 (стр. 81-82) и том 6.3 (стр. 79) указаны объемы отходов корчевания пней … в количестве 63,08 т
(70,08 м³) и 16,0 т (9,6 м³) соответственно» — на стр. 80–83 тома 6.2 этих чисел нет (63,08 т — в томе 6.1, стр. 80),
а «16,0» и «9,6» стоят на стр. 78 тома 6.3. Правило осторожное: проверяются только числа; число на странице ±1 —
подтверждено; чисел нет, но фраза предложения на странице есть — пометки нет, кроме случая, когда число найдено в другом
месте базы рядом со словами того же предложения."""
import json
import pickle
import time

import pytest

F61, F62, F63 = ("Раздел ПД №6_ООС_том 6.1.pdf", "Раздел ПД №6_ООС_том 6.2.pdf", "Раздел ПД №6_ООС_том 6.3.pdf")
TKR = "Раздел ПД №3_ТКР.АД_том 3.1.1.pdf"
FILL = " Текст страницы тома с описанием проектных решений и мероприятий по охране окружающей среды." * 4


@pytest.fixture
def proj(tmp_path, monkeypatch):
    """Проект с кэшем страниц: том 6.1 (стр. 80 — отходы корчевания пней 63,08 т), том 6.2 (стр. 76 — 53,29 т; стр. 80 и
    83 — те же слова без чисел), том 6.3 (стр. 78 — 16,0 т), ТКР 3.1.1 (стр. 24 — длина 7300,00 м)."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.paths import project_paths
    from pmoos.pipeline import volumes as V
    name = "СТРАНИЦЫ"
    files = {
        F61: {80: "Количество отходов корчевания пней (1 52 110 02 21 5) составит 63,08 т (70,08 м3)." + FILL},
        F62: {76: "Количество отходов корчевания пней (1 52 110 02 21 5) составит 53,29 т (59,212 м3)." + FILL,
              80: "Площадка для временного накопления отходов сучьев, ветвей, отходов корчевания пней." + FILL,
              81: "Схема движения отходов." + FILL, 82: "Перечень отходов эксплуатации." + FILL,
              83: "Накопление совместно с отходами корчевания пней раздельно от других видов." + FILL},
        F63: {78: "9 Отходы корчевания пней 1 52 110 02 21 5 5 9,6 16,0" + FILL, 79: "Площадка накопления." + FILL},
        TKR: {24: "Строительная длина участка реконструкции 7300,00 м. Категория дороги III." + FILL,
              25: "Расчётная скорость 100 км/ч." + FILL, 40: "Ведомость объёмов работ." + FILL},
    }
    pp = project_paths(name)
    pp["index_state"].write_text(json.dumps({"files": {
        f: {"section": "OOS" if "ООС" in f else "TKR"} for f in files}}, ensure_ascii=False), encoding="utf-8")
    texts, pls = [], []
    for f, pages in files.items():
        for ci, (pg, t) in enumerate(sorted(pages.items())):
            texts.append(t)
            pls.append({"file": f, "loc": f"стр. {pg}", "page_number": pg, "chunk_index": ci, "is_table": False})
    with (pp["root"] / "bm25_corpus.pkl").open("wb") as fh:
        pickle.dump({"count": len(texts), "ids": [str(i) for i in range(len(texts))], "texts": texts, "payloads": pls,
                     "tokens": None}, fh)
    V._PROJECT_KEYS.clear()
    yield name
    getattr(V, "use_project", lambda p: None)(None)


MARK3 = "[⚠ значения 63,08 т, 70,08 м³ на стр. 81–82 тома 6.2 не найдены — сверить]"   # круг 2 (R3-10)
S3 = ("В том 6.2 (стр. 81-82) и том 6.3 (стр. 79) указаны объемы отходов корчевания пней (1 52 110 02 21 5) в количестве "
      "63,08 т (70,08 м³) и 16,0 т (9,6 м³) соответственно.")


def _a(**kw):
    a = {"number": "3", "status": "accepted", "target_volumes": ["6.2"], "remark": "Том 6.2, п. 5. Уточнить отходы.",
         "answer": S3, "edit_shall": "Текст правки.", "edit_location": "Том 6.2, п. 5"}
    a.update(kw)
    return a


def test_opochka_3_value_of_another_volume_is_marked(proj):
    """Числа предложения на стр. 80–83 тома 6.2 нет, а 63,08 т стоит в томе 6.1 (стр. 80) рядом с теми же словами —
    ссылка на том 6.2 помечается (хотя слова «отходов корчевания пней» на стр. 80 и 83 есть); ссылка на том 6.3
    подтверждена: 16,0 и 9,6 — на соседней стр. 78."""
    from pmoos.pipeline import volumes as V
    got = V.page_refs_unconfirmed(proj, _a())
    assert [(r["vol"], r["pages"], r["field"], r["ref"]) for r in got] == [("6.2", [81, 82], "answer", "том 6.2 (стр. 81-82)")]
    assert got[0]["where"] == "63,08 т — том 6.1, стр. 80" and "63,08 т" in got[0]["nums"]
    assert got[0]["nums"] == ["63,08 т", "70,08 м³"]            # числа тома 6.3 (16,0; 9,6) к этой ссылке не относятся
    assert V.page_ref_mark(got[0]) == MARK3
    txt = V.page_refs_text({V.PAGE_REF_FIELD: got})
    assert txt.startswith("ссылка на страницу не подтверждена: том 6.2, стр. 81–82") and "том 6.1, стр. 80" in txt


@pytest.mark.parametrize("answer", [
    "Протяжённость участка составляет 7,3 км (том 3.1.1, стр. 24).",                    # «7,3 км» = «7300,00 м»
    "Протяжённость участка составляет 7300 м (том 3.1.1, стр. 25).",                    # число — на соседней странице
    "Расчётная скорость принята 100 км/ч (Том 3.1.1, стр. 24).",                        # на стр. 25 (±1)
    "Количество отходов корчевания пней составит 53,29 т (том 6.2, стр. 76).",
    "В томе 6.3 (стр. 79) указано 16 т отходов корчевания пней.",                        # «16» = «16,0» на стр. 78
])
def test_number_on_page_or_neighbour_confirms(proj, answer):
    from pmoos.pipeline import volumes as V
    assert V.page_refs_unconfirmed(proj, _a(answer=answer)) == []


@pytest.mark.parametrize("answer", [
    # чисел нет — слова пересказа со страницей не сверяются
    "В томе 3.1.1 (стр. 40) приведены параметры рассеивания выбросов.",
    "Исходные данные: том 3.1.1, стр. 40; том 6.2, стр. 81.",
    # оценка / сумма — дословно числа на странице не будет
    "Всего образуется около 120 т отходов (том 6.2, стр. 76).",
    # числа на странице нет и нигде в базе нет, но фраза предложения на странице есть — страница та
    "Количество отходов корчевания пней составит 99,99 т (том 6.2, стр. 80).",
    # страницы нет в базе (скан) / тома нет в проекте — проверить нечем
    "Протяжённость участка 8,888 км (том 3.1.1, стр. 500).",
    "Численность работающих 82 чел. (том 5.1.1.1, стр. 93).",
    # число в другом предложении части до «;» не относится к ссылке
    "Данные приняты по тому 3.1.1, стр. 40; численность работающих — 4521 чел.",
])
def test_not_checkable_or_rescued_is_not_marked(proj, answer):
    from pmoos.pipeline import volumes as V
    assert V.page_refs_unconfirmed(proj, _a(answer=answer)) == []


def test_nothing_of_sentence_on_page_is_marked(proj):
    """На странице ±1 нет ни чисел, ни фраз предложения — пометка (и без «где»: числа нет нигде в базе)."""
    from pmoos.pipeline import volumes as V
    a = _a(answer="Расход битума составляет 4521,7 т (том 3.1.1, стр. 40, 41).")
    got = V.page_refs_unconfirmed(proj, a)
    assert [(r["vol"], r["pages"], r["where"]) for r in got] == [("3.1.1", [40, 41], "")]
    assert V.page_ref_mark(got[0]) == "[⚠ значение 4521,7 т на стр. 40–41 тома 3.1.1 не найдено — сверить]"


def test_expert_fields_and_program_prefix_are_not_checked(proj):
    from pmoos.pipeline import volumes as V
    from pmoos.pipeline.block1_answers import _DRAFT_MARK, _PREFIX
    assert V.page_refs_unconfirmed(proj, _a(expert_fields=["answer"])) == []
    pref = _PREFIX + " — требуется: проверить значения: «<номер>» → «4521,7 т» (из «было»: том 3.1.1, стр. 40).\n"
    a = _a(answer=pref + _DRAFT_MARK + "Ответ по существу без ссылок.")
    assert V.page_refs_unconfirmed(proj, _a(answer=pref.replace("\n", " ") + "Ответ.")) != []   # без приставки — текст ИИ
    assert V.page_refs_unconfirmed(proj, a) == []
    assert V.page_refs_unconfirmed(None, _a()) == [] and V.page_refs_unconfirmed("НЕТ-ТАКОГО", _a()) == []


def test_reflag_sets_and_clears_field_and_marks_everywhere(proj):
    """Перепроверка ставит поле; пометка — в тексте сдаточных (mark_text), в причинах проверки, в карточке; исправили
    ответ — поле уходит."""
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as AT
    import app.gui.server as S
    a = _a()
    texts = {"6.1": "Текст тома 6.1. " * 30, "6.2": "Текст тома 6.2. " * 30, "6.3": "Текст тома 6.3. " * 30}
    V._reflag(proj, [a], texts)
    assert [r["vol"] for r in a[V.PAGE_REF_FIELD]] == ["6.2"]
    marked = AT.mark_text(a["answer"], a)
    assert "том 6.2 (стр. 81-82) " + MARK3 + " и том 6.3" in marked
    # вместе с пометкой «другой том» (A-03), которая встаёт внутрь ссылки: «том 6.3 [⚠ другой том ООС] (стр. 79)»
    b = dict(a, foreign_volume_refs=["6.2", "6.3"], target_volumes=["6.1"])
    mb = AT.mark_text(b["answer"], b)
    assert "том 6.2 [⚠ другой том ООС] (стр. 81-82) " + MARK3 + " и том 6.3 [⚠" in mb
    assert AT.mark_text(mb, b) == mb
    assert marked.count("[⚠ значени") == 1 and AT.mark_text(marked, a) == marked        # один раз, повторно не ставится
    assert "ссылка на страницу не подтверждена: том 6.2, стр. 81–82 (нет значений 63,08 т, 70,08 м³)" in AT.review_flags(a)
    assert AT.MARK_PREF_SAMPLE == "[⚠ значение … на стр. N тома X не найдено — сверить]" and AT.MARK_PREF_SAMPLE in AT.LEGEND
    assert S._page_refs_text(a).startswith("ссылка на страницу не подтверждена: том 6.2, стр. 81–82")
    html = (__import__("pathlib").Path(S.__file__).parent / "index.html").read_text(encoding="utf-8")
    assert "a.page_refs_text" in html
    snap = json.dumps(a, ensure_ascii=False, sort_keys=True)
    V._reflag(proj, [a], texts)
    assert json.dumps(a, ensure_ascii=False, sort_keys=True) == snap                      # повторная перепроверка — то же
    a["answer"] = "В томе 6.2 (стр. 76) указаны объёмы отходов корчевания пней в количестве 53,29 т (59,212 м³)."
    V._reflag(proj, [a], texts)
    assert V.PAGE_REF_FIELD not in a and "[⚠ значени" not in AT.mark_text(a["answer"], a)


def test_mark_goes_to_the_checked_occurrence_only():
    """Та же ссылка в другом предложении того же текста (не проверявшаяся) не помечается; текст за ссылкой изменён, а
    ссылка в тексте одна — помечается; уже стоящие рядом пометки месту не мешают."""
    from pmoos.output import answers_table as AT
    r = {"vol": "6.2", "pages": [81, 82], "field": "answer", "ref": "том 6.2 (стр. 81-82)",
         "after": " и том 6.3 (стр. 79) указаны о", "nums": ["63,08 т"], "where": ""}
    a = {"page_refs_unconfirmed": [r]}
    mark = "[⚠ значение 63,08 т на стр. 81–82 тома 6.2 не найдено — сверить]"
    t = "В том 6.2 (стр. 81-82) и том 6.3 (стр. 79) указаны объемы. Кроме того, том 6.2 (стр. 81-82) описывает площадки."
    m = AT._mark_pref(t, a)
    assert m == t.replace("В том 6.2 (стр. 81-82)", "В том 6.2 (стр. 81-82) " + mark, 1) and m.count(mark) == 1
    assert AT._mark_pref(m, a) == m
    assert AT._mark_pref("См. также том 6.2 (стр. 81-82) о площадках.", a).count(mark) == 1
    two = "См. том 6.2 (стр. 81-82) о площадках; том 6.2 (стр. 81-82) о лотках."
    assert AT._mark_pref(two, a) == two                                    # место неизвестно, ссылок две — не гадаем
    t3 = "В том 6.2 (стр. 81-82) [⚠ другой том ООС] и том 6.3 (стр. 79) указаны объемы."
    assert AT._mark_pref(t3, a).startswith("В том 6.2 (стр. 81-82) " + mark + " [⚠ другой том ООС]")


def test_shall_with_unconfirmed_page_ref_goes_manual_not_into_volume(proj):
    """«Стало» со ссылкой на страницу, которую страница не подтверждает, само в том не вносится (причина — в ручной
    строке); пометка — в тексте для ручного файла / перечня / PDF, в «стало» для тома её нет."""
    from pmoos.pipeline import volumes as V
    from pmoos.output import docx_writer as DW
    shall = "Количество отходов корчевания пней составит 63,08 т (том 6.2, стр. 81)."
    a = _a(answer="Ответ.", edit_shall=shall)
    a[V.PAGE_REF_FIELD] = V.page_refs_unconfirmed(proj, a)
    assert [r["field"] for r in a[V.PAGE_REF_FIELD]] == ["edit_shall"]
    why = DW._pref_reason(a, shall, "6.2")
    assert why.startswith("в «стало» ссылка на страницу не подтверждена: том 6.2, стр. 81") and "внесите вручную" in why
    assert DW._pref_reason(a, "Другой текст без ссылки.", "6.2") == "" and DW._pref_reason(_a(), shall, "6.2") == ""
    e = {"mode": "replace", "pref_why": why, "hint": "", "idx": 3, "k": 1}
    DW._struct_to_hint(e, demote=True)
    assert e["mode"] == "manual" and e["hint"] == why
    ms = DW._mark_src(a, "", "6.2")
    assert "[⚠ значение 63,08 т на стр. 81 тома 6.2 не найдено — сверить]" in DW._marked(shall, {"mark_src": ms})
    assert "⚠" not in shall                                                              # сам текст правки не меняется


def test_page_ref_check_failure_is_logged(proj, monkeypatch, capsys):
    from pmoos.pipeline import volumes as V

    def boom(*a, **k):
        raise RuntimeError("сбой сверки страниц")
    monkeypatch.setattr(V, "page_refs_unconfirmed", boom)
    a = _a()
    V._reflag(proj, [a], {"6.2": "Текст тома 6.2. " * 30})
    assert "№3: ссылки на страницы не проверены: сбой сверки страниц" in capsys.readouterr().out


def test_old_answers_without_field_and_long_input(proj):
    """Ответ прежней версии (поля нет) — как раньше; длинный сбойный текст — без перебора."""
    from pmoos.pipeline import volumes as V
    from pmoos.output import answers_table as AT
    a = _a()
    assert AT.mark_text(a["answer"], a) == AT.mark_text(a["answer"], dict(a, page_refs_unconfirmed=[]))
    assert not any("страницу" in x for x in AT.review_flags(a))
    evil = ["том" + " " * 40000 + "6.2, стр. 5", "том 6.2, стр. 5" + ", 5" * 15000 + " т",
            "том 6.2 (стр. 81)" + " 63,08 т" * 4000, "стр. " * 9000, "том 6.2, стр. " + "1" * 40000]
    t0 = time.perf_counter()
    for e in evil:
        V.page_refs_unconfirmed(proj, _a(answer=e, calc_task=e))
        AT._mark_pref(e, {"page_refs_unconfirmed": [{"vol": "6.2", "pages": [5], "ref": "том 6.2, стр. 5", "after": ""}]})
    assert time.perf_counter() - t0 < 5.0
