"""Переходы к страницам сравнения расчётов 3.2 и отчётов 4.3.

Номер страницы относится к индексу конкретной редакции. Подсветка —
ориентир на оригинале, а не новый вывод о верности исходных данных.
"""

from __future__ import annotations

from collections import namedtuple
import re

from .uprza_participation import _clean, _obscured

Line = namedtuple("Line", "x y right bottom text")


def addresses(group):
    """Имена команд определены здесь. Путь и номер страницы клиент не выбирает."""
    yield "cover", 1
    yield "cover2", 2
    for key, field in (
        ("sheet", "page"),
        ("title", "title_page"),
        ("parameter", "parameter_page"),
        ("annual", "annual_title"),
    ):
        yield key, group[field]
    for i, row in enumerate(group["rows"]):
        yield f"sheet:{i}", group["page"]
        yield f"parameter:{i}", group["parameter_page"]
        yield f"summer:{i}", row["summer_page"]
        yield f"annual:{i}", row["annual_page"]


def resolve(group, ref):
    from ..pipeline.volnum import file_volume_token

    try:
        name = group["file"].replace("\\", "/").rsplit("/", 1)[-1]
        volume = file_volume_token(name)
        if (
            isinstance(ref, str)
            and group.get("sha")
            and name.lower().endswith(".pdf")
            and (not volume or volume == group.get("volume"))
        ):
            link = group.get("links", {}).get(ref)
            if isinstance(link, dict):
                page = link.get("pdf")
                expected = dict(addresses(group)).get(ref)
                if type(page) is int and type(expected) is int and expected == page and page > 0:
                    return page
    except (TypeError, KeyError, AttributeError):
        pass
    raise ValueError("Нет адреса из этого сравнения. Проверьте выгрузку и редакцию тома.")


def _lines(page):
    import fitz

    if page.rotation or _obscured(page):
        return []
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    result = []
    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            if line["dir"][0] < 0.999:
                continue
            text = " ".join(_clean("".join(s["text"] for s in line["spans"])).split())
            x, y, r, b = line["bbox"]
            if text and 0 <= x < r <= page.rect.width and 0 < y < b <= page.rect.height:
                result.append(Line(x, y, r, b, text))
    return result


def _one(items):
    items = list(items)
    return items[0] if len(items) == 1 else None


def _same_line(a, b):
    return abs(a.y + a.bottom - b.y - b.bottom) < min(a.bottom - a.y, b.bottom - b.y)


def _row(lines, group, kind, row):
    """В 4.3 код на отдельном заголовке, в строке только номер источника."""
    code = row["code" if kind == "sheet" else "report_code"]
    if kind in ("summer", "annual"):
        heads = sorted((c for c in lines if c.text.startswith("Вещество:")), key=lambda c: c.y)
        header = _one(c for c in heads if c.text == f"Вещество: {code}")
        if not header:
            return
        limit = min((c.y for c in heads if c.y > header.y), default=float("inf"))
        item = _one(c for c in lines if c.text == group["source"] and header.bottom < c.y < limit)
        if not item:
            return
        # В расчёте для лета только г/с. Итог под строкой источника может иметь другую точность.
        cells = sorted((c for c in lines if _same_line(item, c)), key=lambda c: c.x)
        ids = [c.text for c in cells if c.right < item.x]
        if ids[-2:] != [group["site"], group["shop"]]:
            return
        expected = [row["report_rate"]]
        if kind == "annual":
            expected.append(row["report_mass"])
        amounts = [
            c for c in cells if c.x > item.right and re.fullmatch(r"[+-]?\d+[.,]\d+(?:E[-+]?\d+)?", c.text)
        ]
        picked = amounts[: len(expected)]
        if [c.text for c in picked] != expected:
            return
        return item, item, header, (picked[0].x, picked[-1].right)
    item = _one(c for c in lines if c.text == code)
    if not item:
        return
    # В графе кода иногда одна строка, а название вещества занимает две.
    # Не приписываем соседнюю строку с тем же числом.
    if kind == "sheet":
        nearby = [c for c in lines if c.x > item.right and item.y < (c.y + c.bottom) / 2 < item.bottom + 1]
        rate = _one(c for c in nearby if c.text == row["rate"])
        mass = _one(c for c in nearby if c.text == row["mass"])
        if not rate or not mass or rate.right >= mass.x or not _same_line(rate, mass):
            return
        return item, mass, None, (rate.x, mass.right)
    # В параметрах один из показателей в научной записи бывает разбит на две строки.
    if not any(c.text == "Код в-ва" and c.bottom < item.y and c.x < item.x < c.right for c in lines):
        return
    mass = _one(c for c in lines if c.text == row["report_mass"] and c.x > item.right and _same_line(item, c))
    if not mass:
        return
    rate = row["report_rate"]
    zone = [c for c in lines if item.right < c.x and c.right < mass.x and _same_line(item, c)]
    start = _one(c for c in zone if c.text == rate)
    if not start and "E-" in rate:
        mantissa, exponent = rate.split("E-", 1)
        start = _one(c for c in zone if c.text == mantissa + "E-")
        if not start:
            return
        tail = _one(
            c
            for c in lines
            if c.text == exponent
            and start.x <= c.x < c.right <= start.right
            and start.y < c.y <= start.bottom
        )
        if not tail:
            return
        item = item._replace(y=min(item.y, start.y), bottom=max(item.bottom, tail.bottom))
    if start:
        return item, item, None, (start.x, mass.right)


