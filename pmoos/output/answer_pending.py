"""Признаки незавершённого ответа. Не подменяют проверку фактов специалистом."""
from __future__ import annotations

import re
import unicodedata

from ..answer_fields import request_text

_EMPTY = re.compile(r"(?:нет|не требуется|не требуются|не выявлено|отсутствуют|отсутствует|[-–—])\.?")
_CALC = re.compile(r"^(?:для (?:подготовки )?ответа )?(?:требуется|необходим[оа]?|нужен|нужно)\s*[:—-]?\s*"
                   r"(?:(?:выполнить|провести) )?(?:пересчет|(?:пере)?расчет)\b")
_NO_DATA = re.compile(
    r"\b(?:не хватает|недостаточно) (?:[а-я]+ ){0,2}данн\w*"
    r"|\b(?:исходны[ех] (?:данны[ех]|сведени[яй])|данны[ех] для (?:ответа|расчета|пересчета)) "
    r"(?:пока |еще )?(?:отсутствуют|нет|не (?:представлены|получены|предоставлены))\b"
    r"|\b(?:нет|отсутствуют) (?:необходимых |необходимые )?исходны[ех] (?:данны[ех]|сведени[яй])\b"
    r"|\b(?:для (?:подготовки |уточнения )?(?:ответа|расчета|пересчета|корректировки|внесения изменений)"
    r"|чтобы (?:ответить|выполнить расчет)) (?:еще )?(?:требуется|требуются|нужн[аоы]?|необходимо|необходим[аы]?)\b"
    r"|(?<!\bне )\b(?:просим|необходимо|нужно|требуется) (?:пред(?:о)?ставить|прислать|запросить|получить) "
    r"(?:исходн|недостающ|дополнительн|расчет|ведомост|материал|сведени|данн|схем|уточнени|график|справк|письм|протокол)"
    r"|^(?:требуется|требуются|нужн[аоы]?|необходим[аы]?)\s*[:—-]?\s*"
    r"(?:расчетн\w* )?(?:исходн|недостающ|дополнительн\w* данн|ведомост|сведени|данн|схем|"
    r"уточнени|график|справк|письм|протокол)")
_ACK = re.compile(
    r"(?:(?:замечани[ея]|предложени[ея]|требовани[ея]|информация|указани[ея]|ответ|вопрос|корректировки) )?"
    r"(?:принят[оаы]?|учтен[оаы]?|устранен[оаы]?|исправлен[оаы]?|согласны|понятно)"
    r"(?: к (?:сведению|исполнению|рассмотрению|работе)| в полном объеме| полностью)?[.!, ]*")
# Будущее время проектных мероприятий («будет выполнено ограждение»)
# само по себе не означает обещания представить результат проверки.
_OBJECT = re.compile(
    r"\b(?:ответ|вопрос|замечан|отчет|пояснени|информаци|сведени|расчет|пересчет|результат|обосновани|"
    r"уточнен|корректировк|изменени|правк|исправлен|материал|документ|проектн\w* решени|раздел|подраздел|"
    r"пункт|таблиц|иллюстрац|приложени|чертеж|перечень|нумераци|ведомост|значени|цифр|данн|ответн\w* письм)")
_PROMISE = re.compile(
    r"\b(?:будет|будут) (?:[а-я-]+ ){0,3}?"
    r"(?:уточнен|дополнен|представлен|предоставлен|приведен|пересчитан|исправлен|изменен|обновлен|"
    r"откорректирован|скорректирован|актуализирован|отражен|доработан|переработан|направлен|устранен|"
    r"внесен|включен|добавлен|выполнен|учтен|заменен|подготовлен|пересмотрен|рассчитан|произведен)[аоы]?\b"
    r"|\b(?:уточнен|дополнен|представлен|исправлен|внесен|пересчитан|скорректирован)[аоы]? (?:будет|будут)\b"
    r"|\b(?:внесем|уточним|исправим|устраним|представим|предоставим|дополним|пересчитаем|добавим|"
    r"сообщим|направим|пришлем|предоставлю|сообщу|пришлю|направлю|"
    r"скорректируем|откорректируем|доработаем|отразим|внесу|уточню|исправлю|представлю|пересчитаю)\b"
    r"|\b(?:планиру(?:ем|ется|ю)|обязу(?:емся|юсь)|намерены|предстоит) (?:[а-я-]+ ){0,3}?"
    r"(?:уточнить|исправить|внести|представить|подготовить|пересчитать|устранить|доработать|"
    r"дополнить|добавить|изменить|скорректировать)\b")
