"""Согласование замечания по всем томам одного выпуска."""
from collections import Counter, defaultdict
from pathlib import Path
import re

from . import answers_table as table
from . import issue_attachments as attachments
from .common import final_answer_text
from .docx_writer import _answers_key, _addressed_tokens, _all_target_tokens, _volume_tokens
from .manual_review import _digest
from ..versioning.versions import inactive_sources


def _report_messages(rep):
    """Отделить штатное сообщение о сохранении архива. Любая иная причина блокирует выдачу."""
    warnings = list(rep.get("warnings") or [])
    notices = []
    name = Path(str(rep.get("archive") or "")).name
    if re.fullmatch(r"Архив_корректировок_[a-z0-9_]{8}", name):
        message = f"Предыдущие файлы сохранены в папке «{name}»."
        if message in warnings:
            notices.append(message)
            warnings = [item for item in warnings if item != message]
    return warnings, notices


_STATUS_NAMES = {
    "draft": "Черновик", "proposed": "На рассмотрении", "rejected": "Отклонён",
    "accepted": "Принят", "edited": "Отредактирован",
}


def _outside_plan(status):
    """Причина, по которой ответ не прошёл отбор для записи в тома."""
    if status == "draft":
        return "Черновик не вошёл в перечень. Проверьте ответ и после согласования сформируйте раздел заново."
    if status == "proposed":
        return "Решение по предложенному ответу не принято. После согласования сформируйте раздел заново."
    if status == "rejected":
        return "Ответ отклонён и исключён из перечня. Уточните причину отклонения."
    return "Статус ответа неизвестен. Проверьте ответ и решение специалиста."


def _plan_reason(part, count, status, tokens, missing):
    """Наличие строки в перечне и факт правки проверяются раздельно."""
    token = part["token"]
    if not token:
        return "Номер тома не определён. Уточните назначение."
    if missing or (not tokens[token] and not tokens[""]):
        return "Том не загружен. Загрузите его и заново сформируйте раздел."
    if not tokens[token]:
        return "Не удалось определить нужный том по именам файлов. Уточните номера томов."
    if tokens[token] > 1:
        return "Несколько файлов с одним номером тома. Уточните редакцию и заново сформируйте раздел."
    if count > 1:
        return "Для этого замечания и тома в перечне несколько строк. Проверьте дубли."
    if count:
        return part["reason"]
    if status in ("accepted", "edited"):
        label = "принят" if status == "accepted" else "отредактирован"
        return f"Ответ {label}, но в перечне нет строки. Проверьте назначение и заново сформируйте раздел."
    return ""  # Общая причина для всех томов указана у ответа.


def _filename(i, item):
    if not item["path"]:
        return ""
    token = str(item.get("token") or "")
    label = "Том " + token if re.fullmatch(r"[0-9.]{1,24}", token) else "Том"
    suffix = "СВЕРЕННАЯ_КОПИЯ" if item["source"] == "returned" else "КОРР"
    if item["from_pdf"]:
        suffix += "_РАБОЧАЯ_КОПИЯ_ИЗ_PDF"
    return f"{i:02d}_{label}_{suffix}.docx"


