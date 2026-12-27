"""Чтение двух связанных таблиц ПОС по запросу о численности строителей."""
from __future__ import annotations

import hashlib
import math
import re
import sys
from contextlib import closing
from decimal import Context, Decimal, localcontext
from pathlib import PurePosixPath

from ..pipeline.volnum import file_volume_token
from . import issue_sources, page_review, source_page, staff_review as oos

_ERROR = ("Не удалось подтвердить обе таблицы ПОС. Проверьте заголовки, штампы, "
          "границы строк и единицы по оригиналу.")
_CHOICE = ("В объекте нужен один действующий PDF указанного тома ПОС. "
           "Сверьте номер тома, редакцию и индекс.")
_CHANGED = "Документы изменились. Заново откройте численность в ООС и сверьте редакцию ПОС."
_MAIN = "Максимальное количество работающих"
_CHECK = "Максимальная численность работающих"
_TOPICS = (r"Обоснование потребности строительства в рабочих кадрах",
           r"Технико-экономические показатели ПОС\.?")
_CAPTIONS = ("Рабочие", "ИТР", "Служащие", "МОП", "Рабочие в наиболее многочисленную смену")
_CODE = r"[\w./–—-]{2,100}/ПОС\d*"


def _require(ok, msg=_ERROR):
    if not ok:
        raise ValueError(msg)


def _stamp(page, rows, code):
    # В этих штампах под надписями лежат отдельные картинки. Допускаем
    # подложку до текста, но не изображение или заливку поверх надписи.
    import fitz
    _require(len(rows) >= 9 and rows[3][0] == code+"-ПЗ" and rows[7][0] == "Лист"
             and re.fullmatch(r"[1-9]\d{0,4}", rows[8][0]))
    stamp = [rows[i] for i in (3, 7, 8)]
    _require(stamp[0][1][2] < stamp[1][1][0] and stamp[1][1][3] < stamp[2][1][1]
             and stamp[1][1][0] < (stamp[2][1][0]+stamp[2][1][2])/2 < stamp[1][1][2])
    trace, log = page.get_texttrace(), page.get_bboxlog()
    for index, (_, box, visible) in enumerate(stamp):
        band = fitz.Rect(box)
        # Справа от номера листа или шифра могла оказаться ещё одна цифра
        # вне исходного текстового блока.
        mid = (band.y0+band.y1)/2
        left = page.rect.width*(.8 if index else .41)
        _require(not any(r not in stamp and r[1][1] < mid < r[1][3] and r[1][2] > left for r in rows))
        images = [im["bbox"] for im in page.get_image_info() if im["bbox"][1] < mid < im["bbox"][3]
                  and im["bbox"][2] > left]
        _require(not images or len(images) == 1 and band.intersects(images[0]))
        _require(visible and page.rect.contains(band) and band.y0 > .8*page.rect.height)
        spans = [s for s in trace if band.intersects(s["bbox"])]
        _require(spans and all(s["type"] == 0 and s["opacity"] == 1 for s in spans))
        for kind, rect in log[min(s["seqno"] for s in spans):]:
            _require(kind == "fill-text" or not band.intersects(rect))
    return stamp


def _cells(page, rows, idx, table):
    """Проверяем всю ширину ячеек, включая свободное место за единицей измерения."""
    import fitz
    graphics = page.get_drawings()
    images = page.get_image_info()
    outside = rows[:idx]+rows[idx+len(table):]
    for i in range(0, len(table), 3):
        if i >= 18:
            break
        group = table[i:i+(4 if i == 15 else 3)]
        _require(len(group) == (4 if i == 15 else 3))
        y, b = group[-2][1][1::2]
        fences = sorted((g["rect"] for g in graphics if g["type"] == "f"
                         and g["rect"].width < 1.6 and g["rect"].y0 <= y and b <= g["rect"].y1
                         and g["rect"].x0 > page.rect.width*.08), key=lambda r: r.x0)
        _require(len(fences) == 4)
        top, bottom = fences[0].y0, fences[0].y1
        _require(all(abs(r.y0-top) < 1 and abs(r.y1-bottom) < 1 for r in fences))
        band = fitz.Rect(fences[0].x1, top, fences[-1].x0, bottom)
        _require(not any(band.intersects(box) for _, box, _ in outside))
        _require(not any(band.intersects(im["bbox"]) for im in images))
        for k, (_, box, _) in enumerate(group):
            col = max(0, 3-len(group)+k)
            _require(fences[col].x1 < box[0] and box[2] < fences[col+1].x0
                     and top-1 <= box[1] and box[3] <= bottom+1)
        for k in range(3):
            interior = fitz.Rect(fences[k].x1+.5, top+.5, fences[k+1].x0-.5, bottom-.5)
            _require(not any(interior.intersects(g["rect"]) for g in graphics
                             if g["type"] != "fs" or g["seqno"] != 0))


