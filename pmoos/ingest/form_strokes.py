"""Центры букв, перекрытые линиями PDF после вывода текста."""

from __future__ import annotations

from math import hypot


def _segments(items):
    for item in items:
        kind = item[0]
        if kind == "l":
            yield item[1], item[2]
        elif kind in ("re", "qu"):
            if kind == "re":
                x0, y0, x1, y1 = item[1]
                a, b, c, d = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
            else:
                a, b, d, c = item[1]  # PyMuPDF отдаёт ul, ur, ll, lr.
            yield from ((a, b), (b, c), (c, d), (d, a))


def _dashes(style):
    # Формат PyMuPDF — "[ длины штрихов и пробелов ] сдвиг".
    values, _, phase = style.partition("]")
    pattern = [float(v) for v in values.lstrip(" [").split()]
    if len(pattern) % 2:
        pattern *= 2
    return pattern, float(phase or 0)


def _gap(position, pattern):
    """Расстояние вдоль линии до ближайшего закрашенного участка."""
    if not pattern or not (period := sum(pattern)):
        return 0
    offset = position % period
    for i, size in enumerate(pattern):
        if offset < size:
            return min(offset, size - offset) if i % 2 else 0
        offset -= size
    return 0


def stroke_masks(page, box):
    """Вернуть (номер рисования, область перекрытого символа) для прямых штрихов.

    Габариты stroke-path в get_bboxlog включают углы соединений и пустую
    середину рамки. Сравниваем с геометрией линии только центры символов,
    которые затем проверит check_pdf. Обычная тонкая сетка не требует
    дополнительного чтения текста.
    """
    import fitz

    spans = None
    masks = []
    for path in page.get_cdrawings():
        if path["type"] not in ("s", "fs") or not path["stroke_opacity"]:
            continue
        radius = path["width"] / 2
        if radius <= 0.5:
            continue
        seq = path["seqno"] + (path["type"] == "fs")
        cap = path["lineCap"][0]
        pattern, phase = _dashes(path["dashes"])
        prev = None
        offset = 0
        for start, end in _segments(path["items"]):
            if prev != start:
                offset = 0
            prev = end
            x, y = start
            dx, dy = end[0] - x, end[1] - y
            length = hypot(dx, dy)
            if not length:
                continue
            shift = phase + offset
            offset += length
            bounds = fitz.Rect(start, end).normalize()
            pad = radius * 2
            bounds = (bounds + (-pad, -pad, pad, pad)) & box
            if bounds.is_empty:
                continue
            if spans is None:
                spans = [(s, fitz.Rect(s["bbox"])) for s in page.get_texttrace()]
            for span, rect in spans:
                if span["seqno"] >= seq or not bounds.intersects(rect):
                    continue
                for code, _, _, (x0, y0, x1, y1) in span["chars"]:
                    px, py = (x0 + x1) / 2, (y0 + y1) / 2
                    if not chr(code).strip() or fitz.Point(px, py) not in bounds:
                        continue
                    u, v = px - x, py - y
                    across = abs(u * dy - v * dx) / length
                    if across > radius:
                        continue
                    along = (u * dx + v * dy) / length
                    gap = max(0, -along, along - length, _gap(shift + along, pattern))
                    if gap > radius or (gap and cap == 0):
                        continue
                    if cap == 1 and hypot(gap, across) > radius:
                        continue
                    masks.append((seq, fitz.Rect(px - 0.1, py - 0.1, px + 0.1, py + 0.1) & box))
                    break  # Для отказа достаточно одного символа в данном фрагменте.
    return masks
