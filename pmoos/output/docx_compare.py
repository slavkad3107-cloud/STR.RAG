"""Проверка ручных изменений по месту и полному тексту блока Word. Файлы не изменяются."""
from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from lxml import etree

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_PARA_ID = "{http://schemas.microsoft.com/office/word/2010/wordml}paraId"
_VAL = _W + "val"
_P, _T, _TABLE, _ROW, _CELL, _BOX = (_W + s for s in ("p", "t", "tbl", "tr", "tc", "txbxContent"))
_SHAPE = {_W + name: i for i, name in enumerate(
    ("p", "tbl", "tr", "tc", "txbxContent", "sectPr", "gridSpan", "vMerge", "hMerge", "gridBefore", "gridAfter"), 1)}
_GRID = {_W + s for s in ("gridSpan", "vMerge", "hMerge", "gridBefore", "gridAfter")}
_HIDDEN = {_W + s for s in ("vanish", "webHidden", "specVanish")}
_STYLES = {_W + s for s in ("pStyle", "rStyle", "tblStyle")}
_UNSAFE = {_W + s for s in (
    "ins", "del", "delText", "moveFrom", "moveTo", "moveFromRangeStart", "moveFromRangeEnd",
    "moveToRangeStart", "moveToRangeEnd", "rPrChange", "pPrChange", "tcPrChange", "trPrChange",
    "cellIns", "cellDel", "cellMerge", "fldSimple", "fldChar", "instrText", "delInstrText",
    "sdt", "sym", "object", "subDoc", "softHyphen",
)} | {_MC + "AlternateContent", "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath",
      "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMathPara"}
_SPECIAL = {_W + "tab": "\t", _W + "br": "\n", _W + "cr": "\n", _W + "noBreakHyphen": "\u2011"}
_TAGS = tuple(set(_SHAPE) | _HIDDEN | _STYLES | _UNSAFE | set(_SPECIAL) | {_T, _W + "altChunk"})
_TITLE = re.compile(r"^\s*(?:том\s*№?\s*\d|(?:наименование\s+)?объект(?:а)?\s*[:«])", re.I)
_SCALAR = re.compile(r"[№+\-−–(]?\s*\d[\d\s.,:/−–+\-]*(?:[)%°²³A-Za-zА-Яа-яЁё]\S*)?")


@dataclass(slots=True)
class _Block:
    place: str
    text: str = ""
    unsafe: bool = False
    para_id: str | None = None
    cells: tuple[tuple[int, int, int], ...] = ()
    soft: int = 0
    soft_runs: tuple = ()


@dataclass(slots=True)
class _Table:
    number: int
    row: int = 0
    cell: int = 0
    paragraph: int = 0
    hidden: bool = False
    changed_row: bool = False
    changed_cell: bool = False


def _enabled(node) -> bool:
    return node.get(_VAL, "1").lower() not in ("0", "false", "off")


def _xml(package: ZipFile, name: str, limit: int):
    if package.getinfo(name).file_size > limit:
        raise ValueError(f"Файл DOCX слишком большой для безопасной сверки ({name}).")
    with package.open(name) as part:
        tree = etree.parse(part, etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False))
    if tree.docinfo.doctype:
        raise ValueError("Для сверки нужен DOCX без встроенных определений XML.")
    return tree.getroot()


_VISIBILITY = _HIDDEN | {_W + "color", _W + "w"}


def _obscures(node) -> bool:
    val = node.get(_VAL, "")
    if node.tag in _HIDDEN:
        return _enabled(node)
    if node.tag == _W + "color":
        return val.upper() == "FFFFFF"
    if node.tag == _W + "w":
        return not val.isdecimal() or len(val) > 3 or int(val) < 20
    return False


def _hidden_styles(package: ZipFile) -> tuple[set[str], bool]:
    """Учитываем невидимый текст, заданный в том числе через базовый стиль."""
    if "word/styles.xml" not in package.namelist():
        return set(), False
    root = _xml(package, "word/styles.xml", 16 << 20)
    return _style_visibility(root)


def _style_visibility(root) -> tuple[set[str], bool]:
    hidden = set()
    defaults = set()
    bases = {}
    for style in root.findall(_W + "style"):
        name = style.get(_W + "styleId", "")
        if style.get(_W + "default") in ("1", "true", "on"):
            defaults.add(name)
        if any(_obscures(node) for node in style.iter(*_VISIBILITY)):
            hidden.add(name)
        base = style.find(_W + "basedOn")
        if base is not None:
            bases[name] = base.get(_VAL)
    while True:
        new = {name for name, base in bases.items() if base in hidden} - hidden
        if not new:
            break
        hidden.update(new)
    props = root.find(_W + "docDefaults")
    return hidden, bool(defaults & hidden) or (props is not None and any(_obscures(n) for n in props.iter(*_VISIBILITY)))


