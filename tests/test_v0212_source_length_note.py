"""Две явно подписанные длины. Отличаем участок, формулу и единицы за период."""

from copy import deepcopy

import pytest

from pmoos.output import source_length_note as hints


A = "Длина проектируемой кабельной линии составляет 28.73км."
B = "Продолжительность строительства кабельной линии проектной длиной 28,73 м:"
DOC = "Освещение.pdf"


def sample(snippet=A, block=A + "\n" + B, query="28,73 км", page=7, name=DOC):
    candidate = dict(file=DOC, page_number=7, snippet=snippet)
    rows = [("1", block, dict(page_number=page, file=name))]
    before = deepcopy((candidate, rows))
    result = hints.note(rows, candidate, query)
    assert before == (candidate, rows)
    return result


@pytest.mark.parametrize(
    "snippet, query",
    [
        (A, "28.73км"),
        (A, "28,73"),
        (A, "кабельной линии"),
        (B, "28.73 м"),
        (B, "проектной длиной"),
        (B, "28,73м"),
    ],
)
def test_hint_only_shows_original_spellings(snippet, query):
    message = sample(snippet=snippet, query=query)
    assert "28.73км" in message and "28,73 м" in message and "стр. 7" in message
    assert "Сверьте" in message and "заменить" not in message


@pytest.mark.parametrize(
    "block",
    [
        A,
        B,
        A + "\nТ = 1 × 0,02873 / 2",
        A + "\nЛиния | м | 28,73",
        A + B.replace("кабельной", "воздушной"),
        A + B.replace("28,73", "28,731"),
        A + B.replace("28,73", "128,73"),
        A + B.replace("28,73 м", "28730 м"),
        A + B.replace("28,73 м", "28,73 км"),
        A + B.replace(" м:", " м²:"),
        A + B.replace(" м:", " м/сут:"),
        A + B.replace(" м:", " мм:"),
        A + B.replace("проектной длиной", "длиной"),
        A + "\nУсловия для другого участка\n" + B,
        A + "\n3. Другой объект\n" + B,
        A + "\nУчасток Б\n" + B,
        A + "\nВариант 2\n" + B,
        A + "\nПК 18\n" + B,
        A + "\n" + "описание " * 120 + B,
    ],
)
def test_no_assumption_on_different_scope_or_dimensions(block):
    assert not sample(block=block)


def test_same_document_and_question_only():
    assert not sample(page=8)
    assert not sample(name="Другая.pdf")
    assert not sample(query="28,73 м")
    assert not sample(query="Другая строка")
    assert not sample(query="1,8 км")
