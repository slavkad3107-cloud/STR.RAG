"""Переход от абзаца о численности к расчёту отходов на соседнем листе ООС."""
from __future__ import annotations

from contextlib import closing
from fractions import Fraction
import hashlib
import re
import sys

from . import issue_sources, page_review, source_page, staff_review as staff, waste_review, waste_summary
from .staff_pos_review import _files

_ERROR = ("Не удалось связать срок и численность с таблицей на следующем листе. "
          "Сверьте ссылку, название таблицы, штампы и абзац под ней по оригиналу.")
_CHANGED = "Оригинал ООС изменился. Откройте численность заново."
_DAYS = re.compile(r"Общая продолжительность производства работ составит "
                   r"([1-9]\d{0,2}(?:[.,]\d{1,2})?) месяцев \(([1-9]\d{0,4}) рабочих дней\)\.")
_REFERENCE = re.compile(
    r"Результаты расч[её]тов образования бытовых отходов от жизнедеятельности работников, "
    r"занятых на реконструкции (?:автодороги|автомобильной дороги), представлены в таблице "
    r"([0-9]+(?:\.[0-9]+){0,3})\.")
_GROUP = re.compile(
    r"рабочих,\s+(\d{1,5})\s*[-–—]\s*ИТР,\s*служащие,\s*охрана"
    r"(?:\s+\(согласно данным тома ([\w./–—-]{2,100}/ПОС\d*)\))?\.$", re.I)
_WASTE = re.compile(r"Мусор от офисных и бытовых помещений организаций несортированный "
                    r"\(исключая крупногабаритный\) \((\d \d{2} \d{3} \d{2} \d{2} \d)\)")
_BASIS = ("Накопление бытовых отходов, образующихся в результате жизнедеятельности "
          "строительных рабочих и ИТР, определяется:")


def _require(ok, msg=_ERROR):
    if not ok:
        raise ValueError(msg)


def _between(page, rows, ix, start, ref):
    # Между указанием срока и отсылкой допустимы только подпись
    # к формулам и сами формулы. Читаем по координатам, а не только
    # в порядке PDF, в котором поправка может оказаться в самом конце.
    _require(start >= 2)
    title = rows[start-2:start]
    intro = rows[ix+1:ix+3]
    _require(_WASTE.fullmatch(staff._join([s[0] for s in title])))
    _require(staff._join([s[0] for s in intro]) == _BASIS)
    staff._visible(page, title+intro)
    staff._standalone(page, rows, title+intro)
    first, end = title[0][1][1], ref[-1][1][3]
    known = rows[start-2:ix+3]+ref
    _require(all(a[1][1] < b[1][1] for a, b in zip(known, known[1:])))
    for row in rows:
        s, (x, y, right, bottom), _ = row
        if right < page.rect.width*.1 or not first <= (y+bottom)/2 <= end or row in known:
            continue
        _require(intro[-1][1][1] < y < ref[0][1][1] and
                 re.fullmatch(r"(?:[a-zA-Z]|\.*|отх|быт|,\s*(?:т|м[3³]),|[\ue000-\uf8ff]{1,3})", s))
    _require(not any(im["bbox"][2] > page.rect.width*.1 and im["bbox"][1] < end
                     and im["bbox"][3] > first for im in page.get_image_info()))
    return title


def _review(raw, n):
    import fitz
    from .waste_tables import extract
    with fitz.open(stream=raw, filetype="pdf") as doc:
        _require(1 < n < len(doc) <= 1500 and not doc.is_repaired and not doc.needs_pass)
        page = doc[n-1]
        rows = staff._records(page)
        stamp = staff._stamp(rows)
        _require(stamp)
        indices = [i for i, row in enumerate(rows) if _DAYS.fullmatch(row[0])]
        _require(len(indices) == 1)
        ix = indices[0]
        titles = [i for i, row in enumerate(rows[:ix]) if staff._STAFF.search(row[0])]
        _require(len(titles) == 1 and 1 <= ix-titles[0] <= 6)
        paragraph = rows[titles[0]:ix]
        ref = rows[-2:]
        _require(_REFERENCE.fullmatch(staff._join([s[0] for s in ref])))
        _require(len([r for r in rows if re.search(r"представлены в таблице", r[0], re.I)]) == 1)
        title = _between(page, rows, ix, titles[0], ref)
        staff._visible(page, rows[:3]+paragraph+[rows[ix]]+ref)
        staff._standalone(page, rows[3:], rows[:3])
        staff._standalone(page, rows, paragraph+[rows[ix]]+ref)
        tables = extract(doc, n+1)
        _require(len(tables) == 1)
        t = tables[0]
        explanation = waste_summary.read(doc, t)
        _require(explanation)
        return dict(pages=len(doc), digest=hashlib.sha256(raw).hexdigest(),
                    staff=paragraph, duration=rows[ix], reference=ref, stamp=rows[:3], waste=title,
                    page=n, size=[page.rect.width, page.rect.height], table=t, explanation=explanation)


