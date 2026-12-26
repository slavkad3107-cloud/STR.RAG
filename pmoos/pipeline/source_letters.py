"""Сверка реквизитов писем по выбранным выдержкам. Проверка адреса выполняется отдельно."""
from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Iterator
from datetime import date
from typing import NamedTuple

from .volumes import _REQ_KIND_RX

_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
_DASH = str.maketrans({ch: "-" for ch in "‑–‐−‒—"})
_BREAK = re.compile(r"[;|…\f]|\.\.\.+|\n\s*\n|(?<!\b[Nn]\.)(?<=[.!?])\s+(?=[А-ЯЁA-MO-Z])")
# «Администрация г. Северска» внутри названия. После цифры в «2025 г.» границу сохраняем.
_CITY = re.compile(r"(?<=[А-Яа-яЁё])(\s+[Гг])\.(?=\s+[А-ЯЁ][А-Яа-яЁё-]+\b)")
_DATE = (r"\d{1,3}\.\d{1,2}\.\d{2,4}|\d{4}-\d{1,2}-\d{1,2}|"
         r"\d{1,2}\s+(?:" + "|".join(_MONTHS) + r")\s+\d{4}")
_NUM = r"[a-zа-яё0-9]+(?:(?:\s*[-/]\s*|\.)[a-zа-яё0-9]+)*"
_TOKEN = re.compile(
    rf"(?<!\w)от\s+(?P<day>{_DATE})(?:\s*г(?:ода)?\b\.?)?(?!\w|[.:/-]\d)"
    rf"|(?:№№?|(?<!\w)N\.?)\s*(?P<num>{_NUM})(?!\w|\.\w|:\d|[ \t]*[-/]|[ \t]+\d)", re.I)
_DOUBLE = re.compile(rf"№\s*№\s*({_NUM})(\s*(?:,|и|,\s*и)\s*)({_NUM})(?!\w|[-/])", re.I)
_LIST = re.compile(r"\s*(?:,|и|,\s*и)\s*", re.I)
_ADJACENT = re.compile(r"\s*,?\s*")
_MORE_KINDS = re.compile(r"\b(?:писем|пп|фз|гост|сп|санпин|закон\w*|акт\w*|запрос\w*|"
                         r"поручени\w*|замечани\w*|кадастров\w*|норматив\w*)\b", re.I)
_LETTER = re.compile(r"письм(?:о|а|у|ом|е|ам|ами|ах)|писем|ответ(?:а|у|ом|е|ы|ов|ам|ами|ах)?", re.I)
_CLAUSE = re.compile(r",|\n|\s+(?:и|а|но)\s+", re.I)
# Короткое самостоятельное решение сразу за реквизитами, без нового номера или отправителя.
_CONTINUATION = re.compile(r"(?<!\.)\.(?:[ \t]+|[ \t]*\n[ \t]*)(?=[А-ЯЁ])"
                           r"([А-Яа-яЁё ,:«»\-]{1,100})(?=[.!?;]|$)")
_MODAL = re.compile(r"\b(?:если|ли|бы|будет|будут|долж\w*|следует|предстоит|может|могут|необходимо|"
                    r"требуется|планируется|ожидается|предполагается|в случае|при получении|возможен|"
                    r"возможно|условно|проверить|предлагается|просим)\b|\?")
_DENIAL = re.compile(r"\b(?:отказано|отказал(?:ся|ись|ась|а|и)?|отказыва(?:ем|ет)|об отказе|"
                     r"отказ(?:\s+в\s+(?:выдаче\s+)?согласовани\w*)?)\b")
_AGREEMENT = re.compile(r"\b(?:согласован[ыоа]?|согласовыва(?:ет|ем)|"
                        r"(?:согласование|согласие)[^,;]{0,64}?\b(?:получено|выдано|предоставлено|дано|отсутствует)|"
                        r"(?:получено|выдано|предоставлено|дано|отсутствует)\s+(?:согласование|согласие))\b")
_SUBJECTS = (("сроки", r"срок\w*|график\w*"), ("проект", r"проект\w*|документаци\w*"),
             ("меры", r"мероприяти\w*|меры"), ("работы", r"работ[а-я]*"))
_SITE = re.compile(r"\b(?:объект[аеу]?|участ(?:ок|ка|ке)|пк)\s+№?\s*[\x22«]?([а-яa-z0-9-]+)\b")
_CONDITIONS = re.compile(r"\b(?:с услови\w*|при услови\w*|с ограничени\w*|без услови\w*|без ограничени\w*)\b")
_LABELS = {"yes": "согласование", "no": "отказ в согласовании", "pending": "отсутствие согласования",
           "not_refused": "отсутствие отказа"}