def _find(doc, page, code, rows, idx, kind):
    import fitz
    table = rows[idx:idx+(3 if kind else 19)]
    stamp = _stamp(page, rows, code)
    oos._visible(page, table, framed=True)
    _cells(page, rows, idx, table)
    area = fitz.Rect(table[0][1])
    for _, box, _ in table:
        area |= fitz.Rect(box)
    # Обрывки, вторая цифра в ячейке и наложенные строки недопустимы.
    _require(not any(area.intersects(b) for _, b, _ in rows[:idx]+rows[idx+len(table):]))
    head_page, prior = page, rows[:idx]
    head_stamp = stamp
    for step in (0, 1):
        headers = [r for r in prior if oos._HEADER.fullmatch(r[0])]
        if headers:
            header = headers[-1]
            oos._visible(head_page, [header], framed=True)
            oos._standalone(head_page, rows if not step else prior, [header])
            _require(header[1][1] > 45 and (step or header[1][3] <= area.y0))
            break
        _require(not step and page.number >= 1)
        head_page = doc[page.number-1]
        prior = oos._records(head_page)
        head_stamp = _stamp(head_page, prior, code)
    return dict(page=page.number+1, heading_page=head_page.number+1, stamp=stamp,
                head_stamp=head_stamp, heading=header, size=[page.rect.width, page.rect.height], table=table)


def _review(raw):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        _require(not doc.is_repaired and not doc.needs_pass and 1 <= len(doc) <= 1500)
        title = oos._title(doc, "ПОС")
        hits = []
        for page in doc:
            text = page.get_text()
            if "Максимальн" not in text:
                continue
            rows = oos._records(page)
            for i, (s, *_) in enumerate(rows):
                if s in (_MAIN, _CHECK):
                    _require(len(hits) < 2)
                    hits.append(_find(doc, page, title["code"], rows, i, int(s == _CHECK)))
        return dict(pages=len(doc), digest=hashlib.sha256(raw).hexdigest(), title=title, hits=hits)


def _row(record, size):
    _require(isinstance(record, list) and len(record) == 3 and record[2] is True)
    s, box, _ = record
    _require(type(s) is str and 0 < len(s) <= 220 and "\n" not in s)
    _require(isinstance(box, list) and len(box) == 4 and
             all(type(n) in (float, int) and math.isfinite(n) for n in box))
    x, y, r, b = box
    _require(0 <= x < r <= size[0] and 0 <= y and 5 < b-y and b <= size[1])
    return s


def _table(rows, size, kind):
    _require(isinstance(rows, list) and len(rows) == (3 if kind else 19))
    texts = [_row(r, size) for r in rows]
    _require(texts[0] == (_CHECK if kind else _MAIN))
    start = 0
    values = []
    center = None
    last = 0
    for i in range(1 if kind else 6):
        end = start+(4 if i == 5 else 3)
        label, number, unit = texts[start], texts[end-2], texts[end-1]
        if i:
            _require(re.fullmatch(_CAPTIONS[i-1]+r" (?:100|\d{1,2}(?:,\d{1,3})?)%", label))
        if i == 5:
            _require(re.fullmatch(r"\(мужчины (?:100|\d{1,2})%\)", texts[start+1]))
        _require(re.fullmatch(r"(?:0|[1-9]\d{0,4})", number) and unit in ("чел", "чел."))
        labels = [r[1] for r in rows[start:end-2]]
        num, u = rows[end-2][1], rows[end-1][1]
        x, y = (num[0]+num[2])/2, (num[1]+num[3])/2
        _require(all(b[2] < num[0] < num[2] < u[0] for b in labels))
        _require(last < min(labels[0][1], num[1], u[1]) and abs(y-(u[1]+u[3])/2) < 2
                 and abs(y-(labels[0][1]+labels[-1][3])/2) < 2)
        _require(center is None or abs(x-center) < 3)
        if i == 5:
            _require(labels[0][1] < labels[1][1] <= labels[0][3]+4)
        center, last = x, max(labels[-1][3], num[3], u[3])
        values.append(int(number))
        start = end
    _require(values[0] > 0)
    return values


