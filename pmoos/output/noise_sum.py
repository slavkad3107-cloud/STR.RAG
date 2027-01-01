"""Арифметическая сверка сопоставимых уровней звука из одной таблицы PDF."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from decimal import Decimal, DecimalException, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, getcontext, localcontext
import re


_POINT = re.compile(
    r"(?<!\w)([рprкk]\s*\.?\s*[тt]\s*\.?|(?:(?:расч[её]тн|контрольн)\w*\s+)?точк[а-яё]*\b)"
    r"\s*(?:№{1,2}|N)?\s*[-–]?\s*([0-9]+(?:\.[0-9]+)*(?:[-–]?[a-zа-я])?|"
    r"(?-i:[A-ZА-Я])|(?<=[тt])[a-zа-я])(?!\w)"
    r"(?:\s*(['`’′″]+))?", re.I)
_POINT_LIST = re.compile(r"\s*(?:и|или|[,;/–—-])\s*(?:№\s*)?[0-9]+", re.I)
_DAY = re.compile(r"\b(?:дн[её]м|дневн\w*|день|(?<!\d\s)дн(?=\.))\b", re.I)
_NIGHT = re.compile(r"\b(?:ночью|ночн\w*|ночь|ноч(?=\.))\b", re.I)
_PERIOD = re.compile(
    r"(?<![\w:.])(с\s+)?([01]?\d|2[0-3])(?:[:.]([0-5]\d))?\s*(?:ч\.?\s*)?"
    r"(?:до|по|[-–—])\s*([01]?\d|2[0-4])(?:[:.]([0-5]\d))?(?!\d)(\s*ч(?:ас\w*)?\b)?", re.I)
_ADJUSTED = re.compile(r"\b(?:с\s+уч[её]том|после)\s+(?:ослабления|снижения|поправки)\b", re.I)
_NON_LEVEL = re.compile(r"\b(?:звуков\w*\s+мощност\w*|снижени\w*|ослаблени\w*|поправк\w*|"
                        r"разност\w*|превышени\w*|(?:нормативн|допустим)\w*\s+уров\w*|"
                        r"пду|l\s*w[аa]?|l\s*норм|dl\s*сниж)\b", re.I)


# Высота источника не задаёт высоту расчётной точки. Привязываем
# обозначение h только к явно названной точке, без промежуточного текста.
_FLOOR = re.compile(
    r"(?<![\w.])(\d{1,3})(?:\s*[-‐‑]?\s*(?:й|м|ом|го|му))?\s*этаж(?:а|е|у)?\b"
    r"|\bэтаж\s*№?\s*(\d{1,3})\b", re.I)
_HEIGHT = re.compile(
    r"\s*[(,;:]?\s*(?:(?:на\s+)?высот[ае]\s*[:=]?|[hн]\s*[:=])?\s*"
    r"(\d+(?:[.,]\d+)?)\s*[мm]\b", re.I)
_PHASE = re.compile(
    r"\b(?:при|(?:на|в)\s+(?:период[ае]?|этап[ае]?|стадии|время))\s+"
    r"(строительств[ае]|эксплуатации)\b", re.I)


def _floors(text: str) -> set[str]:
    return {(m[1] or m[2]).lstrip("0") or "0" for m in _FLOOR.finditer(text)}


def _heights(text: str) -> set[Decimal]:
    return {Decimal(h[1].replace(",", ".")) for point in _POINT.finditer(text)
            if (h := _HEIGHT.match(text, point.end()))}


def _phases(text: str) -> set[str]:
    return {"стройка" if m[1].lower().startswith("стр") else "эксплуатация" for m in _PHASE.finditer(text)}


def _points(text: str) -> set[str]:
    return {("КТ" if m[1][0].lower() in "кk" else "РТ") + m[2].upper().replace("–", "-") + (m[3] or "")
            for m in _POINT.finditer(text)}


def _modes(text: str) -> set[str]:
    return {key for key, pattern in (("день", _DAY), ("ночь", _NIGHT)) if pattern.search(text)}


def _time_range(match: re.Match) -> bool:
    # Без предлога, минут или обозначения часов это может быть номер машины.
    return bool(match[1] or match[3] or match[5] or match[6])


def _periods(text: str) -> set[tuple[int, ...]]:
    return {(int(m[2]), int(m[3] or 0), int(m[4]), int(m[5] or 0))
            for m in _PERIOD.finditer(text) if _time_range(m)}


def _point_list(text: str) -> bool:
    # В «РТ1, 08:00–20:00» после запятой стоит время, а не вторая точка.
    clean = _PERIOD.sub(lambda m: " " if _time_range(m) else m[0], text)
    clean = _FLOOR.sub(" ", clean)
    return any(_POINT_LIST.match(clean, m.end()) and not _HEIGHT.match(clean, m.end())
               for m in _POINT.finditer(clean))


def _check_context(table: dict, labels: list[str]) -> None:
    # Область действия ограничена заголовками и слагаемыми. Строки после
    # итога могут содержать свои часы и обозначения точек.
    caption = str(table.get("caption") or "")
    heading = str(table.get("heading") or "")
    for i, label in enumerate(labels, 1):
        if _NON_LEVEL.search(_ADJUSTED.sub(" ", label)):
            raise ValueError(f"Строка {i} содержит другой показатель. Проверьте, дан ли уровень звука источника.")
    if any(_NON_LEVEL.search(_ADJUSTED.sub(" ", text)) for text in (caption, heading)):
        raise ValueError("В заголовке упомянут другой показатель. Сверьте тип уровней по оригиналу.")
    if any(_point_list(text) for text in [caption, heading, *labels]):
        raise ValueError("Указаны несколько точек или диапазон. Уточните, какая расчётная точка общая для строк.")
    for extract, subject in ((_points, "расчётная точка"), (_modes, "дневное или ночное время"),
                             (_periods, "время работы"), (_floors, "этаж"),
                             (_heights, "высота расчётной точки"), (_phases, "стадия работ")):
        common = extract(caption)
        marks = [extract(label) for label in labels]
        if len(common.union(extract(heading), *marks)) > 1:
            raise ValueError(f"Различаются условия в таблице ({subject}). Проверьте заголовок и строки.")
        if not common and any(marks) and not all(marks):
            missing = ", ".join(str(i) for i, flag in enumerate(marks, 1) if not flag)
            raise ValueError(f"Не у всех строк указано условие ({subject}). "
                             f"Проверьте строки без обозначения — {missing}.")


def _level(raw: str, where: str) -> tuple[Decimal, Decimal]:
    # У 50,0 и 50 разная цена последнего разряда. Сохраняем конечные нули.
    text = raw.strip().replace("−", "-") if isinstance(raw, str) else ""
    if not re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", text):
        raise ValueError(f"{where} — требуется одно число в дБА. Сверьте ячейку с оригиналом.")
    value = Decimal(text.replace(",", "."))
    radius = Decimal("0.5").scaleb(value.as_tuple().exponent)
    if -value.as_tuple().exponent >= getcontext().prec or not value - radius < value < value + radius:
        raise ValueError(f"{where} — точность числа выходит за пределы расчёта.")
    return value, radius


def _sum_db(values: list[Decimal]) -> Decimal:
    # Вынос максимума оставляет показатели степеней неположительными.
    peak = max(values)
    energy = sum(Decimal(10) ** ((v - peak) / 10) for v in values)
    return peak + 10 * energy.log10()


def _format(value: Decimal, digits=2, rounding=ROUND_HALF_UP) -> str:
    shown = value.quantize(Decimal(1).scaleb(-digits), rounding=rounding)
    return format(shown if shown else abs(shown), "f").replace(".", ",")


def _name(text: str) -> str:
    text = re.sub(r"(?<=\w)[-‐‑]\s*(?=\w)", "", text.casefold().replace("ё", "е"))
    text = re.sub(r"^(?:одновременная\s+)?работа\s+(?:на\s+строительной\s+площадке\s+)?", "", text)
    text = re.sub(r",?\s*(?:[lл][aа]\s*,?\s*)?дб[аa]\s*\.?$", "", text)
    return " ".join(text.strip(" ,.:").split())


def _check_names(heading: str, labels: list[str], warnings: list[str]) -> None:
    if not heading:
        warnings.append("Нет подзаголовка для сверки состава техники. Уточните совместную работу машин.")
        return
    names = re.split(r"\s*[,;]\s*|\s+и\s+", _name(heading))
    if Counter(names) != Counter(map(_name, labels)):
        warnings.append("Названия техники в подзаголовке и в строках различаются. "
                        "Арифметика по строкам не подтверждает состав одновременно работающих машин.")


def _calculate(table: dict, warnings: list[str]) -> dict:
    heading = str(table.get("heading") or "").strip()
    levels, labels = [], []
    extra = None
    seen_heading = False
    rows = table.get("rows")
    if not isinstance(rows, list):
        raise ValueError("Нет списка строк таблицы. Сверьте данные вручную.")
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Повреждена строка таблицы. Сверьте данные вручную.")
        ordinal = row.get("ordinal")
        name = str(row.get("name") or "").strip()
        raw = row.get("value")
        if ordinal == "":
            if seen_heading or levels or not name or _name(name) != _name(heading):
                raise ValueError("Есть неопознанная строка без номера. Сверьте состав таблицы.")
            seen_heading = True
            if isinstance(raw, str) and not raw.strip():
                continue
            extra, _ = _level(raw, "Подзаголовок")
            warnings.append(f"Число {raw.strip()} дБА у подзаголовка не включено в сумму. "
                            "Уточните, к какой строке оно относится.")
            continue
        if ordinal != str(len(levels) + 1):
            raise ValueError("Нарушена нумерация строк. Проверьте пропуски, повторы и продолжение таблицы.")
        if not any(ch.isalpha() for ch in _name(name)):
            raise ValueError(f"В строке {ordinal} отсутствует название. Проверьте состав техники.")
        levels.append(_level(raw, f"Строка {ordinal}"))
        labels.append(name)
    if not levels:
        raise ValueError("Нет пронумерованных строк с уровнями звука.")
    _check_context(table, labels)
    _check_names(heading, labels, warnings)
    total, half = _level(table.get("total"), "Напечатанный итог")
    values = [v for v, _ in levels]
    middle = _sum_db(values)
    # Сумма монотонна по каждому уровню. Смешанная точность требует двух
    # независимых расчётов по границам каждой исходной ячейки.
    low = _sum_db([v - r for v, r in levels])
    high = _sum_db([v + r for v, r in levels])
    if not low < middle < high:
        raise ValueError("Для сверки диапазона требуется большая точность исходных данных.")
    if high < total - half or low > total + half:
        status = "mismatch"
        warnings.append("Округление подписанных строк не объясняет напечатанный итог. "
                        "Проверьте значения и их соответствие названиям машин.")
    elif low > total - half and high < total + half:
        status = "match"
    else:
        status = "uncertain"
        warnings.append("Диапазон суммы касается границы округления итога или пересекает её. "
                        "Для проверки нужны исходные значения без округления.")
    if extra is not None:
        other = _format(_sum_db(values + [extra]))
        warnings.append(f"Только гипотеза. Если добавить число у подзаголовка, получилось бы {other} дБА. "
                        "По этому результату нельзя установить принадлежность числа или состав группы.")
    digits = max(3, 1 - min(v.as_tuple().exponent for v in values))
    interval = f"{_format(low, digits, ROUND_FLOOR)} … {_format(high, digits, ROUND_CEILING)}"
    return dict(status=status, calculated=_format(middle), interval=interval)


def assess(table: dict) -> dict:
    """Вернуть копию таблицы. Статус описывает только сумму пронумерованных строк."""
    warnings: list[str] = []
    result = dict(deepcopy(table), status="unavailable", calculated="", interval="", warnings=warnings)
    if table.get("issues"):
        # Причины недостоверности разбора выводятся вместе с предупреждениями.
        return result
    try:
        with localcontext() as ctx:
            ctx.prec = 40
            result.update(_calculate(table, warnings))
    except ValueError as exc:
        warnings.append(str(exc))
    except DecimalException:
        warnings.append("Не удалось вычислить сумму с указанной точностью. Сверьте числа в оригинале.")
    return result