_ALWAYS = re.compile(r"уточн|дополн|пересчит|скорректир|доработ|исправ|переработ|^внесем|^внесу")
_REPORTING = re.compile(r"\b(?:ежегодно|ежемесячно|ежеквартально|периодически|по окончании строительства)\b")
_DELAY = re.compile(r"\b(?:позже|позднее|дополнительно|после получения|после поступления|в дальнейшем|отдельным письмом)\b")
_IN_PROGRESS = re.compile(
    r"\b(?:подлеж(?:ит|ат) (?:уточнению|корректировке|пересчету|доработке|исправлению)"
    r"|(?:уточня|корректиру|дорабатыва|пересчитыва)(?:ется|ются)"
    r"|(?:расчет|пересчет|ответ|вопрос|уточнение|документы|исправление|корректировка) "
    r"(?:в работе|в процессе|на согласовании|готовится|готовятся))\b")
_SUBJECT = re.compile(r"\b(?:состав|перечень|количество|численность|сроки|параметры|виды|объемы|площадь|стоимость)\b")
_CLAUSE = re.compile(r"(?<!\d)[.!?;]+|[.!?;]+(?!\d)")
_DOC = re.compile(r"\b(?:график|ведомость|схема|расчет|письмо|справка|перечень|отчет|заключение|протокол)\b")
_GIVEN = re.compile(r"^(?:(?:утвержденн|подписанн|согласованн|необходим|указанн)\w+ )?"
                    r"(?P<doc>[а-я]+) (?:уже )?(?:приведен|представлен|приложен|получен|включен)[ао]?\b")


def _clean(value) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).translate(
        {0xAD: None, 0x200B: None, 0xFEFF: None})
    return " ".join(text.split())


def _fold(text: str) -> str:
    return text.casefold().replace("ё", "е")


def missing_text(answer: dict) -> str:
    text = _clean(request_text(answer.get("missing_data")))
    return "" if _EMPTY.fullmatch(_fold(text)) else text


def _text(answer: dict) -> str:
    from .common import final_answer_text
    return _clean(final_answer_text(answer))


def _draft_text(answer: dict, *, original=False) -> str:
    from .common import final_answer_text
    text = final_answer_text(answer) if original else _text(answer)
    folded = _fold(text)
    # Оценка самой правки ведётся отдельно. Не рассматриваем служебную
    # инструкцию по её завершению как текст, написанный специалистом.
    if folded.startswith("правка не завершена") and "черновик ответа:" in folded:
        text = re.split("черновик ответа:", text, flags=re.I)[-1]
    return text


def _parts(answer: dict) -> list[str]:
    return [s.strip() for s in _CLAUSE.split(_fold(_draft_text(answer))) if s.strip()]


def _answered_requirement(part: str, following: str) -> bool:
    # «Для расчёта требуется график. Утверждённый график приведён …»
    # Учитываем только тот же предмет непосредственно в следующем предложении.
    if not re.match(r"^для (?:расчета|ответа|пересчета) (?:требуется|необходим[ао]?|нужен|нужна) ", part):
        return False
    items = _DOC.findall(part.split(" ", 3)[-1])
    match = _GIVEN.match(following)
    if not match or items != [match["doc"]] or re.search(r"\bи\b|[,/]", part):
        return False
    # Само слово «получено» бывает и в «получено не было». Если в запросе
    # есть отдельные реквизиты или уточнение предмета, их сверяет человек.
    subject = part.split(" ", 3)[-1]
    if subject not in (match["doc"], "график работ"):
        return False
    tail = following[match.end():].strip()
    if re.search(r"\b(?:не|нет|только|частич\w*|непол\w*|ошибоч\w*|кроме|но|без)\b", tail):
        return False
    return not tail or tail.startswith(("в ", "на ", "к ", "полностью"))


def requested_text(answer: dict) -> str:
    """Запрос из окончательного ответа. Сохраняем продолжение с номерами, сокращениями и единицами."""
    # NFKC меняет «№» на «No», поэтому для подсветки неподтверждённых
    # реквизитов возвращаем исходный фрагмент, без нормализации текста.
    text = _draft_text(answer, original=True)
    starts = [0] + [m.end() for m in _CLAUSE.finditer(text)] + [len(text)]
    clauses = [(p, _fold(_clean(text[p:q]).rstrip(".!?;"))) for p, q in zip(starts, starts[1:])]
    clauses = [(p, part) for p, part in clauses if part]
    for i, (p, part) in enumerate(clauses):
        calc = _CALC.match(part)
        if _NO_DATA.search(part, calc.end() if calc else 0):
            if i+1 < len(clauses) and _answered_requirement(part, clauses[i+1][1]):
                continue
            return text[p:].strip()
    return ""


