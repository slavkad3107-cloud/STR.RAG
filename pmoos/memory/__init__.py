"""Память экспертизы (Historical Expertise Memory) — обучение на прошлых проектах.

Главная цель пользователя: «обучение работе над ошибками и формирование ответов
на замечания», накопление знаний по 100–500 проектам. Оба ревью-ИИ независимо
назвали это самым полезным шагом (полезнее ещё одной LLM).

Как работает:
  • когда инженер ПРИНИМАЕТ/ПРАВИТ ответ (Модуль 4), пара «замечание → принятый
    ответ» попадает в общую базу data_root()/memory/expertise.jsonl;
  • при генерации новых ответов (Блок 1) система ищет ПОХОЖИЕ принятые замечания
    из прошлых проектов и подмешивает их в промпт как few-shot примеры (in-context
    learning) — это переиспользует удачные формулировки эксперта.

Поиск похожести — лексический (Jaccard по нормализованным токенам + бонус за
редкие доменные термины). Не требует GPU/эмбеддера, работает всегда; при желании
позже можно заменить на векторный поиск. База растёт сама по мере работы.
"""
from __future__ import annotations

import json
import re
import threading
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..core.filelock import file_lock
from ..file_revision import file_revision
from ..paths import data_root
from . import current as _current

_STOP = {
    "и", "в", "во", "на", "по", "с", "со", "к", "о", "об", "от", "до", "за", "для",
    "что", "как", "это", "при", "не", "ни", "или", "а", "но", "же", "бы", "ли",
    "раздел", "ответ", "замечание", "необходимо", "следует", "просьба", "прошу",
    "пункт", "также", "быть", "должен", "должна", "должно", "был", "была",
}


def _store_path() -> Path:
    d = data_root() / "memory"
    d.mkdir(parents=True, exist_ok=True)
    return d / "expertise.jsonl"


def _tokens(text: str) -> set[str]:
    toks = re.findall(r"[\wа-яё]+", (text or "").lower())
    return {t for t in toks if len(t) >= 4 and t not in _STOP}


# --- кэш записей KB (оптимизация) ------------------------------------------
# Раньше весь expertise.jsonl читался и токенизировался заново на КАЖДОЕ
# замечание (fewshot_block в цикле) — O(замечания × записи_KB), что становится
# квадратичным при цели 100–500 проектов. Теперь records и предвычисленные
# token-наборы кэшируются и перечитываются только при изменении файла.
_RECORDS_LOCK = threading.Lock()
_RECORDS_CACHE: dict[str, Any] = {"sig": object(), "records": [], "tokens": []}


def _file_sig(p: Path):
    try:
        return file_revision(p)
    except FileNotFoundError:
        return None


