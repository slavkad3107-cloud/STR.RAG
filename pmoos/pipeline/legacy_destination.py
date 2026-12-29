"""Адресат старых ответов без target_volumes. Не изменяет сохранённые решения."""
from __future__ import annotations

import re

from .volnum import file_volume_token, standalone_numbers, volume_numbers


def _saved(a):
    value = str(a.get("oos_volume") or "").strip()
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3})+", value):
        return value
    return next(iter(volume_numbers(value)), "") or file_volume_token(value)


def adjacent_only(a):
    """Старое поле «Где править» может повторять ссылку эксперта на ПОС или ТКР."""
    if a.get("target_volumes") or not re.search(
            r"(?i)(?<![а-яa-z])(?:п?моос|оос)(?![а-яa-z])", str(a.get("oos_volume") or "")):
        return False
    saved = _saved(a)
    if "." not in saved:
        return False
    prefix = saved.split(".", 1)[0] + "."
    location = standalone_numbers(str(a.get("edit_location") or ""), location=True)
    direct = standalone_numbers(str(a.get("remark") or ""))
    return bool(any("." in v for v in location)
                and not any(v.startswith(prefix) for v in [*direct, *location]))


def inferred(a):
    """Указанный в замечании том того же раздела важнее файла первой поисковой находки."""
    if a.get("target_volumes") or adjacent_only(a):
        return []
    saved = _saved(a)
    direct = standalone_numbers(str(a.get("remark") or ""))
    location = standalone_numbers(str(a.get("edit_location") or ""), location=True)
    if direct and location:
        # Имя найденного документа может относиться к другому разделу.
        # Если замечание и поле правки говорят об одном разделе, используем его.
        sections = {t.partition(".")[0] for t in location if "." in t}
        matches = [t for t in direct if "." in t and t.partition(".")[0] in sections]
        if matches and not any(t.partition(".")[0] == saved.partition(".")[0] for t in direct):
            return matches
    if "." not in saved:
        families = {t.partition(".")[0] for t in direct if "." in t}
        return [t for t in direct if "." in t] if len(families) == 1 else []
    prefix = saved.split(".", 1)[0] + "."
    return [t for t in direct if t.startswith(prefix)]


def legacy(a):
    """Если в замечании адреса нет, используем явный адрес правки того же раздела."""
    if a.get("target_volumes") or adjacent_only(a):
        return []
    primary = inferred(a)
    if primary:
        return primary
    saved = _saved(a)
    locations = standalone_numbers(str(a.get("edit_location") or ""), location=True)
    if "." in saved:
        same = [t for t in locations if t.startswith(saved.split(".", 1)[0] + ".")]
        if same:
            return same
        if not locations and a.get("remark"):
            return [saved]
    elif locations and a.get("remark") and standalone_numbers(str(a.get("edit_location") or "")):
        return locations
    return []


def effective(a):
    if a.get("volume_problem") and not a.get("destination_choice"):
        return list(a.get("target_volumes") or [])
    return [str(t).strip() for t in a.get("target_volumes") or [] if str(t).strip()] or legacy(a)


def label(a):
    from .volume_assignment import mismatch
    if mismatch(a):
        return "Требуется сверка томов"
    if adjacent_only(a):
        return "Уточнить том ООС"
    volumes = effective(a)
    if len(volumes) > 1:
        return "тома " + ", ".join(volumes)
    if volumes and _saved(a) != volumes[0]:
        return "том " + volumes[0]
    return str(a.get("oos_volume") or "")


def conflict(a):
    """Не выдавать старую правку со спорным адресом, даже если нашлась подходящая фраза."""
    from .volume_assignment import mismatch
    if issue := mismatch(a):
        return issue
    if a.get("_legacy_route_problem"):
        return str(a["_legacy_route_problem"])
    if adjacent_only(a) and not a.get("no_change"):
        return ("выбрать том ООС для правки. Прежний адрес ведёт в смежный раздел. "
                "Откройте «Ответы» → «Выбрать тома» и сверьте пусковой комплекс")
    if a.get("destination_choice") and not a.get("no_change"):
        from .destination_review import problem
        return problem(a)
    volumes = inferred(a)
    if a.get("target_volumes") or a.get("no_change") or not (
            a.get("edit_shall") or a.get("correction") or a.get("volume_edits")):
        return ""
    if not volumes:
        if re.search(r"\b(?:том\s*№?\s*\d+(?:\.\d+)*\s*[,—-]?\s*не\s+"
                     r"(?:править|исправлять|трогать|изменять|менять|корректировать)|"
                     r"не\s+(?:править|менять|изменять|трогать)\s+том)\b", str(a.get("remark") or ""), re.I):
            return "проверить запрет на изменение тома в замечании и уточнить, требуется ли правка"
        return ""
    named = set(standalone_numbers(str(a.get("edit_location") or ""), location=True))
    for token, edit in (a.get("volume_edits") or {}).items():
        if isinstance(edit, dict) and edit.get("edit_shall"):
            named.add(str(token))
            named.update(standalone_numbers(str(edit.get("edit_location") or ""), location=True))
    prefix = volumes[0].split(".", 1)[0] + "."
    same = {t for t in named if t.startswith(prefix)}
    if same == set(volumes):
        return ""
    different_section = re.search(r"(?i)\bтом\s+(?:иэи|iei|пос|pos|ткр|tkr)\b", a.get("edit_location") or "")
    if not same and not named and not different_section and len(volumes) == 1 and _saved(a) in ("", volumes[0]):
        return ""
    return ("сверить адрес в поле «Где править». По замечанию нужен "
            + ("том " if len(volumes) == 1 else "набор томов ") + ", ".join(volumes)
            + ". Проверьте раздел, пункт и таблицу по подлиннику и укажите том в адресе правки")


def display_location(a, location):
    if conflict(a):
        return ("Проверить адрес по замечанию — " + label(a)
                + (". Прежняя запись — " + location if location else ""))
    return location
