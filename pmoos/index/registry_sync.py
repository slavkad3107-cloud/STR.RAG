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
        points, offset = c.scroll(collection_name=name, with_payload=["file", "section", "doc_sha"],
                                  with_vectors=False, limit=1000, offset=offset)
        for p in points:
            pl = p.payload or {}
            f = pl.get("file")
            if not f:
                continue
            d = docs.setdefault(str(f), {"chunks": 0, "section": "", "doc_sha": ""})
            d["chunks"] += 1
            d["section"] = d["section"] or str(pl.get("section") or "")
            d["doc_sha"] = d["doc_sha"] or str(pl.get("doc_sha") or "")
        if offset is None:
            break
    return docs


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
    for rel in sorted(base_docs):
        info = base_docs[rel]
        ent = None
        for src in (cur, zfiles):               # свежая запись своей индексации важнее записи из zip
            e = _find(src, rel)
            if _done(e):
                ent = dict(e)
                break
        if ent is None:
            ent = {"status": "done", "section": info.get("section") or "UNKNOWN", "version": "",
                   "note": ("есть в базе поиска, в списке документов не было" if listed else
                            "запись восстановлена по базе поиска")}
            extra.append(rel)
        elif int(ent.get("chunks") or 0) != int(info["chunks"]):
            changed.append((rel, int(ent.get("chunks") or 0), int(info["chunks"])))
        else:
            confirmed.append(rel)
        ent["chunks"] = int(info["chunks"])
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
    rep["message"] = message(rep)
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
    rep = reconcile(st, docs)
    I.write_state(project, st)
    return dict(rep, done=True)
