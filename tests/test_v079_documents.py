"""Документы, числа после шифра и распавшиеся строки извлечённой таблицы."""
import pytest

from pmoos.pipeline.source_context import check_values
from pmoos.pipeline.source_dates import check_dates


def warnings(source, text):
    return check_values([dict(file="Лист.pdf", loc="стр. 1", snippet=source)], text, "", "", {})


@pytest.mark.parametrize("text", [
    "Акт №3 от 01.02.2021", "Акт №3 от 1 февраля 2021", "Акт №3 от 2021-02-01",
    "Акт от 1.2.2021 №3", "Акт от 1 февраля 2021 года №3",
])
def test_same_date(text):
    assert not warnings("Акт №3 от 01.02.2021", text)
    assert warnings("Акт №4 от 01.02.2021", text)
    assert warnings("Акт №3 от 02.02.2021", text)


@pytest.mark.parametrize("source,answer", [
    ("ГОСТ 1.2.2021-21", "Принято 01.02.2021"),
    ("СП 12.02.2021", "Принято 12.02.2021"),
    ("Акт №3 от 01.02.2021", "Акт №3 от 2021-02-02"),
    ("Справка №38 от 17.12.2025", "Справки №38 и №39 от 17.12.2025"),
    ("Справка №39 от 17.12.2025", "Справки №38, 39 от 17.12.2025"),
    ("Справка №38 от 17.12.2025", "Справки от 17.12.2025 №38 и №39"),
    ("Запрос №38 от 17.12.2025 | Справки №38 и №39", "Справки №38 и №39 от 17.12.2025"),
    ("Письмо №48 от 10.02.2010", "Постановление Правительства РФ от 10.02.2010 №48"),
    ("Постановление Правительства РФ от 10.02.2010 №47", "Постановление Правительства РФ от 10.02.2010 №48"),
    ("Постановление администрации от 10.02.2010 №48", "Постановление Правительства РФ от 10.02.2010 №48"),
    ("Приказ №2 от 2024-02-30", "Приказ №2 от 2024-02-30"),
])
def test_dates_cannot_be_borrowed(source, answer):
    assert check_dates([source], answer)
    assert warnings(source, answer)


def test_two_docs_with_one_date():
    source = "Справки №38 и №39 от 17.12.2025"
    assert not check_dates([source], "Справка №39 от 17.12.2025")
    assert not warnings(source, "Справки №38 и №39 от 17.12.2025")
    assert not check_dates(["Справка №38 от 17.12.2025", "Справка №39 от 17.12.2025"], source)


@pytest.mark.parametrize("value", ["20 м", "10,2 м", "100 т", "12,5 м"])
def test_value_after_code(value):
    code = "СП 41.12345.2022"
    assert warnings(code, f"{code} - {value}")
    assert warnings(code + ". Высота 1,2 м", f"{code} - {value}")


def test_staff_newlines():
    source = "Рабочие 75%\n24\nчел.\nИТР 25%\n8\nчел."
    assert not warnings(source, "Рабочие 24 чел., ИТР 8 чел.")
    assert warnings(source, "Рабочие 8 чел., ИТР 24 чел.")
    assert warnings(source.replace("24\nчел.", "24\nкг"), "Рабочие 24 чел.")
    assert warnings(source.replace("24\nчел.", "24\nпериод\nчел."), "Рабочие 24 чел.")
    assert not warnings("Рабочие в наиболее многочисленную смену 70%\n(мужчины 100%)\n21\nчел.",
                        "Рабочие в наиболее многочисленную смену 21 чел.")


def test_short_dash_not_lost():
    assert warnings("Снижение –12,5 м", "Снижение 12,5 м")
