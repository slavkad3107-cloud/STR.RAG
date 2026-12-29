"""Представление запросов из карточек разных версий без изменения исходных данных."""
import re


_FAILURE = re.compile(r"(?:⚠\ufe0f?\s*|(?<!\w))автоматический\s+ответ\s+не\s+сформирован\b", re.I)
_END = "(такие ответы переспрашиваются)."


def has_failure_note(text) -> bool:
    """Заголовок старой служебной памятки, включая обрезанные экземпляры."""
    return bool(_FAILURE.search(str(text or "")))


def _outside_notes(text: str) -> list[str]:
    """Может быть склеено несколько памяток. Не возвращать их в добавлениях."""
    first, *notes = _FAILURE.split(text)
    extra = [first.strip()]
    for note in notes:
        start = note.lower().rfind(_END)
        if start >= 0:
            extra.append(note[start + len(_END):].strip())
    return [s for s in extra if s]


def empty_reply(text) -> bool:
    """Без содержательного текста или ровно пустая метка. Не обрезаем пояснения."""
    text = str(text or "")
    if not text.strip():
        return True
    if len(text) > 80 and re.search(r"[^\W_]", text):
        return False
    clean = re.sub(r"[\u200b\u200c\u200d\ufeff\u00ad]", "", text).casefold()
    clean = re.sub(r"<\s*/?\s*(?:br|p|div|span)\s*/?\s*>|&nbsp;", " ", clean)
    words = " ".join(re.findall(r"[^\W_]+", clean))
    return words in ("", "пусто", "ответ не сформирован", "нет данных", "ответ отсутствует")


def answer_value(a: dict) -> str:
    """Выгрузка и расчёты используют только действующий текст специалиста или ИИ."""
    text = str(a.get("user_answer") or "").strip() or str(a.get("answer") or "").strip()
    return "" if has_failure_note(text) or empty_reply(text) else text


def unanswered(a: dict) -> bool:
    """Старые карточки могли потерять needs_ai. Не путать ручной старт со сбоем."""
    return (not a.get("manual_start") and not answer_value(a)
            and bool(a.get("needs_ai") or a.get("error") or "answer" in a))


def failure_reason(error) -> str:
    """Ответы SDK могут содержать адрес, ключ, часть запроса или чужие числа."""
    text = str(error or "")
    code = re.search(r"(?<![\w.])(401|402|403|404|408|413|429|500|502|503|504)(?![\w.])", text)
    if code:
        hint = {"401": "Проверьте доступ к сервису", "403": "Проверьте доступ к модели",
                "402": "Проверьте условия доступа к модели", "404": "Проверьте название модели",
                "413": "Сократите запрос", "429": "Сервис ограничил запросы"}
        return f"{hint.get(code[1], 'Сервис временно недоступен')} (код {code[1]})."
    if re.search(r"timeout|timed out|тайм.?аут", text, re.I):
        return "Истекло время ожидания модели."
    return "Не удалось получить ответ от модели." if text else "Модель не вернула текст ответа."


def request_text(value) -> str:
    """Сохраняем адреса и подписи в нестандартных словарях старых ответов."""
    if isinstance(value, dict):
        return "\n".join(f"{key} — {request_text(text)}" for key, text in value.items())
    if isinstance(value, (tuple, list)):
        return "\n".join(filter(None, map(request_text, value)))
    return "" if value is None else str(value).strip()


def attachment_list(value) -> list[str]:
    """Отличаем готовый список документов от старой строки с разделителями."""
    if isinstance(value, str):
        return [s.strip() for s in re.split(r"[;\r\n]", value) if s.strip()]
    if isinstance(value, dict):
        value = [{k: v} for k, v in value.items()]
    if not isinstance(value, (list, tuple)):
        value = [value]
    return list(filter(None, map(request_text, value)))


def request_view(a: dict) -> dict:
    """Старые результаты ИИ. Меняем только представление, соседние записи на диске не трогаем."""
    out = a
    files = a.get("attachments")
    if files is not None and not (isinstance(files, list) and all(isinstance(s, str) for s in files)):
        out = dict(out, attachments=attachment_list(files))
    if a.get("missing_data") is not None and not isinstance(a["missing_data"], str):
        out = dict(out, missing_data=request_text(a["missing_data"]))
    additions = []
    for key in ("answer", "user_answer"):
        if has_failure_note(a.get(key)):
            # Не изменяем историю, не отдаём в форму текст технического сообщения.
            if out is a:
                out = dict(a)
            out[key] = ""
            if key == "user_answer" or not str(a.get("user_answer") or "").strip() or has_failure_note(a.get("user_answer")):
                out.update(answer="", needs_ai=True)
                additions.extend(_outside_notes(str(a[key])))
    if additions:
        out["recovery_note"] = "\n".join(dict.fromkeys(additions))
    return out
