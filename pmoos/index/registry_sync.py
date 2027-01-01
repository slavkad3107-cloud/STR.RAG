# -*- coding: utf-8 -*-
"""Список документов объекта (реестр индексации, index_state.json) и то, что действительно лежит в базе поиска.

v0.63, круг 3, замечание допроверки R2-01. Реестр и база могут разойтись:

* объект загружен из zip (базы в zip нет), а база приехала отдельно — раньше или позже;
* файл реестра повреждён (обрезан) и начат заново.

Правило одно: реестр приводится к тому, что ДЕЙСТВИТЕЛЬНО лежит в базе. Сведения о документе (раздел, версия,
отпечаток исходника) берутся из прежнего реестра, если документ там был; иначе — из самой базы (поле section точек).
Документы прежнего реестра, которых в базе нет, в реестр не возвращаются — о них говорится прямо, как и о лишних
документах и о другом числе фрагментов: не «готово N/N» по старому списку, а честное расхождение.
"""
from __future__ import annotations

from pathlib import PurePosixPath

from ..ingest import workbook
from .reindex_guard import SHOW_NAMES, _plural, norm_rel

_KEEP = ("files", "done_files", "total_files", "total_chunks", "done_chunks", "status", "message")


def base_documents(store, project: str) -> dict:
    """Документы объекта в базе поиска: {относительный путь: {"chunks": число точек, "section": код раздела,
    "doc_sha": отпечаток}}. Коллекции нет — {}."""
    from .vectorstore import collection_name
    c = store.client()
    name = collection_name(project)
    if name not in {col.name for col in c.get_collections().collections}:
        return {}
    docs: dict = {}
    offset = None
    while True:
        points, offset = c.scroll(collection_name=name, with_payload=["file", "section", "doc_sha", "raw_sha", "excel_rule"],
                                  with_vectors=False, limit=1000, offset=offset)
        for p in points:
            pl = p.payload or {}
            f = pl.get("file")
            if not f:
                continue
            d = docs.setdefault(str(f), {"chunks": 0})
            if str(f).lower().endswith(workbook.EXTENSIONS):
                if workbook.outdated(f, pl):
                    d["excel_rule"] = ""
                else:
                    d.setdefault("excel_rule", workbook.RULE)
            for key in ("section", "doc_sha", "raw_sha"):
                value = str(pl.get(key) or "")
                if d.setdefault(key, value) != value:
                    d["mixed"] = True
            d["chunks"] += 1
        if offset is None:
            break
    return docs


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def edition_problem(expected, actual):
    """Сравниваем отдельно байты исходника и извлечённый текст каждой редакции."""
    if actual.get("mixed"):
        return "mixed"
    if not expected:
        return ""
    for key in ("raw_sha", "doc_sha"):
        a, b = expected.get(key), actual.get(key)
        if a and b and a != b:
            return "different"
    if not all(_digest(side.get(key)) for side in (expected, actual) for key in ("raw_sha", "doc_sha")):
        return "unknown"
    return ""


def edition_notice(problems):
    parts = []
    for key, label in (("different", "Разные редакции файлов"),
                       ("mixed", "Фрагменты разных редакций или с неполными отметками"),
                       ("unknown", "Нельзя подтвердить редакцию по старым данным")):
        names = [name for name, why in problems.items() if why == key]
        if names:
            parts.append(f"{label} — {_names(names)}.")
    return " ".join(parts + ["Поиск приостановлен. Исходники сохранены. Сверьте резервные копии проекта и базы "
                             "поиска. Перед полной переиндексацией проверьте наличие всех исходников."])


def pause_editions(state, problems):
    state.update(status="paused", pid=0, current_file="", edition_conflict=problems,
                 message=edition_notice(problems))


def check_search(project):
    """Не выдавать из памяти, BM25 или векторного поиска результаты смешанной базы."""
    from .reindex_guard import read_state_strict
    state = read_state_strict(project)
    if state.get("edition_conflict"):
        raise ValueError(edition_notice(state["edition_conflict"]))
    if pending(state):
        raise ValueError("Дождитесь сверки перенесённой базы поиска со списком документов.")
    old = workbook.old_books(state)
    if old:
        raise ValueError(workbook.update_notice(old))
    from ..data.indicator_sources import check_uploads
    check_uploads(project, state)
    legacy_signatures(project, state)
    return state


def edition_key(state):
    """Отдельно от метки файла BM25. Сам реестр тоже можно заменить."""
    return tuple(sorted((n, r.get("chunks"), r.get("doc_sha"), r.get("raw_sha"), r.get("excel_rule"))
                        for n, r in (state.get("files") or {}).items() if _done(r)))


