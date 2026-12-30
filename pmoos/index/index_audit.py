"""Диагностика локальной копии без создания, исправления и очистки индекса."""
from __future__ import annotations

from contextlib import closing
from datetime import datetime
import hashlib
import math
import re
import sqlite3
import threading

from ..paths import check_directory, existing_project_only, slugify
from ..output import issue_sources as docs
from ..versioning import recovery, selection
from .registry_sync import norm_rel

_BUSY = threading.Lock()
_STALE = "Данные изменились во время проверки. Дождитесь окончания записи и повторите проверку."
_LIMIT = 40
_EMPTY_FILE = hashlib.sha256(b"").hexdigest()


def _stamp(path):
    if not docs._ordinary(path):
        return None
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def _storage(root, project):
    q = root.parent.parent / "qdrant"
    name = "pmoos_" + slugify(project)
    folder = q / "collection" / name
    for p in (q, folder.parent, folder):
        check_directory(p)
    meta = q / "meta.json"
    db = folder / "storage.sqlite"
    for suffix in ("-wal", "-journal", "-shm"):
        if _stamp(db.with_name(db.name+suffix)):
            raise ValueError("Локальная база занята или запись не завершена. Закройте другие окна и повторите.")
    if _stamp(q / ".reindex-pending.json"):
        raise ValueError(_STALE)
    return name, meta, db, (_stamp(meta), _stamp(db))


def _read_points(root, project, visit):
    """Единственное чтение локальной коллекции без создания клиента и записи файлов."""
    name, meta, db, initial = _storage(root, project)
    registered = (recovery._json(meta, {}).get("collections") or {}).get(name)
    if not registered and not initial[1]:
        return dict(status="missing", note="В этой локальной копии векторная база не найдена.")
    if not registered or not initial[1]:
        return dict(status="partial", note="Файл поиска и список локальных коллекций не согласованы.")
    if registered["vectors"]["distance"] != "Cosine":
        raise ValueError("Не подтверждена метрика сравнения векторов.")
    size = registered["vectors"]["size"]
    if type(size) is not int or size < 1:
        raise ValueError("Не удалось проверить размерность векторов.")
    if visit is None:
        return dict(status="partial", note="Есть локальная база, но нет проверенного текста для сравнения.")
    # Обычный клиент открывает коллекцию для записи. Читаем только неизменяемый
    # снимок SQLite, точки разбирает ограниченный загрузчик установленного клиента.
    from qdrant_client.local.persistence import load_point
    count = 0
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=1)) as con:
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA trusted_schema=OFF")
        tables = con.execute("SELECT type FROM sqlite_master WHERE name='points'").fetchall()
        if tables != [("table",)]:
            raise ValueError("Неизвестный формат локальной коллекции.")
        for raw, in con.execute("SELECT CASE WHEN length(point)<=16000000 THEN point END FROM points"):
            if not isinstance(raw, bytes):
                raise ValueError("Не удалось прочитать фрагмент векторной базы.")
            point = load_point(raw)
            vector = point.vector
            if (not isinstance(vector, list) or len(vector) != size
                    or not all(type(v) in (int, float) and math.isfinite(v) for v in vector)
                    or not any(vector)):
                raise ValueError("Не удалось подтвердить размерность или состав вектора.")
            visit(str(point.id), point.payload or {})
            count += 1
    if _storage(root, project)[-1] != initial:
        raise ValueError(_STALE)
    return dict(status="match", count=count, note=f"Сверены фрагменты и размерность векторов ({size}).")


def _vectors(root, project, corpus):
    expected = {str(cid): (text, pl) for rows in corpus.values() for cid, text, pl in rows}
    if len(expected) != sum(map(len, corpus.values())):
        raise ValueError("В текстовом поиске повторяются номера фрагментов.")

    def compare(cid, pl):
        pair = expected.pop(cid, None)
        if pair is None or pl.get("text") != pair[0] or any(
            pl.get(k) != pair[1].get(k)
            for k in ("project", "file", "section", "loc", "chunk_index", "doc_sha", "raw_sha", "excel_rule")
        ):
            raise ValueError("Векторная база расходится с текстовым поиском. Проверьте копии обеих редакций.")

    result = _read_points(root, project, compare if corpus else None)
    if expected and result["status"] == "match":
        raise ValueError("Векторная база содержит не все фрагменты текстового поиска.")
    return result


