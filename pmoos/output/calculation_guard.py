"""Сверка подстановок и формул. Отдельно от проверки арифметики и источников."""
from __future__ import annotations

from collections import Counter
import re

from . import formula_guard

# Дефис в словах и разделитель между графами не означают умножение.
_TIMES = r"[×*·⋅∙хХxX]"
_NUM = r"(?:[+−-]\s*)?\d+(?:[.,]\d+)?"
_CHAIN = re.compile(rf"(?<!\d)(?<!\d[.,])(?P<bracket>\(\s*)?{_NUM}"
                    rf"(?:\s*(?:{_TIMES}|[/÷])\s*{_NUM})+(?(bracket)\s*\))(?P<result>\s*=\s*{_NUM}(?!\d))?")
_REVERSE = re.compile(rf"(?<!\d)(?<!\d[.,])({_NUM})\s*=\s*({_NUM}(?:\s*{_TIMES}\s*{_NUM})+)")
_OP = re.compile(_TIMES)
_UNIT = re.compile(rf"(?<=\d)\s*(?:т\s*/\s*сут|сут|дн)\.?(?=\s*(?:{_TIMES}|\)?\s*=))", re.I)
_COUNT = re.compile(r"(?<!\w)(?<!\d[.,])(\d+|одна|одной|одну)\s+установ(?:к[аиуе]|кой|ок|ках|ками)\b", re.I)
_DAYS = re.compile(r"(?<!\w)(?<!\d[.,])(\d+)\s+(?:(?:рабочих|календарных)\s+)?"
                   r"(?:день|дня|дней|дн|сутки|суток|сут)\b", re.I)
_MASS = re.compile(r"\s*т(?:онн(?:а|ы|у)?)?\b", re.I)
_RATE = re.compile(r"\s*(т|кг|м[3³¹])\s*/\s*(\w+(?:\s*/\s*\w+)*)", re.I)
_RESULT_UNIT = re.compile(
    r"\s*((?:мкг|мг|кг|г|тонн(?:а|ы|у)?|т|мм|см|км|м(?:\^?[23]|[²³¹])?|га|л|руб\.?)"
    r"(?:\s*/\s*(?:\w+(?:\^[23])?))*)(?!\w)", re.I)


def _result_unit(text, end):
    match = _RESULT_UNIT.match(text, end)
    if not match:
        return ""
    unit = re.sub(r"\s+|\^|\.", "", match[1].casefold()).translate(str.maketrans("³¹²", "332"))
    return re.sub(r"^тонн[аыу]?(?=/|$)", "т", unit)
# В рабочих копиях из PDF верхняя тройка иногда извлекается как ¹.
# Не исправляем её. Защищаем сохранность приведённого рядом объёма.
_VOLUME = re.compile(r"\s*т(?:онн(?:а|ы|у)?)?\b\s*\(\s*\d+(?:[.,]\d+)?\s*[мm]\s*(?:³|¹|\^?3)\b", re.I)


def _clean(value):
    text = " ".join((value or "").replace("\u200b", "").replace("\xad", "").split())
    text = _UNIT.sub("", text.replace("≈", "="))
    if "=" in text:
        # Не переворачиваем середину длинной цепочки равенств.
        def direct(m):
            previous = text[:m.start()].rstrip()[-1:]
            following = text[m.end():].lstrip()[:1]
            if (_OP.fullmatch(previous) or previous in {"/", "÷"}
                    or _OP.fullmatch(following) or following in {"=", "/", "÷"}):
                return m[0]
            return m[2] + " = " + m[1]
        text = _REVERSE.sub(direct, text)
    return text


def _factor(value):
    whole, _, frac = value.replace(" ", "").replace("−", "-").replace(",", ".").partition(".")
    sign = "-" if whole.startswith("-") else ""
    return sign + (whole.lstrip("+-0") or "0") + "." + frac.rstrip("0")


def _expressions(text):
    # Цепочку без итога пропускаем целиком. Иначе поиск с каждого
    # следующего множителя замедляет открытие больших фрагментов.
    return (m for m in _CHAIN.finditer(text) if m["result"])


