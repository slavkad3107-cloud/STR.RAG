"""Сверка шума на открытой странице PDF."""
from __future__ import annotations

import sys

from . import page_review

# Сохраняем точки контроля запуска и чтения результата прежней диагностики.
_MARKER = page_review._MARKER
subprocess = page_review.subprocess
_UNREADABLE = ("Не удалось разобрать таблицы шума. Сверьте строки вручную по оригиналу "
               "и проверьте установку модуля PyMuPDF.")


def analyze(raw: bytes, page: int) -> dict:
    return page_review.run(raw, page, "noise", _UNREADABLE)


def _review(raw: bytes, page: int) -> dict:
    import fitz
    from .noise_individual import attach
    from .noise_sum import assess
    from .noise_tables import extract

    pages, tables = extract(raw, page)
    if page > 1:
        # Возвращаем с прошлого листа только подтверждённое продолжение.
        _, preceding = extract(raw, page - 1)
        tables = [t for t in preceding if t["end"] == page and not t["issues"]] + tables
    linked = any(t["end"] == page + 1 for t in tables)
    following = extract(raw, page + 1)[1] if linked else []
    checked = [assess(t) for t in tables]
    for t in checked:
        # При открытии с любой стороны стыка видны одинаковые предупреждения.
        # Номер в подписи не меняет арифметику отдельных строк.
        if t["number"] and any(u["number"] == t["number"] and u["start"] != t["start"]
                               and min(t["end"], u["end"]) >= max(t["start"], u["start"])
                               for u in tables + following):
            t["warnings"].insert(0, f"Номер {t['number']} повторяется у разных таблиц на стыке страниц. "
                                    "Проверьте подписи и ссылки на таблицы.")
    if checked:
        with fitz.open(stream=raw, filetype="pdf") as doc:
            attach(doc, page, checked)
    return dict(pages=pages, tables=checked)


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read(), int(sys.argv[1])))
