"""Сопоставление явных подписей ИЗА с таблицей одного расчёта.

Выделяем только взаимную перестановку двух полных имён. Это указатель
для проверки человеком, номера и содержимое расчёта остаются исходными.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from .uprza_participation import _clean, _norm, _obscured

_LABEL = re.compile(
    r"(?:(?:неорганизованный|организованный)\s+)?(?:источник(?:\s+выбросов)?|ИЗА)"
    r"\s*№\s*(\d{4,6})(?:\s*\(([^()]{2,125})\)\.?|\s*[-–—œ:]\s*([а-яё][^();]{1,124}?)\.)",
    re.I,
)
_STAMP = re.compile(r"(?im)^[ \t]*([\w./–—-]+[/–—-]ООС\d*)[ \t]*\r?\n\s*Лист\b")
_GROUP = ("file", "hd", "legend_pdf", "kind", "variant", "period", "method", "site", "shop", "var")


def _compatible(row, text, enterprise):
    """Отсеять явные указания на иной том, период или пример."""
    if len(enterprise) > 1:
        return False
    t = _norm(text)
    if re.search(
        r"\b(?:пример\w*|образец|устаревш\w*|отменен\w*|архив\w*|другого проекта|прежн\w*|было"
        r"|стар\w+ редакц\w*|недейств\w*|не (?:использовать|применять|учитывать)|для справки)\b",
        t,
    ):
        return False
    for part in re.findall(r"\bтом(?:а|е|у)?\s*№?\s*(\d+(?:\.\d+)*)", t):
        if part != row.get("volume"):
            return False
    period = _norm(row["period"])
    for key in ("строительств", "эксплуатац", "реконструкц", "ремонт"):
        if re.search(r"\b" + key, t) and key not in period:
            return False
    years = re.findall(r"\b((?:19|20)\d{2})\s*г(?:г?\.|ода?\b|оду\b)", t)
    for date in re.findall(
        r"\b(?:эксплуатац|строительств|реконструкц|ремонт)\w*[.,: ]+((?:19|20)\d{2}(?:\s*[-–—]\s*\d{4})?)\b",
        t,
    ):
        years.extend(re.findall(r"\d{4}", date))
    if any(year not in period for year in years):
        return False
    for label, field in (
        (r"(?:площадк[аи]|пл\.)", "site"),
        ("цеха?", "shop"),
        (r"(?:вр|вариант)", "variant"),
        (r"(?:вар\.|вариант источника)", "var"),
        ("вид", "kind"),
    ):
        if any(n != row[field] for n in re.findall(r"\b" + label + r"\s*:?\s*№?\s*(\d+)\b", t)):
            return False
    for n in re.findall(r"\bпредприятие\s*:?\s*№?\s*(\d+)\b", t):
        if enterprise != [n]:
            return False
    return True


def _descriptions(doc, numbers):
    import fitz

    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    for n in sorted(numbers):
        if not 1 <= n <= len(doc):
            continue
        page = doc[n - 1]
        text = _clean(page.get_text())
        codes = _STAMP.findall(text)
        if len(codes) != 1 or page.rotation or _obscured(page):
            continue
        layer = page.get_textpage(flags=flags)
        for block in layer.extractDICT()["blocks"]:
            for line in block.get("lines", ()):
                quote = " ".join(_clean("".join(s["text"] for s in line["spans"])).split())
                match = _LABEL.fullmatch(quote)
                if not match or line["dir"][0] < 0.999:
                    continue
                x, y, r, b = line["bbox"]
                if not (0 <= x < r <= page.rect.width and 0 < y < b <= page.rect.height):
                    continue
                iza, paren, phrase = match.groups()
                name = (paren or phrase).strip()
                if not re.match(r"[а-яё]", name, re.I):
                    continue
                hits = [
                    hit
                    for hit in page.search_for(iza, textpage=layer)
                    if x <= (hit.x0 + hit.x1) / 2 <= r and y < (hit.y0 + hit.y1) / 2 < b
                ]
                if len(hits) != 1:
                    continue
                # После подписи может начинаться раздел о другом периоде.
                before = page.get_text(clip=fitz.Rect(0, 0, page.rect.width, b + 1))
                yield (
                    iza,
                    codes[0],
                    _clean(before),
                    dict(
                        pdf=n,
                        name=name,
                        quote=quote,
                        number_x=round((hits[0].x0 + hits[0].x1) / (2 * page.rect.width), 6),
                        top=round(y / page.rect.height, 6),
                        bottom=round(b / page.rect.height, 6),
                    ),
                )


def inspect_pdf(path, mentions, rows):
    """Дополнить только две взаимно однозначные строки из одной книги."""
    import fitz
    from .source_page import _PDF_LOCK

    if len(rows) < 2 or len({r["file"] for r in rows}) != 1:
        return
    pages = defaultdict(set)
    for it in mentions:
        if it.get("only_range") or it.get("file", rows[0]["file"]) != rows[0]["file"]:
            continue
        pages[str(it["iza"])].update(n for n in it.get("pages_text") or () if type(n) is int and n > 0)
    counts = Counter(r["iza"] for r in rows)
    names = Counter(_norm(r["name"]) for r in rows if r.get("hd"))
    eligible = {
        r["iza"]: r
        for r in rows
        if r.get("status") == "read"
        and r.get("sha")
        and counts[r["iza"]] == 1
        and names[_norm(r["name"])] == 1
        and pages[r["iza"]]
    }
    if len(eligible) < 2:
        return
    found = defaultdict(list)
    excluded = set()
    owners = defaultdict(set)
    with _PDF_LOCK, fitz.open(str(path)) as doc:
        codes = {}
        enterprise = {}
        for r in eligible.values():
            for n in (r["hd"], r["pdf"]):
                if n not in codes:
                    text = _clean(doc[n - 1].get_text())
                    codes[n] = _STAMP.findall(text)
                    enterprise[n] = re.findall(r"(?im)^\s*предприятие\s*:\s*(\d+)\b", text)
        for iza, stamp, context, item in _descriptions(doc, set().union(*(pages[k] for k in eligible))):
            owners[_norm(item["name"])].add(iza)
            row = eligible.get(iza)
            if not row:
                continue
            if (
                item["pdf"] not in pages[iza]
                or codes[row["hd"]] != [stamp]
                or codes[row["pdf"]] not in ([], [stamp])
                or not _compatible(row, context, enterprise[row["hd"]])
            ):
                excluded.add(iza)
            elif item not in found[iza]:
                found[iza].append(item)
    for iza, row in eligible.items():
        name = _norm(row["name"])
        if iza in excluded or len(owners[name]) != 1:
            continue
        other = next(iter(owners[name]))
        if other == iza or other in excluded or other not in eligible:
            continue
        peer = eligible[other]
        reverse = _norm(peer["name"])
        if (
            owners[reverse] != {iza}
            or any(row[k] != peer[k] for k in _GROUP)
            or {_norm(d["name"]) for d in found[iza]} != {reverse}
            or {_norm(d["name"]) for d in found[other]} != {name}
        ):
            continue
        row.update(counterpart=other, descriptions=found[iza])
