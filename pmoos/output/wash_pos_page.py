"""Пункт мойки в ведомости оборудования ПОС. Количество — только из отдельной графы."""
from __future__ import annotations

from contextlib import closing
import hashlib
import re

from . import source_page, staff_pos_review as pos, staff_review as staff

_ERROR = ("Не удалось подтвердить строку мойки в ПОС. Сверьте титул, штамп, "
          "заголовки граф и количество по исходному листу.")
_TOPIC = re.compile(r"(" + staff._POINT + r")\.?\s+Потребность в основных строительных машинах и механизмах\.?", re.I)
_COLUMNS = ["Наименование", "Марка", "Количество"]
_LABEL = re.compile(r"(?:Пункт|Пост|Установка) мойки кол[её]с(?: автотранспорта)?", re.I)
_NOTE = re.compile(r"Привед[её]нная в таблице строительная техника может быть заменена на другую,? "
                   r"с аналогичными характеристиками\.?", re.I)
_LIMIT = 8  # Дальнее совпадение за пределами непрерывной таблицы не используем.


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _text(value):
    return " ".join(value.replace("\u00ad", "-").split())


def _box(records):
    boxes = list(zip(*(r[1] for r in records)))
    return [min(boxes[0]), min(boxes[1]), max(boxes[2]), max(boxes[3])]


def _glyphs(page, records):
    """Два наложенных знака оба движка могут слить в одно правдоподобное число."""
    chars = [(chr(c), box) for span in page.get_texttrace() for c, _, _, box in span["chars"]
             if not chr(c).isspace()]
    for value, (x, y, r, b), _ in records:
        inside = [(ch, rect) for ch, rect in chars
                  if x < (rect[0]+rect[2])/2 < r and y < (rect[1]+rect[3])/2 < b]
        _require(_text("".join(ch for ch, _ in inside)) == _text(value).replace(" ", ""))
        _require(all(right[0] > (left[0]+left[2])/2 for (_, left), (_, right) in zip(inside, inside[1:])))


def _grid(page, rows, index):
    """Три видимые ячейки между четырьмя границами без иных объектов внутри."""
    group = rows[index:index+3]
    _require(len(group) == 3)
    staff._visible(page, group, framed=True)
    pos._cells(page, rows, index, group)
    y, b = group[1][1][1::2]
    fences = sorted((g for g in page.get_drawings() if g["type"] == "f"
                     and g["rect"].width < 1.6 and g["rect"].y0 <= y and b <= g["rect"].y1
                     and g["rect"].x0 > page.rect.width*.08), key=lambda g: g["rect"].x0)
    _require(len(fences) == 4 and all(g["fill_opacity"] == 1 and g["fill"] and max(g["fill"]) < .85
                                      for g in fences))
    return dict(cells=[list(r) for r in group], fences=[list(g["rect"]) for g in fences])


def _continuous(page, rows, columns):
    """Между шапкой и искомой записью не должно быть разрыва или второй таблицы."""
    borders = columns["fences"]
    mids = [(q[1][1]+q[1][3])/2 for q in rows]
    bottom = max(mids)
    vertical = [g for g in page.get_drawings() if g["type"] == "f" and g["rect"].height > 5
                and g["rect"].width < 1.6 and borders[0][1] <= g["rect"].y0 <= bottom]
    sides = []
    for x, *_ in borders:
        edge = sorted((g["rect"] for g in vertical if abs(g["rect"].x0-x) < 1.5
                       and g["fill_opacity"] == 1 and g["fill"] and max(g["fill"]) < .85), key=lambda r: r.y0)
        _require(len(edge) >= 2 and edge[-1].y1 >= bottom
                 and all(-.5 <= b.y0-a.y1 < 1.5 for a, b in zip(edge, edge[1:])))
        sides.append(edge)
    _require(all(len(e) == len(sides[0]) for e in sides))
    for group in zip(*sides):
        _require(all(abs(r.y0-group[0].y0) < 1 and abs(r.y1-group[0].y1) < 1 for r in group))
        for a, b in zip(group, group[1:]):
            _require(any(a.y0 < y < a.y1 and a.x1 < q[1][0] and q[1][2] < b.x0 for q, y in zip(rows, mids)))


