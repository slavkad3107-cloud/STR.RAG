"""Сводная ТАБЛИЦА ИЗМЕНЕНИЙ по замечаниям (ТЗ 27.07, п. «ОТВЕТЫ»).

«Важно что на что меняется — нужны чёткие видимые изменения в виде таблицы».
Одна строка = одна правка: № замечания, ГДЕ (том/пункт), БЫЛО (текущий текст),
СТАЛО (новый текст), что приложить. Выгружается в xlsx для работы по тому.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..paths import project_paths
from ..pipeline.calc_tasks import for_work as task_for_work
from ..pipeline import table_location


def _loc_for_volume(loc: str, tok: str) -> str:
    """Т13, п.7: «где» верхней правки для одного тома (v0.58, Т13в: правило — docx_writer.loc_for_volume, общее с
    «Куда» ручного файла и «ГДЕ» выноски PDF)."""
    from .docx_writer import loc_for_volume
    return loc_for_volume(loc, tok)


def _filled_src_note(st: dict | None) -> str:
    """v0.59, п.4: источник значений, которые программа подставила вместо заглушек ИИ («подставлено программой:
    «<номер>» → «206» (из ПОС, стр. 12)»), — из строки перечня тома; «» — нечего."""
    filled = (st or {}).get("filled") or []
    if not filled:
        return ""
    from .docx_writer import filled_note
    note = filled_note(filled)
    return f"подставлено программой: {note}" if note else ""


def _vol_status(st: dict | None) -> str:
    text = _file_status(st)
    if st and st.get("returned_place") and not st.get("stale"):
        text = ("Ручная правка принята в возвращённом Word. " + st["returned_place"]
                + ". Фактический текст смотрите в отдельном комплекте.")
    if st and st.get("from_pdf"):
        return "В рабочей копии Word из PDF — " + text.removeprefix("в томе: ") + "\nИсходный PDF не исправлен."
    if st and st.get("origin_warning"):
        return "⚠ " + st["origin_warning"] + ("\n" + text if st.get("stale") and text else "")
    return text


def _file_status(st: dict | None) -> str:
    """Статус строки перечня (КОРР_финал-проверка) для таблицы: «в томе: ⚠ заменено — …» / «в томе: вручную — причина».
    v0.59, п.4: «в томе: ⚠ внесено по решению эксперта — <что было не так>» и источник подставленных программой
    значений — у любой строки, где они есть (у ручной причина уже их называет — тогда без повтора)."""
    if not st or not st.get("status"):
        return ""
    from .docx_writer import clip_phrases, dedup_reasons
    s = str(st["status"])
    fill = _filled_src_note(st)
    # v0.59b, Т14а, п.6: перечень старше ответов — статус показывается с пометкой «по записи томов от …», а не прячется
    stale = f" ({st['stale']})" if st.get("stale") else ""
    if stale and (s.startswith("✓") or st.get("mode") in ("replace", "insert")):
        return "в томе: ⚠ внесение текущей редакции не подтверждено" + stale
    if s == "вручную":
        why = re.sub(r"^в разделе ручного размещения;?\s*", "", str(st.get("note") or "")).strip()
        # v0.58, Т13, п.2 (доработка): причина из частей («своя; противоречит правке №7 …») обрезалась на 220 знаках
        # посреди слова («…противоречит правке №7 того ж») — теперь по границе части, как в выноске PDF
        # v0.58, Т13в, п.1: все причины ручной строки (их стало больше) — без повторов, до 1000 знаков
        if fill and "подставлены программой" not in why:
            why = (why + "; " if why else "") + fill
        s = "вручную" + (f" — {clip_phrases(dedup_reasons(why), 1000)}" if why else "")
        return "в томе: " + s + stale
    if s == "пропуск":
        # v0.59b, Т14а, п.4 (№11/№36): причина пропуска — та же, что в перечне («менять нечего: после подстановки
        # значений программой «стало» совпало с томом — правка ИИ пустая, составьте изменение по замечанию») — ТОЛЬКО
        # у пропуска после подстановки (filled_skip; у перечня без признака — по тексту причины). Обычный пропуск
        # (нет «стало» / «стало» = «было») — как до v0.59b: «в томе: пропуск» (ревью v0.59b, F2)
        why = str(st.get("note") or "").strip()
        if not (st.get("filled_skip") or (fill and "подстановк" in why)):
            return "в томе: пропуск" + stale
        if fill and "подставлен" not in why:
            why = (why + "; " if why else "") + fill
        return "в томе: пропуск" + (f" — {clip_phrases(dedup_reasons(why), 1000)}" if why else "") + stale
    if fill and "подставлен" not in s:
        s = s + "; " + fill
    return "в томе: " + clip_phrases(dedup_reasons(s), 1000) + stale


def changes_rows(project: str, *, view=None) -> list[dict]:
    """Строки таблицы изменений из ответов Блока 1 (только где есть правка)."""
    from .answers_table import (_working_rows, _mark_unconfirmed, _reason, _status_ru,
                                edit_incomplete, fkko_not_number, mark_text,
                                plain_md, review_flags, ru_sections, volume_parts)
    from .docx_writer import NO_PLACE_TEXT as _NO_PLACE         # v0.62 (A-13)
    from ..pipeline.legacy_destination import effective, display_location, conflict
    # Текст строки и её статус сверяем по одной редакции, даже если в другой вкладке сейчас правят ответ.
    if view is None:
        view = _working_rows(project)
    vst = view.states
    try:                                       # v0.62 (проверка R_D, R-D-03): тома, не записанные / не загруженные
        from .docx_writer import unwritten_volumes
        unwr = unwritten_volumes(project, meta=view.meta)
    except Exception as e:  # noqa: BLE001
        unwr = {}
        print(f"[таблица изменений] незаписанные тома не определены: {str(e)[:200]}", flush=True)
    rows: list[dict] = []
    for a in view.rows:
        if a.get("status") == "rejected":
            continue                      # отклонённое пользователем — не правка (ревью)
        was, shall = (a.get("edit_was") or "").strip(), (a.get("edit_shall") or "").strip()
        corr = (a.get("correction") or "").strip()
        num = str(a.get("number", ""))
        # v0.58 (Т9–Т11): в тома идут правки по томам — строка на каждую (по тому: где / было / стало), верхнее
        # «стало» — только если оно само идёт в тома (answers_table.volume_parts — правило записи томов); раньше в
        # таблицу шло верхнее «стало», которого в томах нет
        # Т13, п.7: верхняя правка, которая уходит в НЕСКОЛЬКО томов (№1, №5 — в 6.1/6.2/6.3), — тоже по строке на том
        # (раньше одна строка «Том 6.1» с «было» тома 6.1, хотя в 6.2/6.3 исходник другой); статус — из перечня тома
        vp = volume_parts(a)
        items: list[tuple] = []
        in_rep = vst.get(num) or {}

        def _split(p: dict) -> list[str]:
            # верхняя правка на несколько томов — по строке на том, если перечень (свежий) знает её в этих томах
            vols_ = [str(t) for t in (p.get("volumes") or [])]
            got = [t for t in vols_ if t in in_rep]
            if not p["volume"] and len(vols_) >= 2 and any(t in unwr for t in vols_):
                # v0.62 (проверка R_D, R-D-03): часть томов не записана / не загружена — строка на каждый том (общая
                # строка «Том 6.1, 6.2, 6.3» не получает статус одного записанного тома; строки остальных не пропадают)
                return [t for t in vols_ if t in in_rep or t in unwr]
            return got if not p["volume"] and len(got) >= 2 else []
        if any(p["volume"] for p in vp) or any(_split(p) for p in vp):
            for p in vp:
                vols = [str(t) for t in (p.get("volumes") or [])]
                per = _split(p)
                if not per:
                    items.append((p["location"], p["was"], p["shall"], "Том " + ", ".join(vols) if vols else "",
                                  vols[0] if len(vols) == 1 else ""))
                    continue
                for t in per:
                    st = in_rep.get(t) or {}
                    if st.get("stale"):
                        st = {}
                    # v0.58, Т13в, п.1: «где» — как в перечне этого тома (место, найденное в нём по «было», или «в ответе
                    # указан том 6.1 — место в томе 6.2 определить вручную»); перечень старой версии — по «где» ответа
                    loc_t = st.get("location") or (_loc_for_volume(p["location"], t) if p["location"] else "")
                    items.append((loc_t, (st.get("found") or p["was"]), p["shall"], f"Том {t}", t))
        elif was or shall or corr:
            tv = effective(a)
            items = [((a.get("edit_location") or "").strip(), was, shall or corr, "", tv[0] if len(tv) == 1 else "")]
        else:
            continue                      # ответ без правки текста — не в таблицу
        # выдумки — не в сдаточную таблицу (приёмка Т7, Б5): реквизиты и организации без источника →
        # «____ (уточнить)», нормативы — с пометкой; незавершённая правка — помечена.
        # Т8, C5 — так же, как в таблице ответов: пометки независимо от статуса (и у «правки» эксперта),
        # неподтверждённые и расчётные числа, «[ПРАВКА НЕ ЗАВЕРШЕНА]» не только при answer_overclaims
        # Т9, п. 2: «правка не завершена» — ОДНО правило с таблицей ответов, сервером и карточкой (ready_info →
        # block1_answers.ready_state); причина — отдельной колонкой «Что сделать»
        conflict_reason = conflict(a)
        inc = bool(conflict_reason) or edit_incomplete(a)
        why = (conflict_reason or _reason(a)) if inc else ""
        for loc0, was_i, shall_i, vol_lab, vol_tok in items:
            shall_txt = mark_text(plain_md(shall_i), a) if shall_i else "—"
            if inc and shall_txt != "—":
                shall_txt = "[ПРАВКА НЕ ЗАВЕРШЕНА] " + shall_txt
            loc = display_location(a, ru_sections(loc0))
            note = table_location.report_note(a, [vol_tok] if vol_tok else ())
            if loc and vol_lab and not re.search(r"(?i)том\w*\s*" + re.escape(vol_lab.split()[-1]), loc):
                loc = f"{vol_lab}: {loc}"                            # том правки виден и при «где» без тома
            # статус строки перечня ЭТОГО тома (ответ в одном томе — статус единственной строки перечня)
            per_vol = vst.get(num) or {}
            st_v = per_vol.get(vol_tok) if vol_tok else (next(iter(per_vol.values())) if len(per_vol) == 1 else None)
            if st_v and not st_v.get("stale") and st_v.get("filled") and shall_txt != "—":
                # v0.59, п.4: у значений, подставленных программой, — «[◈ подставлено из …, стр. N — проверить]»
                from .docx_writer import filled_mark
                shall_txt = filled_mark(shall_txt, st_v["filled"])
            rows.append({
                "number": num,
                "volume": vol_tok,
                # v0.62 (проверка R_D, R-D-03): том не записан / не загружен — так и написано
                "vol_status": _vol_status(st_v) if (st_v or vol_tok not in unwr) else unwr[vol_tok],
                # v0.62 (A-13): пустой адрес — те же слова, что в ручном файле и PDF (было — имя файла тома)
                "location": table_location.describe(
                    _mark_unconfirmed(loc, a) if loc else (f"{vol_lab}: " if vol_lab else "") + _NO_PLACE, note),
                "was": was_i or "—",              # цитата тома — дословно
                "shall": shall_txt,
                "attachments": "; ".join(mark_text(str(x), a) for x in (a.get("attachments") or [])),
                "status": a.get("status", "proposed"),
                "status_ru": _status_ru(a),
                "flags": review_flags(a),
                # «стало» расчётного ответа — шаблон с полями: что считать, видно только из задания расчётчику;
                # числа в нём — с пометками (Т8, C2: «… в задании расчётчику»)
                "calc_task": mark_text(task_for_work(a).strip(), a),
                # что сделать, чтобы правку можно было внести (выдумки в причине — «____ (уточнить)», как везде)
                "reason": _mark_unconfirmed(fkko_not_number(why), a) if why else "",
            })
    rows.sort(key=lambda r: (len(r["number"]), r["number"]))      # сортировка устойчива: тома — по порядку
    return rows


def statuses_warning(project: str, *, meta=None) -> str:
    """v0.59b, Т14а, п.6: общая строка-предупреждение для ТАБЛИЦЫ, когда перечень корректировки старше ответов, а КАКИЕ
    ответы менялись, по decisions.jsonl определить нельзя (тогда пометка стоит у всех строк) — «статусы «в томе» — по
    записи томов от ДД.ММ ЧЧ:ММ; ответы менялись позже — перезапишите тома»; «» — перечень свежий или пометки у строк."""
    if meta is None:
        try:
            from .docx_writer import volume_statuses_meta
            meta = volume_statuses_meta(project)
        except Exception:  # noqa: BLE001
            return ""
    if meta.get("broken"):                     # v0.62, D-03: перечень повреждён — не молчать
        return "⚠ " + str(meta.get("note") or "перечень корректировки томов повреждён — сформируйте тома заново")
    # v0.62, D-01/D-04: незагруженный том и том, не записанный при последней корректировке (файл был открыт), — статусов
    # «в томе» у их правок нет; сказать почему
    rep_ = meta.get("report") or {}
    extra = [str(m.get("text")) for m in (rep_.get("missing_volumes") or []) + (rep_.get("unrecognized_files") or [])
             if isinstance(m, dict) and m.get("text")]
    extra += [f"⚠ {v.get('volume')} не записан при последней корректировке: {v.get('error')}"
              for v in rep_.get("volumes") or [] if isinstance(v, dict) and v.get("busy")]
    if not meta.get("stale") or meta.get("changed"):
        return "; ".join(extra)
    return "; ".join(["⚠ статусы «в томе» — " + str(meta.get("note") or "по записи томов; ответы менялись позже — "
                                                                       "перезапишите тома")] + extra)


def _write_issue_changes(answers: list[dict], out_path: Path, warning: str) -> Path:
    """У каждого тома своя строка. «В файле» заполняется только по сверенным данным."""
    from .answers_table import (_issue, _mark_unconfirmed, _reason, _sources_ru, _status_ru,
                                edit_incomplete, fkko_not_number, mark_text, review_flags)

    rows = []
    for a in answers:
        if a.get("status") == "rejected":
            continue
        issue = _issue(a)
        assert issue is not None
        why = _mark_unconfirmed(fkko_not_number(_reason(a)), a) if edit_incomplete(a) else ""
        files = "\n".join(item.line for item in issue.attachments)
        if files and not issue.parts:
            # Приложения к разъяснению не означают, что в том внесена правка.
            rows.append(dict(number=str(a.get("number", "")), location="Разъяснение без правки томов",
                             was="", shall="", plan_before="", plan_after="", sources=_sources_ru(a),
                             attachments=files, flags=review_flags(a), status=a.get("status", "proposed"),
                             issue_status=_status_ru(a), reason=issue.reason))
        for part in issue.parts:
            confirmed = part["confirmed"]
            place = part["place"] if confirmed else part["plan_location"]
            address = "\n".join(filter(None, (f"Том {part['token']}" if part["token"] else "",
                                               place or "Место не определено",
                                               part["filename"] if confirmed else "")))
            note = table_location.report_note(a, [part["token"]] if part["token"] else [])
            if not confirmed:
                address = table_location.describe(address, note)
            concerns = [table_location.separate(x, a) for x in (issue.reason, part["reason"], why) if x]
            if confirmed:
                concerns.append(note)
            reason = "\n".join(dict.fromkeys(x for x in concerns if x))
            rows.append(dict(
                number=str(a.get("number", "")), location=address, was=part["before"] if confirmed else "",
                shall=part["after"] if confirmed else "", plan_before=part["plan_before"],
                plan_after=part["plan_after"], sources=_sources_ru(a),
                attachments=files, status=a.get("status", "proposed"), flags=review_flags(a),
                issue_status=_status_ru(a) + "\n" + part["label"],
                calc_task=mark_text(task_for_work(a).strip(), a), reason=reason,
            ))
    rows.sort(key=lambda r: (len(r["number"]), r["number"]))
    return _write_changes_xlsx(rows, out_path, warning, issue=True)


def build_changes_xlsx(project: str, *, out_path: str | Path | None = None, view=None) -> Path:
    from .answers_table import _working_rows
    if view is None:
        view = _working_rows(project)
    path = Path(out_path) if out_path else project_paths(project)["out"] / "ТАБЛИЦА_изменений.xlsx"
    return _write_changes_xlsx(changes_rows(project, view=view), path, statuses_warning(project, meta=view.meta))


def _write_changes_xlsx(rows: list[dict], out: Path, sw: str, *, issue: bool = False) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from .answers_table import save_xlsx, xl_text
    from .calc_sheet import TITLE, add_details
    wb = Workbook()
    ws = wb.active
    ws.title = "Таблица изменений"
    headers = ["№ замечания", "ГДЕ (том, пункт, таблица; стр. — страница PDF-файла, не лист в штампе)", "БЫЛО (как сейчас)",
               "СТАЛО (новая редакция)", "Приложить", "Статус", "Задание расчётчику",
               "Что сделать (правка не завершена)"]
    if issue:
        headers[1:5] = ["Том, место и файл", "Было в файле", "В файле после сверки", "Приложения к замечанию"]
        headers[7:] = ["Основания и исходные пометки", "Было по предложению", "Предложено в ответе", "Источник"]
    ws.append(headers)
    head_fill = PatternFill("solid", fgColor="1F4E79")
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF", size=10)
        c.fill = head_fill
        c.alignment = Alignment(vertical="center", wrap_text=True)
    st_ru = {"proposed": "не проверен", "draft": "черновик", "accepted": "принят",
             "edited": "правка", "rejected": "отклонён"}
    warn_fill = PatternFill("solid", fgColor="FDE3D6")
    if sw:
        # v0.59b, Т14а, п.6: перечень старше ответов, изменённые ответы не определить — предупреждение первой строкой
        ws.append(["⚠", "", "", "", "", sw, "", ""])
        ws.cell(row=ws.max_row, column=6).fill = warn_fill
    tasks = []
    for r in rows:
        # статус и пометки проверки — те же, что в таблице ответов (Т8, C5); Т13, п.7: и статус строки перечня тома
        # («в томе: ⚠ заменено — …», «в томе: вручную — причина») — тот же, что в перечне, PDF и примечании Word
        status = r["issue_status"] if issue else " · ".join(
            [st_ru.get(r["status"], r["status"])] + list(r.get("flags") or [])
            + ([r["vol_status"]] if r.get("vol_status") else []))
        values = [r["number"], r["location"], r["was"], r["shall"], r["attachments"], status,
                  r.get("calc_task") or "", r.get("reason") or ""]
        if issue:
            values += [r["plan_before"], r["plan_after"], r["sources"]]
        ws.append([xl_text(x, full=f"на листе «{TITLE}»") if i == 6 else xl_text(x)
                   for i, x in enumerate(values)])
        tasks.append((ws.max_row, values[6]))
        if r.get("flags") or r["status"] not in ("accepted", "edited") or str(r.get("vol_status") or "").startswith(
                ("в томе: ⚠", "в томе: ✗")):
            ws.cell(row=ws.max_row, column=6).fill = warn_fill
    for col, width in zip("ABCDEFGH", (12, 30, 52, 52, 32, 22, 40, 40)):
        ws.column_dimensions[col].width = width
    if issue:
        for col, width in zip("BFIJK", (42, 40, 42, 52, 36)):
            ws.column_dimensions[col].width = width
    for row in ws.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.freeze_panes = "A2"
    add_details(ws, 7, tasks)
    out.parent.mkdir(parents=True, exist_ok=True)
    return save_xlsx(wb, out)                  # строки — в sharedStrings (Excel 2003, Т9-А)