def matching_points(state, payloads, *, complete=False):
    """Поиск и локальный кэш не должны подмешивать фрагменты другой редакции."""
    from collections import Counter
    files = state.get("files") or {}
    if not files:
        return all(not str(p.get("file")).lower().endswith(workbook.EXTENSIONS) for p in payloads)
    seen = Counter()
    for payload in payloads:
        name = payload.get("file")
        info = files.get(name)
        if not info or info.get("status") != "done":
            return False
        if workbook.outdated(name, info) or workbook.outdated(name, payload):
            return False
        for key in ("doc_sha", "raw_sha"):
            wanted = info.get(key)
            value = payload.get(key)
            if value and wanted and value != wanted:
                return False
            if key == "doc_sha" and wanted and not value:
                return False
        if not any(_digest(info.get(key)) and payload.get(key) == info[key]
                   for key in ("doc_sha", "raw_sha")):
            return False
        seen[name] += 1
    return not complete or seen == {n: row["chunks"] for n, row in files.items() if _done(row)}


def text_only_match(entry, doc):
    return bool(entry and not doc.get("raw_sha") and not doc.get("mixed")
                and _digest(doc.get("doc_sha")) and doc["doc_sha"] == entry.get("doc_sha"))


def find_conflicts(files, docs, *, strict=False):
    """После импорта обе стороны должны подтвердить именно одну редакцию."""
    result = {}
    for rel, info in docs.items():
        old = _find(files, rel)
        problem = edition_problem(old if _done(old) else None, info)
        if (problem == "unknown" and text_only_match(old, info) and _digest(old.get("raw_sha"))):
            continue
        if problem and (problem != "unknown" or strict):
            result[rel] = problem
    return result


def legacy_signatures(project, state):
    """Старые подписи текста записывались без подпапки. Не выбирать между тёзками."""
    from ..versioning.versions import load_content_sigs
    from collections import Counter
    groups = [state.get("files"), (state.get("zip_registry") or {}).get("files")]
    names = {norm_rel(n) for files in groups if isinstance(files, dict) for n in files}
    counts = Counter(n.rsplit("/", 1)[-1].casefold() for n in names)
    if not any(_done(row) and not row.get("doc_sha") for files in groups
               if isinstance(files, dict) for row in files.values()):
        return
    sigs = load_content_sigs(project)
    if not isinstance(sigs, dict):
        return
    for files in groups:
        if not isinstance(files, dict):
            continue
        for name, row in files.items():
            short = name.replace("\\", "/").rsplit("/", 1)[-1]
            if not _done(row) or row.get("doc_sha") or counts[short.casefold()] != 1:
                continue
            sig = sigs.get(short)
            if (isinstance(sig, dict) and _digest(sig.get("doc_sha"))
                    and sig.get("sha256", sig["doc_sha"]) == sig["doc_sha"]):
                row["doc_sha"] = sig["doc_sha"]


def snapshot(state: dict) -> dict:
    """Что сохранить из реестра, пришедшего в zip, до сверки с базой."""
    return {k: state.get(k) for k in _KEEP}


def pending(state: dict) -> bool:
    """Реестр ждёт сверки с базой: загружен из zip или восстановлен после повреждения файла."""
    return isinstance((state or {}).get("zip_registry"), dict) or bool((state or {}).get("registry_lost"))


def _done(e) -> bool:
    return isinstance(e, dict) and e.get("status") == "done" and int(e.get("chunks") or 0) > 0


def _find(files: dict, rel: str):
    e = files.get(rel)
    if e is not None:
        return e
    key = norm_rel(rel)
    for k, v in files.items():
        if norm_rel(k) == key:
            return v
    return None


