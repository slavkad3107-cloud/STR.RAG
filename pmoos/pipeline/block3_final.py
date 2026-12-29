"""Блок 3 (МОДУЛЬ 4): окончательная проверка раздела ПМООС в целом.

Смотрит на совокупность ответов/правок и оценивает готовность раздела к
прохождению экспертизы: все ли замечания закрыты, нет ли межразделовых
противоречий, нет ли отменённых нормативов, полнота состава по ПП-87.

Выдаёт итоговый чек-лист рисков и сводку для пользователя.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import Config, load_config
from ..paths import project_paths
from ..core.ai_providers import chat_json
from ..normatives.engine import answer_text, check_text
from ..ingest.inventory import load_inventory
from ..ingest.sections import LEGACY_SCHEME, missing_sections, required_sections, section_scheme
from ..index.indexer import read_state
from .block1_answers import load_answers
from .consistency import extract_entities

_SYS = (
    "Ты — председатель экспертной комиссии по разделу ПМООС/ООС. Проводишь "
    "финальную проверку готовности раздела к государственной экспертизе по "
    "совокупности подготовленных ответов на замечания. Оцениваешь полноту, "
    "непротиворечивость и нормативную обоснованность. Отвечай строго и по делу."
)

_USER = (
    "Подготовлены ответы на {n} замечаний к разделу ПМООС. Ниже — краткие "
    "сводки по каждому (номер, суть правки, уверенность, недостающие данные):\n\n"
    "{digest}\n\n"
    "СВОДНАЯ АВТО-ПРОВЕРКА НОРМАТИВОВ: {norm}\n"
    "ПОТЕНЦИАЛЬНЫЕ ПРОТИВОРЕЧИЯ СУЩНОСТЕЙ: {contra}\n\n"
    "Верни СТРОГО JSON:\n"
    "{{\n"
    '  "ready": "yes|with_conditions|no",\n'
    '  "summary": "итоговое заключение 3-6 предложений",\n'
    '  "open_issues": ["оставшиеся вопросы/риски"],\n'
    '  "cross_section": "межразделовые несоответствия (или пусто)",\n'
    '  "recommendations": ["приоритетные действия перед сдачей"]\n'
    "}}\nТолько JSON."
)


def _digest(answers: list[dict], limit_chars: int = 220) -> str:
    rows = []
    for a in answers:
        from ..answer_fields import answer_value
        corr = (a.get("correction") or answer_value(a))[:limit_chars]
        rows.append(f"№{a['number']} [{a.get('confidence','?')}]: {corr}"
                    + (f" | не хватает: {a['missing_data']}" if a.get("missing_data") else ""))
    return "\n".join(rows)


def _global_entity_contradictions(answers: list[dict]) -> list[str]:
    """Грубая проверка: одна и та же величина с разными значениями в разных ответах."""
    import re
    val_map: dict[str, set[str]] = {}
    issues = []
    for a in answers:
        # or "": в старых answers.json (до v0.26) поля могли быть null — как в block2
        from ..answer_fields import answer_value
        text = answer_value(a) + " " + (a.get("correction") or "")
        for m in re.finditer(r"(\d+[.,]?\d*)\s*(г/с|т/год|дБА|мг/м3|мг/м³|м3/сут|га)", text, re.I):
            unit = m.group(2).lower()
            val = m.group(1).replace(",", ".")
            val_map.setdefault(unit, set()).add(val)
    for unit, vals in val_map.items():
        if len(vals) > 3:  # много разных значений одной величины — повод присмотреться
            issues.append(f"Единица «{unit}»: встречается {len(vals)} разных значений в ответах — проверить согласованность.")
    return issues


def run_block3(project: str, cfg: Config | None = None, *, object_type: str | None = None) -> dict[str, Any]:
    cfg = cfg or load_config()
    state = read_state(project)
    inv = load_inventory(project) or {}
    scheme = section_scheme(state, inv)
    object_type = object_type or state.get("object_type") or inv.get("object_type") or cfg.get("object_type", "площадной")
    data = load_answers(project)
    if not data:
        raise FileNotFoundError("Нет результатов Блока 1.")
    answers = [a for a in data.get("answers", [])
               if a.get("status") in ("accepted", "edited", "proposed")]
    if not answers:
        raise ValueError("Нет принятых ответов для финальной проверки.")

    # сводная проверка нормативов по всем ответам
    all_text = "\n—\n".join(answer_text(a) for a in answers)
    norm = check_text(all_text)
    findings = [p["recommendation"] for p in norm["problems"]]
    if norm["unknown"]:
        findings.append("Сверьте вручную ссылки вне реестра — " + ", ".join(norm["unknown"]))
    norm_summary = "\n".join(findings) or (
        "По внутреннему реестру замечаний нет." if norm["found"] else "Нормативные ссылки не распознаны.")
    contra = _global_entity_contradictions(answers)

    msg = [
        {"role": "system", "content": _SYS},
        {"role": "user", "content": _USER.format(
            n=len(answers), digest=_digest(answers),
            norm=norm_summary, contra=("; ".join(contra) or "не выявлено"))},
    ]
    try:
        verdict = chat_json(cfg, msg, expect="object", module="module4", role="review")
    except Exception as e:  # noqa: BLE001
        verdict = {"ready": "", "summary": f"(ИИ недоступен: {e})",
                   "open_issues": [], "recommendations": []}
    verdict = verdict or {}
    if findings:
        # Ответ модели не отменяет обнаруженные локально проблемы.
        if str(verdict.get("ready")).strip().lower() == "yes":
            verdict["ready"] = "with_conditions"
        issues = verdict.get("open_issues") or []
        if not isinstance(issues, list):
            issues = [str(issues)]
        verdict["open_issues"] = issues + [f for f in findings if f not in issues]

    # полнота состава ПД (по инвентаризации) — какие обязательные разделы отсутствуют
    missing = _missing_sections(project, object_type, state=state, inv=inv)

    # КОНКРЕТНЫЙ реестр пробелов вместо общей фразы «не хватает исходных данных»
    # (жалоба пользователя: «надо точнее — чего не хватает, в каких разделах и
    # что необходимо дать»). Считается детерминированно из ответов, не из ИИ.
    try:
        from ..output.gaps import collect_gaps, summary_text
        gaps = collect_gaps(project, answers=data.get("answers", []))
        gaps_summary = summary_text(project, gaps)
    except Exception as e:  # noqa: BLE001
        gaps, gaps_summary = {"rows": [], "by_kind": {}}, f"(ведомость не собрана: {e})"

    out = {
        "project": project, "block": 3, "object_type": object_type,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "remarks_total": len(data.get("answers", [])),
        "remarks_accepted": sum(1 for a in data.get("answers", []) if a.get("status") in ("accepted", "edited")),
        "ready": verdict.get("ready", ""),
        "summary": verdict.get("summary", ""),
        "open_issues": verdict.get("open_issues", []),
        "cross_section": verdict.get("cross_section", ""),
        "recommendations": verdict.get("recommendations", []),
        "normatives": norm,
        "entity_contradictions": contra,
        "missing_required_sections": missing,
        "section_scheme": scheme,
        "section_scope": ("Использована нумерация прежней версии программы. Сверьте состав по заданию и применимой редакции ПП №87."
                          if scheme == LEGACY_SCHEME else
                          "Базовый перечень для строительства по ПП №87. Для реконструкции и капремонта сверьте состав по заданию."),
        "sections_conditional": {s["code"]: s["condition"] for s in required_sections(object_type, scheme=scheme)
                                 if s.get("condition")},
        # ведомость пробелов: по типам, с номерами замечаний и томами
        "gaps_summary": gaps_summary,
        "gaps_by_kind": {k: sorted({i["number"] for i in v},
                                   key=lambda s: (len(s), s))
                         for k, v in (gaps.get("by_kind") or {}).items()},
        "gaps_rows": gaps.get("rows", []),
        "gaps_tasks": gaps.get("tasks", []),
    }
    _save(project, out)
    return out


def _missing_sections(project: str, object_type: str, *, state=None, inv=None) -> list[dict]:
    state = read_state(project) if state is None else state
    inv = (load_inventory(project) or {}) if inv is None else inv
    catalog = required_sections(object_type, scheme=section_scheme(state, inv))
    # В штатном интерфейсе inventory.json может содержать только тип и
    # организацию. Тогда читаем разделы из реестра обработанных документов.
    files = state.get("files") or {}
    overrides = inv.get("overrides") or {}
    present = {overrides.get(rel) or entry.get("section") for rel, entry in files.items()
               if isinstance(entry, dict) and entry.get("status") == "done"}
    if not files:
        present = {i.get("section") for i in inv.get("files", []) if isinstance(i, dict)}
    return [{"code": s["code"], "name": s["name"]} for s in missing_sections(catalog, present)]


def _path(project: str) -> Path:
    return project_paths(project)["root"] / "block3_final.json"


def _save(project: str, data: dict) -> Path:
    p = _path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_block3(project: str) -> dict[str, Any]:
    p = _path(project)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
