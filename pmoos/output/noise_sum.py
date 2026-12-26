"""Арифметическая сверка сопоставимых уровней звука из одной таблицы PDF."""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
from decimal import Decimal, DecimalException, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, getcontext, localcontext
import re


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
