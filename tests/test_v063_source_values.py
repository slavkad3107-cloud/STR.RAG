"""Независимые контрпримеры аудита. Проекты, сетки и файлы индекса синтетические."""
import pickle

import pytest

from pmoos.paths import project_paths
from pmoos.pipeline import volumes as V


@pytest.mark.parametrize("quantity", ["2000 м³", "2026 т", "1999 руб.", "2099 кг/год", "1900 т", "2000,0 м³"])
def test_quantity_in_year_range(quantity):
    assert V.unsupported_numbers(f"Объём работ составит {quantity}.", "В 2026 г. принят проект.")
    assert not V.unsupported_numbers(quantity, "Подтверждённое значение " + quantity)


def test_plain_year_not_a_quantity():
    assert not V.unsupported_numbers("В 2026 г. планируется начало работ. Плановый год — 2027.", "")


@pytest.mark.parametrize("unit,other", [
    ("руб.", "руб./т"), ("м³", "м3/сут"), ("т", "т/год"), ("кг", "кг/год"),
    ("т/м³", "т/год"), ("км", "км/ч"), ("м³/с", "м3/ч"), ("мг", "мг/м3"),
    ("кг", "кг/м³"), ("м³/сут", "м3/с"), ("кг/год", "кг/м3"),
])
def test_different_dimensions_in_both_directions(unit, other):
    for left, right in ((unit, other), (other, unit)):
        assert V.unsupported_numbers(f"Значение 74,73 {left}", f"Принято 74,73 {right}")
        assert V.unsupported_numbers(f"Значение 74,73 {left}", f"Принято 74,731 {right}")


@pytest.mark.parametrize("text,source", [
    ("74,73 руб./т", "74.730 руб. / т"), ("17,4 м³/с", "17,4 куб. м/с"),
    ("74,73 т/год", "74,730 т / год"), ("3,827 км", "3,82705 км"),
])
def test_compatible_units(text, source):
    assert not V.unsupported_numbers(text, source)


NAME, FILE = "КОНТРОЛЬ", "Раздел ПД №6_ООС_том 6.1.pdf"
PAD = " Описание технических решений и мероприятий по охране окружающей среды." * 5


def _index(rows):
    path = project_paths(NAME)["root"] / "bm25_corpus.pkl"
    payloads = [dict(file=FILE, page_number=pg, loc=f"стр. {pg}", table_src=kind) for pg, kind, _ in rows]
    path.write_bytes(pickle.dumps(dict(count=len(rows), texts=[t for _, _, t in rows], payloads=payloads)))
    return path


@pytest.fixture
def proj():
    V._PROJECT_KEYS.clear()
    rows = [(42, "", "Масса отходов 561,22 т. Плата 74,73 руб./т." + PAD),
            (76, "", "Расход воды на хозяйственные нужды составляет 847,63 м³." + PAD),
            (44, "", "Количество грунта в продолжении 231,55 т." + PAD),
            (45, "", "Количество грунта 619,25 т. Расход воды на мойку 891,57 м³." + PAD),
            (42, "grid", "Таблица 5.1\nВид | т\nОтходы | 561,22"),
            (44, "grid", "Продолжение таблицы (начало на стр. 42): Таблица 5.1\nВид | т\nГрунт | 231,55"),
            (45, "grid", "Продолжение таблицы (начало на стр. 42): Таблица 5.1\nВид | т\nГрунт | 619,25"),
            (45, "grid", "Таблица 5.2\nРасход | м³\nМойка | 891,57")]
    _index(rows)
    yield rows
    V._PROJECT_KEYS.clear()
    V.use_project(None)


def _refs(text):
    return V.page_refs_unconfirmed(NAME, {"answer": text})


def test_each_value_of_single_reference_is_checked(proj):
    got = _refs("Масса отходов 561,22 т и расход воды 847,63 м³ (том 6.1, стр. 42).")
    assert [r["nums"] for r in got] == [["847,63 м³"]]
    assert not _refs("Масса отходов 561,22 т (том 6.1, стр. 42) и расход воды 847,63 м³ (том 6.1, стр. 76).")
    assert not _refs("Расход воды 847,63 м³ (том 6.1, стр. 76).")


