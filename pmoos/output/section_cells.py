"""Печать чисел в новых таблицах раздела без подмены текста и точности."""
import re

from docx.oxml import OxmlElement
from docx.oxml.ns import qn


_NUMBER = re.compile(
    r"[+−-]?[0-9]+(?:[,.][0-9]+)?(?:[EeЕе][+−-]?[0-9]+)?"
)
# Отдельный ИКЗ или кадастровый номер внутри длинного описания.
_IDENTIFIER = re.compile(
    r"(?<![\w:])(?:[0-9]{36}|[0-9]{2}:[0-9]{2}:[0-9]{6,7}:[0-9]{1,9})(?![\w:])"
)


def _narrow_padding(cell, twips: int = 30) -> None:
    # Для Arial 11 строка 1,5856000E-08 занимает ~75 пт. В графе шириной
    # 80 пт стандартные отступы 2 × 5,4 пт приводят к отрыву показателя.
    margins = OxmlElement("w:tcMar")
    for side in ("left", "right"):
        edge = OxmlElement("w:" + side)
        edge.set(qn("w:w"), str(twips))  # по умолчанию 1,5 пт
        edge.set(qn("w:type"), "dxa")
        margins.append(edge)
    cell._tc.get_or_add_tcPr().append(margins)


def _code_width(code: str) -> int:
    # 5,2 пт для цифры Arial 11, двоеточие вдвое уже. Единица XML — 1/20 пт.
    return 104 * len(code) - 52 * code.count(":")


def use_fixed_grid(rows, column_width: int) -> bool:
    """Включить заданную сетку, только если в ней помещаются полные номера.

    При автоподборе Word может сузить колонку уже после расчёта ширины
    фрагмента. В широких таблицах вместо заданной ширины используем масштаб.
    """
    found = False
    for row in rows:
        for value in row:
            if ":" not in value and len(value) < 36:
                continue
            for match in _IDENTIFIER.finditer(value):
                code = match.group()
                if ":" not in code or _code_width(code) + 100 > column_width:
                    return False
                found = True
    return found


def write_plain_cell(cell, paragraph, text: str, *, fixed=False) -> None:
    """Заполнить новую ячейку. Подсветка замечаний остаётся у вызывающего кода."""
    value = text.rstrip()
    if len(value) >= 8 and _NUMBER.fullmatch(value):
        _narrow_padding(cell)
    start = 0
    for group, match in enumerate(_IDENTIFIER.finditer(text), 1):
        if match.start() > start:
            paragraph.add_run(text[start:match.start()])
        code = match.group()
        run = paragraph.add_run(code)
        if not fixed:
            scale = OxmlElement("w:w")
            scale.set(qn("w:val"), "80")
            run._r.get_or_add_rPr().append(scale)
            start = match.end()
            continue
        if group == 1:
            _narrow_padding(cell, 38)
        fit = OxmlElement("w:fitText")
        fit.set(qn("w:val"), str(_code_width(code)))
        # Без номера группы Word может растянуть подгонку на соседний текст.
        fit.set(qn("w:id"), str(group))
        run._r.get_or_add_rPr().append(fit)
        start = match.end()
    if start < len(text) or not text:
        paragraph.add_run(text[start:])



_FEE_COLUMNS = (
    "№ п.п.", "Наименование отходов", "Класс опасности", "Количество, т/период",
    "Ставка платы, руб./т", "Доп. коэффициент", "Плата, руб./период",
)
_FEE_FIELD = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+)(?:[,.][0-9]+)?|[-–—]")


def _payment_grid(rows, available):
    """Только полная схема со ставкой и коэффициентом из fee_md.

    В других формах граф тоже бывает семь, но их назначение иное.
    Объединять можно лишь пустые ячейки вокруг одной подписи.
    """
    if available < 8280 or not rows or tuple(rows[0]) != _FEE_COLUMNS:
        return False

    def fits(text, limit):
        return bool(_FEE_FIELD.fullmatch(text)) and len(text) <= limit

    count = 0
    for i, row in enumerate(rows[1:], 1):
        if len(row) != 7 or not row[1] or "◈" in "".join(row):
            return False
        if row[0]:
            if (not re.fullmatch(r"[0-9]{1,3}", row[0]) or len(row[2]) > 5
                    or not all(fits(value, limit) for value, limit in zip(row[3:], (11, 6, 11, 10)))):
                return False
            count += 1
        elif any(row[2:6]):
            return False
        elif row[6]:
            if not (count and re.match(r"^(?:итого|всего)\b", row[1], re.I) and fits(row[6], 10)):
                return False
        elif not (re.match(r"^период\b", row[1], re.I)
                  and i + 1 < len(rows) and len(rows[i + 1]) == 7 and rows[i + 1][0]):
            return False
    return bool(count and not rows[-1][0] and rows[-1][6])


def format_payment(table, rows):
    """Удерживать подпись у первой позиции, а итог — у последней строки."""
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
    from docx.shared import Twips, Pt
    from docx.text.paragraph import Paragraph

    available = sum(c.width.twips for c in table.columns)
    if not _payment_grid(rows, available):
        return
    caption = table._tbl.getprevious()
    if caption is not None and caption.tag == qn("w:p"):
        p = Paragraph(caption, table._parent)
        if p.text.startswith("Таблица "):
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.keep_together = True
            previous = caption.getprevious()
            if previous is not None and previous.tag == qn("w:p"):
                prior = Paragraph(previous, table._parent)
                if prior.text.startswith("◈ ПРОВЕРИТЬ: плата за отходы"):
                    prior.paragraph_format.keep_with_next = True
                    prior.paragraph_format.keep_together = True

    table.autofit = False
    widths = [460, 2000, 1100, 1300, 820, 1400, 1220]  # 1/20 пт
    widths[1] += available - sum(widths)
    for col, width in zip(table.columns, widths):
        col.width = Twips(width)
    for i, (row, values) in enumerate(zip(table.rows, rows)):
        header = i == 0
        total = not header and not values[0] and bool(values[6])
        period = not header and not values[0] and not total
        cells = row.cells
        keep = header or period or (i + 1 < len(rows) and not rows[i + 1][0] and bool(rows[i + 1][6]))
        span = 7 if period else 6 if total else 1
        if span > 1:
            # merge() унесёт в подпись до шести пустых абзацев. Оставляем
            # единственный абзац с текстом и расширяем его ячейку в сетке.
            for j in range(span):
                if j != 1:
                    row._tr.remove(cells[j]._tc)
            cells[1]._tc.grid_span = span
        for j, cell in enumerate(cells):
            if span > 1 and j != 1 and j < span:
                continue
            cell.width = Twips(sum(widths[:span]) if span > 1 and j == 1 else widths[j])
            pr = cell._tc.get_or_add_tcPr()
            if pr.find(qn("w:tcMar")) is None:
                _narrow_padding(cell)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            for p in cell.paragraphs:
                fmt = p.paragraph_format
                fmt.space_after = Pt(1.5)
                fmt.space_before = Pt(1.5)
                fmt.line_spacing = 1.0
                fmt.keep_with_next = keep
                p.alignment = Align.CENTER if header or j != 1 else Align.LEFT
                for run in p.runs:
                    run.font.name = "Times New Roman"
                    run.font.size = Pt(10.5 if header else 11)
                    if header or period or total:
                        run.bold = True