def local_snapshot(root, project, *, required):
    """После импорта до первого запроса отдельного файла BM25 может ещё не быть."""
    from ..config import load_config
    config = load_config()
    if getattr(config, "unread", ""):
        raise ValueError("Настройки недоступны. Проверьте режим хранения и повторите проверку.")
    if config.get("qdrant.mode", "embedded") != "embedded":
        if not required:
            return None
        raise ValueError("Сверьте режим хранения. До первого поиска доступна проверка только локальной базы.")
    name, meta, db, initial = _storage(root, project)
    if not required and not initial[1] and name not in (recovery._json(meta, {}).get("collections") or {}):
        return None
    result = (name, docs._hash(meta), docs._hash(db))
    if _storage(root, project)[-1] != initial:
        raise ValueError(_STALE)
    return result


def local_documents(root, project, files):
    """Подготовить строки в памяти. Принадлежность каждого фрагмента далее проверяет _document."""
    corpus, seen = {}, set()
    indexed = {docs._relative(name): value for name, value in files.items()}

    def collect(cid, pl):
        name = docs._relative(pl.get("file"))
        row = indexed.get(name)
        if (not isinstance(row, dict) or pl.get("project") != project or cid in seen
                or not docs._sha(pl.get("raw_sha")) or not docs._sha(pl.get("doc_sha"))
                or docs._sha(pl["raw_sha"]) != docs._sha(row.get("raw_sha"))
                or docs._sha(pl["doc_sha"]) != docs._sha(row.get("doc_sha"))):
            raise ValueError("Локальная база относится к другой редакции или объекту. Сверьте комплект документов.")
        seen.add(cid)
        corpus.setdefault(name, []).append((cid, pl.get("text"), pl))

    try:
        result = _read_points(root, project, collect)
    except Exception as exc:
        raise ValueError(_safe_message(exc)) from exc
    if result["status"] != "match" or not corpus:
        raise ValueError("Не найден полный состав локальной базы. Сверьте папку проекта и завершение индексации.")
    result["local_text"] = True
    result["note"] = "Текст прочитан из локальной базы без кэша текстового поиска. " + result["note"]
    return corpus, result


def _safe_message(exc):
    return str(exc) if isinstance(exc, ValueError) and type(exc) in (ValueError, docs._Unconfirmed) and not re.search(
        r"[\\/]|[A-Za-z]:", str(exc)) else "Не удалось проверить данные. Сверьте права доступа и резервную копию."


def _read(path):
    try:
        return recovery._json(path, None)
    except (OSError, ValueError, UnicodeError, RecursionError) as exc:
        raise ValueError(f"Файл {path.name} повреждён или недоступен. Сверьте резервную копию.") from exc