def _evidence(token, rows, proposed, keys, ambiguous, missing, sources=()):
    evidence = dict(token=token, kind="open", filename="", place="", proposed=proposed,
                    before="", after="", reason="Нет строки в перечне. Проверьте назначение тома.")
    if missing:
        evidence["reason"] = "Том не загружен. Загрузите его и заново сформируйте раздел."
    elif len(rows) > 1 or ambiguous or not token:
        evidence["reason"] = "Нельзя однозначно определить том и правку."
    elif rows:
        item, row, check = rows[0]
        comp = row.get("comparison") or {}
        review = row.get("review") or {}
        evidence.update(filename=item["filename"], reason=check["reason"],
                        place=check.get("place") or row.get("location") or row.get("where") or "",
                        proposed=proposed or row.get("shall") or "")
        kind = check["kind"]
        if review.get("state") == "blocked":
            evidence["reason"] = "В разборе отмечено «Нужны данные». " + (review.get("note") or "")
        elif not keys or row.get("answer_key") != keys:
            evidence["reason"] = "Строка не привязана к текущему ответу. Сформируйте раздел заново."
        elif kind in ("manual", "auto") and item["filename"]:
            if kind == "manual":
                from .word_targets import consistent
                if (item["source"] != "returned" or comp.get("accepted") is not True
                        or not consistent(row.get("target"), comp)
                        or comp.get("match") is not True):
                    evidence["reason"] = "В файле для выдачи ручная правка не подтверждена."
                    return evidence
                before, after = comp.get("before"), comp.get("after")
                if comp.get("fragments"):
                    evidence["fragments"] = comp["fragments"]
                    evidence["proposed"] = after
                evidence["place"] = comp.get("place") or evidence["place"]
            else:
                if row.get("verified") is not True or row.get("mode") not in ("replace", "insert"):
                    evidence["reason"] = "Запись в том не подтверждена."
                    return evidence
                before = "" if row["mode"] == "insert" else row.get("found") or row.get("was")
                after = row.get("shall")
                if row["mode"] == "replace":
                    from .calculation_guard import loss
                    # Старые подтверждения не проверяли сохранность расчёта.
                    actual = row.get("written_paragraph") or after
                    if reason := loss(before, actual, sources) or loss(row.get("was"), actual, sources):
                        evidence["reason"] = f"Том {token}. До выдачи нужно {reason}. Сформируйте раздел заново."
                        return evidence
            if (not str(evidence["place"]).strip() or not (after or "").strip()
                    or ((kind == "manual" or row["mode"] == "replace") and not (before or "").strip())
                    or (before or "").strip() == after.strip()):
                evidence["reason"] = "Недостаточно данных о месте или содержании изменения."
            else:
                evidence.update(kind=kind, before=before or "", after=after)
        elif not evidence["reason"]:
            evidence["reason"] = "Проверьте запись фрагмента в том."
    return evidence


