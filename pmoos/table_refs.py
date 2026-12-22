"""Номер содержательной таблицы берётся из текста, не из порядкового номера блока DOCX."""
from __future__ import annotations

import re

_TABLE = re.compile(r"(?<!\w)табл(?:иц(?:а|ы|е|у|ей|ах)?|\.)\s*(?:№\s*)?"
                    r"((?:[А-ЯA-Z]\s*\.\s*)?\d+(?:\.\d+)*)(?!\d|\.\d)", re.I)
_INTERNAL = re.compile(r"\bлист(?:е|а|у|ом)?\s+исходных\s+данных\b", re.I)


def table_labels(text):
    return {re.sub(r"\s+", "", m.group(1)).upper() for m in _TABLE.finditer(text or "")}


def unconfirmed_tables(a, *, text=None):
    """Отсутствие подписи в выдержках требует сверки, не доказывает отсутствие таблицы."""
    if "retrieved_sources" not in a and "sources" not in a:
        return []
    if text is None:
        parts = [a.get(k) for k in ("user_answer", "correction", "edit_location", "edit_shall")]
        parts.append(a.get("user_answer") or a.get("answer"))
        for e in (a.get("volume_edits") or {}).values() if isinstance(a.get("volume_edits"), dict) else ():
            if isinstance(e, dict):
                parts.extend(e.get(k) for k in ("edit_location", "edit_shall"))
        text = "\n".join(str(v) for v in parts if v)
    needed = table_labels(text)
    if not needed and not _INTERNAL.search(text):
        return []
    excerpts = []
    for group in ("sources", "retrieved_sources"):
        for r in a.get(group) or []:
            if isinstance(r, dict):
                excerpts.append(str(r.get("snippet") or r.get("text") or ""))
    corpus = "\n".join(excerpts)
    missing = needed - table_labels(corpus)
    out = ["таблица " + n for n in sorted(missing)]
    if _INTERNAL.search(text) and not _INTERNAL.search(corpus):
        out.append("служебный лист исходных данных")
    return out
