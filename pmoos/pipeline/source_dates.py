"""Проверка дат, которые исчезают при исключении служебных номеров из чисел."""
from __future__ import annotations

import re
from datetime import date
from .source_designations import mask_designations

_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DAY = re.compile(r"(?<![\w./-])(?:(?P<d>\d{1,2})(?:\.(?P<m>\d{1,2})\.|\s+(?P<name>"
                  + "|".join(_MONTHS) + r")\s+)(?P<y>(?:19|20)\d{2})|"
                  r"(?P<year>(?:19|20)\d{2})-(?P<month>\d{1,2})-(?P<day>\d{1,2}))(?!\d|[-./]\d)", re.I)
_YEAR = re.compile(r"(?<![\w./–—-])((?:19|20)\d{2})(?:\s+год(?:у|а|ом|е)?\b|\s*г\.)", re.I)
_DOCUMENT = re.compile(
    r"\b(акт(?:а|ом|е|у|ы|ов)?|протокол(?:а|ом|е|у|ы|ов)?|справк(?:а|и|у|е|ами|ах|ам|ой)|справок|"
    r"заключени[еяию]|договор(?:а|ом|е|у)?|постановлени[еяию]|приказ(?:а|ом|е|у)?)\b", re.I)
_FROM = re.compile(r"\bот\s*$", re.I)
_NO = re.compile(r"(?:№|(?<!\w)N\.?)\s*([\w/-]+(?:\.[\w/-]+)*)", re.I)
_MORE = re.compile(r"\s*(?:,|и\b)\s*(?:№|N\.?)?\s*((?=[\w/-]*\d)[\w/-]+(?:\.[\w/-]+)*)", re.I)


def _numbers(s, first):
    yield first[1].casefold()
    offset = first.end()
    while m := _MORE.match(s, offset):
        yield m[1].casefold()
        offset = m.end()


def _days(text):
    for match in _DAY.finditer(text):
        try:
            if match["year"]:
                day = date(int(match["year"]), int(match["month"]), int(match["day"]))
            else:
                month = int(match["m"]) if match["m"] else _MONTHS.index(match["name"].lower()) + 1
                day = date(int(match["y"]), month, int(match["d"]))
        except ValueError:
            yield "", "", match[0], False
            continue
        prefix = text[max(0, match.start()-120):match.start()]
        kind, numbers = "", [""]
        if _FROM.search(prefix):
            fragment = re.split(r"[\n;|!?…]|\.\s+(?=[А-ЯЁ])", prefix)[-1]
            kinds = list(_DOCUMENT.finditer(fragment))
            if kinds:
                tail = _FROM.sub("", fragment[kinds[-1].end():])
                if not re.search(r"\b(?:письм\w*|от|или)\b", tail, re.I):
                    kind = kinds[-1][1].casefold()[:3]
                    if kind == "пос" and re.search(r"правительств[ао]\s+(?:РФ|Российской Федерации)\b", tail, re.I):
                        kind = "ппрф"
                    suffix = re.sub(r"^\s*(?:года\b|г\.)?\s*", "", text[match.end():], flags=re.I)
                    if record := _NO.search(tail):
                        numbers = _numbers(tail, record)
                    elif record := _NO.match(suffix):
                        numbers = _numbers(suffix, record)
        for number in numbers:
            yield kind, number, day.strftime("%d.%m.%Y"), True


def check_dates(snippets: list[str], text: str) -> list[str]:
    """Документ и дата должны встречаться вместе, годы нормативов не служат датой работ."""
    text = mask_designations(text)
    claims = list(_days(text))
    years = _YEAR.findall(text)
    if not claims and not years:
        return []
    snippets = [mask_designations(s) for s in snippets]
    evidence = {(kind, num, day) for s in snippets for kind, num, day, valid in _days(s) if valid}
    named = {"акт": "акта", "про": "протокола", "спр": "справки", "зак": "заключения", "дог": "договора",
             "ппрф": "постановления Правительства РФ", "пос": "постановления", "при": "приказа"}
    messages = []
    for kind, num, day, valid in claims:
        if not valid:
            messages.append(f"Проверьте календарную дату {day}.")
        elif not any(d == day for _, _, d in evidence):
            messages.append(f"Дата {day} не найдена в выбранных выдержках.")
        elif kind and not any(k == kind and d == day and (not num or n == num) for k, n, d in evidence):
            others = sorted({d for k, n, d in evidence if k == kind and (not num or n == num)})
            hint = " Другие даты в выдержках — " + ", ".join(others[:3]) + "." if others else ""
            label = named[kind] + (" №" + num if num else "")
            messages.append(f"Не подтверждена дата {label} {day}." + hint)
    if years:
        supported = {year for s in snippets for year in _YEAR.findall(s)}
        supported.update(day[-4:] for _, _, day in evidence)
        for year in years:
            if year not in supported:
                messages.append(f"Проверьте {year} год по выдержке с указанием года события.")
    return list(dict.fromkeys(messages))