def evaluate(data, rep, files, excluded, context, checked_sources, current, available, *, project=None):
    """Пересчитать основания до применения записанных решений специалиста."""
    answers = data["answers"]
    nums = [str(a.get("number", "")) for a in answers]
    if not all(n.strip() and n == n.strip() and n != "None" for n in nums) or len(set(nums)) != len(nums):
        raise ValueError("Есть пустые или повторяющиеся номера замечаний. Уточните нумерацию ответов.")
    accepted = {n: _answers_key([a])[1] for n, a in zip(nums, answers)
                if a.get("status") in ("accepted", "edited")}
    if rep.get("accepted_keys") != accepted or not rep.get("answers_key"):
        raise ValueError("Сформируйте раздел заново. Связь перечня с принятыми ответами не подтверждена.")
    warnings, notices = _report_messages(rep)
    if (data.get("partial") or data.get("count", len(answers)) != len(answers)
            or data.get("remarks_count", len(answers)) != len(answers)):
        warnings.append("Список ответов неполный. Завершите обработку всех замечаний.")
    if rep.get("report_warning"):
        warnings.append(rep["report_warning"])
    volumes, assigned, absent = [], defaultdict(lambda: defaultdict(list)), defaultdict(set)
    tokens = Counter(item["token"] for item in files)
    known = set(tokens) | _all_target_tokens(data)
    for problem in rep.get("missing_volumes") or []:
        warnings.append(problem["text"])
        for n in problem["numbers"]:
            absent[str(n)].add(str(problem["volume"]))
    for i, (vol, item) in enumerate(zip(rep["volumes"], files, strict=True), 1):
        if item["volume"] != vol["volume"]:
            raise ValueError("Порядок томов изменился. Повторите проверку.")
        token = item["token"]
        item["filename"] = _filename(i, item)
        volumes.append({k: item[k] for k in ("volume", "token", "filename", "source", "warning", "from_pdf")})
        if item["warning"]:
            warnings.append(f'{item["volume"]} — {item["warning"]}')
        if not token or tokens[token] != 1 or not item["path"]:
            warnings.append(f'{item["volume"]} — нет однозначно проверенного документа.')
        if item["from_pdf"]:
            warnings.append(f'{item["volume"]} — только рабочая копия Word. Исходный PDF не исправлен.')
        item["stamp"] = _digest([item["sha256"], vol["returned"]["revision"]])
        for row, check in zip(vol["rows"], item["rows"], strict=True):
            n = str(row["number"])
            if n != str(check["number"]) or n not in accepted:
                raise ValueError("Номер в перечне не совпадает с принятым ответом. Сформируйте раздел заново.")
            assigned[n][token].append((item, row, check))

    cards, keys, bases = [], {}, {}
    for seq, (n, a) in enumerate(zip(nums, answers), 1):
        status = str(a.get("status") or "")
        pending_reason = "" if n in accepted else _outside_plan(status)
        if a.get("error") or a.get("needs_ai"):
            pending_reason = (pending_reason + " Подготовка ответа не завершена. Проверьте ответ.").strip()
        flags = list(table.review_flags(a, any_status=True))
        from ..pipeline.table_location import reason as table_reason
        if not a.get("no_change") and (address_note := table_reason(project, a)):
            flags.append(address_note)
        from ..pipeline.source_context import current_issues
        flags.extend(current_issues(a))
        unfinished = table.pending_reason(a)
        if unfinished:
            flags.append("До согласования нужно " + unfinished.rstrip(".") + ".")
        elif n in accepted:
            from .answer_topic import reason as topic_reason
            if topic := topic_reason(a, project):
                flags.append("До согласования нужно " + topic)
        if pending_reason:
            flags.insert(0, pending_reason)
        answer = final_answer_text(a)
        remark = str(a.get("remark") or "").strip()
        sources = checked_sources.get(n, [])
        if (not sources or len(sources) != len(a.get("sources") or [])
                or not all(s["file"] and s["text"] and s["loc"] for s in sources)):
            flags.append("Для каждого источника нужны файл, страница или место и выдержка.")
        from .source_labels import labels
        markers = labels(a.get("sources") or [])
        for i, src in enumerate(sources):
            if src["verified"] is not True:
                label = markers[i].caption if len(markers) == len(sources) else f"на позиции {i + 1}"
                flags.append(f'Источник {label} «{src["file"]}» · {src["loc"]} — {src["reason"]}')
        if not answer or not remark or a.get("error"):
            flags.append("Проверьте текст замечания и ответа.")
        if a.get("answer_overclaims"):
            flags.append("Сверьте утверждения об исполнении с фактической правкой.")
        inactive = inactive_sources(a, excluded)
        if inactive:
            flags.append("В ответе использована отключённая редакция — " + ", ".join(inactive))
        plans = table.volume_parts(a)
        proposed = {t: p["shall"] for p in plans for t in p["volumes"]}
        specific = [p["volume"] for p in plans if p["volume"]]
        # Прежняя отметка не разрешает запись в чужую книгу, но спорное
        # назначение должно остаться открытым в реестре до разбора специалистом.
        if not a.get("destination_choice"):
            old = [str(t) for t, val in (a.get("volume_edits") or {}).items()
                   if isinstance(val, dict) and val.get("edit_shall")]
            for key in ("placements", "force_apply"):
                marks = a.get(key)
                if isinstance(marks, dict):
                    old.extend(str(t) for t in marks if t and t != "*" and not str(t).startswith("_"))
            specific.extend(old)
            if a.get("target_volumes") and set(old) - set(a["target_volumes"]):
                flags.append("Старое назначение расходится с адресом правки. Сверьте «Выбрать тома» в ответе.")
        from ..pipeline.legacy_destination import effective
        locations = sorted(_volume_tokens(a.get("edit_location") or "")) if not effective(a) else []
        required = list(dict.fromkeys(str(t) for t in (
            *_addressed_tokens(a, known), *locations, *specific, *proposed, *assigned[n], *sorted(absent[n]))))
        from .calculation_guard import excerpts
        parts = [_evidence(t, assigned[n][t], proposed.get(t, ""), accepted.get(n),
                           tokens[t] > 1, t in absent[n], excerpts(a, t)) for t in required]
        proof = [(v["stamp"], r["review"]["revision"]) for entries in assigned[n].values() for v, r, _ in entries]
        for part in parts:
            if part["kind"] == "manual":
                from .word_targets import content_issues
                flags.extend(content_issues(a, part))
        bases[n] = _digest([rep["review_release"], context, a, sources, parts, proof])
        rows = [r for entries in assigned[n].values() for _, r, _ in entries]
        titles = table.issue_attachment_titles(a, rows)
        items = attachments.describe(a, seq, titles, bases[n], current, available)
        if table.issue_needs_data(a, items) or a.get("needs_ai"):
            flags.append("Нужны дополнительные данные.")
        pending = sum(not it["verified"] for it in items)
        if pending:
            flags.append(f"Проверьте приложения. Без подтверждения {pending} из {len(items)}.")
        explanation = not parts and not pending_reason and table._explanation(a, attachments=items)
        if not parts and not explanation:
            flags.append("Назначьте правку тому или уточните разъяснение без правки.")
        # Подписи для экрана и ведомости не входят в прежнее основание согласования
        # приложений и ответа. Сами доказательства и их отпечаток выше не меняются.
        for part in parts:
            token = part["token"]
            entries = assigned[n][token]
            part["listed"] = bool(entries)
            reason = _plan_reason(part, len(entries), status, tokens, token in absent[n])
            part["reason"] = (pending_reason + " " + reason).strip() if not entries else reason
            if any(v["from_pdf"] for v, _, _ in entries):
                part["from_pdf"] = True
                if part["kind"] in ("auto", "manual"):
                    part["reason"] = ("Текст и место сверены только в рабочей копии Word из PDF. "
                                      "Исходный PDF не исправлен.")
                else:
                    part["reason"] += " Доступна рабочая копия Word из PDF. Исходный PDF не исправлен."
                flags.append(f'Том {token} — доступна только копия Word. Проверьте исходный PDF.')
            if part["kind"] == "open" and (reason or not pending_reason):
                flags.append(f'Том {token or "без номера"} — {reason}')
        flags = list(dict.fromkeys(flags))
        cards.append(dict(number=n, status=status, remark=remark, answer=answer, parts=parts, flags=flags, sources=sources,
                          attachments=items, eligible=not flags, no_change=explanation))
        revisions = [current.get(it["slot"], {}).get("revision") for it in items]
        keys[n] = _digest([bases[n], items, revisions])
    listed_rows = sum(len(v["rows"]) for v in rep["volumes"])
    return dict(volumes=volumes, answers=cards, warnings=list(dict.fromkeys(warnings)),
                notices=notices, listed_rows=listed_rows, blocked=False), keys, bases


