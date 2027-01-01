"""Чтение таблиц замечаний без обращения к модели и без выбора по длине ответа."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..excel_cells import PRINT_COLUMNS, cell_text, print_source


@dataclass
class Table:
    name: str
    rows: list[list[str]]
    formulas: set[tuple[int, int]] = field(default_factory=set)


@dataclass(frozen=True)
class Columns:
    header: int
    number: int | None
    text: int
    details: tuple[int, ...] = ()
    exported: bool = False


def _check_addresses(ws) -> None:
    """Потоковый читатель пропускает повторы строк и графы после последней по XML."""
    from xml.etree import ElementTree
    from openpyxl.utils.cell import coordinate_to_tuple

    row_no = col_no = 0
    data = None
    try:
        # По тем же частям книги, что и в ingest.workbook._layout.
        with ws.parent._archive.open(ws._worksheet_path) as xml:
            for event, elem in ElementTree.iterparse(xml, events=("start", "end")):
                tag = elem.tag.rpartition("}")[2]
                if event == "start":
                    if tag == "sheetData":
                        data = elem
                    elif data is not None and tag == "row":
                        current = int(elem.get("r", row_no + 1))
                        if not row_no < current <= 1_048_576:
                            raise ValueError
                        row_no, col_no = current, 0
                    elif data is not None and tag == "c":
                        ref = elem.get("r")
                        i, j = coordinate_to_tuple(ref) if ref else (row_no, col_no + 1)
                        if i != row_no or not col_no < j <= 16_384:
                            raise ValueError
                        col_no = j
                elif tag == "row" and data is not None:
                    data.clear()
                elif tag == "sheetData":
                    data = None
                if event == "end":
                    elem.clear()
    except (ValueError, KeyError, IndexError, ElementTree.ParseError) as exc:
        raise ValueError(
            f"Лист «{ws.title}». Проверьте адреса и порядок ячеек. "
            "Откройте книгу в Excel, сверьте все строки и сохраните исправленную копию."
        ) from exc


def read_tables(path: Path) -> list[Table]:
    if path.suffix.lower() == ".docx":
        import docx
        tables = []
        for i, t in enumerate(docx.Document(str(path)).tables, 1):
            rows = []
            for row in t.rows:
                # В Word часть ячеек по краям строки может отсутствовать.
                cells = [""] * getattr(row, "grid_cols_before", 0)
                cells.extend((c.text or "").strip() for c in row.cells)
                rows.append(cells)
            tables.append(Table(f"Таблица {i}", rows))
        return tables
    import openpyxl
    wb = openpyxl.load_workbook(str(path), read_only=True, data_only=False)
    try:
        tables = []
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            table = Table(f"Лист «{ws.title}»", [])
            # В сторонней выгрузке dimension иногда описывает прежний диапазон.
            # Иначе read_only пропускает строки внизу и ответы справа от него.
            _check_addresses(ws)
            ws.reset_dimensions()
            width = 0
            for i, row in enumerate(ws.iter_rows()):
                values = []
                for j, cell in enumerate(row):
                    if cell.data_type in ("f", "e"):
                        table.formulas.add((i, j))
                        value = "…"
                    else:
                        value = cell_text(cell).strip()
                    if value:
                        values.extend([""] * (j - len(values)))
                        values.append(value)
                if values:
                    width = max(width, len(values))
                    table.rows.extend([[]] * (i - len(table.rows)))
                    table.rows.append(values)
            # Физически пустые крайние ячейки Excel вправе не записать.
            # В форме до шести исходных граф плюс ответ и источники.
            # Одна далёкая запись не должна раздувать каждую строку листа.
            for values in table.rows:
                if values and len(values) < min(width, 8):
                    values.extend([""] * (min(width, 8) - len(values)))
            tables.append(table)
        return _source_tables(tables)
    finally:
        wb.close()


def _source_tables(tables: list[Table]) -> list[Table]:
    """Выгрузка с 0.179 содержит вертикальную копию полей для печати.

    В ней «Замечание» встречается как значение в графе B. Определяем
    снимок до поиска заголовков. Имя вкладки само по себе ничего не решает.
    """
    sources = []
    copies = []
    for table in tables:
        rows = table.rows
        if len(rows) < 2 or tuple(rows[1][:3]) != PRINT_COLUMNS:
            sources.append(table)
            continue
        body = [row for row in rows[2:] if any(row)]
        if (not body or not rows[0] or not rows[0][0] or any(rows[0][1:])
                or any(any(row[3:]) for row in rows) or table.formulas
                or any(len(row) < 3 or not re.search(r"(?:^|\n)[A-Z]{1,3}[1-9]\d{0,6}$", row[0])
                       for row in body)):
            raise _problem(table, "Изменена структура печатной копии. Выберите исходный лист.")
        copies.append(table)
    names = {t.name for t in sources}
    for table in copies:
        title = print_source(table.rows[0][0])
        if f"Лист «{title}»" not in names:
            raise _problem(table, "Для загрузки нужен видимый исходный лист. "
                           "Печатная копия не учитывает последующие правки.")
    return sources


def _key(value: str) -> str:
    return " ".join((value or "").casefold().replace("ё", "е").split()).strip(" .:;,«»")


def _number(key: str) -> int:
    k = re.sub(r"[\s./()-]+", "", key)
    if k in {"№замечания", "номерзамечания", "№замечаний", "номерзамечаний",
             "№пункта", "номерпункта", "№зам", "№замечанияэкспертизы"}:
        return 2
    return int(k in {"№", "номер", "пп", "№пп", "nпп", "n", "no", "порядковыйномер"})


_REMARK = re.compile(
    r"(?:(?:суть|текст|содержание|формулировка|описание|перечень|существо) )?"
    r"замечани(?:е|я|й)(?: (?:эксперта|экспертов|экспертизы|госэкспертизы|"
    r"государственной экспертизы|по проектной документации))?"
    r"|вывод(?:ы)? о несоответствии(?: .+)?|выявленн(?:ое несоответствие|ые несоответствия)")
_ANSWER = re.compile(r"(?:.* )?(?:ответ(?:ы|а|ов)?|устранение|пояснения|реакция)(?: |$)")
_REF = re.compile(r"ссылк[аи] на (?:представленные )?материалы(?: .+)?")
_BASIS = re.compile(r"основание(?: замечания| несоответствия| вывода(?: о несоответствии)?)?")
_ADDRESS = {"том": "Том", "номер тома": "Том", "№ тома": "Том", "том оос": "Том",
            "том пд": "Том", "раздел": "Раздел", "раздел пд": "Раздел ПД",
            "раздел проекта": "Раздел", "адрес замечания": "Адрес замечания",
            "пункт": "Пункт", "лист": "Лист", "страница": "Страница"}
_FLAGS = re.compile(r"(?:\s+(?:⚠НЕ ПРОВЕРЕН|⚠ПРОВЕРИТЬ|✗ОТКЛОНЁН|⚠БЕЗ ОПОРЫ))+$")
_NUMBERED = re.compile(r"(?:№\s*)?\d+(?:[.-]\d+)*[.)]?")


def _problem(table: Table, msg: str) -> ValueError:
    return ValueError(f"{table.name}. {msg} Проверьте исходную таблицу. "
                      "Для загрузки можно оставить в копии две графы «№» и «Замечание».")


def _heading(table: Table, pos: int) -> Columns | None:
    keys = [_key(c) for c in table.rows[pos]]
    ids = [_number(k) for k in keys]
    main = [i for i, k in enumerate(keys) if _REMARK.fullmatch(k) and not _ANSWER.match(k)]
    if not main and any(ids):
        main = [i for i, k in enumerate(keys) if k in {"текст", "содержание", "вопрос"}]
    if not main:
        return None
    if len(set(keys) - {""}) == 1 and len(keys) > 1 and len(main) > 1:
        return None  # общая надпись над объединёнными ячейками
    if len(main) != 1:
        raise _problem(table, f"Строка {pos+1}. Найдено несколько граф с замечаниями.")
    best = max(ids)
    if best and ids.count(best) > 1:
        raise _problem(table, f"Строка {pos+1}. Неясно, где номер замечания.")
    details = []
    for pattern in (_REF, _BASIS):
        cols = [i for i, k in enumerate(keys) if pattern.fullmatch(k) and not _ANSWER.match(k)]
        if len(cols) > 1:
            raise _problem(table, f"Строка {pos+1}. Неясно, какие сведения дополняют замечание.")
        details.extend(cols)
    exported = {"тип", "том оос", "замечание", "ответ", "источник", "статус"} <= set(keys)
    if not exported:
        details.extend(i for i, key in enumerate(keys) if key in _ADDRESS)
    return Columns(pos, ids.index(best) if best else None, main[0], tuple(details), exported)


def _get(row: list[str], idx: int | None) -> str:
    return (row[idx] or "").strip() if idx is not None and idx < len(row) else ""


def explicit(table: Table) -> Columns | None:
    # Ищем ниже титульных строк, включая повторные шапки на границах страниц.
    for pos, row in enumerate(table.rows):
        if not any(row) or not any("замечан" in v.casefold() or "несоответств" in v.casefold()
                                   or _key(v) in {"текст", "содержание", "вопрос"} for v in row):
            continue
        result = _heading(table, pos)
        if result is None:
            continue
        if sum(bool(c) for c in row) == 1 and any(
                sum(bool(c) for c in other) > 1 for other in table.rows[pos+1:]):
            continue  # титул в одной ячейке перед таблицей
        return result
    return None


def _fallback(table: Table) -> Columns | None:
    """Простые списки без шапки. Пара свободных текстов требует выбора."""
    rows = [(i, row) for i, row in enumerate(table.rows) if any(row)]
    if not rows:
        return None
    pos, first = rows[0]
    keys = [_key(c) for c in first]
    cols = sorted({i for _, row in rows for i, value in enumerate(row) if value})
    ids = [i for i, k in enumerate(keys) if _number(k)]
    for _, row in rows:
        words = [_key(c) for c in row]
        if any(_ANSWER.match(k) for k in words) and (
                any(_number(k) for k in words) or any(k in {
                    "ответ", "ответы", "ответ на замечание", "ответы на замечания", "текст ответа"
                } for k in words)):
            raise _problem(table, "Есть графа ответа, но не найдена графа замечания.")
    if ids and any("замечан" in k or "ответ" in k or k in {"срок", "статус", "источник"}
                   for i, k in enumerate(keys) if i not in ids):
        raise _problem(table, "Не найдена однозначная графа замечания.")
    if len(cols) == 1 and not ids:
        if len(rows) == 1 and len(first) > 1:
            return None
        return Columns(-1, None, cols[0])
    if len(cols) >= 2:
        body = rows[1:] if ids else rows
        numbers = [i for i in cols if body and all(_NUMBERED.fullmatch(_get(r, i)) for _, r in body)]
        if len(cols) == 2 and len(ids) == 1:
            return Columns(pos, ids[0], next(i for i in cols if i != ids[0]))
        if len(cols) == 2 and len(numbers) == 1:
            return Columns(-1, numbers[0], next(i for i in cols if i != numbers[0]))
        if ids or numbers:
            raise _problem(table, "Несколько граф без понятного заголовка.")
    return None


def _extract(table: Table, spec: Columns) -> list[tuple[str, str]]:
    result = []
    header = ([_key(v) for v in table.rows[spec.header]] if spec.header >= 0 else [])
    for i, row in enumerate(table.rows):
        if i <= spec.header or not any(row):
            continue
        if any((i, col) in table.formulas for col in (spec.number, spec.text, *spec.details)):
            raise _problem(table, f"Строка {i+1}. В данных замечания формула или ошибка Excel. "
                           "Сохраните проверенное значение как текст.")
        if header and [_key(v) for v in row] == header:
            continue
        num = _get(row, spec.number)
        text = _get(row, spec.text)
        if header and _heading(table, i) is not None:
            raise _problem(table, f"Строка {i+1}. Заголовки изменились внутри таблицы.")
        if spec.exported:
            num = _FLAGS.sub("", num).strip()
        if not text:
            if num or spec.header >= 0:
                raise _problem(table, f"Строка {i+1}. Нет текста замечания.")
            continue
        if spec.number is not None and not num:
            raise _problem(table, f"Строка {i+1}. Нет номера замечания.")
        if spec.header < 0 and spec.number is None and len(text) < 8:
            continue
        if len(set(filter(None, row))) == 1 and sum(map(bool, row)) > 1:
            raise _problem(table, f"Строка {i+1}. Проверьте объединённые ячейки.")
        parts = [text]
        for col in spec.details:
            value = _get(row, col)
            if not value:
                continue
            label = _ADDRESS.get(header[col])
            if label and not re.match(rf"^{re.escape(label.split()[0])}\b", value, re.I):
                value = f"{label} {value}"
            parts.append(value)
        text = " ".join(parts)
        result.append((num or str(len(result) + 1), text))
    if not result and header:
        raise _problem(table, "Под заголовком нет замечаний.")
    return result


def parse_tables(tables: list[Table]) -> list[tuple[str, str]]:
    identified = [(t, c) for t in tables if (c := explicit(t)) is not None]
    if not identified:
        identified = [(t, c) for t in tables if (c := _fallback(t)) is not None]
    if len(identified) > 1:
        names = ", ".join(t.name for t, _ in identified[:5])
        raise ValueError(f"Файл содержит несколько списков замечаний ({names}). "
                         "Оставьте в копии только нужный список.")
    if identified:
        selected, spec = identified[0]
        for other in tables:
            if other is selected:
                continue
            if any(_NUMBERED.fullmatch(_get(row, spec.number)) and _get(row, spec.text)
                   for row in other.rows):
                raise _problem(other, "Возможно, здесь продолжение списка без заголовков.")
        if any(i == spec.header for i, _ in selected.formulas):
            raise _problem(selected, "В заголовке формула или ошибка Excel.")
        return _extract(selected, spec)
    return []