def _original(before, match):
    first = match[0]
    broken = re.search(r"\d[.,]\d+[ \t]*\r?\n[ \t]*\d+\b", before)
    if broken:
        start = max(0, before.rfind("\n", 0, broken.start()) + 1, broken.start()-55)
        printed = re.sub(r"\s*\r?\n\s*", " ↵ ", before[start:broken.end()])
        return f"В исходнике «{printed[:90]}». Проверьте перенос цифр по подлиннику."
    if first not in " ".join(before.split()):
        # При обращённом равенстве или единицах внутри формулы
        # нормализованный текст не является дословной цитатой.
        return "Сверьте запись и переносы цифр с подлинником."
    return "В исходнике «" + (first if len(first) <= 90 else first[:88] + "…") + "»."


def _terms(match):
    left = _OP.sub("*", match[0].partition("=")[0]).replace("÷", "/").strip(" ()")
    if match["bracket"]:
        # 3 × (2 × 4) = 24 нельзя считать подстановкой 2 × 4 = 8.
        prefix = match.string[:match.start()].rstrip()
        if prefix and (_OP.fullmatch(prefix[-1]) or prefix[-1] in "/÷−-"):
            return ("скобки", prefix, left)
    if "/" in left:
        # У числителя и знаменателя разная роль. Сохраняем и порядок операций.
        return tuple(v if v in ("*", "/") else _factor(v) for v in re.split(r"([*/])", left))
    return tuple(sorted(_factor(v) for v in left.split("*")))


def _quantity(m):
    sign = "-" if m.string[:m.start()].rstrip().endswith(("-", "−")) else ""
    return sign + ((m[1].lstrip("0") or "0") if m[1].isdigit() else "1")


def _conditions(old, new):
    # В условии до подстановки количество установок может не входить в произведение.
    for pattern in (_COUNT, _DAYS):
        values = Counter(_quantity(m) for m in pattern.finditer(new))
        if pattern is _COUNT and pattern.search(old) and sum(values.values()) > len(pattern.findall(old)):
            return "сверить условия расчёта. В правке появились дополнительные значения периода или числа установок"
        for m in pattern.finditer(old):
            value = _quantity(m)
            if not values[value]:
                return (f"сохранить условие расчёта «{m[0][:70]}». "
                        "Сверьте число установок и период с исходными данными")
            values[value] -= 1
    return ""


def excerpts(answer, volume=""):
    """Адресованные выдержки. Их подлинность сверяется отдельно перед выдачей."""
    from ..pipeline.volnum import volume_numbers
    result = []
    for row in answer.get("sources") or ():
        if not (isinstance(row, dict) and row.get("file") and row.get("loc")
                and isinstance(row.get("snippet"), str) and "=" in row["snippet"]):
            continue
        volumes = set(volume_numbers(str(row["file"]).replace("_", " ")))
        if not volumes or volumes == {volume}:
            result.append(row["snippet"])
    return tuple(result)


def _supported(old, remaining, proposed, sources, days):
    # Изменённую суточную норму разрешаем только при том же втором
    # множителе и при наличии всей новой подстановки в одной выдержке.
    if len(old) != 2 or not sources or len(days) != 1 or days[0] not in old:
        return False
    for expr in proposed:
        key = _terms(expr)
        if len(key) != 2 or not remaining[key] or days[0] not in key:
            continue
        result = _factor(expr[0].partition("=")[2])
        if any(_terms(m) == key and _factor(m[0].partition("=")[2]) == result
               for snippet in sources for m in _expressions(_clean(snippet))):
            remaining[key] -= 1
            return True
    return False


def loss(before, after, sources=()):
    return numeric_loss(before, after, sources) or formula_guard.loss(before, after)