def apply_events(view, keys, events):
    latest = {e["number"]: e for e in events}
    for card in view["answers"]:
        n = card["number"]
        last = latest.get(n, {})
        valid = last.get("key") == keys[n]
        complete = card["eligible"] and valid and last["decision"] == "approve"
        if complete:
            reason = ("Разъяснение без правки подтверждено." if card["no_change"]
                      else "Специалист подтвердил исполнение по всем томам.")
        elif card["flags"]:
            reason = " ".join(card["flags"])
        elif last and not valid:
            reason = "Редакция или основания изменились. Проверьте замечание заново."
        elif last:
            reason = "Подтверждение отозвано. Проверьте замечание заново."
        elif card["no_change"]:
            reason = "Проверьте разъяснение без правки томов."
        else:
            reason = "Сверьте весь ответ и правки во всех томах."
        card.update(complete=complete, reason=reason, comment=last.get("comment", "") if valid else "",
                    decided_at=last.get("at", "") if valid else "")
    view["ready"] = bool(view["answers"] and not view["blocked"] and not view["warnings"]
                         and all(c["complete"] for c in view["answers"]))


def decisions(view):
    return {c["number"]: dict(complete=c["complete"], reason=c["reason"], no_change=c["no_change"],
                              attachments=c["attachments"], sources=c["sources"],
                              volumes={p["token"]: p for p in c["parts"]}) for c in view["answers"]}


