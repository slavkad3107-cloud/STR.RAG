"""Чтение абзацев конвертированного Word. Реконструкция не служит текстом для записи."""

from __future__ import annotations

import re

from .docx_writer import decode_garbled

READ_ONLY = (
    "Возможна ошибка кодировки Word. Это примерное чтение. "
    "Цифры и знаки могли пропасть. Сверьте оригинал и выберите читаемую редакцию для правки."
)
# Несколько знаков кодировки могут быть разделены пробелами между глифами.
# Одна буква и явно подписанная фонетическая запись в скобках допустимы.
_GLYPH = r"[\u023a-\u027aʋʌⱢ]"
_SYMBOL = re.compile(_GLYPH)
_GAP = r"[\s\u00ad\u200b]*"
_WORD = re.compile(_GLYPH + "(?:" + _GAP + _GLYPH + "){2}")
_PAIR = re.compile("(" + _GLYPH + ")" + _GAP + "(" + _GLYPH + ")")
_UNITS = {"см", "мм", "км", "мг", "мл", "кг", "дб", "кв", "га", "мв", "па", "гц", "вт"}
# Только рядом с цифрами — единицы м, с, ч, л, г, т, В, А, К и знаки № и /.
_NUMERIC = re.compile(r"(?:\d\s*[ɦɫɱɥɝɬȼȺɄ](?=$|[\W\d²³])|ʋ\s*\d|\d\s*ʌ\s*\d)")
_IPA = re.compile(
    r"\b(?:транскрипци[яиюе]|произношение|фонетическая запись)\s*[:—-]?\s*"
    r"(?:\[[^\]\s\d]{1,36}\]|/[^/\s\d]{1,36}/)",
    re.I,
)
_QUERY = re.compile(r"[а-яё]{5,}")


def preview(text: str) -> str | None:
    """Возвращает только подсказку. В журнале и проверках сохраняется исходная строка."""
    if "\ufffd" in text:
        # Заменяющий символ обозначает уже потерянный знак.
        return decode_garbled(text)
    if not _SYMBOL.search(text):
        return None
    raw = _IPA.sub(" ", text)
    if (
        _WORD.search(raw)
        or _NUMERIC.search(raw)
        or any(decode_garbled(m[1] + m[2]).lower() in _UNITS for m in _PAIR.finditer(raw))
    ):
        return decode_garbled(text)
    return None


class UnreadableText(ValueError):
    """Фрагмент доступен только для сверки с исходным документом."""


def editable(before: str, after: str = "", *, place: str = "") -> None:
    if preview(before) is not None or preview(after) is not None:
        raise UnreadableText((place + ". " if place else "") + READ_ONLY)


def damaged_change(item: dict) -> bool:
    """В журнале старой версии могли остаться ранее разрешённые совпадения."""
    return any(
        preview(part.get(k) or "") is not None
        for part in item.get("fragments") or [item]
        for k in ("before", "after")
    )


def search(blocks, body):
    query = " ".join(str(body.get("query", "")).casefold().split())
    start = body.get("start", 0)
    if type(start) is not int or not 0 <= start <= len(blocks) or len(query) > 500:
        raise ValueError("Проверьте запрос или начните поиск заново.")
    compact = query.replace(" ", "")
    if not _QUERY.fullmatch(compact):
        compact = ""
    hits = []
    following = 0
    damaged = 0

    def near(part, hints):
        display = []
        for _, line in part:
            if not line.strip():
                continue
            reading = preview(line)
            if reading is not None:
                hints.append("В соседних строках есть примерное чтение. Сверьте обозначения с оригиналом.")
            display.append(reading or line)
        return " · ".join(display)

    for i in range(start, len(blocks)):
        place, text = blocks[i]
        if not text.strip():
            continue
        reading = preview(text)
        if reading is not None:
            damaged += 1
        if query and query not in " ".join(text.casefold().split()):
            if reading is None:
                continue
            decoded = " ".join(reading.casefold().split())
            # При конвертации перенос в пределах абзаца превращается в пробел.
            # Цифры, единицы и пунктуацию не склеиваем.
            if query not in decoded and (not compact or compact not in decoded.replace(" ", "")):
                continue
        if len(hits) == 25:
            following = i
            break
        hints = []
        item = dict(
            index=i,
            place=place,
            text=text,
            prev=near(blocks[max(0, i - 6) : i], hints)[-330:],
            next=near(blocks[i + 1 : i + 7], hints)[:330],
        )
        if hints:
            item["context_note"] = hints[0]
        if reading is not None:
            item.update(preview=reading, read_only=READ_ONLY)
        hits.append(item)
    result = {"hits": hits, "next": following, "blocks": len(blocks)}
    if not hits and damaged:
        result["search_note"] = (
            "В файле есть фрагменты с нарушенной кодировкой. "
            "Попробуйте несколько слов без цифр и знаков. "
            "Для сверки откройте исходный документ."
        )
    return result
