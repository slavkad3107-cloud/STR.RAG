"""Представление отложенного автоматического текста, только вымышленные материалы."""

from copy import deepcopy

import pytest

from pmoos.output import answer_pending
from pmoos.output.form_task import task_text
from pmoos.pipeline import block1_answers as answers


def sample(body="Расчёт будет уточнён после получения сведений.", **fields):
    card = dict(
        number="4.7",
        remark="Проверить исходные величины. Том 2.8.",
        answer=body,
        status="draft",
        user_answer=None,
        needs_ai=False,
        category="Перерасчёт",
        confidence="low",
        requires_docs=True,
        answer_overclaims=True,
        overclaim_reason="проверить служебную причину",
        edit_location="Том 2.8, п. 7.5, таблица 8.3",
        target_volumes=["2.8"],
        missing_data="Подписанная ведомость нагрузок.",
        sources=[],
        retrieved_sources=[dict(file="Хранилище.pdf", loc="стр. 6", snippet="Закрытая выдержка.")],
    )
    card.update(fields)
    card["answer"] = answers.overclaim_text(card, card["overclaim_reason"])
    return card


@pytest.mark.parametrize(
    "body",
    [
        "Расчёт уточним.",
        "Обоснование будет дополнено.\nВедомость будет принята за основу.",
        "Замечание №4.7 принято. Материалы будут скорректированы.",
        "Замечание № 4.7 принято.",
        "После получения сведений результаты будут представлены.",
        "Внесём изменения в расчёт.",
        "Замечание №4.7 принято. Нужна проверка данных.",
    ],
)
def test_preliminary_task_replaces_only_the_automatic_promise(body):
    card = sample(
        body,
        correction="Неверная подстановка",
        edit_shall="Не переносить в форму",
        flags_stale=True,
        calc_task="Постороннее задание",
    )
    before = deepcopy(card)
    result = task_text(card)
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in result and "Ответ не подготовлен" in result
    assert "карточке" in result and card["missing_data"] in result and card["edit_location"] in result
    for part in (
        body,
        card["overclaim_reason"],
        card["edit_shall"],
        card["correction"],
        card["calc_task"],
        "Закрытая выдержка",
        "Хранилище.pdf",
        "принято",
    ):
        assert part not in result
    assert card == before


@pytest.mark.parametrize(
    "body",
    [
        "Проектом предусмотрено устройство ограждения. Ограждение будет выполнено весной.",
        "Сведения о работе установки будут представлены ежегодно.",
        "Расчёт приведён в приложении.",
        "Интенсивность принята по протоколу.",
        "Для вычисления требуется ведомость. Ведомость представлена в приложении.",
        "Фраза «Расчёт будет уточнён» исключена.",
        'Удалена фраза "Замечание №4.7 принято."',
        "Ранее указывалось, что расчёт будет уточнён. Теперь он приложен.",
        "Результат подписан. Документы содержат старую цитату «расчёт будет уточнён",
        "При устройстве основания будет применяться бетон.",
        "Фактические данные проверены.",
        "В примечании сохранена фраза «Замечание №4.7 принято».",
    ],
)
def test_no_scan_of_preamble_quotes_or_other_fields(body):
    item = sample(
        body,
        overclaim_reason="вместо обещания «будет уточнён» нужен расчёт",
        missing_data="Обоснование будет дополнено.",
        edit_shall="Данные будут уточнены.",
    )
    assert not task_text(item)


@pytest.mark.parametrize("status", ["accepted", "edited", "rejected", "proposed", "done", None])
def test_no_task_outside_draft(status):
    assert not task_text(sample(status=status))


@pytest.mark.parametrize(
    "field",
    [
        "answer",
        "user_answer",
        "needs_ai",
        "answer_overclaims",
        "overclaim_reason",
        "remark",
        "category",
        "retrieved_sources",
        "confidence",
    ],
)
def test_ambiguous_author_retains_the_original(field):
    item = sample()
    del item[field]
    assert not task_text(item)


