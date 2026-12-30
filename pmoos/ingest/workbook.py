"""Чтение рабочих листов Excel для поиска по проектным материалам."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
from xml.etree import ElementTree as ET

from ..excel_cells import PRINT_COLUMNS, cell_text, print_source

RULE = "visible-1"
EXTENSIONS = (".xlsx", ".xlsm")


def outdated(name, info):
    return str(name).lower().endswith(EXTENSIONS) and info.get("excel_rule") != RULE


def unverified(project, payloads):
    """Читатели дискового корпуса вне основного поиска сверяют книгу целиком."""
    from ..index.reindex_guard import GuardError, read_state_strict

    books = {}
    for pl in payloads:
        name = (pl or {}).get("file")
        if name and name.lower().endswith(EXTENSIONS):
            books.setdefault(name, []).append(pl)
    if not books:
        return set()
    try:
        state = read_state_strict(project)
    except GuardError:
        return set(books)
    from ..index.registry_sync import pending

    if not isinstance(state.get("files"), dict) or state.get("edition_conflict") or pending(state):
        return set(books)
    reject = set()
    for name, parts in books.items():
        info = state["files"].get(name)
        if (
            not isinstance(info, dict)
            or info.get("status") != "done"
            or outdated(name, info)
            or info.get("chunks") != len(parts)
            or any(
                outdated(name, p)
                or not p.get("loc")
                or p.get("project") != project
                or not p.get("doc_sha")
                or p["doc_sha"] != info.get("doc_sha")
                or not p.get("raw_sha")
                or p["raw_sha"] != info.get("raw_sha")
                for p in parts
            )
            or {p.get("chunk_index") for p in parts} != set(range(len(parts)))
        ):
            reject.add(name)
    return reject


def old_books(state):
    if not isinstance(state.get("files"), dict):
        return []
    return [
        name
        for name, info in (state.get("files") or {}).items()
        if isinstance(info, dict) and info.get("status") == "done" and outdated(name, info)
    ]


def update_notice(names):
    listed = ", ".join(names[:4]) + (f" и ещё {len(names) - 4}" if len(names) > 4 else "")
    return (
        f"Обновите индекс Excel. В нём могли остаться скрытые данные или копии для печати ({listed}). "
        "Поиск приостановлен. Сохраните резервную копию проекта и базы. "
        "Верните в «Загрузку» оригиналы ВСЕХ документов объекта и в «Базе» выберите "
        "«Переиндексировать заново». Если исходников не хватает, не подтверждайте их потерю."
    )


def record(pages):
    if not pages or pages[0].get("excel_rule") != RULE:
        return {}
    return {"excel_rule": RULE, "excel_notes": pages[0].get("excel_notes", [])}


def notices(state):
    files = state.get("files")
    if not isinstance(files, dict):
        return []
    old = old_books(state)
    messages = [update_notice(old)] if old else []
    for name, info in files.items():
        if (
            not isinstance(info, dict)
            or info.get("status") != "done"
            or info.get("excel_rule") != RULE
            or not isinstance(info.get("excel_notes"), list)
        ):
            continue
        messages.extend(f"{name} · {note}" for note in info["excel_notes"] if isinstance(note, str) and note)
    return messages


@dataclass
class Layout:
    rows: set[int] = field(default_factory=set)
    columns: set[int] = field(default_factory=set)
    formulas: int = 0
    missing: int = 0
    linked: bool = False


def _yes(value):
    return str(value).lower() in ("true", "1")


def _layout(ws):
    """Потоковый openpyxl не выдаёт размеры и флаги скрытия.

    Проходим тот же XML без распаковки на диск, затем читаем значения через
    openpyxl. Не полагаемся на размеры, записанные экспортёром в dimension.
    """
    layout = Layout()
    default_hidden = False
    n = 0
    data = None
    with ws.parent._archive.open(ws._worksheet_path) as source:
        for event, elem in ET.iterparse(source, events=("start", "end")):
            tag = elem.tag.rpartition("}")[2]
            if event == "start":
                if tag == "sheetData":
                    data = elem
                elif tag == "sheetFormatPr":
                    default_hidden = (
                        _yes(elem.get("zeroHeight")) or float(elem.get("defaultRowHeight", "1")) <= 0
                    )
                elif tag == "col" and (_yes(elem.get("hidden")) or float(elem.get("width", "1")) <= 0):
                    start, end = int(elem.attrib["min"]), int(elem.attrib["max"])
                    if not 1 <= start <= end <= 16384:
                        raise ValueError(f"Лист «{ws.title}». Проверьте диапазон скрытых граф.")
                    layout.columns.update(range(start, end + 1))
                elif data is not None and tag == "row":
                    n = int(elem.get("r", n + 1))
                    hidden = (
                        _yes(elem.get("hidden"))
                        if "hidden" in elem.attrib
                        else default_hidden and "ht" not in elem.attrib
                    )
                    if hidden or float(elem.get("ht", "1")) <= 0:
                        layout.rows.add(n)
                elif tag == "hyperlink" and elem.get("tooltip") == "Вернуться к таблице":
                    layout.linked = True
            elif tag == "c" and data is not None:
                if elem.find("{*}f") is not None and n not in layout.rows:
                    from openpyxl.utils.cell import coordinate_to_tuple

                    ref = elem.get("r")
                    if not ref or coordinate_to_tuple(ref)[1] not in layout.columns:
                        layout.formulas += 1
                        if not elem.findtext("{*}v"):
                            layout.missing += 1
                elem.clear()
            elif tag == "row" and data is not None:
                data.clear()
            elif tag == "sheetData":
                data = None
    return layout


def _sheet(ws, layout):
    first = last = length = errors = masked = 0
    lines, pages, sample = [], [], []

    def flush():
        if not lines:
            return
        where = f"строка {first}" if first == last else f"строки {first}–{last}"
        pages.append(
            {
                "loc": f"лист '{ws.title}', {where}",
                "text": "\n".join(lines),
                "is_table": True,
                "excel_rule": RULE,
            }
        )
        lines.clear()

    ws.reset_dimensions()
    for i, row in enumerate(ws.iter_rows(), 1):
        # Признаки копии проверяются до применения фильтров и скрытия шапки.
        if len(sample) < 6 and row:
            values = tuple(cell_text(cell).strip() for cell in row[:3])
            if any(values):
                sample.append((i, values))
        if i in layout.rows:
            continue
        cells = []
        for j, cell in enumerate(row, 1):
            if j in layout.columns or cell.value is None:
                continue
            if cell.data_type == "e":
                errors += 1
                continue
            if (cell.number_format or "").strip() == ";;;":
                masked += 1
                continue
            value = cell_text(cell).strip()
            if value:
                # Позиция справа от скрытой или пустой графы не меняется.
                cells.extend([""] * (j - 1 - len(cells)))
                cells.append(value)
        if not cells:
            continue
        if not lines:
            first, length = i, 0
        last = i
        line = " | ".join(cells)
        lines.append(line)
        length += len(line)
        if length > 1800:
            flush()
    flush()
    top = dict(sample)
    if top.get(2) == PRINT_COLUMNS:
        title = print_source((top.get(1) or ("",))[0])
        if not title or not any(i > 2 for i, _ in sample):
            raise ValueError(
                f"Лист «{ws.title}». Неполная печатная копия. Выберите книгу с исходной таблицей."
            )
        return title, [], []
    title = print_source((top.get(1) or ("",))[0])
    linked_source = title != ws.title and title in ws.parent.sheetnames
    addresses = [
        (number, row[0])
        for number, row in sample
        if len(row) > 1 and row[1] and re.search(r"(?:^|\n)[A-Z]{1,3}[1-9]\d{0,6}$", row[0])
    ]
    print_tab = ws.title == "Для печати" or ws.title.startswith("Печать · ")
    print_header = top.get(2, ())[:2] == PRINT_COLUMNS[:2]
    # После вставки значениями могут исчезнуть ссылки, вторая строка или номера замечаний.
    # NO2, CO2 и CH4 в графе «Вещество» внешне похожи на адреса ячеек.
    # У копии после удаления заголовка первый адрес стоит сразу под названием.
    tagged = any("\n" in ref for _, ref in addresses)
    plain = (
        bool(addresses)
        and (addresses[0][0] == 2 or print_header)
        and (len(addresses) >= 2 or (linked_source and print_tab))
    )
    address_column = (tagged or plain) and (linked_source or print_header or print_tab)
    if (
        layout.linked
        or address_column
        or any(
            PRINT_COLUMNS[2] in row or (linked_source and PRINT_COLUMNS[0] in row and PRINT_COLUMNS[1] in row)
            for _, row in sample
        )
    ):
        raise ValueError(
            f"Лист «{ws.title}». Изменена шапка печатной копии. "
            "Сохраните для поиска отдельную книгу с исходными таблицами."
        )

    notes = []
    if layout.rows:
        notes.append(f"скрытых строк — {len(layout.rows)}")
    if layout.columns:
        notes.append(f"скрытых граф — {len(layout.columns)}")
    if layout.formulas:
        notes.append(
            f"формул — {layout.formulas}. Использованы только сохранённые результаты, "
            f"без результата — {layout.missing}. Проверьте пересчёт в Excel"
        )
    if errors:
        notes.append(f"пропущено ошибок Excel — {errors}")
    if masked:
        notes.append(f"скрыто числовым форматом — {masked}")
    return "", pages, notes


def extract_xlsx(path: Path) -> list[dict]:
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("Не установлен openpyxl") from exc
    pages, notes, copies, sources = [], [], {}, set()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                notes.append(f"«{ws.title}» — скрытый лист пропущен")
                continue
            source, fragments, remarks = _sheet(ws, _layout(ws))
            if source:
                copies[ws.title] = source
                continue
            if remarks:
                notes.append(f"«{ws.title}» — " + ", ".join(remarks))
            if fragments:
                sources.add(ws.title)
                pages.extend(fragments)
        for sheet, title in copies.items():
            if title not in sources:
                raise ValueError(
                    f"«{sheet}» — печатная копия. Нужен видимый исходный лист «{title}» с данными."
                )
            notes.append(f"«{sheet}» — печатная копия пропущена. В поиске исходный лист «{title}»")
        if not pages:
            raise ValueError(
                "Нет видимых значений Excel. Откройте нужные листы, строки и графы, "
                "пересчитайте формулы и сохраните книгу. " + ". ".join(notes[:3])
            )
        if notes:
            pages[0]["excel_notes"] = notes
        return pages
    finally:
        wb.close()