def reconcile(state: dict, base_docs: dict) -> dict:
    """Привести реестр в state к документам базы (state меняется на месте, отметки ожидания снимаются).
    → отчёт {"in_base", "in_list", "confirmed", "missing", "extra", "changed", "clean", "message"}."""
    saved = state.get("zip_registry") if isinstance(state.get("zip_registry"), dict) else {}
    zfiles = saved.get("files") if isinstance(saved.get("files"), dict) else {}
    cur = state.get("files") if isinstance(state.get("files"), dict) else {}
    lost_copy = str(state.get("registry_lost") or "")
    listed = {}                                 # документы прежнего списка («done»), по виду для сверки
    for src in (cur, zfiles):
        for rel, e in src.items():
            if _done(e):
                listed.setdefault(norm_rel(rel), rel)
    new_files: dict = {}
    confirmed, extra, changed = [], [], []
    conflicts = {}
    text_only = []
    for rel in sorted(base_docs):
        info = base_docs[rel]
        ent = None
        for src in (cur, zfiles):               # свежая запись своей индексации важнее записи из zip
            e = _find(src, rel)
            if _done(e):
                ent = dict(e)
                break
        # Документы старой базы могут не иметь отпечатка исходных байтов.
        # При реальном импорте это не позволяет связать их с данными архива.
        issue = edition_problem(ent, info)
        if issue == "unknown" and text_only_match(ent, info):
            text_only.append(rel)
            issue = ""
        if issue and ("doc_sha" in info or "raw_sha" in info or info.get("mixed")):
            conflicts[rel] = issue
            new_files[rel] = ent or dict(status="done", chunks=info["chunks"], section=info.get("section"))
            continue
        if ent is None:
            ent = {"status": "done", "section": info.get("section") or "UNKNOWN", "version": "",
                   "note": ("есть в базе поиска, в списке документов не было" if listed else
                            "запись восстановлена по базе поиска")}
            for key in ("doc_sha", "raw_sha"):
                if _digest(info.get(key)):
                    ent[key] = info[key]
            extra.append(rel)
        elif int(ent.get("chunks") or 0) != int(info["chunks"]):
            changed.append((rel, int(ent.get("chunks") or 0), int(info["chunks"])))
        else:
            confirmed.append(rel)
        ent["chunks"] = int(info["chunks"])
        if rel.lower().endswith(workbook.EXTENSIONS):
            ent["excel_rule"] = info.get("excel_rule", "")
        new_files[rel] = ent
    in_base = {norm_rel(r) for r in base_docs}
    missing = sorted(rel for key, rel in listed.items() if key not in in_base)
    for src in (zfiles, cur):                   # ошибки, пустые и пропущенные файлы — история загрузок, как была
        for rel, e in src.items():
            if isinstance(e, dict) and not _done(e) and rel not in new_files:
                new_files[rel] = e
    n = len(base_docs)
    total = sum(int(v["chunks"]) for v in base_docs.values())
    state["files"] = new_files
    state.update({"done_files": n, "total_files": n + len(missing), "total_chunks": total, "done_chunks": total,
                  "current_file": "", "pid": 0})
    rep = {"in_base": n, "in_list": len(listed), "confirmed": confirmed, "missing": missing, "extra": extra,
           "changed": changed, "lost_copy": lost_copy}
    # круг 4: прежний список был пуст (файл реестра повреждён и начат заново) — всё, что есть в базе, «не было в
    # списке» лишь поэтому. Это успешное восстановление, а не расхождение
    rep["restored"] = not listed
    rep["clean"] = rep["restored"] or not (missing or extra or changed)
    if conflicts:
        rep.update(clean=False, editions=conflicts)
        pause_editions(state, conflicts)
        rep["message"] = state["message"]
        for key in ("zip_registry", "imported_without_base", "registry_lost"):
            state.pop(key, None)
        return rep
    rep["message"] = message(rep)
    if text_only:
        rep["text_only"] = text_only
        rep["message"] += (" Сверен только текст документов — " + _names(text_only)
                           + ". Байты исходников старая база не подтверждает. Сохраните оригиналы.")
    state["status"] = "done" if n or not missing else "idle"
    state["message"] = rep["message"]
    if rep["clean"]:
        state.pop("registry_mismatch", None)
    else:
        state["registry_mismatch"] = {"missing": missing, "extra": extra,
                                      "changed": [list(c) for c in changed]}
    for k in ("zip_registry", "imported_without_base", "registry_lost"):
        state.pop(k, None)
    return rep


def _names(items, show: int = SHOW_NAMES) -> str:
    names = [PurePosixPath(str(x).replace("\\", "/")).name or str(x) for x in items]
    return ", ".join(f"«{x}»" for x in names[:show]) + (f" и ещё {len(names) - show}" if len(names) > show else "")


