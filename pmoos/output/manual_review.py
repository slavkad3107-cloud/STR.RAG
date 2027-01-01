"""Рабочие отметки специалиста по строкам выпущенного перечня.

Отметки не меняют ответы, тома и результат проверки фактической записи.
Журнал хранится отдельно от перезаписываемой папки out.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
import hashlib
import json
from pathlib import Path

from ..core.filelock import file_lock
from ..paths import check_directory, data_root, project_paths, project_slug


LABELS = {"todo": "К разбору", "working": "В работе", "blocked": "Нужны данные",
          "reviewed": "Проверено специалистом"}
STALE = "Комплект изменился. Откройте «Выгрузку» заново и проверьте нужный том."
BROKEN = "Журнал разбора не прочитан. Файл сохранён без изменений. Проверьте manual_review.json."


def _digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def release_key(project, report):
    # В прежних выпусках время определялось лишь до секунды.
    return _digest([project, report])


def _path(project):
    if not (data_root() / "projects" / project_slug(project)).is_dir():
        raise ValueError(STALE)
    return project_paths(project)["root"] / "manual_review.json"


def _lock(project):
    locks = data_root() / "locks"
    check_directory(locks)
    key = _digest(project_slug(project).casefold())
    return file_lock(locks / f"manual_{key}.lock", what="журнал разбора")


def _validate_note(state, note):
    if not isinstance(state, str) or state not in LABELS or not isinstance(note, str):
        raise ValueError("Укажите состояние и комментарий.")
    if len(note) > 4000 or any(ord(c) < 32 and c not in "\t\r\n" for c in note):
        raise ValueError("Уберите служебные символы или сократите комментарий до 4 000 знаков.")
    if not note.strip() and state in ("blocked", "reviewed"):
        raise ValueError("Запишите, чего не хватает или что именно вы проверили.")


def _read(path):
    if not path.exists():
        return []
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError
        for i, e in enumerate(items, 1):
            if (not isinstance(e, dict) or type(e.get("revision")) is not int
                    or e["revision"] != i
                    or type(e.get("vi")) is not int or type(e.get("ri")) is not int
                    or min(e["vi"], e["ri"]) < 0
                    or not all(isinstance(e.get(k), str) for k in (
                        "key", "slot", "number", "volume", "at", "note", "release"))):
                raise ValueError
            _validate_note(e.get("state"), e["note"])
            if e["key"] != _digest([e["release"], e["vi"], e["ri"]]):
                raise ValueError
        return items
    except (ValueError, TypeError, OSError) as exc:
        raise ValueError(BROKEN) from exc


def _rows(report):
    for vi, vol in enumerate(report.get("volumes") or []):
        for ri, row in enumerate(vol.get("rows") or []):
            yield vi, ri, vol, row


def _slot(vol, row):
    return _digest([vol.get("volume"), str(row.get("number")), row.get("remark")])


def _manual(row):
    return row.get("mode") not in ("replace", "insert") or row.get("verified") is not True


def _view(project, events, *, meta=None):
    from .docx_writer import _file_key, _REPORT_NAME, last_report, volume_statuses_meta
    if meta is None:
        meta = volume_statuses_meta(project)
    if meta.get("broken"):
        return {"broken": True, "error": meta.get("note", "")}
    report = meta.get("report") or {}
    if not report.get("volumes"):
        return report
    # При устаревании представление снимает старое подтверждение. Ключ журнала
    # по-прежнему относится к исходному перечню, чтобы комментарии остались видны.
    release = release_key(project, last_report(project) if meta.get("stale") else report)
    latest = {e["key"]: e for e in events}
    previous = {e["slot"]: e for e in events if e["release"] != release and e["note"]
                and e.get("unique") is True}
    slots = Counter(_slot(v, r) for _, _, v, r in _rows(report))
    out = dict(report, project=project, review_release=release, stale=bool(meta.get("stale")),
               stale_note=meta.get("note", ""), changed=meta.get("changed") or [])
    # Не добавляем рабочие отметки в экземпляр исходного перечня.
    out["volumes"] = [dict(v, rows=[dict(r) for r in v.get("rows") or []])
                      for v in report["volumes"]]
    root = project_paths(project)["out"]
    # При восстановлении из ZIP в JSON остаются пути исходного объекта.
    # Показываем только файлы текущего объекта с проверенным содержимым.
    outputs = report.get("output_keys") or {}
    def local_path(name, expected, checked=False):
        f = root / name
        try:
            if (name and expected and f.is_file() and not f.is_symlink() and f.resolve().parent == root.resolve()
                    and (checked or _file_key(f) == expected)):
                return str(f)
        except OSError:
            pass
        return ""
    if report.get("report_docx"):
        out["report_docx"] = local_path(f"{_REPORT_NAME}.docx", report.get("report_docx_key"))
        if not out["report_docx"]:
            out["report_warning"] = "Перечень Word изменён, недоступен или его редакция не подтверждена."
    for vol in out["volumes"]:
        for field in ("output", "aux"):
            vol.pop(field + "_path", None)
            name = Path(vol.get(field) or "").name
            if name.lower().endswith(".docx"):
                vol[field + "_path"] = local_path(name, outputs.get(name), not out["stale"])
        if vol.get("pdf"):
            pdf = vol["pdf"] = dict(vol["pdf"])
            name = Path(pdf.get("output") or "").name
            if name:
                pdf["output"] = local_path(name, outputs.get(name), not out["stale"]) if name.lower().endswith(".pdf") else ""
                if not pdf["output"]:
                    pdf["error"] = "PDF изменён, недоступен или его редакция не подтверждена."
    for vi, ri, vol, row in _rows(out):
        key = _digest([release, vi, ri])
        entry = latest.get(key, {})
        slot = _slot(vol, row)
        if entry and (entry["slot"] != slot or entry["number"] != str(row.get("number"))
                      or entry["volume"] != vol.get("volume") or entry["release"] != release):
            raise ValueError(BROKEN)
        row["requires_review"] = _manual(row)
        if row["requires_review"] and row.get("mode") in ("insert", "replace"):
            if not str(row.get("status", "")).startswith("✗"):
                row["status"] = "⚠ внесение текущей редакции не подтверждено"
        row["review"] = {k: entry.get(k, default) for k, default in (
            ("state", "todo"), ("note", ""), ("revision", 0), ("at", ""))}
        old = previous.get(slot)
        if old and slots[slot] == 1:
            row["previous_review"] = {"note": old["note"], "at": old["at"]}
    from .returned_docx import annotate, report_origin
    for vol in out["volumes"]:
        from_pdf, warning = report_origin(project, report, vol)
        if from_pdf:
            vol["from_pdf"] = True
        if warning:
            vol["origin_warning"] = warning
            vol.pop("from_pdf", None)
            for row in vol["rows"]:
                if row.get("verified"):
                    row.update(verified=False, requires_review=True, status=warning)
    annotate(project, out)
    return out


def report_view(project, *, meta=None):
    path = _path(project)
    try:
        return _view(project, _read(path), meta=meta)
    except (OSError, ValueError):
        return dict(_view(project, [], meta=meta), review_error=BROKEN)


def _checked(project, body, events):
    rep = _view(project, events)
    if (rep.get("stale") or rep.get("broken") or rep.get("report_error") or not rep.get("review_release")
            or rep["review_release"] != body.get("release")):
        raise ValueError(STALE)
    return rep


def save_review(project, body):
    """Запись с контролем версии конкретной строки, в том числе из второй вкладки."""
    from .docx_writer import _atomic_save
    state, note = body.get("state"), body.get("note")
    _validate_note(state, note)
    note = note.strip()
    path = _path(project)
    with _lock(project):
        events = _read(path)
        rep = _checked(project, body, events)
        vi, ri = body.get("volume_index"), body.get("row_index")
        if type(vi) is not int or type(ri) is not int or min(vi, ri) < 0:
            raise ValueError(STALE)
        try:
            vol = rep["volumes"][vi]
            row = vol["rows"][ri]
        except IndexError as exc:
            raise ValueError(STALE) from exc
        if (str(row.get("number")) != str(body.get("number")) or vol.get("volume") != body.get("volume")
                or not row["requires_review"] or vol.get("error")):
            raise ValueError(STALE)
        current = row["review"]
        if type(body.get("revision")) is not int or current["revision"] != body["revision"]:
            raise ValueError("Эту строку уже изменили. Скопируйте свой комментарий и обновите список.")
        if current["note"] == note and current["state"] == state:
            return current
        result = dict(state=state, note=note, revision=len(events)+1,
                      at=datetime.now().astimezone().isoformat(timespec="seconds"))
        slot = _slot(vol, row)
        events.append(dict(result, release=rep["review_release"], slot=slot, vi=vi, ri=ri,
                           unique=sum(_slot(v, r) == slot for _, _, v, r in _rows(rep)) == 1,
                           key=_digest([rep["review_release"], vi, ri]),
                           number=str(row["number"]), volume=vol["volume"]))
        _atomic_save(path, lambda p: Path(p).write_text(
            json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8"))
        return result


def export_review(project, body):
    """Самостоятельный рабочий список для передачи коллеге, отдельно от сдаточных."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from .docx_writer import _atomic_save

    path = _path(project)
    with _lock(project):
        rep = _checked(project, body, _read(path))
        book = Workbook()
        sheet = book.active
        sheet.title = "Ручной разбор"
        sheet.merge_cells("A1:W1")
        sheet["A1"] = f"Рабочий список от {rep.get('at', '')}. Отметки специалиста не подтверждают изменение файла."
        sheet["A1"].font = Font(bold=True, color="173F55")
        sheet.row_dimensions[1].height = 25
        sheet.append(["№", "Том", "Состояние", "Комментарий специалиста", "Результат записи",
                      "Место", "Было", "Предложено", "Причина", "Лист PDF", "Пометка в PDF", "Обновлено",
                      "Возвращённый Word", "Сверка текста", "Расположение в Word", "Исходный абзац",
                      "Задание специалиста", "Фактический абзац", "Решение по абзацу", "Комментарий к решению",
                      "Дата решения", "Версия файла (SHA-256)", "Статус файла"])
        widths = (8, 36, 22, 46, 26, 34, 52, 52, 48, 12, 24, 26, 35, 44, 32, 52, 52, 52, 24, 46, 26, 35, 42)
        for col, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(col)].width = width
            cell = sheet.cell(2, col)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="185771")
        for _, _, vol, row in _rows(rep):
            if not row["requires_review"]:
                continue
            rev = row["review"]
            pins = [v for v in (vol.get("pdf") or {}).get("rows", [])
                    if str(v.get("number")) == str(row["number"])]
            unique = sum(str(r.get("number")) == str(row["number"]) for r in vol["rows"]) == 1
            pin = pins[0] if unique and len(pins) == 1 and vol.get("from_pdf", True) else {}
            ret = vol.get("returned") or {}
            cmp = row.get("comparison") or {}
            from .word_targets import items, text as target_text
            places = items(row.get("target"))
            target = {key: target_text(places, key) for key in ("place", "before", "after")}
            decision = ("Принято" if cmp.get("accepted") else
                        "Отозвано" if cmp.get("decision_revision") else "Нет решения")
            if vol.get("from_pdf"):
                decision += " · только в рабочей копии Word из PDF. Исходный PDF не исправлен."
            values = [row["number"], vol["volume"], LABELS[rev["state"]], rev["note"],
                      row.get("status"), row.get("location") or row.get("where"),
                      row.get("was") or row.get("found"), row.get("shall"), row.get("note"),
                      ", ".join(map(str, pin.get("pages") or [])) or pin.get("page"),
                      pin.get("note") if pin.get("no_icon_pages") else pin.get("status"), rev["at"], ret.get("name"),
                      cmp.get("reason"), cmp.get("place") or target.get("place"),
                      target.get("before") or cmp.get("before"), target.get("after"), cmp.get("after"),
                      decision, cmp.get("comment"), cmp.get("decided_at"), ret.get("sha256"), ret.get("warning")]
            pos = sheet.max_row + 1
            sheet.row_dimensions[pos].height = 87
            for col, value in enumerate(values, 1):
                cell = sheet.cell(pos, col)
                text = str(value if value is not None else "")
                cell.value = text if len(text) <= 32767 else text[:32700] + "… Полный текст в карточке."
                cell.data_type = "s"
                cell.alignment = Alignment(wrap_text=True, vertical="top")
                if pos % 2:
                    cell.fill = PatternFill("solid", fgColor="EFF6F9")
        sheet.freeze_panes = "C3"
        sheet.auto_filter.ref = f"A2:W{sheet.max_row}"
        if sheet.max_row == 2:
            raise ValueError("Нет строк для ручного разбора.")
        dest = project_paths(project)["out"] / "РАБОЧИЙ_СПИСОК_ПРАВОК.xlsx"
        if dest.exists():
            dest = dest.with_stem(dest.stem + datetime.now().strftime("_%Y%m%d_%H%M%S_%f"))
        from .answers_table import xl_strings_not_formulas
        from .print_layout import prepare_book
        prepare_book(book)
        xl_strings_not_formulas(book)
        _atomic_save(dest, book.save)
        return {"path": str(dest), "count": sheet.max_row-2}
