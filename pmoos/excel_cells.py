"""Общие правила для выгрузки Excel и обратного чтения списка замечаний."""
from __future__ import annotations

import re

# По этой строке узнаём снимок, в том числе в старых книгах 0.179.
PRINT_COLUMNS = ("№ / ячейка", "Графа", "Снимок при выгрузке. Правки и фильтры в Excel здесь не отражаются.")


def print_source(title: str) -> str:
    """У двух форм после имени на печатном листе идёт пояснение."""
    if title.startswith(("Контроль · ", "Ручной разбор · ")):
        return title.partition(" · ")[0]
    return title


def cell_text(cell) -> str:
    """Номер 12 с маской 0000 на бумаге и при повторной загрузке остаётся 0012."""
    value = cell.value
    if value is None:
        return ""
    if type(value) is int and re.fullmatch("0{2,64}", cell.number_format or ""):
        return str(value).zfill(len(cell.number_format))
    return str(value)
