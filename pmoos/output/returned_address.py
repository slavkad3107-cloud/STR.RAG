"""Проверка адреса ручной правки в исходном и возвращённом Word."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from . import placement_address as address
from .word_tables import WordTables

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _fields(row):
    return (
        row.get("location") or row.get("location_answer") or "",
        row.get("remark") or "",
        row.get("_volume_token") or "",
    )


def needed(row):
    where, remark, token = _fields(row)
    return row.get("mode") == "manual" and (
        "табл" in (where + remark).lower() or address.addressed(where, remark, token)
    )


def _page_marker(para):
    runs = [r for r in para.findall(_W + "r") if any((t.text or "").strip() for t in r.iter(_W + "t"))]
    for run in runs:
        props = run.find(_W + "rPr")
        if props is None:
            return False
        bold = props.find(_W + "b")
        size = props.find(_W + "sz")
        if (
            bold is None
            or bold.get(_W + "val") in ("0", "false", "off")
            or size is None
            or size.get(_W + "val") != "18"
        ):
            return False
    return bool(runs)


class ReturnedAddresses:
    """Обходим уже прочитанное дерево. Открывать архив повторно для каждого замечания не требуется."""

    def __init__(self, body, blocks, visibility):
        self.blocks = blocks
        self.text = [block.text for block in blocks]
        self.cell = [bool(block.cells) for block in blocks]
        self.noise = {i for i, b in enumerate(blocks) if b.unsafe or b.place.startswith("Рамка ")}
        self.toc = set()
        self.tables = WordTables(body, visibility=visibility)
        self.tables._index()
        self.styles = []
        self._pdf_starts = []
        for i, p in enumerate(body.iter(_W + "p")):
            style = p.find(_W + "pPr/" + _W + "pStyle")
            self.styles.append(style.get(_W + "val", "") if style is not None else "")
            mark = address._MARK.fullmatch(self.text[i].strip())
            if mark and self._pdf_starts is not None and _page_marker(p):
                if int(mark[1]) != len(self._pdf_starts) + 1:
                    self._pdf_starts = None
                else:
                    self._pdf_starts.append(i)
        if len(self.styles) != len(blocks):
            raise ValueError("Не удалось определить положение абзацев Word.")

    def _reference(self, row, indices, returned):
        """Ручная замена только ссылки перед таблицами по проверенному предложению."""
        from . import table_reference
        from .word_tables import numbers

        i = row.get("_target_index")
        if indices != [i] or self.cell[i]:
            return False
        where, remark, _ = _fields(row)
        labels = table_reference.requested(remark, row.get("_volume_name") or "")
        if not labels:
            return False
        try:
            if (declared := numbers(where)) and declared != set(labels):
                return False
        except address.IncompleteRange:
            return False
        blocks = self.blocks
        if returned:
            # В возвращённой копии проверяем то же окружение, включая следующие подписи.
            if blocks[i].text != row["shall"]:
                return False
            blocks = list(blocks)
            blocks[i] = replace(blocks[i], text=row["was"])
        hint = table_reference.suggest(blocks, labels, remark)
        if hint and any(int(number) != hint.get("sheet") for number in table_reference._SHEET.findall(where)):
            return False
        return bool(
            hint and hint["index"] == i and hint["text"] == row["was"] and hint["after"] == row["shall"]
        )

    def problem(self, row, indices, *, partial=False, returned=False):
        where, remark, token = _fields(row)
        from .docx_writer import _loc_volumes

        named = _loc_volumes(where)
        if token and named and token not in named:
            return f"Проверьте адрес «{where}». Выбран другой том {token}."
        issue = address.conflict(self, [(i, 1) for i in indices], where, remark, token, partial=partial)
        if not issue:
            issue = self.tables.check(indices, where, remark, token, partial=partial)
            if issue and self._reference(row, indices, returned):
                return ""
        if issue:
            return f"Сверьте адрес «{where or 'из замечания'}» — {issue}. Уточните место правки."
        return ""


def verify(maps, checks):
    """Каждое место должно принадлежать указанному адресу. Проверяем и охват всего перечня."""
    groups = defaultdict(list)
    for position, (row, index, result) in enumerate(checks):
        if result["match"] and needed(row):
            groups[row.get("_address_group", ("one", position))].append((row, index, result))
    for group in groups.values():
        indices = [entry[1] for entry in group]
        for n, places in enumerate(maps):
            if issue := places.problem(group[0][0], indices, returned=n == 1):
                for _, _, result in group:
                    result.update(match=False, reason=issue)
                break
