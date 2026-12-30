"""Проверка напечатанного номера таблицы по реальному положению ячеек в Word."""

from __future__ import annotations

import re
from collections import Counter

from .placement_address import IncompleteRange, _series

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_LABEL = r"табл(?:иц(?:а|ы|е|у|ей|ах|ам|ами)?|\.?)\s*№?\s*"
_NUM = r"(\d+(?:\.\d+)*)(?!\d|\.\d)"
_TABLE = re.compile(r"(?<!\w)" + _LABEL + _NUM, re.I)
_MORE = re.compile(r"\s*(?:[,;]|и\b|по\b|[-–—])\s*(?:" + _LABEL + r")?№?\s*" + _NUM, re.I)
_VOLUME = re.compile(r"(?<!\w)том(?:а|е)?\s*№?\s*" + _NUM, re.I)
_FIELD = re.compile(
    r"(?<!\w)(строк(?:а|у|е|и|ах)?|граф(?:а|у|е|ы|ах)?|столб(?:ец|ца|це|цы|цах)|"
    r"колонк(?:а|е|у|и|ах)|ячейк(?:а|е|у|и|ах))\s*№?\s*(\d+)",
    re.I,
)
_TO_TABLE = re.compile(
    r"\s*[,;:(]?\s*(?:(?:п\.?|пункт[ае]?|раздел[ае]?)\s*№?\s*\d+(?:\.\d+)*\s*[,;:(]?\s*)?"
    r"(?:(?:лист[ае]?|стр\.?|страниц[ае])\s*№?\s*\d+\s*\)?\s*[,;:]?\s*)?(?:в\s+)?",
    re.I,
)
_CONTEXT = re.compile(r"(?:\b(?:до|перед|после|выше|ниже|см\.?(?:\s+также)?|ссылк\w*\s+на)\s+)$", re.I)
_CAPTION = re.compile(r"(?:таблица|табл\.)\s*№?\s*" + _NUM + r"\.?(?:\s*[-–—:]\s*[^\d\s].*|\s*)", re.I)
_UNSAFE = {
    _W + name
    for name in (
        "drawing",
        "pict",
        "txbxContent",
        "ins",
        "del",
        "moveFrom",
        "moveTo",
        "fldChar",
        "fldSimple",
        "instrText",
        "vanish",
        "webHidden",
        "specVanish",
        "sectPr",
        "object",
        "numPr",
        "sym",
        "br",
        "cr",
        "hyperlink",
    )
}


def _lists(address):
    text = re.sub(
        r"(?<=\d)\s*(?:\.{2,}|…)\s*(?=\d)", "–", address.replace("‑", "-").replace("−", "-").replace("‒", "-")
    )
    cursor = 0
    for match in _TABLE.finditer(text):
        if match.start() < cursor:
            continue
        tail = match
        while more := _MORE.match(text, tail.end()):
            tail = more
        cursor = tail.end()
        if not _CONTEXT.search(text[: match.start()]):
            yield text, match, cursor


def numbers(address):
    wanted = set()
    for text, match, end in _lists(address):
        if end < len(text) and text[end].isalpha():
            raise IncompleteRange("проверьте буквенное обозначение таблицы")
        wanted.update(_series(text, match, _MORE))
    return wanted


def _mentioned(remark, token, fields=None):
    """Только адрес в замечании. Ссылка на нормативную таблицу не задаёт место правки."""
    if not token or "табл" not in remark.lower():
        return set()
    from .book_tables import requested

    name = f"Том {token}.docx"
    expected = requested(remark, name)
    # В ведомости после ячейки с адресом следует основание замечания.
    for sentence in re.split(r"(?<=\d)\.(?=\s+[^\s\d])", remark):
        if "табл" in sentence.lower():
            expected.update(requested(sentence, name))
    for text, match, end in _lists(remark):
        lead = text[max(0, match.start() - 180) : match.start()]
        tail = text[end:]
        if re.match(r"\s*(?:СП|ГОСТ|СНиП|СанПиН|рекомендац\w*|стандарт\w*)\b", tail, re.I):
            continue
        if re.match(r"\s+(?:в\s+)?том[ае]?\s*№?\s*" + re.escape(token) + r"(?!\w|\.\d)", tail, re.I) or any(
            v[1] == token
            and _TO_TABLE.fullmatch(lead[v.end() :])
            and not re.search(r"\b(?:не|кроме|исключая)\s*$", lead[: v.start()], re.I)
            for v in _VOLUME.finditer(lead)
        ):
            expected.update(_series(text, match, _MORE))
            if fields is not None:
                # Только координаты непосредственно в адресе. Дальше может
                # начинаться пояснение или ссылка на таблицу из норматива.
                cells = re.split(r"(?<=\d)\.(?=\s|$)|[)\n]", tail, 1)[0]
                if re.match(r"\s*[,;:(]?\s*(?:строк|граф|столб|колонк|ячейк)", cells, re.I):
                    fields.append(cells)
    return expected


