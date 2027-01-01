"""Уточнение границ измерений и ссылок в пояснительных записках."""

import pytest

from test_v0212_source_length_note import A, B, sample
from test_v0212_source_lengths import find


@pytest.mark.parametrize(
    "mention",
    [
        "По СП 12.34.2020, раздел А",
        "Согласно ГОСТ Р 00.123-10, раздел II",
        "По СНиП 2.03.07-89* часть 1, раздел Б, подраздел 4.",
        "По СНиП 2.03.07-89* ч. 2, раздел 4.",
    ],
)
@pytest.mark.parametrize("snippet,query", [(A, "28,73 км"), (B, "28.73 м")])
def test_reference_does_not_start_new_design_section(mention, snippet, query):
    note = sample(snippet, A + "\n" + mention + "\n" + B, query)
    assert "28.73км" in note and "28,73 м" in note


@pytest.mark.parametrize(
    "mention",
    [
        "Согласно СП 12.34.2020, раздел А\nРаздел Б",
        "По СП 12.34.2020,\nРаздел А",
        "По СП 12.34.2020, раздел А\nУчасток 3",
        "По СП 12.34.2020, раздел А\nВариант II",
        "По СП 12.34.2020, раздел А\nЛиния №3",
        "Часть 2, раздел 3",
    ],
)
def test_real_section_change_still_interrupts_note(mention):
    assert not sample(block=A + "\n" + mention + "\n" + B)


@pytest.mark.parametrize(
    "text",
    [
        "ГОСТ 3.5 м",
        "Цена | 3,5 | м",
        "Дата | 3.5 | м",
        "№ п/п | 3.5 | м",
        "Сумма | 3,5 | м | руб.",
        "Уклон | м | 3,5 | %",
        "Содержание | м | 3,5 | ‰",
        "Длина проходки 3,5 м каждый час",
        "Объём 3.5 м. куб.",
        "Объём 3,5 м кубических",
        "Площадь 3.5 м. кв.",
    ],
)
def test_do_not_suggest_other_quantities(text):
    assert not find("3,5 м", text)


@pytest.mark.parametrize(
    "text",
    [
        "Высота | 3,5 | м | К-5",
        "Ширина 3,5 м, глубина 2 м.",
        "По СП 12.34.2020 принята высота 3.5м.",
        "Не более 3,5 м",
        "Высота 3,5 м. Указана на чертеже.",
    ],
)
def test_keep_measurement_and_original_wording(text):
    assert [f["snippet"] for f in find("3,5 м", text)] == [text]


@pytest.mark.parametrize("index", ["2", "3"])
def test_wrapped_table_keeps_linear_amount_before_next_row(index):
    text = "Линия\nм\n3,5\n" + index + "\nУстановка стоек\nшт.\n9"
    assert find("3,5 м", text)
    assert not find("3,5 м", "Линия\nм\n3,5\n" + index)
    assert not find("3,5 м", "Ширина 3,5 м\n" + index + "\nУстановка стоек\nшт.\n9")


def test_cross_chunk_warning_requires_shared_literal_context():
    from pmoos.output import source_length_note
    from test_v0212_source_length_note import DOC

    prefix = "Следующая часть вычисления продолжительности строительства по этапам.\n"
    block = A + "\n" + prefix + B
    overlap = prefix + B + "\nЗавершение расчёта."
    card = dict(file=DOC, page_number=5, snippet=overlap, chunk_index=12)
    rows = [("old", block, dict(file=DOC, page_number=5, chunk_index=11))]
    assert source_length_note.note(rows, card, "28,73 м")
    for changed in [
        dict(chunk_index=14),
        dict(page_number=6),
        dict(snippet=B + "\nЗавершение расчёта."),
        dict(snippet="Другой " + overlap),
        dict(snippet=overlap.replace("этапам", "участкам")),
    ]:
        assert not source_length_note.note(rows, dict(card, **changed), "28,73 м")


@pytest.mark.parametrize("other", ["2,7 м", "3.2 м"])
def test_next_decimal_is_not_an_exponent(other):
    text = "Размеры 3,5 м " + other
    assert find("3,5 м", text)
    assert find(other, text)
    assert find("Размеры 3,5 м " + other, text)
    assert not find("3,5 м", "Объём 3,5 м 3")


@pytest.mark.parametrize("kind", ["п.", "табл."])
@pytest.mark.parametrize("space1, space2", [("", " "), (" ", ""), ("\u00a0", "\u202f")])
def test_abbreviated_reference_has_its_own_number(kind, space1, space2):
    query = kind + space1 + "2.3.4 3,5 м"
    original = kind + space2 + "2.3.4 Длина 3.5м."
    assert [h["snippet"] for h in find(query, original)] == [original]
    assert not find(query, original.replace("2.3.4", "2.3.41"))
    assert not find(query, original.replace("2.3.4", "2.3,4"))
    assert not find(query, original.replace("3.5м", "3,5 км и 9 м"))
