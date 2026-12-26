"""Пусковые комплексы, пикеты и длины трассы в выбранных выдержках."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from unicodedata import normalize

_ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
_INDEX = r"(?:\d{1,3}|[IVX]{1,4}|[Ⅰ-Ⅻ])(?!\w|[.,]\d|\s*\+)"
_PHASE = r"пусков(?:ой|ого|ому|ом|ым)\s+комплекс(?:а|е|у|ом)?"
_IDS = re.compile(
    rf"\b(?:ПК\s*(?P<picket>\d{{1,5}}\s*\+\s*\d{{1,3}}(?:[.,]\d+)?)(?!\w|[.,]\d)"
    rf"|(?:ПК|{_PHASE})\s*№?\s*(?P<after>{_INDEX})"
    rf"|(?P<before>{_INDEX})(?:\s*[-–—‑]\s*(?:й|о?го|му|ом|ым))?\s+{_PHASE}\b"
    r"|ВР\s*(?P<book>\d{1,4})(?!\w|[.,]\d|\s*\+))", re.I)
_AMOUNT = (r"(?P<n>(?:[+−-][ \t]*)?(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)(?:[.,]\d+)?)"
           r"[ \t]*(?P<u>к?м)(?!\w|\s*(?:[/^²³·*]|[23]\b))")
_MEASURE = re.compile(r"(?<![\w+−-])(?<!\d[.,])" + _AMOUNT, re.I)
_SUBJECT = (r"\b(?:длин(?:[аыу]|ой)|протяж[её]нност(?:ь[ю]?|и))\b"
            r"(?:[ \t]+(?:(?:реконструируемой|проектируемой)\s+)?(?:трассы|участка|автодороги|(?:автомобильной\s+)?дороги))?")
_BEFORE = re.compile(_SUBJECT + r"(?:\s*(?:\|\s*значение|для|по проекту|по))?"
                     r"(?:\s+(?:данным проекта|проекту))?(?:\s+(?:состав(?:ляет|ила|ит)|равна|принята равной))?"
                     r"[\s:–—=]*$", re.I)
_AFTER = re.compile(r"[ \t:–—=]*(?:составляет\s+)?" + _SUBJECT + r"(?=\s*(?:$|[.,;()]))", re.I)
_SHORT = re.compile(r"[\s.:–—=(]*(?:это|по проекту принято)?\s*$", re.I)
_SUFFIX = re.compile(r"[ \t]*(?:для|по|относится к|[|(–—-])[ \t]*$", re.I)
_PARENS = re.compile(r"\([^()\n]{1,160}\)")
_POST = re.compile(r"\s*(?:\([^()\n]{1,160}\)\s*){0,3}(?:(?:[.,]\s*см\.?\s+|по\s+)[^\n;]{1,70})?", re.I)
_OTHER = re.compile(r"\b(?:мост\w*|кабел\w*|труб[аыу]|объезд\w*|тротуар\w*|туннел\w*|тоннел\w*|освещени\w*)"
                    r"(?:\s+(?:связи|дороги))?[.:]?\s*$", re.I)
_NEGATION = re.compile(r"\b(?:не\s+(?:принят\w*|предусмотрен\w*|подтвержден\w*|утвержден\w*)|"
                       r"отклонен\w*|отклонён\w*)\s*$", re.I)
_ALSO = re.compile(r"[ \t]*\([ \t]*" + _AMOUNT + r"\s*\)", re.I)


def _identifiers(text):
    from .volumes import _UNIT_AFTER_RX
    for m in _IDS.finditer(text):
        if not m["before"] and _UNIT_AFTER_RX.match(text[m.end():m.end()+32]):
            continue  # «у ПК 2 м» не задаёт номер комплекса
        if m["picket"]:
            value = "ПК " + "".join(m["picket"].split()).replace(",", ".")
        elif m["book"]:
            value = "ВР" + m["book"]
        else:
            raw = normalize("NFKC", m["before"] or m["after"]).upper()
            if not raw.isdigit() and raw not in _ROMAN:
                continue
            value = "ПК " + (raw if raw.isdigit() else str(_ROMAN.index(raw)+1))
        yield m, value


def _erase(text, spans):
    out = list(text)
    for left, right in spans:
        out[left:right] = " " * (right-left)
    return "".join(out)


def mask_ids(text):
    """Номер комплекса, ведомость или пикет не подтверждают произвольное число."""
    return _erase(text, [m.span() for m, _ in _identifiers(text)])


def _metres(m):
    raw = "".join(m["n"].split()).replace(",", ".").replace("−", "-")
    # Через показатель степени, без округления текущим контекстом Decimal.
    return Decimal(raw + ("e3" if m["u"].lower() == "км" else ""))


def _stage(value):
    return value.startswith("ПК ") and "+" not in value


@dataclass(frozen=True)
class _Length:
    stage: str
    metres: Decimal
    page: str
    table: str


def _at(pattern, text, pos):
    last = None
    for last in pattern.finditer(text, 0, pos):
        pass
    return last[1] if last else ""


def _lengths(text, ids, loc="", *, question_length=False):
    from .source_context import _PAGE, _TABLE
    masked = _erase(text, [m.span() for m, _ in ids])
    stages = [(token, name) for token, name in ids if _stage(name)]
    if not stages:
        stages = [(token, name) for token, name in ids if "+" in name]
    for m in _MEASURE.finditer(masked):
        i, j = m.span()
        start = max(0, i-170)
        prior = next(((t, name) for t, name in reversed(stages) if t.end() <= i), None)
        after = next(((t, name) for t, name in stages if t.start() >= j), None)
        prefix = masked[start:i]
        prefix = _PARENS.sub(lambda part: " " * len(part[0]) if _PAGE.search(part[0]) or _TABLE.search(part[0])
                             else part[0], prefix)
        before_subject = _BEFORE.search(prefix)
        after_subject = _AFTER.match(masked[j:j+140])
        short = (prior and _SHORT.fullmatch(text[prior[0].end():i])
                 or question_length and not text[:i].strip())
        if short and re.match(r"[\s:–—-]*(?:длин\w+|протяж[её]нност\w+)", masked[j:], re.I) and not after_subject:
            short = False
        if not (before_subject or after_subject or short):
            continue
        stage = prior[1] if prior else ""
        post_start = j
        if after and (after[0].start() < j+140):
            gap = text[j:after[0].start()]
            if _SUFFIX.fullmatch(gap) or (after_subject and len(gap) <= after_subject.end()+1):
                stage = after[1]
                if not gap.strip().startswith("("):
                    post_start = after[0].end()
            elif not stage and re.fullmatch(r"\.\s+уточнение по\s+", gap, re.I):
                stage = after[1]
        if not stage and re.search(r"(?im)^(?:ПК|Пусковой комплекс)\s*\|\s*(?:длина|протяж)", text[:i]):
            row = re.match(r"[ \t]*(\d{1,3})[ \t]*\|", text[text.rfind("\n", 0, i)+1:i])
            if row:
                stage = "ПК " + row[1]
        if before_subject and stage:
            preamble = masked[start:start+before_subject.start()]
            if _NEGATION.search(preamble) or _OTHER.search(preamble):
                continue
        post = _POST.match(masked, post_start)[0]
        page = _at(_PAGE, loc, len(loc)) if loc else (_at(_PAGE, post, len(post)) or _at(_PAGE, text, i))
        table = _at(_TABLE, post, len(post)) or _at(_TABLE, text, i)
        yield m, _Length(stage, _metres(m), page, table)
        if extra := _ALSO.match(masked, m.end()):
            yield extra, _Length(stage, _metres(extra), page, table)


def check_routes(sources, text, remark=""):
    """Реквизиты проверяем отдельно. Число с единицей снимаем с общей сверки только после
    точного сравнения подписанной длины в одной выдержке нужного комплекса и адреса."""
    ids = list(_identifiers(text))
    links = list(_lengths(text, ids, question_length=bool(re.search(_SUBJECT, remark or "", re.I))))
    if not ids and not links:
        return text, []
    expected = {v for _, v in _identifiers(remark) if _stage(v)}
    names, facts = set(), set()
    for snippet, loc in sources:
        refs = list(_identifiers(snippet))
        names.update(key for _, key in refs)
        if links:
            for _, fact in _lengths(snippet, refs, loc):
                facts.add(fact)
                if fact.stage:
                    names.add(fact.stage)
    issues = []
    spans = []
    for token, key in ids:
        spans.append(token.span())
        if key not in names:
            issues.append(f"В выдержках не найдено обозначение «{key}».")
    for m, fact in links:
        stage = fact.stage or (next(iter(expected)) if len(expected) == 1 else "")
        address = ((" на стр. " + fact.page) if fact.page else "") + (
            (" в таблице " + fact.table) if fact.table else "")
        rows = {r for r in facts if (not fact.page or fact.page == r.page)
                and (not fact.table or fact.table == r.table) and (not stage or r.stage == stage)}
        if stage and expected and stage not in expected:
            issues.append(f"В замечании указан другой пусковой комплекс. Проверьте {stage}.")
        elif fact.metres >= 0 and any(r.metres == fact.metres for r in rows) and (
                not stage and not any(r.stage for r in rows) or all(r.metres == fact.metres for r in rows)):
            spans.append((m.start("n"), m.end("u")))
        else:
            name = " " + stage if stage else ""
            raw = text[m.start("n"):m.end("u")].strip()
            issues.append(f"Сверьте длину трассы{name} {raw}{address}. "
                          "Нужна одна выдержка с подписью и единицей измерения.")
    return _erase(text, spans), list(dict.fromkeys(issues))