@pytest.mark.parametrize("value", ["561,22 м³", "2000 м³", "2026 т", "74,73 руб.", "1561,22 т"])
def test_bad_unit_or_value_page(proj, value):
    assert _refs(f"Указано {value} (ТОМ 6.1, СТР. 42).")


def test_split_fraction_does_not_glue_decimal_lists_or_years(proj):
    _index([(42, "", "Отходы составляют 51,24, 53,29, 59,21 т. В 2020, 2021 гг." + PAD)])
    assert not _refs("Масса отходов 53,29 т (том 6.1, стр. 42).")
    assert _refs("Масса отходов 2020,2021 т (том 6.1, стр. 42).")


def test_only_same_table_rows_are_carried_to_another_page(proj):
    assert not _refs("Масса грунта 619,25 т (том 6.1, стр. 42).")
    assert not _refs("Масса отходов 561,22 т (том 6.1, стр. 45).")
    assert _refs("Расход воды 891,57 м³ (том 6.1, стр. 42).")
    assert not _refs("Расход воды 891,57 м³ (том 6.1, стр. 45).")


@pytest.mark.parametrize("bad", [b"broken-corpus", pickle.dumps({}),
                                 pickle.dumps(dict(texts=["x"], payloads=[], count=1))])
def test_damaged_corpus_preserves_old_warnings_and_retry_restores_checks(proj, bad):
    answer = {"number": "1", "remark": "Уточнить расход воды.", "target_volumes": ["6.1"],
              "answer": "Расход воды 847,63 м³ (том 6.1, стр. 42).", "edit_shall": "Текст правки."}
    texts = {"6.1": PAD}
    V._reflag(NAME, [answer], texts)
    before = answer["page_refs_unconfirmed"]
    path = project_paths(NAME)["root"] / "bm25_corpus.pkl"
    path.write_bytes(bad)
    answer["checks_failed"] = [V.CHECK_PRIMARY]
    V._reflag(NAME, [answer], texts)
    assert answer["page_refs_unconfirmed"] == before
    assert {V.CHECK_PRIMARY, V.CHECK_PAGE_REFS} <= set(V.checks_failed(answer))
    assert V._reflag(NAME, [answer], texts)["changed"] == 0
    answer["answer"] = "Расход воды 847,63 м³ (том 6.1, стр. 76)."
    _index(proj)
    V._reflag(NAME, [answer], texts)
    assert not answer.get("page_refs_unconfirmed")
    assert V.checks_failed(answer) == [V.CHECK_PRIMARY]


FLAT = "№ пл.: 0, № цеха: 0\n+\n6001\nАвтодорога\n1\n3\n5\n0,00\n1,29\n0,00\n7,00\n-\n-\n1\n400,00"
GRID = ("Учет | № ист. | Наименование источника | Вар. | Тип | Высота ист. (м) | Диаметр устья (м) | "
        "Объем ГВС | Скорость ГВС | Плотность | Темп. ГВС | Ширина источника (м)\n"
        "№ пл.: 0, № цеха: 0\n+ | 6001 | Автодорога | 1 | 3 | 5 | 0,00 | | | 1,29 | 0,00 | 7,00")


@pytest.mark.parametrize("row", [FLAT, GRID, FLAT + "\n" + GRID])
def test_iza_height_cannot_come_from_neighbouring_column(row):
    ctx = [("Том 6.2, стр. 246", row)]
    for n in (1, 3, 7, 9):
        assert V.iza_param_conflicts(f"Высота источника №6001 составляет {n} м.", ctx)
    assert not V.iza_param_conflicts("Высота источника №6001 составляет 5 м.", ctx)


def test_iza_grid_with_columns_in_other_order():
    ctx = [("тест", "№ ИЗА | Ширина источника (м) | Высота ист. (м)\n6001 | 7 | 5")]
    assert V.iza_param_conflicts("Высота источника №6001 составляет 7 м.", ctx)
    assert not V.iza_param_conflicts("Ширина источника №6001 составляет 7 м.", ctx)