def _inspect(project):
    import os
    from pathlib import Path
    from ..paths import project_slug
    profile = Path(os.environ.get("PMOOS_DATA_DIR", "").strip() or "~/.pmoos-rag").expanduser()
    check_directory(profile)
    if not profile.is_dir():
        raise ValueError("Папка профиля не найдена. Проверьте путь к данным.")
    registry = profile / "projects.json"
    initial = _stamp(registry)
    owners = _read(registry)
    if not owners or owners.get(project_slug(project)) != project:
        raise ValueError("Проверьте название объекта и список проектов в projects.json.")
    root = docs._root(project)
    index = _read(root / "index_state.json")
    if not index:
        return dict(status="empty", note="Нет реестра индексации. Проверьте выбранный проект и его резервную копию.")
    # При переносе даже промежуточный реестр может оказаться от другого объекта.
    # До проверки принадлежности ничего из него не показываем.
    if index.get("project") not in (project, None, ""):
        raise ValueError("Проверьте принадлежность реестра index_state.json выбранному объекту.")
    inventory = _read(root / "inventory.json")
    if inventory is not None and inventory.get("project") not in (project, None, ""):
        raise ValueError("Карточка inventory.json относится к другому объекту. Сверьте комплект проекта.")
    versions = _read(root / "versions.json")
    if versions is not None and versions.get("project") not in (project, None, ""):
        raise ValueError("Реестр versions.json относится к другому объекту. Сверьте комплект проекта.")
    if index.get("edition_conflict"):
        conflicts = index["edition_conflict"]
        if not isinstance(conflicts, (dict, list)):
            raise ValueError("Не удалось прочитать список конфликтов редакций.")
        names = [docs._relative(name) for name in conflicts]
        return dict(status="conflict", note=f"Редакции не согласованы ({len(names)}). Сохраните оригиналы и проверьте резервные копии.",
                    issues=names[:_LIMIT] if index.get("project") == project else [])
    if isinstance(index.get("zip_registry"), dict):
        expected = index["zip_registry"].get("files") or {}
        return dict(status="pending", note=f"Из архива получен список файлов ({len(expected)}). Дождитесь сверки с базой поиска.")
    if (index.get("status") != "done" or index.get("registry_lost") or index.get("error")
            or index.get("imported_without_base") or index.get("state_broken")):
        return dict(status="pending", note="Индекс не готов. Дождитесь окончания обработки или сверьте резервную копию.")
    if not isinstance(index.get("files"), dict):
        raise ValueError("Проверьте принадлежность реестра index_state.json выбранному объекту.")
    files, seen = {}, set()
    for key, info in index["files"].items():
        name = docs._relative(key)
        if name.casefold() in seen or not isinstance(info, dict):
            raise ValueError("Обнаружены повторяющиеся пути или повреждённые записи index_state.json.")
        files[name] = info
        seen.add(name.casefold())
    if not files:
        return dict(status="empty", note="В реестре ещё нет документов. Проверьте, завершена ли индексация.")
    storage = _storage(root, project)[-1]
    stamp, hashes, originals = recovery._snapshot(root, project, files, audit=True)
    if (_read(root / "index_state.json") != index or _read(root / "inventory.json") != inventory
            or _read(root / "versions.json") != versions):
        raise ValueError(_STALE)
    errors, notices = [], []
    editions = {}
    if versions is None:
        notices.append("Отсутствует реестр редакций versions.json. Проверьте выбор документов на вкладке «Загрузка».")
    else:
        try:
            selected = selection.parse(versions, project).check(files)
            editions = {path.rsplit("/", 1)[-1]: row for path, row in selected.entries.items()}
            disabled = selection.Excluded(selected.disabled)
            for name in files:
                if name in disabled:
                    notices.append(f"{name} · Отключён в выборе редакций. Проверяется только присутствие в базе.")
            for base in sorted(set(editions) - set(selected.catalog)):
                if editions[base].get("is_current", True):
                    errors.append(f"{base} · Действующей редакции из versions.json нет в индексе.")
        except (ValueError, KeyError, TypeError, AttributeError):
            errors.append("Реестр редакций versions.json не согласован с индексом.")
    signatures = _read(root / "content_sigs.json")
    if signatures is None:
        notices.append("Нет файла content_sigs.json. Используются только отпечатки из реестра и фрагментов.")
    cache = root / "bm25_corpus.pkl"
    corpus = {}
    local = None
    if hashes[cache.name]:
        try:
            corpus = docs._corpus(cache, hashes[cache.name], check_tokens=True)
        except Exception:
            errors.append("Файл текстового поиска bm25_corpus.pkl повреждён или недоступен.")
    else:
        try:
            corpus, local = local_documents(root, project, files)
            notices.append("Отдельный кэш текстового поиска ещё не создан. Проверены фрагменты локальной базы.")
        except ValueError as exc:
            errors.append(str(exc))
    context = root, files, corpus, set(), signatures or {}
    ready = {name for name, row in files.items() if row.get("status") == "done"}
    raw_owners = {docs._sha(files[n].get("raw_sha")) for n in ready} - {""}
    statuses = {"skipped": "Пропущен", "error": "Ошибка чтения", "empty": "Нет текста", "pending": "Ожидает загрузки"}
    rows = []
    verified = confirmed = copies = legacy = 0
    for name, info in files.items():
        state = info.get("status")
        if state != "done":
            reason = statuses.get(state, "Неизвестное состояние")
            raw = docs._sha(info.get("raw_sha"))
            if (state == "skipped" and not info.get("chunks") and raw in raw_owners and raw != _EMPTY_FILE
                    and all(not x or x == raw for x in originals[name])):
                copies += 1
                notices.append(f"{name} · Пропущен как копия по реестру." if not any(originals[name])
                               else f"{name} · Пропущен как побайтовая копия.")
            elif state == "skipped":
                errors.append(f"{name} · Совпадение с другим документом не подтверждено.")
            else:
                errors.append(f"{name} · {reason}.")
            continue
        printed = docs._sha(info.get("raw_sha"))
        originals_ok = bool(printed and printed != _EMPTY_FILE and any(originals[name]) and all(not x or x == printed for x in originals[name]))
        confirmed += int(originals_ok)
        file_status = "Совпадает" if originals_ok else "Нет оригинала" if not any(originals[name]) else "Не подтверждён"
        problem = ""
        if any(originals[name]) and not originals_ok:
            problem = "Сохранённый оригинал не подтверждён. Сверьте обе папки с исходниками."
        elif corpus:
            try:
                _, _, fingerprint, _ = docs._document(project, name, context)
                base = name.rsplit("/", 1)[-1]
                signature = (signatures or {}).get(base, {})
                if signature.get("raw_sha") and docs._sha(signature["raw_sha"]) != printed:
                    raise ValueError("Отпечаток исходника в content_sigs.json отличается от реестра.")
                edition = editions.get(base.casefold(), {})
                if ((edition.get("doc_sha") and docs._sha(edition["doc_sha"]) != fingerprint)
                        or (edition.get("raw_sha") and docs._sha(edition["raw_sha"]) != printed)):
                    raise ValueError("Редакция в versions.json не совпадает с фрагментами или исходником.")
                if any(pl.get("section") != info.get("section") for _, _, pl in corpus[name]):
                    raise ValueError("Раздел в реестре и тексте различается.")
                if edition.get("version") and edition["version"] != info.get("version"):
                    notices.append(f"{name} · Обозначение версии в реестре редакций отличается от индекса.")
                if not all(pl.get("raw_sha") for _, _, pl in corpus[name]):
                    legacy += 1
                verified += 1
            except (ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
                problem = _safe_message(exc)
        if problem:
            errors.append(f"{name} · {problem}")
        rows.append(dict(file=name, original=file_status, confirmed=bool(corpus and not problem),
                         count=len(corpus.get(name, []))))
    extra = set(corpus) - ready
    if extra:
        errors.append(f"В текстовом поиске найдены документы вне реестра ({len(extra)}). Сверьте комплект проекта.")
    count = sum(map(len, corpus.values()))
    if legacy:
        notices.append(f"Для {legacy} документов подтверждён текст. В старых фрагментах нет отпечатка исходного файла.")
    mismatch = index.get("registry_mismatch") or {}
    missing = {norm_rel(docs._relative(n)) for n in mismatch.get("missing", [])} - {norm_rel(n) for n in files}
    for key in ("done_files", "done_chunks", "total_files", "total_chunks"):
        if key in index and (type(index[key]) is not int or index[key] < 0):
            raise ValueError("Счётчики реестра повреждены. Проверьте копию index_state.json.")
    total = len(files) + len(missing)
    for key, actual, label in (("total_chunks", count, "фрагментов"), ("total_files", total, "записей")):
        if corpus and key in index and index[key] != actual:
            errors.append(f"Число {label} расходится с реестром. Записано {index[key]}, найдено {actual}.")
    if corpus and index.get("done_chunks", count) != count:
        notices.append(f"Старый счётчик фрагментов показывает {index['done_chunks']}. В текстовом поиске найдено {count}.")
    if index.get("done_files", len(ready)+copies) != len(ready)+copies:
        notices.append(f"Старый счётчик документов показывает {index['done_files']}. Обработано по реестру {len(ready)+copies}.")
    current = {norm_rel(n): n for n in ready}
    for group, label in (("missing", "Отсутствует в базе"), ("extra", "Нет в прежнем списке")):
        for name in mismatch.get(group, ()):
            name = docs._relative(name)
            if (norm_rel(name) in current) == (group == "extra"):
                errors.append(f"{name} · {label}.")
    for name, old, _ in mismatch.get("changed", ()):
        key = current.get(norm_rel(docs._relative(name)))
        if type(old) is not int or old < 0:
            raise ValueError("Число фрагментов в прежнем списке повреждено.")
        if key and files[key].get("chunks") != old:
            errors.append(f"{key} · В прежнем списке было другое число фрагментов ({old}).")
    try:
        vectors = local or _vectors(root, project, corpus)
    except Exception as exc:
        vectors = dict(status="unverified", note=_safe_message(exc))
    if (recovery._snapshot(root, project, files, audit=True)[0] != stamp or _stamp(registry) != initial
            or _read(registry) != owners or docs._root(project) != root or _storage(root, project)[-1] != storage):
        raise ValueError(_STALE)
    ok = not errors and bool(ready) and len(ready) == verified and vectors["status"] in ("missing", "match")
    return dict(status="checked" if ok else "review", files=len(ready), total=total, rows=rows,
                originals=confirmed, verified=verified, chunks=count, problems=len(errors),
                issues=errors[:_LIMIT], notices=notices[:_LIMIT], vectors=vectors)


def inspect_project(project):
    if not _BUSY.acquire(blocking=False):
        return dict(status="busy", note="Уже идёт проверка. Дождитесь завершения.")
    try:
        with existing_project_only():
            result = _inspect(project)
        return dict(result, checked_at=datetime.now().strftime("%d.%m.%Y %H:%M:%S"))
    except Exception as exc:
        return dict(status="unknown", note=_safe_message(exc))
    finally:
        _BUSY.release()
