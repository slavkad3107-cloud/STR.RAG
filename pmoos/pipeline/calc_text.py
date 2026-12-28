"""Подписи для задания из старых ответов. Только представление, без записи в проект."""
from __future__ import annotations

import ast
import io
import json
import re
import tokenize

_LABELS = {
    "task": "Что пересчитать", "methodology": "Методика",
    "input_data": "Исходные данные", "source_data": "Данные и источники",
    "output_data": "Что получить после расчёта", "result_format": "Как представить результат",
    "required": "Что указать", "note": "Примечание", "notes": "Примечания",
    "source": "Источник", "temperature": "Температура", "density": "Плотность",
    "velocity": "Скорость", "coordinates": "Координаты", "height_source": "Высота источника",
    "traffic_intensity": "Интенсивность движения", "road_width": "Ширина дороги",
    "vehicle_types": "Состав потока", "emission_factors": "Показатели выбросов",
    "description": "Описание", "value": "Значение", "reference": "Ссылка",
    "address": "Адрес", "unit": "Единица измерения", "details": "Подробности",
    "отходы_по_классам": "Отходы по классам", "ставки_платы": "Ставки платы",
    "коэффициенты": "Коэффициенты", "продолжительность_периода": "Продолжительность периода",
    "данные": "Данные", "адрес": "Адрес",
}
HEADINGS = frozenset(_LABELS.values())
_BAD_CHAR = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_BROKEN_PATH = re.compile(r"(?<!\w)[a-zA-Z]:[\n\r\t]")
_ESCAPED = re.compile(r"""\\(?:[\\'"nrt]|x[0-9a-f]{2}|u[0-9a-f]{4}|U[0-9a-f]{8})""")


def _unique(items):
    result = {}
    for key, value in items:
        if not key.strip() or key in result:
            raise ValueError("Неоднозначное поле")
        result[key] = value
    return result


def _invalid(token):
    raise ValueError(token)


def _decode(text):
    # Не превращать 0.0000, -0 или 1.9e-07 в другое число при печати.
    return json.loads(text, object_pairs_hook=_unique, parse_int=str, parse_float=str,
                      parse_constant=_invalid)


def _legacy(text):
    """Старый str(dict). Читаем только отдельные строковые литералы, а не выражение."""
    parts = []
    literals = {"None": "null", "True": "true", "False": "false"}
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        s = t.string
        if t.type in (tokenize.NL, tokenize.NEWLINE, tokenize.ENDMARKER):
            continue
        if t.type == tokenize.STRING and s[0] in "'\"" and not s.startswith(s[0]*3):
            if "\\" in _ESCAPED.sub("", s):
                raise ValueError("Неоднозначная запись пути или переноса")
            value = ast.literal_eval(s)
            if "\\" in s and repr(value) != s:
                raise ValueError("Запись не совпадает с форматом старой версии")
            parts.append(json.dumps(value, ensure_ascii=False))
        elif t.type == tokenize.NUMBER and parts and parts[-1] == "-":
            parts[-1] += s
        elif t.type == tokenize.NUMBER or s in ("[", "]", "{", "}", ":", ",", "-"):
            parts.append(s)
        elif t.type == tokenize.NAME and s in literals:
            parts.append(literals[s])
        else:
            raise ValueError("Неизвестный формат")
    return _decode(" ".join(parts))


def _lines(obj, depth=0):
    if depth > 12:
        raise ValueError("Слишком много уровней")
    indent = "  " * depth
    entries = obj.items() if isinstance(obj, dict) else (("•", v) for v in obj)
    for key, value in entries:
        title = _LABELS.get(key, key)
        if isinstance(value, (dict, list)) and value:
            yield indent + title
            yield from _lines(value, depth + 1)
        else:
            if not isinstance(value, str) or not value:
                value = json.dumps(value, ensure_ascii=False)
            yield indent + title + (" " if title == "•" else " — ") + value


def display(value) -> str:
    """Свободный текст, обрезанные, неоднозначные и чужие структуры оставить целиком."""
    raw = "" if value is None else str(value)
    text = raw.strip()
    if len(text) > 65536 or not text.startswith("{") or not text.endswith("}"):
        return raw
    try:
        try:
            fields = _decode(text)
        except json.JSONDecodeError:
            fields = _legacy(text)
        if not isinstance(fields, dict) or "task" not in fields:
            return raw
        shown = "\n".join(_lines(fields))
        return raw if _BAD_CHAR.search(shown) or _BROKEN_PATH.search(shown) else shown
    except (ValueError, SyntaxError, tokenize.TokenError, RecursionError, OverflowError):
        return raw
