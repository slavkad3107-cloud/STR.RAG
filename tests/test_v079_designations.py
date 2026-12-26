"""Шифр сверяется целиком. Его цифры не служат величинами или датами."""
import pytest

from pmoos.pipeline.source_designations import check_designations, mask_designations


@pytest.mark.parametrize("code", [
    "МДС 42-19.2011", "МРР-2014", "МРР-3.1.09.04-12", "СП 54.12345.2024",
    "ГОСТ 12.3.456-77", "ГОСТ Р 54321-2024", "ГОСТ Р ИСО/МЭК 17025-2019",
    "ISO 9001:2015", "СНиП 2.03.01-90*", "СанПиН 1.2.3456-22",
    "СанПиН 2.2.1/2.1.1.3456-01", "ИТС 12-2022", "ПНД Ф 14.1:2:4.28-95",
])
def test_code_only(code):
    phrase = f"См. {code}, затем 9,25 м."
    assert mask_designations(phrase) == "См. " + " "*len(code) + ", затем 9,25 м."
    assert not check_designations([code.lower()], phrase)
    assert not check_designations([], phrase, f"В замечании упомянут {code}.")
    warning, = check_designations([], phrase)
    assert code in warning


@pytest.mark.parametrize("source,answer", [
    ("СП 24.13579.2011", "СП 24.13579.2021"),
    ("МДС 42-19.2011", "МДС 42-19"),
    ("МДС 42-19", "МДС 42-19.2011"),
    ("ГОСТ Р 50102-2020", "ГОСТ 50102-2020"),
    ("ГОСТ 12.1.200-89", "ГОСТ 12.1.200-88"),
    ("ГОСТ 12.1.200-89", "СП 12.1.200-89"),
    ("СНиП 2.03.01-90*", "СНиП 2.03.01-90"),
    ("МДС 42-19 и 2011 год", "МДС 42-19.2011"),
    ("СП 24.13579.2011.1", "СП 24.13579.2011"),
])
def test_other_designation_does_not_match(source, answer):
    assert check_designations([source], answer)
    assert check_designations([], answer, source)


def test_split_inside_one_snippet_only():
    name = "СП 1.1.4321-01"
    text = "См. СП\r\n1.1.4321–01."
    assert not check_designations([text], name)
    assert not check_designations(["СП1.1.4321‑01"], name)
    assert not check_designations(["СП1.1.4321—01"], name)
    assert check_designations(["СП", "1.1.4321-01"], name)
    assert check_designations(["СП\n\n1.1.4321-01"], name)
    assert mask_designations(text) == "См.   \r\n" + " "*len("1.1.4321–01") + "."


@pytest.mark.parametrize("quantity", [
    " - 20 м", " – 20 м", " - 10,2 м", " - 100 т", " - 12", "−20 м", "-20 м", "-20.5 м",
    ", 3,50 м", " — 0,001 кг", " 15.03.2027", "\n12 м³/с", "-10,25 м", "-1 250 м",
])
def test_measure_or_calendar_value_after_code(quantity):
    code = "СП 89.12345.2023"
    assert mask_designations(code + quantity) == " "*len(code) + quantity
    assert not check_designations([code], code + quantity)


def test_no_combining_digits_of_different_records():
    assert check_designations(["СП 14.123.2014", "СП 18.123.2024"], "СП 14.123.2024")
    assert len(check_designations([], "СП 14.123.2014. См. также СП14.123.2014.")) == 1


@pytest.mark.parametrize("text", [
    "По СП 20 м", "Согласно СП 1,20 м", "Согласно СП 3.12 км", "СП 1 200 м",
    "СП 1\u202f750,5 т", "СП 1\u00a0000 кг",
    "ВР1-ВР3", "ПК 2+40", "ПП РФ № 98", "ФЗ № 123", "СПб 20 м", "ВСП 12-81",
])
def test_other_scopes_and_real_quantities_unchanged(text):
    assert mask_designations(text) == text
    assert not check_designations([], text)
