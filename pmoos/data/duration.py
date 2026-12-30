"""Общий срок по прямой записи показателя. Промежуточные расчёты не суммируем."""
from __future__ import annotations

import re

_LABEL = re.compile(
    r"\b(?P<total>общая\s+)?(?P<kind>продолжительность строительства|срок строительства|"
    r"продолжительность производства работ|продолжительность работ)\b", re.I)
_NUM = r"\d{1,3}(?:[.,]\d+)?"
_MONTHS = r"мес(?:яц(?:а|ев)?)?\b\.?"
_VALUE = re.compile(
    r"(?:объекта(?: в целом)?|комплекса в целом|по объекту(?: в целом)?|в целом)?"
    rf"(?:,\s*включая подготовительный период\s*{_NUM}\s*{_MONTHS},\s*)?"
    r"\s*(?:с параллельным переустройством инженерных сетей\s*)?"
    r"(?:(?:составит|составляет|составила|принята?|равна?)\s*)?"
    r"[,=:—–-]?\s*(?:"
    rf"(?P<months>{_NUM})\s*{_MONTHS}|"
    rf"\(?{_MONTHS}\)?\s*[:=—–-]?\s+(?P<cell>{_NUM})(?![\d/]|[.,]\d))", re.I)
# Чтобы «для участка ... срок строительства 4 месяца» не стал сроком объекта.
_LOCAL = re.compile(
    r"\b(?:участо?к\w*|улиц\w*|очереди|этап\w*|резервуар\w*|лос|подготовительн\w*|"
    r"очистн\w*|локальн\w*|нормативн\w*|расч[её]тн\w* по снип|снип|ул|пер|пк|пусков\w* комплекс\w*|"
    r"предельн\w*|минимальн\w*|максимальн\w*|не|ранее|пример)\b", re.I)
_TRAILING = re.compile(
    r"\s*[(,–—-]?\s*(?:только )?(?:[+×*/≈=÷–—-]?\s*\d+\s*мес|[+×*/≈=÷–—-]\s*\d|"
    r"(?:для |на |по )?(?:участо?к\w*|ул\.|улиц\w*|лос\b|пк\b|пусков\w* комплекс\w*|"
    r"отдельн\w*|этап\w*|подготовительн\w*|одн[оы]\w*)|без уч[её]та|"
    r"по (?:норматив\w*|снип\b|сп \d)|не (?:принят|утвержд|подтвержд)|на \d+\s*(?:к?м)\b)", re.I)
_TEP = re.compile(r"(?:технико[- ]экономические показатели|единиц\w* измерения значени\w*|\bтэп\b)", re.I)


def entries(text: str):
    """Пары число/выдержка. Искать только прямое значение, не любое число в окне."""
    if not text or not re.search("продол|срок", text, re.I):
        return
    text = re.sub(r"(?<=[а-яё])[-­]\s*\r?\n\s*(?=[а-яё])", "", text, flags=re.I)
    line = " ".join(text.replace("|", " ").split())
    for label in _LABEL.finditer(line):
        before = line[max(0, label.start() - 150):label.start()]
        if re.search(r"расч[её]т (?:для )?участо?к\w*[^.]{0,60}\.\s*$", before, re.I):
            continue
        if _LOCAL.search(re.split(r"[.;!?]\s+", re.sub(r"\b(ул|пер)\.", r"\1", before, flags=re.I))[-1][-80:]):
            continue
        start = label.end()
        raw = line[start:start+160].lstrip()
        match = _VALUE.match(raw)
        if not match or _TRAILING.match(raw[match.end():]):
            continue
        if label["kind"].lower().endswith("работ") and not label["total"]:
            # У «производства работ» могут быть частные сроки. Прямая строка
            # сводной таблицы ТЭП с размерностью перед значением однозначнее.
            if not (match["cell"] and _TEP.search(before)):
                continue
        number = match["months"] or match["cell"]
        if not 0.5 <= float(number.replace(",", ".")) <= 120:
            continue
        yield number, f"{label.group()} {match.group()}".strip()


def ambiguous_files(rec: dict) -> set[str]:
    """Источники с несколькими разными сроками."""
    found = {}
    ambiguous = set()
    for variant in rec.get("variants") or []:
        number = str(variant.get("value", "")).replace(",", ".")
        if "." in number:
            number = number.rstrip("0").rstrip(".")
        for source in variant.get("sources") or []:
            file = source.get("file")
            if file and found.setdefault(file, number) != number:
                ambiguous.add(file)
    return ambiguous


def needs_collection(rec: dict) -> bool:
    return not rec.get("direct_duration") and (
        rec.get("source") == "chosen" or bool(ambiguous_files(rec)))


def review(rec: dict) -> str:
    """Статус для чтения. Ранее сделанный выбор остаётся в файле и в карточке."""
    if rec.get("source") == "manual":
        return ""
    if needs_collection(rec):
        return ("Прежний сбор мог принять расчёт отдельного участка за срок объекта. "
                "Соберите показатели из базы заново и проверьте лист.")
    if rec.get("source") == "auto" and len(rec.get("variants") or []) > 1:
        return ("Найдено несколько сроков. Они могут относиться к разным пусковым комплексам. "
                "Проверьте листы. Не выбирайте срок одного комплекса как общий.")
    if rec.get("source") == "chosen" and rec.get("direct_duration"):
        prov = rec.get("provenance") or {}
        for variant in rec.get("variants") or []:
            if rec.get("value") == variant.get("value") and any(
                    prov.get("file") and prov.get("file") == s.get("file") and
                    prov.get("loc") == s.get("loc") for s in variant.get("sources") or []):
                return ""
        return ("Прежний выбор сохранён, но новый сбор не подтвердил его как срок строительства "
                "на указанном листе. Проверьте варианты или внесите значение вручную.")
    return ""


def for_documents(indicators: dict) -> dict:
    """Единое представление для каркаса, запроса к модели и паспорта ПК."""
    from ..ingest.workbook import outdated
    indicators = indicators.copy()
    for key, row in indicators.items():
        if not isinstance(row, dict):
            continue
        prov = row.get("provenance") or {}
        if row.get("source") != "manual" and outdated(prov.get("file"), prov):
            indicators[key] = dict(row, value="", provenance={}, source=None)
    rec = indicators.get("duration") or {}
    blocked = ambiguous_files(rec)
    reason = review(rec)
    if blocked or reason:
        # Не убирать надёжные варианты других томов из паспорта ПК. При
        # расхождении выбора с новым сбором исключить его том до решения.
        prov = rec.get("provenance") or {}
        chosen = rec.get("source") == "chosen"
        if chosen and reason:
            blocked.add(prov.get("file"))
        variants = []
        for variant in rec.get("variants") or []:
            sources = [s for s in variant.get("sources") or []
                       if s.get("file") and (s["file"] not in blocked or
                                             (chosen and not reason and s == prov and
                                              variant.get("value") == rec.get("value")))]
            if sources:
                variants.append(dict(variant, sources=sources, count=len(sources)))
        item = dict(rec, variants=variants)
        if reason or not chosen:
            item["excluded_duration_files"] = sorted(f for f in blocked if f)
        if reason:
            item.update(value="", provenance={}, source=None)
        return dict(indicators, duration=item)
    return indicators
