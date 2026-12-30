"""Разбор первой графы таблицы параметров из оригинала УПРЗА.

Текстовый индекс даёт номера и адреса для поиска. Сам по себе номер
не означает ни участия в расчёте, ни наличия соответствующей строки.
"""

from __future__ import annotations

import re
from collections import defaultdict
from contextlib import closing

from .docx_writer import decode_garbled

_MEANING = {
    "+": "Учитывается без исключения из фона",
    "%": "Учитывается с исключением из фона",
    "-": "Не учитывается, вклад исключается из фона",
    "": "Не учитывается по легенде (графа пуста)",
    None: "Отметка не подтверждена",
}
_TITLE = re.compile(r"(?im)^\s*Параметры\s+источников\s+выбросов\s*$")
_LOT = re.compile(r"№\s*пл(?:ощадки)?\.?\s*:?\s*(\d+)\s*,?\s*№\s*цеха\s*:?\s*(\d+)\b", re.I)


def _clean(text):
    return (
        decode_garbled(text)
        .replace("ʋ", "№")
        .replace("ɺ", "ё")
        .replace("\xad", "-")
        .replace("\u037e", ";")
        .replace("\xa0", " ")
    )


def _norm(s):
    return " ".join(s.lower().replace("ё", "е").split())


def _heading(text, number):
    if not re.search(r"(?im)^\s*УПРЗА\b", text):
        return None
    parts = []
    for field in (
        r"вид\s*:\s*(\d+)\s*,\s*([^\n]+)",
        r"вр\s*:\s*(\d+)\b",
        r'расч[её]т\s*:\s*[«"]([^»"\n]+)[»"]',
    ):
        hits = re.findall(r"(?im)^[ \t]*" + field, text)
        if len(hits) != 1:
            return None
        parts.append(hits[0])
    (kind, period), variant, method = parts
    if not re.match(
        r"(?:расчет рассеивания|упрощенный расчет среднегодовых концентраций)\b", _norm(method)
    ) or not _norm(period):
        return None
    return dict(hd=number, kind=kind, period=_norm(period), variant=variant, method=method.strip())


def _legend(text):
    """Только явные соответствия из легенды данного блока."""
    rules = {
        "%": "источник учитывается с исключением из фона",
        "+": "источник учитывается без исключения из фона",
        "-": "источник не учитывается и его вклад исключается из фона",
        "": "при отсутствии отметок источник не учитывается",
    }
    text = _norm(text)
    head = re.split(r"типы источников\s*:|учет при расч", text, 1)[0]
    if re.search(r"\b(?:знак|отметка|исключить|обозначает)\b", text[len(head) :]):
        return False
    for key, words in rules.items():
        marker = r'["«]' + re.escape(key) + r'["»]\s*[-–—]\s*' if key else ""
        if len(re.findall(marker + words + r"(?=[;.]|$)", head)) != 1:
            return False
    return len(re.findall(r'["«][%+\-]["»]\s*[-–—]', head)) == 3 and head.count("при отсутствии отметок") == 1


def _grid(page):
    """Прямые и отдельные сегменты ячеек в PDF с текстовым слоем."""
    vertical, horizontal = [], []

    def line(x, y, r, b):
        if abs(x - r) < 1.6 and abs(y - b) > 4:
            vertical.append(((x + r) / 2, min(y, b), max(y, b)))
        if abs(y - b) < 1.6 and abs(x - r) > 4:
            horizontal.append(((y + b) / 2, min(x, r), max(x, r)))

    for path in page.get_drawings():
        for item in path["items"]:
            if item[0] == "l":
                line(*item[1], *item[2])
            elif item[0] == "re":
                x, y, r, b = item[1]
                if r - x < 1.6 or b - y < 1.6:
                    line(x, y, r, b)
                else:
                    line(x, y, x, b)
                    line(r, y, r, b)
                    line(x, y, r, y)
                    line(x, b, r, b)
    return vertical, horizontal


def _bounds(lines, pos):
    ans = []
    for p in sorted(x for x, lo, hi in lines if lo <= pos <= hi):
        if not ans or p - ans[-1] > 1.35:
            ans.append(p)
    return ans


