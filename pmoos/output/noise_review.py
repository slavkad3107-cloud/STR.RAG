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


if __name__ == "__main__":
    from .noise_sum import assess
    from .noise_tables import extract
    pages, tables = extract(sys.stdin.buffer.read(), int(sys.argv[1]))
    page_review.emit(dict(pages=pages, tables=[assess(t) for t in tables]))
