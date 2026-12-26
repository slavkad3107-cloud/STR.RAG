"""Проверка смысла сообщения о решении ведомства в пределах одного письма."""
import pytest

from pmoos.output.source_letter_lookup import requested
from pmoos.pipeline.source_letters import _records, check_pairs


REF = "Письмо № А-01 от 03.02.2024."
START = "Письмом № А-01 от 03.02.2024 "
YES = START + "работы согласованы."
NO = START + "в согласовании работ отказано."
OTHER = "Письмом № Б-02 от 03.02.2024 "


def warnings(claim, *quotes):
    sources = [dict(file="Пример.pdf", loc=f"стр. {i}", snippet=t) for i, t in enumerate(quotes, 1)]
    return check_pairs(sources, claim)


@pytest.mark.parametrize("negative", [
    NO, START + "получен отказ в согласовании.", START + "получено уведомление об отказе.",
    START + "отказано в согласовании.", "В согласовании отказано письмом № А-01 от 03.02.2024.",
    REF + " Отказано.", REF + " В согласовании отказано.", REF + " Получен отказ.",
    REF + " Отказ в согласовании.", REF + " Получено уведомление об отказе в согласовании.",
    REF + "\nВ согласовании работ отказано.", REF + " Отказ.",
])
def test_refusal_in_either_direction(negative):
    assert not warnings(negative, negative)
    assert warnings(negative, YES)
    assert warnings(YES, negative)
    assert warnings(negative, REF)


@pytest.mark.parametrize("positive", [
    YES, START + "согласовано проведение работ.", START + "согласование работ получено.",
    START + "выполнение работ согласовано.", REF + " Согласовано.", REF + " Работы согласованы.",
    "Получено согласие на проведение работ по письму № А-01 от 03.02.2024.",
])
def test_approval_in_either_direction(positive):
    assert not warnings(positive, YES)
    assert warnings(positive, NO)
    assert warnings(NO, positive)
    assert warnings(positive, REF)


@pytest.mark.parametrize("text", [
    "если работы согласованы, уведомить исполнителя.", "в случае отказа в согласовании подать заявку.",
    "при условии, что работы согласованы.", "работы должны быть согласованы.",
    "согласование будет получено.", "может быть отказано в согласовании.", "ожидается отказ.",
    "предстоит получить согласование.", "работы согласованы?", "будут ли согласованы работы?",
])
def test_conditions_and_questions_are_not_decisions(text):
    conditional = START + text
    assert not warnings(conditional, REF)
    assert warnings(YES, conditional)
    assert warnings(NO, conditional)


def test_absence_is_not_an_explicit_refusal():
    not_yet = START + "согласование не получено."
    assert not warnings(not_yet, REF)
    assert warnings(NO, not_yet)
    assert warnings(YES, not_yet)
    assert warnings(START + "работы не согласованы.", YES)
    assert warnings(NO, START + "отказ не получен.")
    assert warnings(YES, START + "в согласовании не отказано.")


@pytest.mark.parametrize("text", [
    "отказ не поступал.", "не получен отказ в согласовании.", "не получено уведомление об отказе.",
    "отказ в согласовании работ не получен.", "в согласовании не было отказано.",
])
def test_missing_refusal_is_not_a_decision(text):
    assert warnings(REF + " Отказано.", START + text)
    assert warnings(REF + " Согласовано.", START + text)


@pytest.mark.parametrize("separator", [", ", " и ", ". ", "; ", "\n"])
def test_neighbour_is_not_a_decision_for_this_letter(separator):
    other = OTHER + "в согласовании работ отказано."
    line = YES.rstrip(".") + separator + other
    assert not warnings(YES, line)
    assert not warnings(other, line)
    assert warnings(NO, line)
    assert warnings(OTHER + "работы согласованы.", line)
    assert warnings(NO, REF, other)


def test_contradictions_are_not_settled_by_the_first_quote():
    for quotes in ((YES, NO), (NO, YES), (YES + " " + NO,)):
        assert warnings(YES, *quotes)
        assert warnings(NO, *quotes)
    assert not warnings(YES, YES, YES)
    assert not warnings(NO, REF, NO)


def test_subject_identifiers_and_conditions():
    conditional = START + "работы согласованы при условии соблюдения сроков."
    assert warnings(YES, conditional)
    assert not warnings(conditional, conditional)
    assert warnings(START + "работы согласованы без условий.", conditional)
    assert warnings(START + "работы согласованы по объекту А.", START + "работы согласованы по объекту Б.")
    assert warnings(YES, START + "согласован график работ.")


def test_keep_record_format_and_search():
    pair, = _records(YES)
    assert tuple(pair) == ("А-01", "03.02.2024", True, True, True)
    denied, = _records(NO)
    assert tuple(denied) == ("А-01", "03.02.2024", True, True, False)
    assert requested(YES) == requested(NO) == {("А-01", "03.02.2024")}
