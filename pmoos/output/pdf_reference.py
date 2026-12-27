"""Проверочная копия PDF для одной согласованной с рабочим Word ссылки.

Поддерживаются только отдельные текстовые операторы в горизонтальной строке.
Если даже один контроль не проходит, остаётся ручная правка исходного макета.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import closing
from hashlib import sha256
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from .source_page import check_size

_UNSUPPORTED = ("Не удалось подтвердить вёрстку строки. Исправьте ссылку в исходном макете вручную.")
_PROTECTED = ("Нужна редактируемая неподписанная копия PDF без защиты и интерактивных форм.")
_MISMATCH = ("В PDF не подтверждены лист, строка и следующая подпись из задания. "
             "Сверьте редакцию тома и адрес правки.")
_FONT = "Для этой строки нужен исходный шрифт Times New Roman. Проверьте его установку в Windows."
_UNCHANGED = "При проверке обнаружены посторонние изменения. Копия не создана."
_MARKER = b"\nSTRRAG-PDF-CHECK/1 "
# Ограниченный формат изолированного блока. Не разбираем произвольные команды PDF.
_RUN = re.compile(rb"(?m)^BT\s+/([\w.-]+)\s+([0-9.]+)\s+Tf\s+([0-9.]+)\s+([0-9.]+)\s+Td\s+"
                  rb"(\[[<>A-Fa-f0-9+. \n\r-]+\]TJ|<[A-Fa-f0-9]+>Tj)\s+ET\b")
_BETWEEN = re.compile(rb"\s+Q\s+q\s+0\s+0\s+[0-9.]+\s+[0-9.]+\s+re\s+W\*\s+n\s+")


def _require(ok, reason=_UNSUPPORTED):
    if not ok:
        raise ValueError(reason)


def _font_path():
    root = os.environ.get("WINDIR")
    if os.name != "nt" or not root or not Path(root).is_absolute():
        raise ValueError(_FONT)
    path = Path(root) / "Fonts" / "times.ttf"
    _require(path.is_file(), _FONT)
    return path


def _words(page):
    from ..ingest.loaders import decode_garbled_text
    # В ряде таблиц шрифтов обычный дефис сопоставлен U+00AD.
    # Удалять этот символ между числами нельзя.
    return [(*w[:4], decode_garbled_text(w[4]).replace("\u00ad", "-"))
            for w in page.get_text("words") if w[4].strip()]


def _visible(page, words):
    """Проверяем видимость полосы букв, не захватывая соседние строки таблицы."""
    import fitz
    from .noise_tables import _obscured
    drawings = page.get_drawings()
    lines = {}
    for w in words:
        rect = fitz.Rect(w[:4])
        key = round(rect.y0)
        lines[key] = (lines[key] | rect) if key in lines else rect
    for rect in lines.values():
        inset = rect.height*.20
        band = rect + (0, inset, 0, -inset)
        _require(page.rect.contains(band) and not _obscured(page, {"bbox": band}))
        _clear_band(drawings, band)


def _clear_band(drawings, band):
    for drawing in drawings:
        pad = (drawing.get("width") or 0)/2 + .25
        if not band.intersects(drawing["rect"] + (-pad, -pad, pad, pad)):
            continue
        # У контура рамки заняты края, а не вся площадь листа.
        _require(drawing["type"] == "s" and all(
            item[0] == "re" and (item[1]+(pad, pad, -pad, -pad)).contains(band)
            for item in drawing["items"]))


def _captions(doc, hint):
    def normalized(text):
        return " ".join(re.sub(r"(?<=[а-яё])-\s+(?=[а-яё])", "", text.replace("\u00ad", "-"),
                               flags=re.I).split())

    texts = {}
    previous = (0, 0)
    for row in [*hint["captions"], hint["following"]]:
        n = row["page"]
        _require(hint["page"] <= n <= min(len(doc), hint["page"]+8), _MISMATCH)
        if n not in texts:
            page = doc[n-1]
            _require(not page.annot_xrefs() and page.rotation == 0
                     and doc.xref_get_key(page.xref, "Resources/Properties")[0] == "null"
                     and b"/OC" not in page.read_contents())
            words = _words(page)
            texts[n] = normalized(" ".join(w[-1] for w in words)), words
        text, words = texts[n]
        caption = normalized("Таблица " + row["number"] + ". " + row["title"])
        pos = text.find(caption)
        _require(pos >= 0 and text.count(caption) == 1 and (n, pos) > previous, _MISMATCH)
        starts = [i for i in range(len(words)-1)
                  if words[i][4] == "Таблица" and words[i+1][4] == row["number"]+"."]
        _require(len(starts) == 1, _MISMATCH)
        start = starts[0]
        for end in range(start+3, min(len(words), start+64)+1):
            if normalized(" ".join(w[4] for w in words[start:end])) == caption:
                _visible(doc[n-1], words[start:end])
                break
        else:
            raise ValueError(_MISMATCH)
        previous = (n, pos)


def _line(page, hint):
    old = hint["text"].replace("\u00ad", "-").split()
    new = hint["after"].split()
    words = _words(page)
    labels = [w[-1] for w in words]
    _require(old and len(old) == len(new) and old != new and len(hint["after"]) <= 160)
    if hint.get("sheet"):
        stamp = [i for i in range(10) if labels[i:i+2] == ["Лист", str(hint["sheet"])]]
        _require(len(stamp) == 1, _MISMATCH)
        _visible(page, words[stamp[0]:stamp[0]+2])
    hits = [i for i in range(len(words)) if labels[i:i+len(old)] == old]
    _require(len(hits) == 1, _MISMATCH)
    i = hits[0]
    end = i+len(old)
    _require(labels[end:end+1] == ["Таблица"] and len(words) >= end+2
             and labels[end+1].rstrip(".") == hint["captions"][0]["number"], _MISMATCH)
    prior = hint["prev"].rsplit(" · ", 1)[-1].replace("\u00ad", "-").split()
    _require(3 <= len(prior) <= i and labels[i-len(prior):i] == prior
             and labels[i-1].endswith("-") and words[i-1][1] < words[i][1]
             and words[end][1] > words[i][1], _MISMATCH)
    _visible(page, words[i-len(prior):i])
    row = words[i:end]
    _require(all(abs(w[1]-row[0][1]) < .2 and abs(w[3]-row[0][3]) < .2 for w in row)
             and all(a[2] <= b[0]+.1 for a, b in zip(row, row[1:])))
    expected = labels[:i]+new+labels[end:]
    other = words[:i]+words[end:]
    return row, other, expected, i, end


def _prepare(page, row, other, new, font):
    import fitz
    from .noise_tables import _obscured
    x, y, _, bottom = row[0][:4]
    spans = [s for block in page.get_text("dict", flags=0)["blocks"]
             for line in block.get("lines", []) for s in line["spans"] if abs(s["bbox"][1]-y) < .3]
    _require(spans and len(spans) <= 8)
    origin, size = spans[0]["origin"], spans[0]["size"]
    _require(abs(origin[0]-x) < .3 and 7 <= size <= 18)
    _require(all(s["font"] in ("TimesNewRoman", "TimesNewRomanPSMT") and s["size"] == size
                 and s["color"] == 0 and abs(s["origin"][1]-origin[1]) < .1 for s in spans))
    limit = x+font.text_length(new, fontsize=size)
    bounds = fitz.Rect(x, y, max(row[-1][2], limit), bottom)
    _require(page.rect.contains(bounds) and not _obscured(page, {"bbox": bounds}))
    # Литера верхней строки может пересекать метрическую рамку. Поблизости
    # от нового правого края должны отсутствовать текст, линии и изображения.
    band = fitz.Rect(x, y+size*.22, bounds.x1+2, bottom-size*.18)
    _require(not any(band.intersects(w[:4]) for w in other))
    _clear_band(page.get_drawings(), band)
    return origin, size, tuple(bounds)


def _operators(data, page_height, origin, size, old, new, font, resource):
    def encode(text):
        glyphs = [font.has_glyph(ord(c)) for c in text]
        _require(all(0 < glyph <= 65535 for glyph in glyphs), _FONT)
        return b"".join(b"%04X" % glyph for glyph in glyphs)

    matches = [m for m in _RUN.finditer(data) if abs(float(m[4])-(page_height-origin[1])) < .01]
    _require(1 <= len(matches) <= 16 and abs(float(matches[0][3])-origin[0]) < .01)
    _require(all(m[1] == resource and abs(float(m[2])-size) < .01 for m in matches))
    for a, b in zip(matches, matches[1:]):
        _require(float(a[3]) < float(b[3]) and _BETWEEN.fullmatch(data[a.end():b.start()]))
    codes = b"".join(v.upper() for m in matches for v in re.findall(rb"<([A-Fa-f0-9]+)>", m[5]))
    _require(codes in (encode(old), encode(old+" ")), _MISMATCH)
    # Меняем только содержимое текстовых блоков в прежней позиции потока.
    # Добавление текста в конец привело бы к неверному порядку слов в индексе.
    result = []
    pos = 0
    for j, m in enumerate(matches):
        result.append(data[pos:m.start()])
        if not j:
            result.append(b"BT\n/SRReference " + m[2] + b" Tf\n" + m[3] + b" " + m[4]
                          + b" Td\n<" + encode(new) + b">Tj\nET")
        pos = m.end()
    result.append(data[pos:])
    return b"".join(result)


def _pages(doc):
    import fitz
    result = []
    for page in doc:
        _require(not any(a[1] == fitz.PDF_ANNOT_WIDGET for a in page.annot_xrefs()), _PROTECTED)
        result.append((page.xref, tuple(page.rect), page.rotation, tuple(page.get_contents())))
    return result


def _render(raw, number, expected_pages=None):
    import pypdfium2 as pdfium
    with closing(pdfium.PdfDocument(raw)) as pdf, closing(pdf[number-1]) as page:
        _require(expected_pages is None or len(pdf) == expected_pages, _UNCHANGED)
        _require(0 < max(page.get_size()) <= 1600)
        with closing(page.render(scale=2)) as bitmap, bitmap.to_pil() as image:
            return image.convert("RGB")


def _compare(raw, result, number, rect, old_right, control):
    from PIL import ImageChops
    before, after = _render(raw, number), _render(result, number)
    _require(before.size == after.size, _UNCHANGED)
    box = ImageChops.difference(before, after).getbbox()
    # Сравниваем всю краску букв с отдельно напечатанным образцом.
    # Совпадения координат правки недостаточно, если цифры что-то закрывает.
    ink = _render(control, 1)
    _require(ink.size == after.size, _UNCHANGED)
    missing = ImageChops.subtract(after.convert("L"), ink.convert("L"))
    _require(missing.getextrema()[1] <= 1, _UNCHANGED)
    x, y, right, bottom = rect
    if right > old_right+1:
        # Лишние символы не должны заходить на край таблицы или иной рисунок.
        extension = (math.ceil(2*old_right)+1, math.ceil(y*2+4),
                     math.ceil(2*right)+3, math.floor(bottom*2-4))
        _require(before.crop(extension).convert("L").getextrema()[0] >= 248)
    _require(box and box[0] >= math.floor(2*x)-1 and box[1] >= math.floor(2*y)
             and box[2] <= math.ceil(2*right)+1 and box[3] <= math.ceil(2*bottom), _UNCHANGED)
    area = (max(0, int(x*2)-18), max(0, int(y*2)-55),
            min(before.width, max(int(right*2)+36, int(x*2)+660)), min(before.height, int(bottom*2)+88))

    def preview(image):
        out = io.BytesIO()
        image.save(out, format="PNG")
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")

    return dict(before_image=preview(before.crop(area)), after_image=preview(after.crop(area)),
                before_page=preview(before), after_page=preview(after),
                page_size=list(before.size), crop=list(area), changed=list(box))


def build(raw: bytes, hint: dict):
    import fitz
    number = hint["page"]
    check_size(len(raw))
    _require(type(number) is int and number > 0, _MISMATCH)
    with fitz.open(stream=raw, filetype="pdf") as doc:
        _require(doc.is_pdf and not doc.is_repaired and not doc.needs_pass and not doc.is_encrypted
                 and doc.permissions & fitz.PDF_PERM_MODIFY and not doc.is_form_pdf
                 and doc.get_sigflags() <= 0 and doc.xref_get_key(-1, "Encrypt")[0] == "null"
                 and doc.xref_get_key(doc.pdf_catalog(), "Perms")[0] == "null", _PROTECTED)
        _require(number <= len(doc) <= 4000, _MISMATCH)
        page = doc[number-1]
        _require(page.rotation == 0 and page.cropbox == page.mediabox == page.rect
                 and 0 < max(page.rect.width, page.rect.height) <= 1600
                 and not page.annot_xrefs() and len(page.get_contents()) == 1)
        _require(doc.xref_get_key(page.xref, "Resources")[0] == "dict"
                 and doc.xref_get_key(page.xref, "Resources/Font")[0] == "dict")
        pages, toc = _pages(doc), doc.get_toc()
        stream = page.get_contents()[0]
        _require(sum(stream in p[-1] for p in pages) == 1)
        _captions(doc, hint)
        row, other, expected, i, end = _line(page, hint)
        path = str(_font_path())
        font = fitz.Font(fontfile=path)
        old, new = " ".join(hint["text"].replace("\u00ad", "-").split()), " ".join(hint["after"].split())
        origin, size, rect = _prepare(page, row, other, new, font)
        resources = [f for f in page.get_fonts() if f[3] in ("TimesNewRoman", "TimesNewRomanPSMT")
                     and f[2] == "Type0" and f[5] == "Identity-H"]
        _require(len(resources) == 1 and all(f[4] != "SRReference" for f in page.get_fonts()))
        data = _operators(page.read_contents(), page.rect.height, origin, size, old, new,
                          font, resources[0][4].encode("ascii"))
        page.insert_font(fontname="SRReference", fontfile=path)
        doc.update_stream(stream, data)
        result = doc.tobytes(garbage=0, use_objstms=1, no_new_id=doc.xref_get_key(-1, "ID")[0] == "null")
        with fitz.open() as blank:
            model = blank.new_page(width=page.rect.width, height=page.rect.height)
            model.insert_text(origin, new, fontname="SRReference", fontfile=path, fontsize=size)
            control = blank.tobytes()
    with fitz.open(stream=result, filetype="pdf") as doc:
        _require(not doc.is_repaired and _pages(doc) == pages and doc.get_toc() == toc, _UNCHANGED)
        new_words = _words(doc[number-1])
        _require([w[4] for w in new_words] == expected and new_words[:i]+new_words[end:] == other, _UNCHANGED)
    proof = _compare(raw, result, number, rect, row[-1][2], control)
    proof.update(page=number, pages=len(pages), sheet=hint.get("sheet"), point=hint.get("point"),
                 phrase=hint["phrase"], replacement=hint["replacement"], font_size=size,
                 sha256=sha256(result).hexdigest(), source_sha256=sha256(raw).hexdigest())
    return result, proof


# MuPDF выбирает более короткое представление 16 байт. В литерале допустимы
# только печатные символы или один экранированный байт, без вложенных строк.
_PDF_ID = rb"(?:<[A-F0-9]{32}>|\((?:[\x20-\x27\x2a-\x5b\x5d-\x7e]|\\(?:[\\()nrtbf]|[0-3][0-7]{2})){16}\))"


def _revision_id(data):
    """Только второе значение /ID в последнем XRef, записанном нашим генератором."""
    tail = re.search(rb"\nstartxref\n([0-9]{1,10})\n%%EOF\s*\Z", data[-64:])
    if tail:
        start = int(tail[1])
        header = data[start:start+512].split(b">>\nstream", 1)[0]
        match = re.match(rb"\d+ 0 obj\n<</Type/XRef(?:/(?:Info|Root) \d+ 0 R){1,2}"
                         rb"/ID\[" + _PDF_ID + rb"(" + _PDF_ID + rb")\]/Size ", header)
        if match:
            return start+match.start(1), start+match.end(1)
    return None


def _same_copy(fresh, saved):
    if fresh == saved:
        return True
    a, b = _revision_id(fresh), _revision_id(saved)
    if not a or not b or a[0] != b[0]:
        return False
    return (memoryview(fresh)[:a[0]] == memoryview(saved)[:b[0]]
            and memoryview(fresh)[a[1]:] == memoryview(saved)[b[1]:])


def existing_copy(folder, prefix, staged):
    """Заново получаем образец. Совпадение имени или фрагмента листа недостаточно."""
    from ..paths import is_link_like
    size = staged.stat().st_size
    fresh = None
    names = re.compile(re.escape(prefix)+r"[a-f0-9]{12}\.pdf")
    for path in sorted(folder.iterdir()):
        if not names.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or is_link_like(info) or abs(info.st_size-size) > 48:
                continue
            if fresh is None:
                fresh = staged.read_bytes()
            with path.open("rb") as stream:
                saved = stream.read(size+49)
            if _same_copy(fresh, saved):
                return path, sha256(saved).hexdigest()
        except OSError:
            continue
    return None


def _check_images(proof):
    """Рамка привязана к разнице двух целых листов в одном масштабе."""
    from PIL import Image, ImageChops

    def integers(values, length):
        return isinstance(values, list) and len(values) == length and all(type(v) is int for v in values)

    size, crop = proof.get("page_size"), proof.get("crop")
    _require(integers(size, 2) and 0 < min(size) and max(size) <= 3200 and integers(crop, 4), _UNCHANGED)
    x, y, right, bottom = crop
    a, b, c, d = proof["changed"]
    _require(0 <= x <= a < c <= right <= size[0] and 0 <= y <= b < d <= bottom <= size[1]
             and bottom-y <= 400, _UNCHANGED)

    def decode(key, dimensions):
        encoded = proof.get(key)
        _require(isinstance(encoded, str) and encoded.startswith("data:image/png;base64,"))
        try:
            raw = base64.b64decode(encoded.split(",", 1)[1], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError(_UNCHANGED) from exc
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
            _require(image.size == dimensions and image.mode == "RGB" and not image.is_animated, _UNCHANGED)
            image.verify()
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as image:
            return image.copy()

    pages = []
    for key in ("before", "after"):
        page = decode(key+"_page", tuple(size))
        preview = decode(key+"_image", (right-x, bottom-y))
        _require(not ImageChops.difference(page.crop(crop), preview).getbbox(), _UNCHANGED)
        pages.append(page)
    _require(ImageChops.difference(*pages).getbbox() == (a, b, c, d), _UNCHANGED)
    return [_pixels(page) for page in pages]


def _pixels(page):
    return [page.width, page.height, sha256(page.tobytes()).hexdigest()]


def _render_check(source, staged, page, pages):
    """Второй процесс читает сами PDF. Снимки от редактора ему не передаём."""
    statement = []
    for path in (source, staged):
        check_size(path.stat().st_size)
        raw = path.read_bytes()
        statement.append([sha256(raw).hexdigest(), _pixels(_render(raw, page, pages))])
    return statement


def _check_transfer(proof, hint, staged, digest, *, source):
    _require(set(proof) == {"before_image", "after_image", "before_page", "after_page", "page_size",
                            "crop", "changed", "page", "pages", "sheet", "point", "phrase",
                            "replacement", "font_size", "sha256", "source_sha256"}, _UNCHANGED)
    box = proof.get("changed")
    _require(proof.get("source_sha256") == digest and proof.get("page") == hint["page"]
             and type(proof["page"]) is int and type(proof["sheet"]) is int
             and type(proof["font_size"]) in (int, float) and 0 < proof["font_size"] <= 100
             and type(proof.get("pages")) is int and hint["page"] <= proof["pages"] <= 4000
             and proof.get("sheet") == hint.get("sheet") and proof.get("point") == hint.get("point")
             and proof.get("phrase") == hint["phrase"] and proof.get("replacement") == hint["replacement"]
             and isinstance(box, list) and len(box) == 4 and all(type(v) is int for v in box)
             and 0 <= box[0] < box[2] <= 3200 and 0 <= box[1] < box[3] <= 3200
             and staged.is_file() and not staged.is_symlink(), _UNCHANGED)
    data = staged.read_bytes()
    _require(data.startswith(b"%PDF-") and data.rstrip().endswith(b"%%EOF")
             and b"startxref" in data[-128:] and len(data) > 256
             and proof.get("sha256") == sha256(data).hexdigest() != digest, _UNCHANGED)
    before, after = _check_images(proof)
    actual = _worker(["--render", str(source.resolve()), str(staged.resolve()),
                      str(proof["page"]), str(proof["pages"])], b"", 2048)
    _require(actual == [[digest, before], [proof["sha256"], after]], _UNCHANGED)


def _worker(args, request, limit):
    env = {k: v for k, v in os.environ.items()
           if not any(t in k.upper() for t in ("TOKEN", "PASSWORD", "SECRET", "API_KEY", "APIKEY"))}
    env.update(PYTHONPATH="", STRRAG_LOCAL_ONLY="1", HF_HUB_OFFLINE="1")
    proc = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-m", "pmoos.output.pdf_reference", *args],
        cwd=Path(__file__).resolve().parents[2], env=env, input=request,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=60, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _, marker, payload = proc.stdout.rpartition(_MARKER)
    _require(marker and len(payload) < limit)
    return json.loads(payload.decode())


def create(src, digest, hint, staged):
    """Чтение и запись PDF в короткоживущих процессах с ограничением времени."""
    check_size(src.stat().st_size)
    raw = src.read_bytes()
    _require(sha256(raw).hexdigest() == digest, _MISMATCH)
    try:
        proof = _worker([str(staged.resolve())], json.dumps(hint, ensure_ascii=False).encode()+b"\n"+raw, 12*1024**2)
        _require(isinstance(proof, dict))
        if proof.get("error"):
            reason = proof["error"]
            raise ValueError(reason if reason in (_FONT, _MISMATCH, _UNCHANGED, _PROTECTED) else _UNSUPPORTED)
        _check_transfer(proof, hint, staged, digest, source=src)
        return proof
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Проверка PDF не завершилась за минуту. Сверьте документ вручную.") from exc
    except (OSError, SyntaxError, binascii.Error, subprocess.SubprocessError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(_UNSUPPORTED) from exc


if __name__ == "__main__":
    try:
        if sys.argv[1] == "--render":
            answer = _render_check(Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
        else:
            task = json.loads(sys.stdin.buffer.readline())
            data, answer = build(sys.stdin.buffer.read(), task)
            with Path(sys.argv[1]).open("xb") as f:
                f.write(data)
    except ValueError as exc:
        answer = {"error": str(exc)}
    except Exception:
        answer = {"error": _UNSUPPORTED}
    sys.stdout.flush()
    sys.stdout.buffer.write(_MARKER + json.dumps(answer, ensure_ascii=False).encode())
