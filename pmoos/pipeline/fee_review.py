"""Проверка видимых множителей и итогов платы. Значения источника не обновляются."""
from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext


_CENT = Decimal("0.01")
_NUM = re.compile(r"[0-9]+(?:[.,][0-9]+)?")
_PERIOD = re.compile(r"за\s+период\b", re.I)
_DASH = {"-", "–", "—"}
_TKO = re.compile(r"\bТКО\b|тв[её]рд\w*\s+коммунальн\w*", re.I)
_EXCEPT = re.compile(r"за\s+исключением|кроме|не\s+(?:относящ|являющ)|не\s+ТКО\b", re.I)


def _value(s) -> Decimal | None:
    text = str(s).strip()
    if re.fullmatch(r"[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+(?:[.,][0-9]+)?", text):
        text = "".join(text.split())
    if len(text) > 40 or not _NUM.fullmatch(text):
        return None
    return Decimal(text.replace(",", "."))


def _fmt(number: Decimal) -> str:
    return format(number, "f").replace(".", ",")


def _tko(label: str) -> bool:
    return bool(_TKO.search(label) and not _EXCEPT.search(label))


def review(items: list[dict]) -> dict:
    """Сравнить строки и итоги по каждому периоду независимо.

    До 40 знаков на один множитель. Сравнение с копейкой — контрольное,
    по видимым данным. В исходной ведомости могли быть дополнительные разряды.
    """
    periods = defaultdict(list)
    for it in items:
        periods[it.get("period")].append(it)
    result = {"checked": 0, "totals": 0, "dashes": 0, "issues": []}
    with localcontext() as ctx:
        ctx.prec = 130
        for group in periods.values():
            _period(group, result)
    return result


def _period(group: list[dict], result: dict) -> None:
    paid = []
    pending = []
    section = ""
    numeric_totals = 0
    period_closed = False

    def issue(kind, it, message, **details):
        result["issues"].append(dict(kind=kind, page=it.get("page"), period=it.get("period"),
                                     row=str(it.get("no", "")), message=message, **details))

    for it in group:
        if it["type"] == "section":
            section = it.get("text", "")
            continue
        if it["type"] == "row":
            no = it.get("no", "—")
            if period_closed:
                issue("late_row", it, f"после итога за период есть ещё строка № {no}")
                period_closed = False
            vals = [str(x).strip() for x in it.get("vals") or ()]
            if len(vals) != 4:
                issue("fields", it, f"в строке № {no} ожидаются масса, ставка, коэффициент и плата")
                pending.append((it, None))
                continue
            mass, rate, factor, pay = map(_value, vals)
            pending.append((it, pay))
            if pay is not None:
                paid.append(pay)
            if mass is not None and all(x in _DASH for x in vals[1:]) and _tko(section or it.get("name", "")):
                result["dashes"] += 1
                continue
            if None in (mass, rate, factor, pay):
                issue("missing", it, f"строка № {no} — неполные данные для проверки платы. "
                                     "Сверьте массу, ставку, коэффициент и плату с томом")
                continue
            exact = mass * rate * factor
            rounded = exact.quantize(_CENT, rounding=ROUND_HALF_UP)
            result["checked"] += 1
            if pay != rounded:
                message = (f"строка № {no} — в томе {vals[3]} руб. По напечатанным значениям "
                           f"{vals[0]} × {vals[1]} × {vals[2]} = {_fmt(exact)} руб., "
                           f"до копеек {_fmt(rounded)} руб. Сверьте исходную точность и округление")
                issue("product", it, message, exact=_fmt(exact), rounded=_fmt(rounded), printed=vals[3])
            continue

        if it["type"] != "total":
            continue
        label = it.get("label") or ""
        raw = str(it.get("value", "")).strip()
        total = _value(raw)
        whole = bool(_PERIOD.search(label))
        amounts = paid if whole else [amount for _, amount in pending if amount is not None]
        if total is None:
            # Прочерк в итоге ТКО не подтверждает сумму других строк.
            if not (raw in _DASH and not whole and pending and not amounts and _tko(label or section)):
                issue("missing_total", it, "у итога нет числового значения. Сверьте строку с томом")
        elif not amounts:
            issue("empty_total", it, f"для итога {raw} руб. не найдены числовые платежи")
        else:
            numeric_totals += 1
            result["totals"] += 1
            actual = sum(amounts, Decimal(0))
            if total != actual:
                short = " ".join(label.split())
                if len(short) > 70:
                    short = short[:69] + "…"
                issue("sum", it, f"сумма плат строк ({_fmt(actual)} руб.) ≠ «{short}» тома ({raw})",
                      expected=_fmt(actual), printed=raw)
        pending = []
        if whole:
            period_closed = True
    if pending and numeric_totals:
        last = pending[-1][0]
        issue("uncovered", last, f"после последнего итога остались строки, включая № {last.get('no', '—')}. "
                                 "Проверьте продолжение таблицы")
    if not numeric_totals and any(it["type"] == "row" for it in group):
        issue("no_total", group[-1], "числовой итог за этот период не удалось сопоставить со строками")