@pytest.mark.parametrize(
    "changes",
    [
        {"manual_start": True},
        {"review_removed_claim": True},
        {"review_removed_claim": False},
        {"user_answer": "Свой текст"},
        {"user_answer": ""},
        {"expert_fields": ["answer"]},
        {"expert_fields": ["edit_shall"]},
        {"expert_fields": []},
        {"expert_fields": None},
        {"expert_fields": "answer"},
        {"ai_text": {"answer": "Архив ответа"}},
        {"ai_shall": {}},
        {"recovery_note": "Сбой"},
        {"reopen_history": [{}]},
        {"confirmed_requisites": ["Основание"]},
        {"force_apply": True},
        {"placements": {"2.8": {}}},
        {"generation_errors": []},
        {"answer_history": []},
        {"edited_at": "2025-01-30"},
        {"source_history": []},
        {"source_journal": "пусто"},
        {"retrieved_sources": []},
        {"retrieved_sources": [{}]},
        {"retrieved_sources": "словарь"},
        {"needs_ai": True},
        {"error": "Ошибка"},
        {"checks_failed": True},
        {"no_change": True},
        {"answer_overclaims": False},
        {"answer_overclaims": "true"},
        {"confidence": "high"},
        {"overclaim_reason": "прошлая причина"},
        {"answer": "Обоснование будет дополнено."},
    ],
)
def test_manual_or_unknown_source_cannot_be_substituted(changes):
    card = dict(sample(), **changes)
    before = deepcopy(card)
    assert task_text(card) == ""
    assert card == before


def test_identical_answer_and_copied_sibling_edit_are_protected():
    card = sample()
    card["user_answer"] = card["answer"]
    assert not task_text(card)
    card.update(expert_fields=["edit_shall"], edited_at="2025-01-30")
    assert not task_text(card)
    card["user_answer"] += "\nДобавленная вручную строка."
    assert not task_text(card)


def test_archived_promise_never_displaces_a_new_review():
    old = sample()
    text = "Промежуточный результат — 12,7 ед.\nПроверить исходный ряд."
    item = dict(
        old,
        user_answer=text,
        answer=text,
        expert_fields=["answer"],
        review_removed_claim=True,
        answer_overclaims=False,
        ai_text={"answer": old["answer"]},
        low_support=True,
    )
    assert answer_pending.pending_reason(item, working=True)
    assert not task_text(item)


def test_no_request_or_truncation_of_an_extended_request():
    card = sample(missing_data="", requires_docs=False)
    assert "фактический результат" in task_text(card)
    request = "Ведомость №5\n" + "Показатели и подтверждение. " * 22 + "Последняя подпись."
    card = sample(missing_data=request)
    assert "Последняя подпись" not in card["answer"]
    assert request in task_text(card)
    assert "Запрос" not in task_text(sample(missing_data="не требуется"))


@pytest.mark.parametrize(
    "changes",
    [
        {"location_mismatch": True},
        {"location_item_mismatch": True},
        {"location_mismatch_reason": "Конфликт"},
        {"_table_address_notes": {"2.8": "Проверка"}},
        {"target_volumes": ["2.8", "2.9"]},
        {"target_volumes": ["4.2"]},
        {"missing_volumes": ["2.8"]},
        {"volume_problem": "Не найдено"},
        {"edit_location": "Том 4.5, пункт 7"},
        {"edit_location": "Не определено"},
    ],
)
def test_address_is_checked_separately(changes):
    card = sample(**changes)
    result = task_text(card)
    assert "Сверить том" in result and card["edit_location"] not in result
    assert "ПРАВКА НЕ ЗАВЕРШЕНА" in result


def test_do_not_carry_an_unrelated_missing_data_request_into_a_noise_check():
    remark = "Проверить уровень шума при совместной работе техники. Том 2.8."
    card = sample(remark=remark, missing_data="Нужны данные для пересчёта выбросов загрязняющих веществ.")
    result = task_text(card)
    assert "выброс" not in result and "Сверить запрос" in result and "режимы" in result
    card = sample(remark=remark, missing_data="Состав и режимы работы машин по графику.")
    assert card["missing_data"] in task_text(card)


def test_a_source_added_to_a_draft_does_not_imply_an_edited_answer():
    item = sample()
    found = item["retrieved_sources"][0]
    chosen = dict(found, attribution="specialist")
    event = dict(
        action="add_found",
        position=0,
        found_ordinal=0,
        note="Внутреннее пояснение.",
        at="2026-03-05",
        previous=found,
        replacement=chosen,
        status="draft",
        old_text=found["snippet"],
        old_loc=found["loc"],
        new_loc=found["loc"],
    )
    item.update(edited_at=event["at"], sources=[chosen], source_history=[event])
    assert task_text(item) and event["note"] not in task_text(item)
    assert not task_text(dict(item, edited_at="2026-03-07"))
    assert not task_text(dict(item, source_history=[dict(event, status="accepted")]))
    assert not task_text(dict(item, source_history=[dict(event, found_ordinal=2)]))