def _cells(text, columns, top, bottom):
    items = [[] for _ in columns[:-1]]
    for x, y, r, b, s in text:
        if not top < (y + b) / 2 < bottom:
            continue
        for i, (left, right) in enumerate(zip(columns, columns[1:])):
            if left < (x + r) / 2 < right:
                if x < left - 1 or r > right + 1 or y < top - 1 or b > bottom + 1:
                    return []
                items[i].append((round(y), x, s))
    return [" ".join(t for _, _, t in sorted(v)) for v in items]


def _strip(words, grid, word, offset):
    x, y, r, b, s = word
    cx, cy = (x + r) / 2, (y + b) / 2
    vertical, horizontal = grid
    xs = _bounds(vertical, cy)
    ix = sum(p < cx for p in xs) - offset - 1
    cols = xs[ix : ix + 7]
    ys = _bounds(horizontal, cx)
    iy = sum(p < cy for p in ys)
    if ix < 0 or len(cols) != 7 or not 0 < iy < len(ys):
        return None
    top, bottom = ys[iy - 1 : iy + 1]
    if min(right - left for left, right in zip(cols, cols[1:])) < 6 or not 6 < bottom - top < 100:
        return None
    for left, right in zip(cols, cols[1:]):
        edges = _bounds(horizontal, (left + right) / 2)
        if not all(any(abs(x - e) < 1.4 for x in edges) for e in (top, bottom)):
            return None
    for edge in cols:
        end = top
        for a, b in sorted((a, b) for x, a, b in vertical if abs(x - edge) < 1.4 and b > top):
            if a > end + 1.4:
                break
            end = max(b, end)
            if end >= bottom - 1.4:
                break
        if end < bottom - 1.4:
            return None
    cells = _cells(words, cols, top, bottom)
    if cells:
        return cells, cols, top, bottom


def _header(words, grid):
    matches = []
    for w in words:
        if _norm(w[4]) not in ("вар.", "вар"):
            continue
        row = _strip(words, grid, w, 3)
        if not row:
            continue
        cells, cols, top, bottom = row
        labels = [re.sub(r"[\s.]+", "", _norm(s)) for s in cells]
        if labels[:5] == ["учетприрасч", "№ист", "наименованиеисточника", "вар", "тип"] and labels[5] in (
            "высотаист(м)",
            "высота(м)",
        ):
            matches.append((cols, bottom))
    return matches[0] if len(matches) == 1 else None


def _sites(words):
    sites = []
    for x, y, r, b, s in words:
        if not re.search(r"(?:^|№\s*|\s)(?:пл\.|площадк[аи]\b|цех[а]?\b)", s, re.I):
            continue
        line = " ".join(w[-1] for w in sorted(words) if abs((w[1] + w[3] - y - b) / 2) < 3)
        matches = _LOT.findall(line)
        center = (y + b) / 2
        if not any(abs(mark - center) < 3 for mark, _ in sites):
            sites.append((center, matches[0] if len(matches) == 1 else None))
    return sorted(sites, key=lambda t: t[0])


def _flag(image, row, scale):
    """Пустота подтверждается белым растром внутри рамки. Неизвестный знак не пустота."""
    cells, cols, top, bottom = row
    value = cells[0].strip().replace("−", "-").replace("–", "-")
    if value not in _MEANING:
        return None
    box = tuple(round(n * scale) for n in (cols[0] + 1.3, top + 1.3, cols[1] - 1.3, bottom - 1.3))
    if not (0 <= box[0] < box[2] <= image.width and 0 <= box[1] < box[3] <= image.height):
        return None
    with image.crop(box) as part:
        ink = part.getextrema()[0]
        if value == "":
            return "" if ink >= 248 else None
        mask = part.point(lambda k: 255 if k < 160 else 0)
        bounds = mask.getbbox()
        if not bounds:
            return None
        with mask.crop(bounds) as glyph:
            w, h = glyph.size
            if min(w, h) < 2 or max(w, h) > 90:
                return None
            dark = {(x, y) for x in range(w) for y in range(h) if glyph.getpixel((x, y))}
            across = max(sum((x, y) in dark for x in range(w)) for y in range(h))
            down = max(sum((x, y) in dark for y in range(h)) for x in range(w))
            if value == "-" and (w < 5 or w < 2 * h or across < w * 0.85):
                return None
            if value == "+" and (
                min(w, h) < 6 or not 0.72 < w / h < 1.38 or across < w * 0.85 or down < h * 0.85
            ):
                return None
            if value == "%" and (
                min(w, h) < 9
                or not 0.55 < w / h < 1.65
                or across > w * 0.89
                or down > h * 0.89
                or len(dark) < 0.18 * w * h
                or len(dark) > 0.65 * w * h
            ):
                return None
    return value