def data_reason(answer: dict) -> str:
    missing = missing_text(answer)
    if missing:
        # Сохранённое поле остаётся открытым. При сомнении в предмете
        # расчёта не превращаем спорный запрос в прямое поручение.
        if "выброс" in _fold(missing):
            from .answer_topic import findings
            for hit in findings(answer):
                if hit["kind"] == "noise" and hit["field"] == "missing_data" and hit["action"]:
                    basis = ("расчётом шума" if hit["required"] else
                             "подписями таблиц о совместной работе техники")
                    return (f"сверить поле «Не хватает данных» с {basis}. "
                            "Уточните, какие исходные данные нужны для расчёта")
        label = missing if len(missing) <= 160 else missing[:157].rsplit(" ", 1)[0] + "…"
        return "получить недостающие данные: " + label
    if requested_text(answer):
        return "получить недостающие данные и дополнить ответ результатом проверки"
    return ""


_PRELIMINARY = re.compile(
    r"(?:^|[.!?;]\s+)предварительная сверка шума при (?:совместной|одновременной) работе техники"
    r"(?=\s*(?:\(табл[^()]{1,300}\)\s*)?(?:$|[.:;]))")
_OPEN_CHECK = re.compile(
    r"\bнужно сверить значения по строкам,\s*состав и продолжительность совместной работы машин\b"
    r"|\bсоответствие значений машинам нужно проверить по индивидуальным расчетам\b"
    r"|\bтребуется проверить нумерацию таблиц\b")


def _noise_draft(text: str) -> bool:
    # Смотрим действующий ответ. Цитата прежней формулировки и само
    # наличие расчёта не мешают записать окончательный результат проверки.
    plain = re.sub(r'«[^»]*»|„[^“]*“|“[^”]*”|"[^"]*"', " ", _fold(text))
    if not plain.strip(" .!?"):
        plain = _fold(text).strip('«»„“”" .!?')
    return bool(_PRELIMINARY.search(plain) or (_OPEN_CHECK.search(plain) and
                ("энергетическая сумма по пронумерованным строкам" in plain or
                 "исходным расчетом шума" in plain)))


def response_reason(answer: dict) -> str:
    """Возвращает задачу для автора ответа, без изменения текста и статуса."""
    from ..answer_fields import unanswered
    from ..pipeline.volume_assignment import mismatch
    if issue := mismatch(answer):
        return issue
    from .answer_topic import noise_conflicts
    if conflicts := noise_conflicts(answer):
        labels = ", ".join("«" + h["label"] + "»" for h in conflicts)
        return f"сверить с ответом по шуму поля {labels}. В них остался расчёт по другой теме"
    reason = data_reason(answer)
    if reason:
        return reason
    if _noise_draft(_draft_text(answer)):
        return ("завершить сверку шума. Замените предварительное пояснение результатом "
                "проверки техники и таблиц со ссылкой на основание")
    if unanswered(answer):
        if answer.get("sources") or answer.get("retrieved_sources"):
            return "сверить найденные фрагменты с оригиналом и подготовить ответ"
        return "проверить документы и поиск по проекту, затем подготовить ответ"
    parts = _parts(answer)
    if any(_CALC.search(p) for p in parts):
        return "выполнить расчёт и указать его результат со ссылкой на исходные данные"
    if parts and all(_ACK.fullmatch(p) for p in parts):
        return "указать, что проверено по замечанию, и привести результат вместо общей отметки"
    for part in parts:
        ongoing = _IN_PROGRESS.search(part)
        if ongoing and (_OBJECT.search(part) or _SUBJECT.search(part) or ongoing[0] == part):
            return "завершить проверку и привести результат вместо «" + ongoing[0] + "»"
        for m in _PROMISE.finditer(part):
            if _REPORTING.search(part) and not _DELAY.search(part):
                continue
            if (_ALWAYS.search(m[0]) or _OBJECT.search(part) or _DELAY.search(part)
                    or part.strip() == m[0]):
                return f"вместо обещания «{m[0]}» указать фактический результат и его основание"
    return ""


def pending_reason(answer: dict, *, working=False) -> str:
    """Проверяем и окончательный текст решения, и возможность выполнить обещанное изменение."""
    from .answer_changes import issues
    from .normative_links import field_gaps
    return response_reason(answer) or field_gaps(answer) or next(iter(issues(answer, working=working)), "")
