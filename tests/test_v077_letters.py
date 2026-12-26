"""Номер и дата в одной записи. Синтетические документы и обозначения."""
import pytest

from pmoos.pipeline.source_letters import check_pairs


A = "Письмо № А-01/22 от 03.02.2024"
B = "Ответ № Б-23 от 04.02.2024"
MIX = "Письмо от 04.02.2024 № А-01/22"
TWO = "Ответы от 03.02.2024 № А-01/22 и № Б-23"


def src(text=A, **kw):
    return {"file": "Пример.pdf", "loc": "стр. 1", "snippet": text, "tag": "", **kw}


@pytest.mark.parametrize("text", [
    "Письмо от 03.02.2024 № а-01/22.",
    "Письмом от «3» февраля 2024 года № А-01/22",
    "ОТВЕТ от 2024-02-03 N. А-01/22",
    "Ответ № А‑\n01 / 22,\nот\n03.02.2024г.",
    "Письмо N А–01/22 от 3.2.2024 г.",
])
def test_spelling_and_order(text):
    assert not check_pairs([src(text)], A)
    assert not check_pairs([src()], text)
    assert check_pairs([], text)  # Пропуск разбора не может дать ложный успех.


@pytest.mark.parametrize("text", [
    TWO, "Письма № А-01/22 и № Б-23 от 03.02.2024",
    "Письма №№ А-01/22, Б-23 от 03.02.2024",
    "Ответы " + "органа, " * 13 + "от 03.02.2024 № А-01/22 и № Б-23. Приказ от 04.02.2024 № 12",
])
def test_shared_date_keeps_second_number(text):
    warning, = check_pairs([src()], text)
    assert "Б-23" in warning and "03.02.2024" in warning
    assert not check_pairs([src(), src(B.replace("04.", "03."))], text)


@pytest.mark.parametrize("line", [
    A + ", № Б-23 от 04.02.2024",
    TWO + " от 04.02.2024",
    A + "\n" + B,
    "Ответы от 03.02.2024 № А-01/22\nот 04.02.2024 № Б-23",
])
def test_adjacent_letters(line):
    assert not check_pairs([src(line)], A)
    assert not check_pairs([src(line)], B)
    warning, = check_pairs([src(line)], MIX)
    assert "разным записям" in warning and "Б-23" in warning and "03.02.2024" in warning


def test_cross_document_and_duplicates():
    evidence = [src(), src(B, file="Другое.pdf")]
    warning, = check_pairs(evidence, MIX + ". " + MIX)
    assert "разным записям" in warning
    assert not check_pairs([src(), src()], A)
    assert check_pairs([src(), src(MIX)], A)
    assert check_pairs([src("Письмо № А-01/22"), src("от 03.02.2024")], A)


@pytest.mark.parametrize("sep", [" | ", "…", "...", "\n\n", ";", "\f", ". "])
def test_omissions(sep):
    assert check_pairs([src("Письмо № А-01/22" + sep + "от 03.02.2024")], A)


@pytest.mark.parametrize("replacement", ["А-01/22-1", "А-01/22:1", "А-1/22", "А-О1/22", "A-01/22"])
def test_numbers_not_interchangeable(replacement):
    assert check_pairs([src(A.replace("А-01/22", replacement))], A)


@pytest.mark.parametrize("wrong", ["31.02.2024", "203.02.2024", "03.02.24"])
def test_invalid_date(wrong):
    text = A.replace("03.02.2024", wrong)
    warning, = check_pairs([src(text)], text)
    assert wrong in warning and "неоднозначна" in warning


def test_ambiguous_neighbour_and_document_kind():
    assert check_pairs([src(A + " № Б-23")], A)
    assert check_pairs([src("Ответ от 03.02.2024 № А-01/22 от 04.02.2024")], A)
    assert check_pairs([src("Справка № А-01/22 от 03.02.2024")], A)
    warning, = check_pairs([src("№ А-01/22 от 03.02.2024")], A)
    assert "вид документа" in warning


def test_only_selected_evidence():
    for flags in ({"verified": False}, {"source_conflict": True}, {"inactive": True},
                  {"parts": [{}, {}]}, {"loc": ""}, {"tag": "ТОМ-АДРЕСАТ 1"}):
        assert check_pairs([src(**flags)], A)
    for flags in ({}, {"attribution": "fragment"}, {"attribution": "quote"}, {"attribution": "specialist"}):
        assert not check_pairs([src(**flags)], A)
    assert check_pairs([src()], A, ("Пример.pdf",))
    assert not check_pairs([src(tag="ПРИЛОЖЕНИЕ Е")], A, ("Пример.pdf",))


@pytest.mark.parametrize("kind", ["Приказ", "Справка", "Протокол", "Ответ на замечание",
                                  "Постановление", "В письме приведён закон", "В соответствии с"])
def test_unrelated_kinds(kind):
    assert not check_pairs([], f"{kind} от 03.02.2024 № 18")


def test_approval_is_not_a_requisite():
    claim = "Согласование работ получено письмом от 03.02.2024 № А-01/22."
    warning, = check_pairs([src(A + " содержит сведения о порядке согласования.")], claim)
    assert "согласование" in warning and "А-01/22" in warning
    assert check_pairs([src(), src(B + " работы согласованы.")], claim)
    assert check_pairs([src(A + " работы не согласованы.")], claim)
    assert not check_pairs([src(A + " работы согласованы.")], claim)
    assert not check_pairs([src(A + ". Работы согласованы.")], claim)
    assert check_pairs([src(A)], A + ". Работы согласованы.")
    for text in ("Согласование не получено", "Нужно согласование", "Будет получено согласование",
                 "Если согласование получено", "Запрошено согласование", "Получено письмо о согласовании"):
        assert not check_pairs([src()], text + " по письму № А-01/22 от 03.02.2024.")


@pytest.mark.parametrize("line", [
    B + " работы согласованы, " + A + " содержит сведения о водоёме.",
    A + " содержит сведения о водоёме, согласование получено письмом № Б-23 от 04.02.2024.",
    A + " содержит информацию, " + B + " работы согласованы.",
])
def test_approval_is_not_transferred_between_records(line):
    warning, = check_pairs([src(line)], "Получено согласование письмом № А-01/22 от 03.02.2024.")
    assert "согласование" in warning and "А-01/22" in warning