def _soft_word(node) -> bool:
    """Узкий случай OCR — мягкий перенос внутри одного слова и одного фрагмента."""
    prev, nxt = node.getprevious(), node.getnext()
    return (not len(node) and not node.attrib and not node.text
            and node.getparent().tag == _W + "r" and node.getparent().getparent().tag == _P
            and prev is not None and prev.tag == _T and nxt is not None and nxt.tag == _T
            and bool(prev.text) and prev.text[-1].isalpha()
            and bool(nxt.text) and nxt.text[0].isalpha())


def soft_prefix_unchanged(offset: int, before: str, after: str) -> bool:
    """Перенос и всё до конца разделённого слова должны остаться перед правкой."""
    if offset <= 0 or offset >= len(before):
        return False
    start = end = offset
    while start and before[start - 1].isalpha():
        start -= 1
    if start and not before[start - 1].isspace():
        return False
    while end < len(before) and before[end].isalpha():
        end += 1
    return end < len(before) and before[end].isspace() and after.startswith(before[:end + 1])


def _soft_runs(para):
    """Границы фрагментов, пробелы и свойства печати вокруг ручной правки."""
    allowed = {_W + tag for tag in ("r", "pPr", "bookmarkStart", "bookmarkEnd")}
    if any(n.tag not in allowed for n in para):
        return ()
    result = []
    for run in para.findall(_W + "r"):
        if any(n.tag not in (_T, _W + "softHyphen", _W + "rPr") for n in run):
            return ()
        props = tuple(etree.tostring(n, with_tail=False)
                      for rpr in run.findall(_W + "rPr") for n in rpr
                      if n.tag != _W + "highlight" or n.get(_VAL) != "yellow")
        for t in run.findall(_T):
            result.append((props, t.get("{http://www.w3.org/XML/1998/namespace}space"), t.text or ""))
    return tuple(result)


def _same_soft_runs(a, b) -> bool:
    if not a or len(a) != len(b):
        return False
    changed = 0
    for old, new in zip(a, b):
        if old[:2] != new[:2]:
            return False
        changed += old[2] != new[2]
    return changed <= 1


