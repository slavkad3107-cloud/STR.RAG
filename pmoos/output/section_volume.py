"""Ведомость документов одного тома. Состав проекта и оглавление текста ведутся отдельно."""
from __future__ import annotations

from copy import deepcopy

from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from .section_contents import _element
from .section_cover import _height, _line

DAMAGED = "Проверьте карточку «Содержание тома» в section_volume.json."
FIELDS = {"code": ("Шифр листа", 90), "stage": ("Стадия", 16),
          "designer": ("Организация на листе", 140), "source": ("Основание", 350)}
COLUMNS = ("Обозначение", "Наименование", "Примечание")
WIDTHS = (174.8, 233.8, 90.2)
LIMITS = (100, 350, 140)
LIMIT = 60


def empty():
    return dict(**dict.fromkeys(FIELDS, ""), rows=[["", "", ""]])


def normalized(data):
    if not isinstance(data, dict) or set(data) != {*FIELDS, "rows"}:
        raise ValueError(DAMAGED)
    result = {k: _line(data[k], *spec) for k, spec in FIELDS.items()}
    rows = data["rows"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= LIMIT:
        raise ValueError(f"В содержании тома нужно от 1 до {LIMIT} строк.")
    result["rows"] = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, list) or len(row) != 3:
            raise ValueError(f"В строке {i} ожидаются три графы содержания тома.")
        result["rows"].append([_line(v, f"{label}, строка {i}", limit)
                               for v, label, limit in zip(row, COLUMNS, LIMITS)])
    return result


def validate_rows(form):
    for i, row in enumerate(form["rows"], 1):
        if not row[1]:
            raise ValueError(f"Строка {i}. Заполните наименование документа или уберите строку.")


def _split(rows):
    # Оставляем место под заголовок таблицы и нижнюю надпись на каждом листе.
    pages = [[]]
    used = 0
    for i, row in enumerate(rows, 1):
        lines = max(_height(v, 12, False, width-9) for v, width in zip(row, WIDTHS))
        height = max(24, 15*lines + 5)
        if height > 516:
            raise ValueError(f"Строка {i} не помещается на листе. Проверьте текст и переносы.")
        if used + height > 516:
            pages.append([])
            used = 0
        pages[-1].append((row, height))
        used += height
    return pages


def _table(doc, dest, widths):
    table = doc.add_table(rows=0, cols=len(widths))
    dest.append(table._tbl)
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    table.autofit = False
    pr = table._tbl.tblPr
    size = pr.find(qn("w:tblW"))
    size.set(qn("w:type"), "dxa")
    size.set(qn("w:w"), str(round(sum(widths)*20)))
    edges = _element("tblBorders")
    for edge in ("top", "bottom", "left", "right", "insideH", "insideV"):
        edges.append(_element(edge, val="single", sz=8, color="111111"))
    pr.append(edges)
    margins = _element("tblCellMar")
    for edge, width in (("top", 1), ("bottom", 1), ("left", 3), ("right", 3)):
        margins.append(_element(edge, w=width*20, type="dxa"))
    pr.append(margins)
    for col, width in zip(table.columns, widths):
        col.width = Pt(width)
    return table


def _row(table, values, height, size=12, *, bold=False, center=False, head=False):
    row = table.add_row()
    # Word учитывает ещё два внутренних отступа по 1 пт и границу строки.
    row.height = Pt(height-3)
    row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    tr = row._tr.get_or_add_trPr()
    tr.append(_element("cantSplit"))
    if head:
        tr.append(_element("tblHeader"))
    for cell, value in zip(row.cells, values):
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER if center else WD_ALIGN_PARAGRAPH.LEFT
        fmt = p.paragraph_format
        fmt.space_before = fmt.space_after = Pt(0)
        fmt.line_spacing = 1.0
        fmt.keep_with_next = False
        if not value:
            continue
        run = p.add_run(value)
        run.font.name = "Times New Roman"
        run.font.size = Pt(size)
        run.bold = bold
        run.font.color.rgb = RGBColor.from_string("111111")
    return row


