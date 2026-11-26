# -*- coding: utf-8 -*-
"""Сверка перед «♻ Переиндексировать заново» (v0.63, круг 2, замечание R-D63-01).

С v0.63 стирание базы объекта настоящее. Исходные файлы после успешной индексации программа по умолчанию удаляет
(`storage.keep_sources: false`), поэтому после стирания в поиске остаётся только то, что сейчас лежит в загрузках.
Раньше от потери спасала сама ошибка D-14 (база не стиралась). Правило:

* все документы базы есть в загрузках — стирать и индексировать, как раньше;
* хотя бы одного нет — НЕ стирать, пока пользователь явно не подтвердит именно этот перечень потерь (подпись перечня);
* сверка не удалась (не прочитан реестр или база) — не стирать, сказать причину.

Сомнение толкуется в сторону «не стирать, спросить»: документ считается присутствующим, только если в загрузках есть
файл с тем же относительным путём, тем же именем (без учёта регистра и вида записи букв), его перевод из
.doc/.rtf/.odt («X (из doc).docx» для «X.doc») либо файл с тем же содержимым (sha256 из реестра). Одноимённые файлы
из РАЗНЫХ папок — разные документы (имя без пути сравнивается, только если папка та же или одна из сторон лежит в
корне). Один файл загрузок покрывает один документ базы; пустой файл (0 байт) документ не покрывает.
"""
from __future__ import annotations

import hashlib
import json
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable

# «X (из doc).docx» — перевод исходника при загрузке; те же форматы, что переводит загрузка (uploads.CONVERTIBLE)
_DERIVED_FROM = ("doc", "rtf", "odt", "docm", "dot", "dotx")
SHOW_NAMES = 10
EMPTY_UPLOADS = ("Переиндексация не начата: в загрузках нет файлов — переиндексировать нечего, база не тронута. "
                 "Сначала загрузите исходные файлы документов (вкладка ЗАГРУЗКА).")


class GuardError(RuntimeError):
    """Сверку выполнить не удалось — стирать нельзя; текст говорит, что именно не прочитано."""


def norm_rel(name) -> str:
    """Относительный путь документа для сверки: «/» вместо «\\», единый вид букв (NFC), без регистра, пробелы сжаты."""
    s = unicodedata.normalize("NFC", str(name or "")).replace("\\", "/").casefold()
    return "/".join(" ".join(part.split()) for part in s.split("/") if part.strip())


def norm_name(name) -> str:
    """Только имя файла (без папок) в том же виде."""
    rel = norm_rel(name)
    return PurePosixPath(rel).name if rel else ""


def _folder(name) -> str:
    """Папка документа внутри загрузок в виде для сверки («» — файл лежит в корне)."""
    rel = norm_rel(name)
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def name_keys(name) -> set:
    """Имена, под которыми документ считается тем же: само имя; у перевода «X (из doc).docx» — ещё «X.doc»."""
    n = norm_name(name)
    keys = {n} if n else set()
    if n.endswith(").docx"):
        i = n.rfind(" (из ")
        if i > 0:
            ext = n[i + len(" (из "):-len(").docx")]
            if ext in _DERIVED_FROM:
                keys.add(f"{n[:i]}.{ext}")
    return keys


def indexed_docs(state: dict) -> dict:
    """Документы объекта, попавшие в базу, по реестру индексации: {относительный путь: sha256 исходника или ''}."""
    out = {}
    for rel, fi in ((state or {}).get("files") or {}).items():
        if isinstance(fi, dict) and fi.get("status") == "done" and int(fi.get("chunks") or 0) > 0:
            out[str(rel)] = str(fi.get("raw_sha") or "")
    return out


def read_state_strict(project: str) -> dict:
    """index_state.json объекта; файла нет — {} (объект не индексировался); не читается — GuardError."""
    from ..paths import project_paths
    p = project_paths(project)["index_state"]
    if not p.exists():
        return {}
    last: Exception | None = None
    for _ in range(4):                          # в миг замены файла Windows отвечает читателю отказом — повторить
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(st, dict):
                raise ValueError("в файле не словарь")
            return st
        except (OSError, ValueError) as e:
            last = e
            import time
            time.sleep(0.15)
    raise GuardError(f"не прочитан реестр проиндексированных файлов объекта (index_state.json: "
                     f"{type(last).__name__}) — без него нельзя понять, какие документы пропадут")


