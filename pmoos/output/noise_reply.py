"""Предварительный ответ по полному набору шумовых таблиц из одного PDF."""

from __future__ import annotations

import re
from decimal import Decimal

from . import noise_individual, noise_request, noise_review, noise_sum, noise_tables


def _span(first, last):
    return str(first) if first == last else f"{first}–{last}"


def _collect(address, pk, remark, page, report, hints, raw):
    """Если часть таблиц начинается на соседней странице, проверяем те же байты."""
    wanted = address[-1]
    hits = hints.get("tables") or []
    if (
        not 1 <= len(wanted) <= 8
        or hints.get("table_status")
        or len(hits) != len(wanted)
        or {h["number"] for h in hits} != wanted
        or any(
            h["repeated"]
            or h.get("partial_title")
            or type(h.get("page")) is not int
            or ((label := noise_tables._NUMBER.match(h["title"])) and label[1] != h["number"])
            or not noise_request._JOINT.search(h["title"])
            or "шум" not in h["title"].lower()
            or re.search(r"выброс|рассеив|атмосфер|загрязн|воздух", h["title"], re.I)
            for h in hits
        )
    ):
        return []
    found = {}

    def add(source, at):
        if source["pages"] != report["pages"] or not noise_request._draft(
            address, pk, remark, at, source, hints
        ):
            return False
        for t in source["tables"]:
            num = t["number"]
            if num not in wanted:
                continue
            label = noise_tables._NUMBER.match(t["caption"])
            if not label or label[1] != num or found.setdefault(num, t) != t:
                return False
        return True

    if not add(report, page):
        return []
    missing = {h["page"] for h in hits if h["number"] not in found}
    if missing:
        if len(missing) != 1:
            return []
        at = missing.pop()
        if (
            abs(at - page) != 1
            or not 1 <= at <= report["pages"]
            or not add(noise_review.analyze(raw, at), at)
        ):
            return []
    if found.keys() != wanted:
        return []
    return [found[h["number"]] for h in hits]


def _describe(table):
    # Перепроверяем арифметику до переноса чисел из отдельного процесса.
    check = noise_sum.assess(table)
    start, end = table["start"], table["end"]
    if (
        check["status"] not in {"match", "mismatch"}
        or any(check[key] != table[key] for key in ("status", "calculated", "interval"))
        or not start <= table["total_page"] <= end
        or any(not start <= row["page"] <= end for row in table["rows"])
        or not noise_request._LEVEL.fullmatch(table["total"])
    ):
        return ""
    # Правдоподобный итог не выявляет перестановку уровней между машинами.
    # Не умалчиваем дополнительные расхождения в остальных таблицах.
    comparison = table.get("individual") or {}
    if not comparison.get("point") or not noise_individual.consistent(table):
        return ""
    if table["status"] != "mismatch":
        for row in comparison["rows"]:
            other = row["source"]["value"]
            if (
                not noise_request._LEVEL.fullmatch(other)
                or not noise_request._LEVEL.fullmatch(row["printed"])
                or Decimal(row["printed"].replace(",", ".")) != Decimal(other.replace(",", "."))
            ):
                return ""
        return "" if comparison.get("extra") else None
    text = (
        f"В таблице {table['number']} (PDF {_span(start, end)}) указан итог {table['total']} дБА."
        f" Энергетическая сумма по пронумерованным строкам составляет {check['calculated']} дБА."
    )
    for row in table["rows"]:
        extra = row["value"].strip()
        if not row["ordinal"] and extra:
            if not noise_request._LEVEL.fullmatch(extra):
                return ""
            text += f" В эту сумму не включено значение {extra} дБА у подзаголовка."
    return text + " Соответствие значений машинам нужно проверить по индивидуальным расчётам."


def _composition(tables):
    numbers = []
    for t in tables:
        heading = str(t.get("heading") or "").strip()
        if heading:
            warnings = []
            noise_sum._check_names(heading, [r["name"] for r in t["rows"] if r["ordinal"]], warnings)
            if warnings:
                numbers.append(t["number"])
    if not numbers:
        return ""
    return (
        f"Названия техники в подзаголовке и строках различаются (табл. {', '.join(numbers)})."
        " По суммам уровней звука состав группы установить нельзя."
    )


def propose(address, pk, remark, page, report, hints, raw):
    """Готовим только предварительное пояснение к выявленному расхождению."""
    try:
        tables = _collect(address, pk, remark, page, report, hints, raw)
        details = [_describe(t) for t in tables]
        if "" in details or not any(details):
            return ""
        volume, point, leaf, _ = address
        numbers = ", ".join(t["number"] for t in tables)
        spread = _span(min(t["start"] for t in tables), max(t["end"] for t in tables))
        intro = (
            f"Том {volume}, {pk} ПК. По замечанию к п. {point}, лист {leaf}."
            f" Предварительная сверка шума при совместной работе техники (табл. {numbers}, PDF {spread})."
        )
        pending = (
            "Недостаточно данных для окончательного ответа. Нужно сверить значения по строкам,"
            " состав и продолжительность совместной работы машин с графиком и исходным расчётом шума."
        )
        if re.search(r"\bнумераци", remark, re.I):
            pending += " Требуется проверить нумерацию таблиц."
        return "\n".join(s for s in (intro, *details, _composition(tables), pending) if s)
    except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError):
        # Связанный разбор не должен отменять проверку открытой страницы.
        return ""
