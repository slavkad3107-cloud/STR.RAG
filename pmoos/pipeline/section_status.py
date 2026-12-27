"""Степень заполнения черновика и проверка его принадлежности текущему объекту."""
from __future__ import annotations

import hashlib
import io
import re
import stat
from functools import lru_cache
from pathlib import Path, PureWindowsPath

from ..ingest.sections import TARGET_SECTIONS, target_name
from ..paths import check_directory, is_link_like, project_paths, valid_component


def _cell_notes(table, number):
    """Адресуем показанные в Word ячейки, включая повторяющиеся названия строк в разных ПК."""
    from docx.oxml.ns import qn
    from .section_gen import _clip, _vn_marks
    seen = set()
    header = {}
    for i, row in enumerate(table.rows, 1):
        cells = row.cells
        values = [" ".join(c.text.split()) for c in cells]
        if i == 1 or row._tr.find("./" + qn("w:trPr") + "/" + qn("w:tblHeader")) is not None:
            for col, value in enumerate(values, 1):
                if value and "◈" not in value:
                    header.setdefault(col, []).append(value)
        for j, (cell, text) in enumerate(zip(cells, values), 1):
            if cell._tc in seen:
                continue
            seen.add(cell._tc)
            gap = _vn_marks(text)
            review = re.search(r'(?<![«"])◈(?!\s*ВНЕСТИ)|\((?:только ПК|показатель ПК|в томе \d)', text)
            if not (gap or review):
                continue
            label = f"Таблица {number} в подразделе, строка {i}, графа {j}"
            if header.get(j):
                label += " «" + _clip(" / ".join(header[j]), 120) + "»"
            row_label = next((v for v in values if v and "◈" not in v and not v.isdecimal()), "")
            if row_label:
                label += " · " + _clip(row_label, 100)
            if gap:
                yield "gap", label + " — " + text
            if review:
                yield "check", label + " — " + text


def report(results, total, tail):
    """Сбой и отсутствие текста без сбоя считаются раздельно. Повтор с текстом входит в formed."""
    from .section_gen import _checks_of, _gaps_of, _demd
    rows = []
    failed = empty = retry = 0

    def add(kind, label, details):
        rows.append({"kind": kind, "label": label, "details": str(details).strip()})

    for unit in results:
        r = dict(unit, text=_demd(unit.get("text") or ""))
        title = f"{r['n']}. {r['chapter']}"
        if r.get("failed"):
            failed += 1
            add("failure", title, r["text"])
        elif r.get("placeholder"):
            empty += 1
            kind = "search" if "не найдено фрагментов" in r["text"] else "insufficient"
            add(kind, title, r["text"])
        else:
            if r.get("redo"):
                retry += 1
                add("retry", title, "Текст получен лишь по части запросов. Повторите генерацию.")
            tables = r.get("_tables", [])
            if tables:
                r["text"] = "\n".join(line for line in r["text"].splitlines() if line.count("|") < 2)
            gaps = _gaps_of(r, keep_positions=True)
            checks = _checks_of(r)
            for i, table in enumerate(tables, 1):
                for kind, note in _cell_notes(table, i):
                    (gaps if kind == "gap" else checks).append(note)
            if gaps:
                add("gap", title, "\n".join(gaps))
            if checks:
                add("check", title, "\n".join(checks))
    group = ""
    for line in tail:
        if line.startswith("Показатели проекта") or line.startswith("Ведомость"):
            break
        if line.startswith("Приложения") or line == "Список литературы":
            group = line
        elif "ЗАРЕЗЕРВИРОВАНО" in line:
            add("attachment", group, line)
        elif line.startswith("◈ ВНЕСТИ"):
            add("gap", group, line)
        elif line.startswith("◈ ПРОВЕРИТЬ"):
            add("check", group, line)
    return dict(processed=len(results), total=total, formed=len(results)-failed-empty, empty=empty,
                failed=failed, retry=retry, pending=total-len(results), rows=rows)


