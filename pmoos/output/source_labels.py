"""Номер фрагмента в ответе и позиция конкретной цитаты в текущей подборке."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ..pipeline.source_context import source_number


@dataclass(frozen=True)
class CitationLabel:
    number: int | None
    order: int
    repeated: bool

    @property
    def mark(self):
        return f"[{self.number}]" if self.number else ""

    @property
    def caption(self):
        if not self.number:
            return f"на позиции {self.order}"
        if self.repeated or self.number != self.order:
            return f"{self.mark} · позиция {self.order}"
        return self.mark

    @property
    def printed(self):
        if self.repeated:
            return self.caption
        return self.mark or f"{self.order}."


def labels(sources):
    """Две цитаты из одного окна поиска могут законно иметь общий номер."""
    numbers = [source_number(s.get("n")) if isinstance(s, dict) else None for s in sources]
    counts = Counter(numbers)
    return [CitationLabel(n, i, bool(n and counts[n] > 1)) for i, n in enumerate(numbers, 1)]


def _identity(source, ordinal, pool, revision):
    from .manual_review import _digest

    return _digest([revision, pool, ordinal, source])


def card_labels(sources, *, pool, revision):
    return [
        dict(
            mark=label.mark,
            repeated=label.repeated,
            caption=label.caption,
            key=_identity(source, i, pool, revision),
        )
        for i, (source, label) in enumerate(zip(sources, labels(sources), strict=True))
    ]


def check_request(answer, params, ordinal, *, found):
    """Новые карточки связывают действие с точной цитатой. Старые запросы сохраняют проверку редакции."""
    from .source_review import STALE, reference

    pool = "found" if found else "selected"
    if "n" in params or ("pool" in params and params["pool"] != pool):
        raise ValueError(STALE)
    if "citation_key" not in params and params.get("pool") != "selected":
        return
    if "lookup" in params or "book" in params or params.get("pool") != pool:
        raise ValueError(STALE)
    source, _, fallback = reference(answer, ordinal, found=found)
    if fallback != found or params.get("citation_key") != _identity(
        source, ordinal, pool, params.get("revision")
    ):
        raise ValueError(STALE)
