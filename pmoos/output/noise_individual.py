"""Подбор индивидуальных уровней из того же PDF для ручной сверки сводки.

Сопоставляем названия, а не значения. Строка с уровнем и заголовок могут
быть на разных листах. Принятая в проекте группа машин остаётся неизвестной.
"""
from __future__ import annotations

from collections import Counter
from decimal import DecimalException, localcontext
import re

from ..ingest.loaders import decode_garbled_text
from .noise_sum import _format, _level, _name, _points, _sum_db
from .noise_tables import _obscured


_LOOKBACK = 32
_CAPTION = re.compile(
    r"Таблица\s+(\d+(?:\.\d+)+)\.?\s+Результаты расчетов (?:работы )?уровня шума строительной техники"
    r"\s*\(([^()]{3,170})\)\s+(?:N|№)", re.I)
_EQ = re.compile(r"10 L зд\.\s*\((РТ\s*\d+)\) экв\s*=\s*L экв\s*\+10\s*lg\s*n\*t/T\s*"
                 r"[-−]\s*15\s*lg\s*\(r/r[oо0]\)\s+([+−-]?\d+(?:[.,]\d+)?)")
_NUMBER = re.compile(r"[+−-]?\d+(?:[.,]\d+)?")
_INVENTORY = re.compile(r"Таблица\s+(\d+(?:\.\d+)+)\.?\s+Шумовые характеристики строительной техники", re.I)


def _words(page):
    return [(*w[:4], decode_garbled_text(w[4])) for w in page.get_text("words") if w[4].strip()]


def _caption(words, i):
    s = " ".join(w[4] for w in words[i:i + 38]).replace("ё", "е")
    s = re.sub(r"(?<=[а-я])-\s+(?=[а-я])", "", s, flags=re.I)
    if "расчет на эквивалентный уровень" not in s.lower():
        return None
    return _CAPTION.match(s)


def _title(page, words, i, title):
    head = []
    for w in words[i:i + 38]:
        head.append(w)
        if re.search(r"расчет на эквивалентный уровень$", " ".join(t[4] for t in head).lower().replace("ё", "е")):
            break
    else:
        return None
    if any(w[1] < head[0][1] - 3 or w[1] > head[0][1] + 150 for w in head):
        return None
    box = [min(t[0] for t in head), min(t[1] for t in head),
           max(t[2] for t in head), max(t[3] for t in head)]
    if _obscured(page, {"bbox": box}):
        return None
    return dict(table=title[1], title_page=page.number + 1, equipment=title[2],
                title_size=[page.rect.width, page.rect.height], title_boxes=[box])


def _read_level(page, words, i):
    start = words[i]
    if start[0] > page.rect.width * .32 or page.rotation:
        return None
    center = (start[1] + start[3]) / 2
    row = sorted((w for w in words if w[0] >= start[0] - 1 and abs((w[1] + w[3]) / 2 - center) <= 3),
                 key=lambda w: w[0])
    if not row or row[0] != start or row[-1][0] < page.rect.width * .55:
        return None
    m = _EQ.fullmatch(" ".join(w[4] for w in row))
    if not m or not _NUMBER.fullmatch(row[-1][4]):
        return None
    box = [start[0], min(w[1] for w in row), row[-1][2], max(w[3] for w in row)]
    if _obscured(page, {"bbox": box}):
        return None
    return dict(point=m[1].replace(" ", ""), value=m[2], page=page.number + 1,
                page_size=[page.rect.width, page.rect.height], cell_boxes=[box])


