"""Проверка адреса каждого изменяемого фрагмента, в том числе в извлечённом из PDF тексте."""
from __future__ import annotations

import re
from bisect import bisect_right

_POINT_LABEL = r"(?:п(?:одпункт|ункт)(?:а|у|е|ы|ах|ов|ам)?|п\.?\s?п\.?|п\.?|раздел(?:е|а|ы|ах|ов|ам)?)"
_POINT = re.compile(r"(?<!\w)" + _POINT_LABEL + r"\s*№?\s*(\d+(?:\.\d+)*)(?!\d|\.\d)", re.I)
_PAGE = re.compile(r"(?<!\w)(?:стр(?:аниц[аеуы]?)?\.?|с\.|pdf\s*№?)\s*([1-9]\d{0,4})(?!\d|\.\d)", re.I)
_MORE = re.compile(r"\s*(?:[,;]|и\b|по\b|[-–—])\s*(\d+(?:\.\d+)*)(?!\d|\.\d)", re.I)
_MARK = re.compile(r"стр\. ([1-9]\d*)")
_HEADING = re.compile(r"^(?:" + _POINT_LABEL + r"\s*№?\s*)?(\d+(?:\.\d+){0,6})"
                      r"(?:[.:]?[\s–—-]+(.+)|[.:]?)$", re.I)
_BOOK = re.compile(r"(?<!\w)том(?:а|е)?\s*№?\s*(\d+(?:\.\d+)*)\s*[,;:—–-]?\s*", re.I)
_NEXT = re.compile(r"\s*(?:[,;]|и\b|по\b|[-–—])\s*(?:" + _POINT_LABEL +
                   r"\s*№?\s*)?(\d+(?:\.\d+)*)(?!\d|\.\d)", re.I)


class IncompleteRange(ValueError):
    """Диапазон нельзя развернуть до списка однозначных целей."""


def _series(text, match, following):
    yield match[1]
    while more := following.match(text, match.end()):
        if re.match(r"\s*(?:[-–—]|по\b)", more[0], re.I):
            left, _, lo = match[1].rpartition(".")
            right, _, hi = more[1].rpartition(".")
            # Изменять по фрагменту длинный перечень без проверки человеком нельзя.
            if (left != right or max(len(lo), len(hi)) > 5 or
                    not 0 <= int(hi) - int(lo) < 50 or lo.startswith("0") or hi.startswith("0")):
                raise IncompleteRange("проверьте границы диапазона и перечислите места отдельно")
            prefix = left + "." if left else ""
            for n in range(int(lo)+1, int(hi)):
                yield f"{prefix}{n}"
        yield more[1]
        match = more


def _in_book(text, token, pattern, following):
    result = set()
    for book in _BOOK.finditer(text):
        if book[1] == token and (item := pattern.match(text, book.end())):
            result.update(_series(text, item, following))
    return result


def remark_points(text, token):
    """Прямое указание «том 4.1, п. 2.2». Номера пунктов нормативов не служат адресами."""
    return _in_book(text, token, _POINT, _NEXT)


def points(address):
    return {n for m in _POINT.finditer(address) for n in _series(address, m, _NEXT)}


def pages(address, remark="", token=""):
    # Номер в штампе («лист 61») не определяет страницу файла.
    numbers = {n for m in _PAGE.finditer(address) for n in _series(address, m, _MORE)}
    numbers.update(_in_book(remark, token, _PAGE, _MORE))
    return {int(n) for n in numbers if n.isdigit() and len(n) <= 5}


def addressed(address, remark, token):
    try:
        return bool(points(address) or pages(address, remark, token) or remark_points(remark, token))
    except IncompleteRange:
        return True


def single_page_hint(address, declared, page_numbers, count):
    """После списка пунктов одна страница в скобках указывает начало поиска.

    Историческая форма «п. 1, п. 2.1.4 (стр. 16)» не утверждает, что весь
    второй пункт находится на той же странице. Оба номера обязательны.
    """
    return (len(declared) == count > 1 and len(page_numbers) == 1
            and re.search(r"\(\s*(?:стр\.?|с\.)\s*\d+\s*\)\s*\.?\s*$", address, re.I) is not None)


