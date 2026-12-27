"""Поиск пары величин в ведомости. Индекс и цитата остаются в исходном написании."""
from __future__ import annotations

from dataclasses import dataclass
import re

from .issue_sources import _numeric_break

_NUMBER = r"[0-9]{1,12}(?:[.,][0-9]{1,9})?"
_ITEM = r"[1-9][0-9]{0,3}(?:\.[0-9]{1,4}){1,5}"
_POINT = rf"(?:п(?:ункт)?\.?\s*)?({_ITEM})"
_QUERY = re.compile(rf"(?:{_POINT}\s+)?({_NUMBER})\s*/\s*({_NUMBER})(?:\s+{_POINT})?", re.I)
# Уравниваем разделители только в паре с единицами длины и массы.
# Номер документа, дробь, пара дат или пункт могут выглядеть так же.
_UNIT = re.compile(r"(?<![\w/])(?:п\.?[ \t]*м\.?|пог\.?[ \t]*м\.?|м)[ \t]*/[ \t]*т"
                   r"[ \t]*(?:\|[ \t]*|\n[ \t]*)?\Z", re.I)
_START = re.compile(rf"^[ \t|]*(?:п(?:ункт)?\.?[ \t]+)?({_ITEM})[.)]?(?=[ \t|\n])", re.I | re.M)
_INLINE = re.compile(rf"^[ \t]*({_ITEM})[.)]?[ \t]+[^\s|]")
_BRAND = re.compile(r"\b(?:бр|марка|тип|модель|обозначение)[ \t]*\n[ \t]*", re.I)
_OTHER = re.compile(rf"(?:\||\n)[ \t]*(?i:п\.?[ \t]*)?{_ITEM}[.)]?(?=[ \t|\n])|"
                    rf"(?<!\S){_ITEM}[.)]?[ \t]+[А-ЯЁ][а-яё]")
_NOTE = re.compile(rf"[ \t]*(?:\||\n)[ \t]*(?:справочная\s+масса\s*=|вес\s+1\s+шт\.?)"
                   rf"\s*{_NUMBER}[ \t]*т\.?(?=[ \t]*(?:[|\n]|\Z))", re.I)


def _decimal_pattern(value: str) -> str:
    return re.sub(r"[.,]", "[.,]", value)


@dataclass(frozen=True)
class Pair:
    first: str
    second: str
    point: str
    pattern: re.Pattern
    prefix: str

    def matches(self, part: str):
        for m in self.pattern.finditer(part):
            a, b = m.span()
            # Не отрезаем знак, единицу, очередной компонент или разряд.
            if (_numeric_break(part, a) or _numeric_break(part, b)
                    or re.search(r"[+−–—/-][ \t]*$", part[max(0, a-12):a])
                    or re.match(r"[-–—_]|[ \t]*(?:/|[-–—]\s*\d)", part[b:b+12])):
                continue
            unit = _UNIT.search(part[max(0, a-42):a])
            literal = m[1] == self.first and m[2] == self.second
            if not unit and (self.point or not literal):
                continue
            # Дословным совпадениям оставляем преимущество даже при иной
            # пунктуации в соседней строке. Номер позиции не преобразуем.
            mode = int(not literal)
            quote = self.row(part, a, b) if unit or self.point else None
            if self.point and not quote:
                continue
            yield mode, a, b, quote

    def row(self, text: str, a: int, b: int) -> str | None:
        """Забираем начало позиции до количества и короткое примечание в той же строке."""
        head = None
        for match in _START.finditer(text, max(0, a-640), a):
            prefix = text[max(0, match.start(1)-48):match.start(1)]
            if any(m.end() == len(prefix) for m in _BRAND.finditer(prefix)):
                continue
            head = match
        if not head or self.point and head[1] != self.point:
            return None
        middle = text[head.end():a]
        # Обозначение марки, перенесённое после «БР», остаётся частью
        # описания. Меняем только строку для проверки границ.
        check = _BRAND.sub(lambda m: m[0].strip() + " ", middle)
        if (re.search(r"\n[ \t]*\n", middle) or not re.search(r"[а-яё]{3}", middle, re.I)
                or _OTHER.search(check)
                or re.search(r"\d\s*/\s*\d", middle)
                or re.search(r"(?i)(?:^|[|\n])[ \t]*(?:итого|всего|таблица|продолжение)\b", middle)):
            return None
        # При нарушенном порядке граф не связываем данную позицию
        # с оставшимися словами из соседних физических строк.
        if _INLINE.match(text[head.start(1):a]):
            return text[head.start(1):b].strip()
        note = _NOTE.match(text, b)
        return text[head.start(1):note.end() if note else b].strip()


def parse(query: str) -> Pair | None:
    """Только самостоятельная пара, при необходимости с номером позиции. Кавычки буквальны."""
    text = query.strip()
    quoted = text[:1] + text[-1:] in ('""', '«»', '“”')
    if quoted:
        text = text[1:-1].strip()
    match = _QUERY.fullmatch(text)
    if not match or match[1] and match[4] or quoted and (match[1] or match[4]):
        return None
    left, right = match[2], match[3]
    if quoted:
        slash = re.escape(text[match.end(2):match.start(3)])
        body = f"({re.escape(left)}){slash}({re.escape(right)})"
    else:
        body = rf"({_decimal_pattern(left)})[ \t]*/[ \t]*({_decimal_pattern(right)})"
    pattern = re.compile(rf"(?<!\w){body}(?!\w)")
    return Pair(left, right, match[1] or match[4] or "", pattern, re.split("[.,]", left)[0])


def notice(query: str, quote: str) -> str:
    pair = parse(query)
    if not pair:
        return ""
    for mode, a, b, _ in pair.matches(quote):
        note = "В источнике записано " + quote[a:b] + ". Сверьте единицы и номер позиции."
        if mode:
            note = "Десятичный разделитель отличается. " + note
        if _INLINE.match(quote):
            note += " Графы могли перемешаться. Откройте оригинал."
        return note
    return ""
