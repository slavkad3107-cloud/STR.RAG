"""Рабочая пара Word и Excel. В отличие от комплекта не даёт разрешения на выдачу."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

from ..ingest.remark_form import Form, read_form
from ..paths import check_directory, project_paths
from ..pipeline.block1_answers import _ANSWERS_LOCK, answer_write_lock, load_answers
from ..versioning.versions import inactive_files
from . import answers_table as answers
from . import issue_sources
from .form_task import task_text
from . import print_layout
from .common import cell_text, clean_ctrl, final_answer_text, set_default_font, set_repeat_header, shade_cell
from .issue_package import _hash, _inputs

CHANGED = "Ответы, ведомость или материалы проверки изменились. Обновите «Ответы» и соберите форму заново."
_MISSING = "Пара файлов недоступна или изменена. Соберите форму заново."
_TITLE = "Рабочая форма • Для сверки, не для передачи"
_NAME = "Ответы_для_сверки"
_ID = re.compile(r"[0-9]{8}_[0-9]{6}_[a-f0-9]{12}")


def revision(data) -> str:
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _status(item):
    status = (
        answers._status_ru(item)
        .replace("источники ответа не подтверждены", "проверьте, подтверждают ли источники выводы ответа")
        .replace("есть ссылки, не прошедшие сверку", "проверьте ссылки в самом тексте ответа")
    )
    return status[:1].upper() + status[1:] if status else "Проверьте статус ответа"


def _response(item, *, task=None):
    # Здесь остаётся только ответ с пометками. В обычной таблице есть также
    # место, «было/стало», приложения и исходный план правки.
    if task is None:
        task = task_text(item)
    text = final_answer_text(item)
    if task:
        text = task
    elif not text or answers.unanswered(item):
        text = "Ответ не подготовлен. Требуется проверка специалистом."
    else:
        text = answers._mark_answer(text, item)
    lines = ["Рабочая форма · " + _status(item)]
    if item.get("_corr_unapplied"):
        lines.append("Внесение правки не подтверждено. " + item["_corr_unapplied"])
    if item.get("error") or item.get("needs_ai"):
        lines.append("Подготовка ответа не завершена.")
    if item.get("status") == "rejected":
        lines.append("Отклонённый текст приводится только для сверки.")
    return "\n".join(lines) + "\n\n" + text


def _print_label(item):
    # Берём статус карточки независимо от слов «принято» в самом ответе.
    # Согласование текста не даёт разрешения на выдачу рабочей формы.
    status = item.get("status")
    if status == "rejected":
        return "Отклонено"
    if status in ("draft", "proposed"):
        return "Черновик"
    return "Для сверки"


def _form_quote(number, src, info, history_ok):
    """Вернуть полную выдержку или подсказку для повторной сверки."""
    if src.get("attribution") != "specialist" or info["verified"] is not True:
        return "", ""
    if info.get("file") != src.get("file") or info.get("loc") != src.get("loc"):
        raise ValueError(f"№{number}. Адрес сверенной выдержки изменился. Повторите сверку.")
    if not history_ok:
        return "", "История выбора не подтверждена. Выберите фрагмент заново."
    # Старая ссылка может совпадать по тексту и месту без привязки к редакции.
    if not any(issue_sources._sha(src.get(k)) for k in ("doc_sha", "raw_sha", "sha256")):
        return "", "Редакция выбранного фрагмента не закреплена. Сверьте его заново."
    text = info.get("text")
    if not isinstance(text, str) or not text.strip() or text != (src.get("snippet") or src.get("text")):
        return "", "Повторите сверку текста в карточке."
    quote = text.replace("\r\n", "\n").replace("\r", "\n")
    if clean_ctrl(quote) != quote or re.search(r"[\ud800-\udfff\ufffe\uffff]", quote):
        return "", "Выдержка содержит непечатаемые знаки. Сверьте её в карточке."
    return quote, ""


def _references(item, checked):
    from .source_labels import labels

    sources = item.get("sources") or []
    if (
        not isinstance(sources, list)
        or not all(isinstance(s, dict) for s in sources)
        or len(checked) != len(sources)
    ):
        raise ValueError(f"№{item['number']}. Проверьте перечень источников ответа.")
    if not sources:
        return "Источники ответа не указаны."
    # Сверка по индексу сама по себе не означает, что фрагмент выбран
    # специалистом. Историю учитываем только для действующих ссылок.
    history_ok = True
    if any(s.get("attribution") == "specialist" for s in sources):
        from .source_ledger import read

        try:
            read(item)
        except ValueError:
            history_ok = False
    lines, quotes = [], {}
    for label, src, info in zip(labels(sources), sources, checked, strict=True):
        # Каждая ссылка отдельная. У разных цитат могут совпасть имя и страница.
        section = str(src.get("section") or "Раздел не указан")
        section = answers._SEC_RU_ALL.get(section, section)
        name, place = info["file"] or "Файл не указан", info["loc"] or "Место не указано"
        ref = f"{section} · {name} · {place}"
        if info["verified"]:
            note = "Выдержка сверена по индексу"
            if "не хранится" in info.get("proof", ""):
                note += ". Подлинник не загружен."
        else:
            reason = info.get("reason") or "Нет подтверждения выдержки."
            note = {
                "Выдержка не подтверждена в указанном месте этой редакции документа.": "Проверьте текст по этому адресу.",
                "Выдержка обрывается внутри числа или обозначения.": "Сверьте число или знак целиком.",
                "Указанное место не найдено в этом документе локального индекса.": "Место в индексе не найдено.",
            }.get(reason, "Проверьте. " + reason)
        lines.append(f"{label.printed} {ref} · {note}")
        quote, note = _form_quote(item.get("number", ""), src, info, history_ok)
        if quote or note:
            quotes[len(lines) - 1] = (quote, note)

    # Адреса имеют приоритет даже на границе длины ячейки Excel.
    original = "\n".join(lines)
    chars, breaks = 600, 12
    for i, (quote, note) in quotes.items():
        if note:
            lines[i] += " " + note
            continue
        size = len(quote)
        height = quote.count("\n") + 1
        if size <= chars and height <= breaks:
            lines[i] += f"\nВыбор специалиста · «{quote}»"
            chars -= size
            breaks -= height
        else:
            lines[i] += " Текст выбранной выдержки в карточке ответа."
    result = "\n".join(lines)
    return result if len(result.encode("utf-16-le")) <= 2 * 32767 else original


def _lines(row):
    # Word превращает \r и \n в отдельные переносы. Один переход на новую
    # строку из буфера Windows должен остаться одним и в Word, и в Excel.
    return tuple(value.replace("\r\n", "\n").replace("\r", "\n") for value in row)


def _values(project, paths, data, form):
    rows, warning = answers._delivery_rows(project, rows=data["answers"])
    index_file = paths["index_state"]
    index = json.loads(index_file.read_text("utf-8-sig")) if index_file.exists() else {}
    if not isinstance(index, dict) or not isinstance(index.get("files", {}), dict):
        raise ValueError("Проверьте список файлов на вкладке «База».")
    checked = issue_sources.inspect_sources(project, data["answers"], index, inactive_files(project))
    values = []
    tasks = []
    for original, a in zip(form.rows, rows, strict=True):
        number = original[form.number_column]
        if number != str(a.get("number") or "") or number not in checked:
            raise ValueError(f"№{number}. Не совпадают номер строки и карточка ответа. Сверьте ведомость.")
        refs = checked[number]
        task = task_text(a)
        if task:
            tasks.append(number)
        text = _response(a, task=task)
        if warning:
            text = warning + "\n" + text
        values.append(_lines((*original, text, _references(a, refs))))
    for row in [form.headers, *values]:
        for value in row:
            if len(value.encode("utf-16-le")) > 2 * 32767 or clean_ctrl(value) != value:
                raise ValueError(
                    f"Строка «{row[form.number_column][:48]}» содержит недопустимые знаки или превышает размер ячейки Excel. "
                    "Форма не создана, исходные данные сохранены."
                )
    sources = [src for group in checked.values() for src in group]
    return values, dict(
        total=len(rows),
        task_numbers=tasks,
        missing=sum(not group for group in checked.values()),
        sources=len(sources),
        confirmed=sum(bool(s["verified"]) for s in sources),
        drafts=sum(a.get("status") == "draft" for a in rows),
    )


def _note(project, form, stats):
    note = (
        f"{project} · {form.name} · Замечаний {stats['total']} · Черновиков {stats['drafts']}. "
        f"Сверено с локальным индексом {stats['confirmed']} из {stats['sources']} выдержек. Без ссылок {stats['missing']}. "
        "Совпадение текста не подтверждает выводы ответа, внесение правок или готовность к выдаче."
    )
    if form.legacy:
        note += " Ранее редакция не закреплена. Номера и текст сверены с единственной ведомостью."
    return note


def _widths(n):
    if n == 4:
        return [14, 89, 94, 76]
    if n == 6:
        return [13, 44, 32, 31, 89, 64]
    extra = n - 4
    details = [min(50, 72 // extra)] * extra
    return [13, 273 - 13 - 77 - 64 - sum(details), *details, 77, 64]


def _word_widths(form):
    """На A3 оставляем место словам в заголовках и самим значениям реквизитов."""
    n = len(form.headers)
    if n <= 8:
        return _column_widths(form, _widths(n))
    # Ширина A3 после полей по 12 мм. Коротким «Лист» и «Том» нужно
    # меньше места, чем «Основание» или «Ссылка на материалы».
    fields = {}
    for i, heading in enumerate(form.headers[:-2]):
        if i not in (form.number_column, form.text_column):
            longest = max(map(len, heading.split()), default=0)
            fields[i] = max(15, min(29, 6 + 2 * longest))
    total = sum(fields.values())
    if total > 180:
        fields = {i: w * 180 // total for i, w in fields.items()}
    fields[form.number_column] = 24
    spare = 396 - sum(fields.values())
    fields[form.text_column] = spare // 4
    answer = spare * 2 // 5
    return [fields[i] for i in range(n - 2)] + [answer, spare - answer - spare // 4]


def _column_widths(form, widths):
    """Переносим ширину номера и текста вслед за заголовками, не меняя порядка ячеек."""
    special = {form.number_column: widths[0], form.text_column: widths[1]}
    other = iter(widths[2:])
    return [special[i] if i in special else next(other) for i in range(len(widths))]


def _word(path, project, form: Form, values, stats):
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.enum.section import WD_ORIENT
    from docx.shared import Mm, Pt, RGBColor

    doc = Document()
    set_default_font(doc, "Arial", 9)
    doc.styles["Normal"].paragraph_format.space_after = Pt(2)
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = (Mm(420), Mm(297)) if len(form.headers) > 8 else (Mm(297), Mm(210))
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = Mm(12)
    sec.header_distance = sec.footer_distance = Mm(5)
    footer = sec.footer.paragraphs[0].add_run(_TITLE)
    footer.font.size = Pt(8)
    footer.font.color.rgb = RGBColor(0x84, 0x3B, 0x13)
    doc.add_paragraph().add_run("Ответы по исходной ведомости").bold = True
    doc.add_paragraph(_note(project, form, stats))
    widths = _word_widths(form)
    tab = doc.add_table(rows=0, cols=len(widths))
    tab.style = "Table Grid"
    tab.autofit = False
    for col, w in zip(tab.columns, widths, strict=True):
        col.width = Mm(w)
    for n, row in enumerate([form.headers, *values]):
        line = tab.add_row()
        if not n:
            set_repeat_header(line)
        else:
            # Если запись короче страницы, номер не должен оставаться
            # на предыдущем листе. Длинные записи Word продолжит сам.
            line._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for j, (cell, w, text) in enumerate(zip(line.cells, widths, row, strict=True)):
            cell.width = Mm(w)
            if n == 0:
                shade_cell(cell, "164858")
                cell_text(cell, text, bold=True, size=9, color=(255, 255, 255))
            else:
                is_number = j == form.number_column
                if is_number or n % 2 == 0:
                    shade_cell(cell, "EAF3F4" if is_number else "F3F7F9")
                cell_text(cell, text, bold=is_number, size=9 if j != len(row) - 1 else 8)
                if j == len(row) - 1:
                    for paragraph in cell.paragraphs:
                        paragraph.paragraph_format.keep_together = len(paragraph.text) < 460
                        paragraph.paragraph_format.space_after = Pt(2)
                        if " · Выдержка сверена по индексу" not in paragraph.text:
                            paragraph.runs[-1].font.color.rgb = RGBColor(0x8B, 0x43, 0x16)
                if j == len(row) - 2:
                    first = cell.paragraphs[0].runs[-1]
                    first.bold = True
                    first.font.color.rgb = RGBColor(0x83, 0x3C, 0x12)
    doc.save(path)


def _overview_widths(columns):
    """Место на альбомном A3. Слева исходные графы, справа ответ и все его источники."""
    # Ширины Excel задаются в символах. Пропорции миллиметров из Word
    # здесь обрезали последние строки при достижении предела высоты.
    # При сумме свыше 201 Excel при выводе в PDF уже увеличивал сам лист.
    middle = {
        4: (66,),
        5: (44, 22),
        6: (32, 17, 17),
        7: (30, 13, 13, 12),
        8: (28, 12, 12, 8, 8),
    }.get(columns, (27,) + (9,) * (columns - 4))
    space = 201 - 8 - sum(middle)
    return (8, *middle, (space + 1) // 2, space // 2)


def _excel(path, project, form: Form, values, stats):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Ответы на замечания"
    # Если номер далеко справа, заморозка всех предыдущих граф закроет ответ.
    sheet.sheet_view.showGridLines = False
    sheet.sheet_view.zoomScale = 85
    # При плотной печати окончание строки ответа не должно читаться
    # как начало соседней ссылки на документ.
    divider = Border(left=Side(style="thin", color="A9C3CC"))
    widths = _column_widths(form, _overview_widths(len(form.headers)))
    fixed = form.number_column + 1
    sheet.freeze_panes = f"{get_column_letter(fixed + 1)}2" if sum(widths[:fixed]) <= 72 else "A2"
    for j, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(j)].width = width
    for n, row in enumerate([form.headers, *values]):
        for j, text in enumerate(row):
            cell = sheet.cell(n + 1, j + 1, text)
            cell.data_type = "s"
            if text.startswith(("=", "+", "-", "@")):
                cell.quotePrefix = True
            cell.alignment = Alignment(wrap_text=True, vertical="top")
            if j:
                cell.border = divider
            is_number = j == form.number_column
            cell.font = Font(
                name="Calibri", size=11, bold=not n or is_number,
                color="FFFFFF" if not n else "065D76" if is_number else "173647",
                underline="single" if n and is_number else None,
            )
            cell.fill = PatternFill(
                "solid",
                fgColor="164858" if not n else "EAF3F4" if is_number else "F3F7F9" if n % 2 == 0 else "FFFFFF",
            )
    sheet.auto_filter.ref = sheet.dimensions
    print_layout.prepare_book(
        book, answer_form=True, number_column=form.number_column, answer_labels=stats.get("print_labels", ())
    )
    sheet.oddHeader.center.text = "Обзор. Длинные ячейки могут быть видны частично. Полный текст на листе «Для печати»."
    sheet.cell(1, form.number_column + 1).comment = Comment(
        _TITLE + "\nНажмите номер замечания, чтобы открыть всю запись на листе «Для печати». "
        "Там сохранён текст на момент выгрузки.\n" + _note(project, form, stats),
        "СтройРАГ", height=210, width=380
    )
    for ws in book.worksheets:
        ws.oddFooter.center.text = _TITLE
    # Печать содержит разбитые строки и раскрытые коды частных знаков.
    # Снимок нужен до записи, иначе подмена в книге станет «эталоном».
    printed = tuple(book[print_layout.PRINT_TITLE].values)
    book.save(path)
    return printed


def _check_xml(path):
    with ZipFile(path) as package:
        names = package.namelist()
        if len(set(names)) != len(names) or package.testzip():
            raise ValueError("Повреждён пакет документа.")
        for name in names:
            if name.endswith((".xml", ".rels")):
                with package.open(name) as part:
                    ElementTree.parse(part)


def _check_pair(folder, headers, values, printed):
    """Перечитать оба файла перед выдачей, сверив каждую ячейку с планом."""
    from docx import Document
    from openpyxl import load_workbook
    from ..ingest.remark_tables import _check_addresses

    doc, xls = (_file(folder, ext) for ext in ("docx", "xlsx"))
    try:
        if set(folder.iterdir()) != {doc, xls}:
            raise ValueError("Изменился состав пары.")
        _check_xml(doc)
        _check_xml(xls)
        expected = [headers, *values]
        table, = Document(doc).tables
        for row, wanted in zip(table.rows, expected, strict=True):
            if tuple(c.text for c in row.cells) != wanted:
                raise ValueError("Изменились данные таблицы Word.")
        book = load_workbook(xls, read_only=True, data_only=False)
        try:
            if book.sheetnames != ["Ответы на замечания", print_layout.PRINT_TITLE]:
                raise ValueError("Изменился список листов Excel.")
            for sheet, plan in zip(book.worksheets, (expected, printed), strict=True):
                if sheet.sheet_state != "visible" or (sheet.max_row, sheet.max_column) != (
                    len(plan), len(plan[0])
                ):
                    raise ValueError("Изменились границы таблицы Excel.")
                _check_addresses(sheet)
                sheet.reset_dimensions()
                for row, wanted in zip(sheet.iter_rows(), plan, strict=True):
                    if any(c.data_type in ("f", "e") for c in row) or tuple(
                        "" if c.value is None else c.value for c in row
                    ) != tuple("" if v is None else v for v in wanted):
                        raise ValueError("Изменились данные таблицы Excel.")
        finally:
            book.close()
    except Exception as exc:
        raise ValueError(
            "Не удалось сверить записанные файлы Word и Excel с ведомостью и ответами. "
            "Новая форма не выдана. Повторите выгрузку."
        ) from exc


def _folder(paths, key):
    out = paths["out"]
    check_directory(out)
    folder = out / ("Форма_" + key)
    check_directory(folder)
    return folder


def _file(folder, fmt):
    return folder / (_NAME + "." + fmt)


def _key(project, folder, basis):
    return revision([project, folder.name, basis, *[_hash(_file(folder, fmt)) for fmt in ("docx", "xlsx")]])


def build(project: str, *, expected=None) -> dict:
    paths = project_paths(project)
    from .issue_package import _remark_files

    with _ANSWERS_LOCK, answer_write_lock(project):
        data = load_answers(project)
        if not isinstance(data, dict) or not isinstance(data.get("answers"), list) or not data["answers"]:
            raise ValueError("Сначала подготовьте ответы на все замечания.")
        if data.get("partial") or data.get("count", len(data["answers"])) != len(data["answers"]):
            raise ValueError("Ответы сформированы не полностью. Дождитесь окончания и сверьте ведомость.")
        if data.get("project", project) != project:
            raise ValueError("Ответы относятся к другому объекту.")
        if expected is not None and revision(data) != expected:
            raise ValueError(CHANGED)
        if not _remark_files(paths):
            raise ValueError("Сначала загрузите исходный файл замечаний.")
        basis = _inputs(project, paths)[0]
    form = read_form(paths, data)
    form = replace(form, headers=_lines(form.headers))
    values, stats = _values(project, paths, data, form)
    key = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:12]
    dest = _folder(paths, key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent, prefix="~form-") as tmp:
        stage = Path(tmp) / dest.name
        stage.mkdir()
        _word(_file(stage, "docx"), project, form, values, stats)
        labels = tuple(_print_label(item) for item in data["answers"])
        printed = _excel(_file(stage, "xlsx"), project, form, values, dict(stats, print_labels=labels))
        sig = _key(project, stage, basis)
        _check_pair(stage, form.headers, values, printed)
        with _ANSWERS_LOCK, answer_write_lock(project):
            current = _remark_files(paths)
            if (
                not current
                or current[0].name != form.name
                or form.digest != _hash(current[0])
                or basis != _inputs(project, paths)[0]
                or data != load_answers(project)
                or sig != _key(project, stage, basis)
            ):
                raise ValueError(CHANGED)
            stage.rename(dest)
    return dict(
        revision=key + "." + sig,
        project=project,
        source=form.name,
        legacy=form.legacy,
        folder=dest.name,
        **stats,
    )


def open_file(project, token, fmt):
    if fmt not in ("docx", "xlsx") or not isinstance(token, str):
        raise ValueError(_MISSING)
    key, _, digest = token.partition(".")
    if not _ID.fullmatch(key) or not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError(_MISSING)
    paths = project_paths(project)
    folder = _folder(paths, key)
    with _ANSWERS_LOCK, answer_write_lock(project):
        try:
            if _key(project, folder, _inputs(project, paths)[0]) != digest:
                raise ValueError(CHANGED)
        except OSError as exc:
            raise ValueError(_MISSING) from exc
    return _file(folder, fmt)
