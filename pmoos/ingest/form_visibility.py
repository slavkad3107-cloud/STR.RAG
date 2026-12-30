"""Проверки перед восстановлением структуры ведомости из физического документа."""

from __future__ import annotations

from pathlib import Path
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _word_visibility(book):
    """Проверяем применённые стили, включая цепочки basedOn и значения по умолчанию."""
    w = _W
    root = (
        ET.fromstring(book.read("word/styles.xml"))
        if "word/styles.xml" in book.namelist()
        else ET.Element("styles")
    )
    styles = {s.get(w + "styleId"): s for s in root.findall(w + "style")}
    seen = set()

    def check(node):
        if node.tag in {w + "vanish", w + "webHidden", w + "specVanish"} and node.get(w + "val") not in {
            "0",
            "false",
            "off",
        }:
            raise ValueError("В таблице Word есть скрытый текст. Проверьте видимую редакцию.")
        if node.tag == w + "color" and node.get(w + "val", "").upper() == "FFFFFF":
            raise ValueError("В таблице Word применяется белый шрифт. Сверьте текст на контрастном фоне.")
        if node.tag in {w + "pStyle", w + "rStyle", w + "tblStyle", w + "basedOn"}:
            visit(node.get(w + "val"))

    def visit(name):
        while name in styles and name not in seen:
            seen.add(name)
            style = styles[name]
            for item in style.iter():
                if item.tag != w + "basedOn":
                    check(item)
            base = style.find(w + "basedOn")
            if base is None:
                break
            name = base.get(w + "val")

    for item in root.iter(w + "docDefaults"):
        for node in item.iter():
            check(node)
    for name, style in styles.items():
        if style.get(w + "default") in {"1", "true", "on"}:
            visit(name)
    return check


def _rgb(color):
    if color.get("rgb"):
        return color.get("rgb")[-6:].upper()
    if color.get("indexed") in {"1", "9"} or (color.get("theme") == "0" and not color.get("tint")):
        return "FFFFFF"
    if color.get("indexed") in {"0", "8"} or (color.get("theme") == "1" and not color.get("tint")):
        return "000000"
    return ""


def _excel_styles(book):
    """Номера стилей, скрывающих ввод. В XML ячейка ссылается на cellXfs по позиции."""
    if "xl/styles.xml" not in book.namelist():
        return set()
    x = _X
    root = ET.fromstring(book.read("xl/styles.xml"))
    fonts = root.findall(f"{x}fonts/{x}font")
    masks = {n.get("numFmtId"): n.get("formatCode", "") for n in root.findall(f"{x}numFmts/{x}numFmt")}
    fills = root.findall(f"{x}fills/{x}fill")
    suspect = set()
    for i, style in enumerate(root.findall(f"{x}cellXfs/{x}xf")):
        fmt = masks.get(style.get("numFmtId"), "")
        # Четвёртая секция задаёт показ текста. Не считаем экранированный
        # разделитель или символ внутри строкового литерала концом секции.
        clean = re.sub(r'"[^"]*"|\\.', "", fmt)
        sections = clean.split(";")
        if (len(sections) >= 4 and "@" not in sections[3]) or re.search(r"\[(white|белый)\]", clean, re.I):
            suspect.add(i)
        if not fonts:
            continue
        color = fonts[int(style.get("fontId", 0))].find(x + "color")
        if color is None:
            continue
        fg = _rgb(color)
        bg = ""
        if fills:
            pattern = fills[int(style.get("fillId", 0))].find(x + "patternFill")
            if pattern is not None and pattern.get("patternType") == "solid":
                fill = pattern.find(x + "fgColor")
                if fill is not None:
                    bg = _rgb(fill)
        if fg and fg == (bg or "FFFFFF"):
            suspect.add(i)
    return suspect


