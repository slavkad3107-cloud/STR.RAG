"""Просмотр числа после знака. Знак не интерпретируется как часть величины."""

from __future__ import annotations

import re
from typing import Iterator


def valid(value: str) -> bool:
    return isinstance(value, str) and 0 < len(value) <= 32 and bool(
        re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", value))


_SIGNS = r"[-+−±–—]"
_LEFT = re.compile(r"(?:\d[.,]?\s*|[-+−±–—/]\s*|\d\s*[EeЕе]\s*)$")
_RIGHT = re.compile(
    r"[\w/]|[-−–—]\w|[ \t\u00a0\u202f]+\d|"
    r"\s*(?:[.,]\s*\d|(?:…|\.{2,}|[/+−±–—×·*xх-])\s*\d|[EeЕе]\s*[+−-]?\s*(?:\d|\Z))"
)
# В расчётах встречается запись «T = 1 - 835.000 авт/сут». Выводим
# обе стороны только с названием переменной и единицей в той же строке.
_ASSIGNED = re.compile(r"\b[A-Za-zА-Яа-яЁё][ \t]*=[ \t]*\d+[ \t]+$")


def _complete(prefix: str, suffix: str) -> bool:
    if _RIGHT.match(suffix):
        return False
    if not _LEFT.search(prefix):
        return True
    # Разные ячейки таблицы могут быть разделены переводом строки.
    if re.search(r"(?:^|\n)[ \t]*\d+[.,]\d+[ \t]*\n\s*\Z", prefix):
        return True
    return bool(_ASSIGNED.search(prefix) and re.match(r"[ \t]+[^\W\d_]+/[^\W\d_]+", suffix))


def spans(text: str, value: str) -> Iterator[tuple[int, int, int]]:
    """Знак всегда входит в окно. Отдельная величина из него не извлекается."""
    if not valid(value):
        return
    for m in re.finditer(_SIGNS + r"(?=\s)[^\S\r\n]*(?:\r?\n[^\S\r\n]*)?" + re.escape(value), text):
        a, b = m.span()
        if _complete(text[max(0, a-80):a], text[b:b+80]):
            yield 0, a, b


def cut_at_edge(text, a, b, pl, neighbors):
    """Ищем в перекрытии того же листа продолжение записи за обрывом.

    Длина перекрытия зависит от разбиения индекса. Достаточно совпадения
    от знака до конца числа. На другие страницы этот вывод не переносится.
    """
    for step in (-1, 1):
        other, loc = neighbors.get(pl["chunk_index"] + step, ("", None))
        if not other or loc != pl.get("loc"):
            continue
        if step > 0 and text[b:].strip() and not re.fullmatch(r"[\s.,+−-]+", text[b:]):
            continue
        if step < 0 and text[:a].strip():
            continue
        # В соседнем фрагменте PDF возможен другой набор пробелов.
        # Одного совпадения цифр недостаточно. Ищем тот же знак и стык.
        mark = re.escape(text[a]) + r"\s+" + re.escape(text[a+1:b].strip())
        for found in re.finditer(mark, other):
            i, end = found.span()
            other_left = other[max(0, i-80):i]
            other_right = other[end:end+80]
            if step > 0:
                x = " ".join(text[:a].split())
                y = " ".join(other_left.split())
                match = x.endswith(y) or y.endswith(x)
            else:
                x = " ".join(text[b:].split())
                y = " ".join(other_right.split())
                match = x.startswith(y) or y.startswith(x)
            if match and not _complete(other_left, other_right):
                return True
    return False


def stacked_window(text: str, a: int, b: int) -> str | None:
    """Выгрузка ячеек столбиком. Прочерк может стоять в другой графе."""
    if "\n" not in text[:a] or text[text.rfind("\n", 0, a)+1:a].strip():
        return None
    # При свёртке пробелов числовой код сливается с предыдущим значением.
    # Начинаем с названия и сохраняем исходный срез, включая прочерк.
    start = max(0, a-160)
    line = re.compile(r"(?m)^[ \t]*(?:\d+[ \t]+)?([^\W\d_][^\n]*)")
    labels = list(line.finditer(text, start, a))
    if not labels:
        return None
    first = labels[-1]
    if len(labels) >= 2 and len(first[1].strip()) < 12:
        first = labels[-2]
    next_line = line.search(text, b, b+160)
    if not next_line:
        # В конце фрагмента возможен только код следующей строки.
        return text[first.start(1):].strip() if re.fullmatch(r"\s*\d{0,8}\s*", text[b:]) else None
    end = text.find("\n", next_line.start())
    return text[first.start(1):end if end >= 0 else len(text)].strip()