def numeric_loss(before, after, sources=()):
    """Сохраняем исходные числа и повторы, допускаем исправление результата специалистом."""
    if not before or ("=" not in before and "≈" not in before) or before == after:
        return ""
    old = _clean(before)
    expressions = list(_expressions(old))
    if not expressions:
        return ""
    new = _clean(after)
    proposed = list(_expressions(new))
    remaining = Counter(_terms(m) for m in proposed)
    needed = Counter(_terms(m) for m in expressions)
    # Одинаковые выражения резервируем до разбора замен. Одна строка
    # новой редакции не может служить подтверждением двух исходных.
    missing, spare = needed - remaining, remaining - needed
    days = [_factor(m[1]) for m in _DAYS.finditer(old)]
    for m in expressions:
        key = _terms(m)
        if not missing[key]:
            continue
        missing[key] -= 1
        if not _supported(key, spare, proposed, sources, days):
            tip = (" Для новой суточной нормы укажите источник с расчётом за тот же период"
                   if days and len(key) == 2 else "")
            return (f"сохранить расчёт. {_original(before, m)} В правке нет подстановки "
                    "с теми же исходными числами и операциями. Верните ход расчёта и проверьте итог." + tip).rstrip(".")
    old_pos = new_pos = 0
    for a, b in zip(expressions, proposed):
        previous, current = _result_unit(old, a.end()), _result_unit(new, b.end())
        if previous and current and previous != current:
            return (f"сохранить единицу и период после подстановки. Было «{previous}», стало «{current}». "
                    "Сверьте пересчёт по исходным данным")
        if unit := _RATE.match(old, a.end()):
            other = _RATE.match(new, b.end())
            if not other or _rate(unit) != _rate(other):
                return "сохранить единицу и период после подстановки. Сверьте результат с исходным томом"
        if _MASS.match(old, a.end()) and not _MASS.match(new, b.end()):
            return "сохранить единицу массы после подстановки и сверить результат"
        if _VOLUME.match(old, a.end()) and not _VOLUME.match(new, b.end()):
            return "сохранить расчётный объём рядом с массой и сверить плотность по исходным данным"
        condition = old[old_pos:a.start()]
        if condition.rstrip().endswith(":") or _COUNT.search(condition):
            if reason := _conditions(condition, new[new_pos:b.start()]):
                return reason
        old_pos, new_pos = a.end(), b.end()
    return _conditions(old, new)


def _rate(match):
    unit, period = match.groups()
    return unit.lower().replace("³", "3").replace("¹", "3"), "".join(period.lower().split())


def window_loss(before, after, left="", right="", sources=()):
    """Часть подстановки может быть в соседнем абзаце после конверсии PDF."""
    before, after, left, right = before or "", after or "", left or "", right or ""
    if reason := loss(before, after, sources):
        return reason
    if not (left or right):
        return ""
    # Соседние строки могут содержать начало и конец буквенной формулы.
    # Перед сравнением нельзя удалять единицы или переворачивать равенство.
    if "=" in left or "=" in before or "мг" in (before + right).lower() or "Q" in left:
        original = " ".join((left, before, right))
        if reason := formula_guard.loss(original, " ".join((left, after, right))):
            return reason
    # Не приписываем соседнему тексту условия чужой подстановки.
    prefix, suffix = _clean(left), _clean(right)
    middle = _clean(before)
    # Условие с двоеточием и подстановка в следующем абзаце — единое целое.
    first = _CHAIN.match(suffix)
    if (middle.endswith(":") or _COUNT.search(middle)) and first and first["result"]:
        if reason := _conditions(middle, _clean(after)):
            return reason
    if prefix:
        prefix += " "
    if suffix:
        suffix = " " + suffix
    end = len(prefix) + len(middle)
    full = prefix + middle + suffix
    if "=" in full and any(m.start() < end and m.end() > len(prefix)
                           and (m.start() < len(prefix) or m.end() > end) for m in _expressions(full)):
        return numeric_loss(full, prefix + _clean(after) + suffix, sources)
    return ""


def require(before, after, left="", right=""):
    if reason := window_loss(before, after, left, right):
        raise ValueError(f"До замены нужно {reason}.")
