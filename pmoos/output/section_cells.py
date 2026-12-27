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
