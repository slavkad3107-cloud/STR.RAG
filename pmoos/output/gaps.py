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


def collect_gaps(project: str, *, answers: list[dict] | None = None) -> dict[str, Any]:
    """Собрать реестр пробелов из ответов Блока 1."""
    from ..pipeline.block1_answers import load_answers
    from .answers_table import _issue, mark_text, review_flags, ru_sections
    from .answers_table import oos_volume_label as _vol_label     # v0.62 (A-07)
    rows: list[dict] = []
    if answers is None:
        answers = (load_answers(project) or {}).get("answers", [])
    for a in answers:
        need: list[str] = []
        # выдуманные организации/реквизиты в названиях документов — «____ (уточнить)» (приёмка Т7, Б5);
        # Т8, C4: и в «не хватает данных» — там печатались как есть («данные из Протокола № 0456/23-01» при
        # выдуманном протоколе): те же списки ответа, короткие формы «№ … от …» → «№ …», числа без источника
        md = (a.get("missing_data") or "").strip()
        if md:
            need.append(mark_text(md, a))
        issue = _issue(a)
        if issue and (issue.attachments or issue.sources):
            need.extend(item.line for item in (*issue.attachments, *issue.sources) if not item.verified)
        else:
            for x in (a.get("attachments") or []):
                x = mark_text(str(x).strip(), a)
                if x:
                    need.append(x)
        # v0.63, круг 3 (решение по R63-05): реквизит «стало», которого нет в загруженных документах, но который эксперт
        # вписал сам или подтвердил («реквизит верен»), — тоже пробел: документ с ним надо приложить. Предупреждение о
        # таком реквизите есть во всех сдаточных — и здесь отдельной строкой
        need += _requisite_needs(a)
        # ответ без опоры на источники — это тоже пробел: подтверждать нечем
        if not need and (a.get("low_support") or a.get("sources_unverified")):
            need.append("Нет подтверждающих фрагментов в проектной документации — "
                        "требуется первичный документ/расчёт")
        for item in need:
            key, human = _kind(item)
            rows.append({
                "number": str(a.get("number", "")),
                "kind": key,
                "kind_human": human,
                "need": item,
                "volume": _vol_label(a),                     # v0.62 (A-07): у замечания к нескольким томам — все
                # «раздел OOS» → «раздел ООС» (Т8, приёмка)
                "location": mark_text(ru_sections(a.get("edit_location", "") or ""), a, numbers=False)
                + (" [⚠ адрес правки не сходится с томом]" if a.get("location_struct") else ""),   # v0.62 (A-04)
                "category": a.get("category", "") or "",
                "remark": (a.get("remark") or "")[:400],
                "status": a.get("status", "proposed"),
                "flags": review_flags(a),          # пометки проверки ответа — как в таблице ответов (Т8)
            })
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_kind[r["kind_human"]].append(r)
    remarks_with_gaps = sorted({r["number"] for r in rows}, key=lambda s: (len(s), s))
    return {"project": project, "rows": rows, "by_kind": dict(by_kind),
            "remarks_with_gaps": remarks_with_gaps,
            "total_remarks": len(answers)}


def summary_text(project: str, gaps: dict | None = None) -> str:
    """Короткая КОНКРЕТНАЯ сводка для итогового заключения (Блок 3)."""
    g = gaps or collect_gaps(project)
    if not g["rows"]:
        return "Недостающих исходных данных не выявлено."
    parts = [f"Пробелы выявлены по {len(g['remarks_with_gaps'])} замечаниям "
             f"из {g['total_remarks']}. Требуется предоставить:"]
    for human, items in sorted(g["by_kind"].items(), key=lambda kv: -len(kv[1])):
        nums = ", ".join(sorted({i["number"] for i in items},
                                key=lambda s: (len(s), s))[:14])
        vols = sorted({i["volume"] for i in items if i["volume"]})[:3]
        example = items[0]["need"][:160]
        parts.append(f"• {human} — замечания № {nums}"
                     + (f"; тома: {', '.join(vols)}" if vols else "")
                     + f". Например: {example}")
    return "\n".join(parts)


def build_gaps_xlsx(project: str, *, out_path: str | Path | None = None,
                    answers: list[dict] | None = None) -> Path:
    """Ведомость недостающих данных в xlsx (по одной строке на пробел)."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from .answers_table import _issue, save_xlsx, xl_text
    g = collect_gaps(project) if answers is None else collect_gaps(project, answers=answers)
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

    out = Path(out_path) if out_path else (
        project_paths(project)["out"] / "ВЕДОМОСТЬ_недостающих_данных.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    return save_xlsx(wb, out)                  # строки — в sharedStrings (Excel 2003, Т9-А)