def refresh_saved(unit: dict, volumes) -> dict | None:
    """Повторно сверить все сохранённые таблицы платы по их полному тексту и адресу."""
    from .volume_tables import fee_md

    tables = unit.get("vtables")
    text = unit.get("text") or ""
    if not volumes or not isinstance(tables, list) or not isinstance(text, str):
        return None
    renewed = []
    expected = re.findall(r"(?m)^Таблица ([0-9.]+) — Плата за размещение отходов,", text)
    if not expected or len(expected) != len(set(expected)):
        return None
    # Не дописывать новые сведения к несогласованной паре текст/метаданные.
    # Саму подпись и её место сверяем ниже вместе с каждой таблицей.
    described = [t for t in tables if isinstance(t, dict) and t.get("kind") == "fee" and "fee_source" in t]
    if len(re.findall(r"По\s+шапке\s+таблицы\b", text, re.I)) != len(described):
        return None
    if any(not t.get("fee_review") for t in described):
        return None
    remaining = set(expected)
    for saved in tables:
        if not isinstance(saved, dict):
            return None
        if saved.get("kind") != "fee":
            renewed.append(saved)
            continue
        number = saved.get("num")
        if not isinstance(number, str) or number not in remaining:
            return None
        remaining.remove(number)
        pk, per = saved.get("pk"), saved.get("period")
        if not isinstance(pk, str) or not isinstance(per, str):
            return None
        if (getattr(volumes, "notes", None) or {}).get(("fee", pk)):
            return None
        candidates = [t for t in volumes.tables("fee", pk, per)
                      if t.get("file") == saved.get("file") and t.get("pages") == saved.get("pages")
                      and t.get("table_no", "") == saved.get("src_table") and t.get("fee_review")
                      and not t.get("fee_parse_issue")]
        if len(candidates) != 1:
            return None
        table = candidates[0]
        checked = fee_md(table, number)
        source = table.get("fee_source")
        # У прежнего формата не было годов в тексте. Разрешаем только
        # точное совпадение всех старых строк, адреса и имеющихся предупреждений.
        if "fee_source" in saved and saved["fee_source"] != source:
            return None
        prior = bool(source and "fee_source" not in saved)
        body = fee_md(dict(table, fee_review={}), number, source_details=False)
        # Отдельная строка после последней границы таблицы не должна быть её продолжением.
        match = re.compile(r"(?m)^" + re.escape(body) + r"$(?!\n[ \t]*\|)")
        if len(match.findall(text)) != 1:
            return None
        previous = body
        if saved.get("fee_review") is not None:
            previous = fee_md(table, number, source_details=not prior)
            if (saved["fee_review"] != table["fee_review"] or previous not in text or
                    saved.get("ok") != table["ok"]):
                return None
        if previous != checked:
            text = text.replace(previous, checked, 1)
        row = dict(saved, fee_review=table["fee_review"], ok=table["ok"], status=table["status"])
        if source:
            row["fee_source"] = source
        renewed.append(row)
    if remaining:
        return None
    return dict(unit, text=text, vtables=renewed)
