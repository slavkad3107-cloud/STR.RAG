"""Условная проверка напечатанной таблицы выбросов с общей графой коэффициента."""
from __future__ import annotations

from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP, localcontext

from .fee_review import _fmt, _value

_CENT = Decimal("0.01")
_HALF = Decimal("0.005")


def _amount(raw):
    value = _value(raw)
    if value is None:
        raise ValueError("Не удалось прочитать множители платы за выбросы.")
    return value


def _round(value):
    return value.quantize(_CENT, rounding=ROUND_HALF_UP)


def _payment_limits(mass, price):
    """Масса округлена до последнего напечатанного знака. Верхняя граница не входит."""
    if not price:
        return Decimal(0), Decimal(0)
    half = Decimal(5).scaleb(mass.as_tuple().exponent-1)
    low = max(0, mass-half)*price
    upper = (mass+half)*price
    return low, upper


def _last(upper):
    # Для 0,015 на исключённой границе получаем 0,01.
    return (upper+_HALF).quantize(_CENT, rounding=ROUND_CEILING) - _CENT if upper else Decimal("0.00")


def review(rows, factor):
    if not rows:
        raise ValueError("В таблице выбросов нет платежей.")
    with localcontext() as ctx:
        ctx.prec = 140
        k = _amount(factor)
        checked = []
        floor = upper = total = cents = printed = minimum = maximum = Decimal(0)
        for row in rows:
            mass, rate, paid = (_amount(row[field]) for field in ("mass", "rate", "value"))
            if paid != _round(paid):
                raise ValueError("Платёж напечатан с точностью выше копеек.")
            price = rate*k
            exact = mass*price
            rounded = _round(exact)
            lo, hi = _payment_limits(mass, price)
            low, high = _round(lo), _last(hi)
            floor += lo
            upper += hi
            checked.append(dict(exact=_fmt(exact), rounded=_fmt(rounded), different=rounded != paid,
                                lo=_fmt(lo), hi=_fmt(hi), low=_fmt(low), high=_fmt(high), possible=low <= paid <= high))
            total += exact
            printed += paid
            cents += rounded
            minimum += low
            maximum += high
        return dict(rows=checked, rounded=_fmt(cents), at_end=_fmt(_round(total)), exact=_fmt(total),
                    printed=_fmt(printed), minimum=_fmt(minimum), maximum=_fmt(maximum),
                    lo_end=_fmt(_round(floor)), hi_end=_fmt(_last(upper)))