def _obscured(page):
    """Отказываемся от атрибуции на листах со скрытым или закрытым текстом.

    Рамки, проведённые штрихом, не закрашивают содержимое всей таблицы.
    Проверять надо и заголовки, в том числе расположенные на другом листе.
    """
    import fitz

    masks = [
        (i, fitz.Rect(b))
        for i, (kind, b) in enumerate(page.get_bboxlog())
        if kind in {"fill-path", "fill-shade", "fill-image"} and b[2] - b[0] > 1.5 and b[3] - b[1] > 1.5
    ]
    for span in page.get_texttrace():
        covered = [box for i, box in masks if i > span["seqno"] and box.intersects(span["bbox"])]
        color = span.get("color")
        hidden = (
            span["type"] != 0
            or span["opacity"] < 0.99
            or not color
            or len(color) not in (1, 3)
            or max(color) > 0.66
        )
        if not hidden and not covered:
            continue
        for code, _, _, (x, y, r, b) in span["chars"]:
            if chr(code).isspace():
                continue
            if hidden or any(((x + r) / 2, (y + b) / 2) in box for box in covered):
                return True
    return False


def _reference(doc, number, text):
    if re.search(r"(?im)^\s*(?:предприятие\s*:|УПРЗА\b|вид\s*:|вр\s*:|расч[её]т\s*:)", text):
        return None
    if number < 2:
        return None
    prior = doc[number - 2]
    if prior.rotation or _obscured(prior):
        return None
    heading = _heading(_clean(prior.get_text()), number - 1)
    if not heading or len(_TITLE.findall(text)) != 1 or not _legend(text):
        return None
    types = {}
    for code, label in re.findall(r"(?m)^\s*(\d{1,2})\s*[-–—]\s*([^;\n]{1,90})[;.]?\s*$", text):
        types[code] = label.strip().rstrip(".") if code not in types else ""
    return dict(**heading, legend_pdf=number, types=types)


def _records(doc, visual, wanted):
    result = []
    prev = None
    reference = site = structure = None
    for number in sorted(wanted):
        if not 1 <= number <= len(doc):
            continue
        page = doc[number - 1]
        text = _clean(page.get_text())
        if prev != number - 1 or re.search(
            r"(?im)^\s*(?:вид\s*:|вр\s*:|выбросы источников по веществам|предприятие\s*:|УПРЗА\b|расч[её]т\s*:)",
            text,
        ):
            reference = site = structure = None
        prev = number
        if page.rotation or _obscured(page):
            reference = None
            continue
        if _TITLE.search(text):
            reference = _reference(doc, number, text)
            structure = site = None
        if not reference:
            continue
        words = [(x, y, r, b, _clean(s)) for x, y, r, b, s, *_ in page.get_text("words")]
        grid = _grid(page)
        head = _header(words, grid)
        if head:
            structure, after = head
        elif structure and "наименование источника" not in _norm(text):
            after = 0
        else:
            reference = None
            continue
        events = _sites(words)
        candidates = []
        for w in words:
            if w[4] not in wanted[number] or w[1] < after:
                continue
            row = _strip(words, grid, w, 1)
            if not row:
                continue
            cells, cols, top, bottom = row
            if cells[1] != w[4] or max(abs(a - b) for a, b in zip(cols, structure)) > 1.5:
                continue
            _, iza, name, var, kind, h = cells
            if not (
                re.fullmatch(r"\d{4,6}", iza)
                and 1 <= len(name) <= 180
                and re.search(r"[а-яёa-z]", name, re.I)
                and re.fullmatch(r"\d{1,5}", var)
                and re.fullmatch(r"\d{1,2}", kind)
                and re.fullmatch(r"\d{1,5}(?:[.,]\d+)?", h)
            ):
                continue
            candidates.append(row)
        if not candidates or page.rect.width > 1600 or page.rect.height > 1600:
            reference = None
            continue
        scale = 3
        with closing(visual[number - 1]) as sheet:
            if any(abs(a - b) > 1 for a, b in zip(sheet.get_size(), (page.rect.width, page.rect.height))):
                reference = None
                continue
            with closing(sheet.render(scale=scale)) as bitmap, bitmap.to_pil() as pil:
                image = pil.convert("L")
        with image:
            for row in sorted(candidates, key=lambda v: v[2]):
                cells, cols, top, bottom = row
                while events and events[0][0] < top:
                    _, numbers = events.pop(0)
                    site = (*numbers, number) if numbers else None
                if not site:
                    continue
                _, iza, name, var, kind, h = cells
                flag = _flag(image, row, scale)
                result.append(
                    dict(
                        **{k: v for k, v in reference.items() if k != "types"},
                        site=site[0],
                        shop=site[1],
                        site_pdf=site[2],
                        iza=iza,
                        name=name,
                        var=var,
                        type=kind,
                        type_name=reference["types"].get(kind, ""),
                        h=h,
                        flag=flag,
                        meaning=_MEANING[flag],
                        pdf=number,
                        top=round(top / page.rect.height, 6),
                        bottom=round(bottom / page.rect.height, 6),
                    )
                )
        if events:
            numbers = events[-1][1]
            site = (*numbers, number) if numbers else None
    return result


