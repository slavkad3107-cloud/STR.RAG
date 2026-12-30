"""Проверка величин в цитате до подтверждения места замены.

Нечёткий поиск предлагает фрагмент. Здесь работают исходные символы,
порядок и повторы, без пересчёта значений и без исправления исходника.
"""
from __future__ import annotations

import re

# Отступ перед числом не снимает знак. U+00AD в некоторых PDF — видимый
# дефис перед числом, хотя внутри переносимого слова его можно удалить.
_DASHES = "-−‐‑‒–—\u00ad"
_POWER = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
_NUMBER = re.compile(
    r"(?:(?:[+\-−‐‑‒–—\u00ad±∓×÷*/·⋅^…≈≠<>=≤≥~≃≅≲≳≡œ:]\s*){1,4}|(?<=\d)\s*[xXхХ]\s*)?"
    r"(?P<value>(?:\d{1,3}(?:[ \t\u00a0\u202f]\d{3})+(?!\d)|\d+)"
    r"(?:[.,]\d+|[ \t]+[.,][ \t]*\d+)*(?:[EeЕе][+\-−]?\d+)?(?:[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?)")
_UNIT = re.compile(
    r"\s*(?:(?:тыс|млн|млрд|трлн)\.?(?!\w)\s*)?"
    r"(?:[‰‱%℃℉°](?:\s*[CcСсFf]\b)?|"
    r"(?:(?:[мкcсднμµ]?м|[cmkµμ]?m)(?:\^?[23]|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?|"
    r"(?:[мкМГТнμµ]|мк)?(?:Вт|В[Аа]?|А|Па|Гц|Дж|Ом|Кл|вар|гс?|л|Бк|Зв|Гр|кал|т)|дБ[Аа]?|"
    r"[kμµmMGTn]?(?:W|V|A|Pa|J|Hz|g|l|L|Sv|Bq|Gy)|ПДК|ПДУ|ppm|бар|атм|га|сут|руб|шт|ч|с|сек|мин|"
    r"(?:чел|авт|дн)\.?(?=\s*/)|чел|авт|дн|тыс|млн|млрд|трлн|кв\.?\s*м|куб\.?\s*м|"
    r"(?i:(?:кило|милли|микро|санти|кубо)?метр(?:а|ов|ы)?|гектар(?:а|ов)?|"
    r"(?:кило|милли|микро)?грамм(?:а|ов)?|тонн(?:а|у|ы)?|литр(?:а|ов)?|"
    r"процент(?:а|ов)?|промилле|час(?:а|ов)?|минут(?:а|ы)?|секунд(?:а|ы)?|суток|сутки|дней|день|дня))"
    r"(?:\s*[/·⋅]\s*(?:\([а-яёА-ЯЁa-zA-Zμµ²³^23·⋅/ ]{1,30}\)"
    r"|[а-яёА-ЯЁa-zA-Zμµ]+(?:\^?[23]|[⁻⁺]?[¹²³])?)){0,3}(?![\w²³]))"
    r"(?:\s+в\s+(?:год|сутки|день|час|месяц|смену|минуту|секунду)\b)?")
_TAIL = re.compile(r"\s+(?:и\s+)?(?:более|менее|выше|ниже|больше|меньше)\b", re.I)
_SPACE = re.compile(r"\s+")
_NUMERIC = re.compile(r"\d")
_SIGNS = str.maketrans({ch: "-" for ch in _DASHES})
_LIMIT = re.compile(
    r"\b(?:до|от|свыше|минус|плюс|(?:не\s+)?(?:ниже|выше|менее|более|меньше|больше)|"
    r"(?:не\s+)?(?:сниж|сниз|повыш|повыс|пониж|пониз|увелич|уменьш|сократ|сокращ|"
    r"возраст|возрос|вырос|падени)\w*\s+(?:на|до|с)|рост\s+(?:на|до|с))\s*$", re.I)


def separate_units(text: str) -> str:
    """Границы для поиска слов в PDF. Исходная запись проверяется отдельно."""
    def split_at(match):
        return " " if _UNIT.match(text, match.start()) else ""
    return re.sub(r"(?<=\d)(?=[а-яёА-ЯЁa-zA-Zμµ])", split_at, text)


def _unit(text):
    val = _SPACE.sub("", text)
    if val.startswith("°"):
        return val.replace("С", "C")
    return val.replace("^", "").translate(_POWER).replace("⋅", "·")