def compare(base_docs: dict, upload_files: Iterable, *, sha_of: "Callable | None" = None) -> dict:
    """Сверка документов базы с файлами загрузок.

    base_docs — {относительный путь документа в базе: sha256 исходника или ''}; upload_files — пары
    (относительный путь, размер в байтах) либо просто пути (размер тогда не проверяется); sha_of(путь) — sha256 файла
    загрузок (вызывается только для документов, не найденных по имени).
    → {"in_base", "in_uploads", "lost": [пути документов базы, которых нет в загрузках], "sig": подпись перечня}."""
    ups = []
    for u in upload_files:
        rel, size = (u if isinstance(u, (tuple, list)) else (u, None))
        if size is not None and int(size) <= 0:
            continue                            # пустой файл документ не заменит
        ups.append(str(rel))
    docs = sorted(str(d) for d in base_docs)
    free = {i: u for i, u in enumerate(ups)}    # файл загрузок покрывает один документ базы
    lost = []
    # 1) тот же относительный путь
    by_rel = {}
    for i, u in free.items():
        by_rel.setdefault(norm_rel(u), []).append(i)
    rest = []
    for d in docs:
        hit = by_rel.get(norm_rel(d)) or []
        if hit:
            free.pop(hit.pop(0), None)
        else:
            rest.append(d)
    # 2) то же имя файла (или перевод «X (из doc).docx» для «X.doc»).
    # Круг 3 (R2-02): имя без пути сравнивается, только если папка та же либо одна из сторон лежит в корне (файл,
    # загруженный отдельно). «ПОС/ПЗ.pdf» и «ООС/ПЗ.pdf» — разные документы: сомнение — «спросить»
    rest2 = []
    for d in rest:
        dk = name_keys(d)
        df = _folder(d)
        i = next((i for i, u in free.items()
                  if dk & name_keys(u) and (not df or not _folder(u) or df == _folder(u))), None)
        if i is None:
            rest2.append(d)
        else:
            free.pop(i)
    # 3) то же содержимое (sha256 исходника из реестра)
    sha_cache = {}
    for d in rest2:
        want = str(base_docs.get(d) or "") if isinstance(base_docs, dict) else ""
        i = None
        if want and sha_of is not None:
            for j, u in free.items():
                if j not in sha_cache:
                    try:
                        sha_cache[j] = str(sha_of(u) or "")
                    except Exception:  # noqa: BLE001 — не прочитался: не считаем совпавшим
                        sha_cache[j] = ""
                if sha_cache[j] == want:
                    i = j
                    break
        if i is None:
            lost.append(d)
        else:
            free.pop(i)
    sig = hashlib.sha1("\n".join(sorted(norm_rel(x) for x in lost)).encode("utf-8")).hexdigest()[:12] if lost else ""
    return {"in_base": len(docs), "in_uploads": len(ups), "lost": lost, "sig": sig}


def _plural(n: int, one: str, few: str, many: str) -> str:
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def message(blk: dict) -> str:
    """Текст отказа для страницы и состояния индексации (числа и имена, до SHOW_NAMES имён)."""
    lost = [PurePosixPath(str(x).replace("\\", "/")).name or str(x) for x in (blk.get("lost") or [])]
    n, m, k = int(blk.get("in_base") or 0), int(blk.get("in_uploads") or 0), len(lost)
    names = ", ".join(f"«{x}»" for x in lost[:SHOW_NAMES]) + (f" и ещё {k - SHOW_NAMES}" if k > SHOW_NAMES else "")
    return (f"В базе {n} {_plural(n, 'документ', 'документа', 'документов')}, в загрузках {m} "
            f"{_plural(m, 'файл', 'файла', 'файлов')}. После переиндексации из поиска "
            f"{_plural(k, 'пропадёт', 'пропадут', 'пропадут')} {k}: {names}. Загрузите эти файлы снова (вкладка "
            f"ЗАГРУЗКА) — или подтвердите, что они больше не нужны. База пока не тронута.")


def upload_listing(project: str) -> list:
    """Файлы загрузок, которые возьмёт индексация: [(относительный путь, размер)]."""
    from ..paths import project_paths
    from .indexer import _iter_source_files
    up = project_paths(project)["uploads"]
    out = []
    if up.exists():
        for f in _iter_source_files(up):
            try:
                out.append((str(f.relative_to(up)), f.stat().st_size))
            except OSError:
                continue                        # файл исчез или не читается — документ он не покроет
    return out


def check(project: str, *, base_files: "Iterable | None" = None, state: "dict | None" = None) -> dict:
    """Полная сверка для объекта. state — реестр индексации (None — прочитать строго); base_files — пути документов,
    фактически лежащих в базе поиска (None — базу не открывали: сверка только по реестру).
    Не удалось прочитать реестр — GuardError."""
    from ..paths import project_paths
    from .indexer import _file_sha256
    st = read_state_strict(project) if state is None else state
    docs = indexed_docs(st)
    for f in (base_files or ()):
        docs.setdefault(str(f), "")
    up = project_paths(project)["uploads"]
    res = compare(docs, upload_listing(project), sha_of=lambda rel: _file_sha256(Path(up) / rel))
    res["checked_base"] = base_files is not None
    return res
