"""Короткий вопрос по открытой таблице. Проверка PDF не меняет карточку."""
from __future__ import annotations

import hashlib
import json
import re

from . import book_tables, issue_sources, source_books, source_complex
from ..pipeline.source_scope import volumes

_ADDRESS = re.compile(
    rf"\bтом\s*№?\s*({book_tables._NUM})\s*,\s*(?:п\.|пункт)\s*({book_tables._NUM})"
    r"\s*\(\s*лист[ае]?\s*№?\s*([1-9][0-9]{0,5})\s*[,;]\s*([^()]{1,480})\)", re.I)
_JOINT = re.compile(r"\b(?:одновременн|совместн)\w*\s+работ\w*", re.I)
_LEVEL = re.compile(r"[0-9]{1,3}(?:[.,][0-9]{1,4})?")
# Назначение тома подтверждает комплекс книги. Оно не подтверждает дополнительные
# адреса, пикеты или точки, явно указанные специалистом в тексте требования.
_MANUAL = re.compile(
    r"\b(?:пусков\w*|комплекс\w*|точк\w*|пикет\w*|выброс\w*|загрязн\w*|рассеив\w*|"
    r"вибрац\w*|отход\w*|исключ\w*|кроме|не|без|вместо|только|отмен\w*|"
    r"лист\w*|пункт\w*|раздел\w*|том(?:а|е|у|ов|ах|ам)?)\b|"
    r"(?<![а-яё])(?:п[\s.]*к|[рp][\s.]*[тt])(?=$|[^а-яё])|"
    r"\b(?:[пл]\s*\.|табл\w*\.?)\s*№?\s*\d", re.I)


def _address(remark, name):
    wanted = book_tables.requested(remark, name)
    if (not wanted or not _JOINT.search(remark)
            or not re.search(r"\b(?:техник|машин|механизм|оборудовани)\w*", remark, re.I)
            or len(book_tables._VOLUME.findall(remark)) != 1):
        return None
    match = _ADDRESS.search(remark)
    if (not match or not book_tables._LIST.fullmatch(match[4].strip())
            or book_tables._numbers(match[4]) != wanted):
        return None
    rest = remark[:match.start()] + " " + remark[match.end():]
    if _MANUAL.search(rest) or not re.search(
            r"\b(?:шум\w*|звук\w*|дба|нумераци\w*\s+таблиц\w*\s+результат\w*)\b", rest, re.I):
        return None
    return (*match.groups()[:3], wanted)


def _levels(table):
    """Только напечатанные значения этой сводки. Аналог не определяет машину."""
    from .noise_individual import consistent
    v = table.get("individual")
    if (table["status"] != "mismatch" or not v or not v.get("point")
            or not v.get("extra") or not consistent(table)):
        return ""
    rows = [r for r in v["rows"] if r["relation"] == "possible"]
    if len(rows) != 1:
        return ""
    one, extra = rows[0], v["extra"]
    if (not re.fullmatch(r"[1-9][0-9]{0,3}", one["ordinal"])
            or not _LEVEL.fullmatch(one["printed"]) or not _LEVEL.fullmatch(extra)):
        return ""
    return (f" В таблице {table['number']} сверьте соответствие всех строк уровням звука"
            f" и поясните {one['printed']} дБА в строке {one['ordinal']} и {extra} дБА у подзаголовка.")


def _draft(address, pk, remark, page, report, hints):
    volume, point, leaf, wanted = address
    tables = [t for t in report["tables"] if t["number"] in wanted]
    if not tables or len(tables) > 8 or len({t["number"] for t in tables}) != len(tables):
        return ""
    for t in tables:
        hits = [h for h in hints.get("tables", []) if h["number"] == t["number"]]
        if (len(hits) != 1 or hits[0]["repeated"] or hits[0].get("partial_title") or hits[0]["page"] != t["start"]
                or not (1 <= t["start"] <= page <= t["end"] <= report["pages"])
                or t["end"] - t["start"] > 1 or t["issues"]
                or any("повторяется" in w for w in t["warnings"])
                or t["status"] not in {"match", "mismatch"}
                or not _JOINT.search(t["caption"]) or "шум" not in t["caption"].lower()):
            return ""
    first, last = min(t["start"] for t in tables), max(t["end"] for t in tables)
    spread = str(first) if first == last else f"{first}–{last}"
    labels = [t["number"] for t in tables]
    title = ("таблица " + labels[0] if len(labels) == 1
             else "таблицы " + ", ".join(labels[:-1]) + " и " + labels[-1])
    numbering = " Уточните нумерацию таблиц." if re.search(r"\bнумераци", remark, re.I) else ""
    detail = "".join(_levels(t) for t in tables)
    return (f"Том {volume}, {pk} ПК, по замечанию п. {point}, лист {leaf}, {title} (PDF {spread})."
            f"{numbering} По каждому виду работ укажите расчётную точку, состав и число одновременно"
            " работающих машин каждого вида и продолжительность совместной работы."
            " Приведите ссылку на график или технологическую карту и исходный расчёт шума до округления."
            + detail)


