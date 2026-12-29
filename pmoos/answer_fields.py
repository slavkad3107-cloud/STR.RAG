"""Представление запросов из карточек разных версий без изменения исходных данных."""
import re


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
    return out