def _read_raw(*, strict=False) -> list[dict]:
    """Чтение записей напрямую с диска (без кэша) — для веток с перезаписью."""
    p = _store_path()
    if not p.exists():
        return []
    out = []
    with p.open("r", encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError
                out.append(row)
            except ValueError:
                if strict:
                    raise ValueError(f"Повреждена строка {i} памяти экспертизы. Файл оставлен без изменений.")
    return out


def _history() -> dict:
    """История и заготовки, без чтения проектов под общим замком."""
    p = _store_path()
    with _RECORDS_LOCK:
        sig = _file_sig(p)
        if _RECORDS_CACHE["sig"] != sig:
            history = _read_raw()
            grouped = defaultdict(list)
            pairs = []
            revoked = {(r.get("project"), str(r.get("number", ""))) for r in history
                       if r.get("retracted") and isinstance(r.get("project"), str)}
            for r in history:
                project = r.get("project", "")
                if not isinstance(project, str) or (project, str(r.get("number", ""))) in revoked:
                    continue
                try:
                    if not _active(r):
                        continue
                    pair = (_example(r), _tokens(r.get("remark", "")))
                except (ValueError, KeyError, TypeError, AttributeError, IndexError):
                    continue
                if _current.requires_review(r):
                    grouped[project].append(len(pairs))
                pairs.append(pair)
            _RECORDS_CACHE.update(sig=sig, history=history, pairs=pairs, grouped=grouped,
                                  hidden=None, checks={}, records=[], tokens=[])
        return _RECORDS_CACHE.copy()


def _snapshot() -> dict:
    """Фильтр до обоих поисков. Неизменные проекты не разбираем повторно."""
    state = _history()
    pairs = state["pairs"]
    hidden, checks = set(), {}
    for project, indices in state["grouped"].items():
        review = _current.review(project)
        last = state["checks"].get(project)
        if last and last[0] is review:
            excluded = last[1]
        else:
            excluded = {i for i in indices if not _eligible(pairs[i][0], review)}
        checks[project] = review, excluded
        hidden.update(excluded)
    with _RECORDS_LOCK:
        if (pairs is not _RECORDS_CACHE["pairs"] or state["sig"] != _RECORDS_CACHE["sig"]
                or state["sig"] != _file_sig(_store_path())):
            return dict(records=[], tokens=[])
        _RECORDS_CACHE["checks"] = checks
        if hidden != _RECORDS_CACHE["hidden"]:
            visible = [pair for i, pair in enumerate(pairs) if i not in hidden]
            _RECORDS_CACHE.update(hidden=hidden, records=[p[0] for p in visible],
                                  tokens=[p[1] for p in visible])
            _VEC_CACHE["sig"] = object()
        return _RECORDS_CACHE.copy()


def _eligible(row, review):
    return review.accepts(row) if review is not None else _current.legacy_pair(row)


def _confirmed(hits, records=None, *, retry=True):
    """После долгого ранжирования ещё раз проверяем только отобранные объекты."""
    if not hits:
        return []
    with _RECORDS_LOCK:
        visible = _RECORDS_CACHE["records"]
        sig = _RECORDS_CACHE["sig"]
    if (records is not None and records is not visible) or sig != _file_sig(_store_path()):
        # Отзыв одной записи мог произойти уже после сортировки. Даём шанс
        # остальным выбранным примерам, не повторяя расчёт сходства.
        if not retry:
            return []
        _load_cached()
        return _confirmed(hits, retry=False)
    result, checks = [], {}
    for row in hits:
        if records is None and {k: v for k, v in row.items() if k != "score"} not in visible:
            continue
        if _current.requires_review(row):
            project = row.get("project", "")
            if project not in checks:
                checks[project] = _current.review(project)
            if not _eligible(row, checks[project]):
                continue
        result.append(row)
    changed = {p for p, state in checks.items() if not _current.unchanged(p, state)}
    if changed:
        result = [r for r in result if r.get("project") not in changed or not _current.requires_review(r)]
    if _file_sig(_store_path()) == sig:
        return result
    return _confirmed(result, retry=False) if retry else []


def _load_cached() -> tuple[list[dict], list[set]]:
    """Готовые примеры и их токены. Списки используются также кэшем векторов."""
    snapshot = _snapshot()
    return snapshot["records"], snapshot["tokens"]


def _invalidate_cache() -> None:
    """Форсировать перечитывание кэша при следующем _load_cached.

    Страховка от грубой гранулярности mtime (FAT/exFAT/сетевые ФС): не полагаемся
    только на (mtime, size) — после записи в record_one явно сбрасываем сигнатуру."""
    with _RECORDS_LOCK:
        _RECORDS_CACHE["sig"] = object()
        _VEC_CACHE["sig"] = object()


# --- векторный поиск похожих замечаний (v0.21) -------------------------------
# Лексический Jaccard плохо ловит перефразированные замечания. Семантический
# поиск через bge-m3 (модель уже загружена ретривером М4, эмбеддинги идут через
# общий дисковый кэш — повторные прогоны почти бесплатны). Мягкая деградация:
# любая ошибка → прежний лексический путь.
_VEC_CACHE: dict[str, Any] = {"sig": object(), "vecs": None}


def _kb_vectors(records: list[dict], cfg=None):
    """Эмбеддинги замечаний базы; пересчёт только при изменении базы."""
    from ..config import load_config
    from ..index.embeddings import Embedder
    with _RECORDS_LOCK:
        sig = _RECORDS_CACHE["sig"]
        if (records is _RECORDS_CACHE["records"] and _VEC_CACHE["sig"] == sig
                and _VEC_CACHE["vecs"] is not None):
            return _VEC_CACHE["vecs"]
    emb = Embedder(cfg or load_config())
    vecs = emb.embed([r.get("remark", "") for r in records])  # нормированные
    with _RECORDS_LOCK:
        if records is _RECORDS_CACHE["records"] and sig == _RECORDS_CACHE["sig"]:
            _VEC_CACHE.update(sig=sig, vecs=vecs)
    return vecs


def _semantic_similar(remark_text: str, *, k: int, exclude_project: str | None,
                      min_sim: float, cfg=None) -> list[dict] | None:
    """Топ-k по косинусной близости bge-m3. None → семантика выключена."""
    if cfg is None:  # cfg передаётся сверху (similar_past) — без повторного чтения YAML
        from ..config import load_config
        cfg = load_config()
    if not cfg.get("memory.semantic", True):
        return None
    records, _ = _load_cached()
    if not records:
        return []
    from ..index.embeddings import Embedder
    vecs = _kb_vectors(records, cfg)
    qv = Embedder(cfg).embed([remark_text])[0]
    sims = vecs @ qv  # векторы нормированы → dot = cosine
    rt_low = (remark_text or "").strip().lower()
    scored: list[tuple[float, dict]] = []
    for r, s in zip(records, sims):
        if exclude_project and r.get("project") == exclude_project:
            continue
        if r.get("remark", "").strip().lower() == rt_low:
            continue
        if float(s) >= min_sim:
            scored.append((float(s), r))
    scored.sort(key=lambda t: t[0], reverse=True)
    out = []
    for score, r in scored[:k]:
        rr = dict(r)
        rr["score"] = round(score, 3)
        out.append(rr)
    # Решение могло измениться во время расчёта или сортировки.
    # В этом случае лексический поиск получит новую редакцию.
    confirmed = _confirmed(out, records)
    return confirmed if len(confirmed) == len(out) else None


def example_ready(row: dict) -> bool:
    """Готовность содержания для памяти и обучения, независимо от режима отбора."""
    from ..output.answer_pending import pending_reason
    from ..output.answers_table import has_prefix, source_warning
    from ..output.common import final_answer_text
    from ..pipeline.block1_answers import ready_state
    text = final_answer_text(row)
    if not text or has_prefix(text.upper()) or row.get("not_ready") or row.get("answer_overclaims"):
        return False
    if row.get("needs_ai") or row.get("flags_stale") or row.get("checks_failed") or row.get("error"):
        return False
    # У ранних ручных примеров нет поля sources. Проверяем явное отсутствие опоры.
    return not (source_warning(row) or pending_reason(row) or ready_state(row)["incomplete"])


def _reviewed_text(row: dict) -> str:
    """Связать сокращённый пример с проверенной редакцией без копирования томов в память."""
    from hashlib import sha256
    fields = [str(row.get(k, "")).strip() for k in ("number", "remark", "answer", "correction")]
    return sha256(json.dumps(fields, ensure_ascii=False).encode("utf-8")).hexdigest()


def _usable(row: dict) -> bool:
    if row.get("status", "accepted") not in ("accepted", "edited"):
        return False
    stamp = row.get("checked_text")
    if stamp and not any(k in row for k in ("edit_was", "edit_shall", "volume_edits", "user_answer", "sources")):
        # У этого формата нет текста тома, он проверен перед сокращением пары.
        from ..output.answer_pending import response_reason
        return bool(stamp == _reviewed_text(row) and not response_reason(row)
                    and not any(row.get(k) for k in ("error", "not_ready", "answer_overclaims", "needs_ai",
                                                     "flags_stale", "checks_failed", "source_issues")))
    return example_ready(row)


def _active(record: dict) -> bool:
    return not record.get("retracted") and not record.get("suspended") and _usable(record)


def _example(record: dict) -> dict:
    from ..output.common import final_answer_text
    result = dict(record, answer=final_answer_text(record))
    result.pop("score", None)  # Рейтинг выдачи не относится к сохранённому решению.
    return result


def kb_size() -> int:
    return len(_load_cached()[0])


def _iter_records() -> list[dict]:
    # обратная совместимость: отдаём кэшированные записи (только для чтения)
    return _load_cached()[0]


def _write_lock():
    return file_lock(_store_path().with_suffix(".jsonl.lock"), what="Память экспертизы")


def _save_records(records):
    """Пишется под общим замком для всех проектов и процессов."""
    from ..pipeline.block1_answers import _replace_atomic
    path = _store_path()
    tmp = path.with_suffix("." + uuid4().hex + ".tmp")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        _replace_atomic(tmp, path)
        _invalidate_cache()
    finally:
        tmp.unlink(missing_ok=True)


def _from_answer(a: dict) -> dict:
    from ..output.common import final_answer_text
    srcs = a.get("sources") or a.get("retrieved_sources") or []
    first = srcs[0] if isinstance(srcs, list) and srcs and isinstance(srcs[0], dict) else {}
    row = dict(number=str(a.get("number", "")), remark=a.get("remark", ""),
               answer=final_answer_text(a), correction=a.get("correction", ""),
               section=first.get("section", ""))
    if _usable(a):
        row["checked_text"] = _reviewed_text(row)
        row["decision_basis"] = _current.basis(a)
    return row


def _by_number(project, records):
    grouped = defaultdict(list)
    for r in records:
        if r.get("project") == project:
            grouped[str(r.get("number", ""))].append(r)
    return grouped


def _update(project, items, *, decisions=None, add=True, require_saved=False):
    """При синхронизации невошедшие в items номера из decisions остаются в истории.
    Только проверенное решение вправе снять приостановку, в том числе после перезапуска.
    """
    from ..output.common import final_answer_text
    prepared = {}
    for it in items:
        number = str(it.get("number", ""))
        if not _usable(it):
            prepared.pop(number, None)
            continue
        remark = (it.get("remark") or "").strip()
        answer = final_answer_text(it)
        if remark and answer:
            prepared[number] = dict(remark=remark, answer=answer,
                                    correction=it.get("correction", ""), section=it.get("section", ""),
                                    checked_text=_reviewed_text(dict(it, answer=answer)))
            if "decision_basis" in it:
                prepared[number]["decision_basis"] = it["decision_basis"]
            elif "sources" in it:
                prepared[number]["decision_basis"] = _current.basis(it)
    if not prepared and not decisions:
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    with _write_lock():
        # Повторный вызов после сохранения мог прийти уже от другого снимка.
        # Ручные пары без файла решений остаются автономными.
        review = _current.review(project) if project else None
        if require_saved and review is None:
            return 0
        for number, row in list(prepared.items()):
            if review is None:
                if decisions is None or add:
                    row.pop("decision_basis", None)
                    row["standalone"] = True
                continue
            actual = review.allowed.get(number)
            if not actual or not actual.matches(dict(row, number=number)):
                del prepared[number]
                continue
            row.update(decision_basis=actual.basis, books=actual.books)
        if not prepared and not decisions:
            return 0
        records = _read_raw(strict=True)
        changed = learned = 0
        for number, matches in _by_number(project, records).items():
            if number not in prepared and (decisions is None or number not in decisions):
                continue
            row = prepared.pop(number, None)
            # В старой памяти после одновременных записей бывают дубли.
            # Не удаляем историю и не обходим ручной отзыв через другую копию.
            r = next((entry for entry in matches if entry.get("retracted")), matches[0])
            if row is None and review and any(review.accepts(entry) for entry in matches):
                # Событие об отказе или старая сверка пришли после нового решения.
                continue
            if (row and (decisions is None or not add) and r.get("books") and row.get("books")
                    and r["books"] != row["books"] and r.get("decision_basis") == row.get("decision_basis")):
                # Тот же выбор цитаты не доказывает проверку нового файла.
                # Его можно связать заново только явным обучением по действующим ответам.
                continue
            if row is not None and review is None and decisions is not None and not add:
                # Сверка после исчезновения файла не превращает старый проект в ручную пару.
                if not (r.get("standalone") or _current.legacy_pair(r)):
                    continue
                row.pop("decision_basis", None)
                row["standalone"] = True
            for entry in matches:
                if (row is None or entry is not r) and not entry.get("suspended"):
                    entry.update(suspended=True, suspended_ts=now)
                    changed += 1
            if row is None:
                continue
            if row.get("standalone") and _current.requires_review(r) and not _current.legacy_pair(r):
                continue
            if decisions is None:
                # Поздняя запись старого снимка не должна отменять более новое решение.
                if r.get("suspended"):
                    continue
                if r.get("retracted"):
                    if r.get("answer") == row["answer"] or not row.get("standalone"):
                        continue
                    # Прежний порядок ручного внесения исправленного текста.
                    r.pop("retracted", None)
                    r.pop("retracted_ts", None)
            elif not add and not r.get("suspended") and all(r.get(k, "") == v for k, v in row.items()):
                continue
            r.pop("suspended", None)
            r.pop("suspended_ts", None)
            r.pop("standalone", None)
            r.update(row, ts=now)
            changed += 1
            learned += int(_active(r))
        if add:
            for number, row in prepared.items():
                records.append(dict(row, project=project, number=number, ts=now))
                changed += 1
                learned += 1
        if changed:
            _save_records(records)
        return learned if add else changed


def record_one(*, remark: str, answer: str, correction: str = "", section: str = "",
               project: str = "", number: str | int = "", decision: dict | None = None) -> bool:
    """Добавить одну пару (замечание→ответ) в базу. Дедуп по (project, number)."""
    from ..output.common import final_answer_text
    if decision is not None and (not _usable(decision) or final_answer_text(decision) != answer.strip()):
        return False
    if decision is not None:
        item = _from_answer(decision)
        if (str(item["number"]) == str(number) and str(item["remark"]).strip() == remark.strip()
                and item["correction"] == correction):
            return bool(_update(project, [dict(item, section=section)], require_saved=True))
        return False
    return bool(record_many(project, [dict(number=number, remark=remark, answer=answer,
                                           correction=correction, section=section)]))


def record_many(project: str, items: list[dict]) -> int:
    """Пакетное пополнение за одну запись. Для одинаковых номеров берём последнее исправление."""
    return _update(project, items)


def sync_decisions(project: str, previous: list[dict], current: list[dict]) -> int:
    """Сверить уже сохранённые примеры с решениями по номерам, включая исчезнувшие.
    Снятие согласования временно скрывает пример, не меняя ручной отзыв.
    Новые записи создаются отдельно при обучении или согласовании.
    """
    if not _store_path().exists():
        return 0
    from ..output.source_review import current_source_problems
    from ..pipeline.volumes import checks_failed

    with _write_lock():
        existing = _by_number(project, _history()["history"])
        if not existing:
            return 0
        prior = {str(a.get("number", "")): a for a in previous}
        counts = Counter(str(a.get("number", "")) for a in current)
        numbers = existing.keys() & (prior.keys() | counts.keys())
        candidates = []
        for a in current:
            number = str(a.get("number", ""))
            if number not in numbers:
                continue
            approved = (counts[number] == 1 and a.get("status") in ("accepted", "edited")
                        and _usable(a) and not checks_failed(a))
            if not approved:
                if all(r.get("suspended") for r in existing[number]):
                    numbers.discard(number)
            elif (a == prior.get(number) and len(existing[number]) == 1
                  and not existing[number][0].get("suspended")):
                numbers.discard(number)
            else:
                candidates.append(a)
        if not numbers:
            return 0
        problems = current_source_problems(project, candidates)
        valid = (_from_answer(a) for a in candidates if str(a.get("number", "")) not in problems)
        return _update(project, valid, decisions=numbers, add=False)


def record_accepted(project: str) -> int:
    """Обучить память и граф на одном и том же проверенном снимке ответов."""
    from ..pipeline.block1_answers import _ANSWERS_LOCK, load_answers
    from ..output.common import checked_answers
    with _ANSWERS_LOCK, _write_lock():
        stamp = _current.inputs(project)
        data = load_answers(project)
        rows = data.get("answers", [])
        numbers = {str(a.get("number", "")) for a in rows}
        try:
            if len(numbers) != len(rows):
                raise ValueError("Повторяющиеся номера замечаний. Проверьте ответы перед обучением.")
            accepted = [a for a in checked_answers(project, data, examples=True) if _usable(a)]
        except ValueError:
            sync_decisions(project, [], rows)
            raise
        if stamp != _current.inputs(project):
            return 0
        numbers.update(n for n, items in _by_number(project, _history()["history"]).items()
                       if any(_current.requires_review(item) for item in items))
        n = _update(project, map(_from_answer, accepted), decisions=numbers,
                    require_saved=stamp[1])
        if stamp != _current.inputs(project):
            return 0
        if accepted:
            try:
                from ..graph.knowledge import update_from_project
                update_from_project(project, answers=accepted)
            except Exception:  # noqa: BLE001 — граф знаний не обязателен для работы памяти
                pass
        return n


def retract(project: str, number: str | int) -> bool:
    """Отозвать запись памяти: пометить retracted, чтобы она больше НЕ подмешивалась
    как few-shot пример (аудитор: «неверный ответ, принятый в спешке, размножается»).
    Запись НЕ удаляется (аудит-след); тот же неизменённый ответ не вернётся при
    повторном record_accepted. Для возврата после согласования служит unretract()."""
    return _set_retracted(project, number, True)


def unretract(project: str, number: str | int) -> bool:
    """Вернуть отозванную запись в работу (ручная отмена отзыва)."""
    return _set_retracted(project, number, False)


def _set_retracted(project: str, number: str | int, value: bool) -> bool:
    with _write_lock():
        records = _read_raw(strict=True)
        changed = False
        for r in records:
            if (r.get("project") == project and str(r.get("number")) == str(number)
                    and bool(r.get("retracted")) != value):
                if value:
                    r["retracted"] = True
                    r["retracted_ts"] = datetime.now().isoformat(timespec="seconds")
                else:
                    r.pop("retracted", None)
                    r.pop("retracted_ts", None)
                changed = True
        if changed:
            _save_records(records)
        return changed


def list_kb(include_retracted: bool = True) -> list[dict]:
    """Записи для управления с независимыми признаками retracted и suspended.
    Новые — сверху (по ts). Возвращаемые dict — копии, мутировать безопасно."""
    out = [dict(r) for r in _read_raw()] if include_retracted else [dict(r) for r in _load_cached()[0]]
    out.sort(key=lambda r: r.get("ts", ""), reverse=True)
    return out


def similar_past(remark_text: str, *, k: int = 2, exclude_project: str | None = None,
                 min_score: float = 0.12, cfg=None) -> list[dict]:
    """Топ-k похожих принятых замечаний из прошлых проектов.

    Сначала семантический поиск (bge-m3, конфиг memory.semantic, порог
    memory.min_sim); при выключенной семантике или любой ошибке — прежний
    лексический Jaccard (работает без GPU/моделей)."""
    try:
        if cfg is None:  # cfg передаётся сверху (block1 в цикле по 75 замечаниям)
            from ..config import load_config
            cfg = load_config()
        min_sim = float(cfg.get("memory.min_sim", 0.45))
        sem = _semantic_similar(remark_text, k=k, exclude_project=exclude_project,
                                min_sim=min_sim, cfg=cfg)
        if sem is not None:
            return sem
    except Exception:  # noqa: BLE001
        pass  # мягкая деградация на лексический путь
    q = _tokens(remark_text)
    if not q:
        return []
    rt_low = (remark_text or "").strip().lower()
    records, tokens = _load_cached()  # токены замечаний предвычислены один раз
    scored: list[tuple[float, dict]] = []
    for r, d in zip(records, tokens):
        if exclude_project and r.get("project") == exclude_project:
            continue
        if r.get("remark", "").strip().lower() == rt_low:
            continue  # не подсказывать самим собой
        if not d:
            continue
        inter = q & d
        if not inter:
            continue
        jacc = len(inter) / len(q | d)
        if jacc >= min_score:
            scored.append((jacc, r))
    scored.sort(key=lambda t: t[0], reverse=True)
    out = []
    for score, r in scored[:k]:
        rr = dict(r)
        rr["score"] = round(score, 3)
        out.append(rr)
    # После отзыва согласования параллельным запросом пропускаем эту подсказку.
    return _confirmed(out, records)


def fewshot_block(remark_text: str, *, k: int = 2, exclude_project: str | None = None,
                  max_answer_chars: int = 500, cfg=None) -> str:
    """Сформировать текст few-shot примеров для промпта. Пусто, если нет похожих."""
    ex = similar_past(remark_text, k=k, exclude_project=exclude_project, cfg=cfg)
    if not ex:
        return ""
    # Между ранжированием и включением в запрос решение ещё может быть отозвано.
    ex = _confirmed(ex)
    if not ex:
        return ""
    lines = ["ПРИМЕРЫ ПРИНЯТЫХ ОТВЕТОВ ПО ПОХОЖИМ ЗАМЕЧАНИЯМ (из прошлых проектов, "
             "используй как образец стиля и подхода, но опирайся на данные ТЕКУЩЕГО проекта):"]
    for i, r in enumerate(ex, 1):
        ans = r.get("answer", "")[:max_answer_chars]
        lines.append(f"[Пример {i}] Замечание: {r.get('remark','')[:300]}\n"
                     f"Принятый ответ: {ans}")
    return "\n".join(lines)
