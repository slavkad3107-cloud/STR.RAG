"""Правила сложения напечатанных сроков и повторная проверка ответа обработчика PDF."""

from decimal import Context, Decimal, ROUND_HALF_UP, localcontext
import re

_NUMBER = r"[0-9]{1,6}(?:[.,][0-9]{1,6})?"
# Соседство отдельных строк не превращает цифры в десятичное число.
_BROKEN = re.compile(r"[0-9]\s+[0-9]|[0-9](?:\s+[.,]\s*|[.,]\s+)[0-9]|м\s+ес|ме\s+с")
_MONTH = _NUMBER + r"мес\.?"
_TERMS = rf"{_MONTH}(?:\+{_MONTH}){{1,31}}"
_FORMULA = re.compile(
    rf"[ТT]=(?:(?P<base>{_MONTH}\+{_MONTH})\+(?P<factor>{_NUMBER})[*×]\((?P<sum>{_TERMS})\)"
    rf"|(?P<simple>{_TERMS}))(?P<operator>[=≈])(?P<printed>{_NUMBER})мес\.?(?:,втомчисле)?"
)
_PART = re.compile(rf"[ТT]={_MONTH}\+{_MONTH}\+{_NUMBER}[*×]\({_MONTH}(?:\+{_MONTH}){{0,30}}\+?")


def _decimal(value):
    return Decimal(value.replace(",", "."))


def _fmt(number):
    return format(number.normalize(), "f").replace(".", ",")


def _calculate(match, repeated):
    # Разрешены только два явных шаблона, никаких вычислений по произвольной строке.
    initial = re.findall(_NUMBER, match["base"] or "")
    terms = re.findall(_NUMBER, match["sum"] or match["simple"])
    factor, printed = match["factor"] or "", match["printed"]
    values = "".join(initial + terms + [factor, printed])
    if "," in values and "." in values:
        return None
    with localcontext(Context(prec=50, rounding=ROUND_HALF_UP)):
        if any(_decimal(value) <= 0 for value in initial + terms + ([factor] if factor else [])):
            return None
        subtotal = sum(map(_decimal, terms))
        computed = sum(map(_decimal, initial)) + _decimal(factor or "1") * subtotal
        target = _decimal(printed)
        places = -target.as_tuple().exponent
        rounded = computed.quantize(Decimal(1).scaleb(-places))
        # Повтор знака на переносе остаётся условием для сверки с оригиналом.
        agrees = target == (computed if match["operator"] == "=" else rounded)
        return dict(
            kind="weighted" if initial else "sum",
            prefix=initial,
            factor=factor,
            terms=terms,
            subtotal=_fmt(subtotal),
            operator=match["operator"],
            printed=printed,
            places=places,
            computed=_fmt(computed),
            rounded=format(rounded, "f").replace(".", ","),
            repeated_plus=repeated,
            matches=None if repeated else agrees,
        )


_BAD = "Не удалось сверить слагаемые. Проверьте сумму по оригиналу."


def _box_ok(box, size):
    return (
        isinstance(box, list)
        and len(box) == 4
        and all(type(v) in (float, int) for v in box)
        and 0 <= box[0] < box[2] <= size[0]
        and 0 <= box[1] < box[3] <= size[1]
    )


def _layout_ok(boxes, lines):
    # С учётом разной высоты знаков и округления координат до 0,001 пункта.
    heights = [b[3] - b[1] for b in boxes]
    if any(not 6.8 <= h <= 30 or b[2] - b[0] < len(line) * 0.5 for b, h, line in zip(boxes, heights, lines)):
        return False
    if len(boxes) == 1:
        return True
    a, b = boxes
    height = max(heights)
    return (
        0.7 * height < b[1] - a[1] < 1.8 * height
        and b[3] > a[3]
        and abs(b[0] - a[0]) <= 2.5 * height
        and b[2] <= a[2] + 2.5 * height
    )


def validate_sums(rows, size):
    if not isinstance(rows, list) or len(rows) > 12:
        raise ValueError(_BAD)
    clean = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(_BAD)
        boxes = row.get("line_boxes")
        bounds = row.get("bbox")
        original = row.get("original")
        parts = row.get("line_texts")
        if (
            not isinstance(original, str)
            or len(original) > 1801
            or _BROKEN.search(original)
            or not _box_ok(bounds, size)
            or not isinstance(boxes, list)
            or len(boxes) not in (1, 2)
            or not isinstance(parts, list)
            or len(parts) != len(boxes)
            or any(not isinstance(s, str) or not 1 <= len(s) <= 900 for s in parts)
            or "\n".join(parts) != original
            or not all(_box_ok(b, size) for b in boxes)
            or len(boxes) == 2
            and boxes[1][1] <= boxes[0][1]
            or [f(axis) for f, axis in zip((min, min, max, max), zip(*boxes))] != bounds
            or any(item["bbox"] == bounds for item in clean)
            or type(row.get("places")) is not int
            or type(row.get("repeated_plus")) is not bool
            or "matches" not in row
            or row["matches"] is not None
            and type(row["matches"]) is not bool
        ):
            raise ValueError(_BAD)
        lines = ["".join(s.split()) for s in parts]
        if not _layout_ok(boxes, lines):
            raise ValueError(_BAD)
        if len(lines) == 2 and (
            not _PART.fullmatch(lines[0])
            or not re.match(rf"\+?{_MONTH}", lines[1])
            or not (lines[0].endswith("+") or lines[1].startswith("+"))
        ):
            raise ValueError(_BAD)
        full = "".join(lines)
        repeated = "++" in full
        if repeated and (len(boxes) != 2 or not lines[0].endswith("+") or not lines[1].startswith("+")):
            raise ValueError(_BAD)
        match = _FORMULA.fullmatch(full.replace("++", "+", 1))
        if not match or len(boxes) == 2 and not match["base"]:
            raise ValueError(_BAD)
        calc = _calculate(match, repeated)
        if not calc or any(row.get(k) != v for k, v in calc.items()):
            raise ValueError(_BAD)
        clean.append(dict(calc, bbox=bounds, line_boxes=boxes))
    return clean