def _read(path: Path, *, reference_count: int | None = None,
          for_reference: bool = False, addresses=None) -> tuple[list[_Block], bytearray]:
    try:
        with ZipFile(path) as package:
            if len(package.namelist()) != len(set(package.namelist())):
                raise ValueError("Внутри DOCX обнаружены повторяющиеся части документа.")
            # Проверяем именно ту часть архива, которую открывает Word.
            rels = _xml(package, "_rels/.rels", 2 << 20)
            targets = [r.get("Target") for r in rels if r.get("Type", "").endswith("/officeDocument")
                       and r.get("TargetMode", "Internal") == "Internal"]
            if targets not in (["word/document.xml"], ["/word/document.xml"]):
                raise ValueError("Не удалось однозначно определить основной документ Word.")
            root = _xml(package, "word/document.xml", 256 << 20)
            hidden, default_hidden = _hidden_styles(package)
    except (OSError, KeyError, BadZipFile, RuntimeError, etree.XMLSyntaxError, EOFError) as exc:
        raise ValueError("Не удалось прочитать DOCX. Проверьте формат и целостность документа.") from exc
    body = root.find(_W + "body")
    if body is None or root.tag != _W + "document" or len(root.findall(_W + "body")) != 1:
        raise ValueError("В DOCX нет основного текста тома.")
    # Один проход по событийной последовательности, в том же порядке, что body.iter(w:p).
    # Текст из рамки не должен второй раз оказаться в содержащем её абзаце.
    # Word добавляет обязательный пустой абзац после заключительной таблицы
    # при сохранении документа, созданного python-docx. Индексы прочих мест
    # не меняются. Не исключаем рисунки, строки с текстом и разрывы раздела.
    if reference_count is not None and len(body):
        tail = body[-1]
        if tail.tag == _W + "sectPr":
            tail = tail.getprevious()
        if (tail is not None and tail.tag == _P and tail.getprevious() is not None
                and tail.getprevious().tag == _W + "tbl"
                and all(child.tag == _W + "pPr" for child in tail)
                and not any(True for _ in tail.iter(_W + "sectPr", _T, *_UNSAFE))
                and sum(1 for _ in body.iter(_P)) == reference_count + 1):
            body.remove(tail)
    blocks: list[_Block] = []
    layout = bytearray()
    paragraphs = []
    tables = []
    boxes = []
    table_no = box_no = body_no = unsafe_depth = field_depth = move_depth = 0
    tags = _TAGS + (_W + "color", _W + "w")
    for event, node in etree.iterwalk(body, events=("start", "end"), tag=tags):
        tag = node.tag
        start = event == "start"
        if tag in _SHAPE:
            layout.append(_SHAPE[tag] * 2 + int(start))
            if start and tag in _GRID:
                layout.extend(node.get(_VAL, "continue").encode() + b"\0")
        if tag == _P:
            if start:
                if boxes:
                    boxes[-1][1] += 1
                    place = f"Рамка {boxes[-1][0]}, абзац {boxes[-1][1]}"
                elif tables:
                    table = tables[-1]
                    table.paragraph += 1
                    place = (f"Таблица {table.number}, строка {table.row}, ячейка {table.cell}, "
                             f"абзац {table.paragraph}")
                else:
                    body_no += 1
                    place = f"Абзац {body_no}"
                unsafe = default_hidden or unsafe_depth or field_depth or move_depth or any(
                    t.hidden or t.changed_row or t.changed_cell for t in tables)
                block = _Block(place, unsafe=bool(unsafe), para_id=node.get(_PARA_ID))
                if tables:
                    block.cells = tuple((t.number, t.row, t.cell) for t in tables)
                blocks.append(block)
                paragraphs.append((block, []))
            else:
                block, pieces = paragraphs.pop()
                block.text = "".join(pieces)
                if block.soft and not block.unsafe:
                    block.soft_runs = _soft_runs(node)
                    block.unsafe = not block.soft_runs
        elif tag == _TABLE:
            if start:
                table_no += 1
                tables.append(_Table(table_no))
            else:
                tables.pop()
        elif start and tag == _ROW and tables:
            table = tables[-1]
            table.row += 1
            table.cell = 0
            table.changed_row = False
        elif start and tag == _CELL and tables:
            table = tables[-1]
            table.cell += 1
            table.paragraph = 0
            table.changed_cell = False
        elif tag == _BOX:
            if start:
                box_no += 1
                boxes.append([box_no, 0])
            else:
                boxes.pop()
        elif tag == _W+"softHyphen" and paragraphs and not for_reference and _soft_word(node):
            if start:
                current, pieces = paragraphs[-1]
                if current.soft:
                    current.unsafe = True
                else:
                    current.soft = sum(map(len, pieces))
        elif tag in _UNSAFE:
            unsafe_depth += 1 if start else -1
            if start:
                if paragraphs:
                    paragraphs[-1][0].unsafe = True
                if tables and node.getparent().tag == _W + "trPr":
                    tables[-1].changed_row = True
                if tables and node.getparent().tag == _W + "tcPr":
                    tables[-1].changed_cell = True
                if tag.endswith("RangeStart"):
                    move_depth += 1
                elif tag.endswith("RangeEnd"):
                    move_depth = max(0, move_depth - 1)
                if tag == _W + "fldChar":
                    kind = node.get(_W + "fldCharType")
                    field_depth = max(0, field_depth + (kind == "begin") - (kind == "end"))
        elif not start:
            continue
        elif tag == _T and paragraphs:
            paragraphs[-1][1].append(node.text or "")
        elif tag in _SPECIAL and paragraphs and node.getparent().tag == _W + "r":
            paragraphs[-1][1].append(_SPECIAL[tag])
        elif tag == _W + "altChunk":
            raise ValueError("Сверка DOCX со вставленным внешним документом не поддерживается.")
        elif ((tag in _VISIBILITY and _obscures(node)) or (tag in _STYLES and node.get(_VAL) in hidden)
              or (tag in (_W + "vMerge", _W + "hMerge") and node.get(_VAL) != "restart")):
            if tag == _W + "tblStyle" and tables:
                tables[-1].hidden = True
            elif paragraphs:
                paragraphs[-1][0].unsafe = True
            elif tables:
                tables[-1].changed_cell = True
    if not any(block.text.strip() for block in blocks):
        raise ValueError("В DOCX не найден текст для сверки с рабочей копией.")
    if addresses is not None:
        from .returned_address import ReturnedAddresses
        addresses.append(ReturnedAddresses(body, blocks, (hidden, default_hidden)))
    return blocks, layout


def text_blocks(path: Path, *, addresses=None) -> list[tuple[str, str]]:
    """Один блок на каждый w:p основного текста, включая пустые абзацы, ячейки и рамки."""
    return [(b.place, b.text) for b in _read(path, addresses=addresses)[0]]


