"""Задание вместо старого автоматического обещания только в рабочей форме."""

from __future__ import annotations

import re

from . import answer_pending as pending, answer_topic
from ..answer_fields import request_text
from ..pipeline import block1_answers as answers, volume_assignment
from ..pipeline.volnum import volume_numbers

_ACK = re.compile(r"замечание\s+№\s*[\w-]+(?:\.[\w-]+)*\s+принято(?:[.!](?=\s|$)|$)", re.I)
_OTHER_TEXT = re.compile(
    r"\b(?:цитат[аыу]|прежн(?:ий|его) ответ\w*|ранее (?:указывалось|было)|"
    r"исключена фраза|было написано|вместо слов)\b",
    re.I,
)


def _automatic(item):
    # user_answer заполнялся даже при изменении соседней графы. Не восстанавливаем
    # авторство по совпадению строк, если в карточке есть следы ручной работы.
    if (
        item.get("status") != "draft"
        or item.get("needs_ai") is not False
        or item.get("answer_overclaims") is not True
        or item.get("error")
        or item.get("confidence") != "low"
        or "user_answer" not in item
        or item["user_answer"] is not None
        or any(
            k in item
            for k in (
                "expert_fields",
                "ai_text",
                "ai_shall",
                "manual_start",
                "review_removed_claim",
                "reopen_history",
                "recovery_note",
                "generation_errors",
                "answer_history",
            )
        )
        or any(
            item.get(k)
            for k in ("confirmed_requisites", "force_apply", "placements", "no_change", "checks_failed")
        )
    ):
        return False
    # У старых карточек модель не записывалась. Требуем исходную подборку
    # и точное совпадение служебной части с активными полями этой же карточки.
    pool = item.get("retrieved_sources")
    if (
        not isinstance(pool, list)
        or not pool
        or not all(isinstance(s, dict) for s in pool)
        or not any(
            all(isinstance(s.get(k), str) and s[k].strip() for k in ("file", "loc", "snippet")) for s in pool
        )
    ):
        return False
    if any(k in item for k in ("edited_at", "source_history", "source_journal")):
        # Добавление источника меняет время карточки и без правки ответа.
        from .source_ledger import read

        log = item.get("source_history")
        if not isinstance(log, list) or not log or not item.get("edited_at"):
            return False
        read(item)
        if (
            log[-1].get("at") != item["edited_at"]
            or log[-1].get("action") != "add_found"
            or any(row.get("status") not in ("draft", "proposed") for row in log)
        ):
            return False
    if not all(
        isinstance(item.get(k), str) and item[k].strip()
        for k in ("remark", "category", "answer", "overclaim_reason")
    ):
        return False
    text = item["answer"]
    return (
        text.count(answers._DRAFT_MARK) == 1
        and text.count(answers._PREFIX) == 1
        and text == answers.overclaim_text(item, item["overclaim_reason"])
    )


def _promise(body):
    # Проверяем действующее тело независимо от первой причины незавершённости.
    # Архивные цитаты, пояснения программы и запрос недостающих данных не учитываем.
    active = answer_topic._QUOTED.sub(" ", body).strip()
    if any(c in active for c in '«»"„“”'):
        return False
    if ack := _ACK.match(active):
        # Если после вводной фразы уже изложен результат, не заменяем
        # его заданием лишь из-за слова «принято».
        active = active[ack.end() :].strip()
        if not active or re.fullmatch(r"(?:нужна|требуется) проверка(?: данных)?[.!]?", active, re.I):
            return True
    for part in pending._parts({"answer": active}):
        if _OTHER_TEXT.search(part) or pending._REPORTING.search(part) and not pending._DELAY.search(part):
            continue
        for match in pending._PROMISE.finditer(part):
            if (
                pending._ALWAYS.search(match[0])
                or pending._OBJECT.search(part)
                or pending._DELAY.search(part)
                or match[0] == part
            ):
                return True
    return False


def _address(item):
    location = (item.get("edit_location") or "").strip()
    targets = item.get("target_volumes")
    if (
        not location
        or not isinstance(targets, list)
        or not targets
        or any(
            item.get(k)
            for k in (
                "location_mismatch",
                "location_item_mismatch",
                "location_mismatch_reason",
                "_table_address_notes",
                "missing_volumes",
                "volume_problem",
            )
        )
        or volume_assignment.mismatch(item)
        or set(volume_numbers(location)) != set(targets)
        or _promise(location)
    ):
        return "Сверить том и место правки с замечанием и действующей редакцией."
    return "Проверить адрес из карточки — " + location


def task_text(item: dict) -> str:
    """Пустая строка сохраняет прежний вывод целого ответа. Статус не меняется."""
    if not isinstance(item, dict):
        return ""
    try:
        if not _automatic(item) or not _promise(answers._draft_answer(item["answer"])):
            return ""
        lines = ["ПРАВКА НЕ ЗАВЕРШЕНА. Ответ не подготовлен.", _address(item)]
        remark = item["remark"].strip()
        if re.search(r"\bлист(?:е|а|ы|ах)?\s*№?\s*\d", remark, re.I):
            lines.append("Сверить номер листа в штампе и страницу PDF отдельно.")
        if len(item.get("target_volumes") or ()) > 1:
            lines.append("Проверить место правки в каждом из указанных в замечании томов.")
        conflicts = [h for h in answer_topic.findings(item) if h["field"] == "missing_data"]
        if conflicts or _promise(request_text(item.get("missing_data"))):
            lines.append("Сверить запрос данных с темой замечания.")
            if any(h["kind"] == "noise" for h in conflicts):
                if re.search(r"\b(?:техник|машин|механизм|оборудовани)\w*", remark, re.I):
                    lines.append(
                        "Сверить подписи таблиц, состав и режимы совместной работы техники по исходному расчёту."
                    )
                else:
                    lines.append("Проверить расчёт шума и относящиеся к нему исходные данные.")
        elif pending.missing_text(item):
            lines.extend(["Запрос из карточки для сверки", request_text(item["missing_data"])])
        else:
            # При пустом поле запроса берём сам вопрос эксперта. В
            # сгенерированном черновике могут быть неподтверждённые адреса.
            if len(remark) <= 900 and not _promise(remark):
                lines.extend(["Проверить требование из замечания", remark])
            else:
                lines.append("Сверить каждое требование в графе замечания с документами.")
        lines.append("Указать фактический результат и его основание. Исходный черновик доступен в карточке.")
        return "\n".join(lines)
    except (ValueError, KeyError, TypeError, AttributeError):
        # Для неполных старых данных безопаснее оставить существующую графу.
        return ""