def inspect_pdf(path, mentions):
    """Только страницы параметров и соседний заголовок. Номер из диапазона не подставляется."""
    from .source_page import _PDF_LOCK

    wanted = defaultdict(set)
    for it in mentions:
        for page in it.get("pages_params") or ():
            if type(page) is int and page > 0:
                wanted[page].add(str(it["iza"]))
    if not wanted:
        return []
    import fitz
    import pypdfium2 as pdfium

    with _PDF_LOCK, fitz.open(str(path)) as doc, closing(pdfium.PdfDocument(str(path))) as visual:
        if len(doc) != len(visual):
            return []
        return _records(doc, visual, wanted)


def participation(root, originals, mentions):
    """Указатели из индекса и наблюдения по PDF хранятся отдельно."""
    from ..pipeline.volumes import volume_token
    from . import issue_sources as docs

    by_file = defaultdict(list)
    for it in mentions:
        by_file[it["file"]].append(it)
    result = []
    for name, items in by_file.items():
        digest = originals.get(name) if name.lower().endswith(".pdf") else None
        found = defaultdict(list)
        if digest:
            try:
                for row in inspect_pdf(docs._upload(root, name), items):
                    found[(row["iza"], row["pdf"])].append(row)
            except (RuntimeError, ValueError, OSError, ImportError, OverflowError):
                # Старая выгрузка должна работать и для неподдерживаемой вёрстки.
                found.clear()
        for it in items:
            pages = it.get("pages_params") or [None]
            cited = it.get("pages_text") or []
            common = dict(
                file=name,
                volume=volume_token(name) or name,
                iza=it["iza"],
                sha=digest,
                mention=cited[0] if cited else None,
            )
            for page in pages:
                matches = found.get((it["iza"], page))
                if matches:
                    result.extend(
                        dict(common, **r, status="read" if r["flag"] is not None else "unknown")
                        for r in matches
                    )
                else:
                    if page or it.get("in_params"):
                        message = "Проверьте таблицу и её легенду вручную"
                    elif it.get("only_range"):
                        message = "Только в диапазоне, отдельная строка параметров не найдена"
                    else:
                        message = "Строка параметров не найдена"
                    result.append(
                        dict(
                            **common,
                            pdf=page,
                            name=it.get("name") or "",
                            status="missing",
                            flag=None,
                            meaning=message,
                        )
                    )
    _mark_repeated(result)
    from . import uprza_names

    books = defaultdict(list)
    for row in result:
        if row.get("sha"):
            books[row["file"]].append(row)
    for name, rows in books.items():
        try:
            uprza_names.inspect_pdf(docs._upload(root, name), by_file[name], rows)
        except (RuntimeError, ValueError, OSError, ImportError, OverflowError):
            # Не терять уже проверенные знаки при ошибке чтения описаний.
            continue
    return result


def _mark_repeated(rows):
    """Не выбирать один из двух знаков у одного источника в одном расчёте."""
    groups = defaultdict(list)
    for row in rows:
        if row.get("hd"):
            key = tuple(row[k] for k in ("file", "hd", "kind", "variant", "site", "shop", "iza", "var"))
            groups[key].append(row)
    for group in groups.values():
        if len(group) < 2:
            continue
        different = len({r["flag"] for r in group}) > 1
        reason = "Отметки расходятся" if different else "Проверьте повтор номера"
        for row in group:
            row["status"] = "repeat"
            row["meaning"] = f"{reason} в одном расчёте. {row['meaning']}"


