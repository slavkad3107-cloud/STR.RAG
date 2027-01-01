"""Ведомость НЕДОСТАЮЩИХ данных и документов (v0.36).

Жалоба пользователя на итоговое заключение: «в большинстве ответов отсутствуют
исходные данные» — слишком общо, «надо точнее: чего не хватает, в каких
разделах и что необходимо дать».

Здесь собирается КОНКРЕТНЫЙ реестр: по каждому замечанию — чего не хватает,
к какому тому/разделу это относится, что нужно получить и от кого. Сводка
группируется по типу (изыскания, протоколы, договоры, справки, расчёты) и
выгружается в xlsx/docx для рассылки исполнителям.
"""
from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..paths import project_paths
from ..answer_fields import request_view
from ..pipeline import table_location

# тип нехватки → как это назвать в ведомости (порядок = приоритет определения)
KINDS: list[tuple[str, str, str]] = [
    ("изыскания", r"изыскан|иэи|игми|игди|игэи|инженерно-эколог|инженерно-геолог",
     "Результаты изысканий"),
    ("протоколы", r"протокол|лаборатор|замер|испытан|исследован проб|анализ проб",
     "Протоколы измерений/испытаний"),
    ("договоры", r"договор|соглашен|контракт|полигон|лиценз|специализированн организац",
     "Договоры и лицензии"),
    ("справки", r"справк|письм|запрос|ответ .*орган|цгмс|росгидромет|роспотребнадзор|"
                r"минсельхоз|лесничеств|кадастр|выписк|согласован",
     "Справки и согласования уполномоченных органов"),
    ("расчёты", r"расчёт|расчет|перерасч|рассеиван|упрза|акустическ|шум|"
                r"обоснован объём|таблиц выброс",
     "Расчёты и обоснования"),
    ("иное", r".", "Иные данные"),
]


def _kind(text: str) -> tuple[str, str]:
    t = (text or "").lower()
    for key, pat, human in KINDS:
        if re.search(pat, t):
            return key, human
    return "иное", "Иные данные"


def _requisite_needs(a: dict) -> list[str]:
    """Строки ведомости о реквизитах «стало», подтверждённых или вписанных экспертом, которых нет в загруженных документах."""
    if not (a.get("confirmed_requisites") or a.get("ai_shall")):
        return []
    try:
        from .docx_writer import b_label_split, requisite_checks
        out = []
        for c in requisite_checks(a):
            how = {"confirmed": "подтверждён экспертом", "expert": "вписан экспертом"}.get(c.get("state"))
            if not how:
                continue
            bl = b_label_split(str(c.get("ent") or ""))
            rec = bl[0] if bl else str(c.get("ent") or "")
            # круг 4 (R3-05): у записи с меткой («номер есть в источниках, но у другого органа») слова «в загруженных
            # документах его нет» противоречили самой метке
            out.append(f"Документ с реквизитом «{rec}»: реквизит {how}, "
                       + (f"с загруженными документами он не сходится ({bl[1]})" if bl else "в загруженных документах его нет")
                       + " — приложить документ или загрузить его в базу проекта")
        return out
    except Exception as e:  # noqa: BLE001 — строка ведомости вторична, сама ведомость важнее
        print(f"[ведомость] №{a.get('number')}: реквизиты, подтверждённые экспертом, не перечислены: {type(e).__name__}: {e}",
              flush=True)
        return []


def distinct_needs(lines):
    """Объединяем только буквальные повторы в пределах одной карточки."""
    seen = set()
    for line in lines:
        key = " ".join(line.split()).casefold().rstrip(".")
        if key and (key not in seen or "____" in line):
            seen.add(key)
            yield line


