"""Чтение одностраничной таблицы бытовых отходов по сетке PDF, без расчётов.

Семь граф, две строки шапки. Печатные числа сохраняются строками.
Страницы с единицы, координаты в пунктах PyMuPDF от левого верхнего угла.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from ..ingest import loaders

_NUMBER = re.compile(r"таблица\s*№?\s*([0-9]+(?:\.[0-9]+)*)\.?(?=\s|$)", re.I)
_CONTINUATION = re.compile(r"(?:продолжение|окончание)\s+таблицы\s*№?\s*([0-9]+(?:\.[0-9]+)*)\.?(?=\s|$)", re.I)
_TITLE = re.compile(
    r"\s+(?:[—–-]\s*)?(?:расч[её]т\s+(?:количества\s+)?)?"
    r"(?:бытов(?:ые\s+отходы|ых\s+отходов)|тв[её]рд(?:ые\s+коммунальные\s+отходы|"
    r"ых\s+коммунальных\s+отходов)|тко)"
    r"(?:,?\s+образующ(?:ие|иеся|ихся)\s+на\s+объекте)?"
    r"(?:\s+за\s+период\s+(?:проведения\s+)?(?:строительных\s+работ|строительства))?\.?", re.I)
_NUM = r"[0-9]{1,15}(?:[,.][0-9]{1,12})?"
_NORM = re.compile(
    rf"(Рабочие|Сотрудники)\s+({_NUM})\s*\(([0-9]{{1,9}})\s*раб(?:очих|\.)\s*дней\)", re.I)
_RATIO = re.compile(rf"([0-9]{{1,9}})\s*/\s*([0-9]{{1,9}})(?:\s*=\s*({_NUM}))?")
_UNITS = {"рабочие": "на1рабочего", "сотрудники": "на1сотрудника"}
_FIELDS = {0: ("role", "N", "days"), 1: ("K", "K_printed"), 2: ("unit",),
           3: ("rho",), 4: ("people",), 5: ("V",), 6: ("M",)}
_TOTAL_FIELDS = {5: ("V", "V_per_day"), 6: ("M", "M_per_day")}


def _compact(value):
    return "".join(value.casefold().split()).replace("ё", "е").replace("³", "3")


def _header(t):
    if (t["ncol"] != 7 or len(t["xs"]) != 8 or t["head"] != 2 or not 4 <= len(t["rows"]) <= 5
            or any(len(row) != 7 for row in t["rows"])):
        return False
    a, b = t["rows"][:2]
    h = [_compact(c or "") for c in a]
    # В старых PDF символ тире может читаться как œ, а греческое ρ как \uf072.
    return (a[-1] is None and b[:5] == [None] * 5
            and [_compact(c or "") for c in b[5:]] == ["м3", "т"]
            and h[0] == "удельнаянорманакоплениябытовыхотходовn,м3/год"
            and re.fullmatch(r"[кk][œ–—-]?коэффициент,учитывающийфактическоеколичестворабочихдней"
                             r"(?:,занятыхнастроительстве)?", h[1])
            and re.fullmatch(r"расчетнаяединица(?:mj)?", h[2])
            and re.fullmatch(r"плотность[ρ\uf072]?,т/м3", h[3])
            and re.fullmatch(r"общееколичестворасчетныхединиц(?:mj)?", h[4])
            and re.fullmatch(r"количествобытовыхотходов[мm]?", h[5]))


def _boxes(page, t):
    """Шапка и подпись итога объединены. Строки данных состоят из отдельных ячеек."""
    xs, rows = t["xs"], t["rows"]
    cells = {(i, j): list(box) for i, j, box in t["cells"]}
    if (len(cells) != len(t["cells"]) or len(cells) != 8 + 7 * (len(rows) - 3) + 3
            or not all(math.isfinite(x) for x in [*xs, *t["bbox"]])
            or not all(a < b for a, b in zip(xs, xs[1:]))
            or any(len(box) != 4 for box in cells.values())
            or any((i, 5) not in cells for i in range(len(rows)))):
        return None
    last = len(rows) - 1
    ys = [cells[i, 5][1] for i in range(len(rows))] + [t["bbox"][3]]
    if (not all(a < b for a, b in zip(ys, ys[1:]))
            or any(abs(a-b) > 1 for a, b in zip((xs[0], ys[0], xs[-1]), t["bbox"][:3]))):
        return None
    for i, row in enumerate(rows):
        for j, value in enumerate(row):
            box = cells.get((i, j))
            if (i == 0 and j == 6) or (i == 1 and j < 5) or (i == last and 0 < j < 5):
                if box is not None or value is not None:
                    return None
                continue
            if not box or not value or not all(math.isfinite(x) for x in box):
                return None
            x, y, r, b = box
            right = 7 if i == 0 and j == 5 else 5 if i == last and j == 0 else j + 1
            bottom = 2 if i == 0 and j < 5 else i + 1
            expected = (xs[j], ys[i], xs[right], ys[bottom])
            if (not (0 <= x < r <= page.rect.width and 0 <= y < b <= page.rect.height)
                    or any(abs(u-v) > 1 for u, v in zip(box, expected))):
                return None
    return [[cells.get((i, j)) for j in range(7)] for i in range(len(rows))]


def _total(row):
    if not re.fullmatch(r"итого(?:построительству)?:?", _compact(row[0])):
        return None
    values = {}
    for j, name, unit in ((5, "V", "м[3³]"), (6, "M", "т")):
        total = re.fullmatch(rf"({_NUM})\s*(?:\(\s*({_NUM})\s*{unit}\s*в\s+день\))?", row[j], re.I)
        if not total:
            return None
        values[name] = total[1]
        values[name + "_per_day"] = total[2] or ""
    return values if bool(values["M_per_day"]) == bool(values["V_per_day"]) else None


def _row(row):
    norm = _NORM.fullmatch(row[0])
    k = _RATIO.fullmatch(row[1])
    if (not norm or not k or not k[1].strip("0") or not k[2].strip("0") or _compact(row[2]) != _UNITS[norm[1].casefold()]
            or not re.fullmatch("[0-9]{1,9}", row[4])
            or not all(re.fullmatch(_NUM, row[j]) for j in (3, 5, 6))):
        return None
    return dict(role=norm[1], N=norm[2], days=norm[3], K=k[1] + "/" + k[2],
                K_printed=k[3] or "", K_raw=row[1], unit=row[2], rho=row[3],
                people=row[4], V=row[5], M=row[6])


def _positions(glyphs, row, boxes, values, fields):
    """Различаем дробь и значение после =, а также итог и суточное значение."""
    positions = {}
    for j, keys in fields.items():
        x, y, r, b = boxes[j]
        chars = [(s, bb) for s, bb in glyphs if x < (bb[0]+bb[2])/2 < r and y < (bb[1]+bb[3])/2 < b]
        text = loaders.decode_garbled_text("".join(s for s, _ in chars))
        if text != "".join(row[j].split()) or len(text) != len(chars):
            return None
        start = 0
        for key in keys:
            value = "".join(values[key].split())
            if not value:
                continue
            i = text.find(value, start)
            if i < 0:
                return None
            start = i + len(value)
            left, top, right, bottom = zip(*(bb for _, bb in chars[i:start]))
            box = [min(left), min(top), max(right), max(bottom)]
            # Высота литеры включает вынос шрифта. Границу между графами не пересекаем.
            if not (x <= box[0] < box[2] <= r and y-1 <= box[1] < box[3] <= b+1):
                return None
            positions[key] = box
    return positions


def _clips_match(page, t, *, outer_right=False):
    """Текстовый слой может содержать целую цифру за пределами области печати."""
    import fitz
    bounds = fitz.Rect(t["bbox"])
    cells = [box for _, _, box in t["cells"]]
    for path in page.get_drawings(extended=True):
        if path["type"] != "clip" or not bounds.intersects(path["scissor"]):
            continue
        if len(path["items"]) != 1 or path["items"][0][0] != "re":
            return False
        # Word обычно ограничивает вывод внутренним краем рамки каждой ячейки.
        clip = path["scissor"]
        # У некоторых четырёхколоночных форм внешняя рамка листа входит
        # в сетку. Припуск направлен только наружу и не скрывает цифры.
        if not clip.contains(bounds) and not any(
                all(abs(a-b) <= 1 or (outer_right and i == 2 and b == bounds.x1 and 0 < a-b <= 2)
                    for i, (a, b) in enumerate(zip(clip, cell))) for cell in cells):
            return False
    return True


def _visible_digits(page, bounds, trace):
    """Проверка фактического оттиска каждой цифры, включая фон под текстом."""
    import fitz
    scale = 3
    if bounds.width * bounds.height * scale**2 > 12_000_000:
        return False
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, clip=bounds)
    samples = pix.samples_mv
    for span in trace:
        for code, _, _, (x, y, r, b) in span["chars"]:
            if not (48 <= code <= 57 and ((x+r)/2, (y+b)/2) in bounds):
                continue
            x0, x1 = round(scale*x) - pix.x, round(scale*r) - pix.x
            y0, y1 = round(scale*y) - pix.y, round(scale*b) - pix.y
            if not (0 <= x0 < x1 <= pix.width and 0 <= y0 < y1 <= pix.height):
                return False
            area = (x1-x0)*(y1-y0)
            if area > 100_000:
                return False
            pixels = b"".join(samples[j*pix.stride+x0:j*pix.stride+x1] for j in range(y0, y1))
            # Пустая рамка и залитая цифра одинаково ненадёжны. На контрольных
            # печатных образцах тёмные точки занимают 10–38% площади цифры.
            if max(pixels)-min(pixels) < 80 or not .03 <= sum(v < 130 for v in pixels)/area <= .8:
                return False
    return True


def _visible(page, t, *, outer_right=False, dark_text=False):
    """Отсекаем сканы, скрытый текст и пометки поверх значений, включая подпись."""
    import fitz
    bounds = fitz.Rect(t["bbox"])
    # Нижние строки над сеткой должны принадлежать именно её подписи.
    words = [w for w in page.get_text("words") if w[3] <= bounds.y0 + 1
             and bounds.x0 <= (w[0]+w[2])/2 <= bounds.x1]
    starts = [w for w in words if loaders.decode_garbled_text(w[4]).casefold() == "таблица"]
    if not starts:
        return False
    top = max(w[1] for w in starts)
    bounds.y0 = top
    if (any(bounds.intersects(im["bbox"]) for im in page.get_image_info())
            or any(bounds.intersects(a.rect) for a in page.annots())
            or any(bounds.intersects(w.rect) for w in page.widgets())):
        return False
    # На поле сетки остаются только видимые горизонтальные надписи.
    trace = [s for s in page.get_texttrace() if bounds.intersects(s["bbox"])]
    if dark_text and any((s["color"][3] < .6 if s["colorspace"] == 4 else max(s["color"]) > .4)
                         for s in trace):
        return False
    if not trace or any(s["type"] != 0 or s["opacity"] < .95 or s.get("layer")
                        or tuple(s["dir"]) != (1., 0.)
                        or (max(s["color"]) < .11 if s["colorspace"] == 4 else min(s["color"]) > .89)
                        for s in trace):
        return False
    # Тёмная подложка под цифрой скрывает её так же, как плашка поверх неё.
    # Штрихи до печати текста могут принадлежать общей рамке листа.
    for seq, (kind, box) in enumerate(page.get_bboxlog()):
        if kind not in {"fill-path", "fill-shade", "stroke-path"} or not bounds.intersects(box):
            continue
        wide = min(box[2] - box[0], box[3] - box[1]) > 1
        for span in trace:
            if (seq <= span["seqno"] and kind == "stroke-path" and fitz.Rect(box).contains(bounds)):
                continue
            if not fitz.Rect(span["bbox"]).intersects(box):
                continue
            for code, _, _, (x, y, r, b) in span["chars"]:
                # Некодированные кириллические литеры могут иметь габарит,
                # выходящий в соседнюю графу. Узкая линия сетки там допустима.
                if (wide or 48 <= code <= 57) and code != 32:
                    if (box[0] < r and box[2] > x and box[1] < b - .25*(b-y)
                            and box[3] > y + .25*(b-y)):
                        return False
    return _clips_match(page, t, outer_right=outer_right) and _visible_digits(page, bounds, trace)


def _outside(page, grids):
    """Строки, которые не попали ни в одну сетку. Не примешиваем ячейки соседней таблицы."""
    words = []
    for w in page.get_text("words"):
        x, y = (w[0]+w[2])/2, (w[1]+w[3])/2
        if w[4].strip() and not any(l <= x <= r and top <= y <= b
                                    for l, top, r, b in (g["bbox"] for g in grids)):
            words.append(w)
    return [sorted(line, key=lambda w: w[0]) for line in loaders._pdf_word_lines(words)]


def _text(words):
    return loaders.decode_garbled_text(" ".join(w[4] for w in words))


def _caption_counts(lines):
    """Второй заголовок имеет значение, даже если его сетка пропущена при разборе."""
    counts = Counter()
    for line in lines:
        # Вторая колонка страницы или штамп могут оказаться на той же высоте.
        for i, word in enumerate(line):
            if i and word[0] - line[i-1][2] < 2 * (word[3]-word[1]):
                continue
            text = _text(line[i:])
            if loaders._is_table_phrase(text):
                continue
            m = _NUMBER.match(text) or _CONTINUATION.match(text)
            if m:
                counts[m[1]] += 1
    return counts


_EXTRA_LABEL = re.compile(
    r"(?:(?:всего\s+)?итого|всего|суммарно|сумма|общий\s+итог)"
    r"(?:\s+по\s+строительству)?\s*[:.]?", re.I)


def _loose_rows(t, boxes, lines):
    """Распознаём подпись итога и числовые графы отдельно, даже на разных строках."""
    left, _, right, bottom = t["bbox"]
    height = bottom - boxes[-1][0][1]
    for line in lines:
        nearby = [w for w in line if left <= (w[0]+w[2])/2 <= right
                  and bottom < (w[1]+w[3])/2 <= bottom + 2 * height]
        if not nearby:
            continue
        text = _text(nearby)
        # Самостоятельная строка итога означает спорный конец таблицы даже
        # при смещении обеих цифр вниз. У абзаца после подписи есть сказуемое.
        label_band = _text([w for w in nearby if w[0] < t["xs"][5]-1])
        if _EXTRA_LABEL.fullmatch(text) or _EXTRA_LABEL.fullmatch(label_band):
            return True
        if _NUMBER.match(text) or _CONTINUATION.match(text):
            break
        # В PDF могут быть наложены разные строки. Их пространственная
        # сортировка перемешает подписи, но графы с числами останутся на месте.
        amounts = [w for w in nearby if w[0] >= t["xs"][5]-1 and re.fullmatch(_NUM, w[4])]
        if (len(amounts) >= 2 and (len(nearby) == len(amounts)
                                  or any(w[0] < prev[2] - 1 for prev, w in zip(nearby, nearby[1:])))):
            return True
        label = _EXTRA_LABEL.match(text)
        if label and re.fullmatch(rf"{_NUM}(?:\s+{_NUM})?", text[label.end():].strip()):
            return True
        if (re.match(r"(?:рабочие|сотрудники)\s+[0-9]", text, re.I)
                and any(w[0] >= t["xs"][4]-1 and re.match(r"[0-9]", w[4]) for w in nearby)):
            return True
    return False


def _parse(page, t, match, lines):
    if not _TITLE.fullmatch(t["caption"][match.end():]) or not _header(t):
        return None
    boxes = _boxes(page, t)
    if not boxes or _loose_rows(t, boxes, lines) or not _visible(page, t):
        return None
    import fitz
    data = page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)
    glyphs = [(ch["c"], ch["bbox"]) for block in data["blocks"] for line in block.get("lines", [])
              for span in line["spans"] for ch in span["chars"] if not ch["c"].isspace()]
    rows = []
    for i, raw in enumerate(t["rows"][2:], 2):
        last = i == len(t["rows"]) - 1
        values = _total(raw) if last else _row(raw)
        if not values:
            return None
        positions = _positions(glyphs, raw, boxes[i], values, _TOTAL_FIELDS if last else _FIELDS)
        if not positions:
            return None
        precision = {k: len(v.replace(",", ".").partition(".")[2]) for k, v in values.items()
                     if re.fullmatch(_NUM, v)}
        values.update(page=page.number+1, line=i+1, raw=raw, boxes=boxes[i],
                      positions=positions, precision=precision)
        rows.append(values)
    total = rows.pop()
    if len({r["role"].casefold() for r in rows}) != len(rows):
        return None
    return dict(number=match[1], caption=t["caption"], page=page.number+1, bbox=list(t["bbox"]),
                page_size=[page.rect.width, page.rect.height], raw=t["rows"], boxes=boxes,
                rows=rows, total=total, issues=[])


def extract(doc, page: int) -> list[dict]:
    """Документ открыт вызывающим кодом под внешней блокировкой PyMuPDF."""
    if doc.is_closed or not doc.is_pdf or doc.needs_pass:
        raise ValueError("Нужен доступный для чтения PDF.")
    if type(page) is not int or not 1 <= page <= len(doc):
        raise ValueError(f"Укажите страницу PDF от 1 до {len(doc)}.")
    target = doc[page-1]
    grids = loaders.pdf_page_tables(target, loaders.decode_garbled_text)
    numbered = [(grid, _NUMBER.match(grid["caption"])) for grid in grids]
    # Считаем повторы до отбраковки строк. Вторая сетка может быть неполной.
    numbers = Counter(m[1] for _, m in numbered if m)
    if not numbers:
        return []
    lines = _outside(target, grids)
    captions = _caption_counts(lines)
    tables = []
    for grid, m in numbered:
        if m and numbers[m[1]] == 1 and captions[m[1]] == 1:
            t = _parse(target, grid, m, lines)
            if t:
                tables.append(t)
    return tables