def _sheet(rows, code, size):
    _require(isinstance(rows, list) and len(rows) == 3)
    seal, word, number = [_row(r, size) for r in rows]
    _require(seal == code+"-ПЗ" and word == "Лист" and re.fullmatch(r"[1-9]\d{0,4}", number))
    return int(number)


def validate(result, raw):
    _require(isinstance(result, dict) and set(result) == {"pages", "digest", "title", "hits"})
    pages = result["pages"]
    _require(type(pages) is int and 1 <= pages <= 1500 and result["digest"] == hashlib.sha256(raw).hexdigest())
    t = result["title"]
    _require(isinstance(t, dict) and set(t) == {"token", "pk", "code", "count"}
             and type(t["count"]) is int and t["count"] in (1, 2)
             and all(type(t[k]) is str for k in ("token", "pk", "code"))
             and re.fullmatch(r"\d+(?:\.\d+){1,4}", t["token"])
             and re.fullmatch(r"[1-9]\d{0,2}", t["pk"]) and re.fullmatch(_CODE, t["code"]))
    _require(isinstance(result["hits"], list) and len(result["hits"]) == 2)
    hits = []
    for i, h in enumerate(result["hits"]):
        _require(isinstance(h, dict) and set(h) == {
            "page", "heading_page", "heading", "stamp", "head_stamp", "size", "table"})
        n, head, size = h["page"], h["heading_page"], h["size"]
        _require(type(n) is int and type(head) is int and 1 <= head <= n <= pages and n-head <= 1)
        _require(isinstance(size, list) and len(size) == 2 and
                 all(type(v) in (float, int) and 0 < v <= 2000 for v in size))
        header = _row(h["heading"], size)
        match = oos._HEADER.fullmatch(header)
        _require(match and re.fullmatch(_TOPICS[i], match[2], re.I))
        sheet = _sheet(h["stamp"], t["code"], size)
        _require(sheet-_sheet(h["head_stamp"], t["code"], size) == n-head)
        values = _table(h["table"], size, i)
        hits.append(dict(h, sheet=sheet, point=match[1], header=header, values=values,
                         boxes=[r[1] for r in h["table"]], lines=[r[0] for r in h["table"]]))
    a, b = hits
    _require(a["page"] < b["heading_page"] and a["sheet"] < b["sheet"] and a["point"] != b["point"])
    return dict(pages=pages, title=t, hits=hits)


def _verify_pages(raw, result):
    import pypdfium2 as pdfium
    with closing(pdfium.PdfDocument(raw)) as doc:
        _require(len(doc) == result["pages"])
        t = result["title"]
        for i in range(t["count"]):
            with closing(doc[i]) as page, closing(page.get_textpage()) as text:
                lines = [s.strip().replace("\u00ad", "-") for s in text.get_text_range().splitlines()]
                _require(t["code"] in lines and any(re.fullmatch(
                    r"Том\s*№?\s*"+re.escape(t["token"]), s, re.I) for s in lines))
        for h in result["hits"]:
            for n, records in ((h["page"], h.pop("table")+h.pop("stamp")),
                               (h["heading_page"], [h.pop("heading")]+h.pop("head_stamp"))):
                with closing(doc[n-1]) as page, closing(page.get_textpage()) as text:
                    _require(all(abs(a-b) < .1 for a, b in zip(h["size"], page.get_size())))
                    height = page.get_height()
                    for s, (x, y, right, bottom), _ in records:
                        actual = text.get_text_bounded(x, height-bottom+2, right, height-y-2)
                        _require(s == actual.strip().replace("\xa0", " ").replace("\u00ad", "-"))