def work_for_answer(a: dict) -> dict[str, Any]:
    """То же действие в дозагрузке и в ведомости. Наличие задания не доказывает результат."""
    from ..pipeline.block1_answers import CALC_TASK_TEMPLATE
    from ..pipeline.calc_tasks import for_work
    from .answer_pending import missing_text, pending_reason, requested_text
    from .answers_table import calc_real, mark_text

    # Для старых полей «Нет.» важно проверить и сам итоговый текст.
    a = request_view(a)
    raw = str(a.get("missing_data") or "").strip() if missing_text(a) else ""
    requests = [mark_text(text, a) for text in distinct_needs((raw, requested_text(a)))]
    request = "\n".join(requests)
    if a.get("status") == "rejected":
        return dict(requests=requests, request=request, action="", calc_task="", check_calculation="", note="")
    calc = str(a.get("calc_task") or "").strip() if calc_real(a) else ""
    template = calc.startswith(CALC_TASK_TEMPLATE) and "calc_task" not in (a.get("expert_fields") or ())
    if template:
        calc = ""
    action = pending_reason(a)
    if request:
        # Не копировать в задание необработанное поле с неподтверждённым номером.
        action = "Проверить запрос по исходным данным и дополнить ответ. " + request
    elif action:
        action = mark_text(action, a)
    note = ""
    if template:
        note = "Уточнить необходимость расчёта. В карточке только шаблон по тексту замечания."
    elif calc:
        if re.search(r"\b(?:не требу|не нуж|нет\b|без расч[её]т|приложить|предоставить)", calc, re.I):
            note = "Уточнить объём задания. Проверьте, нужен ли новый расчёт или документ с результатом."
        elif not action:
            note = "Сверить результат с заданием и актуальной редакцией исходных данных."
    if note:
        action = (action.rstrip(" .") + ". " if action else "") + note
    return dict(requests=requests, request=request, action=action, calc_task=mark_text(for_work(a), a) if calc else "", note=note,
                check_calculation="template" if template else ("task" if calc else ""))


def collect_gaps(project: str, *, answers: list[dict] | None = None, prepared=False) -> dict[str, Any]:
    """Собрать реестр пробелов из ответов Блока 1."""
    from ..pipeline.block1_answers import load_answers
    from .answers_table import _issue, mark_text, review_flags, ru_sections
    from .answers_table import oos_volume_label as _vol_label     # v0.62 (A-07)
    rows: list[dict] = []
    tasks: list[dict] = []
    if answers is None:
        answers = (load_answers(project) or {}).get("answers", [])
    for raw in answers:
        a = request_view(raw)
        need: list[str] = []
        # выдуманные организации/реквизиты в названиях документов — «____ (уточнить)» (приёмка Т7, Б5);
        # Т8, C4: и в «не хватает данных» — там печатались как есть («данные из Протокола № 0456/23-01» при
        # выдуманном протоколе): те же списки ответа, короткие формы «№ … от …» → «№ …», числа без источника
        work = work_for_answer(a)
        need.extend(work["requests"])
        issue = _issue(a)
        if issue and (issue.attachments or issue.sources):
            need.extend(item.line for item in (*issue.attachments, *issue.sources) if not item.verified)
        else:
            for label in distinct_needs(str(x).strip() for x in (a.get("attachments") or [])):
                x = mark_text(label, a)
                if x:
                    need.append(x)
        # v0.63, круг 3 (решение по R63-05): реквизит «стало», которого нет в загруженных документах, но который эксперт
        # вписал сам или подтвердил («реквизит верен»), — тоже пробел: документ с ним надо приложить. Предупреждение о
        # таком реквизите есть во всех сдаточных — и здесь отдельной строкой
        need += _requisite_needs(a)
        # ответ без опоры на источники — это тоже пробел: подтверждать нечем
        from ..answer_fields import unanswered
        if not need and not unanswered(a) and (a.get("low_support") or a.get("sources_unverified")):
            need.append("Нет подтверждающих фрагментов в проектной документации — "
                        "требуется первичный документ/расчёт")
        if not need and not work["action"]:
            continue
        note = table_location.report_note(a) if prepared else table_location.reason(project, a)
        loc = mark_text(ru_sections(a.get("edit_location", "") or ""), a, numbers=False)
        info = {
            "number": str(a.get("number", "")),
            "volume": _vol_label(a),
            "location": table_location.describe(loc, note)
            + (" [⚠ адрес правки не сходится с томом]" if a.get("location_struct") and not note else ""),
            "category": a.get("category", "") or "",
            "remark": (a.get("remark") or "")[:400],
            "status": a.get("status", "proposed"),
            "flags": review_flags(a),
        }
        for item in distinct_needs(need):
            key, human = _kind(item)
            rows.append(dict(info, kind=key, kind_human=human, need=item))
        if work["action"]:
            tasks.append(dict(info, **work))
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_kind[r["kind_human"]].append(r)
    remarks_with_gaps = sorted({r["number"] for r in rows}, key=lambda s: (len(s), s))
    return {"project": project, "rows": rows, "by_kind": dict(by_kind), "tasks": tasks,
            "remarks_with_gaps": remarks_with_gaps,
            "total_remarks": len(answers)}