def _values(data, n):
    seal = data["stamp"]
    _require(len(seal) == 3 and staff._stamp(seal))
    code, sheet = staff._stamp(seal)
    rows, duration, ref = data["staff"], data["duration"], data["reference"]
    _require(1 <= len(rows) <= 6 and len(ref) == 2)
    _require(all(0 < b[1][1]-a[1][1] <= 1.65*(a[1][3]-a[1][1])
                 for group in (rows+[duration], ref) for a, b in zip(group, group[1:])))
    _require(duration[1][3] < ref[0][1][1])
    quote = staff._join([r[0] for r in rows])
    shifts, workers = staff._SHIFT.findall(quote), staff._WORKERS.findall(quote)
    _require(len(shifts) == len(workers) == 1 and staff._STAFF.match(quote))
    group = _GROUP.search(quote)
    _require(group)
    d = _DAYS.fullmatch(duration[0])
    reference = staff._join([s[0] for s in ref])
    m = _REFERENCE.fullmatch(reference)
    title = _WASTE.fullmatch(staff._join([s[0] for s in data["waste"]]))
    _require(d and m and title and len(data["waste"]) == 2)
    return dict(page=n, sheet=sheet, code=code, quote=quote, shift=int(shifts[0]), workers=int(workers[0]),
                other=int(group[1]), pos_code=group[2] or "", waste_code=title[1],
                months=d[1], days=int(d[2]), duration=duration[0], duration_box=duration[1],
                reference=reference, number=m[1], reference_boxes=[r[1] for r in ref])


def validate(data, raw, n):
    try:
        _require(type(data) is dict and data["digest"] == hashlib.sha256(raw).hexdigest()
                 and type(data["page"]) is int and data["page"] == n
                 and type(data["pages"]) is int and 1 < n < data["pages"] <= 1500)
        _require(len(data["size"]) == 2 and all(type(v) in (float, int) and 0 < v <= 2000 for v in data["size"]))
        context = _values(data, n)
        table = waste_review._report(data["table"], n+1)
        _require(table["number"] == context["number"])
        return dict(context=context, tables=[table], pages=data["pages"], evidence=data)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(_ERROR) from exc


def _compare(context, table):
    summary = table["summary"]
    _require(summary["sheet"] == context["sheet"]+1 and summary["code"] == context["code"])
    rows = {r["role"].casefold(): r for r in table["rows"]}
    _require(set(rows) == {"рабочие", "сотрудники"})
    workers, staff_count = int(rows["рабочие"]["people"]), int(rows["сотрудники"]["people"])
    notes = []
    if workers != context["workers"]:
        notes.append(f"Рабочих в смену по тексту {context['workers']}, в таблице {workers}.")
    if context["other"] != staff_count:
        notes.append(f"ИТР, служащие и охрана по тексту — {context['other']} чел., "
                     f"сотрудники в таблице — {staff_count}. Сверьте состав этих групп.")
    if context["workers"]+context["other"] != context["shift"]:
        notes.append(f"Сумма по группам в тексте ({context['workers']} + {context['other']}) "
                     f"отличается от численности в смену ({context['shift']}).")
    if context["pos_code"] and context["pos_code"].rsplit("/", 1)[0] != context["code"].rsplit("/", 1)[0]:
        notes.append(f"В абзаце указан {context['pos_code']}. Начало шифра отличается "
                     f"от шифра ООС {context['code']}. Сверьте ссылку на ПОС.")
    if staff_count+workers != context["shift"]:
        notes.append(f"Всего работников в смену по тексту {context['shift']}, в таблице {workers+staff_count}.")
    for r in rows.values():
        if int(r["days"]) != context["days"]:
            notes.append(f"{r['role']}. В тексте {context['days']} рабочих дней, в таблице {r['days']}.")
    context["notes"] = notes


def analyze(raw, page=1):
    """Вызов только из source_page под замком PDFium."""
    import pypdfium2 as pdfium
    result = page_review.run(raw, page, "staff_waste", _ERROR)
    data = result.pop("evidence")
    ctx, table = result["context"], result["tables"][0]
    try:
        with closing(pdfium.PdfDocument(raw)) as doc:
            _require(len(doc) == data["pages"])
            checks = data["stamp"]+data["waste"]+data["staff"]+[data["duration"]]+data["reference"]
            waste_summary._verify(doc, page, checks, data["size"])
        table["summary"] = waste_summary._verified(raw, data["explanation"], table)
        _compare(ctx, table)
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    pages, image = source_page._render(raw, page+1)
    _require(pages == result["pages"])
    return dict(result, image=image)


def inspect(project, answer, shown_sha):
    name = issue_sources._relative(answer.get("oos_volume"))
    first = source_page._index_entry(project, name, registered=True)
    digest = first[2]
    _require(digest and issue_sources._sha(shown_sha) == digest, _CHANGED)
    originals = [(name, digest)]
    before = _files(first[0], originals)
    original = staff.inspect(project, answer)
    last = original["hits"][1]
    result = source_page.read_page(project, name, digest, last["page"], staff_waste=True)
    _require(not result.get("missing") and original["sha256"] == digest == result["sha256"], _CHANGED)
    table, ctx = result["tables"][0], result["context"]
    _require(original["pages"] == result["pages"] and original["volume"] == table["summary"]["token"]
             and ctx["quote"] == staff._join(last["lines"])
             and all(last[k] == ctx[k] for k in ("code", "sheet", "page", "workers", "shift")))
    _require(first == source_page._index_entry(project, name, registered=True)
             and before == _files(first[0], originals, verify=True) == _files(first[0], originals), _CHANGED)
    first_hit = original["hits"][0]
    months = re.findall(r"(\d{1,3}(?:[.,]\d{1,2})?) месяцев\b", staff._join(first_hit["lines"]))
    if len(months) == 1 and Fraction(months[0].replace(",", ".")) != Fraction(ctx["months"].replace(",", ".")):
        ctx["notes"].append(f"В п. {first_hit['point']} указан срок {months[0]} мес., "
                            f"в п. {last['point']} — {ctx['months']} мес. Сверьте основание расчёта дней.")
    result.update(number=original["number"], page=table["start"])
    return result


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read(), int(sys.argv[1])))