def write_register(path, view):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Контроль"
    sheet.freeze_panes = "C3"
    titles = ["№", "Замечание", "Решение", "Том", "Сверка", "Файл", "Место", "Было",
              "Предложено", "В файле", "Основание по тому", "Ответ", "По замечанию", "Комментарий", "Время решения",
              "Статус ответа", "Строка в перечне"]
    for i, width in enumerate([10, 52, 23, 12, 24, 42, 38, 48, 48, 48, 48, 65, 50, 42, 23, 23, 22], 1):
        sheet.column_dimensions[get_column_letter(i)].width = width

    def append(values, color):
        sheet.append([table.xl_text(v, "Состав.json") for v in values])
        row = sheet.max_row
        header = color == "154D61"
        sheet.row_dimensions[row].height = 30 if header else 104
        for cell in sheet[row]:
            cell.data_type = "s"
            cell.fill = PatternFill("solid", fgColor=color)
            cell.font = Font(name="Calibri", bold=header, color="FFFFFF" if header else "123343")
            cell.alignment = Alignment(vertical="center", wrap_text=True)

    count = sum(not c["complete"] for c in view["answers"])
    status = "СВЕРЕННЫЙ" if view["ready"] else "РАБОЧИЙ · НЕ ДЛЯ ПЕРЕДАЧИ"
    append([f'{status}     {view["project"]}     Открыто {count} из {len(view["answers"])}'], "154D61")
    sheet.merge_cells("A1:Q1")
    append(titles, "154D61")
    for c in view["answers"]:
        for part in c["parts"] or [{}]:
            kind = {"manual": "Ручная правка", "auto": "Автоматически", "open": "Не подтверждено"}.get(
                part.get("kind"), "Разъяснение" if c["no_change"] else "Без назначения")
            if part.get("from_pdf"):
                kind += " · только в копии Word из PDF"
            append([c["number"], c["remark"], "Подтверждено" if c["complete"] else "Открыто",
                    part.get("token", ""), kind, *(part.get(k, "") for k in (
                        "filename", "place", "before", "proposed", "after", "reason")),
                    c["answer"], c["reason"], c["comment"], c["decided_at"],
                    _STATUS_NAMES.get(c.get("status"), "Неизвестен"),
                    "Не требуется" if c["no_change"] else "Да" if part.get("listed") else "Нет"],
                   "DCF3E7" if c["complete"] else "FFF1D7")
    sheet.auto_filter.ref = f"A2:Q{sheet.max_row}"
    sheet = book.create_sheet("Тома")
    sheet.freeze_panes = "B2"
    for col, width in zip("ABC", [45, 54, 95]):
        sheet.column_dimensions[col].width = width
    append(["Исходное имя", "В комплекте", "Примечание"], "154D61")
    for v in view["volumes"]:
        notice = v["warning"]
        if v.get("from_pdf"):
            message = "Рабочая копия Word из PDF. Исходный PDF не исправлен."
            notice = " ".join(filter(None, (message, notice)))
        append([v["volume"], v["filename"], notice or "Проверено"], "FFF1D7" if notice else "E6F3F9")
    for warning in view["warnings"]:
        append(["Проверьте", "", warning], "FFF1D7")
    for kind, title, labels, fields, widths in (
            ("attachments", "Приложения",
             ["Требование", "Имя при загрузке", "В комплекте", "Причина", "Комментарий", "SHA-256", "Время решения"],
             ["title", "name", "filename", "reason", "comment", "sha256", "decided_at"], [44, 38, 48, 48, 45, 37, 23]),
            ("sources", "Первоисточники",
             ["Документ", "Страница или место", "Выдержка", "Результат", "Проверка", "SHA-256 оригинала",
              "Что сверить вручную"],
             ["file", "loc", "text", "reason", "proof", "sha256", "hint"], [44, 28, 72, 46, 42, 37, 55])):
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "C2"
        for i, width in enumerate([10, 22] + widths, 1):
            sheet.column_dimensions[get_column_letter(i)].width = width
        append(["№", "Статус"] + labels, "154D61")
        for c in view["answers"]:
            for entry in c[kind]:
                ok = entry["verified"]
                append([c["number"], "Подтверждено" if ok else "Проверить"]
                       + [entry.get(k) or "" for k in fields], "DCF3E7" if ok else "FFF1D7")
        if sheet.max_row > 1:
            sheet.auto_filter.ref = sheet.dimensions
    from .print_layout import prepare_book
    prepare_book(book)
    table.xl_strings_not_formulas(book)
    book.save(path)