def summary_text(project: str, gaps: dict | None = None) -> str:
    """Короткая КОНКРЕТНАЯ сводка для итогового заключения (Блок 3)."""
    g = gaps or collect_gaps(project)
    if not g.get("total_remarks") and not g["rows"] and not g.get("tasks"):
        return "В ведомости нет ответов для проверки."
    parts = ([f"Пробелы выявлены по {len(g['remarks_with_gaps'])} замечаниям "
              f"из {g['total_remarks']}. Требуется предоставить:"]
             if g["rows"] else ["В ответах нет отдельных заявок на исходные данные."])
    for human, items in sorted(g["by_kind"].items(), key=lambda kv: -len(kv[1])):
        nums = ", ".join(sorted({i["number"] for i in items},
                                key=lambda s: (len(s), s))[:14])
        vols = sorted({i["volume"] for i in items if i["volume"]})[:3]
        example = items[0]["need"][:160]
        parts.append(f"• {human} — замечания № {nums}"
                     + (f"; тома: {', '.join(vols)}" if vols else "")
                     + f". Например: {example}")
    tasks = g.get("tasks") or []
    if tasks:
        parts.append(f"Проверить ответы по {len(tasks)} замечаниям. Действия указаны на листе «Что проверить».")
        calc = [r for r in tasks if r["calc_task"]]
        if calc:
            parts.append("Задания расчётчику требуют сверки результата по замечаниям № "
                         + ", ".join(r["number"] for r in calc) + ".")
        sample = (calc or tasks)[0]
        parts.append(f"№ {sample['number']} · {sample['volume']} — "
                     + (sample["calc_task"] or sample["action"])[:240])
    return "\n".join(parts)