class _Decision(NamedTuple):
    result: str = ""
    subject: str = ""
    site: str = ""
    conditions: str = ""


def _decision(line: str) -> _Decision:
    """Отсутствие согласия не равнозначно отказу. Обязанность и условие не доказывают решение."""
    line = line.casefold().replace("ё", "е")
    if _MODAL.search(line):
        return _Decision()
    outcomes = set()
    for rx, yes, negated in ((_DENIAL, "no", "not_refused"), (_AGREEMENT, "yes", "pending")):
        for m in rx.finditer(line):
            before, after = line[:m.start()], line[m.end():]
            if re.search(r"\bпри условии\b", before):
                continue
            if m[0] == "отказ" and re.match(r"\s+(?:от|в выдаче|по заявлению)\b", after):
                continue
            negative = (re.search(r"\bне\s+(?:был[оаи]?\s+)?(?:(?:получен|поступил|поступал|направлен|выдан)"
                                  r"[оаи]?\s+)?(?:уведомление\s+)?$", before)
                        or re.search(r"\b(?:не|отсутствует)\b", m[0])
                        or re.match(r"\s+(?:работ\w*\s+)?(?:не\s+(?:был\s+)?"
                                    r"(?:получен|поступил|поступал|направлен|выдан)|отсутствует)\b", after))
            outcomes.add(negated if negative else yes)
    if not outcomes:
        return _Decision()
    if len(outcomes) > 1:
        return _Decision("conflict")
    site, conditions = _SITE.search(line), _CONDITIONS.search(line)
    scope = line[:conditions.start()] if conditions else line
    subject = next((name for name, rx in _SUBJECTS if re.search(rf"\b(?:{rx})\b", scope)), "")
    return _Decision(outcomes.pop(), subject, site[1] if site else "",
                     line[conditions.start():].strip(" .") if conditions else "")


def _continuation(match: re.Match) -> str:
    text = match[1]
    if _REQ_KIND_RX.search(text) or not _decision(text).result:
        return match[0]
    return " " + text


def _compare(claim: _Decision, sources: list[_Decision]) -> str:
    if not claim.result:
        return ""
    found = {r.result for r in sources if r.result}
    if "conflict" in found or len(found) > 1 or claim.result == "conflict":
        return "Выводы по одному письму расходятся. Сверьте решение с оригиналом."
    if not found:
        # Сообщение о том, что согласование пока не получено, само по себе не заявляет об отказе.
        if claim.result in ("pending", "not_refused"):
            return ""
        return f"Реквизиты совпали. Укажите выдержку, где прямо указано {_LABELS[claim.result]}."
    if claim.result not in found:
        return (f"В тексте указано {_LABELS[claim.result]}, в выдержке — {_LABELS[next(iter(found))]}. "
                "Проверьте решение по этому письму.")
    for src in sources:
        if (src.result == claim.result and (not claim.subject or src.subject == claim.subject)
                and (not claim.site or src.site == claim.site) and src.conditions == claim.conditions):
            return ""
    return "Сверьте предмет решения, объект и условия согласования с этим письмом."


class _Pair(NamedTuple):
    number: str
    day: str
    valid: bool
    letter: bool
    approval: bool


def _day(raw: str) -> str:
    if "." in raw:
        d, m, y = raw.split(".")
    elif "-" in raw:
        y, m, d = raw.split("-")
    else:
        d, month, y = raw.lower().split()
        m = str(_MONTHS.index(month) + 1)
    try:
        if len(y) == 4:
            return date(int(y), int(m), int(d)).strftime("%d.%m.%Y")
    except ValueError:
        pass
    return ""


