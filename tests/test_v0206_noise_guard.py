"""Предварительная сверка не заменяет окончательный ответ. Только учебные данные."""

from copy import deepcopy

import pytest

from pmoos.output import answer_form, answer_pending, answer_topic, answers_table
from pmoos.pipeline import block1_answers


JOINT = "Совместная работа машин, нумерация таблиц результатов. Том 4.2, п.1 (лист 17; табл.2.7, табл.2.8)."
HEADER = (
    "Том 4.2, IV ПК. По замечанию к п. 1, лист 17. "
    "Предварительная сверка шума при совместной работе техники (табл. 2.7, 2.8, PDF 18–19)."
)
SUM = (
    "В таблице 2.7 (PDF 18) указан итог 52 дБА. "
    "Энергетическая сумма по пронумерованным строкам составляет 48,24 дБА."
)
TODO = (
    "Нужно сверить значения по строкам, состав и продолжительность совместной работы машин "
    "с графиком и исходным расчётом шума."
)
END = "Требуется проверить нумерацию таблиц."
FINAL = (
    "Уровни звука и совместная работа машин сверены с графиком работ, лист 12. "
    "В таблицах 2.7 и 2.8 приведены отдельные режимы. Нумерация проверена."
)
OLD = "Выполнен перерасчёт выбросов загрязняющих веществ."


def card(text=FINAL, **fields):
    row = dict(
        number="7",
        remark=JOINT,
        target_volumes=["4.2"],
        answer=text,
        user_answer=text,
        status="edited",
        expert_fields=["answer"],
    )
    row.update(fields)
    return row


@pytest.mark.parametrize(
    "snippet",
    [
        HEADER,
        HEADER + " " + SUM,
        SUM + " " + TODO,
        SUM + " " + END,
        TODO,
        HEADER.replace("сверка шума", "СВЕРКА\u00a0ШУМА"),
        HEADER.replace("сверка", "свер\u200bка"),
        "Предварительная сверка шума при одновременной работе техники.",
        SUM + " Соответствие значений машинам нужно проверить по индивидуальным расчётам.",
        "«" + HEADER + "»",
    ],
)
def test_preliminary_survives_removed_no_data_sentence(snippet):
    row = card(snippet)
    assert "сверку шума" in answer_pending.pending_reason(row)
    assert answers_table.ready_info(row)[0]
    with pytest.raises(ValueError, match="сверку шума"):
        block1_answers._require_answer(row)


@pytest.mark.parametrize(
    "part",
    [
        FINAL,
        SUM + " " + FINAL,
        "Проверка расчёта выбросов завершена.",
        "В прежней редакции стояло «" + HEADER + "». " + FINAL,
        "Предварительная сверка шума при совместной работе техники завершена. " + FINAL,
        HEADER[:-1] + " завершена. " + FINAL,
        "Предварительная сверка водопотребления. Объём подтверждён актом.",
        "Требуется проверить нумерацию таблиц в приложении о почвах.",
    ],
)
def test_clear_when_current_reply_is_final_or_different_subject(part):
    row = card(HEADER + " " + TODO, user_answer=part, ai_text={"answer": HEADER + " " + TODO})
    assert not answer_pending.response_reason(row)


@pytest.mark.parametrize("field", ["edit_shall", "missing_data", "correction", "calc_task", "volume_edits"])
def test_adjacent_air_task_is_preserved_in_card_and_absent_in_reply(field):
    row = card(edit_location="Том 4.2, п. 1", edit_was="Цитата старого текста")
    row[field] = {"4.2": {"edit_shall": OLD}} if field == "volume_edits" else OLD
    before = deepcopy(row)
    hits = answer_topic.noise_conflicts(row)
    assert hits and hits[0]["required"]
    assert hits[0]["field"] == ("edit_shall" if field == "volume_edits" else field)
    assert "теме" in answer_pending.pending_reason(row)
    with pytest.raises(ValueError, match="теме"):
        block1_answers._require_answer(row)
    body = answers_table._answer_body(row)
    assert FINAL in body and "скрыты" in body and hits[0]["label"] in body and OLD not in body
    assert OLD not in answer_form._response(row)
    assert row == before
    row.pop(field)
    assert not answer_pending.pending_reason(row)
    block1_answers._require_answer(row)


@pytest.mark.parametrize(
    "remark,side",
    [
        ("Сопоставить результаты расчёта выбросов и шума при совместной работе машин.", OLD),
        ("Уточнить выбросы при совместной работе машин.", OLD),
        (JOINT, "Расчёт выбросов не требуется."),
        (JOINT, "Взяли график из расчёта выбросов."),
        (JOINT, "В прежнем обосновании стояло «" + OLD + "»."),
        ("Сверить шумность насосов.", "Источники шума и выбросов отображены на плане."),
    ],
)
def test_no_topic_block_on_other_subject_or_distinction(remark, side):
    row = card(remark=remark, correction=side)
    assert not answer_topic.noise_conflicts(row)
    assert side in answers_table._answer_body(row)


def test_current_user_field_excludes_older_text_and_allows_expert_to_finish():
    row = card(HEADER + " " + SUM + " " + TODO, user_answer=FINAL, edit_shall="Режим работы уточнён.")
    assert not answer_pending.pending_reason(row)
    block1_answers._require_answer(row)
    body = answers_table._answer_body(row)
    assert FINAL in body and HEADER not in body and row["edit_shall"] in body


@pytest.mark.parametrize("old", ["Выбросы загрязняющих веществ.", "Исходные данные по выбросам"])
def test_short_legacy_field_is_not_a_source_for_acoustic_answer(old):
    row = card(
        missing_data=old, correction="Уточнён режим работы.", edit_shall="Обе установки работают совместно."
    )
    text = answers_table._answer_body(row)
    assert old not in text and row["correction"] in text and row["edit_shall"] in text
    assert row["missing_data"] == old


def test_same_word_in_one_volume_keeps_other_volume_and_original_quote():
    row = card(
        remark="Проверить шум при совместной работе техники.",
        target_volumes=["7", "8"],
        volume_edits={
            "7": {"edit_shall": OLD, "edit_was": "Исходная фраза"},
            "8": {"edit_shall": "Оборудование работает раздельно."},
        },
    )
    saved = deepcopy(row)
    body = answers_table._answer_body(row)
    assert "Оборудование работает раздельно." in body and "Исходная фраза" in body
    assert OLD not in body and "Стало · том 7" in body and row == saved
