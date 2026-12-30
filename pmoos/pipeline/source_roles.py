"""Дополнительные предупреждения, когда число взято у другого показателя."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Iterator

from pmoos.pipeline import source_context as sc


@dataclass(frozen=True)
class _Fact:
    kind: str
    name: str
    value: Decimal
    unit: str
    printed: str
    page: str
    table: str
    origin: str
    lines: str
    source_id: int = 0

    @property
    def address(self) -> str:
        return f"{self.origin}, {self.lines}"


_STAFF = {
    "рабочие": r"рабочи[йехм]+",
    "ИТР": r"итр|инженерно-техническ\w*\s+работник\w*",
    "МОП": r"моп|младш\w+\s+обслуживающ\w+\s+персонал\w*",
    "служащие": r"служащ\w*",
    "всего": r"всего|максимальн\w+\s+(?:численность|количество)\s+(?:работающ\w+|работник\w+|строител\w+)",
}
_SHIFT = re.compile(r"\b(?:наиболее\s+многочисленн\w+\s+смен\w*|в\s+смен[уе])\b", re.I)
_OLD = re.compile(r"\b(?:было|ранее|вместо|сниз\w*|рост|до|после|не|менее|более|от|по)\b", re.I)
_COUNT = r"(\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)"
_PERSON = re.compile(r"(?<![\d.,])" + _COUNT + r"\s*чел(?:\.|овек(?:а|у|ом)?)?(?!\w|\s*/)", re.I)
# После переноса в первой ячейке может остаться пояснение доли в скобках.
# В правой части принимаем ровно одну численность после _quantity_rows.
_SHIFT_TAIL = re.compile(r"\s*\([а-яё -]{1,48}\d{1,3}(?:[.,]\d+)?\s*%\)\s*\|\s*"
                         + _PERSON.pattern + r"\s*\|?\s*", re.I)
_AFTER = re.compile(r"(?<![\w.,/+−-])" + _COUNT + r"\s+((?:работник(?:а|ов)?\s+)?(?:ИТР|МОП)|рабочи[йех]|служащи[йех])"
                    r"(?=$|\s*[,.;)]|\s+и\s+\d+\b)", re.I)
_CODE = re.compile(r"(?<!\d)[1-9](?:[ \t]*\d{2})[ \t]*\d{3}[ \t]*\d{2}[ \t]*\d{2}[ \t]*[0-5](?!\d)")
_WASTE = re.compile(r"(?:^|«)([^«»\n|]{10,180}?)»?\s+состав(?:ит|ляют|ляет|ят)\b", re.I)
_LABEL = re.compile(r"\s*([А-ЯЁа-яёA-Za-z][А-ЯЁа-яёA-Za-z \-]{2,55}?)\s*(?:\||:|=|[—–])\s*(.+)")
_UNITS = {"m3", "kg", "t", "t_year", "kg_year", "t_period", "m3_period"}
_Item = tuple[str, str, Decimal, str, str]


def _category(label: str) -> str:
    if _OLD.search(label):
        return ""
    names = {name for name, rx in _STAFF.items() if re.search(r"\b(?:" + rx + r")\b", label, re.I)}
    if _SHIFT.search(label):
        return names.pop() + " в смену" if names in ({"рабочие"}, {"всего"}) else ""
    return names.pop() if len(names) == 1 else ""


def _people(text: str) -> Iterator[_Item]:
    start = 0
    for m in _PERSON.finditer(text):
        label = text[start:m.start()]
        start = m.end()
        if re.search(r"\d\s*[-–—]\s*$", label):
            continue
        if suffix := re.match(r"\s+в\s+(?:наиболее\s+многочисленную\s+)?смену\b", text[start:], re.I):
            label += suffix[0]
            start += suffix.end()
        name = _category(label)
        if name:
            yield "люди", name, Decimal("".join(m[1].split())), "chel", m[0]
    # «8 рабочих» в перечне, но не «8 рабочих дней» или «от 5 до 8 рабочих».
    if not (_OLD.search(text) or _SHIFT.search(text)):
        for m in _AFTER.finditer(text):
            name = _category(m[2])
            if name and not re.search(r"\d\s*[-–—]\s*$", text[:m.start()]):
                yield "люди", name, Decimal("".join(m[1].split())), "chel", m[0]


def _amounts(kind: str, name: str, text: str) -> Iterator[_Item]:
    for (number, unit), raw in sc._measures(text):
        if unit in _UNITS:
            yield kind, name, number, unit, raw


_RUNOFF = re.compile(r"\b(дождев\w*|тал(?:ый|ого|ом|ому|ым|ые|ых|ыми|ая|ой|ую))\s+"
                     r"(?:поверхностн\w+\s+)?(?:сток\w*|вод[аыеуах]*)\b", re.I)
_POLLUTANT = re.compile(r"\b(?:взвешенн\w*\s+веществ\w*|нефтепродукт\w*|хлорид\w*|сульфат\w*|"
                        r"нитрат\w*|нитрит\w*|фосфат\w*|фосфор\w*|азот\w*|бпк\d*|хпк)\b", re.I)


def _runoff(text: str) -> Iterator[_Item]:
    """В заголовке может быть вид стока, в разных частях строки — разные вещества."""
    water = substance = ""
    for cell in re.split(r",\s+(?!\d)|\s+и\s+(?=\D)|\|", text):
        labels = {m[0].casefold() for m in _POLLUTANT.finditer(cell)}
        kinds = {"дождевой сток" if m[1].casefold().startswith("дожд") else "талый сток"
                 for m in _RUNOFF.finditer(cell)}
        if len(kinds) > 1 or len(labels) > 1:
            water = substance = ""
            continue
        if kinds:
            water = next(iter(kinds))
        if labels:
            substance = next(iter(labels))
        if not water:
            continue
        name = water + (" — " + substance if substance else "")
        for (number, unit), raw in sc._measures(cell):
            if unit == "mgl":
                yield "сток", name, number, unit, raw


def _items(text: str, table_code: str, code_column: bool) -> Iterator[_Item]:
    yield from _people(text)
    if "мг" in text.casefold() and _RUNOFF.search(text):
        yield from _runoff(text)
    if m := _WASTE.search(text):
        name = " ".join(m[1].strip(" «».,:").casefold().replace("ё", "е").split())
        name = name.removeprefix("количество отходов ")
        if len(name.split()) >= 3:
            yield from _amounts("отход", name, text[m.end():])
    codes = list(_CODE.finditer(text))
    for i, m in enumerate(codes):
        if code_column or "фкко" in text.casefold() or len(m[0].split()) == 6:
            end = codes[i+1].start() if i+1 < len(codes) else len(text)
            yield from _amounts("код", "ФККО " + "".join(m[0].split()), text[m.end():end])
    if table_code and not codes and "|" in text and re.match(r"\s*итого\b", text, re.I):
        yield from _amounts("код", table_code, text)
    # Для произвольного показателя нужна точная подпись и ровно одна величина.
    if m := _LABEL.fullmatch(text):
        name = " ".join(m[1].casefold().replace("ё", "е").split())
        if (not any(len(word) > 1 for word in name.split())
                or re.search(r"\b(?:итого|всего|таблица|было|стало|количество|значение)\b", name)):
            return
        values = list(sc._measures(m[2].replace("|", " ")))
        if len(values) == 1:
            (number, unit), raw = values[0]
            if unit not in ("", "chel", "pct") and not unit.startswith("дробь/"):
                yield "подпись", name, number, unit, raw


def _facts(text: str, origin: str, page: str = "", *, source_id: int = 0) -> Iterator[_Fact]:
    """Номер строки относится к выбранной цитате. Между цитатами заголовок не переносим."""
    table = table_code = previous = ""
    code_column = False
    for i, row in enumerate(sc._quantity_rows(text), 1):
        lines = f"строка {i}"
        original = row
        if (previous.count("«") > previous.count("»") and "»" in row
                or previous.endswith("составит") and re.match(r"\s*[-–—œ]?\s*\d", row)
                or previous.endswith("%") and _SHIFT.search(previous)
                and (_PERSON.match(row) or "|" not in previous and _SHIFT_TAIL.fullmatch(row))):
            row = previous + " " + row
            lines = f"строки {i-1}–{i}"
        previous = original.strip() if row == original else ""
        if "|" not in row:
            table_code = ""
            code_column = False
        elif "фкко" in row.casefold():
            code_column = True
        elif _CODE.search(row):
            table_code = ""
        for part in re.split(r"(?:[;!?]|\.(?=\s+[А-ЯЁ]))\s*", row):
            if match := sc._PAGE.search(part):
                page = match[1]
                table = table_code = ""
            if match := sc._TABLE.search(part):
                table = match[1].casefold()
                codes = _CODE.findall(row)
                table_code = ""
                if len(codes) == 1 and "|" not in row and re.search(r"\bтаблица\b", part, re.I):
                    table_code = "ФККО " + "".join(codes[0].split())
            for item in _items(part, table_code, code_column):
                yield _Fact(*item, page, table, origin, lines, source_id)


def _evidence(sources: Iterable[dict], target_files: Iterable[str]) -> Iterator[_Fact]:
    for source_id, source in enumerate(sources, 1):
        tag = str(source.get("tag") or "")
        file = str(source.get("file") or "")
        if tag.startswith("ТОМ-АДРЕСАТ") or (file in target_files and not tag.startswith("ПРИЛОЖЕНИЕ")):
            continue
        loc = str(source.get("loc") or "")
        page = sc._PAGE.search(loc)
        # При проверке часть источников уже отфильтрована. Позиция здесь
        # не обязана совпадать с порядком в исходной карточке.
        n = sc.source_number(source.get("n"))
        address = ", ".join(filter(None, (f"цитата [{n}]" if n else "цитата", file, loc)))
        yield from _facts(source.get("snippet") or source.get("text") or "", address,
                          page[1] if page else "", source_id=source_id)


def _warning(claim: _Fact, facts: list[_Fact]) -> str:
    relevant = [f for f in facts if f.kind == claim.kind and f.unit == claim.unit
                and (not claim.page or claim.page == f.page)
                and (not claim.table or claim.table == f.table or (claim.kind == "сток" and not f.table))]
    same = [f for f in relevant if f.name == claim.name]
    candidates = [f for f in relevant if f.value == claim.value]
    if not candidates:
        return ""  # Проверка самого числа и его единицы остаётся в check_values.
    if claim.kind == "сток":
        def compatible(f):
            a, _, b = claim.name.partition(" — ")
            c, _, d = f.name.partition(" — ")
            return a == c and (not b or not d or b[:6] == d[:6])
        if any(compatible(f) for f in candidates):
            return ""
    values = {f.value: f for f in same}
    if len(values) > 1:
        first, second = list(values.values())[:2]
        return (f"{claim.address}. Для «{claim.name}» указаны разные значения "
                f"{first.printed} ({first.address}) и {second.printed} ({second.address}). Уточните источник.")
    if claim.value in values or not same and claim.kind not in ("люди", "сток"):
        return ""
    if claim.kind == "подпись":
        scopes = {(f.source_id, f.page, f.table) for f in same}
        candidates = [f for f in candidates if (f.source_id, f.page, f.table) in scopes]
        if not candidates:
            return ""
        same = [f for f in same if f.source_id == candidates[0].source_id and f.page == candidates[0].page
                and f.table == candidates[0].table]
    other = candidates[0]
    detail = f" Для «{claim.name}» указано {same[0].printed} ({same[0].address})." if same else ""
    return (f"{claim.address}. Проверьте «{claim.name}». В цитате значение {claim.printed} "
            f"указано для «{other.name}» ({other.address}).{detail}")


def diagnose(sources: Iterable[dict], answer: str | None, correction: str | None, shall: str | None,
             volume_edits: dict, target_files: Iterable[str] = (), remark: str = "") -> list[str]:
    """Только дополнительные предупреждения. Текст замечания не служит доказательством."""
    facts = list(_evidence(sources, target_files))
    if not facts:
        return []
    fields = [("Ответ", answer), ("Суть правки", correction), ("Стало", shall)]
    fields.extend((f"Том {key}", e.get("edit_shall", "")) for key, e in (volume_edits or {}).items())
    issues = []
    seen = set()
    for label, text in fields:
        if text and text not in seen:
            seen.add(text)
            for claim in _facts(text, label):
                if message := _warning(claim, facts):
                    issues.append(message)
    return list(dict.fromkeys(issues))
