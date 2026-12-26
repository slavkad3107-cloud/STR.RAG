"""Подстановка уже найденных чисел в чужие строки. Все примеры учебные."""
from itertools import permutations

import pytest

from pmoos.pipeline.source_roles import diagnose


def _source(text, page=8, **extra):
    return dict(snippet=text, file="Учебный том", loc=f"стр. {page}", **extra)


def _check(source, answer):
    return diagnose([_source(source)], answer, "", "", {})


@pytest.mark.parametrize("layout", ["строки", "фразы"])
def test_people_permutations(layout):
    names = ("Максимальное количество работающих", "Рабочие", "ИТР", "Рабочие в смену")
    counts = (26, 21, 5, 14)
    rows = list(zip(names, counts))
    if layout == "строки":
        source = "\n".join(f"{name} | {n} | чел." for name, n in rows[::-1])
    else:
        source = " ".join(f"{name} {n} чел." for name, n in rows)
    for selected in permutations(counts):
        answer = ", ".join(f"{name} {n} чел." for name, n in zip(names, selected))
        assert len(_check(source, answer)) == sum(a != b for a, b in zip(counts, selected))


def test_shift_after_number_and_line_breaks():
    snippet = "Рабочие 24 чел.\nРабочие в наиболее многочисленную смену 75%\n18 чел."
    assert not _check(snippet, "Рабочие 18 человек в смену.")
    warning, = _check(snippet, "Рабочие 18 чел.")
    assert all(t in warning for t in ("Учебный том", "стр. 8", "строки 2–3", "24 чел", "строка 1"))


def test_shift_note_continues_the_label_cell():
    snippet = ("Рабочие | 24 | чел.\nРабочие в наиболее многочисленную смену 75%\n"
               "(мужчины 90%) | 18 | чел.")
    assert not _check(snippet, "Рабочие 24 чел., рабочие в смену 18 чел.")
    for wrong in ("Рабочие 18 чел.", "ИТР 18 чел.", "Всего 18 чел."):
        warning, = _check(snippet, wrong)
        assert "рабочие в смену" in warning and "строки 2–3" in warning


@pytest.mark.parametrize("next_line", [
    "(мужчины 90%) | 18 | чел. | 6 | чел.", "(мужчины 90%) | 18 | кг",
    "Другая строка (мужчины 90%) | 18 | чел.", "(ИТР 25%) | 18 | чел.",
])
def test_shift_note_cannot_absorb_another_row_or_column(next_line):
    snippet = "Рабочие в смену 75%\n" + next_line
    assert not any("рабочие в смену" in m for m in _check(snippet, "Всего 18 чел."))


def test_natural_list_and_separate_edits():
    s = _source("Рабочие 17 чел., ИТР 4 чел., служащие 3 чел., МОП 2 чел.")
    good = "17 рабочих, 4 ИТР, 3 служащих и 2 работника МОП."
    misplaced = "ИТР 3 чел."
    edits = {"А": {"edit_shall": misplaced}, "Б": {"edit_shall": good}}
    messages = diagnose([s], good, good, "", edits)
    assert len(messages) == 1 and "Том А" in messages[0] and "служащие" in messages[0]
    assert len(diagnose([s], misplaced, misplaced, misplaced, edits)) == 1
    assert len(diagnose([s], "", "17 рабочих, 3 ИТР и 4 служащих.", "", {})) == 2
    assert len(diagnose([s], "", "", misplaced, {})) == 1


@pytest.mark.parametrize("answer", [
    "Ранее рабочие 4 чел.", "От 2 до 4 рабочих.", "Срок 4 рабочих дня.",
    "Рабочие и ИТР 4 чел.", "Рабочие 2–4 чел.", "Потребуется 4 рабочих дня.",
])
def test_no_false_assignment(answer):
    assert not _check("Рабочие 17 чел., ИТР 4 чел.", answer)


