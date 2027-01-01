"""Сверка длительности. Разбор PDF выполняется в отдельном процессе."""

from __future__ import annotations

from decimal import Context, Decimal, localcontext
import hashlib
import re
import sys

from . import page_review

_UNREADABLE = "Не удалось сверить сроки. Проверьте числа по оригиналу и установку модуля PyMuPDF."

_NUM = r"[0-9]{1,6}(?:[.,][0-9]{1,6})?"


def _round(c, n, d, places):
    # Сравнение кубов сохраняет ровно половинный случай при округлении вверх.
    scale = Decimal(10) ** places
    target = (c * scale) ** 3 * n
    lower = int((target / d) ** (Decimal(1) / 3))
    if lower**3 * d > target:
        lower -= 1
    if (lower + 1) ** 3 * d <= target:
        lower += 1
    return Decimal(lower + ((2 * lower + 1) ** 3 * d <= 8 * target)) / scale


def _check(a, top, bottom, shown):
    c, n, d, expected = (Decimal(v.replace(",", ".")) for v in (a, top, bottom, shown))
    if min(c, n, d) <= 0:
        return None
    places = -expected.as_tuple().exponent
    with localcontext(Context(prec=80)):
        value = _round(c, n, d, 9)
        rounded = _round(c, n, d, places)
        if not value:
            return None
        return dict(
            coefficient=a,
            numerator=top,
            denominator=bottom,
            printed=shown,
            places=places,
            computed=format(value, "f").replace(".", ","),
            rounded=format(rounded, f".{places}f").replace(".", ","),
            matches=rounded == expected,
        )


def analyze(raw: bytes, page: int) -> dict:
    return page_review.run(raw, page, "duration", _UNREADABLE)


def _review(raw: bytes, page: int) -> dict:
    import fitz
    from .duration_math import inspect_page
    from . import duration_total

    with fitz.open(stream=raw, filetype="pdf") as doc:
        if not 1 <= page <= doc.page_count or doc.needs_pass:
            raise ValueError(_UNREADABLE)
        current = doc[page - 1]
        area = current.rect
        if (
            not all(0 < size <= 7200 for size in (area.width, area.height))
            or area.x0
            or area.y0
            or current.rotation
        ):
            raise ValueError(_UNREADABLE)
        return dict(
            digest=hashlib.sha256(raw).hexdigest(),
            page=page,
            pages=doc.page_count,
            page_size=[area.width, area.height],
            durations=inspect_page(current),
            totals=duration_total.inspect_page(current),
        )


def validate(result, raw, page):
    """Пересчитываем по числам ответа. Не передаём клиенту произвольный текст из PDF."""
    if (
        not isinstance(result, dict)
        or set(result) != {"page", "digest", "pages", "page_size", "durations", "totals"}
        or result["digest"] != hashlib.sha256(raw).hexdigest()
        or type(result["page"]) is not int
        or result["page"] != page
        or type(result["pages"]) is not int
        or not 1 <= page <= result["pages"]
    ):
        raise ValueError(_UNREADABLE)
    size, rows = result["page_size"], result["durations"]
    if (
        not isinstance(size, list)
        or len(size) != 2
        or not all(type(v) in (float, int) and 0 < v <= 7200 for v in size)
        or not isinstance(rows, list)
        or len(rows) > 12
    ):
        raise ValueError(_UNREADABLE)

    clean = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError(_UNREADABLE)
        box = row.get("bbox")
        args = [row.get(k) for k in ("coefficient", "numerator", "denominator", "printed")]
        if (
            not all(isinstance(s, str) and re.fullmatch(_NUM, s) for s in args)
            or type(row.get("places")) is not int
            or type(row.get("matches")) is not bool
            or not isinstance(box, list)
            or len(box) != 4
            or not all(type(v) in (float, int) for v in box)
            or not (0 <= box[0] < box[2] <= size[0] and 0 <= box[1] < box[3] <= size[1])
            or any(item["bbox"] == box for item in clean)
        ):
            raise ValueError(_UNREADABLE)
        expected = _check(*args)
        if not expected or any(row.get(k) != value for k, value in expected.items()):
            raise ValueError(_UNREADABLE)
        clean.append(dict(expected, bbox=box))
    from .duration_amounts import validate_sums

    totals = validate_sums(result["totals"], size)
    if any(row["bbox"] == total["bbox"] for row in clean for total in totals):
        raise ValueError(_UNREADABLE)
    return dict(pages=result["pages"], page_size=size, durations=clean, totals=totals)


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read(), int(sys.argv[1])))
