"""Проверка физических граф исходной ведомости перед заполнением её копии."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import os
import re

from . import remark_tables as table
from .remark_files import versions
from .form_visibility import check_office, check_pdf


@dataclass(frozen=True)
class Form:
    name: str
    digest: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    legacy: bool
    number_column: int = 0
    text_column: int = 1


_NO_TABLE = (
    "Не удалось однозначно определить таблицу замечаний. "
    "Нужны номер, текст замечания и отдельные графы с реквизитами, если они есть. "
    "Проверьте исходную ведомость или используйте обычную таблицу ответов."
)
_REPLY = re.compile(r"ответ(?:ы)?(?: на замечани[ея])?(?: эксперт[ау])?")
_REFERENCE = re.compile(
    r"источники?(?: ответа)?(?:(?:,? (?:раздел|файл|страница|лист|стр\.?))*"
    r"| \((?:том|раздел),\s*файл,\s*(?:страница|лист|стр\.?)\))"
)
_ENTRY = re.compile(r"(?:№\s*)?(?:[a-zа-яё][.-]?)?\d+(?:[.-]\d+)*(?:-?[a-zа-яё])?[.)]?", re.I)


def _spaces(text: str) -> str:
    return " ".join(text.split())


def _pdf_header(row: list[str]) -> list[list[str]]:
    """У первой записи может не быть горизонтальной границы с шапкой.

    Разделяем только по настоящему переводу строки в графе номера, если
    во всех исходных графах первая строка является известным заголовком.
    """
    if not row or "\n" not in row[0]:
        return [row]
    number, _, value = row[0].partition("\n")
    if not table._number(table._key(number)) or not value.strip():
        return [row]
    headers, values = [number], [value]
    for cell in row[1:]:
        first, _, tail = cell.partition("\n")
        if _REFERENCE.fullmatch(table._key(cell)) or _REPLY.fullmatch(table._key(cell)):
            headers.append(cell)
            values.append("")
        else:
            headers.append(first)
            values.append(tail)
    if not table.explicit(table.Table("PDF", [headers])):
        raise ValueError(_NO_TABLE)
    return [headers, values]


def _pdf_table(path: Path) -> table.Table:
    import fitz
    from ..output.source_page import _PDF_LOCK

    rows = []
    with _PDF_LOCK, fitz.open(str(path)) as doc:
        if doc.needs_pass or not len(doc):
            raise ValueError("Для сверки откройте доступный PDF с текстовой таблицей.")
        for page in doc:
            # Метаданные поворота влияют на find_tables, тогда как текст и
            # границы ячеек читаются в исходных координатах. Меняем только
            # представление открытой страницы, документ не сохраняем.
            if page.rotation:
                page.set_rotation(0)
            found = page.find_tables().tables
            if len(found) != 1:
                raise ValueError(
                    f"PDF, страница {page.number + 1}. Нужна одна таблица с видимыми границами. "
                    "Для скана используйте проверенный исходник Word или Excel."
                )
            extracted = found[0].extract()
            if not extracted or any(v is None for r in extracted for v in r):
                raise ValueError(f"PDF, страница {page.number + 1}. Проверьте объединённые ячейки.")
            first, *rest = extracted
            header = _pdf_header(first)
            check_pdf(page, found[0], len(header) > 1)
            rows.extend(header)
            rows.extend(rest)
    return table.Table("Ведомость PDF", [[_spaces(v) for v in r] for r in rows])


def _read(path: Path) -> table.Table:
    suffix = path.suffix.casefold()
    if suffix not in (".pdf", ".docx", ".xlsx"):
        raise ValueError("Для заполнения формы нужен файл замечаний PDF, DOCX или XLSX.")
    try:
        if suffix == ".pdf":
            return _pdf_table(path)
        check_office(path)
        matches = [t for t in table.read_tables(path) if any(any(r) for r in t.rows)]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            "Не удалось прочитать ведомость замечаний. Проверьте файл в исходной программе."
        ) from exc
    if len(matches) != 1:
        raise ValueError("В исходнике нужна одна видимая таблица замечаний. Проверьте листы или таблицы.")
    return matches[0]


def _columns(grid: table.Table, spec: table.Columns) -> tuple[tuple[str, ...], int]:
    headers = list(grid.rows[spec.header])
    while headers and not headers[-1].strip():
        headers.pop()
    keys = [table._key(v) for v in headers]
    if spec.number is None or spec.exported or len(keys) != len(set(keys)):
        raise ValueError(_NO_TABLE)
    # Исходные поля образуют непрерывный блок. Ни один столбец не переносим
    # через ответ, не пропускаем неизвестную графу и не переупорядочиваем данные.
    counters = [i for i, key in enumerate(keys) if i != spec.number
                and table._compact(key) in table._ORDER | {"порядок"}]
    if len(counters) > 1:
        raise ValueError("В ведомости несколько граф порядка. Уточните нумерацию строк в копии.")
    fields = sorted((spec.number, spec.text, *spec.details, *counters))
    original = len(fields)
    if original > table.MAX_FORM_INPUTS:
        raise ValueError(f"В форме больше {table.MAX_FORM_INPUTS} исходных граф. "
                         "Используйте обычную таблицу ответов.")
    if fields != list(range(original)):
        raise ValueError("Не удалось однозначно определить порядок граф. Сначала укажите исходные "
                         "данные замечания, после них оставьте пустыми «Ответ» и «Источник».")
    tail = keys[original:]
    if (
        len(tail) > 2
        or (tail and not _REPLY.fullmatch(tail[0]))
        or (len(tail) == 2 and not _REFERENCE.fullmatch(tail[1]))
    ):
        raise ValueError(
            "Неясно, какие графы заполнять. После исходных данных допустимы только пустые "
            "графы «Ответ» и «Источник». Остальные графы не удалялись."
        )
    if not tail:
        headers.append("Ответ")
    if len(tail) < 2:
        headers.append("Источник, раздел, файл, страница")
    return tuple(headers), original


def match(grid: table.Table, answers: list[dict]):
    headers, rows, _ = _match(grid, answers)
    return headers, rows


def _match(grid: table.Table, answers: list[dict], *, pdf=False):
    spec = table.explicit(grid)
    if spec is None or spec.number is None:
        raise ValueError(_NO_TABLE)
    # При разборе PDF границы заголовка и первой строки проверяются по первой графе.
    if pdf and (spec.number, spec.text) != (0, 1):
        raise ValueError("Для PDF нужны номер в первой графе и замечание во второй. "
                         "Для другого порядка используйте проверенный исходник Word или Excel.")
    if grid.formulas:
        raise ValueError(
            "В ведомости есть формула или ошибка Excel. Для сверки нужны проверенные текстовые значения."
        )
    headers, original = _columns(grid, spec)
    first = grid.rows[spec.header]
    rows = []
    seen = set()
    for pos, row in enumerate(grid.rows):
        if not any(row) or pos == spec.header:
            continue
        if pos < spec.header:
            title = table._get(row, 0)
            candidate = table._get(row, spec.number)
            if (len(set(filter(None, row))) > 1 or _ENTRY.fullmatch(title)
                    or (candidate and candidate != title)):
                raise ValueError("Перед заголовком найдены другие записи. Проверьте начало таблицы.")
            continue
        if [table._key(t) for t in row] == [table._key(t) for t in first]:
            continue
        number = table._get(row, spec.number)
        if not number or "\n" in number or "\r" in number:
            raise ValueError(f"Проверьте номер в строке {pos + 1} исходной таблицы.")
        key = _spaces(number).casefold()
        if key in seen:
            raise ValueError(f"Номер №{number} в исходной ведомости повторяется. Уточните нумерацию.")
        seen.add(key)
        if any(row[original:]):
            raise ValueError(
                f"№{number}. В исходнике уже заполнены дополнительные графы. "
                "Чтобы сохранить их, используйте обычную таблицу ответов."
            )
        if len(row) < original and not grid.sparse_rows:
            raise ValueError(f"№{number}. В строке отсутствуют исходные графы.")
        rows.append(tuple(row[:original]) + ("",) * max(0, original - len(row)))
    # Используем правила импорта, но без подстановки номеров и переименования дублей.
    counters = set(range(original)).difference((spec.number, spec.text, *spec.details))
    required = table._extract(grid, spec, extra_columns=counters)
    if not rows or len(required) != len(rows) or len(answers) != len(rows):
        raise ValueError(
            f"В ведомости строк — {len(rows)}, в ответах — {len(answers)}. "
            "Сверьте весь список замечаний, включая пропущенные номера."
        )
    for (number, text), item in zip(required, answers, strict=True):
        if (
            not isinstance(item, dict)
            or str(item.get("number") or "") != number
            or not isinstance(item.get("remark"), str)
            or item["remark"].split() != text.split()
        ):
            raise ValueError(
                f"№{number}. Номер, порядок или текст с реквизитами не совпадает. "
                "Сверьте ведомость с карточками в разделе «Ответы»."
            )
    return headers, tuple(rows), spec


def read_form(paths, data: dict) -> Form:
    from ..output.issue_package import _hash

    files = versions(paths["remarks_dir"])
    if not files:
        raise ValueError("Загрузите файл замечаний. Без него исходные графы восстановить нельзя.")
    expected = data.get("remarks_file")
    if "remarks_file" not in data and len(files) != 1:
        raise ValueError(
            "У старых ответов несколько возможных ведомостей. Уточните редакцию в разделе «Ответы»."
        )
    path = files[0]
    digest = _hash(path)
    if os.environ.get("STRRAG_REVIEW_PROJECT"):
        from ..core.review_profile import live_manifest, validate_answers

        project = paths["root"].name
        manifest = live_manifest(paths["root"].parent.parent, project)
        validate_answers(project, manifest, data)
        if (manifest.get("files") or {}).get("remarks/" + path.name) != digest:
            raise ValueError("Исходная ведомость не совпадает с описью проверочной копии.")
    if "remarks_file" in data and expected != {"name": path.name, "sha256": digest}:
        raise ValueError("Файл замечаний изменился. Сверьте его с текущей редакцией ответов.")
    headers, rows, spec = _match(_read(path), data["answers"], pdf=path.suffix.casefold() == ".pdf")
    if versions(paths["remarks_dir"]) != files or _hash(path) != digest:
        raise ValueError("Во время чтения изменилась ведомость. Повторите сверку.")
    return Form(path.name, digest, headers, rows, not expected, spec.number, spec.text)