def _marker(lines, group, ref):
    def exact(value):
        return _one(c for c in lines if c.text == value)

    if ":" in ref:
        name, idx = ref.split(":")
        return _row(lines, group, name, group["rows"][int(idx)])
    if ref == "sheet":
        start = exact("Источник выбросов " + group["source"])
        end = exact(group["pk"] + " " + group["road"])
        year = exact(f"{group['city']} {group['year']}")
        if start and end and year and start.y < year.y < end.y:
            return start, end, None, None
    elif ref in ("title", "annual"):
        title = exact(f"ВИД: {group['view']}, Эксплуатация {group['period']}")
        if title:
            return title, title, None, None
    elif ref == "parameter":
        source = exact(group["source"])
        name = exact("Автодорога")
        if source and name and _same_line(source, name):
            return source, source, None, None


def _book(doc, groups):
    seen = {}
    for group in groups:
        links = {}
        for ref, n in addresses(group):
            if type(n) is not int or not 1 <= n <= len(doc):
                continue
            target = links[ref] = dict(pdf=n)
            if ref in ("cover", "cover2"):
                continue
            if n not in seen:
                page = doc[n - 1]
                seen[n] = page.rect.width, page.rect.height, _lines(page)
            width, height, lines = seen[n]
            mark = _marker(lines, group, ref)
            if mark:
                first, last, head, values = mark
                target.update(
                    top=round(first.y / height, 6),
                    bottom=round(max(first.bottom, last.bottom) / height, 6),
                    number_x=round((first.x + first.right) / (2 * width), 6),
                )
                if values:
                    target.update(
                        value_left=round(values[0] / width, 6), value_right=round(values[1] / width, 6)
                    )
                if head:
                    target.update(
                        heading_top=round(head.y / height, 6), heading_bottom=round(head.bottom / height, 6)
                    )
        yield group, links


def bind(root, originals, reports):
    from . import issue_sources as docs
    from .source_page import _PDF_LOCK

    for name, report in (reports or {}).items():
        digest = originals.get(name)
        groups = report.get("compared")
        if not digest or not groups or not name.lower().endswith(".pdf"):
            continue
        try:
            import fitz

            with _PDF_LOCK, fitz.open(str(docs._upload(root, name))) as doc:
                prepared = list(_book(doc, groups))
        except (RuntimeError, ValueError, OSError, ImportError, OverflowError):
            # Сохранить сверку по индексу даже при недоступности просмотра.
            continue
        for group, links in prepared:
            if links:
                group.update(sha=digest, links=links)