def labelled_places(address, allowed, item, count):
    """Подписаны все проверенные в Word места, а не произвольные повторы цитаты."""
    if not item.get("applied"):
        return False
    declared = points(address)
    if not single_page_hint(address, declared, allowed, count):
        return False
    labels = [points(t) for t in (item.get("place_labels") or [])]
    return (len(labels) == count and all(len(v) == 1 for v in labels)
            and set().union(*labels) == declared)


def _page_starts(ix):
    if not hasattr(ix, "_pdf_starts"):
        starts = []
        for i, line in enumerate(ix.text):
            match = _MARK.fullmatch(line.strip())
            if not match:
                continue
            runs = [r for r in ix.pars[i].runs if r.text.strip()]
            if not runs or not all(r.bold and r.font.size and r.font.size.pt == 9 for r in runs):
                continue
            if int(match[1]) != len(starts) + 1:
                return None
            starts.append(i)
        ix._pdf_starts = starts
    return ix._pdf_starts


def _headings(ix):
    """Указатели на заголовки Word и видимые номера без стиля, в порядке текста."""
    from .docx_writer import decode_garbled, _stamp_line
    if not hasattr(ix, "_address_heads"):
        positions, numbers = [], []
        for i, line in enumerate(ix.text):
            if i in ix.toc or i in ix.noise or ix.cell[i]:
                continue
            text = decode_garbled(line).strip()
            m = _HEADING.match(text)
            if not m or _stamp_line(text):
                continue
            style = ix.styles[i] if hasattr(ix, "styles") else str(ix.pars[i]._p.style or "")
            if not re.fullmatch(r"(?:heading|заголовок)\s*\d+", style, re.I):
                # Короткие, самостоятельные строки в PDF и обычные абзацы Word.
                # Номер в перечне «19)» и строка формулы «10 lg n*t/T» не открывают новый раздел.
                if (len(text) > 180 or re.search(r"\.{3,}|…", text)
                        or re.match(r"(?:lg|ln|log|sin|cos|tg|ctg)\b", m[2] or "", re.I)
                        or not re.search(r"[а-яёa-z]{2}", text, re.I)):
                    continue
            positions.append(i)
            numbers.append(m[1])
        ix._address_heads = positions, numbers
    return ix._address_heads


def _matches(number, allowed):
    return any(number == n or number.startswith(n + ".") for n in allowed)


def conflict(ix, windows, address, remark="", token="", *, partial=False):
    """Один конфликт отклоняет весь набор замен, без частичной записи совпадений."""
    try:
        intended, printed = points(address), pages(address, remark, token)
        mentioned = remark_points(remark, token)
    except IncompleteRange as exc:
        return str(exc)
    if not intended:
        intended = mentioned
    if not windows or not (intended or printed):
        return ""
    if printed:
        starts = _page_starts(ix)
        if starts is None:
            return "нарушена последовательность страниц рабочей копии"
        if starts:
            hint = single_page_hint(address, intended, printed, len(windows))
            covered = set()
            for start, count in windows:
                first, last = (bisect_right(starts, i) for i in (start, start + count - 1))
                if not first or first != last:
                    return "границы страницы PDF не подтверждены"
                if first not in printed and not hint:
                    return f"найдено другое место — стр. {first} PDF"
                covered.add(first)
            if not partial and printed - covered:
                return f"не подтверждено место правки на стр. {min(printed-covered)} PDF"
    if intended:
        headings, numbers = _headings(ix)
        seen = set()
        for start, count in windows:
            left = bisect_right(headings, start) - 1
            right = bisect_right(headings, start + count - 1)
            if left < 0:
                return "у найденной цитаты не удалось подтвердить номер пункта"
            for number in numbers[left:right]:
                if not _matches(number, intended):
                    return f"найдено другое место — п. {number}"
                seen.add(number)
        if partial:
            return ""
        for expected in sorted(intended | mentioned):
            if not any(_matches(actual, {expected}) for actual in seen):
                return f"не подтверждено место правки в п. {expected}"
    return ""