def _space(doc, dest, pts=1, *, new=False, mark=None, index=0):
    p = doc.add_paragraph()
    dest.append(p._p)
    fmt = p.paragraph_format
    fmt.space_before = fmt.space_after = Pt(0)
    fmt.line_spacing = Pt(pts)
    fmt.page_break_before = new
    fmt.keep_with_next = False
    if mark:
        key = 110000 + index*2 + int(mark == "End")
        p._p.append(_element("bookmarkStart", id=key, name=f"SRVolume{mark}{index}"))
        p._p.append(_element("bookmarkEnd", id=key))
    p.add_run().font.size = Pt(1)
    return p


def _sheet(doc, page, form, index, total):
    sheet = _element("sdt")
    prop = _element("sdtPr")
    prop.append(_element("tag", val=f"STRRAG_Volume_{index}"))
    sheet.append(prop)
    content = _element("sdtContent")
    sheet.append(content)
    _space(doc, content, new=index > 1, mark="Start", index=index)
    table = _table(doc, content, WIDTHS)
    _row(table, COLUMNS, 45, 14, bold=True, center=True, head=True)
    for pos, (row, height) in enumerate(page, 1):
        _row(table, row, height + (2 if pos == len(page) else 0))

    # Свой шифр для листа, отдельно от шифров титула и строк. Печатаем только
    # введённые поля, номера внутри этой ведомости и отметку о черновике.
    reserve = (max(0, _height(form["designer"], 11, False, 132) - 2)*14
               + max(0, _height(form["code"], 12, True, 300) - 2)*16
               + max(0, _height(form["stage"], 11, False, 34) - 1)*14)
    gap = 586 - sum(h for _, h in page) - reserve
    if gap < 6:
        raise ValueError("Слишком много строк в реквизитах листа. Проверьте переносы и длину полей.")
    _space(doc, content, gap)
    label = _table(doc, content, (181, 176, 44, 44, 54))
    a = _row(label, ["РАБОЧИЙ ЧЕРНОВИК", form["code"], "", "", ""], 42, 12, bold=True, center=True)
    a.cells[1].merge(a.cells[-1])
    if form["code"]:
        a.cells[1].paragraphs[0].runs[0].italic = True
    b = _row(label, ["Подписи не проставлены", "Содержание тома", "Стадия", "Лист", "Листов"],
             18, 10, center=True)
    c = _row(label, ["", "", form["stage"], str(index), str(total)], 18, 11, center=True)
    d = _row(label, ["", "", form["designer"], "", ""], 34, 11, center=True)
    d.cells[2].merge(d.cells[-1])
    b.cells[1].merge(d.cells[1])
    b.cells[0].merge(d.cells[0])
    b.cells[1].paragraphs[0].runs[0].font.size = Pt(14)
    end = _space(doc, content, mark="End", index=index)
    return sheet, end


def insert(doc, form, *, standalone=False):
    form = normalized(form)
    validate_rows(form)
    missing = [v[0] for k, v in FIELDS.items() if not form[k]]
    missing_codes = [str(n) for n, row in enumerate(form["rows"], 1) if not row[0]]
    if missing_codes:
        missing.append("Обозначения в строках " + ", ".join(missing_codes))
    pages = _split(form["rows"])
    section = doc.sections[-1]._sectPr
    if not standalone:
        section = deepcopy(section)
    for child in list(section):
        if child.tag in {qn("w:headerReference"), qn("w:footerReference")}:
            section.remove(child)
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin, section.right_margin = Pt(77.65), Pt(17.35)
    section.top_margin, section.bottom_margin = Pt(56), Pt(21)
    for i, page in enumerate(pages, 1):
        sheet, end = _sheet(doc, page, form, i, len(pages))
        if not standalone and i == len(pages):
            end._p.get_or_add_pPr().append(section)
        doc.element.body.insert(i-1, sheet)
    return dict(pages=len(pages), entries=len(form["rows"]), missing=missing)