def _inventory_alias(page, words, i, table):
    """Парное название машины в перечне. Количество парка в сумму не включаем."""
    row = words[i:i+6]
    if len(row) != 6 or not re.fullmatch(r"Бурильно-крановая машина \(ямобур\)",
                                         " ".join(w[4] for w in row[:3]), re.I):
        return None
    if not all(_NUMBER.fullmatch(w[4]) and abs(w[1]-row[0][1]) <= 3 for w in row[3:]):
        return None
    if not all(row[j][0] > row[j-1][0] and abs(row[j][1]-row[0][1]) <= 3 for j in range(1, 6)):
        return None
    box = [row[0][0], min(w[1] for w in row), row[-1][2], max(w[3] for w in row)]
    if _obscured(page, {"bbox": box}):
        return None
    return dict(table=table, page=page.number + 1, equipment=" ".join(w[4] for w in row[:3]),
                page_size=[page.rect.width, page.rect.height], cell_boxes=[box])


def _sources(doc, summary_page: int, aliases: list | None = None) -> list[dict]:
    records, active = [], None
    candidates = []

    def finish():
        if active and len(candidates) == 1 and candidates[0]:
            records.append({**active, **candidates[0]})
        candidates.clear()

    inventory = None
    inventory_start = 0
    for n in range(max(1, summary_page - _LOOKBACK), summary_page + 1):
        page = doc[n - 1]
        words = _words(page)
        if inventory and (n != inventory_start + 1 or
                          "Эквивалентные уровни звука Максимальные уровни звука" not in
                          " ".join(w[4] for w in words[:42])):
            inventory = None
        if active and active["title_page"] < n - 1:
            finish()
            active = None
        for i, w in enumerate(words):
            if w[4].casefold() == "таблица":
                finish()
                active = None
                inventory = _INVENTORY.match(" ".join(t[4] for t in words[i:i+8]))
                inventory_start = n
                title = _caption(words, i)
                if title and not page.rotation:
                    active = _title(page, words, i, title)
            elif inventory and aliases is not None and not page.rotation and w[4].lower() == "бурильно-крановая":
                alias = _inventory_alias(page, words, i, inventory[1])
                if alias:
                    aliases.append(alias)
            elif (active and w[4] == "10" and w[0] < page.rect.width * .32
                  and i + 1 < len(words) and words[i+1][4] == "L"):
                below = n > active["title_page"] or w[1] > active["title_boxes"][0][3]
                candidates.append(_read_level(page, words, i) if below else None)
    finish()
    return records


def _equipment(name: str) -> tuple[str, ...]:
    """Сравниваем формы названий из шапки и строк, в том числе разный порядок слов."""
    pieces = {"катка": "каток", "насоса": "насос", "дорожной": "дорожная", "фрезы": "фреза",
              "машины": "машина", "поливомоечной": "поливомоечная"}
    words = _name(name).split()
    return tuple(sorted(pieces.get(w, re.sub(r"(?<=[рнк])а$", "", w)) for w in words))


def _relation(name: str, caption: str) -> str:
    labels = [s.strip() for s in re.split(r"[,;]|\s+и\s+", caption)]
    if name and _equipment(name) in map(_equipment, labels):
        return "listed" if len(labels) > 1 else "name"
    # Близкие по назначению машины могут отличаться. Никогда не объявляем
    # эти названия равнозначными и не выбираем машину по совпадению уровня.
    for request, possible in ((r"ямобура?", r"бурильно-кранов\w* машин\w*"),
                              (r"поливочн\w* машин\w*", r"поливомоечн\w* машин\w*")):
        if re.fullmatch(request, name, re.I) and re.search(possible, caption, re.I):
            return "possible"
    return ""