def analyze(raw, page=1):
    """Фрагменты и изображения получены из одних байтов под замком PDFium."""
    result = page_review.run(raw, page, "staff_pos", _ERROR)
    try:
        _verify_pages(raw, result)
    except Exception as exc:
        raise ValueError(_ERROR) from exc
    for hit in result["hits"]:
        pages, image = source_page._render(raw, hit["page"])
        _require(pages == result["pages"])
        hit["image"] = image
    return result


def _match(name, token):
    base = PurePosixPath(name.replace("\\", "/")).name
    return (base.lower().endswith(".pdf") and file_volume_token(base) == token
            and re.search(r"(?<![а-яё])ПОС\d*(?![а-яё])", base, re.I))


def _source(project, answer, token, root):
    # Нельзя заменять ссылку источником из другой папки или иной редакцией
    # с тем же номером тома. При отсутствии ссылки возможен один оригинал.
    refs = [s for s in answer.get("sources") or () if isinstance(s, dict)
            and isinstance(s.get("file"), str) and _match(s["file"], token)]
    index = issue_sources._read_json(root / "index_state.json")
    disabled = issue_sources._editions(root, ())
    matches = [(issue_sources._relative(k), v) for k, v in index["files"].items()
               if _match(k, token) and k.replace("\\", "/").casefold() not in disabled]
    _require(len(matches) == 1, _CHOICE)
    name, info = matches[0]
    entry = source_page._index_entry(project, name, registered=True)
    sha = entry[2]
    _require(sha and entry[:2] == (root, index.get("index_generation"))
             and sha == issue_sources._sha(info.get("raw_sha")), _CHANGED)
    expected = None
    for s in refs:
        _require(issue_sources._relative(s["file"]) == name, _CHOICE)
        _require(all(not s.get(k) or issue_sources._sha(s[k]) == sha for k in ("raw_sha", "sha256"))
                 and (not s.get("version") or s["version"] == info.get("version")), _CHANGED)
        if s.get("doc_sha"):
            if expected is None:
                ctx = issue_sources._index(project, index, disabled)
                expected = issue_sources._document(project, name, ctx)[2]
            _require(expected and expected == issue_sources._sha(s["doc_sha"]), _CHANGED)
    return name, entry


def _show(value):
    s = format(value, "f")
    return (s.rstrip("0").rstrip(".") if "." in s else s).replace(".", ",")


def _shares(main, notes):
    """Доли из четырёх категорий и отдельно две возможные базы строки смены."""
    with localcontext(Context(prec=24)):
        return _breakdown(main, notes)


def _breakdown(main, notes):
    numbers, lines = main["values"], main["lines"]
    total, workers, *_, shift = numbers
    percents = []
    for i, caption in enumerate(_CAPTIONS, 1):
        m = re.fullmatch(re.escape(caption)+r" (100|[0-9]{1,2}(?:,[0-9]{1,3})?)%", lines[3*i])
        _require(m)
        percents.append(Decimal(m[1].replace(",", ".")))

    def row(label, base, pct, printed):
        exact = base*pct/100
        # Учитываем оба соседних целых без навязывания правила округления.
        close = abs(exact-printed) < 1
        return dict(label=label, base=base, percent=_show(pct), result=_show(exact),
                    printed=printed, adjacent=close)

    categories = [row(label, total, pct, n)
                  for label, pct, n in zip(_CAPTIONS[:4], percents[:4], numbers[1:5])]
    pct_sum = sum(percents[:4])
    if pct_sum != 100:
        notes.append(f"Сумма долей четырёх категорий — {_show(pct_sum)}%. Сверьте разбивку и точность долей.")
    for item in categories:
        if not item["adjacent"]:
            notes.append(f"{item['label']}. В ПОС {item['printed']} чел., "
                         f"по доле {item['percent']}% от {total} получается {item['result']}. "
                         "Уточните распределение по категориям.")
    variants = [row("Все работающие", total, percents[4], shift),
                row("Только рабочие", workers, percents[4], shift)]
    if not any(r["adjacent"] for r in variants):
        notes.append("Число рабочих в смену не получается ни от одной из двух баз "
                     "даже при округлении вверх или вниз. Проверьте основание расчёта.")
    return dict(percent_sum=_show(pct_sum), categories=categories, variants=variants)