def test_disagreement_and_explicit_scope():
    a = _source("Рабочие 7 чел., ИТР 2 чел.", page=3)
    b = _source("Рабочие 2 чел., ИТР 7 чел.", page=4)
    message, = diagnose([a, b], "Рабочие 7 чел.", None, None, {})
    assert all(t in message for t in ("Уточните источник", "стр. 3", "стр. 4"))
    assert not diagnose([a, b], "Стр. 3. Рабочие 7 чел. Стр. 4. Рабочие 2 чел.", "", "", {})
    assert diagnose([a, b], "Стр. 4. Рабочие 7 чел.", "", "", {})
    text = "Таблица 1. Рабочие 7 чел., ИТР 2 чел.\nТаблица 2. Рабочие 2 чел., ИТР 7 чел."
    assert not _check(text, "Таблица 1. Рабочие 7 чел. Таблица 2. Рабочие 2 чел.")
    assert _check(text, "Таблица 2. Рабочие 7 чел.")


def test_same_value_in_two_rows_is_allowed():
    assert not _check("Рабочие 11 чел., ИТР 11 чел.", "Рабочие 11 чел.")


def test_thousands_not_the_last_three_digits():
    source = "Рабочие 1\u202f245 чел., ИТР 245 чел."
    assert not _check(source, "1 245 рабочих, 245 ИТР.")
    assert _check(source, "Рабочие 245 чел.")


def test_target_files_never_replace_evidence():
    s = _source("Рабочие 12 чел., ИТР 5 чел.")
    answer = "Рабочие 5 чел."
    assert not diagnose([s], answer, "", "", {}, [s["file"]])
    assert not diagnose([dict(s, tag="ТОМ-АДРЕСАТ")], answer, "", "", {})
    assert diagnose([dict(s, tag="ПРИЛОЖЕНИЕ")], answer, "", "", {}, [s["file"]])
    assert not diagnose([], answer, "", "", {}, remark=s["snippet"])


@pytest.mark.parametrize("layout", ["строки", "фразы"])
def test_literal_labels_with_unknown_vocabulary(layout):
    text = ("Приток | 37 | м³/ч\nОтток | 15 | м³/ч" if layout == "строки"
            else "Приток — 37 м³/ч. Отток — 15 м³/ч.")
    assert not _check(text, "Отток — 15 м³/ч.")
    assert _check(text, "Отток — 37 м³/ч.")
    assert not _check(text, "Накопление — 15 м³/ч.")
    assert not diagnose([_source("Приток — 37 м³/ч."), _source("Отток — 15 м³/ч.")],
                        "Отток — 37 м³/ч.", "", "", {})


@pytest.mark.parametrize("first,second", [("1 11 111 11 11 1", "2 22 222 22 22 2"),
                                         ("11111111111", "22222222222")])
def test_waste_independent_amounts(first, second):
    text = f"Код по ФККО | Объём, м³ | Масса, т\n{first} | 7,4 | 1,6\n{second} | 8,9 | 3,7"
    for volume, mass, n in [("7,4", "1,6", 0), ("7,4", "3,7", 1), ("8,9", "1,6", 1), ("8,9", "3,7", 2)]:
        answer = f"ФККО {first} — {volume} м³ и {mass} т."
        assert len(_check(text, answer)) == n


def test_waste_titles_with_two_line_breaks():
    a = "«Крошка\n учебного материала» составит 4 т/период."
    b = "«Гранулы второго материала» составит\n2 т/период."
    assert not _check(a + "\n" + b, "Крошка учебного материала составит 4 т/период.")
    issues = _check(a + "\n" + b, "Крошка учебного материала составит 2 т/период.")
    assert len(issues) == 1 and "гранулы второго материала" in issues[0]


def test_code_header_cannot_cross_the_next_table():
    table = ("Таблица 1. Пример (1 11 111 11 11 1)\nВид | Масса, т\nИтого | 8\n"
             "Таблица 2. Пример (2 22 222 22 22 2)\nВид | Масса, т\nИтого | 6")
    assert not _check(table, "ФККО 1 11 111 11 11 1 — 8 т.")
    assert _check(table, "ФККО 1 11 111 11 11 1 — 6 т.")