def _entries(text: str) -> Iterator[tuple[_Pair, _Decision]]:
    """Дату связываем только с непосредственно примыкающим номером или их явным перечнем."""
    clean = _CONTINUATION.sub(_continuation, (text or "").replace("\r\n", "\n").translate(_DASH))
    clean = _CITY.sub(r"\1", clean)
    for block in _BREAK.split(clean):
        block = re.sub(r'\bот\s+(?:«(\d{1,2})»|"(\d{1,2})")(?=\s+[а-я]+)',
                       lambda m: "от " + (m[1] or m[2]), block, flags=re.I)
        block = _DOUBLE.sub(r"№\1\2№\3", block)
        parts = list(_TOKEN.finditer(block))

        def follows(pos: int, link: re.Pattern, key: str) -> bool:
            return bool(pos + 1 < len(parts) and parts[pos+1][key]
                        and link.fullmatch(block[parts[pos].end():parts[pos+1].start()]))

        i = 0
        while i < len(parts):
            start = i
            first = parts[i]
            day_first = bool(first["day"])
            if day_first:
                if not follows(i, _ADJACENT, "num"):
                    i += 1
                    continue
                i += 1
            j = i
            while follows(j, _LIST, "num"):
                if day_first and follows(j+1, _ADJACENT, "day"):
                    break  # У следующего номера своя дата.
                j += 1
            if not day_first and not follows(j, _ADJACENT, "day"):
                i = j + 1
                continue
            end = j if day_first else j + 1
            raw = first["day"] or parts[end]["day"]
            day = _day(raw)
            # «№ А от даты № Б» или «от даты № А от второй даты» без второй полной пары.
            key, other = ("day", "num") if day_first else ("num", "day")
            ambiguous = follows(end, _ADJACENT, key) and not follows(end+1, _ADJACENT, other)
            before = block[max(0, first.start()-230):first.start()]
            kinds = [m for rx in (_REQ_KIND_RX, _MORE_KINDS) for m in rx.finditer(before)
                     if not m.start() or not before[m.start()-1].isalnum()]
            kind = max(kinds, key=lambda m: m.start()).group() if kinds else ""
            letter = bool(_LETTER.fullmatch(kind))
            if letter or not kind:
                # Об утверждении судим только внутри этой записи, до соседних реквизитов.
                left, right = before, block[parts[end].end():]
                if start:
                    prior = block[parts[start-1].end():first.start()]
                    left = _CLAUSE.split(prior)[-1] if _CLAUSE.search(prior) else ""
                if end+1 < len(parts):
                    after = block[parts[end].end():parts[end+1].start()]
                    right = _CLAUSE.split(after, 1)[0] if _CLAUSE.search(after) else ""
                line = " ".join((left + " " + right).split())
                decision = _decision(line)
                for part in parts[i:j+1]:
                    number = re.sub(r"\s+", "", part["num"]).upper()
                    if re.search(r"\d", number):
                        pair = _Pair(number, day or raw, bool(day) and not ambiguous, letter,
                                     decision.result == "yes" and not decision.conditions)
                        yield pair, decision
            i = end + 1 + int(ambiguous)


def _records(text: str) -> Iterator[_Pair]:
    """Прежний формат пар также использует поиск заголовков."""
    for pair, _ in _entries(text):
        yield pair


def _evidence(sources: Iterable[dict], targets: Collection[str]) -> Iterator[tuple[_Pair, _Decision]]:
    for s in sources:
        if (not s.get("file") or not s.get("loc") or s.get("verified") is False
                or s.get("inactive") or s.get("source_conflict") or s.get("parts")):
            continue
        tag = str(s.get("tag") or "")
        if tag.startswith("ТОМ-АДРЕСАТ") or (s["file"] in targets and not tag.startswith("ПРИЛОЖЕНИЕ")):
            continue
        for record, decision in _entries(s.get("snippet") or ""):
            if record.valid:
                yield record, decision


def check_pairs(sources: Iterable[dict], text: str, target_files: Collection[str] = ()) -> list[str]:
    """Замечания к одному полю. Пустой список не удостоверяет подлинность и предмет письма."""
    claims = [(p, d) for p, d in _entries(text) if p.letter]
    if not claims:
        return []
    evidence = list(_evidence(sources, target_files))
    issues = []
    for p, claim in claims:
        same = [(r, d) for r, d in evidence if r.number == p.number]
        pairs = [(r, d) for r, d in same if r.day == p.day]
        other_days = sorted({r.day for r, _ in same if r.day != p.day})
        other_numbers = sorted({r.number for r, _ in evidence if r.day == p.day and r.number != p.number})
        if not p.valid:
            reason = "Запись даты или её связь с номером неоднозначна. Сверьте с оригиналом."
        elif pairs and other_days:
            reason = f"С тем же номером в выдержках есть и другая дата {other_days[0]}. Уточните письмо."
        elif pairs and not any(r.letter for r, _ in pairs):
            reason = "Номер и дата встречаются вместе, но вид документа неясен. Нужна выдержка из письма."
        elif pairs:
            reason = _compare(claim, [d for r, d in pairs if r.letter])
            if not reason:
                continue
        elif other_days and other_numbers:
            reason = (f"Номер и дата относятся к разным записям. У этого номера дата {other_days[0]}, "
                      f"а у указанной даты номер {other_numbers[0]}. Проверьте одну запись целиком.")
        elif other_days:
            reason = f"В выбранных выдержках у этого номера другая дата {other_days[0]}."
        elif other_numbers:
            reason = f"В выдержках эта дата указана у другого номера {other_numbers[0]}. Сверьте номер."
        else:
            reason = "В выбранных выдержках нет номера и даты вместе. Укажите цитату с обоими реквизитами."
        issues.append(f"Письмо № {p.number} от {p.day}. {reason}")
    return list(dict.fromkeys(issues))