def build_gaps_xlsx(project: str, *, out_path: str | Path | None = None,
                    answers: list[dict] | None = None, prepared=False) -> Path:
    """Ведомость недостающих данных в xlsx (по одной строке на пробел)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from .answers_table import _issue, save_xlsx, xl_text
    g = collect_gaps(project) if answers is None else collect_gaps(project, answers=answers, prepared=prepared)
    wb = Workbook()
    ws = wb.active
    ws.title = "Недостающие данные"
    headers = ["№ замечания", "Тип нехватки", "Что необходимо предоставить",
               "Том ООС", "Место правки (стр. — страница PDF-файла, не лист в штампе)", "Категория замечания", "Статус ответа",
               "Текст замечания (начало)"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1F4E79")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = head_fill
        c.alignment = Alignment(vertical="center", wrap_text=True)
    ST_RU = {"proposed": "не проверен", "accepted": "принят",
             "edited": "правка", "rejected": "отклонён"}
    for r in sorted(g["rows"], key=lambda x: (x["kind_human"], len(x["number"]), x["number"])):
        ws.append([xl_text(x) for x in (r["number"], r["kind_human"], r["need"], r["volume"],   # v0.62, C-07
                   r["location"], r["category"],
                   " · ".join([ST_RU.get(r["status"], r["status"])] + list(r.get("flags") or [])), r["remark"])])
    for col, width in zip("ABCDEFGH", (12, 26, 60, 26, 26, 20, 22, 60)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("Сводка")
    ws2.append(["Тип нехватки", "Замечаний", "Позиций"])
    for c in ws2[1]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = head_fill
    for human, items in sorted(g["by_kind"].items(), key=lambda kv: -len(kv[1])):
        ws2.append([human, len({i["number"] for i in items}), len(items)])
    ws2.column_dimensions["A"].width = 42
    ws2.column_dimensions["B"].width = 12
    ws2.column_dimensions["C"].width = 12

    # Подтверждённые файлы в число недостающих не входят. Здесь видна
    # связь с требованием даже у разъяснений без отдельной правки тома.
    details = []
    for a in answers or []:
        issue = _issue(a)
        if issue is None:
            continue
        for kind, items in (("Приложение", issue.attachments),
                            ("Первоисточник (в комплект не входит)", issue.sources)):
            for item in items:
                details.append((str(a["number"]), kind, item.title, item.status))
    if details:
        refs = wb.create_sheet("Приложения и источники")
        refs.append(["№ замечания", "Вид документа", "Требование или ссылка", "Результат проверки и файл в комплекте"])
        for c in refs[1]:
            c.font = Font(bold=True, color="FFFFFF", size=10)
            c.fill = head_fill
        for record in details:
            refs.append([xl_text(value) for value in record])
        for col, width in zip("ABCD", (14, 30, 65, 60)):
            refs.column_dimensions[col].width = width
        for row in refs.iter_rows():
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=True)
        refs.freeze_panes = "A2"
        refs.auto_filter.ref = refs.dimensions

    # Отдельная очередь специалиста. Ни расчёты, ни обещания в ответах
    # не увеличивают число недостающих документов на листе «Сводка».
    if g["tasks"]:
        from textwrap import wrap
        from .calc_sheet import TITLE, add_details
        todo = wb.create_sheet("Что проверить")
        todo.append(["№ замечания", "Том ООС", "Место правки по карточке", "Действие",
                     "Задание расчётчику для сверки", "Статус ответа и предупреждения",
                     "Текст замечания (начало)"])
        widths = (16, 23, 34, 49, 79, 44, 54)
        for col, width in zip("ABCDEFG", widths):
            todo.column_dimensions[col].width = width
        for c in todo[1]:
            c.font = Font(bold=True, color="FFFFFF", size=10)
            c.fill = head_fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
        todo.row_dimensions[1].height = 34
        for item in g["tasks"]:
            status = ST_RU.get(item["status"], item["status"])
            if status == "draft":
                status = "черновик"
            flags = " · ".join([status] + list(item["flags"]))
            record = [xl_text(x, full=f"на листе «{TITLE}»" if col == 5 else "в карточке замечания")
                      for col, x in enumerate((
                item["number"], item["volume"], item["location"], item["action"],
                item["calc_task"], flags, item["remark"]), 1)]
            todo.append(record)
            n = todo.max_row
            lines = 1
            for c, width in zip(todo[n], widths):
                c.alignment = Alignment(vertical="top", wrap_text=True)
                c.font = Font(size=10, color="16394A")
                if c.column == 5 and c.value:
                    c.fill = PatternFill("solid", fgColor="FFF1CF")
                elif n % 2 == 0:
                    c.fill = PatternFill("solid", fgColor="F1F6FA")
                lines = max(lines, sum(max(1, len(wrap(line, width=int(width*.83))))
                                       for line in (c.value or "").splitlines()))
            todo.row_dimensions[n].height = min(405, 14*lines + 6)
        todo.freeze_panes = "B2"
        todo.auto_filter.ref = todo.dimensions
        todo.sheet_view.showGridLines = False
        add_details(todo, 5, ((i, t["calc_task"]) for i, t in enumerate(g["tasks"], 2)))

    out = Path(out_path) if out_path else (
        project_paths(project)["out"] / "ВЕДОМОСТЬ_недостающих_данных.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    return save_xlsx(wb, out)                  # строки — в sharedStrings (Excel 2003, Т9-А)