def _frame(page, code, initial):
    """Проверяем и промежуточные страницы, пока таблица переносится на следующие листы."""
    _require(not page.annot_xrefs() and not page.rotation and b"/OC" not in page.read_contents())
    rows = staff._records(page)
    stamp = pos._stamp(page, rows, code)
    corners = [r for r in rows if r[1][0] > .92*page.rect.width and r[1][3] < .08*page.rect.height]
    _require(len(corners) == 1)
    names = [_text(r[0]) for r in rows]
    labels = [i for i in range(len(rows)) if names[i:i+3] == _COLUMNS]
    _require(len(labels) == 1)
    ix = labels[0]
    heading = rows[ix-1:ix] if initial else []
    _require(not initial or heading and _TOPIC.fullmatch(names[ix-1]))
    _require(initial or not any(staff._HEADER.fullmatch(s) for s in names[:ix]))
    end = next((i for i in range(ix+3, len(rows)) if staff._HEADER.fullmatch(names[i])), len(rows))
    indices = [i for i in range(ix+3, end) if _LABEL.fullmatch(names[i])]
    _require(len(indices) <= 1 and (indices or end == len(rows)))
    line = _grid(page, rows, indices[0]) if indices else None
    note = []
    if line:
        for i in range(indices[0]+3, end):
            if re.match(r"Привед[её]нная в таблице", names[i], re.I):
                matches = [rows[i:j] for j in range(i+1, min(i+3, end)+1)
                           if _NOTE.fullmatch(" ".join(names[i:j]))]
                _require(not note and len(matches) == 1)
                note = matches[0]
    staff._visible(page, corners+heading+note, framed=True)
    staff._standalone(page, rows, heading+note)
    columns = _grid(page, rows, ix)
    _continuous(page, rows[ix:indices[0]+3 if indices else end], columns)
    _glyphs(page, list(stamp)+corners+heading+note+columns["cells"]+(line["cells"] if line else []))
    return dict(page=page.number+1, size=[page.rect.width, page.rect.height],
                stamp=[list(r) for r in stamp], corner=list(corners[0]),
                heading=list(heading[0]) if heading else None, columns=columns,
                row=line, note=[list(r) for r in note])


def _review(raw):
    """Только в процессе разбора PyMuPDF. Никаких путей или файлов проекта."""
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        _require(not doc.is_repaired and not doc.needs_pass and 1 < len(doc) <= 1500)
        title = staff._title(doc, "ПОС")
        heads, targets = [], []
        for page in doc:
            text = page.get_text()
            if "потребность" not in text.lower() and "мойки" not in text.lower():
                continue
            lines = [_text(s) for s in text.splitlines()]
            heads.extend(page.number for s in lines if _TOPIC.fullmatch(s))
            if all(word in lines for word in _COLUMNS):
                targets.extend(page.number for s in lines if _LABEL.fullmatch(s))
        _require(len(heads) == len(targets) == 1 and 0 <= targets[0]-heads[0] < _LIMIT)
        frames = [_frame(doc[i], title["code"], i == heads[0]) for i in range(heads[0], targets[0]+1)]
        return dict(pages=len(doc), digest=hashlib.sha256(raw).hexdigest(), title=title, frames=frames)


def _validate_title(doc, t):
    from ..pipeline.volnum import volume_numbers
    from ..pipeline.volumes import _title_pk_of

    _require(isinstance(t, dict) and set(t) == {"token", "pk", "code", "count"}
             and type(t["count"]) is int and t["count"] in (1, 2)
             and all(type(t[k]) is str for k in ("token", "pk", "code"))
             and re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,4}", t["token"])
             and re.fullmatch(r"[1-9][0-9]{0,2}", t["pk"]) and re.fullmatch(pos._CODE, t["code"]))
    for i in range(2):
        with closing(doc[i]) as page, closing(page.get_textpage()) as text:
            lines = [_text(s) for s in text.get_text_range().splitlines()]
            volumes = volume_numbers("\n".join(lines))
            if i >= t["count"]:
                _require(not volumes)
                continue
            _require(list(volumes) == [t["token"]])
            _require(lines.count(t["code"]) == 1 and sum(bool(re.fullmatch(
                r"Том\s*№?\s*"+re.escape(t["token"]), s, re.I)) for s in lines) == 1)
            _require(_title_pk_of({i+1: "\n".join(lines)})[0] == t["pk"])


def _check_record(text, record, size):
    expected = _text(pos._row(record, size))
    x, y, r, b = record[1]
    actual = text.get_text_bounded(x, size[1]-b+2, r, size[1]-y-2)
    _require(expected and _text(actual) == expected)
    return expected


def _check_grid(text, grid, size, aligned):
    """Сверяем PDFium по каждой полной ячейке, а не только по узкой рамке числа."""
    _require(isinstance(grid, dict) and set(grid) == {"cells", "fences"})
    cells, fences = grid["cells"], grid["fences"]
    _require(isinstance(cells, list) and len(cells) == 3 and isinstance(fences, list) and len(fences) == 4)
    for i, rect in enumerate(fences):
        pos._row(["|", rect, True], size)
        _require(rect[2]-rect[0] <= 1.6 and abs(rect[1]-fences[0][1]) < 1 and abs(rect[3]-fences[0][3]) < 1)
        if aligned:
            _require(abs(rect[0]-aligned[i][0]) < 2)
    lines = []
    top, bottom = fences[0][1::2]
    for i, record in enumerate(cells):
        value = _check_record(text, record, size)
        x, y, r, b = record[1]
        left, right = fences[i][2], fences[i+1][0]
        _require(left < x < r < right and top-1 <= y < b <= bottom+1
                 and abs((y+b-top-bottom)/2) < 2)
        actual = text.get_text_bounded(left+.1, size[1]-bottom+.5, right-.1, size[1]-top-.5)
        _require(_text(actual) == value)
        lines.append(value)
    return lines


