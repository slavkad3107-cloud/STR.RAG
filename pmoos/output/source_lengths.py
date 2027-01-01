"""Поиск длины в метрах и километрах по точному значению с сохранением цитаты."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext
import re

from .issue_sources import _numeric_break

_GAP = r"[ \t\u00a0\u202f]*"
_REQUEST = re.compile(rf"([0-9]{{1,12}}(?:[.,][0-9]{{1,9}})?){_GAP}(к?м)?", re.I)
_BEFORE = re.compile(
    r"(?:[+\-−±/№#×]|\d\s*[–—]|\d[.,]\s*|\d\s+|\b(?:п|пп|табл|рис|разд|ст|прил)\.?"
    r"|\b(?:пункт|таблица|рисунок|раздел|приложение|марка|номер|код|позиция|гост|снип|сп|поз\.))\s*$",
    re.I,
)
_AFTER = re.compile(
    r"(?:\w|[.,]\d|\.?\s*[/\\⁄]|[ \t\u00a0\u202f]*(?:[−–—+-][ \t]*\d|[23]\b(?![,.]\d))"
    r"|[ \t]*\r?\n[ \t]*[23](?=[ \t]*(?:\r?\n|$|/))"
    r"|\s*(?:[\^·×*%⁻⁺²³]|(?:\.\s*)?(?:кв\.|куб\.|кубическ\w*|квадратн\w*)|\b(?:кажд(?:ый|ую|ые)|в(?:\s+течение)?|на|за)\s+(?:\d+(?:[,.]\d+)?\s*)?"
    r"(?:к?м|секунд\w*|минут\w*|час\w*|сут\w*|день|смен\w*|недел\w*"
    r"|месяц\w*|квартал\w*|год\w*|с|мин|ч|мес)\b))",
    re.I,
)
_CELL_ID = re.compile(
    r"(?:п\.?|пункт|поз\.?|позиция|код|номер|№|марка|табл\.?|таблица|№\s*п/п|цена|сумма|ставка|тариф|дата|стоимость|гост|сп|снип)",
    re.I,
)
_NEXT_CELL = re.compile(rf"{_GAP}\|([^|\r\n]*)")
_NEXT_UNIT = re.compile(
    r"(?:[кмс]?м(?:[²³23]|\s+(?:в|за|на)\s+.*)?|(?:кв|куб)\.?\s*м"
    r"|кг|шт|компл|ед|т|л|га|ч|%|‰|руб|₽|тыс\.?\s*руб)\.?(?:\s*/.*)?", re.I
)
# Табличный номер 2/3 между количеством предыдущей строки и названием
# следующей работы не является показателем степени при единице длины.
_FOLLOWING_ROW = re.compile(
    rf"{_GAP}\r?\n{_GAP}[23]{_GAP}\r?\n{_GAP}[А-ЯЁа-яё][^\r\n|]{{2,200}}\r?\n"
    rf"{_GAP}(?:шт\.?|к?м|кг|т|компл\.?){_GAP}\r?\n{_GAP}\d"
)
_NEXT_NUMBER = re.compile(rf"{_GAP}\r?\n{_GAP}[+−-]?\d")
_REF = r"\b(?:пункт|п\.|раздел|таблица|табл\.)\s*\d+(?:\.\d+)*(?![\w]|[.,]\d)"
_SCOPED = re.compile(rf"({_REF})[\s,:]+(\d+(?:[.,]\d+)?\s*к?м)", re.I)
_NEXT_ENTRY = re.compile(_REF + r"|\n[ \t]*(?:\r?\n|\d+(?:\.\d+){2,}[.)]?\s)", re.I)
_NUMBERED = re.compile(rf"{_REF}\s+$", re.I)


def _unambiguous(text, a, b):
    """Номер или цена слева от графы «м» не являются количеством справа."""
    if "|" not in text[a:b]:
        return True
    before = text[text.rfind("\n", 0, a) + 1 : a].rstrip().removesuffix("|").split("|")[-1].strip()
    after = _NEXT_CELL.match(text, b)
    next_cell = after[1].strip() if after else ""
    if _NEXT_UNIT.fullmatch(next_cell):
        return False
    return not (text[a].isdigit() and (_CELL_ID.fullmatch(before) or re.match(r"[+−-]?\d", next_cell)))


# У одной графы единиц бывает целый ряд длин по нескольким участкам.
# Подпись величины и только целые десятичные ячейки отделяют ряд от номеров пунктов.
_DECIMAL = r"[0-9]{1,12}[.,][0-9]{1,9}"
_COLUMNS = tuple(
    re.compile(
        rf"\b(?:протяж[её]нность|длина|ширина|глубина|высота|расстояние)"
        rf"{sep}(к?м)((?:{sep}{_DECIMAL}){{2,40}})(?=[ \t]*\r?$)",
        re.I | re.M,
    )
    for sep in (r"[ \t]*\|[ \t]*", r"[ \t]*\r?\n[ \t]*", r"[ \t]+")
)


# В извлечённых таблицах встречается одна ячейка «Длина участка, м»
# и одно значение после неё. Перенос «участ- / ка» остаётся частью цитаты.
_SPACE = r"[ \t\u00a0\u202f]+"
_CAPTION = re.compile(
    rf"^{_GAP}(?:\|{_GAP})?(?:протяж[её]нность|длина)"
    rf"(?:{_SPACE}участ(?:[-\u00ad\u2010\u2011]{_GAP}\r?\n{_GAP})?ка)?{_GAP},{_GAP}"
    rf"(к?м)(?:{_SPACE}|{_GAP}\r?\n{_GAP}|{_GAP}\|{_GAP})"
    rf"([0-9]{{1,12}}(?:[.,][0-9]{{1,9}})?){_GAP}(?:\|{_GAP})?\r?$",
    re.I | re.M,
)
_STATION = re.compile(
    r"\b(?:[пp]\.?[ \t\u00a0]*[кk]\.?|пикет\w*|километраж\w*|километровая отметка|километровый знак|километр|км\s+автодороги|модель)"
    r"(?:\s+(?:начала|конца|дороги|участка|автодороги|трассы)){0,2}(?:\s*[,|]\s*к?м)?\s*[:=,№]?\s*$",
    re.I,
)
_AUXILIARY = re.compile(
    r"\b(?:дата(?:\s+(?:съ[её]мки|составления|выпуска|выдачи|начала|окончания|изменения))?"
    r"|шифр|код|номер|статья|пункт|цена\s+за\s+1|(?:цена|стоимость|тариф)(?:\s*,\s*(?:тыс\.?\s*)?(?:руб\.?|₽)(?:/м)?)?)"
    r"\s*[:=№.]?\s*$", re.I,
)
_TITLE_UNIT = re.compile(
    r"\b(?:протяж[её]нность|длина|ширина|высота|глубина|расстояние|площадь|объ[её]м)"
    r"(?:\s+(?:участ(?:[-\u00ad\u2010-\u2015\u2212]\s*\n\s*)?ка|дороги|трассы|трубопровода|автодороги))?"
    r"\s*(?:,|\()\s*([кмс]?м(?:[²³23]|\s*/\s*[а-яё]+)?|(?:кв|куб)\.?\s*м|руб)\b"
    r"(?:\s*\))?[ \t]*[:.]?([ \t\d.,|]*)$",
    re.I,
)


def _other_field(text, a, b):
    """Исключаем километраж, номера и подписи, противоречащие единице в ячейке."""
    left = text[max(0, a - 120) : a].rstrip().removesuffix("|").rstrip()
    label = re.split(r"[|\n]", left)[-1].strip().rstrip(":=.").strip()
    if _STATION.search(left) or _AUXILIARY.search(left) or _CELL_ID.fullmatch(label) or label.lower() == "год":
        return True
    if title := _TITLE_UNIT.search(left):
        # Если единица продублирована, она должна совпасть с заголовком.
        mark = re.search("к?м", text[a:b], re.I)
        return bool(title[2].strip() or (mark and mark[0].lower() != title[1].lower()))
    km = re.search(r"\bкм[.:]?\s*$", left, re.I)
    return bool(km and not left[:km.start()].rstrip()[-1:].isdigit())


def _trim(value: str) -> str:
    """Конечные нули имеют значение в целой части числа."""
    integer, _, tail = value.replace(",", ".").partition(".")
    return (integer + "." + tail.rstrip("0")).rstrip(".")


@dataclass(frozen=True)
class _Form:
    value: str
    unit: str
    inline: re.Pattern
    cells: re.Pattern

    def possible(self, text: str):
        return self.value in text or ("." in self.value and self.value.replace(".", ",") in text)

    def accepts(self, value: str, unit: str):
        return (not self.unit or self.unit == unit.lower()) and self.value == _trim(value)

    def _measurements(self, text: str):
        for hit in self.inline.finditer(text):
            a, b = hit.span()
            left = text[max(0, a - 56) : a]
            if (
                _numeric_break(text, a)
                or _numeric_break(text, b)
                or (_BEFORE.search(left) and not _NUMBERED.search(left))
                or _AFTER.match(text, b)
                or "\n" in hit[0]
                and (_NEXT_NUMBER.match(text, b) or "|" in text[text.rfind("\n", 0, a) + 1 : a])
            ):
                continue
            yield a, b
        for row in _CAPTION.finditer(text):
            if not self.accepts(row[2], row[1]):
                continue
            if (_AFTER.match(text, row.end(2)) or _NEXT_NUMBER.match(text, row.end())) and not (
                _FOLLOWING_ROW.match(text, row.end(2))
            ):
                continue
            following = text[row.end() : row.end() + 80].lstrip("\r\n").partition("\n")[0].strip()
            if _NEXT_UNIT.fullmatch(following.strip("|").strip()):
                continue
            yield row.start(1), row.end(2)
        for row in (m for pattern in _COLUMNS for m in pattern.finditer(text)):
            if (self.unit and self.unit != row[1].lower()) or _AFTER.match(text, row.end()):
                continue
            for hit in re.finditer(_DECIMAL, row[2]):
                if _trim(hit[0]) == self.value:
                    yield row.start(1), row.start(2) + hit.end()
        # В извлечённой из PDF таблице единица может предшествовать количеству.
        # Берём только соседние ячейки одной строки либо две строки без иных полей.
        for hit in self.cells.finditer(text):
            a, b = hit.span(hit.lastindex)
            if _AFTER.match(text, b) and not (
                text[a].lower() in ("м", "к") and _FOLLOWING_ROW.match(text, b)
            ):
                continue
            if _unambiguous(text, a, b):
                yield a, b


def _form(number: str, unit: str) -> _Form:
    base, _, fraction = number.partition(".")
    if fraction:
        value = rf"{base}[.,]{fraction}0{{0,{9-len(fraction)}}}"
    else:
        value = rf"{base}(?:[.,]0{{1,9}})?"
    mark = unit or "к?м"
    inline = re.compile(rf"(?<!\w){value}{_GAP}(?:{mark}|\r?\n{_GAP}{mark}(?=[.;:]?{_GAP}\r?$))", re.I | re.M)
    sep = rf"{_GAP}\|{_GAP}"
    cells = re.compile(
        rf"(?:^|(?<=\|)){_GAP}({mark}{sep}{value}|{value}{sep}{mark})(?={_GAP}(?:\||\r?$))"
        rf"|^{_GAP}({mark}{_GAP}\r?\n{_GAP}{value})(?={_GAP}\r?$)",
        re.M | re.I,
    )
    return _Form(number, unit, inline, cells)


@dataclass(frozen=True)
class Length:
    value: str
    unit: str
    forms: tuple[_Form, ...]
    reference: re.Pattern | None = None

    @property
    def explicit(self):
        return bool(self.unit)

    def possible(self, text: str):
        return any(form.possible(text) for form in self.forms)

    def accepts(self, value: str, unit: str):
        return any(form.accepts(value, unit) for form in self.forms)

    def _measurements(self, text: str):
        for rank, form in enumerate(self.forms):
            if form.possible(text):
                for a, b in form._measurements(text):
                    if not _other_field(text, a, b):
                        yield a, b, rank

    def spans(self, text: str):
        for a, b, _ in self.ranked(text):
            yield a, b

    def ranked(self, text: str):
        """При равном контексте показываем единицу из запроса раньше пересчитанной."""
        if not self.reference:
            yield from self._measurements(text)
            return
        # Номер пункта остаётся буквальным, варианты десятичного разделителя
        # допустимы только внутри длины и только до следующей записи.
        for ref in self.reference.finditer(text):
            boundary = _NEXT_ENTRY.search(text, ref.end())
            end = boundary.start() if boundary else len(text)
            for _, b, rank in self._measurements(text[ref.end() : end]):
                if ref.end() + b - ref.start() <= 450:
                    yield ref.start(), ref.end() + b, rank


def parse(query: str) -> Length | None:
    query = query.strip()
    scoped = _SCOPED.fullmatch(query)
    m = _REQUEST.fullmatch(scoped[2] if scoped else query)
    if not m:
        return None
    number, unit = m.groups()
    if not unit and not re.search(r"[.,]", number):
        return None
    number, unit = _trim(number), (unit or "").lower()
    forms = [_form(number, unit)]
    # Без явно заданной единицы не приписываем числу метры или километры.
    # Не превращаем коды с лидирующими нулями в другое число.
    if unit and not re.match(r"0\d", number):
        with localcontext() as ctx:
            ctx.prec = 28
            equivalent = _trim(format(Decimal(number).scaleb(3 if unit == "км" else -3), "f"))
        if _REQUEST.fullmatch(equivalent):
            forms.append(_form(equivalent, "м" if unit == "км" else "км"))
    ref = None
    if scoped:
        # В сокращениях после точки часто нет пробела. Не меняем ни
        # обозначение, ни точки внутри самого адреса.
        label, identifier = re.split(r"\s*(?=\d)", scoped[1], maxsplit=1)
        ref = re.compile(rf"\b{re.escape(label)}{_GAP}{re.escape(identifier)}(?!\w|[.,]\d)", re.I)
    return Length(number, unit, tuple(forms), ref)