def _comparison(table: dict, sources: list[dict], aliases=()) -> dict:
    chapter = table["number"].rpartition(".")[0]
    serial = table["number"].rpartition(".")[2]
    relevant = [s for s in sources if s["table"].rpartition(".")[0] == chapter
                and serial.isdecimal() and int(s["table"].rpartition(".")[2]) < int(serial)
                and table["start"] - _LOOKBACK <= s["title_page"] <= s["page"] <= table["start"]]
    counts = Counter(s["table"] for s in relevant)
    rows = []
    for row in table["rows"]:
        if not row["ordinal"]:
            continue
        name = _name(row["name"])
        choices = [(s, _relation(name, s["equipment"])) for s in relevant]
        choices = [(s, rel) for s, rel in choices if rel]
        entry = dict(ordinal=row["ordinal"], name=row["name"], printed=row["value"])
        if len(choices) == 1 and counts[choices[0][0]["table"]] == 1:
            source, relation = choices[0]
            entry.update(source=source, relation=relation)
            if relation == "possible" and name.startswith("ямобур"):
                refs = [a for a in aliases if a["table"].rpartition(".")[0] == chapter
                        and table["start"] - _LOOKBACK <= a["page"] <= table["start"]]
                if len(refs) == 1:
                    entry.update(inventory=refs[0])
        else:
            entry.update(relation="ambiguous" if choices else "missing")
        rows.append(entry)
    duplicates = Counter(_equipment(r["name"]) for r in rows)
    for r in rows:
        if duplicates[_equipment(r["name"])] > 1:
            r.pop("source", None)
            r.pop("inventory", None)
            r["relation"] = "ambiguous"
    return _totals(table, rows)


def _totals(table, rows):
    result = dict(rows=rows, calculated="", point="")
    if not rows or any("source" not in row for row in rows):
        return result
    points = {row["source"]["point"] for row in rows}
    summary = _points(str(table.get("caption") or "")) | _points(str(table.get("heading") or ""))
    for row in rows:
        summary.update(_points(row["name"]))
    if len(points) != 1 or (summary and summary != points):
        return result
    # Считаем один условный уровень на каждую именованную машину. Два
    # разных наименования могут иметь общую таблицу исходных данных.
    with localcontext() as ctx:
        ctx.prec = 40
        levels = [_level(row["source"]["value"], "Индивидуальный уровень")[0] for row in rows]
        result.update(point=points.pop(), calculated=_format(_sum_db(levels), 3))
        extra = next((r["value"] for r in table["rows"] if not r["ordinal"] and r["value"]), None)
        if extra:
            values = [_level(r["value"], "Сводка")[0] for r in table["rows"] if r["value"]]
            result.update(extra=extra, with_extra=_format(_sum_db(values), 3))
    return result


def consistent(table: dict) -> bool:
    """Проверяем соответствие строк и арифметики после обмена с процессом PDF."""
    try:
        v = table["individual"]
        rows = [r for r in table["rows"] if r["ordinal"]]
        if (table["status"] == "unavailable" or not rows or len(rows) != len(v["rows"])
                or v != _totals(table, v["rows"])):
            return False
        seen = {}
        for r, original in zip(v["rows"], rows):
            if (r["ordinal"], r["name"], r["printed"]) != (
                    original["ordinal"], original["name"], original["value"]):
                return False
            if r["relation"] in ("missing", "ambiguous"):
                if "source" in r or "inventory" in r:
                    return False
                continue
            source = r["source"]
            if seen.setdefault(source["table"], source) != source:
                return False
            aliases = [r["inventory"]] if "inventory" in r else []
            # Вторая машина может использовать ту же таблицу. Проверяем
            # её отдельно, не отбрасывая признак общего списка.
            single = dict(table, rows=[original])
            if _comparison(single, [source], aliases)["rows"] != [r]:
                return False
        return True
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, DecimalException, OverflowError):
        return False


def attach(doc, page: int, tables: list[dict]) -> None:
    if not tables:
        return
    cache = {}
    for table in tables:
        if table["status"] == "unavailable" or not table["number"]:
            continue
        try:
            start = table["start"]
            if start not in cache:
                aliases = []
                cache[start] = _sources(doc, start, aliases), aliases
            sources, aliases = cache[start]
            if sources:
                table["individual"] = _comparison(table, sources, aliases)
            else:
                table["individual_error"] = "Индивидуальные расчёты в этом формате не найдены. Проверьте их по оригиналу."
        except (ValueError, RuntimeError, DecimalException, OverflowError):
            table["individual_error"] = "Индивидуальные расчёты не удалось сопоставить. Проверьте их по оригиналу."
