"""Проверка дат, которые исчезают при исключении служебных номеров из чисел."""
from __future__ import annotations

import re
from datetime import date
from .source_designations import mask_designations
from .source_publications import check_publications, publication_text

_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DAY = re.compile(r"(?<![\w./-])(?:(?P<d>\d{1,2})(?:\.(?P<m>\d{1,2})\.|\s+(?P<name>"
                  + "|".join(_MONTHS) + r")\s+)(?P<y>(?:19|20)\d{2})|"
                  r"(?P<year>(?:19|20)\d{2})-(?P<month>\d{1,2})-(?P<day>\d{1,2}))(?!\d|[-./]\d)", re.I)
_YEAR = re.compile(r"(?<![\w./–—-])((?:19|20)\d{2})(?:\s+год(?:у|а|ом|е)?\b|\s*г\.)", re.I)
_DOCUMENT = re.compile(
    r"\b(акт(?:а|ом|е|у|ы|ов)?|протокол(?:а|ом|е|у|ы|ов)?|справк(?:а|и|у|е|ами|ах|ам|ой)|справок|"
    r"заключени[еяию]|договор(?:а|ом|е|у)?|постановлени[еяию]|приказ(?:а|ом|е|у)?|"
    r"письм[оаеу]|письмом|запрос(?:а|ом|е|у)?|распоряжени[еяюи]|закон(?:а|ом|е|у)?)\b", re.I)
_FROM = re.compile(r"(?:\bот|\bдатирован(?:а|о|ы)?|[,–—:(])\s*$", re.I)
_NO = re.compile(r"(?:№|(?<!\w)N\.?)\s*([\w/-]+(?:\.[\w/-]+)*)", re.I)
_MORE = re.compile(r"\s*(?:,|и\b)\s*(?:№|N\.?)?\s*((?=[\w/-]*\d)[\w/-]+(?:\.[\w/-]+)*)", re.I)


def _numbers(s, first):
    yield first[1].casefold()
    offset = first.end()
    while m := _MORE.match(s, offset):
        yield m[1].casefold()
        offset = m.end()


_EVENT = re.compile(r"\b(изыскани\w*|исследовани\w*|работ(?:[ыауе]|ами|ах)?|проверк\w*|измерени\w*|"
                    r"прогноз\w*|цен(?:ы|ах|ам)|расч[её]тн\w*\s+срок)\b", re.I)


def _event(prefix, suffix):
    phrase = re.split(r"[\n;|!?…]|\.\s+(?=[А-ЯЁ])", prefix)[-1]
    after = re.split(r"[\n;|!?…,]|\.\s+", suffix)[0]
    if not _EVENT.search(phrase) and _EVENT.search(after):
        phrase = after
    elif re.match(r"\s+(?:нач|заверш|оконч)", after, re.I):
        phrase += " " + after
    matches = list(_EVENT.finditer(phrase))
    if not matches:
        return ""
    tail = phrase[matches[-1].end():]
    if _DOCUMENT.search(tail):
        return ""
    kind = matches[-1][1].casefold()[:3]
    phases = list(re.finditer(r"\b(начал|начат|начин|оконч|заверш)", phrase, re.I))
    if phases and phases[-1][1].casefold().startswith("нач"):
        kind += "-начало"
    elif phases:
        kind += "-окончание"
    return kind


def _years(text):
    # Полная дата уже проверяется вместе с её документом. Не считать год второй датой.
    full = {m.span("y") for m in _DAY.finditer(text) if m["y"]}
    for m in _YEAR.finditer(text):
        if m.span(1) not in full:
            yield m[1], _event(text[max(0, m.start()-115):m.start()], text[m.end():m.end()+75])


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
            if len(kinds) > 1 and kinds[-2][1].casefold().startswith("запрос") and re.search(
                    r"\b(?:на\b|выдач|предоставлени|получени|подготовк)", fragment[kinds[-2].end():kinds[-1].start()], re.I):
                kinds = kinds[:-1]
                fragment = fragment[:kinds[-1].end()]
            if kinds:
                tail = _FROM.sub("", fragment[kinds[-1].end():])
                if not re.search(r"\b(?:письм\w*|от|или)\b", tail, re.I):
                    kind = kinds[-1][1].casefold()[:3]
                    if kinds[-1][1].casefold().startswith("закон"):
                        kind = "закон"
                    if kind == "пос" and re.search(r"правительств[ао]\s+(?:РФ|Российской Федерации)\b", tail, re.I):
                        kind = "ппрф"
                    if kind == "рас" and re.search(r"правительств[ао]\s+(?:РФ|Российской Федерации)\b", tail, re.I):
                        kind = "рпрф"
                    suffix = re.sub(r"^\s*(?:года\b|г\.)?\s*", "", text[match.end():], flags=re.I)
                    if record := _NO.search(tail):
                        numbers = _numbers(tail, record)
                    elif record := _NO.match(suffix):
                        numbers = _numbers(suffix, record)
        if not kind and (event := _event(prefix, text[match.end():match.end()+75])):
            kind = "событие-" + event
        for number in numbers:
            yield kind, number, day.strftime("%d.%m.%Y"), True


def check_dates(snippets: list[str], text: str, *, remark: str = "") -> list[str]:
    """Документ и дата должны встречаться вместе, годы нормативов не служат датой работ."""
    messages = check_publications(snippets, text, remark)
    text = mask_designations(publication_text(text))
    claims = list(_days(text))
    years = list(_years(text))
    if not claims and not years:
        return list(dict.fromkeys(messages))
    snippets = [mask_designations(publication_text(s)) for s in snippets]
    evidence = {(kind, num, day) for s in snippets for kind, num, day, valid in _days(s) if valid}
    named = {"акт": "акта", "про": "протокола", "спр": "справки", "зак": "заключения", "дог": "договора",
             "ппрф": "постановления Правительства РФ", "пос": "постановления", "при": "приказа",
             "пис": "письма", "зап": "запроса", "закон": "закона", "рас": "распоряжения",
             "рпрф": "распоряжения Правительства РФ"}
    for kind, num, day, valid in claims:
        if not valid:
            messages.append(f"Проверьте календарную дату {day}.")
        elif not any(d == day for _, _, d in evidence):
            messages.append(f"Дата {day} не найдена в выбранных выдержках.")
        elif kind and not any(k == kind and d == day and (not num or n == num) for k, n, d in evidence):
            others = sorted({d for k, n, d in evidence if k == kind and (not num or n == num)})
            hint = " Другие даты в выдержках — " + ", ".join(others[:3]) + "." if others else ""
            label = named.get(kind, "события") + (" №" + num if num else "")
            messages.append(f"Не подтверждена дата {label} {day}." + hint)
    if years:
        supported = {item for s in snippets for item in _years(s)}
        supported.update((day[-4:], k.removeprefix("событие-")) for k, _, day in evidence
                         if not k or k.startswith("событие-"))
        for year, role in years:
            if not any(y == year and (not role or role == found) for y, found in supported):
                messages.append(f"Проверьте {year} год по выдержке с указанием года события.")
    return list(dict.fromkeys(messages))
