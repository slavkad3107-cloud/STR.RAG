"""Знаки, которые нельзя однозначно восстановить из извлечённого текста."""
from __future__ import annotations

import re

from ..answer_fields import answer_value

# Одиночное œ между словами, числами или у кириллицы встречается на месте
# разных чёрточек. Латинские слова (œuvre, cœur) оставляем без изменений.
# Знак частного шрифта без самого шрифта нельзя прочитать по его коду.
_LATIN = "A-Za-zÀ-ÖØ-öø-őŔ-ɏḀ-ỿ"
_SUSPECT = re.compile(
    r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
    rf"|(?<=[0-9])[œŒ]|[œŒ](?=[0-9])|(?<![{_LATIN}])[œŒ](?![{_LATIN}])"
)


def signs_only(before, after):
    """Текст ИИ сохранён, изменены лишь спорные символы и пробелы рядом.

    Замена тире двумя дефисами или невидимые символы из буфера обмена
    не подтверждают правильность чисел. Сам документ не нормализуем.
    """
    if not isinstance(before, str) or not isinstance(after, str) or not _SUSPECT.search(before):
        return False
    def compact(value):
        return re.sub(r"[\s\u200b-\u200f\u2060\ufeff\u00ad]", "", value).replace("--", "—")

    pieces = [compact(piece) for piece in _SUSPECT.split(before)]
    current = compact(after)
    if current and "".join(c for c in "".join(pieces) if c.isalnum()) == "".join(c for c in current if c.isalnum()):
        return True
    if not current or not current.startswith(pieces[0]):
        return False
    pos = len(pieces[0])
    gap = 0
    for part in pieces[1:]:
        gap += 1
        if not part:
            continue
        found = current.find(part, pos, pos + gap + len(part))
        if found < 0:
            return False
        pos, gap = found + len(part), 0
    return pos <= len(current) <= pos + gap


def _problem(field, volume, text):
    first = _SUSPECT.search(text)
    if not first:
        return None
    char = first[0]
    label = {"answer": "Ответ", "correction": "Описание правки",
             "edit_location": "Где править", "edit_shall": "Стало"}[field]
    code = f"U+{ord(char):04X}"
    sign = f"«{char}» ({code})" if char in "œŒ" else code
    place = f"«{label}»" + (f", том {volume}" if volume else "")
    return {"field": field, "volume": volume, "label": place,
            "reason": f"сверить знак {sign} с оригиналом и исправить текст в поле {place}"}


def _answer(a):
    # Поле с одним символом шрифта может уже считаться пустым ответом.
    return answer_value(a) or str(a.get("user_answer") or "").strip() or str(a.get("answer") or "")


def findings(a):
    """Только действующие поля. Одна подсказка на поле, даже для нескольких томов."""
    from ..pipeline.volumes import shall_parts
    results = []
    for field, value in (("answer", _answer(a)), ("correction", a.get("correction"))):
        if problem := _problem(field, "", str(value or "")):
            results.append(problem)
    if not a.get("no_change"):
        parts = shall_parts(a)
        own = a.get("volume_edits") or {}
        locations = {}
        for volume, _, _ in parts or [("", "", "")]:
            edit = own.get(volume) if volume else None
            place = str(edit.get("edit_location") or "").strip() if isinstance(edit, dict) else ""
            if place:
                locations[volume] = place
            else:
                locations[""] = str(a.get("edit_location") or "")
        for volume, place in locations.items():
            if problem := _problem("edit_location", volume, place):
                results.append(problem)
        for volume, text, _ in parts:
            if problem := _problem("edit_shall", volume, text):
                results.append(problem)
    return results


def replacement_reason(a, volume, shall):
    """При переносе старого решения проверяем и фактическую строку после подстановок."""
    problem = (_problem("edit_shall", volume, shall) or _problem("answer", "", _answer(a))
               or _problem("correction", "", str(a.get("correction") or ""))
               or _problem("edit_location", volume, str(a.get("edit_location") or "")))
    return problem["reason"] if problem else ""
