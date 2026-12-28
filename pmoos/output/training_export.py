"""Экспорт обучающих троек (Anchor / Positive / Negative) — запрос пользователя.

Опционально для дообучения эмбеддера (contrastive learning) в будущем:
  Anchor   — текст замечания;
  Positive — чанк ПД, где реально найден ответ (топ-источник принятого ответа);
  Negative — похожий по словам, но нерелевантный чанк (источник ДРУГОГО замечания).

Также копит общий датасет по всем проектам в data_root()/training/ для будущей
системы автонаписания разделов. Формат — JSONL (по одной тройке на строку).
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..paths import project_paths, data_root


def _answers(project: str) -> dict:
    from ..pipeline.block1_answers import load_answers
    return load_answers(project)


def _best_snippet(ans: dict) -> str:
    srcs = ans.get("sources") or []
    if not srcs:
        return ""
    # самый релевантный источник (первый — наибольший score)
    return (srcs[0].get("snippet") or "").strip()


def build_triples(project: str, *, accepted_only: bool = True) -> list[dict]:
    from ..memory import example_ready
    data = _answers(project)
    answers = data.get("answers", [])
    if accepted_only:
        from .common import checked_answers
        pool = checked_answers(project, data, examples=True)
    else:
        from .source_review import current_source_problems
        blocked = current_source_problems(project, answers)
        pool = [a for a in answers if a.get("sources") and str(a.get("number", "")) not in blocked]

    # Исключить до поиска отрицательного примера, в том числе в предварительной выборке.
    pool = [a for a in pool if example_ready(a)]
    triples: list[dict] = []
    n = len(pool)
    for i, a in enumerate(pool):
        anchor = (a.get("remark") or "").strip()
        positive = _best_snippet(a)
        if not anchor or not positive:
            continue
        # hard negative: топ-источник другого замечания, НЕ входящий в файлы
        # текущих источников (находка аудита: my_files вычислялся, но фильтр не
        # применялся — негативом мог стать сниппет из того же документа)
        my_files = {s.get("file") for s in (a.get("sources") or [])}
        negative = ""
        for j in range(1, n):
            other = pool[(i + j) % n]
            ofile = ((other.get("sources") or [{}])[0]).get("file")
            neg = _best_snippet(other)
            if neg and neg != positive and (not ofile or ofile not in my_files):
                negative = neg
                break
        triples.append({
            "anchor": anchor,
            "positive": positive,
            "negative": negative,
            "project": project,
            "remark_number": a.get("number"),
            "section": (a.get("sources") or [{}])[0].get("section", ""),
        })
    return triples


def export_triples(project: str, *, accepted_only: bool = True,
                   also_global: bool = True) -> dict[str, Path | int]:
    """Записать тройки в out/training_triples.jsonl (+ в общий датасет). 
    Возвращает {'path':…, 'count':N, 'global':…}."""
    from ..pipeline.block1_answers import _ANSWERS_LOCK
    with _ANSWERS_LOCK:
        from copy import deepcopy
        snapshot = deepcopy(_answers(project).get("answers", []))
        triples = build_triples(project, accepted_only=accepted_only)
        return _publish(project, triples, snapshot, accepted_only, also_global)


def _publish(project, triples, snapshot, accepted_only, also_global):
    out_dir = project_paths(project)["out"]
    out_dir.mkdir(parents=True, exist_ok=True)
    from .docx_writer import _atomic_save
    path = out_dir / ("training_triples.jsonl" if accepted_only else "training_triples_preview.jsonl")
    def write(tmp):
        with tmp.open("w", encoding="utf-8") as f:
            for t in triples:
                f.write(json.dumps(t, ensure_ascii=False) + "\n")
        current = _answers(project)
        if current.get("answers", []) != snapshot:
            raise ValueError("Ответы изменились. Сформируйте обучающие примеры заново.")
        if accepted_only:
            from .common import checked_answers
            checked_answers(project, current, examples=True)
    _atomic_save(path, write)

    result: dict[str, Path | int] = {"path": path, "count": len(triples)}

    if accepted_only and also_global and triples:
        gdir = data_root() / "training"
        gdir.mkdir(parents=True, exist_ok=True)
        gpath = gdir / "triples_all.jsonl"
        stamp = datetime.now().isoformat(timespec="seconds")
        with gpath.open("a", encoding="utf-8") as f:
            for t in triples:
                t = dict(t, exported_at=stamp)
                f.write(json.dumps(t, ensure_ascii=False) + "\n")
        result["global"] = gpath
    return result
