"""Фоновая индексация проекта в векторную БД (МОДУЛЬ 2).

Ключевые требования пользователя, которые здесь закрыты:
  * прогресс виден (сколько проиндексировано / сколько осталось) — index_state.json;
  * пауза и возобновление, переживающие закрытие вкладки и перезапуск процесса;
  * работа в фоне (отдельным процессом, не блокирующим UI);
  * БД хранится ОТДЕЛЬНО от приложения (см. paths.qdrant_dir), не индексируется заново;
  * дедупликация по sha256 содержимого (existing_doc_shas);
  * батчи и кэш эмбеддингов; на CPU работает, видеокарта NVIDIA ускоряет.

Состояние (index_state.json):
{
  "status": "running|paused|done|error|idle",
  "pause_requested": false,
  "pid": 12345,
  "total_files": N, "done_files": M,
  "total_chunks": X, "done_chunks": Y,
  "files": {"<rel>": {"status": "pending|done|skipped|error", "chunks": n, "section": "..."}},
  "current_file": "...", "message": "...", "updated_at": "ISO"
}
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import threading
import traceback

from ..config import Config, load_config
from ..ingest import workbook
from ..paths import project_paths, APP_ROOT

# Тяжёлые/доменные импорты (ingest, эмбеддинги) выполняются ЛЕНИВО внутри функций,
# чтобы фоновый процесс стартовал мгновенно и «пульс» появлялся сразу.


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def read_state(project: str) -> dict[str, Any]:
    p = project_paths(project)["index_state"]
    if not p.exists():
        return {"status": "idle", "pause_requested": False, "total_files": 0,
                "done_files": 0, "total_chunks": 0, "done_chunks": 0, "files": {}}
    # круг 3: в миг замены файла Windows отвечает читателю отказом — повторить, прежде чем считать реестр пустым
    for _ in range(4):
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(st, dict):
                return st
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    # круг 4: файл есть, но не читается. Раньше вкладка БАЗА показывала пустое состояние без слова о повреждении —
    # предупреждение появлялось только с первой записью состояния. Признак state_broken в файл не записывается.
    return {"status": "idle", "pause_requested": False, "files": {}, "state_broken": True, "message": STATE_BROKEN}


STATE_BROKEN = ("⚠ Файл состояния индексации повреждён и не читается. Список документов восстановится по базе поиска "
                "при следующей индексации («▶ Индексировать»), копия повреждённого файла сохранится рядом.")


_WRITE_LOCK = threading.Lock()


def _write_state_unlocked(project: str, state: dict[str, Any]) -> None:
    state.pop("state_broken", None)             # круг 4: признак «файл не прочитан» — только для показа
    state["updated_at"] = _now()
    state["heartbeat"] = _now()  # любая запись состояния = признак жизни процесса
    p = project_paths(project)["index_state"]
    p.parent.mkdir(parents=True, exist_ok=True)
    # tmp УНИКАЛЕН для процесса + замена с повторами: индексатор и интерфейс —
    # разные процессы, общий tmp-путь давал гонку и PermissionError на Windows
    # (находка аудита; в block1_answers это уже было исправлено)
    tmp = p.with_suffix(f".{os.getpid()}.json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    for _ in range(6):
        try:
            tmp.replace(p)
            return
        except PermissionError:
            time.sleep(0.15)
    tmp.replace(p)


_STATE_CHECKED: set = set()        # файлы состояния, проверенные этим процессом перед первой записью


def write_state(project: str, state: dict[str, Any]) -> None:
    # v0.63 (круг 3): первая запись состояния объекта за процесс — не затираем ли повреждённый файл реестра. Если он
    # не читается, _keep_broken_state кладёт рядом копию, а в записываемое состояние ставится отметка registry_lost:
    # список документов восстановится по базе при запуске индексации (раньше файл молча заменялся пустым реестром)
    key = str(project_paths(project)["index_state"])
    if key not in _STATE_CHECKED:
        _STATE_CHECKED.add(key)
        try:
            lost = _keep_broken_state(project)
            if lost:
                state.setdefault("registry_lost", lost)
        except Exception as e:  # noqa: BLE001 — проверка не должна мешать записи состояния
            print(f"[indexer] файл реестра перед записью не проверен: {e}", flush=True)
    with _WRITE_LOCK:
        _write_state_unlocked(project, state)


def log_path(project: str) -> Path:
    return project_paths(project)["root"] / "index_log.txt"


def log_tail(project: str, n: int = 40) -> str:
    """Последние строки журнала фоновой индексации (stdout/stderr процесса).

    Читаем только ХВОСТ файла (64 КБ >> 60 строк): журнал большого прогона —
    мегабайты, а вызов идёт на каждый рендер вкладки М2."""
    p = log_path(project)
    if not p.exists():
        return ""
    try:
        with p.open("rb") as f:
            size = p.stat().st_size
            f.seek(max(0, size - 65536))
            data = f.read()
        lines = data.decode("utf-8", errors="replace").splitlines()
        if size > 65536 and lines:
            lines = lines[1:]  # первая строка могла быть срезана посередине
        return "\n".join(lines[-n:])
    except Exception:  # noqa: BLE001
        return ""


def _hf_model_cached(model_name: str) -> bool:
    """Проверка активной редакции, общая с интерфейсом и загрузчиками."""
    from ..core.model_cache import is_model_cached
    return is_model_cached(model_name)


def reset_state(project: str) -> None:
    """Сбросить «зависший» статус. Прогресс по уже обработанным файлам сохраняется."""
    st = read_state(project)
    st["status"] = "idle"
    st["pause_requested"] = True   # если процесс всё же жив — остановится на следующем файле
    st["pid"] = 0
    st["current_file"] = ""
    st["message"] = "Статус сброшен вручную. Нажмите «Индексировать», чтобы продолжить."
    write_state(project, st)


def stop_indexing(project: str) -> bool:
    """Жёстко остановить фоновую индексацию (кнопка «⏹ Стоп»).
    Завершает процесс по pid; прогресс по уже готовым файлам сохраняется."""
    st = read_state(project)
    pid = int(st.get("pid") or 0)
    killed = False
    if pid and _pid_alive(pid):
        # ОПОЗНАЁМ процесс перед убийством: pid из состояния мог быть
        # переиспользован системой, и мы завершили бы ЧУЖУЮ программу
        # (находка аудита; в block1_answers проверка уже была)
        try:
            from ..core.session_guard import _cmdline
            _cl = _cmdline(pid).lower()
            if _cl and "pmoos.index.indexer" not in _cl:
                print(f"[indexer] pid {pid} — не наш процесс, не трогаю", flush=True)
                pid = 0
        except Exception:  # noqa: BLE001
            pass
    if pid and _pid_alive(pid):
        try:
            if os.name == "nt":
                import ctypes
                PROCESS_TERMINATE = 0x0001
                h = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if h:
                    killed = bool(ctypes.windll.kernel32.TerminateProcess(h, 1))
                    ctypes.windll.kernel32.CloseHandle(h)
            else:
                import signal
                os.kill(pid, signal.SIGTERM)
                killed = True
        except Exception:  # noqa: BLE001
            pass
    # ПЕРЕЧИТЫВАЕМ состояние ПОСЛЕ kill: между первым чтением и убийством процесс
    # мог дописать прогресс (файлы стали done) — иначе записали бы устаревшую копию.
    st = read_state(project)
    # файл, обрабатывавшийся в момент жёсткого стопа, мог остаться с частично
    # записанными чанками → помечаем ошибкой, чтобы при возобновлении его чанки
    # подчистились (delete_by_file) и он переиндексировался целиком.
    # НО: если файл уже done/skipped (current_file мог указывать на завершённый) —
    # НЕ трогаем, иначе при возобновлении зря удалили бы его готовые чанки.
    cur = st.get("current_file") or ""
    if cur and st.get("files", {}).get(cur, {}).get("status") not in ("done", "skipped"):
        st.setdefault("files", {})[cur] = {
            "status": "error", "chunks": 0,
            "error": "прервано кнопкой «Стоп» — будет переиндексирован при возобновлении",
        }
    st["status"] = "paused"
    st["pause_requested"] = True
    st["pid"] = 0
    st["current_file"] = ""
    st["message"] = "⏹ Остановлено пользователем. «▶ Индексировать» продолжит с места остановки."
    write_state(project, st)
    return killed


def _start_heartbeat(project: str) -> None:
    """Фоновый «пульс»: каждые 5 с обновляет heartbeat в состоянии. Бьётся даже во
    время долгой загрузки модели — по нему видно, что процесс жив, а не завис."""
    def beat() -> None:
        while True:
            time.sleep(5)
            try:
                with _WRITE_LOCK:
                    st = read_state(project)
                    if int(st.get("pid") or 0) != os.getpid():
                        return  # статус сброшен или перехвачен другим процессом
                    if st.get("status") != "running":
                        return
                    _write_state_unlocked(project, st)
            except Exception:  # noqa: BLE001
                pass
    threading.Thread(target=beat, daemon=True).start()


def request_pause(project: str) -> None:
    st = read_state(project)
    st["pause_requested"] = True
    write_state(project, st)


def clear_pause(project: str) -> None:
    st = read_state(project)
    st["pause_requested"] = False
    write_state(project, st)


def is_running(project: str) -> bool:
    st = read_state(project)
    if st.get("status") != "running":
        return False
    pid = st.get("pid")
    if not pid:
        # Окно старта: родитель уже записал status=running/pid=0, но дочерний
        # процесс ещё не проставил свой pid. Считаем «живым», если запись свежая
        # (<30 с) — иначе двойной клик «Индексировать» породил бы второй процесс.
        # Устаревшее starting-состояние от упавшего родителя истекает само.
        try:
            ts = st.get("heartbeat") or st.get("updated_at") or ""
            age = (datetime.now() - datetime.fromisoformat(ts)).total_seconds()
            return 0 <= age < 30
        except Exception:  # noqa: BLE001
            return False
    return _pid_alive(int(pid))


def _pid_alive(pid: int) -> bool:
    """Жив ли процесс. На Windows — точная проверка через WinAPI. Прежний способ
    (подстрока PID в выводе tasklist) давал ложное «жив»: цифры PID совпадали с
    числами в других колонках — отсюда вечный 🟢 при мёртвом процессе."""
    if not pid or int(pid) <= 0:
        return False
    pid = int(pid)
    try:
        if os.name == "nt":
            import ctypes
            STILL_ACTIVE = 259
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        os.kill(pid, 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def _file_sha256(path: Path) -> str:
    """sha256 сырых байтов файла (потоково) — для быстрого дедупа до парсинга."""
    import hashlib
    try:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    except OSError:
        return ""


def _raw_sha_owner(state: dict, raw_sha: str) -> str:
    """Дубликат без собственных фрагментов не подтверждает наличие оригинала."""
    if not raw_sha:
        return ""
    for rel, fi in (state.get("files") or {}).items():
        if (fi.get("raw_sha") == raw_sha and fi.get("status") == "done"
                and type(fi.get("chunks")) is int and fi["chunks"] > 0):
            return rel
    return ""


def _iter_source_files(upload_dir: Path) -> list[Path]:
    from ..ingest.loaders import SUPPORTED_EXT
    files: list[Path] = []
    for p in sorted(upload_dir.rglob("*")):
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXT:
            files.append(p)
    return files


def _changed_upload(files, upload_dir, state) -> str:
    """Совпадение имени не подтверждает, что в базу попало именно это содержимое."""
    from .reindex_guard import norm_rel
    ready = {norm_rel(name): item.get("raw_sha") for name, item in state.get("files", {}).items()
             if item.get("status") in ("done", "skipped")}
    for path in files:
        rel = str(path.relative_to(upload_dir))
        key = norm_rel(rel)
        if key in ready and (not ready[key] or _file_sha256(path) != ready[key]):
            return rel
    return ""


def _prepare_text_search(project, root, store, state):
    """Ручной поиск читает корпус без запуска ИИ. Сверяем до замены файла."""
    import tempfile
    from .registry_sync import matching_points
    from ..ingest.chunking import deterministic_id
    from ..retrieval.hybrid import HybridRetriever

    corpus = HybridRetriever._corpus_from_store(store, project)
    if (not corpus.ids or len(corpus.ids) != len(set(corpus.ids))
            or len(corpus.ids) != len(corpus.texts) or len(corpus.ids) != len(corpus.payloads)
            or len(corpus.ids) != store.count(project)
            or not matching_points(state, corpus.payloads, complete=True)
            or workbook.unverified(project, corpus.payloads)):
        raise ValueError("Состав текстового поиска не совпал с реестром документов.")
    seen = set()
    for pid, payload, text in zip(corpus.ids, corpus.payloads, corpus.texts):
        name, loc = payload.get("file"), payload.get("loc")
        n = payload.get("chunk_index")
        if (payload.get("project") != project or type(n) is not int
                or not 0 <= n < state["files"][name]["chunks"] or (name, n) in seen
                or not isinstance(text, str) or not text.strip() or not isinstance(loc, str) or not loc
                or deterministic_id(name, loc, str(n), text) != pid):
            raise ValueError("Не совпали адреса или текст фрагментов поиска.")
        seen.add((name, n))
    with tempfile.TemporaryDirectory(dir=root, prefix=".text-search-") as tmp:
        staged = Path(tmp) / "corpus"
        HybridRetriever._write_corpus(staged, corpus)
        staged.replace(root / "bm25_corpus.pkl")


def _can_restore_search(state):
    """Есть полный реестр, с которым можно сверить локальный текстовый поиск."""
    counts = _registry_counts(state)
    if not counts or state.get("edition_conflict") or state.get("current_file"):
        return False
    files = state["files"]
    return (counts["documents"] > 0 and counts["total_files"] == counts["done_files"]
            and counts["chunks"] == state.get("total_chunks")
            and all(info.get("status") != "done" or info.get("doc_sha") or info.get("raw_sha")
                    for info in files.values()))


def _restore_text_search(project, cfg, state, root):
    from .vectorstore import VectorStore
    from .registry_sync import check_search
    store = None
    try:
        check_search(project)
        store = VectorStore(cfg, dim=1024)
        _prepare_text_search(project, root, store, state)
    except Exception as exc:
        print(f"[indexer] восстановление текстового поиска: {exc}", flush=True)
        state.update(status="error", pid=0, message=(
            "Не удалось восстановить поиск по базе. Прежние данные сохранены. "
            "Проверьте доступность базы, её состав и свободное место. "
            "Повторите «Индексировать» без удаления проекта."))
    else:
        state.update(status="done", pid=0, message=(
            f"Нет файлов для индексации. Текстовый поиск восстановлен по базе. "
            f"Фрагментов — {state['total_chunks']}. Откройте «Найти основание» в карточке замечания."))
    finally:
        if store is not None:
            store.close()
    write_state(project, state)
    return state


def _cleanup_sources(files: list, state: dict, cfg) -> str:
    """Удалить исходные тома ПД после УСПЕШНОЙ индексации (просьба пользователя:
    «не надо хранить файлы проекта — лишнее место»; в базе остаются чанки, карта
    разделов и производные данные — этого достаточно для ответов).

    Исходники СОХРАНЯЮТСЯ, если: (а) storage.keep_sources: true в config.yaml,
    (б) хоть один файл завершился ошибкой (нужен для повторной попытки).
    Адресные дополнения оставляем для сверки с индексом при повторном ответе.
    Возвращает строку-отчёт («N файлов, M МБ») или "" если ничего не удаляли."""
    try:
        if cfg.get("storage.keep_sources", False):
            return ""
        if any(i.get("status") in ("error", "empty") for i in state.get("files", {}).values()):
            return ""                           # v0.62, D-07: и при пустых (не распознанных) — нужен для повтора
        from ..ingest.supplements import supplement_number
        n = freed = 0
        for f in files:
            if supplement_number(f.name):
                continue
            try:
                freed += f.stat().st_size
                f.unlink()
                n += 1
            except OSError:
                pass  # файл занят (открыт в просмотрщике) — удалится в следующий раз
        if n:
            print(f"[indexer] исходники удалены после индексации: {n} файлов, "
                  f"{freed / 2**20:.0f} МБ (вернуть хранение: storage.keep_sources: true)",
                  flush=True)
        return f"{n} файлов, {freed / 2**20:.0f} МБ" if n else ""
    except Exception:  # noqa: BLE001 — чистка не должна ронять успешную индексацию
        return ""


_SERVER_REINDEX_WARNING = ("Внешний сервер Qdrant. После подготовки данных старая коллекция будет удалена. "
                           "При сбое записи потребуется повторная переиндексация.")


def _registry_counts(state: dict) -> dict | None:
    """Сводка реестра без открытия векторной базы и без изменения исходных данных."""
    files = state.get("files")
    from .registry_sync import pending
    if not isinstance(files, dict) or state.get("state_broken") or pending(state):
        return None
    chunks = documents = duplicates = 0
    for name, info in files.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(info, dict):
            return None
        status = info.get("status")
        n = info.get("chunks", 0)
        if type(n) is not int or n < 0:
            return None
        if status == "done" and n:
            chunks += n
            documents += 1
        elif status == "skipped" and not n:
            duplicates += 1
        elif status not in ("error", "empty", "missing", "pending") or n:
            return None
    # При переносе без базы список может содержать дополнительные ожидаемые имена.
    mismatch = state.get("registry_mismatch") or {}
    if not isinstance(mismatch, dict):
        return None
    missing = mismatch.get("missing", [])
    if not isinstance(missing, list) or not all(isinstance(n, str) for n in missing):
        return None
    from .registry_sync import norm_rel
    absent = set(map(norm_rel, missing)) - set(map(norm_rel, files))
    return dict(total_files=len(files) + len(absent), done_files=documents + duplicates,
                documents=documents, duplicates=duplicates, chunks=chunks)


def _finish_counts(state: dict, batch: int) -> None:
    """Итог по всем файлам. Размер очереди загрузки больше не нужен для восстановления."""
    state.update(batch_files=batch, current_file="", pid=0)
    counts = _registry_counts(state)
    if counts is None:
        return
    state.update(total_files=counts["total_files"], done_files=counts["done_files"])
    # Счётчик прогресса можно уточнить, число фрагментов самой базы не подменяем.
    if state.get("total_chunks") == counts["chunks"]:
        state["done_chunks"] = counts["chunks"]


def display_counts(state: dict) -> dict:
    """Чтение старого состояния не должно ни исправлять файл, ни подтверждать наличие документов."""
    result = {k: state.get(k, 0) for k in ("total_files", "done_files", "total_chunks", "done_chunks")}
    if state.get("status") not in ("done", "paused", "error"):
        return result
    counts = _registry_counts(state)
    if counts is None:
        result["count_warning"] = "Не удалось сверить состав реестра. Проверьте копию базы и исходные файлы."
        return result
    result.update(registry_documents=counts["documents"], registry_chunks=counts["chunks"])
    if result["total_chunks"] != counts["chunks"]:
        result["count_warning"] = "Число фрагментов в реестре и счётчике базы различается. Проверьте копию базы."
    elif state.get("status") == "done":
        if any(result[key] != counts[key] for key in ("total_files", "done_files")) or (
                result["done_chunks"] != counts["chunks"]):
            result["count_warning"] = "Старые счётчики расходятся с реестром. Показаны данные реестра. Проверьте копию базы."
        result.update(total_files=counts["total_files"], done_files=counts["done_files"],
                      done_chunks=counts["chunks"])
    # Старые версии сохраняли сводку в составе текста. После изменения состава
    # она противоречит реестру. Предупреждения в конце строки остаются видимыми.
    if state.get("status") == "done":
        message = state.get("message")
        previous = re.match(r"Индексация завершена:\s*файлов\s*(\d+)/(\d+),\s*чанков\s*(\d+)\.\s*",
                            message if isinstance(message, str) else "")
        if previous:
            tail = message[previous.end():].strip()
            result["message"] = "При предыдущей индексации · " + tail if tail else ""
    return result


def run_indexing(project: str, cfg: Config | None = None, *, object_type: str | None = None,
                 reindex: bool = False, confirm_lost: str = "") -> dict:
    """Синхронная индексация (вызывается в фоновом процессе или напрямую).

    Переиндексация безопасна: уже загруженные документы (по doc_sha) пропускаются,
    ID чанков детерминированы, поэтому повторная загрузка не плодит дубли.

    reindex=True — все файлы обрабатываются заново. Встроенная база заменяется
    после проверки новой коллекции. В серверном режиме действует прежняя
    переиндексация со сбросом коллекции после подготовки фрагментов.
    """
    if reindex:
        # Временный файл закрывается при любом исходе, включая отмену или сбой.
        # Небольшой комплект остаётся в памяти, большие хранятся на диске с данными.
        from tempfile import SpooledTemporaryFile
        from ..paths import data_root
        with SpooledTemporaryFile(max_size=4 << 20, dir=data_root()) as stage:
            return _run_indexing(project, cfg, object_type, confirm_lost, stage)
    return _run_indexing(project, cfg, object_type, confirm_lost, None)


def _run_indexing(project: str, cfg, object_type, confirm_lost: str, stage) -> dict:
    reindex = stage is not None
    from ..ingest.sections import classify_filename, detect_version_hint, section_scheme
    from ..ingest.inventory import load_inventory
    from ..ingest.loaders import extract_file
    from ..ingest.dedup import doc_fingerprint
    from ..ingest.chunking import build_chunks

    cfg = cfg or load_config()
    object_type = object_type or cfg.get("object_type", "площадной")
    local_replace = reindex and cfg.get("qdrant.mode", "embedded") != "server"
    server_note = _SERVER_REINDEX_WARNING if reindex and not local_replace else ""
    if server_note:
        print(f"[indexer] {server_note}", flush=True)
    print(f"[indexer] старт: проект «{project}», pid={os.getpid()}", flush=True)
    paths = project_paths(project)
    upload_dir = paths["uploads"]
    upload_dir.mkdir(parents=True, exist_ok=True)

    # 1) СНАЧАЛА находим файлы и сразу показываем их число (чтобы не висело «0/0»).
    files = _iter_source_files(upload_dir)
    # v0.63 (круг 2, R-D63-02): что значит отметка об остатках базы — решаем ДО первой записи состояния (по реестру
    # индексации как он лежит на диске): отметка действует, только пока у объекта нет проиндексированных файлов
    from ..projects import leftover_state as _leftover_state
    _lo_state = _leftover_state(project)
    _keep_broken_state(project)                 # круг 3: нечитаемый реестр — копия рядом, а не молчаливое обнуление
    state = read_state(project)
    if not files and state.get("current_file") and state.get("status") in ("running", "error", "paused"):
        return state
    def needs_excel_update(names):
        state.update(status="paused", pid=0, current_file="", message=workbook.update_notice(names))
        write_state(project, state)
        return state

    if not reindex:
        old = workbook.old_books(state)
        if old:
            return needs_excel_update(old)
        # Проверять до загрузки модели и до первой записи данных поиска.
        total = state.get("total_chunks", 0)
        if type(total) is not int or total < 0:
            state.update(status="error", pid=0, message="Повреждён счётчик фрагментов базы. "
                         "Индексация не начата. Проверьте копию базы. Загрузки сохранены.")
            write_state(project, state)
            return state
        if type(state.get("done_chunks")) is not int or state["done_chunks"] < 0:
            state["done_chunks"] = total
    # ТИП ОБЪЕКТА ФИКСИРУЕТСЯ ПРИ ПЕРВОМ ЗАПУСКЕ (v0.30.3). Раньше «⏯ Продолжить»
    # брал тип из переключателя интерфейса на момент нажатия: переключил
    # площадной↔линейный посреди проекта — и остаток файлов размечался по ДРУГОМУ
    # составу разделов ПП-87, в одной базе смешивались две разметки. Теперь
    # возобновление всегда идёт с типом из состояния проекта; сменить тип может
    # только полная переиндексация (reindex=True).
    _stored_ot = state.get("object_type")
    inventory = load_inventory(project) or {}
    scheme = section_scheme(state, inventory)
    overrides = inventory.get("overrides") or {}
    # Резолвим ТОЛЬКО переменную object_type для классификации; в state тип пишем
    # НИЖЕ (после префлайта диска / после drop_collection), чтобы не залочить тип,
    # если прогон оборвётся до какой-либо индексации (находка ревью).
    if reindex:
        pass  # новый тип фиксируется после ФАКТИЧЕСКОГО drop_collection
    elif _stored_ot and _stored_ot != object_type:
        print(f"[indexer] тип объекта зафиксирован при первом запуске: «{_stored_ot}» — "
              f"переключатель «{object_type}» проигнорирован (смена типа — только "
              f"полная переиндексация)", flush=True)
        object_type = _stored_ot
    # ЖЁСТКИЙ КРАШ прошлого прогона (диск переполнен/выключение/kill процесса):
    # статус остался «running», а файл в current_file мог быть записан ЧАСТИЧНО.
    # Помечаем его error — иначе при возобновлении дедуп по doc_sha посчитал бы
    # его «дубликатом» (частичные чанки уже в базе) и файл навсегда остался бы
    # неполным. (Кнопка «Стоп» делает это сама; краш — не делает.)
    _crash_cur = state.get("current_file") if state.get("status") in ("running", "paused", "error") else ""
    if _crash_cur and state.get("files", {}).get(_crash_cur, {}).get("status") \
            not in ("done", "skipped"):
        state.setdefault("files", {})[_crash_cur] = {
            "status": "error", "chunks": 0,
            "error": "прошлый прогон прерван аварийно — файл будет переиндексирован целиком",
        }
        print(f"[indexer] прошлый прогон упал на «{_crash_cur}» — файл будет "
              f"переиндексирован целиком", flush=True)
    # ПРЕФЛАЙТ ДИСКА: индексация пишет гигабайты (Qdrant+кэши) — при <1 ГБ
    # свободного места падение неизбежно (sqlite «database or disk is full»),
    # и лучше отказаться сразу с ПОНЯТНОЙ причиной.
    try:
        import shutil as _sh
        from ..paths import data_root as _dr
        _free_gb = _sh.disk_usage(str(_dr())).free / 2**30
    except Exception:  # noqa: BLE001
        _free_gb = 1e9
    if _free_gb < 1.0:
        state.update({"status": "error", "pid": 0,
                      "message": (f"ДИСК ПЕРЕПОЛНЕН: на диске с данными свободно "
                                  f"{_free_gb:.1f} ГБ. Освободите минимум 2-3 ГБ "
                                  f"(корзина, загрузки, временные файлы) и нажмите "
                                  f"«▶ Индексировать». Данные приложения: {_dr()}")})
        write_state(project, state)
        return state
    # ФИКСАЦИЯ ТИПА за проектом (первый запуск): только теперь, когда префлайт
    # диска пройден и мы реально приступаем — иначе тип залочился бы даже при
    # отказе на переполненном диске (находка ревью). reindex-случай пишет тип
    # после drop_collection ниже.
    if not reindex and not state.get("object_type"):
        state["object_type"] = object_type
    if not reindex:
        state["section_scheme"] = scheme
    state.update({
        "status": "running", "pause_requested": False, "pid": os.getpid(),
        "total_files": len(files), "done_files": 0,
        "current_file": "", "message": server_note or "Подготовка…",
    })
    state.pop("reindex_blocked", None)          # v0.63 (круг 2): отказ прошлой переиндексации — не про этот запуск
    state.setdefault("files", {})
    state.setdefault("total_chunks", 0)
    state.pop("batch_files", None)
    previous = _registry_counts(state)
    if previous is not None and previous["chunks"] == state["total_chunks"]:
        state["done_chunks"] = previous["chunks"]
    state.setdefault("done_chunks", 0)
    write_state(project, state)

    # v0.63, D-14: данные поиска удалённого объекта с тем же именем — удалить ДО первой индексации нового (иначе старые
    # фрагменты смешались бы с новыми); не удалось — индексацию не начинать
    _lo_err, _lo_dropped = _drop_leftover(project, cfg, _lo_state)
    if _lo_err:
        state.update({"status": "error", "pid": 0, "message": _lo_err})
        write_state(project, state)
        return state
    if _lo_dropped:                      # в базе объекта теперь пусто — отметок «уже в базе» быть не должно
        state.update({"files": {}, "done_files": 0, "total_chunks": 0, "done_chunks": 0})
        write_state(project, state)

    if state.get("edition_conflict") and (not reindex or not files):
        from .registry_sync import pause_editions
        pause_editions(state, state["edition_conflict"])
        write_state(project, state)
        return state

    # Нет файлов — не грузим модель (2 ГБ), сразу понятное сообщение.
    if not files:
        _finish_counts(state, 0)
        if not reindex and _can_restore_search(state):
            return _restore_text_search(project, cfg, state, paths["root"])
        state["status"] = "done"
        state["message"] = ("Нет файлов для индексации. Загрузите файлы проекта "
                            "в Модуле 1 (поддерживаются pdf/docx/xlsx/txt).")
        if reindex:                              # круг 3: сказать, что произошло на самом деле, — база не стёрта
            from .reindex_guard import EMPTY_UPLOADS
            state["message"] = EMPTY_UPLOADS
        write_state(project, state)
        return state

    # v0.63 (круг 2, R-D63-01): стирание базы теперь настоящее, а исходники после индексации программа удаляет — перед
    # стиранием сверяем документы базы с загрузками; нет части документов и нет явного подтверждения — база не трогается
    if reindex and not _reindex_allowed(project, cfg, state, confirm_lost):
        return state

    def read_pages(fpath):
        return extract_file(
            fpath,
            ocr=cfg.get("ocr.enabled", True),
            min_text_chars=cfg.get("ocr.min_text_chars", 200),
            lang=cfg.get("ocr.lang", "rus+eng"),
            max_pages=int(cfg.get("ocr.max_pages", 0)),
        )

    def file_section(fpath, rel):
        section = overrides.get(rel)
        if not section or section == "UNKNOWN":
            cls = classify_filename(fpath.name, object_type, top=1, scheme=scheme)
            section = cls[0]["code"] if cls else "UNKNOWN"
        return section

    def prepare_chunks(rel, section, sha, pages):
        vectors = None
        chunks = build_chunks(
            project=project, file_rel=rel, section_code=section,
            object_type=object_type, scheme=scheme,
            doc_sha=sha, pages=pages,
            size=cfg.get("chunking.size", 1200),
            overlap=cfg.get("chunking.overlap", 200),
            min_chunk=cfg.get("chunking.min_chunk", 80),
            mode=str(cfg.get("chunking.mode", "char")),
            target_tokens=int(cfg.get("chunking.target_tokens", 512)),
            chars_per_token=float(cfg.get("chunking.chars_per_token", 3.2)),
            contextual=bool(cfg.get("chunking.contextual", False)),
        )
        if chunks:
            # contextual retrieval: эмбеддится текст С префиксом раздела
            # (embed_text), показ-текст payload["text"] остаётся чистым
            vectors = embedder.embed_documents(
                [c.get("embed_text") or c["text"] for c in chunks])
        return chunks, vectors

    prepared: dict[Path, tuple[str, int, int]] = {}

    def prepare_reindex():
        # Одного наличия файла мало. У скана может отсутствовать OCR, у нового
        # тома — текст. Сохраняем именно проверенные фрагменты и векторы, чтобы
        # после удаления старой коллекции не читать исходник и не запускать OCR заново.
        for n, path in enumerate(files, 1):
            rel = str(path.relative_to(upload_dir))
            if read_state(project).get("pause_requested"):
                raise RuntimeError("проверка остановлена пользователем")
            state["message"] = f"Проверка перед переиндексацией {n}/{len(files)} — {rel}"
            if server_note:
                state["message"] += " " + server_note
            write_state(project, state)
            try:
                raw = _file_sha256(path)
                if not raw:
                    raise RuntimeError("файл недоступен")
                pages = read_pages(path)
                if getattr(pages, "unread_pages", None):
                    raise RuntimeError(pages.problem())
                section = file_section(path, rel)
                chunks, vectors = prepare_chunks(rel, section, doc_fingerprint(pages), pages)
                if not chunks:
                    raise RuntimeError("В загруженной версии нет текста для поиска. Проверьте содержимое файла и OCR.")
                if np.shape(vectors) != (len(chunks), embedder.dim) or not np.isfinite(vectors).all():
                    raise RuntimeError("модель не вернула корректные векторы для всех фрагментов")
                packed = zlib.compress(json.dumps([pages, chunks], ensure_ascii=False).encode("utf-8"), 1)
                prepared[path] = raw, stage.tell(), len(packed)
                stage.write(packed)
                np.save(stage, vectors, allow_pickle=False)
            except Exception as exc:
                raise RuntimeError(f"«{rel}» — {exc}") from exc
        stage.flush()
        verify_uploads()

    def verify_uploads():
        if _iter_source_files(upload_dir) != files or any(
                _file_sha256(path) != info[0] for path, info in prepared.items()):
            raise RuntimeError("состав или содержимое загруженных файлов изменились за время проверки")
        if read_state(project).get("pause_requested"):
            raise RuntimeError("проверка остановлена пользователем")

    def read_prepared(path):
        _, offset, size = prepared[path]
        stage.seek(offset)
        pages, chunks = json.loads(zlib.decompress(stage.read(size)))
        return pages, chunks, np.load(stage, allow_pickle=False)

    def staged_rows():
        for i, path in enumerate(files, 1):
            if read_state(project).get("pause_requested"):
                raise RuntimeError("проверка остановлена пользователем")
            rel = str(path.relative_to(upload_dir))
            state["message"] = f"Создание новой коллекции {i}/{len(files)} — {rel}"
            write_state(project, state)
            yield (rel, prepared[path][0], file_section(path, rel), detect_version_hint(path.name) or "",
                   *read_prepared(path))

    # 2) Загрузка модели эмбеддингов и БД — в защите от ошибок (частая причина
    #    «зависания»: не доустановлены зависимости или первый раз качается модель).
    model_name = str(cfg.get("embedding.model", cfg.get("embeddings.model", "BAAI/bge-m3")))
    reranker_name = str(cfg.get("reranker.model", "BAAI/bge-reranker-v2-m3"))
    from ..core.model_cache import EMBEDDING, RERANKER, offline_required, prepare_model

    models = [(model_name, "embedding")]
    if cfg.get("reranker.enabled", True):
        models.append((reranker_name, "reranker"))
    for name, role in models:
        # Если одну модель назначили на обе роли, каталоги могут различаться.
        default_role = "reranker" if name == RERANKER else "embedding"
        if role == default_role and _hf_model_cached(name):
            continue
        state["message"] = f"Подготовка модели {name} (ход — кнопка «Журнал» на вкладке БАЗА)…"
        write_state(project, state)
        try:
            prepare_model(name, role=role)
            print(f"[indexer] Файлы модели {name} найдены.", flush=True)
        except Exception as e:  # noqa: BLE001
            print(f"[indexer] не удалось подготовить {name}: {e}", flush=True)
            if role == "embedding" and name == EMBEDDING:
                # После явного отказа не повторяем скачивание через конструктор.
                state.update(status="error", pid=0, current_file="",
                             message=f"Не удалось подготовить модель поиска {name}. "
                                     f"{e} Проверьте файлы и повторите индексацию.")
                write_state(project, state)
                return state
    if _hf_model_cached(model_name):
        state["message"] = f"Загрузка модели {model_name} с диска (кэш найден)…"
    elif offline_required():
        state["message"] = f"Проверяю местные файлы {model_name}. Загрузка из сети отключена."
    else:
        state["message"] = f"Загрузка модели {model_name}. Подробности в журнале на вкладке БАЗА."
    write_state(project, state)
    print(f"[indexer] {state['message']}", flush=True)
    try:
        from .embeddings import Embedder
        from .vectorstore import VectorStore
        embedder = Embedder(cfg)
        _ = embedder.dim  # триггерим фактическую загрузку модели здесь, под try
        store = VectorStore(cfg, dim=embedder.dim)
        if reindex:
            try:
                import numpy as np
                import zlib
                prepare_reindex()
            except Exception as e:  # noqa: BLE001 — любая неполнота до сброса оставляет прежнюю коллекцию
                store.close()
                state.update(status="paused", pid=0, current_file="",
                             message=f"⚠ Переиндексация не начата, база не тронута. {e} "
                                     "Проверьте исходники и повторите переиндексацию.")
                print(f"[indexer] {state['message']}", flush=True)
                write_state(project, state)
                return state
            # Не держим одновременно в памяти действующую базу и рабочую копию.
            # Вторую сверку выполняем тем же подключением, которым затем меняем коллекцию.
            def still_allowed():
                return _reindex_allowed(project, cfg, state, confirm_lost, store=store)

            if local_replace:
                from .safe_reindex import replace_local, _update_counts
                try:
                    if not replace_local(project, store, state, staged_rows(), object_type, scheme,
                                         verify_uploads, still_allowed):
                        store.close()
                        return state
                except Exception as exc:
                    store.close()
                    reason = str(exc)[:280] or type(exc).__name__
                    if isinstance(exc, PermissionError):
                        reason = "файл базы занят другой программой (storage.sqlite). Закройте файл и повторите."
                    # При неудачном откате восстановление заблокирует запись поверх журнала до сверки.
                    from .safe_reindex import recover_pending
                    try:
                        recover_pending()
                    except Exception as recovery_error:
                        state.update(status="error", pid=0, message=f"Восстановление индекса: {recovery_error}")
                        print(f"[indexer] {state['message']}", flush=True)
                        return state
                    _update_counts(state, keep_chunks=True)
                    state.update(status="error", pid=0, current_file="",
                                 message=f"✗ Переиндексация не начата, база не стёрта: {reason}")
                    write_state(project, state)
                    return state
            else:
                if not still_allowed():
                    store.close()
                    return state
                try:
                    dropped = store.drop_collection(project)
                except RuntimeError as e:
                    # круг 2 (R-D63-04): причина по делу (раньше — «Не удалось загрузить модель/векторную БД: … 'C:\…
                    # Проверьте, что установлены зависимости (запустите install.bat…»). Коллекцию возвращаем в список
                    # базы: её файл остался, поиск работает по прежним данным
                    print(f"[indexer] переиндексация с нуля не начата: {e}", flush=True)
                    try:
                        store.ensure_collection(project)
                    except Exception as e2:  # noqa: BLE001
                        print(f"[indexer] коллекция не возвращена в список базы: {e2}", flush=True)
                    store.close()
                    state.update({"status": "error", "pid": 0,
                                  "message": f"✗ Переиндексация не начата, база не стёрта: {e}"})
                    write_state(project, state)
                    return state
                try:  # BM25-кэш от старой коллекции больше не валиден
                    (paths["root"] / "bm25_corpus.pkl").unlink(missing_ok=True)
                except OSError:
                    pass
                print(f"[indexer] переиндексация с нуля: коллекция "
                      f"{'удалена' if dropped else 'отсутствовала'}", flush=True)
                state.pop("edition_conflict", None)
                state["files"] = {}          # снять отметки «done/skipped» — обработать всё заново
                state["done_files"] = 0
                state["total_chunks"] = 0
                state["done_chunks"] = 0
                # тип объекта фиксируется ровно в момент, когда старая разметка
                # реально уничтожена (см. комментарий у _stored_ot выше)
                state["object_type"] = object_type
                state["section_scheme"] = scheme
                write_state(project, state)
        if not local_replace:
            store.ensure_collection(project)
            # круг 3 (R2-01): реестр из zip ещё не сверен с базой либо файл реестра был повреждён — привести реестр к
            # тому, что действительно лежит в базе, прежде чем решать, какие файлы «уже проиндексированы»
            _sync_registry_with_base(project, state, store)
            from . import registry_sync as rs
            if rs.pending(state) or state.get("edition_conflict"):
                store.close()
                if state.get("edition_conflict"):
                    rs.pause_editions(state, state["edition_conflict"])
                else:
                    state.update(status="paused", pid=0, message="Сверка с базой не завершена. Исходники сохранены.")
                write_state(project, state)
                return state
            if not reindex and any(i.get("status") == "done" for i in state["files"].values()):
                docs = rs.base_documents(store, project)
                # Сверка после переноса может восстановить документы из самой коллекции.
                old = workbook.old_books(state) or [n for n, doc in docs.items() if workbook.outdated(n, doc)]
                if old:
                    store.close()
                    return needs_excel_update(old)
                rs.legacy_signatures(project, state)
                problems = rs.find_conflicts(state["files"], docs)
                if problems:
                    store.close()
                    rs.pause_editions(state, problems)
                    write_state(project, state)
                    return state
                known_shas = {i["doc_sha"] for i in docs.values() if i.get("doc_sha")}
            else:
                known_shas = store.existing_doc_shas(project)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        err = str(e)
        hint = ""
        if ("float8" in err) or ("PreTrainedModel" in err) or ("Could not import module" in err):
            hint = ("НЕСОВМЕСТИМОСТЬ ВЕРСИЙ: установлен слишком новый transformers для "
                    "torch 2.6. Запустите install.bat ещё раз — он поставит совместимые "
                    "версии (transformers<4.50, sentence-transformers<3.4). ")
        state["status"] = "error"
        state["message"] = (
            f"{hint}Не удалось загрузить модель/векторную БД: {e}. "
            f"Проверьте, что установлены зависимости (запустите install.bat ещё раз — "
            f"возможно, из-за обрыва сети не доустановились sentence-transformers/qdrant), "
            f"и есть интернет для первой загрузки модели bge-m3. "
            f"Подробности — кнопка «Журнал» на вкладке БАЗА."
        )
        write_state(project, state)
        return state

    if not local_replace:
        state["message"] = "Модель загружена. Индексация…"
        write_state(project, state)

    index_changed = False  # были ли записи/удаления чанков (для инвалидации BM25-кэша)

    def _mark_changed() -> None:
        # BM25-кэш валидируется только по числу точек — правка файла с тем же
        # итоговым числом чанков оставила бы поиску устаревший корпус. Удаляем pkl
        # СРАЗУ при первом изменении (а не в конце): так покрыты и критический
        # сбой, и жёсткое убийство процесса.
        nonlocal index_changed
        if not index_changed:
            index_changed = True
            try:
                (paths["root"] / "bm25_corpus.pkl").unlink(missing_ok=True)
            except OSError:
                pass

    _last_skip_write = 0.0
    try:
        # После отказа полной переиндексации в базе старая редакция, в загрузках
        # новая под тем же именем. Обычный запуск не должен пропустить её и удалить.
        conflict = _changed_upload(files, upload_dir, state) if not reindex else ""
        if conflict:
            store.close()
            from .safe_reindex import _update_counts
            _update_counts(state, keep_chunks=True)
            state.update(status="paused", pid=0, current_file="",
                         message=f"Файл «{conflict}» изменён или его совпадение с базой не подтверждено. "
                                 "В поиске осталась прежняя редакция. Исходники сохранены. "
                                 "Для замены соберите полный комплект и нажмите «♻ Переиндексировать заново».")
            write_state(project, state)
            return state
        counts = _registry_counts(state)
        if not reindex and (counts is None or counts["chunks"] != state.get("total_chunks")):
            store.close()
            reason = ("Не удалось подтвердить состав реестра." if counts is None else
                      "Число фрагментов расходится с реестром.")
            state.update(status="paused", pid=0, current_file="",
                         message=reason + " Догрузка остановлена до сверки. "
                                 "Файлы сохранены. Сначала проверьте копию базы.")
            write_state(project, state)
            return state

        # При переносе проекта без коллекции в реестре могут остаться только
        # отметки skipped. Прежде чем пропустить повтор, нужен сам оригинал.
        def index_one(fpath, rel, finfo):
            was_error = finfo.get("status") == "error"
            section = file_section(fpath, rel)
            ver = detect_version_hint(fpath.name) or ""
            # БЫСТРЫЙ ПУТЬ для побайтовых дубликатов (один том в разных папках,
            # повторная загрузка): sha256 сырых байтов считается за мс, а полный
            # парсинг+OCR дубля стоил от секунд до десятков минут (скан) — и лишь
            # затем дедуп по doc_sha его отбрасывал. Побайтно идентичный файл даёт
            # идентичное извлечение → тот же doc_sha → итог тот же «skipped».
            raw_sha = prepared[fpath][0] if stage is not None else _file_sha256(fpath)
            if not was_error and raw_sha:
                _owner = _raw_sha_owner(state, raw_sha)
                if _owner and _owner != rel:
                    state["files"][rel] = {"status": "skipped", "chunks": 0,
                                           "section": section, "version": ver,
                                           "raw_sha": raw_sha,
                                           "reason": f"дубликат файла ({_owner})"}
                    return
            if stage is None:
                pages = read_pages(fpath)
            else:
                pages, chunks, vectors = read_prepared(fpath)
            if getattr(pages, "unread_pages", None):
                # Нельзя считать дубликатом или сохранить в поиске только доступную часть скана.
                # «error» и «empty» сохраняют загрузку и допускают повторную индексацию.
                info = {"chunks": 0, "section": section, "version": ver, "raw_sha": raw_sha,
                        "total_pages": pages.total_pages,
                        "unread_pages": {str(n): reason for n, reason in sorted(pages.unread_pages.items())}}
                if pages:
                    info.update(status="error", error=pages.problem() + " Этот файл не добавлен в поиск.")
                else:
                    info.update(status="empty", reason=EMPTY_REASON)
                state["files"][rel] = info
                return
            sha = doc_fingerprint(pages)
            # подпись содержимого для контентного сравнения версий (пункт 4).
            # Кэш по doc_sha: simhash+minhash — ~1 c чистого Python на файл,
            # при reindex неизменённого контента переиспользуем готовую подпись.
            try:
                from ..ingest.dedup import content_signature
                from ..versioning.versions import save_content_sig, load_content_sigs
                _prev_sig = load_content_sigs(project).get(fpath.name) or {}
                if _prev_sig.get("doc_sha") != sha:
                    _sig = content_signature(pages)
                    _sig["doc_sha"] = sha
                    save_content_sig(project, fpath.name, _sig)
            except Exception:  # noqa: BLE001
                pass
            # Файл ранее падал (ошибка/жёсткий «Стоп»): подчищаем возможные
            # полузаписанные чанки и УБИРАЕМ его sha из дедуп-набора — иначе
            # known_shas (снятый ДО удаления) пометил бы файл «дубликатом», и
            # документ ТИХО выпал бы из индекса (чанки удалены, повтора нет).
            if was_error:
                try:
                    store.delete_by_file(project, rel)
                except Exception:  # noqa: BLE001
                    pass
                known_shas.discard(sha)
                _mark_changed()
            if sha in known_shas:
                state["files"][rel] = {"status": "skipped", "chunks": 0,
                                       "section": section, "version": ver,
                                       "raw_sha": raw_sha,
                                       "reason": "дубликат (sha256)"}
                return

            if stage is None:
                chunks, vectors = prepare_chunks(rel, section, sha, pages)
            if chunks:
                try:
                    for chunk in chunks:
                        chunk["payload"]["raw_sha"] = raw_sha
                    store.upsert_chunks(project, chunks, vectors)
                except Exception:
                    # откат частичной записи (OOM/сбой между пачками): иначе
                    # раздел останется недоиндексированным без предупреждения.
                    try:
                        store.delete_by_file(project, rel)
                    except Exception:  # noqa: BLE001
                        pass
                    raise
                known_shas.add(sha)
                _mark_changed()

            state["files"][rel] = {"status": "done", "chunks": len(chunks),
                                   "section": section, "version": ver,
                                   "raw_sha": raw_sha, "doc_sha": sha, **workbook.record(pages)}
            if not chunks:
                # v0.62, D-07: текст не извлечён (скан не распознан, пустой файл) — не «готово», а «пусто»
                state["files"][rel].update(status="empty", reason=EMPTY_REASON)
            state["done_chunks"] = state.get("done_chunks", 0) + len(chunks)
            state["total_chunks"] = state.get("total_chunks", 0) + len(chunks)

        reused = False
        for fpath in (() if local_replace else files):
            rel = str(fpath.relative_to(upload_dir))
            finfo = state["files"].get(rel, {})
            if finfo.get("status") == "done" or (finfo.get("status") == "skipped"
                                                 and _raw_sha_owner(state, finfo.get("raw_sha"))):
                reused = True
                state["done_files"] += 1
                # троттлинг: при возобновлении с сотнями готовых файлов полная
                # перезапись state на КАЖДЫЙ давала O(n²) I/O; пишем раз в секунду
                if time.monotonic() - _last_skip_write >= 1.0:
                    _last_skip_write = time.monotonic()
                    write_state(project, state)
                continue

            # Проверка паузы перед каждым файлом. ВАЖНО: синхронизируем флаг в
            # памяти со свежим значением с диска — иначе следующий write_state
            # затёр бы pause_requested=True, выставленный кнопкой «Стоп» родителем
            # (если сам kill не удался), и остановка терялась бы.
            _fresh_pause = bool(read_state(project).get("pause_requested"))
            state["pause_requested"] = _fresh_pause
            if _fresh_pause:
                state["status"] = "paused"
                state["message"] = "Пауза (возобновляемо)"
                write_state(project, state)
                return state

            state["current_file"] = rel
            state["message"] = f"Обработка: {rel}"
            write_state(project, state)

            try:
                index_one(fpath, rel, finfo)
            except Exception as e:  # noqa: BLE001
                state["files"][rel] = {"status": "error", "chunks": 0, "error": str(e)}
                state["message"] = f"Ошибка в {rel}: {e}"
            # После upsert ошибка записи реестра относится ко всему запуску.
            # Не помечать уже добавленный файл как ошибку чтения и не считать его дважды.
            state["done_files"] += 1
            state["current_file"] = ""
            write_state(project, state)

        _finish_counts(state, len(files))
        text_only = set()
        if not reindex and not cfg.get("storage.keep_sources", False) and not problem_files(state):
            # Перед очисткой уже учтённых загрузок проверяем реальные точки поиска.
            # Наличие записи done со старым числом фрагментов ещё не доказывает,
            # что после переноса сохранилась сама коллекция.
            from ..ingest.supplements import supplement_number
            from .registry_sync import base_documents
            expected = {name: info["chunks"] for name, info in state["files"].items()
                        if info.get("status") == "done"}
            may_clean = any(not supplement_number(path.name) for path in files)
            if may_clean and (reused or any(i.get("status") == "skipped" for i in state["files"].values())):
                actual = base_documents(store, project)
                from .registry_sync import find_conflicts, pause_editions
                text_only = {name for name, info in actual.items() if not info.get("raw_sha")}
                problems = find_conflicts(state["files"], actual, strict=True)
                if problems:
                    store.close()
                    pause_editions(state, problems)
                    write_state(project, state)
                    return state
                if not expected or expected != {name: info["chunks"] for name, info in actual.items()}:
                    store.close()
                    state.update(status="paused", message="Состав поиска расходится с реестром. "
                                 "Файлы сохранены. Проверьте копию базы.")
                    write_state(project, state)
                    return state
        state["status"] = "done"
        state["current_file"] = ""
        state["message"] = (f"Индексация завершена. Файлов в последней загрузке — {len(files)}. "
                            f"Фрагментов в реестре — {state.get('total_chunks', 0)}.")
        state["message"] += problems_note(state)    # v0.62, D-07: ошибки и пустые файлы — числом и именами
        _rr = state.pop("registry_rep", None)       # круги 3–4: список сверялся с базой — сказать, что осталось верным
        if isinstance(_rr, dict):                   # ПОСЛЕ индексации (тома, проиндексированные сейчас, не «недостающие»)
            from .registry_sync import after_indexing_note
            _note = after_indexing_note(_rr, state)
            if _note:
                state["message"] += " " + _note
        # Выбор редакций влияет уже на сбор показателей. Группы прежних томов
        # нельзя пересоздавать по неполной временной папке.
        try:
            from ..versioning.versions import register_supplements
            register_supplements(project, state, files)
        except Exception as exc:  # noqa: BLE001
            state["message"] += f" Не удалось обновить редакции догрузок: {exc}"
        # После обычной загрузки документов поиск в карточке должен быть доступен
        # до первого нейросетевого запроса. При полной локальной замене корпус уже готов.
        search_ready = True
        # Наличие файла ещё не гарантирует, что это целый корпус этого объекта.
        # Возвращённый для повтора исходник сохраняем до успешной замены.
        if not local_replace and any(i.get("status") == "done" for i in state["files"].values()):
            try:
                _prepare_text_search(project, paths["root"], store, state)
            except Exception as exc:
                search_ready = False
                print(f"[indexer] текстовый поиск: {exc}", flush=True)
                state["message"] += (" Не удалось подготовить текстовый поиск. Исходники сохранены. "
                                     "Проверьте базу и свободное место, затем повторите индексацию.")
        # АВТО-СБОР ПОКАЗАТЕЛЕЙ (ТЗ: «в процессе загрузки должны появляться
        # найденные данные») — сразу по завершении индексации, пока store наш;
        # результат виден в БАЗЕ и ДАННЫХ без отдельной кнопки.
        try:
            store.close()
            from ..data.registry import extract_from_index, summary
            extract_from_index(project, cfg)
            s = summary(project)
            state["message"] += (f" Данные собраны: {s['заполнено']} показателей"
                                 + (f", расхождений {s['расхождений']}" if s.get("расхождений") else "")
                                 + " (вкладка ДАННЫЕ).")
        except Exception as e:  # noqa: BLE001
            search_ready = False
            state["message"] += (" Не удалось собрать показатели. Исходники сохранены. "
                                 "Проверьте журнал и повторите сбор в «Данных».")
            print(f"[indexer] сбор показателей: {e}", flush=True)
        # Если после проверки положили новую редакцию, не удалять её как уже обработанную.
        if not search_ready:
            cleaned = ""
        elif (prepared or not cfg.get("storage.keep_sources", False)) and _changed_upload(files, upload_dir, state):
            cleaned = ""
            state["message"] += (" Исходники сохранены. Файлы изменились во время индексации или недоступны, "
                                 "в поиске использована проверенная редакция.")
        else:
            # Нормализованный текст может совпасть при различии сканов, подписей и графики.
            # Такие копии не представлены отдельными фрагментами, поэтому сохраняем их.
            cleanup = []
            kept = 0
            kept_excel = 0
            for path in files:
                rel = str(path.relative_to(upload_dir))
                item = state["files"].get(rel, {})
                owner = _raw_sha_owner(state, item.get("raw_sha")) if item.get("status") == "skipped" else rel
                if owner in text_only:
                    kept += 1
                elif (owner and owner.lower().endswith(workbook.EXTENSIONS)
                      and state["files"].get(owner, {}).get("excel_notes") != []):
                    kept_excel += 1
                elif owner:
                    cleanup.append(path)
            cleaned = _cleanup_sources(cleanup, state, cfg)
            if kept_excel and not cfg.get("storage.keep_sources", False):
                state["message"] += f" Книги Excel с пояснениями сохранены для сверки — {kept_excel}."
            if kept:
                state["message"] += (" В старой базе подтверждён только текст. "
                                     f"Для сверки сохранены исходники — {kept}.")
            if len(cleanup) + kept + kept_excel != len(files) and not cfg.get("storage.keep_sources", False):
                state["message"] += (" Сохранены файлы с совпадающим текстом, но разными исходниками — "
                                     f"{len(files) - len(cleanup) - kept - kept_excel}. Проверьте графику и подписи.")
        if cleaned:
            state["message"] += f" Исходники удалены ({cleaned})."
        write_state(project, state)
        return state
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        state.update(status="error", pid=0)
        try:
            store.close()
        except Exception:
            pass
        _es = str(e).lower()
        if ("no space left" in _es or "disk is full" in _es
                or getattr(e, "errno", None) == 28):
            state["message"] = ("ДИСК ПЕРЕПОЛНЕН — индексация остановлена. Освободите "
                                "минимум 2-3 ГБ на диске с данными приложения и нажмите "
                                "«▶ Индексировать»: прогресс по готовым файлам сохранён, "
                                "прерванный файл будет переиндексирован целиком.")
        else:
            state["message"] = f"Критическая ошибка: {e}. Подробности — в журнале индексации."
        write_state(project, state)
        return state


def start_background(project: str, *, object_type: str | None = None,
                     reindex: bool = False, confirm_lost: str = "") -> int:
    """Запускает индексацию отдельным detached-процессом.

    Процесс продолжит работу даже если вкладка Streamlit закрыта. Для
    возобновления после паузы/перезапуска просто вызвать ещё раз — уже
    готовые файлы пропускаются.
    """
    # Защита от гонки: если процесс уже жив, второй запуск затёр бы pid и оставил
    # процесс-сироту (двойная запись в один embedded-Qdrant). Это касается и
    # reindex — параллельный drop_collection при живой индексации опаснее всего:
    # сначала «⏹ Стоп», затем переиндексация.
    if is_running(project):
        return int(read_state(project).get("pid") or 0)
    _keep_broken_state(project)                 # круг 3: до первой записи состояния (иначе повреждённый файл затирался)
    clear_pause(project)
    # Пред-скан файлов, чтобы число сразу было видно в интерфейсе (не «0/0»).
    paths = project_paths(project)
    upload_dir = paths["uploads"]; upload_dir.mkdir(parents=True, exist_ok=True)
    files = _iter_source_files(upload_dir)
    st0 = read_state(project)
    if st0.get("edition_conflict") and (not reindex or not files):
        from .registry_sync import pause_editions
        pause_editions(st0, st0["edition_conflict"])
        write_state(project, st0)
        return 0
    if not files and (reindex or not _can_restore_search(st0)):
        if st0.get("current_file") and st0.get("status") in ("running", "error", "paused"):
            return 0  # сохранить имя документа для очистки частично записанных фрагментов
        from .reindex_guard import EMPTY_UPLOADS
        _finish_counts(st0, 0)
        st0.update(status="done", message=EMPTY_UPLOADS if reindex else
                   "Нет файлов для индексации. Загрузите файлы в Модуле 1.")
        write_state(project, st0)
        return 0

    # Состояние пишем ДО запуска, чтобы дочерний процесс сразу перезаписывал его
    # своими сообщениями (раньше родитель писал ПОСЛЕ и мог затереть их).
    st = read_state(project)
    st.update({
        "status": "running", "pid": 0,
        "total_files": len(files), "done_files": 0,
        # current_file НЕ обнуляем: если прошлый прогон жёстко упал, здесь лежит
        # имя недописанного файла — дочерний run_indexing прочитает его и пометит
        # error (краш-маркер). Обнуление тут делало краш-маркер мёртвым на
        # GUI-пути: файл оставался «дубликатом» по sha и не переиндексировался.
        "message": (f"Запуск фонового процесса ({len(files)} файлов)…" if files else
                    "Восстанавливаю текстовый поиск по сохранённой базе…"),
    })
    if reindex and load_config().get("qdrant.mode", "embedded") == "server":
        st["message"] += " " + _SERVER_REINDEX_WARNING
    write_state(project, st)

    lp = log_path(project)
    lp.parent.mkdir(parents=True, exist_ok=True)
    logf = open(lp, "wb")  # №10-2: журнал ОБНУЛЯЕТСЯ при каждом запуске; сюда идут stdout/stderr
    logf.write(f"\n===== {_now()} запуск индексации: {project} =====\n".encode("utf-8"))
    logf.flush()

    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    args = [sys.executable, "-m", "pmoos.index.indexer", "--project", project]
    if object_type:
        args += ["--object-type", object_type]
    if reindex:
        args += ["--reindex"]
        if confirm_lost:                        # подтверждение — только этому запуску, нигде не сохраняется
            args += ["--confirm-lost", str(confirm_lost)]
    logf.write(f"команда: {' '.join(args)}\nрабочая папка: {APP_ROOT}\n".encode("utf-8"))
    logf.flush()
    kwargs: dict[str, Any] = {"env": env, "cwd": str(APP_ROOT),
                              "stdout": logf, "stderr": logf}
    if os.name == "nt":
        # CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS
        kwargs["creationflags"] = 0x00000200 | 0x00000008
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(args, **kwargs)
    except Exception as e:  # noqa: BLE001
        # Запуск дочернего python не удался (антивирус/права/битый venv) — раньше
        # это выглядело как «индексация не запускается» без причины.
        err = f"Не удалось запустить фоновый процесс: {e}"
        logf.write((err + "\n").encode("utf-8")); logf.close()
        st = read_state(project)
        st.update({"status": "error", "pid": 0,
                   "message": err + " Частые причины: антивирус блокирует запуск "
                              "python из этой папки, или окружение venv повреждено "
                              "(повторите install.bat). Команда — в журнале."})
        write_state(project, st)
        return 0
    logf.close()  # дескриптор унаследован дочерним процессом

    # Дописываем pid в АКТУАЛЬНОЕ состояние, не затирая сообщений ребёнка.
    st = read_state(project)
    st["pid"] = proc.pid
    if st.get("status") != "running":
        st["status"] = "running"
    write_state(project, st)
    # D-08: ребёнок умер сразу — ошибка с хвостом журнала
    from ..core.bgcheck import watch_start
    watch_start(proc, read_state=lambda: read_state(project), write_state=lambda s: write_state(project, s),
                log_path=lp, label="Индексация")
    return proc.pid


def prefetch_models(project: str, models: list[str] | None = None) -> dict:
    """Скачать в кэш HF сразу ВСЕ локальные модели (эмбеддер + reranker), без
    загрузки в память. Замечание пользователя: «надо скачивать сразу все модели»."""
    cfg = load_config()
    from ..core.model_cache import prepare_model
    embedding = str(cfg.get("embedding.model", cfg.get("embeddings.model", "BAAI/bge-m3")))
    reranker = str(cfg.get("reranker.model", "BAAI/bge-reranker-v2-m3"))
    if not models:
        models = [embedding]
        if cfg.get("reranker.enabled", True):
            models.append(reranker)
    results: dict[str, str] = {}
    state = read_state(project)
    state.update({"status": "running", "pid": os.getpid(),
                  "message": f"Подготовка моделей поиска, всего {len(models)}…"})
    write_state(project, state)
    for i, m in enumerate(models, 1):
        state["message"] = f"Проверка файлов {i}/{len(models)}: {m}…"
        write_state(project, state)
        print(f"[prefetch] {i}/{len(models)}: {m}", flush=True)
        role = "reranker" if m == reranker and (m != embedding or i > 1) else "embedding"
        try:
            status = prepare_model(m, role=role)
            # Повтор того же имени не должен скрывать ошибку первой роли.
            if m not in results or results[m] == "cached":
                results[m] = status
            print(f"[prefetch] {m}: файлы найдены", flush=True)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            results[m] = f"ошибка: {e}"
    ok = all(v in ("cached", "downloaded") for v in results.values())
    parts = "; ".join(f"{m.split('/')[-1]} — {'✅' if v in ('cached', 'downloaded') else v}"
                      for m, v in results.items())
    state["status"] = "done" if ok else "error"
    state["message"] = (("Файлы всех моделей найдены: " if ok else
                         "Не все модели подготовлены (подробности в журнале): ") + parts)
    write_state(project, state)
    return results


def start_prefetch_background(project: str) -> int:
    """Скачивание всех моделей отдельным фоновым процессом (журнал и «пульс» — общие)."""
    # НЕ затираем состояние идущей индексации (находка аудита): у скачивания и
    # индексации один файл состояния — запуск скачивания посреди индексации
    # перезаписал бы её прогресс и pid
    if is_running(project):
        print("[indexer] идёт индексация — скачивание моделей не запускаю", flush=True)
        return 0
    st = read_state(project)
    st.update({"status": "running", "pid": 0, "current_file": "",
               "message": "Запуск фонового скачивания моделей…"})
    write_state(project, st)
    lp = log_path(project)
    lp.parent.mkdir(parents=True, exist_ok=True)
    logf = open(lp, "wb")  # журнал обнуляется и при предзагрузке моделей
    logf.write(f"\n===== {_now()} скачивание моделей: {project} =====\n".encode("utf-8"))
    logf.flush()
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    args = [sys.executable, "-m", "pmoos.index.indexer", "--project", project, "--prefetch-models"]
    kwargs: dict[str, Any] = {"env": env, "cwd": str(APP_ROOT), "stdout": logf, "stderr": logf}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000200 | 0x00000008
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(args, **kwargs)
    logf.close()
    st = read_state(project)
    st["pid"] = proc.pid
    if st.get("status") != "running":
        st["status"] = "running"
    write_state(project, st)
    from ..core.bgcheck import watch_start   # D-08
    watch_start(proc, read_state=lambda: read_state(project), write_state=lambda s: write_state(project, s),
                log_path=lp, label="Скачивание моделей")
    return proc.pid


def progress_summary(project: str) -> dict:
    st = read_state(project)
    counts = display_counts(st)
    total_f = counts["total_files"]
    done_f = counts["done_files"]
    pct = min(100.0, done_f / total_f * 100.0) if total_f else 0.0
    status = st.get("status", "idle")
    running = is_running(project)
    message = counts.get("message", st.get("message", ""))

    def _age_sec(ts: str) -> float:
        try:
            return max(0.0, (datetime.now() - datetime.fromisoformat(ts)).total_seconds())
        except Exception:  # noqa: BLE001
            return 1e9

    hb_age = _age_sec(st.get("heartbeat") or st.get("updated_at") or "")

    # хвост журнала нужен только в аварийных ветках — не читаем файл на каждый
    # рендер вкладки (вызов идёт при каждом rerun приложения)
    # 1) Статус «running», но процесс МЁРТВ → упал (если бы он завершился сам,
    #    он бы выставил done/error перед выходом). Показываем конец журнала.
    if status == "running" and not running:
        status = "error"
        tail = log_tail(project, 12)
        message = ("Фоновый процесс индексации завершился аварийно. Частые причины: "
                   "ПЕРЕПОЛНЕН ДИСК (см. «disk is full»/«No space left» в журнале ниже — "
                   "освободите 2-3 ГБ и нажмите «▶ Индексировать»), не доустановлены "
                   "зависимости (повторите install.bat) или прервалась загрузка модели "
                   "bge-m3. Конец журнала:\n\n" + (tail or "(журнал пуст)"))
    # 2) Процесс числится живым, но «пульс» не обновлялся > 2 минут → завис.
    elif status == "running" and running and hb_age > 120:
        status = "error"
        tail = log_tail(project, 12)
        message = (f"Процесс индексации не подаёт признаков жизни {int(hb_age)} с "
                   f"(пульс обновляется каждые 5 с). Нажмите «Сбросить статус» и "
                   f"запустите заново. Конец журнала:\n\n" + (tail or "(журнал пуст)"))
    return {
        "status": status,
        "files_done": done_f, "files_total": total_f,
        "chunks_done": counts["done_chunks"],
        "count_warning": counts.get("count_warning", ""),
        "batch_files": st.get("batch_files") if status == "done" else None,
        "registry_documents": counts.get("registry_documents"),
        "percent": round(pct, 1),
        "current_file": st.get("current_file", ""),
        "message": message,
        "running": running,
        "heartbeat_age": round(hb_age, 1),
    }


def _main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Фоновая индексация STR.RAG")
    ap.add_argument("--project", required=True)
    ap.add_argument("--object-type", default=None)
    ap.add_argument("--prefetch-models", action="store_true",
                    help="Скачать все локальные модели (эмбеддер + reranker) и выйти")
    ap.add_argument("--reindex", action="store_true",
                    help="Переиндексация с нуля: удалить коллекцию и обработать всё заново "
                         "(нужно при смене режима чанкинга)")
    ap.add_argument("--confirm-lost", default="",
                    help="Подпись перечня документов базы, которых нет в загрузках и которые пропадут из поиска "
                         "при --reindex (её печатает отказ переиндексации). Без подписи база не стирается")
    a = ap.parse_args()
    print(f"[indexer] процесс запущен, pid={os.getpid()}", flush=True)
    _start_heartbeat(a.project)  # «пульс» — сразу, ещё до тяжёлых импортов
    try:
        if a.prefetch_models:
            prefetch_models(a.project)
        else:
            run_indexing(a.project, object_type=a.object_type, reindex=a.reindex,
                         confirm_lost=a.confirm_lost)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        st = read_state(a.project)
        st["status"] = "error"
        st["message"] = f"Аварийное завершение: {e}. Подробности — в журнале индексации."
        write_state(a.project, st)
        return 1
    return 0


# ─────────── v0.63 (круг 3): повреждённый реестр индексации; реестр и база ───────────
def _keep_broken_state(project: str) -> str:
    """index_state.json есть, но не читается (обрезан, испорчен): раньше любой запуск индексации молча заменял его
    пустым (так и в main). Чтение — с повторами; не прочитался — копия кладётся рядом
    (index_state_повреждён_<время>.json), а новый реестр начинается с отметкой registry_lost: процесс индексации
    восстановит список документов по самой базе и скажет об этом. → имя копии или «» (файл читается или его нет)."""
    import shutil
    p = project_paths(project)["index_state"]
    if not p.exists():
        return ""
    for _ in range(5):
        try:
            if isinstance(json.loads(p.read_text(encoding="utf-8")), dict):
                return ""
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.1)
    kept = p.with_name(f"index_state_повреждён_{datetime.now():%Y%m%d-%H%M%S}.json")
    try:
        shutil.copy2(p, kept)
        name = kept.name
    except OSError as e:
        print(f"[indexer] копия повреждённого реестра не сделана: {e}", flush=True)
        name = "копия не сделана"
    print(f"[indexer] файл реестра индексации объекта «{project}» повреждён и не читается — копия: {name}; список "
          f"документов будет восстановлен по базе поиска", flush=True)
    write_state(project, {"status": "idle", "pause_requested": False, "total_files": 0, "done_files": 0,
                          "total_chunks": 0, "done_chunks": 0, "files": {}, "registry_lost": name,
                          "message": (f"⚠ Список проиндексированных документов был повреждён (копия: {name}). Он "
                                      f"восстановится по базе поиска при запуске индексации.")})
    return name


def _sync_registry_with_base(project: str, state: dict, store) -> None:
    """Реестр ждёт сверки (объект загружен из zip либо файл реестра был повреждён) — привести его к документам базы
    тем же подключением. Сбой сверки индексацию не роняет: отметки остаются, сверка повторится."""
    from . import registry_sync as RS
    if not RS.pending(state):
        return
    keep = {k: state.get(k) for k in ("status", "pid", "total_files", "done_files", "current_file")}   # ход этого запуска
    try:
        RS.legacy_signatures(project, state)
        rep = RS.reconcile(state, RS.base_documents(store, project))
    except Exception as e:  # noqa: BLE001
        print(f"[indexer] список документов не сверен с базой поиска: {e}", flush=True)
        return
    if state.get("edition_conflict"):
        write_state(project, state)
        return
    print(f"[indexer] {rep['message']}", flush=True)
    if not rep["clean"] or rep.get("lost_copy") or rep.get("restored"):
        state["registry_rep"] = RS.pending_note(rep)
    state.update(keep)
    state["message"] = "Список документов сверен с базой. Индексация…"
    write_state(project, state)


# ─────────── v0.63 (круг 2, R-D63-01): сверка перед «♻ Переиндексировать заново» ───────────
def _reindex_allowed(project: str, cfg, state: dict, confirm_lost: str, store=None) -> bool:
    """True — базу объекта можно стирать: все её документы есть в загрузках либо перечень потерь подтверждён
    (confirm_lost == подпись перечня). False — нельзя: база не тронута, в state записаны причина и перечень
    (reindex_blocked), статус «paused» («▶ Индексировать» по-прежнему добавит новые файлы без стирания)."""
    from . import reindex_guard as RG
    own = store is None
    try:
        if own:
            from .vectorstore import VectorStore
            store = VectorStore(cfg, dim=1024)
        try:
            base = store.existing_files(project)
        finally:
            if own:
                store.close()
        blk = RG.check(project, base_files=base, state=state)
    except Exception as e:  # noqa: BLE001 — сверка не удалась: не стирать
        print(f"[indexer] переиндексация с нуля отменена — сверка не выполнена: {e}", flush=True)
        state.pop("reindex_blocked", None)
        state.update({"status": "paused", "pid": 0,
                      "message": ("⚠ Переиндексация не начата, база не тронута: не удалось сверить документы базы с "
                                  f"загрузками ({str(e)[:200]}). Повторите позже. «▶ Индексировать» добавит новые "
                                  "файлы без стирания базы.")})
        write_state(project, state)
        return False
    if blk["lost"] and str(confirm_lost or "") != blk["sig"]:
        msg = RG.message(blk)
        print(f"[indexer] переиндексация с нуля отменена: {msg} Подпись перечня для подтверждения "
              f"(--confirm-lost): {blk['sig']}", flush=True)
        state.update({"status": "paused", "pid": 0,
                      "message": "⚠ Переиндексация не начата. " + msg,
                      "reindex_blocked": {"in_base": blk["in_base"], "in_uploads": blk["in_uploads"],
                                          "lost": blk["lost"], "sig": blk["sig"], "message": msg}})
        write_state(project, state)
        return False
    if blk["lost"]:
        print(f"[indexer] переиндексация с нуля: потеря {len(blk['lost'])} документов подтверждена пользователем "
              f"({', '.join(blk['lost'][:10])})", flush=True)
    return True


# ─────────── v0.63, D-14: остатки базы удалённого объекта с тем же именем ───────────
def _drop_leftover(project: str, cfg, lo_state: str = "") -> "tuple[str, bool]":
    """Отметка об остатках базы действует (projects.leftover_state == «active») — удалить коллекцию объекта (она от
    удалённого тёзки) и снять отметку. → (текст ошибки или «», удалена ли коллекция). Ошибка — индексацию не начинать:
    смешались бы два объекта.
    Круг 2 (R-D63-02): отметка, пережившая первую индексацию (её не удалось снять), НЕ действует — в базе уже
    собственные данные объекта, а исходники после индексации удалены: восстановить было бы не из чего."""
    from ..projects import clear_leftover_flag, collection_listed, leftover_state
    lo_state = lo_state or leftover_state(project)
    if lo_state == "none":
        return "", False
    if lo_state != "active":
        clear_leftover_flag(project)
        print("[indexer] отметка об остатках базы устарела (у объекта есть свои проиндексированные файлы или реестр "
              "индексации не читается) — данные поиска не удаляются", flush=True)
        return "", False
    dropped = False
    try:
        if collection_listed(project):
            from .vectorstore import VectorStore
            store = VectorStore(cfg, dim=1024)
            try:
                dropped = bool(store.drop_collection(project))
            finally:
                store.close()
        if collection_listed(project):
            raise RuntimeError("коллекция осталась в базе после удаления")
    except Exception as e:  # noqa: BLE001
        print(f"[indexer] данные поиска удалённого объекта «{project}» не удалены: {e}", flush=True)
        return (f"✗ Индексация не начата: в базе остались данные поиска удалённого объекта с таким же именем, удалить "
                f"их не удалось ({str(e)[:200]}). Закройте второе окно программы, дождитесь конца других задач и "
                f"запустите индексацию снова."), False
    clear_leftover_flag(project)                # не снялась — безвредно: после первой индексации она не действует
    try:
        (project_paths(project)["root"] / "bm25_corpus.pkl").unlink(missing_ok=True)
    except OSError:
        pass
    print(f"[indexer] данные поиска удалённого объекта с тем же именем: "
          f"{'удалены' if dropped else 'в базе уже отсутствовали'}", flush=True)
    return "", dropped


# ─────────── v0.62, D-07: проблемные файлы индексации ───────────
EMPTY_REASON = ("текст не извлечён (скан не распознан — проверьте, что установлен Tesseract с русским языком, "
                "или файл пустой) — в поиске его нет")


def problem_files(state: dict) -> list[dict]:
    """Файлы с ошибкой или без текста: [{"file", "status", "error"}] — для вкладки БАЗА."""
    out = []
    for rel, fi in (state.get("files") or {}).items():
        if isinstance(fi, dict) and fi.get("status") in ("error", "empty"):
            out.append({"file": rel, "status": fi["status"],
                        "error": str(fi.get("error") or fi.get("reason") or "")[:300]})
    return out


def problems_note(state: dict) -> str:
    """« Проиндексировано N; с ошибкой K: …; без текста M: … — исходники сохранены.» или «»."""
    pr = problem_files(state)
    if not pr:
        return ""
    err = [p["file"] for p in pr if p["status"] == "error"]
    emp = [p["file"] for p in pr if p["status"] == "empty"]
    ok = sum(1 for fi in (state.get("files") or {}).values() if isinstance(fi, dict) and fi.get("status") == "done")
    s = f" ⚠ Проиндексировано {ok}"
    if err:
        s += f"; с ошибкой {len(err)}: " + ", ".join(err[:5]) + (" …" if len(err) > 5 else "")
    if emp:
        s += f"; без текста {len(emp)}: " + ", ".join(emp[:5]) + (" …" if len(emp) > 5 else "")
    return s + ". Исходники сохранены — исправьте и нажмите «▶ Индексировать» ещё раз."


if __name__ == "__main__":
    raise SystemExit(_main())
