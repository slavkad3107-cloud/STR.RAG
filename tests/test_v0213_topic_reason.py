"""Причина отказа не должна отправлять проверять неподтверждённый предмет расчёта."""

from copy import deepcopy

import pytest

from pmoos.output import answer_pending as pending, noise_request
from pmoos.pipeline import block1_answers


JOINT = "Совместная работа машин, нумерация таблиц результатов. Том 4.2, п.1 (лист 17; табл.2.7, табл.2.8)."
AIR = "Нужны данные ПОС для пересчёта выбросов загрязняющих веществ."
MACHINES = "Состав и режимы работы машин по ПОС."


def card(remark=JOINT, missing=AIR, **extra):
    return dict(
        number="7",
        status="draft",
        remark=remark,
        answer="Выбросы пересчитаны.",
        target_volumes=["4.2"],
        missing_data=missing,
        **extra,
    )


@pytest.mark.parametrize(
    "extra", [{}, {"user_answer": "Состав техники уточняется.", "expert_fields": ["answer"]}]
)
def test_review_headers_before_acting_on_suspect_request(monkeypatch, extra):
    def no_io(*args, **kwargs):
        pytest.fail("Подсказка не должна читать оригиналы документов.")

    monkeypatch.setattr(noise_request, "verified_subject", no_io)
    row = card(**extra)
    original = deepcopy(row)
    why = pending.pending_reason(row)
    assert why == pending.response_reason(row) == pending.data_reason(row)
    assert "подписями таблиц" in why and "Не хватает данных" in why
    assert "выброс" not in why and "шум" not in why
    with pytest.raises(ValueError, match="подписями таблиц"):
        block1_answers._require_answer(row)
    assert pending.missing_text(row) == AIR
    assert row == original


def test_explicit_noise_instruction_and_explicit_noise_reply():
    row = card("Проверить уровни шума при работе машин.")
    why = pending.pending_reason(row)
    assert "шум" in why and "Не хватает данных" in why and "выброс" not in why
    row = card(user_answer="Шум при совместной работе техники подтверждён.")
    assert "другой теме" in pending.pending_reason(row)


@pytest.mark.parametrize(
    "remark,request_text",
    [
        (JOINT, MACHINES),
        (JOINT, "Пересчёт выбросов не требуется. " + MACHINES),
        (JOINT, "В черновике стояло «Пересчёт выбросов». " + MACHINES),
        ("Уточнить выбросы при совместной работе машин.", AIR),
        ("Сопоставить результаты расчёта шума и выбросов.", AIR),
        ("Проверить итог в таблице.", AIR),
    ],
)
def test_preserve_other_requests(remark, request_text):
    row = card(remark, request_text)
    assert pending.response_reason(row) == "получить недостающие данные: " + request_text
    assert not pending.data_reason(dict(row, missing_data="", answer="Проверено по ведомости."))