def _verify(doc, title, frames):
    _require(isinstance(frames, list) and 1 <= len(frames) <= _LIMIT)
    first, last = frames[0], frames[-1]
    for i, frame in enumerate(frames):
        _require(isinstance(frame, dict) and set(frame) == {
            "page", "size", "stamp", "corner", "heading", "columns", "row", "note"})
        n, size = frame["page"], frame["size"]
        _require(type(n) is int and title["count"] < n <= len(doc) and n == first["page"]+i)
        _require(isinstance(size, list) and len(size) == 2 and size == first["size"] and
                 all(type(v) in (float, int) and 0 < v <= 2000 for v in size))
        with closing(doc[n-1]) as page, closing(page.get_textpage()) as text:
            _require(not page.get_rotation() and all(abs(a-b) < .1 for a, b in zip(size, page.get_size())))
            sheet = pos._sheet(frame["stamp"], title["code"], size)
            for record in frame["stamp"]:
                _check_record(text, record, size)
            corner = _check_record(text, frame["corner"], size)
            _require(re.fullmatch(r"[1-9][0-9]{0,4}", corner)
                     and frame["corner"][1][0] > .92*size[0] and frame["corner"][1][3] < .08*size[1])
            _require(sheet == int(first["stamp"][2][0])+i and int(corner) == int(first["corner"][0])+i)
            columns = frame["columns"]
            _require(_check_grid(text, columns, size, first["columns"]["fences"] if i else None) == _COLUMNS)
            if not i:
                header = _check_record(text, frame["heading"], size)
                match = _TOPIC.fullmatch(header)
                _require(match and 0 <= columns["fences"][0][1]-frame["heading"][1][3] <= 28)
            else:
                _require(frame["heading"] is None)
            if frame is not last:
                _require(frame["row"] is None and frame["note"] == [])
                continue
            row = frame["row"]
            lines = _check_grid(text, row, size, columns["fences"])
            _require(row["fences"][0][1] > columns["fences"][0][3]
                     and _LABEL.fullmatch(lines[0])
                     and re.fullmatch(r"[А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z0-9./–—-]{0,58}", lines[1])
                     and re.fullmatch(r"[1-9][0-9]{0,3}", lines[2]))
            note = frame["note"]
            _require(isinstance(note, list) and len(note) <= 3)
            warning = " ".join(_check_record(text, r, size) for r in note)
            _require(len(_NOTE.findall(_text(text.get_text_range()))) == int(bool(note)))
            _require(not note or _NOTE.fullmatch(warning) and note[0][1][1] > _box(row["cells"])[3]
                     and all(0 < b[1][1]-a[1][1] < 30 for a, b in zip(note, note[1:])))
    return dict(page=n, sheet=sheet, corner=int(corner), heading_page=first["page"],
                heading_sheet=sheet-len(frames)+1, point=match[1], header=header, size=size,
                model=lines[1], quantity=int(lines[2]), lines=lines,
                boxes=[r[1] for r in row["cells"]], heading_box=_box([first["heading"], *first["columns"]["cells"]]),
                note=warning, note_page=n if note else 0, note_box=_box(note) if note else None)


def validate(result, raw):
    """На стороне сервера, под общим замком PDFium в source_page.read_page."""
    import pypdfium2 as pdfium
    try:
        _require(isinstance(result, dict) and set(result) == {"pages", "digest", "title", "frames"}
                 and result["digest"] == hashlib.sha256(raw).hexdigest())
        pages, title = result["pages"], result["title"]
        _require(type(pages) is int and 1 < pages <= 1500)
        with closing(pdfium.PdfDocument(raw)) as doc:
            _require(len(doc) == pages)
            _validate_title(doc, title)
            hit = _verify(doc, title, result["frames"])
        for key in ("", "heading_", "note_"):
            page = hit[key+"page"]
            if not page or key and page == hit["page"] or key == "note_" and page == hit["heading_page"]:
                continue
            count, hit[key+"image"] = source_page._render(raw, page)
            _require(count == pages)
        return dict(pages=pages, title=title, hits=[hit])
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, OSError, RuntimeError) as exc:
        raise ValueError(_ERROR) from exc
