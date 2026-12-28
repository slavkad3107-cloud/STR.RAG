"""Сверка записей вида M = F * Н. Не вычисляет формулу и не подтверждает её верность."""
from __future__ import annotations

from collections import Counter
import re

# Буква с индексом либо обозначение уровня звука в расчётной точке.
_HEAD = re.compile(r"(?<!\w)(L\s*зд\.\s*\(РТ\d+\)\s*экв|[а-яА-ЯёЁa-zA-Z]\w{0,7})\s*=")
_ITEM = re.compile(r"\s*(?:(?P<number>\d+(?:[.,]\d+)?)|(?P<name>[а-яА-ЯёЁa-zA-Z]\w{0,7})(?!\w)"
                   r"|(?P<sign>[+\-*/^()[\]]))")
_UNIT = re.compile(r"\s*(?:,\s*)?((?:мг|кг|т|г|м[³²32]|л|дБА?)\b(?:\s*[/\*]\s*\w+)*)")
_IN_PARENS = re.compile(r"\s*\(" + _UNIT.pattern + r"\s*\)")
_MINUS = str.maketrans("œ−–—‐‑×·⋅∙÷", "------****/")
_SUPER = str.maketrans("⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹", "-+0123456789")
_POW = re.compile(r"(?<=10)[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+")
# Утерянный при извлечении из PDF верхний индекс после множителя 10.
# Отдельные «10 - 6» не отождествляем со степенью.
_SCALE = re.compile(r"(\*\s*10)-(?=\d)")
_LIMIT = re.compile(r"\b(взвешенные\s+вещества|нефтепродукты)\s+в\s+"
                    r"(смываемой\s+с\s+автомобиля|очищенной)\s+воде\s*[œ–—−-]?\s*"
                    r"не\s+более\s+(\d+(?:[.,]\d+)?)\s*мг\s*/\s*л\b", re.I)
_PRODUCT = re.compile(r"(?<=\b[A-ZА-Я])[xх](?=[A-ZА-Я])")
_ANSWER = re.compile(r"\s*=\s*([+-]?\d+(?:[.,]\d+)?)")
_FLOW = re.compile(r"\bQ\s*[œ–—−-]\s*производительность\s+установки\b", re.I)
_PERIOD = re.compile(r"\bм[³3]\s*/\s*(сут|час|ч)\b", re.I)
_RATED = re.compile(r"(?<![\d.,])([-−]?\d+(?:[.,]\d+)?)\s*\(?\s*м[³3]\s*/\s*(сут|час|ч)\b", re.I)


def _periods(text):
    return {"ч" if unit.lower() == "час" else unit.lower() for unit in _PERIOD.findall(text)}


def _rates(text):
    return Counter((n.replace(",", "."), "ч" if t.lower() == "час" else t.lower())
                   for n, t in _RATED.findall(text))


def _records(value):
    text = value.translate(_MINUS)
    text = _POW.sub(lambda m: "^" + m[0].translate(_SUPER), text)
    text = _PRODUCT.sub("*", text)
    text = _SCALE.sub(r"\1^-", text)
    for head in _HEAD.finditer(text):
        result = "".join(head[1].split())
        tokens = []
        variables = operations = 0
        pos = head.end()
        operand = False
        while item := _ITEM.match(text, pos):
            part = item[item.lastgroup]
            if operand and part == "(" and _IN_PARENS.match(text, pos):
                break
            if operand and part in ("х", "x", "Х", "X"):
                part = "*"
            elif operand and part == "(" and item.start("sign") != pos and re.match(
                    r"^\(\d{1,3}[а-я]?\)", text[item.start("sign"):item.end()+6]):
                break  # Порядковый номер формулы, например (1а).
            elif item["name"] and part != "lg":
                if operand and not (part == "экв" and tokens[-1] == "L"):
                    break
                variables += 1
            elif item["number"] and operand:
                break
            if part in ("+", "-", "/", "*", "^"):
                operations += 1
            operand = part in (")", "]") or bool(item["number"]) or bool(
                item["name"] and part not in ("lg", "*"))
            tokens.append(part.replace(",", "."))
            pos = item.end()
        if not (variables and operations and len(tokens) >= 3):
            continue
        if answer := _ANSWER.match(text, pos):
            tokens.extend(("=", answer[1].replace(",", ".")))
            pos = answer.end()
        if unit := _UNIT.match(text, pos) or _IN_PARENS.match(text, pos):
            dimension = "".join(unit[1].split()).replace("³", "3").replace("²", "2")
        else:
            dimension = ""
        yield result, tuple(tokens), dimension


def _limits(text):
    return Counter((" ".join(m[1].lower().split()), " ".join(m[2].lower().split()),
                    m[3].replace(",", ".")) for m in _LIMIT.finditer(text))


def _explain(name, tokens, unit, new):
    pair = ("Свх", "-", "Свых")

    def count(items):
        return sum(items[i:i+3] == pair for i in range(len(items) - 2))

    candidates = [(values, dim) for result, values, dim in new if result == name]
    if len(candidates) == 1:
        values, dim = candidates[0]
        if tokens == values and not unit and dim:
            return (f"проверить единицу «{dim}» в формуле {name}. "
                    "В выбранной исходной записи нет единицы результата")
        if count(tokens) == 2 and count(values) == 1:
            return (f"сохранить формулу {name}. В исходной записи две разности «Свх − Свых», "
                    "в правке осталась одна. Сверьте оба слагаемых с томом до внесения")
    expression = "".join(tokens).replace("*", " × ").replace("+", " + ")
    if len(expression) > 90:
        expression = expression[:87] + "…"
    label = f"{name} = {expression}" + (f", {unit}" if unit else "")
    return (f"сохранить формулу «{label}». Сверьте каждое слагаемое, множители, "
            "знаки и единицы с исходным томом. Подстановка чисел не заменяет формулу")


def loss(before, after):
    """Сравниваем выражения до пояснений. Повтор обозначения в описании не заменяет слагаемое."""
    if not before or before == after:
        return ""
    after = after or ""
    if "мг" in before.lower() and (limits := _limits(before)) and limits != _limits(after):
        return "сверить концентрации в мг/л по каждому веществу до и после очистки. Сохраните исходные ограничения"
    if _FLOW.search(before):
        previous = _periods(before)
        if (len(previous) == 1 and previous != _periods(after)) or _rates(before) - _rates(after):
            return "сверить единицы производительности установки Q. Уточните период работы и перевод м³/час в м³/сут"
    if "=" not in before:
        return ""
    old = Counter(_records(before))
    if not old:
        return ""
    new = Counter(_records(after))
    for name, tokens, unit in old - new:
        return _explain(name, tokens, unit, new)
    results = {record[0] for record in old}

    def counts(text):
        return Counter("".join(m[1].split()) for m in _HEAD.finditer(text))

    if any(record[0] in results for record in new - old) or results.intersection(counts(after) - counts(before)):
        return "сверить повторную запись формулы для той же величины и оставить согласованный вариант"
    return ""