def _cuts_token(text: str, start: int, end: int) -> bool:
    """Не заменять «5» внутри «15», «0,5», «5.01» и «5 000»."""
    if start and text[start].isalnum() and text[start - 1].isalnum():
        return True
    if end < len(text) and text[end - 1].isalnum() and text[end].isalnum():
        return True
    if start and text[start].isdigit() and text[start - 1] in "+-−":
        return True
    # Граница может попасть и с другой стороны десятичной запятой.
    for pos in (start, end):
        if 0 < pos < len(text):
            if text[pos] in "/^⁺⁻" and text[pos-1].isalnum():
                return True
            if text[pos-1] in "/^⁺⁻" and text[pos].isalnum():
                return True
            if text[pos-1].isdigit() and re.match(r"[ \t\u00a0\u202f]+\d{3}(?!\d)", text[pos:]):
                return True
            if text[pos].isdigit() and re.search(r"\d[ \t\u00a0\u202f]+$", text[:pos]):
                return True
        if (0 < pos < len(text) - 1 and text[pos] in ".," and text[pos-1].isdigit()
                and text[pos+1].isdigit()):
            return True
        if (1 < pos < len(text) and text[pos-1] in ".," and text[pos-2].isdigit()
                and text[pos].isdigit()):
            return True
    separators = ".,/ \u00a0\u202f"
    return ((text[start].isdigit() and start > 1 and text[start - 1] in separators and text[start - 2].isdigit())
            or (text[end - 1].isdigit() and end + 1 < len(text) and text[end] in separators and text[end + 1].isdigit()))


def _check_contexts(before, after, changes, owners, old_counts):
    """Числовая ячейка без прежних подписей может относиться к другому источнику.

    В таблице допускаем несколько независимо совпавших значений. Смена заголовка,
    подписи строки или неразобранное изменение лишают соседние ячейки опоры.
    """
    exact = {i for i, result in owners.items() if result["match"]}
    uncertain = (changes - exact) | {i for i, (a, b) in enumerate(zip(before, after)) if a.unsafe != b.unsafe or a.soft != b.soft}
    uncertain_tables = {t for i in uncertain for t, _, _ in before[i].cells}
    changed_headers = {t for i in exact for t, r, _ in before[i].cells if r == 1}
    changed_labels = {(t, r) for i in exact for t, r, c in before[i].cells if c == 1}
    for i in exact:
        block = before[i]
        if any(t in uncertain_tables or (r != 1 and t in changed_headers)
               or (c != 1 and (t, r) in changed_labels) for t, r, c in block.cells):
            owners[i].update(match=False, reason="Изменились подписи или другие ячейки таблицы. Сверьте строку и графу.")
        elif block.soft or old_counts[block.text] > 1:
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(before) and not before[j].text.strip() and j not in uncertain:
                    j += step
                if j in uncertain:
                    owners[i].update(match=False, reason="Изменилось окружение абзаца. Сверьте место.")
                    break
    # В конверсии PDF число и идентификатор его строки могут быть разделены
    # десятками абзацев. Учитываем и изменения, отклонённые на предыдущем шаге.
    if uncertain or any(not owners[i]["match"] for i in exact):
        for i in exact:
            if not before[i].cells and _SCALAR.fullmatch(before[i].text.strip()):
                owners[i].update(match=False, reason="Число записано отдельным абзацем, а в томе есть другие "
                                 "несверенные изменения. Проверьте источник значения.")


