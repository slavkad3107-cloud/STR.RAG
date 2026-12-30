"""Переход от строительного перечня к плате в той же редакции PDF."""
from __future__ import annotations

from collections import Counter
from decimal import ROUND_HALF_UP, localcontext
import re

from . import fee_review as fee, wash_ledger, wash_review
from ..pipeline import fee_review as arithmetic

_ERROR = ("Не удалось связать строительный перечень с таблицей 7.5. "
          "Сверьте п. 5.2, оба листа платы, заголовок и итоги в исходном томе.")
_METHOD = re.compile(r" \(вид обращения [–—-] (размещение|утилизация)\)\Z")
_HYPHEN = re.compile(r"(?<=[а-яё])-(?=[а-яё])")


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _identity(text):
    text = " ".join(text.casefold().split())
    method = _METHOD.search(text)
    if not method:
        return text, ""
    return text[:method.start()], method[1]


def _hyphen(a, b):
    """Только возможная пара. Не убираем прочие дефисы и квалификаторы."""
    if len(b) > len(a):
        a, b = b, a
    return len(a) == len(b)+1 and any(a[:m.start()]+a[m.end():] == b for m in _HYPHEN.finditer(a))


def _mass(a, b):
    first, second = map(arithmetic._value, (a, b))
    _require(first is not None and second is not None)
    if first == second:
        return "exact"
    with localcontext() as ctx:
        ctx.prec = 85
        # Проверяем только округление более подробного числа до печатной
        # точности другого. Не назначаем ни одну из масс правильной.
        if first.as_tuple().exponent > second.as_tuple().exponent:
            first, second = second, first
        return "rounded" if first.quantize(second, rounding=ROUND_HALF_UP) == second else "different"


def _pairs(entries, rows):
    """Номер, масса и цена не участвуют в подборе. Проверяем уникальность в обе стороны."""
    possible = []
    counts = Counter()
    keys = [_identity(entry["name"]) for entry in entries]
    for row in rows:
        wanted = " ".join(row["name"].casefold().split())
        choices = []
        for entry, (name, method) in zip(entries, keys):
            if entry["grade"] != row["hazard"] or not name:
                continue
            if name == wanted or _hyphen(name, wanted):
                counts[entry["number"]] += 1
                choices.append((entry, method, name == wanted))
        possible.append(choices)
    result = []
    for row, choices in zip(rows, possible):
        pair = dict(number=row["number"], entry=None, match="none", mass=None)
        if choices:
            item, method, exact = choices[0]
            if len(choices) != 1 or counts[item["number"]] != 1 or method == "утилизация":
                pair["match"] = "ambiguous"
            else:
                pair.update(entry=item["number"], match="exact" if exact else "hyphen",
                            mass=_mass(item["mass"], row["values"][0]))
        result.append(pair)
    return result


def _totals(items):
    """Отдельно проверяем обе подписи и итог ТКО с прочерком."""
    _require(len(items) >= 7 and all(i["period"] == "строительство" for i in items))
    _require([i["type"] for i in items[:4]] == ["section", "row", "total", "section"]
             and all(i["type"] == "row" for i in items[4:-2])
             and all(i["type"] == "total" for i in items[-2:]))
    _require(arithmetic._tko(items[0]["text"]) and arithmetic._tko(items[2]["label"])
             and items[2]["value"] in arithmetic._DASH
             and all(v in arithmetic._DASH for v in items[1]["vals"][1:]))
    for caption in (items[3]["text"], items[-2]["label"]):
        _require(arithmetic._TKO.search(caption) and arithmetic._EXCEPT.search(caption))
    _require(re.fullmatch(r"итого за период реконструкции\s*:?", items[-1]["label"], re.I))
    _require(all(arithmetic._value(item["value"]) is not None for item in items[-2:]))
    return [dict(index=i, label=it["label"], page=it["page"], value=it["value"])
            for i, it in enumerate(items[-2:], len(items)-2)]


def analyze(raw, page=1):
    """Два независимых чтения одних байтов под общей блокировкой исходника."""
    data = wash_review._basis(raw, page)
    data.pop("_composition", None)
    _require(data.get("ledger"))
    ledger = wash_ledger.render(raw, data, wash_review._same_text)
    entries = wash_ledger.unpack(data["ledger"]["hits"], data, with_entries=True)["entries"]
    charge = fee._verified(raw, page)
    _require(data["title"] == charge["title"] and data["page_count"] == charge["page_count"]
             and charge["pages"][0] > ledger["hits"][-1]["page"]
             and charge["pages"][0]-charge["sheets"][0] == data["pdf"]-data["sheet"])
    table = charge["table"]
    _require(table["table_no"] == "7.5" and table["fee_source"]["units_read"])
    totals = _totals(table["items"])
    result = fee._present(raw, charge)
    rows = result["calc"]["rows"]
    _require(all(row["number"] == str(i) for i, row in enumerate(rows, 1)))
    transfer = dict(table=ledger["table"], head=ledger["head"], hits=ledger["hits"],
                    entries=entries, pairs=_pairs(entries, rows), totals=totals)
    return dict(result, transfer=transfer)


def inspect(project, answer, shown_sha):
    if not isinstance(shown_sha, str) or not re.fullmatch(r"[a-f0-9]{64}", shown_sha):
        raise ValueError(fee._CHANGED)
    result = fee._inspect_volume(project, answer, wash_review.requested(answer), shown_sha=shown_sha, wash_fee=True)
    if result.get("sha256") != shown_sha:
        raise ValueError(fee._CHANGED)
    return result