def assignment(entries):
    if not entries:
        return []
    lines = [
        "",
        "УЧАСТИЕ ИСТОЧНИКОВ В РАСЧЁТЕ ПО ТАБЛИЦАМ ТОМА",
        "Сверьте с оригиналом. Знак относится к указанному варианту и периоду.",
        "Не переносите его на другой расчёт по совпадению номера. Адреса — физические страницы PDF.",
        "Номер из диапазона не заменяет параметры. Тип источника сверяйте по легенде выбранного тома.",
    ]
    current = None
    for r in sorted(entries, key=lambda x: (x["file"], x.get("hd") or 10**9, x.get("pdf") or 0, x["iza"])):
        group = r["file"], r.get("hd"), r.get("legend_pdf")
        if group != current:
            lines += ["", group[0]]
            current = group
            if group[1]:
                lines += [
                    f"  {r['period']} · ВИД {r['kind']} · ВР {r['variant']} · {r['method']}",
                    f"  Заголовок PDF {r['hd']}, легенда PDF {r['legend_pdf']}",
                ]
            else:
                lines += ["  Требуют проверки вручную"]
        if not r.get("hd"):
            ref = r.get("pdf") or r.get("mention")
            lines.append(
                f"  ИЗА {r['iza']} — {r['meaning']}." + (f" См. PDF {ref}." if ref and r["sha"] else "")
            )
            continue
        sign = {None: "?", "": "пусто"}.get(r["flag"], r["flag"])
        lines += [
            f"  ИЗА {r['iza']} · {r['name']} · [{sign}] {r['meaning']} · PDF {r['pdf']}",
            f"    Площадка {r['site']}, цех {r['shop']} (PDF {r['site_pdf']}), вариант источника {r['var']}, "
            f"тип {r['type']} {r['type_name']}, высота {r['h']} м.",
        ]
        if r.get("counterpart"):
            lines.append(
                f"    Сверьте с ИЗА {r['counterpart']}. В параметрах названия двух источников "
                "стоят в обратном порядке относительно описания."
            )
            for d in r["descriptions"]:
                lines.append(f"    Описание · PDF {d['pdf']} · {d['name']}")
    return lines


def read_page(request):
    """По присланному номеру строки находим страницу из той же описи на диске."""
    from . import source_page, uprza_delivery

    if not isinstance(request, dict):
        raise ValueError("Выберите строку в последней выгрузке УПРЗА.")
    project, revision = request.get("project"), request.get("revision")
    part, index = request.get("part"), request.get("index")
    if (
        not isinstance(project, str)
        or not project.strip()
        or not revision
        or type(index) is not int
        or index < 0
        or part not in ("pdf", "hd", "site_pdf", "legend_pdf", "mention", "description", "traffic")
    ):
        raise ValueError("Выберите строку в последней выгрузке УПРЗА.")

    def entry():
        saved = uprza_delivery.previous(project)
        if not saved or saved.get("revision") != revision:
            raise ValueError("Выгрузка изменилась. Откройте вкладку УПРЗА заново.")
        items = saved.get("traffic_rows", []) if part == "traffic" else saved["report"].get("participation", [])
        if index >= len(items):
            raise ValueError("Источник не найден в этой выгрузке.")
        return items[index]

    row = entry()
    number = row.get(part)
    if part == "traffic":
        from . import uprza_road_pages

        number = uprza_road_pages.resolve(row, request.get("ref"))
    if part == "description":
        position = request.get("position")
        descriptions = row.get("descriptions") or []
        if type(position) is not int or not 0 <= position < len(descriptions):
            raise ValueError("Выберите подпись источника в последней выгрузке.")
        number = descriptions[position].get("pdf")
    if type(number) is not int or number < 1 or not row.get("sha"):
        raise ValueError("Нет проверенного адреса. Откройте оригинал тома.")
    result = source_page.read_page(project, row["file"], row["sha"], number)
    if result.get("missing"):
        raise ValueError("Верните оригинал PDF в проект для проверки строки.")
    if row != entry():
        raise ValueError("Выгрузка изменилась за время просмотра. Откройте вкладку заново.")
    return result