def test_iza_recheck_uses_grid_even_when_plain_text_is_unstructured():
    _index([(246, "", PAD), (246, "grid", "Параметры источников\n" + GRID)])
    a = {"answer": "Ширина источника №6001 составляет 5 м.", "target_volumes": ["6.1"],
         "sources": [{"file": FILE, "loc": "стр. 246"}]}
    V._reflag_t13(NAME, a, {}, [])
    assert a["iza_param_conflicts"]
    a["answer"] = "Ширина источника №6001 составляет 7 м."
    V._reflag_t13(NAME, a, {}, [])
    assert not a["iza_param_conflicts"]


def test_rate_abbreviation_only_with_direct_rate_label():
    ctx = "Ставка 663,2 руб./т."
    assert not V.unsupported_numbers("Ставка 663,2 руб.", ctx)
    assert V.unsupported_numbers("Платёж 663,2 руб.", ctx)
    assert V.unsupported_numbers("Ставка 663,2 руб.", "Расчёт 663,2 руб./т.")


@pytest.mark.parametrize("form", ["ООО УК", "МБУ", "ФКУ", "полигон ТКО", "обществом с ограниченной ответственностью"])
def test_primary_detector_recognizes_extended_form_and_whole_name(form):
    phrase = f"Отходы передаются в {form} «Сосновка»."
    assert V.unsupported_requisites(phrase, "Село Сосновка") == ["«Сосновка»"]
    assert V.unsupported_requisites(phrase, f"{form} «Сосновка-Север»") == ["«Сосновка»"]
    assert not V.unsupported_requisites(phrase, phrase)
    assert not V.unsupported_requisites(phrase, "", (V.tok_norm(phrase),))


def test_primary_detector_short_forms_and_real_alias():
    assert V.unsupported_requisites("ООО «Мост»", "отреконструировать мост") == ["ООО «Мост»"]
    # ТК может быть частью зарегистрированного названия. Без него тождество не доказано.
    assert V.unsupported_requisites("ООО ТК «Вектор»", "ООО «Вектор»")
    assert not V.unsupported_requisites("ООО ТК «Вектор»", "ООО ТК «Вектор»")
    assert not V.unsupported_requisites("УПРЗА «Эколог»", "")


@pytest.mark.parametrize("unit,other", [
    ("т/год", "т/период"), ("м³/год", "м³/период"), ("руб./год", "руб./период"),
    ("кг/сут", "кг/ч"), ("тыс. т", "т"), ("млн. руб.", "руб."), ("тыс. руб.", "млн руб."),
    ("кВт", "МВт"), ("мВт", "МВт"), ("тыс. т", "тыс. т/год"), ("кг/ч", "кг/год"),
    ("т/год", "т"), ("руб.", "руб./т"), ("м³", "м³/сут"), ("мг", "мг/м³"),
])
def test_shared_unit_validation_for_answers_pages_and_generated_sections(proj, unit, other):
    from pmoos.pipeline import section_gen as G
    for left, right in ((unit, other), (other, unit)):
        claim = f"Значение 74,73 {left}"
        ctx = f"Принято 74,73 {right}"
        assert V.unsupported_numbers(claim, ctx)
        assert not V.unsupported_numbers(claim, claim)
        assert G._unsupported(claim, G._Ctx(ctx), table=False)
        assert not G._unsupported(claim, G._Ctx(claim), table=False)
        _index([(42, "", ctx + PAD)])
        assert _refs(f"{claim} (том 6.1, стр. 42).")
        assert not _refs(f"{ctx} (том 6.1, стр. 42).")


def test_iza_multiple_values_and_multiple_ids():
    ctx = [("Том 6.2", "№ ИЗА | Высота источника | Диаметр устья\n6001 | 5 | 1\n6002 | 9 | 3")]
    bad = V.iza_param_conflicts("Высота источника №6001 составляет 5 м, диаметр устья 7 м.", ctx)
    assert len(bad) == 1 and "диаметр 7 м" in bad[0] and "диаметр 1 м" in bad[0]
    assert not V.iza_param_conflicts("Высота источника №6001 составляет 5 м, а высота источника №6002 составляет 9 м.", ctx)
    bad = V.iza_param_conflicts("ИЗА 6001: высота 5 м, диаметр 1 м, ИЗА 6002: высота 8 м, диаметр 3 м.", ctx)
    assert len(bad) == 1 and "ИЗА 6002" in bad[0] and "высота 9 м" in bad[0]