def compare_docx(original: Path, returned: Path, rows: list[dict]) -> dict:
    """Проверить ручные правки по точному тексту. Индекс специалиста — номер w:p с нуля."""
    from . import returned_address
    maps = [] if any(returned_address.needed(row) for row in rows) else None
    checks = []
    before, shape = _read(original, addresses=maps)
    after, new_shape = _read(returned, reference_count=len(before), addresses=maps)
    if shape != new_shape:
        raise ValueError("Структура DOCX отличается от рабочей копии. Проверьте абзацы, таблицы и ячейки.")
    # Word часто сохраняет устойчивые идентификаторы абзацев. Независимо от
    # общего числа строк переставленный блок нельзя принять за исходный.
    ids = Counter(b.para_id for b in before if b.para_id)
    if ids:
        returned_ids = Counter(b.para_id for b in after if b.para_id)
        if any(a.para_id != b.para_id and ids[a.para_id] == returned_ids[a.para_id] == 1
               for a, b in zip(before, after)):
            raise ValueError("Изменился порядок абзацев DOCX. Проверьте структуру тома.")
    changes = {i for i, (a, b) in enumerate(zip(before, after)) if a.text != b.text}
    from .calculation_guard import window_loss
    from .word_preview import editable
    for i in sorted(changes):
        # Возвращённая вручную копия может содержать правки и вне назначенных
        # мест. Сверяем обе стороны каждого изменения за один проход по Word.
        editable(before[i].text, after[i].text, place=before[i].place)
        problem = window_loss(before[i].text, after[i].text,
                              "\n".join(b.text for b in before[max(0, i-2):i]),
                              "\n".join(b.text for b in before[i+1:i+3]))
        if problem:
            raise ValueError(f"{before[i].place}. В возвращённом Word нужно {problem}.")
    # Нулевой символ недопустим в XML. Поиск по одной строке не пересечёт
    # границу абзаца и не требует цикла Python по всему тому для каждой правки.
    text = "\0".join(b.text for b in before)
    offsets = []
    offset = 0
    for b in before:
        offsets.append(offset)
        offset += len(b.text) + 1
    old_counts = Counter(b.text for b in before)
    new_counts = Counter(b.text for b in after)
    results = []
    owners = {}
    for row in rows:
        result = dict(match=False, reason="", place="", before="", after="")
        results.append(result)
        if row.get("mode") != "manual":
            result["reason"] = "Эта строка не относится к ручному размещению."
            continue
        was, shall = row.get("was"), row.get("shall")
        if (not all(isinstance(s, str) and s.strip() and "\0" not in s for s in (was, shall))
                or was.strip() == shall.strip()):
            result["reason"] = "Нужны разные непустые тексты «было» и «стало»."
            continue
        if "_target_index" in row:
            i = row["_target_index"]
            if type(i) is not int or not 0 <= i < len(before) or before[i].text != was:
                result["reason"] = "В выбранном месте исходный абзац не совпадает с «было»."
                continue
            start = 0
        else:
            pos = text.find(was)
            if pos < 0:
                result["reason"] = "Точная цитата «было» не найдена в одном абзаце или ячейке."
                continue
            if text.find(was, pos + 1) >= 0:
                result["reason"] = "Цитата повторяется. Выберите конкретный абзац или ячейку."
                continue
            i = bisect_right(offsets, pos) - 1
            start = pos - offsets[i]
        a, b = before[i], after[i]
        result.update(place=a.place, before=a.text, after=b.text)
        end = start + len(was)
        if _cuts_token(a.text, start, end):
            result["reason"] = "Цитата обрывает слово или число. Выберите полный абзац."
            continue
        if i in owners:
            owners[i].update(match=False, reason="Несколько правок претендуют на одно место.")
            result["reason"] = owners[i]["reason"]
            continue
        owners[i] = result
        if (a.unsafe or b.unsafe or a.soft != b.soft
                or a.soft and ("_target_index" not in row or not soft_prefix_unchanged(a.soft, a.text, b.text)
                               or not _same_soft_runs(a.soft_runs, b.soft_runs))):
            result["reason"] = "В этом месте есть скрытый текст, поле, исправления Word или сложная разметка."
        elif i not in changes:
            result["reason"] = "В выбранном месте текст не изменился."
        elif b.text != a.text[:start] + shall + a.text[end:]:
            result["reason"] = "Итоговый текст абзаца не совпадает с ожидаемым «стало»."
        elif new_counts[a.text] >= old_counts[a.text] or new_counts[b.text] > 1 or old_counts[b.text]:
            result["reason"] = "Исходный или новый абзац повторяется в другом месте тома."
        else:
            result.update(match=True, reason="Текст точно совпал в исходном месте.")
            if maps:
                checks.append((row, i, result))
    _check_contexts(before, after, changes, owners, old_counts)
    if maps:
        returned_address.verify(maps, checks)
    # Совпадения одной строки в чужом документе недостаточно. Опорой служат
    # только непустые блоки на прежних местах, без «похожих» слов или чисел.
    stable = {b.text for i, b in enumerate(before) if i not in changes and b.text.strip()}
    other = {before[i].text for i in changes if i not in owners and before[i].text.strip()}
    unknown = {i for i in changes if i not in owners or not owners[i]["match"]}
    different_title = any(i not in owners and _TITLE.match(before[i].text) for i in changes)
    if different_title or len(other) > len(stable) or (not stable and len(unknown) > 1):
        raise ValueError("Документ не соответствует выданной рабочей копии. Проверьте объект, том и редакцию.")
    return {"rows": results, "changes": len(changes), "blocks": len(before)}