def _parts(text, start=0, stop=None, *, positions=False):
    """Отбираем целые значения даже на стыках с краями ожидаемой цитаты."""
    if stop is None:
        stop = len(text)
    end = 0
    for m in _NUMBER.finditer(text):
        if m.start() >= stop:
            break
        if m.start("value") < end:
            continue  # цифра степени в обозначении единицы
        pos = m.end()
        if text[pos:pos+1] == ")" and "(" in text[max(0, pos-45):pos]:
            pos += 1
        unit = _UNIT.match(text, pos)
        end = unit.end() if unit else m.end()
        tail = _TAIL.match(text, end)
        if tail:
            end = tail.end()
        if end <= start or m.start("value") >= stop:
            continue
        op = _SPACE.sub("", text[m.start():m.start("value")]).translate(_SIGNS)
        op = (op.replace("+/-", "±").replace("<=", "≤").replace(">=", "≥")
              .replace("*", "×").replace("x", "×").replace("X", "×")
              .replace("х", "×").replace("Х", "×").replace("⋅", "·"))
        # Двоеточие между числами важно, после названия величины — пунктуация.
        if op == ":" and not text[max(0, m.start()-8):m.start()].rstrip()[-1:].isdigit():
            op = ""
        value = _SPACE.sub("", m["value"]).replace(",", ".").translate(_SIGNS)
        value = re.sub(r"[EeЕе]", "E", value)
        left = max(0, m.start()-32)
        limit = _LIMIT.search(text[left:m.start()])
        label = " ".join(limit[0].lower().split()) if limit else ""
        if tail:
            label += "|" + " ".join(tail[0].lower().split())
        a = left + limit.start() if limit else m.start()
        if positions:
            yield a, end
        else:
            yield ((label, op, value, _unit(unit[0]) if unit else ""), text[a:end])


def difference(quote: str, actual: str, start: int = 0, stop: int | None = None) -> str:
    """Первое несовпадение числа, знака или единицы между «Было» и источником."""
    # Знак при первом числе может стоять в отдельном слове вне окна.
    # Знаки перед пояснениями к формуле тоже нельзя подменять.
    def signs(s):
        s = re.sub(r"\+\s*/\s*[-−]", "±", s)
        return re.findall(r"[±∓+](?!\s*\d)", s)

    if signs(quote) != signs(actual[start:stop]):
        return "В «Было» и источнике различаются знаки. Сверьте цитату с оригиналом."
    if not (_NUMERIC.search(quote) or _NUMERIC.search(actual)):
        return ""
    from itertools import zip_longest

    if stop is not None and stop < len(actual) and actual[:stop].rstrip()[-1:].isdigit():
        if re.match(r"\s*(?:[-‐‑−‒–—\u00ad+±×·÷*/^…<>≤≥=]|[xXхХ]|[.,]|\.\.\.)\s*[-+−]?\s*\d", actual[stop:stop+32]):
            return "В «Было» оборвана числовая запись. Сверьте её целиком по оригиналу."
    for left, right in zip_longest(_parts(quote), _parts(actual, start, stop)):
        if left and right and left[0] == right[0]:
            continue
        a = " ".join(left[1].split())[:65] if left else "нет значения"
        b = " ".join(right[1].split())[:65] if right else "нет значения"
        cause = "числе, знаке или единице"
        if left and right and left[0][0] != right[0][0] and left[0][1:] == right[0][1:]:
            cause = "условии или направлении изменения"
        return (f"Расхождение в {cause}. В «Было» — «{a}», в источнике — «{b}». "
                "Сверьте цитату с оригиналом и укажите точное значение.")
    return ""


def excerpt_difference(quote: str, excerpt: str) -> str:
    """Найденное окно может быть длиннее цитаты за счёт соседнего текста."""
    if not quote or not excerpt:
        return ""
    needle = " ".join(quote.split())
    text = " ".join(excerpt.split())
    # При совпадении после выравнивания пробелов, пунктуации или Ё
    # сравниваем числа в исходной строке. Знаки из неё не выкидываем.
    def key(s):
        s = re.sub(r"(?<=\d)(\s*)[xXхХ](?=\s*\d)", r"\1×", s)
        return s.lower().replace("ё", "е").replace("°с", "°c").translate(_POWER)

    a, b = key(needle), key(text)
    at = b.find(a)
    if at >= 0:
        return difference(needle, text, at, at+len(a))
    compact = "".join(c for c in a if c.isalnum())
    indices = [i for i, c in enumerate(b) if c.isalnum()]
    if compact and len(indices) >= len(compact):
        at = "".join(b[i] for i in indices).find(compact)
        if at >= 0:
            return difference(needle, text, indices[at], indices[at+len(compact)-1]+1)
    return difference(needle, text)