def _outside_request(wanted: set[str], report: dict, hints: dict) -> list[dict]:
    """Адреса из замечания, не вошедшие в короткий запрос с открытого листа."""
    remaining = wanted.difference(t["number"] for t in report["tables"])
    if not remaining or len(remaining) > 12:
        return []
    result = []
    for number in sorted(remaining, key=lambda n: (tuple(map(int, n.split("."))), n)):
        item = {"number": number}
        matches = [h for h in hints.get("tables", []) if h["number"] == number]
        if len(matches) == 1:
            hit = matches[0]
            page, title = hit.get("page"), hit.get("title", "")
            if (not hit.get("repeated", True) and not hit.get("partial_title")
                    and type(page) is int and 1 <= page <= report["pages"]
                    and _JOINT.search(title) and "шум" in title.lower()):
                item["page"] = page
        result.append(item)
    return result


def _busy(project):
    from ..index.indexer import is_running
    from ..pipeline.block1_answers import answers_running
    return is_running(project) or answers_running(project)


def verified_subject(project, answer):
    """Проверить все запрошенные подписи в оригинале перед решением специалиста."""
    from . import source_page
    try:
        body = dict(project=project, number=str(answer["number"]), revision="subject")
        books = source_books.catalog(body, answer)["books"]
        selected = [b for b in books if b["target"]]
        if len(selected) != 1 or selected[0]["copy"] or selected[0].get("relation") != "same":
            return ""
        book = selected[0]
        name, remark = book["file"], answer["remark"]
        address = _address(remark, name)
        if not address or volumes(answer) != {address[0]}:
            return ""
        wanted = address[-1]
        current, _, index, _ = source_books._snapshot(body, answer)
        if not any(b["book"] == book["book"] for b in current):
            return ""
        context = issue_sources._index(project, index, set())
        issue_sources._document(project, name, context)

        def verify(count, data):
            nav = book_tables.hints(remark, name, context[2][name], count, data)
            hits = nav.get("tables") or []
            if (nav.get("table_status") or len(hits) != len(wanted)
                    or {h["number"] for h in hits} != wanted
                    or any(h["repeated"] or h.get("partial_title") or not _JOINT.search(h["title"])
                           or "шум" not in h["title"].lower()
                           or re.search(r"выброс|рассеив|атмосфер|загрязн|воздух", h["title"], re.I) for h in hits)):
                return ""
            pages = ", ".join(str(p) for p in sorted({h["page"] for h in hits}))
            numbers = ", ".join(h["number"] for h in hits)
            return f"Том {address[0]}, табл. {numbers} (PDF {pages}). В подписях указан расчёт шума."

        page = source_page.read_page(project, name, book["sha256"], 1, navigation=verify)
        if page.get("navigation") and source_books._snapshot(body, answer)[0] == current:
            return page["navigation"]
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        pass
    return ""


def guard(body, answer, name, sha):
    """Оба входа используют одни байты для расчёта, проверки заголовков и редакции."""
    def review(report, raw):
        try:
            project = body["project"]
            remark = answer["remark"]
            address = _address(remark, name)
            if (not address or volumes(answer) != {address[0]}
                    or body.get("shown_sha") != sha or _busy(project)):
                return report
            books, root, index, initial = source_books._snapshot(body, answer)
            targets = [b for b in books if b["target"]]
            if len(targets) != 1:
                return report
            book = targets[0]
            if (book["file"] != name or book["sha256"] != sha or book["copy"]
                    or body.get("book", book["book"]) != book["book"]):
                return report
            context = issue_sources._index(project, index, set())
            issue_sources._document(project, name, context)
            originals = source_complex.originals(root, {name})
            scope = source_complex.scope(project, answer, context, {name}, initial[0])
            if not scope.pk or scope.describe(name)[0] != "same":
                return report
            pk = source_complex._roman(scope.pk)
            hints = book_tables.hints(remark, name, context[2][name], report["pages"], raw)
            text = _draft(address, pk, remark, int(body["page"]), report, hints)
            if not text:
                return report
            from .noise_reply import propose
            reply = propose(address, pk, remark, int(body["page"]), report, hints, raw)
            source_complex.check(root, initial, originals)
            if _busy(project) or books != source_books._snapshot(body, answer)[0]:
                return report
            others = _outside_request(address[-1], report, hints)
            key = [book["book"], int(body["page"]), report["tables"], text, others]
            ticket = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
            from .table_bookmarks import lookup_terms, options
            notes = options(answer, address, name, sha, report["tables"], report["pages"])
            terms = lookup_terms(report["tables"], notes)
            return dict(report, noise_request=text, noise_ticket=ticket, noise_outside=others,
                        **({"noise_lookup": terms} if terms else {}),
                        **({"table_bookmarks": notes} if notes else {}),
                        **({"noise_reply": reply} if reply else {}))
        except Exception:
            # При неподтверждённом адресе сохраняем обычный отчёт и ручную сверку.
            return report
    return review
