"""Сводная ТАБЛИЦА ИЗМЕНЕНИЙ по замечаниям (ТЗ 27.07, п. «ОТВЕТЫ»).

«Важно что на что меняется — нужны чёткие видимые изменения в виде таблицы».
Одна строка = одна правка: № замечания, ГДЕ (том/пункт), БЫЛО (текущий текст),
СТАЛО (новый текст), что приложить. Выгружается в xlsx для работы по тому.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..paths import project_paths


def changes_rows(project: str) -> list[dict]:
    """Строки таблицы изменений из ответов Блока 1 (только где есть правка)."""
    from ..pipeline.block1_answers import load_answers
    from .answers_table import (_mark_unconfirmed, _reason, _status_ru, edit_incomplete, fkko_not_number, mark_text,
                                plain_md, review_flags, ru_sections, volume_parts)
    rows: list[dict] = []
    for a in (load_answers(project) or {}).get("answers", []):
        if a.get("status") == "rejected":
            continue                      # отклонённое пользователем — не правка (ревью)
        was, shall = (a.get("edit_was") or "").strip(), (a.get("edit_shall") or "").strip()
        corr = (a.get("correction") or "").strip()
        # v0.58 (Т9–Т11): в тома идут правки по томам — строка на каждую (по тому: где / было / стало), верхнее
        # «стало» — только если оно само идёт в тома (answers_table.volume_parts — правило записи томов); раньше в
        # таблицу шло верхнее «стало», которого в томах нет
        vp = volume_parts(a)
        if any(p["volume"] for p in vp):
            items = [(p["location"], p["was"], p["shall"],
                      "Том " + ", ".join(p["volumes"]) if p["volumes"] else "") for p in vp]
        elif was or shall or corr:
            items = [((a.get("edit_location") or "").strip(), was, shall or corr, "")]
        else:
            continue                      # ответ без правки текста — не в таблицу
        # выдумки — не в сдаточную таблицу (приёмка Т7, Б5): реквизиты и организации без источника →
        # «____ (уточнить)», нормативы — с пометкой; незавершённая правка — помечена.
        # Т8, C5 — так же, как в таблице ответов: пометки независимо от статуса (и у «правки» эксперта),
        # неподтверждённые и расчётные числа, «[ПРАВКА НЕ ЗАВЕРШЕНА]» не только при answer_overclaims
        # Т9, п. 2: «правка не завершена» — ОДНО правило с таблицей ответов, сервером и карточкой (ready_info →
        # block1_answers.ready_state); причина — отдельной колонкой «Что сделать»
        inc = edit_incomplete(a)
        why = _reason(a) if inc else ""
        for loc0, was_i, shall_i, vol_lab in items:
            shall_txt = mark_text(plain_md(shall_i), a) if shall_i else "—"
            if inc and shall_txt != "—":
                shall_txt = "[ПРАВКА НЕ ЗАВЕРШЕНА] " + shall_txt
            loc = ru_sections(loc0)                                  # «раздел OOS» → «раздел ООС» (Т8, приёмка)
            if loc and vol_lab and not re.search(r"(?i)том\w*\s*" + re.escape(vol_lab.split()[-1]), loc):
                loc = f"{vol_lab}: {loc}"                            # том правки виден и при «где» без тома
            rows.append({
                "number": str(a.get("number", "")),
                "location": _mark_unconfirmed(loc, a) if loc else (vol_lab or (a.get("oos_volume") or "").strip()
                                                                   or "—"),
                "was": was_i or "—",              # цитата тома — дословно
                "shall": shall_txt,
                "attachments": "; ".join(mark_text(str(x), a) for x in (a.get("attachments") or [])),
                "status": a.get("status", "proposed"),
                "status_ru": _status_ru(a),
                "flags": review_flags(a),
                # «стало» расчётного ответа — шаблон с полями: что считать, видно только из задания расчётчику;
                # числа в нём — с пометками (Т8, C2: «… в задании расчётчику»)
                "calc_task": mark_text(str(a.get("calc_task") or "").strip(), a),
                # что сделать, чтобы правку можно было внести (выдумки в причине — «____ (уточнить)», как везде)
                "reason": _mark_unconfirmed(fkko_not_number(why), a) if why else "",
            })
    rows.sort(key=lambda r: (len(r["number"]), r["number"]))      # сортировка устойчива: тома — по порядку
    return rows


def build_changes_xlsx(project: str, *, out_path: str | Path | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from .answers_table import save_xlsx
    rows = changes_rows(project)
    wb = Workbook()
    ws = wb.active
    ws.title = "Таблица изменений"
    headers = ["№ замечания", "ГДЕ (том, пункт, таблица)", "БЫЛО (как сейчас)",
               "СТАЛО (новая редакция)", "Приложить", "Статус", "Задание расчётчику",
               "Что сделать (правка не завершена)"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1F4E79")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = head_fill
        c.alignment = Alignment(vertical="center", wrap_text=True)
    st_ru = {"proposed": "не проверен", "accepted": "принят",
             "edited": "правка", "rejected": "отклонён"}
    warn_fill = PatternFill("solid", fgColor="FDE3D6")
    for r in rows:
        # статус и пометки проверки — те же, что в таблице ответов (Т8, C5)
        ws.append([r["number"], r["location"], r["was"], r["shall"], r["attachments"],
                   " · ".join([st_ru.get(r["status"], r["status"])] + list(r.get("flags") or [])),
                   r.get("calc_task") or "", r.get("reason") or ""])
        if r.get("flags") or r["status"] == "proposed":
            ws.cell(row=ws.max_row, column=6).fill = warn_fill
    for col, width in zip("ABCDEFGH", (12, 30, 52, 52, 32, 22, 40, 40)):
        ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    out = Path(out_path) if out_path else (
        project_paths(project)["out"] / "ТАБЛИЦА_изменений.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    return save_xlsx(wb, out)                  # строки — в sharedStrings (Excel 2003, Т9-А)