def message(rep: dict) -> str:
    """Текст для вкладки БАЗА и журнала: подтверждение либо честное расхождение с именами."""
    n, m = int(rep.get("in_base") or 0), int(rep.get("in_list") or 0)
    if rep.get("restored"):                     # круг 4: без «⚠ не совпадает… в списке было 0»
        docs = f"{n} {_plural(n, 'документ', 'документа', 'документов')}" if n else "документов в базе нет"
        if rep.get("lost_copy"):
            return (f"Список проиндексированных документов был повреждён и восстановлен по базе поиска: {docs} "
                    f"(копия повреждённого файла: {rep['lost_copy']}).")
        return f"Список документов восстановлен по базе поиска: {docs}."
    head = ""
    if rep.get("lost_copy"):
        head = (f"Список проиндексированных документов был повреждён и восстановлен по базе поиска (копия "
                f"повреждённого файла: {rep['lost_copy']}). ")
    if rep.get("clean"):
        if rep.get("lost_copy"):
            return head + f"В базе {n} {_plural(n, 'документ', 'документа', 'документов')}."
        return f"Список документов сверен с базой поиска: {n} {_plural(n, 'документ', 'документа', 'документов')}."
    parts = [head + f"⚠ База поиска объекта не совпадает со списком документов: в базе {n}, в списке было {m}."]
    miss, extra, changed = rep.get("missing") or [], rep.get("extra") or [], rep.get("changed") or []
    if miss:
        parts.append(f"В базе НЕТ {len(miss)}: {_names(miss)} — загрузите эти файлы (вкладка ЗАГРУЗКА) и нажмите "
                     f"«▶ Индексировать».")
    if extra:
        parts.append(f"В списке не было {len(extra)}: {_names(extra)} — в поиске они есть.")
    if changed:
        parts.append("Другое число фрагментов: " + "; ".join(
            f"«{PurePosixPath(str(r).replace(chr(92), '/')).name}» — в базе {b}, в списке было {a}"
            for r, a, b in changed[:SHOW_NAMES]) + (f" и ещё {len(changed) - SHOW_NAMES}" if len(changed) > SHOW_NAMES
                                                   else "") + ".")
    return " ".join(parts)


def pending_note(rep: dict) -> dict:
    """Что из отчёта сверки сохранить до конца индексации (чтобы итог говорил о базе ПОСЛЕ неё)."""
    return {"missing": list(rep.get("missing") or []), "extra": list(rep.get("extra") or []),
            "changed": [list(c) for c in (rep.get("changed") or [])], "lost_copy": rep.get("lost_copy") or "",
            "restored": bool(rep.get("restored")), "in_base": rep.get("in_base") or 0, "in_list": rep.get("in_list") or 0}


def after_indexing_note(rep: dict, state: dict) -> str:
    """Круг 4: приписка к итогу индексации о списке документов. Сверка шла ДО индексации, и её перечень «в базе нет»
    включал тома, которые этот же запуск только что проиндексировал. Недостающими называются только документы,
    которых в базе нет и после индексации; запись registry_mismatch в state приводится к тому же."""
    files = state.get("files") if isinstance(state.get("files"), dict) else {}
    have = {norm_rel(r) for r, e in files.items() if _done(e)}
    still = [r for r in (rep.get("missing") or []) if norm_rel(r) not in have]
    restored = bool(rep.get("restored"))
    extra = [] if restored else list(rep.get("extra") or [])
    changed = [tuple(c) for c in (rep.get("changed") or [])]
    parts = []
    if restored:
        parts.append(message(rep))
    if still:
        parts.append(f"Из прежнего списка документов в базе по-прежнему нет {len(still)}: {_names(still)} — загрузите "
                     f"эти файлы (вкладка ЗАГРУЗКА) и нажмите «▶ Индексировать».")
    if extra:
        parts.append(f"В прежнем списке не было {len(extra)}: {_names(extra)} — в поиске они есть.")
    if changed:
        parts.append("Число фрагментов отличается от прежнего списка: " + "; ".join(
            f"«{PurePosixPath(str(r).replace(chr(92), '/')).name}» — в базе {b}, в списке было {a}"
            for r, a, b in changed[:SHOW_NAMES]) + (f" и ещё {len(changed) - SHOW_NAMES}" if len(changed) > SHOW_NAMES
                                                   else "") + ".")
    if still or extra or changed:
        state["registry_mismatch"] = {"missing": still, "extra": extra, "changed": [list(c) for c in changed]}
    else:
        state.pop("registry_mismatch", None)
    return " ".join(parts)


def apply(project: str, cfg=None, store=None) -> dict:
    """Сверить реестр объекта с базой и записать итог (для сервера: загрузка из zip, база приехала позже).
    → {"done": False, "why": …} — сверять нечего или сейчас нельзя; иначе отчёт reconcile + "done": True.
    Не прочитан реестр или база — исключение (реестр не трогается)."""
    from . import indexer as I
    from .reindex_guard import read_state_strict
    st = read_state_strict(project)
    if not pending(st):
        return {"done": False, "why": "сверять нечего"}
    if st.get("status") == "running":
        return {"done": False, "why": "идёт индексация"}
    own = store is None
    if own:
        from ..config import load_config
        from .vectorstore import VectorStore
        store = VectorStore(cfg or load_config(), dim=1024)
    try:
        docs = base_documents(store, project)
    finally:
        if own:
            store.close()
    st = read_state_strict(project)             # база могла открываться долго — сверяем со свежим состоянием
    if not pending(st):
        return {"done": False, "why": "сверять нечего"}
    if st.get("status") == "running":
        return {"done": False, "why": "идёт индексация"}
    legacy_signatures(project, st)
    rep = reconcile(st, docs)
    I.write_state(project, st)
    return dict(rep, done=True)