def _label(table, visibility):
    """Берём отдельную подпись непосредственно над таблицей. Не продолжаем поиск через текст или другую таблицу."""
    if table.getparent().tag != _W + "body" or table.find(_W + "tblPr/" + _W + "tblpPr") is not None:
        return ""
    para = table.getprevious()
    from .docx_compare import _VISIBILITY, _obscures

    hidden, default_hidden = visibility
    while para is not None and para.tag == _W + "p":
        if default_hidden or any(
            el.tag in _UNSAFE
            or el.tag in _VISIBILITY
            and _obscures(el)
            or el.tag in (_W + "pStyle", _W + "rStyle")
            and el.get(_W + "val") in hidden
            for el in para.iter()
        ):
            return ""
        text = "".join(
            el.text or "" if el.tag == _W + "t" else " " for el in para.iter(_W + "t", _W + "tab")
        ).strip()
        if text:
            m = _CAPTION.fullmatch(text)
            return m[1] if m and len(text) <= 350 and not re.search(r"\.{3,}|…", text) else ""
        para = para.getprevious()
    return ""


class WordTables:
    """Индексы w:p совпадают с _Index и _read. Порядковый номер w:tbl в файле не равен подписи."""

    def __init__(self, body, *, doc=None, visibility=None):
        self.body = body
        self.doc = doc
        self.visibility = visibility
        self.labels = None

    def _index(self):
        if self.visibility is None:
            from .docx_compare import _style_visibility

            self.visibility = (
                _style_visibility(self.doc.styles.element) if self.doc is not None else (set(), False)
            )
        tables = {tbl: _label(tbl, self.visibility) for tbl in self.body.iter(_W + "tbl")}
        coords = {}
        for tbl, label in tables.items():
            if not label or any(
                True
                for _ in tbl.iter(
                    *(
                        _W + k
                        for k in (
                            "vMerge",
                            "hMerge",
                            "gridSpan",
                            "gridBefore",
                            "gridAfter",
                            "tblpPr",
                            "tblHeader",
                            "ins",
                            "del",
                        )
                    )
                )
            ):
                continue
            first = tbl.find(_W + "tr/" + _W + "tc")
            heading = "".join(el.text or "" for el in first.iter(_W + "t")) if first is not None else ""
            if re.match(r"\s*(?:№|номер\b|п\s*/\s*п\b)", heading, re.I):
                # У таблицы есть печатная нумерация. Порядок w:tr с учётом
                # заголовков сам по себе не подтверждает номер нужной строки.
                continue
            for r, tr in enumerate(tbl.findall(_W + "tr"), 1):
                for c, tc in enumerate(tr.findall(_W + "tc"), 1):
                    coords[tc] = (r, c)
        counts = Counter(tables.values())
        self.labels = {}
        self.positions = {}
        self.cells = {}
        ids = {}
        for i, p in enumerate(self.body.iter(_W + "p")):
            table = next(p.iterancestors(_W + "tbl"), None)
            if table is None:
                continue
            number = tables.get(table, "")
            simple = p.getparent().tag == _W + "tc" and p.getparent().getparent().tag == _W + "tr"
            self.labels[i] = number if simple and counts[number] == 1 else ""
            self.positions[i] = coords.get(p.getparent())
            self.cells[i] = ids.setdefault(p.getparent(), len(ids))
        self.body = None
        self.doc = None

    def check(self, indices, address, remark="", token="", *, partial=False, insert=False):
        if "табл" not in (address + remark).lower():
            return ""
        try:
            fields = [address]
            wanted = numbers(address)
            mentioned = _mentioned(remark, token, fields)
        except IncompleteRange as exc:
            return f"не удалось проверить таблицы — {exc}"
        if not wanted and not mentioned:
            return ""
        if self.labels is None:
            self._index()
        seen = {self.labels.get(i) for i in indices}
        if insert or not seen or None in seen:
            return "место записи находится вне подтверждённой ячейки таблицы Word"
        if "" in seen:
            return "не удалось однозначно определить номер таблицы по подписи в Word"
        if mentioned and wanted - mentioned:
            return f"таблица {min(wanted - mentioned)} не совпадает с адресом в замечании"
        required = wanted or mentioned
        if seen - required:
            return f"найдено другое место — таблица {min(seen - required)}"
        if not partial and required - seen:
            return f"не подтверждено место правки в таблице {min(required - seen)}"
        if len({self.cells[i] for i in indices}) > len(seen):
            return "цитата встречается в разных ячейках одной таблицы. Укажите точное место"
        detail = "\n".join(fields)
        for field in _FIELD.finditer(detail):
            if (
                _MORE.match(detail, field.end())
                or len(field[2]) > 6
                or re.match(r"\s*(?:\.{2,}|…|[‑−‒/])\s*\d|\.\d", detail[field.end() :])
            ):
                return "перечислите места в строках и графах отдельными правками"
            for i in indices:
                coords = self.positions.get(i)
                if not coords:
                    return "не удалось определить строку и графу таблицы Word"
                if coords[0 if field[1].lower().startswith("строк") else 1] != int(field[2]):
                    return f"найдено другое место в таблице Word — строка {coords[0]}, графа {coords[1]} (с заголовком)"
        return ""


def previous_problem(report, row, answer, token):
    check = report.get("word_table_check")
    if type(check) is int and check == 1:
        return False
    edits = answer.get("volume_edits")
    edit = edits.get(token) if isinstance(edits, dict) else {}
    for value in (
        row.get("location"),
        row.get("location_answer"),
        row.get("where"),
        answer.get("edit_location"),
        edit.get("edit_location") if isinstance(edit, dict) else "",
    ):
        try:
            if numbers(str(value or "")):
                return True
        except IncompleteRange:
            return True
    try:
        return bool(_mentioned(row.get("remark") or answer.get("remark") or "", token))
    except IncompleteRange:
        return True
