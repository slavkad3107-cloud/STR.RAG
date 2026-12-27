"""Чтение таблицы в отдельном процессе. В окно передаём только данные сверки."""
from __future__ import annotations

import math
import re
import sys

from . import page_review

_UNREADABLE = ("Не удалось проверить таблицу бытовых отходов. Сверьте строки вручную "
               "по оригиналу и проверьте установку модуля PyMuPDF.")


def _report(table: dict, page: int) -> dict:
    from .waste_math import calculate
    from . import waste_tables as reader
    if (type(table["page"]) is not int or table["page"] != page
            or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", table["number"])
            or table["issues"] or not 1 <= len(table["rows"]) <= 2
            or len(table["raw"]) != len(table["rows"]) + 3
            or len(table["boxes"]) != len(table["raw"])):
        raise ValueError(_UNREADABLE)
    title = reader._NUMBER.match(table["caption"])
    if not title or title[1] != table["number"] or not reader._TITLE.fullmatch(table["caption"][title.end():]):
        raise ValueError(_UNREADABLE)
    width, height = table["page_size"]
    if not all(type(v) in (float, int) and math.isfinite(v) and 0 < v <= 14400
               for v in (width, height)):
        raise ValueError(_UNREADABLE)

    # Сопоставляем распознанные значения с исходными семью графами, включая
    # пустые места объединённой ячейки. Одноимённые строки не взаимозаменяемы.
    def row(data: dict, i: int, total=False) -> dict:
        raw = table["raw"][i]
        if (data["page"] != page or type(data["page"]) is not int or data["line"] != i + 1
                or len(raw) != 7 or len(data["boxes"]) != 7 or raw != data["raw"]
                or table["boxes"][i] != data["boxes"]
                or (total and (raw[1:5] != [None]*4 or data["boxes"][1:5] != [None]*4))):
            raise ValueError(_UNREADABLE)
        printed = reader._total(raw) if total else reader._row(raw)
        if not printed or any(data[k] != value for k, value in printed.items()):
            raise ValueError(_UNREADABLE)
        boxes = [b for b in data["boxes"] if b is not None]
        above = table["boxes"][i-1][5]
        if (len(boxes) != (3 if total else 7) or abs(boxes[0][1] - above[3]) > 1
                or abs(boxes[0][0] - table["bbox"][0]) > 1 or abs(boxes[-1][2] - table["bbox"][2]) > 1
                or (total and abs(boxes[0][3] - table["bbox"][3]) > 1)):
            raise ValueError(_UNREADABLE)
        for i, (x, y, r, b) in enumerate(boxes):
            if (not 0 <= x < r <= width or not 0 <= y < b <= height
                    or abs(y - boxes[0][1]) > 1 or abs(b - boxes[0][3]) > 1
                    or (i and abs(x - boxes[i-1][2]) > 1)):
                raise ValueError(_UNREADABLE)
        keys = ("V_per_day", "M_per_day") if total else ("role", "N", "days", "K_raw", "rho", "people")
        return dict(cell_boxes=boxes, **{k: data[k] for k in ("V", "M", *keys)})

    return dict(number=table["number"], start=page, page_size=[width, height],
                rows=[row(r, i) for i, r in enumerate(table["rows"], 2)],
                total=row(table["total"], len(table["raw"])-1, True),
                **calculate(table))


def analyze(raw: bytes, page: int) -> dict:
    from . import waste_summary
    data = page_review.run(raw, page, "waste", _UNREADABLE)
    try:
        tables = [_report(t, page) for t in data["tables"]]
        if len({t["number"] for t in tables}) != len(tables):
            raise ValueError(_UNREADABLE)
        for item, report in zip(data["tables"], tables):
            waste_summary.attach(raw, item.get("explanation"), report)
        return dict(pages=data["pages"], tables=tables)
    except (KeyError, ArithmeticError, IndexError, TypeError, ValueError, AttributeError) as exc:
        raise ValueError(_UNREADABLE) from exc


if __name__ == "__main__":
    import fitz
    from .waste_tables import extract
    from . import waste_summary
    page = int(sys.argv[1])
    with fitz.open(stream=sys.stdin.buffer.read(), filetype="pdf") as doc:
        tables = [dict(start=page, **table) for table in extract(doc, page)]
        for table in tables:
            table["explanation"] = waste_summary.read(doc, table)
        page_review.emit(dict(pages=len(doc), tables=tables))