def _compare(original, pos):
    a, b = original["title"], pos["title"]
    _require(a["pk"] and a["pk"] == b["pk"] and a["code"].rsplit("/", 1)[0] == b["code"].rsplit("/", 1)[0]
             and original["pos"] == b["token"],
             "Не совпали номер тома, шифр проекта или пусковой комплекс. Сверьте титулы ООС и ПОС.")
    _require([h["point"] for h in pos["hits"]] == original["pos_points"],
             "Подтверждённые пункты ПОС отличаются от указанных в замечании. Проверьте редакцию и оглавление.")
    figures, check = [h["values"] for h in pos["hits"]]
    total, workers, engineers, clerks, support, shift = figures
    subtotal = workers+engineers+clerks+support
    notes = []
    if subtotal != total:
        notes.append(f"Сумма четырёх категорий ({subtotal}) расходится с максимумом ({total}).")
    if check[0] != total:
        notes.append(f"Итог в технико-экономических показателях ({check[0]}) отличается от максимума ({total}).")
    if shift > workers:
        notes.append("В смену указано больше рабочих, чем всего рабочих. Сверьте строки ПОС.")
    for h in original["hits"]:
        if shift != h["workers"]:
            notes.append(f"Пункт {h['point']} ООС указывает {h['workers']} рабочих в смену, ПОС указывает {shift}.")
    comparison = dict(pos, number=original["number"], oos_sha=original["sha256"], subtotal=subtotal, notes=notes)
    if "lines" in pos["hits"][0]:
        comparison["shares"] = _shares(pos["hits"][0], notes)
    return comparison


def _files(root, names, verify=False):
    """За время чтения второго тома может смениться первый PDF или порядок загрузок."""
    try:
        state = [source_page._inspect(root, f) for f in ("index_state.json", "versions.json")]
        for name, digest in names:
            found = False
            for folder in ("tmp_uploads", "corr_sources/_orig"):
                relative = f"{folder}/{name}"
                signature = source_page._inspect(root, relative)
                state.append(signature)
                if signature and not found:
                    found = True
                    if verify:
                        source_page.check_size(signature[2])
                        _require(hashlib.sha256(source_page._read(root, relative, signature)).hexdigest() == digest,
                                 _CHANGED)
            _require(not verify or found, _CHANGED)
        return state
    except OSError as exc:
        raise ValueError(_CHANGED) from exc


def inspect(project, answer, shown_sha):
    query = oos.requested(answer)
    _require(query and query["pos"], "В замечании нужны том и два пункта ПОС.")
    source = issue_sources._relative(answer.get("oos_volume"))
    first = source_page._index_entry(project, source, registered=True)
    _require(first[2] and issue_sources._sha(shown_sha) == first[2], _CHANGED)
    name, entry = _source(project, answer, query["pos"], first[0])
    _require(first[:2] == entry[:2], _CHANGED)
    pair = [(source, first[2]), (name, entry[2])]
    before = _files(first[0], pair)
    result = source_page.read_page(project, name, entry[2], 1, staff_pos=True)
    _require(not result.get("missing"), "В объекте нет оригинала ПОС. Загрузите PDF тома "+query["pos"]+
             " из выбранной редакции проекта и повторите сверку.")
    original = oos.inspect(project, answer)
    _require(original["sha256"] == first[2] and result["sha256"] == entry[2]
             and first == source_page._index_entry(project, source, registered=True)
             and entry == source_page._index_entry(project, name, registered=True), _CHANGED)
    _require(before == _files(first[0], pair, verify=True) == _files(first[0], pair), _CHANGED)
    del result["page"]
    return _compare(original, result)


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