def _legacy(doc, target, total, done):
    """До появления отчёта. Учитываем только подтверждённые в самом Word заголовки формы."""
    from .section_gen import form_units
    units = form_units(target)
    # Первая форма 07.09 использовала главы каркаса. Сверяем каждое полное
    # название и порядок, не пересчитываем эти главы в современные подразделы.
    early = target == "OOS" and total == 11 and len(units) != total
    if early:
        from ..output.section_draft import CHAPTERS
        units = [dict(n=str(i), title=name) for i, name in enumerate(CHAPTERS[target], 1)]
    if len(units) != total or not 0 <= done <= total:
        raise ValueError("Старая форма отличается от текущей.")
    headings = {f"{u['n']}. {u['title']}": u for u in units}
    chapters = {f"{u['chapter_n']}. {u['chapter']}" for u in units if u.get("chapter")}
    results, tail = [], []
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    from docx.oxml.ns import qn
    for element in doc.element.body:
        if element.tag == qn("w:tbl") and results and not tail:
            results[-1]["_tables"].append(Table(element, doc))
            continue
        if element.tag != qn("w:p"):
            continue
        paragraph = Paragraph(element, doc)
        line = " ".join(paragraph.text.split())
        if line == "Список литературы" or (early and line == "Показатели проекта, использованные при генерации") or tail:
            tail.append(line)
        # В старой форме вложенное «1. Введение» повторялось в нескольких
        # главах. Их собственные заголовки были выделены полужирным.
        elif line in headings and (not early or any(run.bold for run in paragraph.runs)):
            u = headings[line]
            if results and results[-1]["n"] == u["n"] and not results[-1]["_tables"] and all(
                    ln.startswith("◈ ПРОВЕРИТЬ") or ln == "---" for ln in results[-1]["text"].splitlines()):
                continue
            results.append(dict(n=u["n"], chapter=u["title"], text="", _tables=[]))
        elif results and line and not line.startswith("Источники:"):
            r = results[-1]
            if line in chapters:
                continue
            if re.match(r"^(?:◈\s*)?подраздел не сформирован\b", line, re.I):
                r["placeholder"] = True
                r["failed"] = bool(re.search(r"сбой (?:поиска|ИИ)", line, re.I))
            if "часть запросов сорвалась" in line:
                r["redo"] = True
            r["text"] += line + "\n"
    if (not tail or [r["n"] for r in results] != [u["n"] for u in units[:done]]
            or any(not r["text"].strip() and not r["_tables"] for r in results)):
        raise ValueError("Состав подразделов отличается от записи запуска.")
    for r in results:
        if not r.get("placeholder") and not r["_tables"] and all(
                re.match(r"(?:Нужные сведения|Уже найдено в базе|Если сведений действительно нет|"
                         r"Для генерации добавьте|Чего не хватает|По форме раздела нужно|"
                         r"Просмотренные страницы базы|Существующий том раздела|Найденные страницы базы|"
                         r"◈ ПРОВЕРИТЬ|---)", line, re.I) for line in r["text"].splitlines()):
            raise ValueError(f"Вопрос о заполнении подраздела {r['n']} требует ручной сверки.")
    return report(results, total, tail)


def _local(project, target, output):
    # Старые профили хранят абсолютный путь с другого компьютера. Читаем только прямого
    # потомка текущего out, никогда не проверяем существование исходного пути.
    given = PureWindowsPath(output)
    name = given.name
    base = f"ГЕНЕРАЦИЯ_{target}_{project}".replace("/", "_")
    if (target not in TARGET_SECTIONS or not valid_component(name) or ".." in given.parts
            or not re.fullmatch(re.escape(base) + r"(?:_(?:НЕПОЛНЫЙ|ЧЕРНОВИК)_\d+-из-\d+)?(?:_\d+)?\.docx", name)
            or (given.parent.name and (given.parent.name != "out"
                or given.parent.parent.name != project_paths(project)["root"].name))):
        raise ValueError("Имя или папка Word не соответствует объекту и разделу.")
    out = project_paths(project)["out"]
    check_directory(out)
    path = out / name
    info = path.lstat()
    if is_link_like(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Ожидался обычный документ Word в папке объекта.")
    return path, (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@lru_cache(maxsize=12)
def _inspect(path, stamp, project, target, total, done, expected):
    from docx import Document
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if expected and digest != expected:
        raise ValueError("Word изменён после формирования. Сохраните ручные правки и сверьте документ отдельно.")
    doc = Document(io.BytesIO(data))
    allowed = [target_name(target)]
    if not expected:
        allowed.append(TARGET_SECTIONS[target]["short"])
    titles = {f"{name} — проект раздела, сформированный ИИ ({project})" for name in allowed}
    if not doc.paragraphs or doc.paragraphs[0].text.strip() not in titles:
        raise ValueError("Заголовок Word не соответствует объекту или разделу.")
    return digest, None if expected else _legacy(doc, target, total, done)


def public_state(project, state):
    data = {k: state.get(k) for k in ("status", "message", "total", "done", "target")}
    data["output"] = ""
    if data["status"] not in ("done", "paused", "partial"):
        return data
    data["message"] = ""
    if not state.get("output") and data["status"] == "paused":
        data["message"] = "Остановлено. Нет файла этого запуска."
        return data
    try:
        path, stamp = _local(project, data["target"], state.get("output", ""))
        expected = state.get("document_sha256", "")
        digest, old = _inspect(path, stamp, project, data["target"], data["total"], data["done"], expected)
        result = old if old is not None else state["report"]
        if (not isinstance(result.get("rows"), list)
                or not all(isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("kind", "label", "details"))
                           for row in result["rows"])
                or not all(type(result[k]) is int and result[k] >= 0
                           for k in ("processed", "total", "formed", "empty", "failed", "pending", "retry"))
                or result["processed"] != data["done"] or result["total"] != data["total"]
                or result["formed"] + result["empty"] + result["failed"] != data["done"]
                or result["pending"] != data["total"] - data["done"]):
            raise ValueError("Числа в отчёте расходятся с записью запуска.")
        data.update(report=result, legacy=old is not None, output=str(path), document_sha256=digest)
    except FileNotFoundError:
        data["warning"] = "Word не найден в папке выгрузки этого объекта. Проверьте перенос папки out."
    except Exception as exc:
        data["warning"] = "Нельзя подтвердить документ. " + (str(exc) if isinstance(exc, ValueError)
                           else "Проверьте доступность и целостность Word и записи запуска.")
    return data


def check_open(project, target, path, digest):
    from .section_gen import read_state
    state = public_state(project, read_state(project))
    if (not digest or state.get("target") != target or state.get("document_sha256") != digest
            or not state["output"] or Path(state["output"]) != path
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
        raise ValueError("Черновик или запуск изменился. Обновите вкладку «Выгрузка».")
