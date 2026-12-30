"""Переключение встроенного Qdrant на полностью подготовленные данные одного объекта.

Во время построения прежняя коллекция остаётся доступной. Реестр объекта с новой
ревизией заменяется последним. До этого момента любой обрыв означает откат.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import tempfile
import uuid
from pathlib import Path

from ..core.filelock import file_lock
from ..ingest import workbook
from ..paths import _checked_project_dir, check_directory, data_root, project_slug, qdrant_dir
from .vectorstore import VectorStore, collection_name, real_collection_entry

_PENDING = ".reindex-pending.json"
_DB = "storage.sqlite"


def switch_lock():
    # Qdrant Local открывает SQLite раньше, чем захватывает собственный .lock.
    return file_lock(qdrant_dir() / ".reindex.lock", what="переключение локальной базы", timeout=60)


def _regular(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    from ..paths import is_link_like
    if not stat.S_ISREG(info.st_mode) or is_link_like(info):
        raise RuntimeError(f"«{path.name}» не является обычным файлом")
    return True


def _digest(path: Path) -> str:
    if not _regular(path):
        return ""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _json(path: Path, value: dict) -> None:
    with path.open("xb") as f:
        # Qdrant читает meta.json в системной кодировке. ASCII совместим с ней и UTF-8.
        f.write(json.dumps(value, ensure_ascii=True).encode("ascii"))
        f.flush()
        os.fsync(f.fileno())


def _database(root: Path, name: str) -> Path:
    parent = root / "collection"
    folder = parent / name
    for p in (root, parent, folder):
        check_directory(p)
    entry = real_collection_entry(parent, name)
    if (entry and entry.name != name) or (folder.exists() and not entry):
        raise RuntimeError("имя папки коллекции отличается от имени объекта")
    if folder.exists() and any(p.name != _DB for p in folder.iterdir()):
        raise RuntimeError("неизвестный формат коллекции или незакрытый журнал SQLite")
    return folder / _DB


def _paths(project: str) -> dict[str, Path]:
    name = "pmoos_" + project_slug(project)
    if name != collection_name(project):
        raise RuntimeError("неоднозначное имя объекта")
    folder = _checked_project_dir(project)
    root = qdrant_dir()
    return {"db": _database(root, name), "meta": root / "meta.json",
            "cache": folder / "bm25_corpus.pkl", "sigs": folder / "content_sigs.json",
            "state": folder / "index_state.json"}


def _retire(backup: Path, keys) -> None:
    # Не удаляем деревья по пути из журнала. Убираем только наши резервные файлы.
    try:
        if not backup.exists():
            return
        for key in keys:
            (backup / key).unlink(missing_ok=True)
        backup.rmdir()
    except OSError as exc:
        print(f"[indexer] резервная копия осталась в {backup.name}: {exc}", flush=True)


def _recover_locked() -> None:
    root = qdrant_dir()
    pending = root / _PENDING
    if not _regular(pending):
        return
    record = json.loads(pending.read_bytes())
    token, project = record["token"], record["project"]
    if not re.fullmatch(r"[a-f0-9]{32}", token):
        raise RuntimeError("повреждён журнал переключения индекса")
    backup = root / (".reindex-" + token)
    check_directory(backup)
    paths = _paths(project)
    state = paths.pop("state")
    old, new = record["old"], record["new"]
    if set(paths) != set(old) or set(paths) != set(new) or not _regular(state):
        raise RuntimeError("неполный журнал переключения индекса")
    current = json.loads(state.read_bytes())
    if current.get("index_generation") != token and current.get("rollback_generation") != token:
        # Чужая или более новая запись после сбоя никогда не затирается откатом.
        if _digest(state) != record["previous_state"]:
            raise RuntimeError("после обрыва изменился реестр объекта, автоматический откат остановлен")
        restore = []
        for key, path in paths.items():
            digest = _digest(path)
            if digest == old[key]:
                continue
            if digest != new[key] or (old[key] and _digest(backup / key) != old[key]):
                raise RuntimeError(f"файл «{path.name}» изменился, автоматический откат остановлен")
            restore.append(key)
        for key in restore:
            if old[key]:
                os.replace(backup / key, paths[key])
            else:
                paths[key].unlink(missing_ok=True)
        current.update(status="error", pid=0, current_file="", rollback_generation=token,
                       message="Переиндексация прервана. Восстановлены прежние данные поиска.")
        _update_counts(current, keep_chunks=True)
        with tempfile.TemporaryDirectory(dir=root) as work:
            part = Path(work) / "state"
            _json(part, current)
            os.replace(part, state)
    pending.unlink()
    _retire(backup, paths)


def recover_pending() -> None:
    """Вызывается до открытия Qdrant и при первом чтении реестра после обрыва."""
    if (data_root() / "qdrant" / _PENDING).exists():
        with switch_lock():
            _recover_locked()


def _update_counts(state: dict, *, keep_chunks=False) -> None:
    files = state.get("files", {})
    state["total_files"] = len(files)
    state["done_files"] = sum(f.get("status") in {"done", "skipped"} for f in files.values())
    if keep_chunks:
        # При откате реестр может быть неполным. Пересчёт скрыл бы потерю документа.
        return
    state["total_chunks"] = state["done_chunks"] = sum(
        int(f.get("chunks") or 0) for f in files.values() if f.get("status") == "done")


def _new_meta(path: Path, prepared: Path, name: str) -> dict:
    meta = json.loads(path.read_bytes())
    config = json.loads(prepared.read_bytes())["collections"][name]
    if set(meta) - {"collections", "aliases", "text_indexes"} or name in meta.get("text_indexes", {}):
        raise RuntimeError("версия базы или дополнительные индексы требуют отдельного переноса")
    names = set(meta["collections"]) | set(meta.get("aliases", {}))
    if name in meta.get("aliases", {}) or any(n != name and n.casefold() == name.casefold() for n in names):
        raise RuntimeError("имя коллекции конфликтует с другой коллекцией или псевдонимом")
    meta["collections"][name] = config
    return meta


def _publish(project, store, work: Path, state, signatures) -> None:
    """Вход под замками локального хранилища и записи реестра."""
    root, name = qdrant_dir(), collection_name(project)
    pending = root / _PENDING
    if _regular(pending):
        raise RuntimeError("не закончено предыдущее переключение индекса")
    active = store.client()._client
    if active.closed or Path(active.location).resolve() != root.resolve():
        raise RuntimeError("подключение к локальному хранилищу изменилось")
    if name in active.collections:
        active.collections[name].close()  # закрываем только SQLite объекта, замок Qdrant остаётся у процесса
    paths = _paths(project)
    state_path = paths.pop("state")
    if not _regular(state_path):
        raise RuntimeError("отсутствует реестр индексации")
    curr = json.loads(state_path.read_bytes())
    if curr.get("pause_requested") or curr.get("pid") != os.getpid():
        raise RuntimeError("переиндексация остановлена пользователем")
    if not _regular(paths["meta"]):
        raise RuntimeError("список коллекций отсутствует")
    token = uuid.uuid4().hex
    state["index_generation"] = token
    state.pop("rollback_generation", None)
    prepared = work / "prepared"
    incoming = {"db": _database(prepared, name), "meta": work / "meta",
                "cache": work / "bm25", "sigs": work / "sigs"}
    if not _regular(incoming["db"]):
        raise RuntimeError("новая коллекция не сохранена на диск")
    _json(incoming["meta"], _new_meta(paths["meta"], prepared / "meta.json", name))
    _json(incoming["sigs"], signatures)
    _json(work / "state", state)
    old = {key: _digest(path) for key, path in paths.items()}
    new = {key: _digest(path) for key, path in incoming.items()}
    if not new["cache"]:
        raise RuntimeError("не удалось подготовить корпус полнотекстового поиска")
    if bool(old["db"]) != (name in active.collections):
        raise RuntimeError("список коллекций и файлы локальной базы не совпадают")
    backup = root / (".reindex-" + token)
    backup.mkdir()
    try:
        paths["db"].parent.mkdir(parents=True, exist_ok=True)
        for key, path in paths.items():
            if old[key]:
                try:
                    os.link(path, backup / key)
                except OSError:
                    shutil.copyfile(path, backup / key)
        _json(work / "journal", {"project": project, "token": token, "old": old, "new": new,
                                  "previous_state": _digest(state_path)})
        os.replace(work / "journal", pending)
    except Exception:
        _retire(backup, paths)
        raise
    try:
        for key in ("db", "meta", "cache", "sigs"):
            try:
                os.replace(incoming[key], paths[key])
            except PermissionError as exc:
                raise RuntimeError(f"файл базы занят другой программой ({paths[key].name}). "
                                   "Закройте файл и повторите.") from exc
        # Последний атомарный шаг. После него восстановление только снимает журнал.
        os.replace(work / "state", state_path)
    except Exception:
        _recover_locked()
        if json.loads(state_path.read_bytes()).get("index_generation") == token:
            return
        raise
    try:
        pending.unlink()
        _retire(backup, paths)
    except OSError:
        pass  # при следующем открытии ревизия реестра подтвердит завершение


def _build(project, cfg, dim, prepared: Path, rows):
    """Отдельный путь Qdrant. Незавершённая коллекция не видна другим объектам."""
    from qdrant_client import QdrantClient
    from ..ingest.dedup import content_signature, doc_fingerprint
    from ..retrieval.hybrid import HybridRetriever
    from .registry_sync import base_documents

    draft = VectorStore(cfg, dim)
    docs, expected, seen, signatures = {}, {}, set(), {}
    expected_ids = set()
    draft._client = QdrantClient(path=str(prepared))
    try:
        draft.ensure_collection(project)
        for rel, raw, section, ver, pages, chunks, vectors in rows:
            sha = doc_fingerprint(pages)
            info = {"section": section, "version": ver, "raw_sha": raw, "doc_sha": sha, "chunks": 0,
                    **workbook.record(pages)}
            docs[rel] = info
            signatures[Path(rel).name] = dict(content_signature(pages), doc_sha=sha)
            if sha in seen:
                info.update(status="skipped", reason="дубликат (sha256)")
                continue
            for chunk in chunks:
                chunk["payload"]["raw_sha"] = raw
            expected_ids.update(c["id"] for c in chunks)
            draft.upsert_chunks(project, chunks, vectors)
            seen.add(sha)
            info.update(status="done", chunks=len(chunks))
            expected[rel] = {"chunks": len(chunks), "section": section, "doc_sha": sha, "raw_sha": raw}
            if "excel_rule" in info:
                expected[rel]["excel_rule"] = info["excel_rule"]
    finally:
        draft.close()
    # Не доверяем счётчику в памяти клиента, в том числе если upsert принял лишь часть пакета.
    draft._client = QdrantClient(path=str(prepared))
    try:
        if not expected or base_documents(draft, project) != expected or draft.count(project) != sum(
                doc["chunks"] for doc in expected.values()):
            raise RuntimeError("список документов или число записанных фрагментов не совпадает с подготовленными")
        corpus = HybridRetriever._corpus_from_store(draft, project)
        if set(corpus.ids) != expected_ids or len(corpus.texts) != len(expected_ids):
            raise RuntimeError("прочитаны не все фрагменты новой коллекции")
        HybridRetriever._write_corpus(prepared.parent / "bm25", corpus)
    finally:
        draft.close()
    return docs, signatures


def replace_local(project, store, state, rows, object_type, scheme, verify_uploads, still_allowed) -> bool:
    """Подготовить локальную базу вне рабочего каталога, сверить и заменить один объект."""
    from .indexer import _WRITE_LOCK
    with tempfile.TemporaryDirectory(dir=data_root(), prefix=".reindex-build-", ignore_cleanup_errors=True) as tmp:
        work = Path(tmp)
        docs, signatures = _build(project, store.cfg, store.dim, work / "prepared", rows)
        if not still_allowed():
            return False
        verify_uploads()
        new = dict(state, files=docs, object_type=object_type, section_scheme=scheme, current_file="",
                   status="done", pid=0, message="Переиндексация завершена. Коллекция проверена.")
        for flag in ("registry_lost", "zip_registry", "registry_rep", "imported_without_base", "edition_conflict", "registry_mismatch"):
            new.pop(flag, None)
        _update_counts(new)
        with _WRITE_LOCK, switch_lock():
            try:
                _publish(project, store, work, new, signatures)
            finally:
                store.close()
        state.clear()
        state.update(new)
        return True
