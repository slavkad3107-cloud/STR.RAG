"""Связь пускового комплекса с измерением должна сохраниться и при смене единицы."""
from copy import deepcopy

import pytest

from pmoos.pipeline.source_context import check_values

DISTANCE = "Длина трассы ПК 2 составляет 5,92 км."
OK = "Показатели | III категория (II – й пусковой комплекс)\nПротяжённость, м | 5920"


def check(rows, text=DISTANCE, remark="", field="answer"):
    if isinstance(rows, str):
        rows = [rows]
    sources = [dict(file="Схема.pdf", loc="стр. 22", snippet=r) if isinstance(r, str) else r for r in rows]
    original = deepcopy(sources)
    inputs = dict(answer="", correction="", shall="", volume_edits={}, remark=remark)
    if field == "volume":
        inputs["volume_edits"] = {"3.4": dict(edit_shall=text)}
    else:
        inputs[field] = text
    result = check_values(sources, **inputs)
    assert original == sources
    return result


@pytest.mark.parametrize("stage", [
    "ПК2", "ПК № 2", "Пусковой комплекс II", "II-й пусковой комплекс", "Ⅱ пусковой комплекс",
    "2-й пусковой комплекс", "II пусковой комплекс", "Пусковой комплекс № 2",
])
def test_phase(stage):
    assert not check(stage + ". Длина трассы 5 920 м.")


@pytest.mark.parametrize("row", [
    OK, "ПК | Протяжённость, м\n1 | 6350\n2 | 5920", "Протяжённость трассы 5,920 км для ПК 2.",
    "Длина трассы 6350 м (ПК 1). Длина трассы 5920 м (ПК 2).",
    "ПК 2. Длина трассы 5\u202f920 м. Мост. Длина 100 м.",
    "ПК 2. Длина трассы\n5920 м.", "5920 м — длина трассы ПК 2.",
])
def test_exact_metres_in_same_record(row):
    assert not check(row)


@pytest.mark.parametrize("wrong", [
    "ПК 1", "ПК 2 + 00", "ПК2+00", "ПК 2.1", "I пусковой комплекс", "Таблица 2",
    "Число полос 2", "ВР2", "II категория", "2 очереди", "Направление № 2",
])
def test_number_belongs_to_different_concept(wrong):
    assert check(wrong + ". Длина трассы 5920 м.")


@pytest.mark.parametrize("wrong", [
    "Ширина 5920 м", "Длина моста 5920 м", "Мост. Длина 5920 м", "Длина трассы 5920 м/с",
    "Длина трассы 5920 м²", "Длина трассы 5920 м ^2", "Длина трассы 5920 м³",
    "Длина трассы 5,92 км/год", "Длина трассы 592 мм", "Длина трассы -5920 м",
    "Не принята длина трассы 5920 м", "5920 м — длина кабеля связи",
    "Длина трассы 5919,999999999999999999999999999999999 м",
])
def test_wrong_role_sign_or_scale(wrong):
    assert check("ПК 2. " + wrong + ".")


@pytest.mark.parametrize("field", ["answer", "correction", "shall", "volume"])
@pytest.mark.parametrize("text", [
    DISTANCE, "ПК 2 — 5,92 км.", "Протяжённость 5,92 км (ПК 2).",
    "Для ПК 2 принята трасса протяжённостью 5,92 км.", "5,92 км составляет протяжённость трассы ПК 2.",
])
def test_no_mixing_two_records(text, field):
    rows = ["ПК 1. Длина трассы 5,92 км.", "ПК 2. Длина трассы 6,35 км."]
    assert check(rows, text, field=field)
    assert not check(OK, text, field=field)


def test_remark_specifies_scope_not_a_value():
    question = "Подтвердите длину трассы ПК 2"
    assert check("ПК 1. Длина трассы 5,92 км.", "5,92 км.", question)
    assert not check(OK, "5,92 км.", question)
    assert check([], DISTANCE, DISTANCE)


@pytest.mark.parametrize("flag", [
    {"status": "error"}, {"status": "deleted"}, {"error": "пустая страница"}, {"inactive": True},
    {"verified": False}, {"source_conflict": True}, {"tag": "ТОМ-АДРЕСАТ"},
])
def test_unusable_fragment(flag):
    assert check([dict(file="Расчёт.pdf", loc="стр. 22", snippet=OK, **flag), "ПК 2. Трасса."])


def test_alternate_length_and_address():
    src = "Таблица 4.2\n" + OK
    text = "Длина трассы ПК 2 составляет 5,92 км (5920 м) (таблица 4.2)."
    assert not check(src, text)
    assert check(src, text.replace("5920", "5921"))
    assert check([src, "Таблица 4.3. Общие положения"], text.replace("4.2", "4.3"))
    assert check(src, text.replace("таблица 4.2", "стр. 21"))
    assert not check(src, text.replace("таблица 4.2", "стр. 22"))


def test_separate_inventory_and_picket_ids():
    assert not check("Данные из ВР1-ВР3", "Приложения ВР1–ВР3")
    assert check("Количество 3 и 1", "Приложения ВР1–ВР3")
    assert check("ПК 2+40.", "ПК 2+50.")
    assert check("ПК 2+00. Длина 5920 м.\nПК 3+00. Длина 6330 м.", "ПК 3+00. Длина 5920 м.")
    assert check(OK, "Число полос 2.")
