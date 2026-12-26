"""Ширина таблицы, которую программа создаёт внутри ячейки. Размеры в двадцатых долях пункта."""
from __future__ import annotations

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# Внутренние отступы обычной ячейки и хотя бы один кегль текста новой таблицы.
# Это нижняя граница, читабельность всех переносов проверяется в редакторе.
_MARGIN = 108
MIN_COLUMN = 2 * _MARGIN + 9 * 20


def _width(el):
    if el is None or el.get(_W + "type", "dxa") != "dxa":
        return 0
    raw = el.get(_W + "w", "")
    return int(raw) if raw.isdecimal() and len(raw) <= 6 else 0


def _margin(cell, table, side, alt):
    for node, root in ((cell, "tcPr/tcMar"), (table, "tblPr/tblCellMar")):
        for key in (side, alt):
            part = node.find("/".join(_W + tag for tag in (*root.split("/"), key)))
            if part is not None:
                return _width(part) if part.get(_W + "type") == "dxa" else _MARGIN
    return _MARGIN


def room(para):
    """None вне ячейки или в рамке. Нуль означает, что измерить место не удалось."""
    if next(para.iterancestors(_W + "txbxContent"), None) is not None:
        return None
    cell = next(para.iterancestors(_W + "tc"), None)
    if cell is None:
        return None
    table = next(cell.iterancestors(_W + "tbl"), None)
    if table is None:
        return 0
    width = _width(cell.find(f"{_W}tcPr/{_W}tcW"))
    if not width:
        return 0
    # При несовпадении желаемого размера ячейки и сетки учитываем меньший.
    grid = [_width(c) for c in table.findall(f"{_W}tblGrid/{_W}gridCol")]
    row = cell.getparent()
    if grid and row.tag == _W + "tr":
        def span(node, path, default):
            elem = node.find(path)
            if elem is None:
                return default
            raw = elem.get(_W + "val", "")
            return int(raw) if raw.isdecimal() and len(raw) < 6 else -1

        start = span(row, f"{_W}trPr/{_W}gridBefore", 0)
        for col in row.findall(_W + "tc"):
            size = span(col, f"{_W}tcPr/{_W}gridSpan", 1)
            if start < 0 or size < 1 or start + size > len(grid):
                return 0
            if col is cell:
                bounds = grid[start:start+size]
                if not all(bounds):
                    return 0
                width = min(width, sum(bounds))
                break
            start += size
    return max(0, width - _margin(cell, table, "start", "left") - _margin(cell, table, "end", "right"))


def fit(tbl, available):
    if available is None:
        return
    from docx.shared import Twips
    size = available // len(tbl.columns)
    if size < MIN_COLUMN:
        raise ValueError("Недостаточно места для вложенной таблицы.")
    tbl.autofit = False
    spec = tbl._tbl.tblPr.find(_W + "tblW")
    spec.set(_W + "type", "dxa")
    spec.set(_W + "w", str(size * len(tbl.columns)))
    for col in tbl.columns:
        col.width = Twips(size)
    for row in tbl.rows:
        for cell in row.cells:
            cell.width = Twips(size)


def fits(table, available, count):
    if available is None:
        return True
    size = available // count
    grid = [_width(c) for c in table.findall(f"{_W}tblGrid/{_W}gridCol")]
    layout = table.find(f"{_W}tblPr/{_W}tblLayout")
    return (size >= MIN_COLUMN and layout is not None and layout.get(_W + "type") == "fixed"
            and grid == [size] * count
            and _width(table.find(f"{_W}tblPr/{_W}tblW")) == size * count
            and all(_width(c.find(f"{_W}tcPr/{_W}tcW")) == size for c in table.iter(_W + "tc")))