def check_office(path: Path):
    with ZipFile(path) as book:
        if path.suffix.casefold() == ".docx":
            w = _W
            check = _word_visibility(book)
            tree = ET.fromstring(book.read("word/document.xml"))
            for table in tree.iter(w + "tbl"):
                for node in table.iter():
                    if node is not table and node.tag == w + "tbl":
                        raise ValueError(
                            "В ячейке Word есть вложенная таблица. Проверьте уже заполненные ответы."
                        )
                    check(node)
                    if node.tag in {
                        w + "ins",
                        w + "del",
                        w + "moveFrom",
                        w + "moveTo",
                        w + "fldSimple",
                        w + "instrText",
                        w + "drawing",
                        w + "pict",
                        w + "object",
                        w + "sdt",
                    }:
                        raise ValueError(
                            "В таблице Word есть встроенные объекты, поля или правки. Сверьте текстовую копию."
                        )
        else:
            x = _X
            suspect = _excel_styles(book)
            for name in book.namelist():
                if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                    continue
                with book.open(name) as stream:
                    for _, node in ET.iterparse(stream):
                        if (
                            node.tag in (x + "c", x + "row", x + "col")
                            and int(node.get("s", node.get("style", "0"))) in suspect
                        ):
                            raise ValueError(
                                "В Excel шрифт или формат ячейки может скрывать текст. Проверьте видимую копию."
                            )
                        if node.tag in (x + "row", x + "col"):
                            if (
                                node.get("hidden") in ("1", "true")
                                or float(node.get("ht", 1)) <= 0
                                or float(node.get("width", 1)) <= 0
                            ):
                                raise ValueError(
                                    "В Excel есть скрытые строки или столбцы. Откройте их и проверьте ведомость."
                                )
                        elif node.tag == x + "sheetFormatPr" and node.get("zeroHeight") in ("1", "true"):
                            raise ValueError("Лист Excel содержит скрытые строки. Сверьте исходную таблицу.")
                        node.clear()


def check_pdf(page, grid, merged):
    """Флажки невидимости и перекрытия. Заголовок без внешней границы проверяем по координатам."""
    import fitz

    label = f"PDF, страница {page.number + 1}. "
    box = fitz.Rect(grid.bbox)
    if page.rotation:
        raise ValueError(label + "Для проверки нужен лист с таблицей без поворота.")
    if any(box.intersects(a.rect) for a in page.annots()) or any(
        box.intersects(field.rect) for field in page.widgets()
    ):
        raise ValueError(label + "На таблице есть пометки или поля. Сверьте чистую ведомость.")
    words = page.get_text("words")
    if not words:
        raise ValueError(label + "Нет доступного текста для сверки.")
    for w in words:
        center = fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2)
        if (
            center not in box
            and re.search(r"\d", w[4])
            and not (w[4].isdigit() and w[1] > box.y1 and w[1] > page.rect.height * 0.9)
        ):
            raise ValueError(label + "Вне таблицы есть номера. Проверьте, все ли замечания попали в графы.")
    # Белые, невидимые и перекрытые надписи могут остаться в текстовом слое PDF.
    from .form_strokes import stroke_masks

    masks = stroke_masks(page, box)
    for i, (kind, coords) in enumerate(page.get_bboxlog()):
        if kind in {"fill-path", "fill-image", "fill-shade"}:
            rect = fitz.Rect(coords) & box
            if rect.width > 1 and rect.height > 1:
                masks.append((i, rect))
    for span in page.get_texttrace():
        r = fitz.Rect(span["bbox"])
        if not box.intersects(r):
            continue
        color = span.get("color")
        if span.get("type") == 3 or span.get("opacity", 1) < 0.05 or color in ((1.0, 1.0, 1.0), (1.0,)):
            raise ValueError(label + "Есть невидимый текст. Проверьте таблицу по подлиннику.")
        for seq, mask in masks:
            if seq <= span["seqno"] or not r.intersects(mask):
                continue
            if any(
                chr(c[0]).strip() and fitz.Point((c[3][0] + c[3][2]) / 2, (c[3][1] + c[3][3]) / 2) in mask
                for c in span["chars"]
            ):
                raise ValueError(label + "Текст закрыт другим объектом. Проверьте видимую редакцию.")
    if not merged:
        return
    first = grid.rows[0].cells

    def in_cell(w, cell):
        return fitz.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) in fitz.Rect(cell)

    numbers = [w for w in words if in_cell(w, first[0])]
    if not numbers:
        raise ValueError(label + "Не видно границы между заголовком и первым номером.")
    top = max(w[1] for w in numbers)
    for cell in first[2:]:
        data = [w for w in words if in_cell(w, cell)]
        if any(re.match("ответ|источник", w[4], re.I) for w in data if w[1] < top - 0.5):
            if any(w[1] >= top - 0.5 for w in data):
                raise ValueError(
                    label + "В графе ответа или источника первой записи есть текст. Проверьте шапку."
                )
