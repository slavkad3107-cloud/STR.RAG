# -*- coding: utf-8 -*-
"""СТРОЙ.RAG GUI — сервер на ЧИСТОЙ стандартной библиотеке (как в ЭКО.DOC).

Никаких Streamlit/Flask/React: http.server.ThreadingHTTPServer слушает ТОЛЬКО
127.0.0.1:8747, отдаёт JSON-API и одну страницу index.html (ванильный
HTML/CSS/JS, полностью оффлайн, без CDN). Тяжёлая работа — обычные модули
pmoos/*; GUI лишь тонкая обёртка, та же логика доступна из CLI (modules/*.py).

Запуск: СТРОЙРАГ.bat  →  python app/gui/server.py  →  открывается браузер.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

HOST, PORT = "127.0.0.1", 8747
_HTML = Path(__file__).with_name("index.html")

# КОНСОЛЬ СЕРВЕРА — UTF-8 С ЗАМЕНОЙ (06.09.2026): под СТРОЙРАГ.bat (cp866) любой
# print() со стрелкой «→»/эмодзи из pmoos/* падал UnicodeEncodeError прямо
# внутри обработчика — «Сформировать откорректированный раздел» обрывался на
# втором томе с ошибкой «'charmap' codec can't encode character '→'».
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 — pythonw без консоли / не-TextIOWrapper
        pass


def _log(msg: str) -> None:
    """Диагностика старта: в консоль (если есть) И в файл gui_server.log в
    каталоге данных — чтобы под pythonw/при «чёрном окне» была видна причина."""
    line = f"[gui] {msg}"
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001 — pythonw без консоли
        pass
    try:
        from pmoos.paths import data_root
        p = data_root() / "gui_server.log"
        _rotate_log(p)
        with open(p, "a", encoding="utf-8") as f:
            import datetime
            f.write(f"{datetime.datetime.now():%d.%m.%Y %H:%M:%S} {_mask_secrets(str(msg))}\n")
    except Exception:  # noqa: BLE001
        pass


# v0.63 (круг 2, R-D63-05): журнал программы ограничен. Больше _LOG_MAX байт — файл становится gui_server.log.1
# (одна прежняя копия, старая затирается), запись продолжается в новый.
_LOG_MAX = 2_000_000


def _rotate_log(p) -> None:
    import os
    try:
        if os.path.getsize(p) > _LOG_MAX:
            os.replace(p, str(p) + ".1")
    except OSError:                             # журнала ещё нет или прежняя копия занята — пишем дальше как есть
        pass


def _mask_secrets(text: str) -> str:
    """Ключи и токены в тексте журнала заменяются на «***»: поставщик ИИ может вернуть ключ в тексте своей ошибки.
    Известные программе (значения переменных окружения с KEY / TOKEN / SECRET / PASSWORD в имени — в том числе в
    кодировке адреса) и посторонние — по виду записи (Bearer …, api_key=…, sk-…, gsk_…, hf_… и т. п.)."""
    import os
    try:
        from urllib.parse import quote, quote_plus
        for k, v in os.environ.items():
            if len(v) >= 8 and any(t in k.upper() for t in ("KEY", "TOKEN", "SECRET", "PASSWORD")):
                # круг 3: тот же ключ в кодировке адреса («+», «/», «=» → %2B, %2F, %3D) — тоже
                for form in {v, quote(v, safe=""), quote_plus(v), quote(v, safe="").lower()}:
                    if form in text:
                        text = text.replace(form, "***")
        # круг 3: ключ, которого программа не знает (чужой, отозванный, из другого файла), — по виду записи
        for rx, repl in _SECRET_RXS:
            text = rx.sub(repl, text)
    except Exception:  # noqa: BLE001
        pass
    return text


# Вид записи ключей и токенов (каждый шаблон — приставка и один повтор класса знаков: время линейное).
_SECRET_RXS = (
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=%-]{12,}"), r"\1 ***"),
    (re.compile(r"(?i)\b(api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|auth[_-]?token|token|secret|"
                r"password|passwd|x-api-key|key)(\s*[=:]\s*|%3D)[\"']?[^\s\"'&,;)]{8,}"), r"\1\2***"),
    (re.compile(r"\b(?:sk-|gsk_|hf_|xai-|csk-|pplx-|r8_|ghp_|glpat-|AIza)[A-Za-z0-9_%+/=-]{16,}"), "***"),
)

# фоновые задачи в процессе сервера (сбор показателей): project → {running, error}
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()

# v0.63, D-17в: действия записи, идущие в процессе сервера, — не больше одного на объект (и с двух вкладок браузера)
_ACTIVE: set = set()


class _single:
    """with _single("corr_write", объект, текст_отказа): … — второе такое же действие по объекту не запускается."""

    def __init__(self, action: str, project: str, text: str):
        self.key, self.text = (action, project), text

    def __enter__(self):
        with _JOBS_LOCK:
            if self.key in _ACTIVE:
                raise RuntimeError(self.text)
            _ACTIVE.add(self.key)
        return self

    def __exit__(self, *exc):
        with _JOBS_LOCK:
            _ACTIVE.discard(self.key)
        return False


def _cfg():
    from pmoos.config import load_config
    return load_config()


def _ot(project: str) -> str:
    try:
        from pmoos.index.indexer import read_state
        return read_state(project).get("object_type") or "площадной"
    except Exception:  # noqa: BLE001
        return "площадной"


# ─────────────────────────── API-обработчики ────────────────────────────────
def _ai_mode(cfg):
    import os
    from pmoos.core.local_ai import local_only, paid_allowed
    return {"local_only": local_only(cfg), "allow_paid": paid_allowed(cfg),
            "locked": os.getenv("STRRAG_LOCAL_ONLY") == "1" or bool(getattr(cfg, "unread", ""))}


def _selection_revision(cfg):
    """Выбор модели может измениться без переключения между локальным и облачным режимом."""
    import hashlib
    from pmoos.core.local_ai import auto_pick
    provider = cfg.default_provider()
    choices = [_ai_mode(cfg), provider, auto_pick(cfg), bool(cfg.get("ai.single_model", True)),
               [cfg.model_for(provider, role) for role in ("answer", "review", "extract", "expand")]]
    return hashlib.sha256(json.dumps(choices, sort_keys=True).encode()).hexdigest()


class _SelectionChanged(ValueError):
    """В окне осталась предыдущая редакция настроек ИИ."""


def _expect_mode(cfg, body):
    if "expected_mode" in body and body["expected_mode"] != _ai_mode(cfg):
        raise _SelectionChanged("Режим обработки изменился в другом окне. Сверьте его в Сервисе.")
    if "expected_selection" in body and body["expected_selection"] != _selection_revision(cfg):
        raise _SelectionChanged("Выбор модели изменился в другом окне или после проверки. Сверьте его в Сервисе.")


def _model_label(cfg):
    from pmoos.core.local_ai import provider_allowed
    p = cfg.default_provider()
    model = cfg.model_for(p)
    if not model or not provider_allowed(cfg, p, model):
        return "Выберите доступную модель в Сервисе"
    return f"{p} · {model}"


def _readiness(cfg=None):
    """Наличие локальных файлов, без открытия документов и вызовов провайдеров."""
    import shutil
    from pmoos.core.model_cache import search_status
    from pmoos.ingest.ocr_status import ocr_status
    from pmoos.paths import data_root

    get = cfg.get if cfg is not None else {}.get
    enabled = bool(get("reranker.enabled", True))
    search = search_status(
        embedding=str(get("embedding.model", get("embeddings.model", "BAAI/bge-m3"))),
        reranker=str(get("reranker.model", "BAAI/bge-reranker-v2-m3")),
    )
    # Локальные пути и сведения о файлах не отправляем в окно.
    roles = ("embedding", "reranker") if enabled else ("embedding",)
    states = {role: search[role]["state"] for role in roles}
    present = all(search[role]["cached"] for role in roles)
    if present:
        message = "Файлы для поиска найдены"
    elif "unreadable" in states.values():
        message = "Не удалось прочитать файлы поиска"
    elif all(state == "missing" for state in states.values()):
        message = "Файлы для поиска не найдены"
    elif states["embedding"] == "present":
        message = "Не хватает файлов для сортировки результатов"
    else:
        message = "Неполный комплект файлов поиска"
    word = False
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Winword.exe") as k:
                word = Path(winreg.QueryValue(k, None).strip('"')).is_file()
        except OSError:
            pass
    return {"word": word, "search": present, "search_message": message,
            "search_states": states, **ocr_status(data_root(), cfg),
            "office": bool(shutil.which("soffice") or any(
                (Path(p) / "LibreOffice/program/soffice.exe").is_file()
                for p in ("C:/Program Files", "C:/Program Files (x86)")))}


def _review_project() -> str:
    import os
    return os.environ.get("STRRAG_REVIEW_PROJECT", "")


def _review_folder():
    """Проверка от выпадения профиля при синхронизации, без создания каталога."""
    import os
    from pmoos.paths import check_directory, project_slug
    from pmoos.core.review_profile import live_manifest, read_object
    project = _review_project()
    folder = os.environ.get("PMOOS_DATA_DIR", "")
    if not folder or project_slug(project) != project:
        raise ValueError("Недоступен проверочный профиль.")
    profile = Path(folder)
    check_directory(profile)
    root = profile / "projects" / project
    check_directory(root.parent)
    check_directory(root)
    if (not root.is_dir() or not (root / "answers.json").is_file()
            or {p.name for p in root.parent.iterdir() if p.is_dir()} != {project}):
        raise ValueError("Недоступны данные объекта для сверки. Проверьте синхронизацию.")
    live_manifest(profile, project)
    registry = read_object((profile / "projects.json").read_bytes(), "projects.json")
    inventory = read_object((root / "inventory.json").read_bytes(), "inventory.json")
    if registry != {project: project} or inventory.get("project") != project:
        raise ValueError("Объект изменился. Откройте проверочную копию заново.")


def _review_request(name, params):
    """Проверочная копия предназначена для правки ответов с неизменным комплектом исходников."""
    project = _review_project()
    if not project:
        return
    if not isinstance(params, dict) or params.get("project", project) != project:
        raise ValueError("Открыта проверочная копия другого объекта. Обновите страницу.")
    if name in {"project_import", "project_new", "project_delete", "project_export",
                "fetch_url", "copy_folder", "index", "version_set", "version_recovery",
                "upload", "remarks_upload", "remarks_review", "answers_ctl", "corr_upload",
                "corr_delete", "ai_select", "ai_probe", "object_type", "org", "target", "transfer"}:
        raise ValueError("В этой копии доступны сверка и правка ответов по сохранённым томам. "
                         "Для смены проекта, документов или модели откройте рабочую сборку.")
    if (name == "decide" and params.get("status", "accepted") != "proposed"
            and (params.get("bulk") or len(params.get("numbers") or []) > 1)):
        raise ValueError("В проверочной копии согласуйте каждое замечание отдельно.")


_WAITING_FOR_WINDOW = False
_SERVER_VERIFIED = threading.Event()
_PAGE_RENDERED = threading.Event()


def _start_folder():
    """Опись первого запуска существует только рядом с временной распаковкой комплекта."""
    import os
    name = os.environ.get("STRRAG_START_CONFIRM", "")
    if not re.fullmatch(r"start-[a-zA-Z0-9_-]{6,64}", name):
        return None
    folder = APP_ROOT.parent / name
    if not folder.is_dir() or folder.resolve() != folder:
        return None
    return folder


def _confirm_start():
    """Установщик ждёт свой процесс. В режиме с окном нужна и отрисовка первой вкладки."""
    import os
    if not _SERVER_VERIFIED.is_set() or (_WAITING_FOR_WINDOW and not _PAGE_RENDERED.is_set()):
        return
    folder = _start_folder()
    if folder is not None:
        try:
            with (folder / "ready").open("x", encoding="ascii") as f:
                f.write(f"{os.getpid()} {os.getppid()}")
        except FileExistsError:
            pass
        except OSError:
            _log("Не удалось подтвердить запуск для комплекта. Проверьте временную папку.")


def api_window_ready(q, body):
    from pmoos import VERSION
    if (not _WAITING_FOR_WINDOW or not isinstance(body, dict)
            or body.get("version") != VERSION or body.get("profile_id") != _profile_id()
            or body.get("review_project") != _review_project()):
        raise ValueError("Откройте окно текущего запуска СтройРАГ.")
    _PAGE_RENDERED.set()
    _confirm_start()
    return {"ok": True}


def _verify_start(port, attempts=40):
    """Проверяем ответ своего порта, а не только возможность соединения."""
    import time
    for _ in range(attempts):
        if not _instance_problem(port):
            _SERVER_VERIFIED.set()
            _confirm_start()
            return True
        time.sleep(0.4)
    _log(f"Не удалось подтвердить запуск на порту {port}. Проверьте журнал запуска.")
    return False


def api_meta(q, body):
    from pmoos import VERSION
    from pmoos.projects import list_projects
    from pmoos.ingest.sections import target_sections
    cfg = _cfg()
    return {
        "version": VERSION,
        "profile_id": _profile_id(),
        "launch_pending": _WAITING_FOR_WINDOW and not _PAGE_RENDERED.is_set(),
        "review_project": _review_project(),
        "projects": [_review_project()] if _review_project() else list_projects(),
        "mode": _ai_mode(cfg), "ready": _readiness(cfg),
        "keep_sources": bool(cfg.get("storage.keep_sources", False)),
        "targets": [{"code": t["code"], "label": f"{t['short']} — {t['name']}"}
                    for t in target_sections()],
        "target": str(cfg.get("target_section", "OOS") or "OOS"),
        "model": _model_label(cfg),
    }


def api_project_new(q, body):
    from pmoos.projects import create_project
    name = str(body.get("name", "")).strip()
    warn = create_project(name)
    return {"ok": True, "project": name} | ({"warning": warn} if warn else {})


def api_info(q, body):
    from pmoos.ingest.uploads import list_uploads
    from pmoos.paths import project_paths
    p = q["project"]
    from pmoos.ingest.inventory import checked_inventory
    inv, header_revision = checked_inventory(p)
    org = inv.get("organization", "")
    ot = inv.get("object_type") or _ot(p)
    rd = project_paths(p)["remarks_dir"]
    from pmoos.ingest.remark_files import versions
    remarks = [f.name for f in versions(rd)]
    # текущая единая модель — свежая при каждом обновлении шапки (health может
    # автоматически переключить провайдера при исчерпанном лимите)
    cfg = _cfg()
    return {"organization": org, "object_type": ot, "header_revision": header_revision,
            "uploads": list_uploads(p), "remarks": remarks,
            "model": _model_label(cfg)}


def api_org(q, body):
    from pmoos.ingest.inventory import set_header
    rev = set_header(body["project"], "organization", str(body.get("organization", "")).strip(), body)
    return {"ok": True, "header_revision": rev}


def api_target(q, body):
    cfg = _cfg()
    cfg.set("target_section", str(body.get("code", "OOS")))
    cfg.save()
    return {"ok": True}


def api_ai_task(q, body):
    """Дополнительное задание для ответов по выбранному объекту."""
    from pmoos.pipeline.answer_task import handle
    return handle(_cfg(), q, body)


def api_upload(q, body_bytes):
    from pmoos.ingest.uploads import save_bytes
    name = urllib.parse.unquote(q.get("name", "файл.bin"))
    remark = urllib.parse.unquote(q.get("remark", "")).strip()
    saved = save_bytes(q["project"], name, body_bytes, remark=remark)
    return _saved_out(saved)


def _saved_out(saved) -> dict:
    """D-06: сохранённые + НЕ добавленные с причиной (+ что переведено в .docx)."""
    return {"saved": list(saved),
            "skipped": [{"name": n, "reason": r} for n, r in getattr(saved, "skipped", [])],
            "notes": list(getattr(saved, "notes", []))}


def api_fetch_url(q, body):
    from tempfile import TemporaryDirectory
    from pmoos.ingest.remarks_fetch import fetch_to
    from pmoos.ingest.uploads import adopt_file, unpack_zip_path
    from pmoos.paths import project_paths
    project = body["project"]
    root = project_paths(project)["root"]
    root.mkdir(parents=True, exist_ok=True)
    # Имя возвращает сайт. До проверки загрузки не затрагиваем одноимённый документ в базе.
    with TemporaryDirectory(dir=root, prefix=".download-") as stage:
        p = fetch_to(str(body["url"]).strip(), Path(stage))
        store = unpack_zip_path if p.suffix.lower() == ".zip" else adopt_file
        return _saved_out(store(project, p))


def api_copy_folder(q, body):
    """list=true — только показать содержимое папки (для выбора файлов);
    files=[…] — скопировать ТОЛЬКО выбранные относительные пути."""
    from pmoos.ingest.uploads import copy_folder, list_folder
    if body.get("list"):
        files = list_folder(body["path"])
        return {"files": files, "supported": sum(1 for f in files if f["ok"])}
    files = body.get("files")
    if files is not None and not isinstance(files, list):
        raise ValueError("files должен быть списком относительных путей")
    return {"copied": copy_folder(body["project"], body["path"], files=files)}


def api_index(q, body):
    from pmoos.index import indexer
    p, action = body["project"], body.get("action", "start")
    if action in ("start", "reindex"):
        with _JOBS_LOCK:
            if (_JOBS.get(p) or {}).get("running"):
                raise RuntimeError("идёт сбор показателей (десятки секунд) — "
                                   "запустите индексацию после его завершения")
        confirm = ""
        if action == "reindex":
            # v0.63 (круг 2, R-D63-01): стирание базы теперь настоящее — сначала сверка документов базы с загрузками.
            # Здесь — по реестру индексации (быстро, без открытия базы); по самой базе сверит процесс индексации.
            from pmoos.index import reindex_guard as RG
            confirm = str(body.get("confirm_lost") or "")
            # круг 3: при пустых загрузках блок обещал «стереть базу… (пропадёт: N)», а процесс отвечал «Нет файлов» и
            # ничего не трогал — теперь сразу отказ, соответствующий тому, что произойдёт
            if not any(size > 0 for _rel, size in RG.upload_listing(p)):     # нет ни одного непустого файла
                raise RuntimeError(RG.EMPTY_UPLOADS)
            try:
                blk = RG.check(p)
            except RG.GuardError as e:
                raise RuntimeError(f"Переиндексация не начата, база не тронута: {e}") from e
            asked = str((indexer.read_state(p).get("reindex_blocked") or {}).get("sig") or "")
            if blk["lost"] and not (confirm and confirm in (blk["sig"], asked)):
                return {"need_confirm": dict(blk, message=RG.message(blk))}
            if asked:                           # прежний отказ снят этим запуском — страница его больше не показывает
                st = indexer.read_state(p)
                st.pop("reindex_blocked", None)
                indexer.write_state(p, st)
        pid = indexer.start_background(p, object_type=body.get("object_type") or _ot(p),
                                       reindex=(action == "reindex"), confirm_lost=confirm)
        return {"pid": pid}
    if action == "reindex_cancel":              # «Отмена» в окне подтверждения: убрать отказ из состояния
        st = indexer.read_state(p)
        if st.pop("reindex_blocked", None) is not None and st.get("status") != "running":
            st["message"] = "Переиндексация отменена — база не изменена."
            indexer.write_state(p, st)
        return {"ok": True}
    if action == "pause":
        indexer.request_pause(p)
    elif action == "stop":
        indexer.stop_indexing(p)
    return {"ok": True}


def api_index_inspect(q, body):
    """Проверка по кнопке. Не запускает фоновое восстановление и не изменяет проект."""
    from pmoos.index.index_audit import inspect_project
    project = q.get("project")
    if not isinstance(project, str) or not project.strip() or (_review_project() and project != _review_project()):
        return dict(status="unknown", note="Откройте нужный проект перед проверкой.")
    return inspect_project(project)


def _upload_rows(project, previous, state):
    """Обновлять список открытой вкладки после обработки, без повторного обхода при простое."""
    import hashlib
    from pmoos.ingest.uploads import list_uploads
    from pmoos.paths import project_paths, check_directory
    path = project_paths(project)["uploads"]

    def stamp():
        check_directory(path)
        try:
            info = path.stat()
            return info.st_ino, info.st_mtime_ns
        except FileNotFoundError:
            return None

    try:
        before = stamp()
        status = state.get("status")
        # При завершении перечитать и при прежней метке каталога.
        token = (project, before, status, state.get("updated_at") if status != "running" else None)
        revision = hashlib.sha256(repr(token).encode()).hexdigest()
        if revision == previous:
            return dict(upload_revision=revision)
        rows = list_uploads(project)
        if before == stamp():
            return dict(upload_revision=revision, uploads=rows)
    except (OSError, ValueError):
        pass
    return dict(upload_warning="Список загрузок пока недоступен. Повторяю проверку.")


def api_index_state(q, body):
    from pmoos.index.indexer import read_state, write_state
    p = q["project"]
    from pmoos.index.indexer import log_path as _lp
    st = _stale_fix(read_state(p), lambda s: write_state(p, s), "Индексация", log=_lp(p))
    _registry_sync_poll(p, st)                  # круг 3 (R2-01): база объекта приехала после zip — сверить список
    from pmoos.index.indexer import display_counts
    out = {k: st.get(k) for k in ("status", "message", "object_type", "current_file", "reindex_blocked")}
    out.update(display_counts(st))
    from pmoos.ingest.workbook import notices
    out["excel_notes"] = notices(st)
    if "uploads" in q:
        out.update(_upload_rows(p, q["uploads"], st))
    if st.get("status") == "done" and "batch_files" in st:
        out["batch_files"] = st["batch_files"]
    try:                                        # v0.62, D-07: файлы с ошибкой и без текста — на вкладку БАЗА
        from pmoos.index.indexer import problem_files
        out["problems"] = problem_files(st)
    except Exception:  # noqa: BLE001
        out["problems"] = []
    try:                                        # v0.63, D-14: остатки базы удалённого объекта — постоянной строкой
        from pmoos.projects import leftover_note
        out["leftover"] = leftover_note(p)
    except Exception:  # noqa: BLE001
        out["leftover"] = ""
    try:
        from pmoos.pipeline.volumes import duplicate_volumes
        out["duplicates"] = duplicate_volumes(p)
    except Exception:  # noqa: BLE001
        out["duplicates"] = []
    return out


def api_registry(q, body):
    from pmoos.data import registry as R
    from pmoos.data.indicator_sources import is_book

    def evidence(variant):
        sources = variant.get("sources") or []
        if not any(map(is_book, sources)):
            return []
        return [{"src": f"{s.get('file', '')} {s.get('loc', '')}".strip(),
                 "excel_text": s.get("excel_text", ""), "quote": s.get("quote", "")}
                for s in sources]

    p = q["project"]
    reg = R.load_registry(p)
    inds = reg.get("indicators") or {}
    rows = []
    for m in R.INDICATORS:
        rec = inds.get(m["key"], {})
        prov = rec.get("provenance") or {}
        blocked = bool(rec.get("excel_blocked"))
        reason = R.duration.review(rec) if m["key"] == "duration" and not blocked else ""
        rows.append({
            "key": m["key"], "label": m["label"],
            "stamp": R.row_stamp(rec), "review": reason,
            "excel_review": rec.get("excel_review", ""),
            "excel_blocked": blocked, "previous_value": rec.get("previous_value", ""),
            "excel_text": prov.get("excel_text", "") if not blocked else "",
            "legacy": m["key"] == "duration" and R.duration.needs_collection(rec),
            "manual": rec.get("source") == "manual",
            "quote": prov.get("quote", ""),
            "value": rec.get("value", ""), "unit": rec.get("unit", m["unit"]),
            "source": f"{prov.get('file', '')} {prov.get('loc', '')}".strip(),
            "how": {"manual": "вручную", "chosen": "выбрано",
                    "auto": "из документа"}.get(rec.get("source", ""), ""),
            "conflict": bool(rec.get("conflict") or reason or rec.get("excel_review")),
            "has_scan": bool(rec.get("scan")),
            "variants": [{"value": v["value"], "unit": v.get("unit", ""),
                          "evidence": evidence(v),
                          "count": v.get("count", 0),
                          "quote": ((v.get("sources") or [{}])[0]).get("quote", ""),
                          "src": "; ".join(f"{s.get('file','')} {s.get('loc','')}"
                                           for s in v.get("sources", [])[:2])}
                         for v in (rec.get("variants") or [])],
        })
    with _JOBS_LOCK:
        job = dict(_JOBS.get(p) or {})
    return {"rows": rows, "job": job,
            "scanned_chunks": reg.get("scanned_chunks", 0)}


def api_collect(q, body):
    p = body["project"]
    # взаимная блокировка с индексацией (ревью): embedded-Qdrant однопроцессный
    from pmoos.index.indexer import is_running as _idx_running
    if _idx_running(p):
        raise RuntimeError("идёт индексация — показатели соберутся сами по её "
                           "завершении (или дождитесь конца и повторите)")
    from pmoos.projects import require_no_leftover
    require_no_leftover(p)                      # v0.63, D-14: не собирать показатели по базе удалённого объекта
    with _JOBS_LOCK:
        if (_JOBS.get(p) or {}).get("running"):
            return {"ok": False, "error": "сбор уже идёт"}
        _JOBS[p] = {"running": True, "error": ""}

    def run():
        err = ""
        try:
            from pmoos.data.registry import extract_from_index
            extract_from_index(p, _cfg())
            _log(f"сбор показателей · объект «{p}»: выполнен")
        except Exception as e:  # noqa: BLE001
            err = str(e)[:300]
            _log_api_error("collect", {"project": p}, None, e)      # v0.63, D-08: причина — в журнал программы
        with _JOBS_LOCK:
            _JOBS[p] = {"running": False, "error": err}
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


def api_reg_set(q, body):
    from pmoos.data.registry import set_value
    set_value(body["project"], body["key"], str(body["value"]), stamp=body.get("stamp"))
    return {"ok": True}


def api_reg_choose(q, body):
    from pmoos.data.registry import choose_variant
    choose_variant(body["project"], body["key"], str(body["value"]), stamp=body.get("stamp"),
                   source_index=body.get("source_index"))
    return {"ok": True}


def api_scan(q, body):
    """PNG листа-источника: сохранённый снимок или живой рендер. С параметром
    vi=N — лист N-го ВАРИАНТА значения (чтобы подтвердить/выбрать, видя источник)."""
    from pmoos.data import registry as R
    p, key = q["project"], q["key"]
    rec = (R.load_registry(p).get("indicators") or {}).get(key, {})
    if "stamp" in q and q["stamp"] != R.row_stamp(rec):
        raise ValueError("Показатель изменился. Обновите данные.")
    vi = q.get("vi")
    if vi is not None and vi != "":
        if not 0 <= int(vi) < len(rec.get("variants") or []):
            raise ValueError("Вариант изменился. Обновите данные.")
        v = rec["variants"][int(vi)]
        sources = v.get("sources") or [{}]
        si = int(q.get("si", "0"))
        if not 0 <= si < len(sources) or R.indicator_sources.is_book(sources[si]):
            raise ValueError("Для строк Excel используйте просмотр фрагмента в «Данных».")
        scan = sources[si].get("scan") or (v.get("scan") if not si else None)
        png = R.source_page(p, scan, sources[si])
        if not png:
            raise FileNotFoundError("скан варианта недоступен: исходник удалён после "
                                    "индексации — загрузите том и соберите показатели заново")
        return ("image/png", png)
    if rec.get("source") == "manual":
        raise FileNotFoundError("У введённого вручную значения нет листа-источника.")
    prov = rec.get("provenance") or {}
    if rec.get("excel_blocked") or R.indicator_sources.is_book(prov):
        raise ValueError("Проверьте редакцию и строки Excel в «Данных».")
    png = R.source_page(p, rec.get("scan"), prov)
    if not png:
        raise FileNotFoundError("скан недоступен: исходник удалён после индексации")
    return ("image/png", png)


def api_remarks_upload(q, body_bytes):
    from pmoos.paths import project_paths
    name = Path(urllib.parse.unquote(q.get("name", "замечания.docx"))).name
    from pmoos.ingest.remark_files import save_version
    rd = project_paths(q["project"])["remarks_dir"]
    dest = save_version(rd, re.sub(r'[<>:"|?*]', "_", name), body_bytes)
    return {"path": str(dest), "name": dest.name}


def api_remarks_review(q, body_bytes):
    from pmoos.pipeline.remark_review import review
    name = urllib.parse.unquote(q.get("name", ""))
    stamp = q.get("stamp", "")
    step = q.get("step", "")
    if step in ("commit", "drafts") and not stamp:
        raise ValueError("Сначала откройте сверку ведомости.")
    if step not in ("commit", "drafts"):
        stamp = ""
    return review(q["project"], name, body_bytes, selected=q.get("selected", ""),
                  stamp=stamp, allow_archive=q.get("archive") == "1",
                  allow_extract=q.get("extract") == "1", drafts=step == "drafts",
                  object_type=_ot(q["project"]))


def api_answers_ctl(q, body):
    from pmoos.pipeline import block1_answers as B
    p, action = body["project"], body.get("action")
    if action == "start":
        from pmoos.projects import require_no_leftover
        require_no_leftover(p)                  # v0.63, D-14: не отвечать по документам удалённого объекта
        from pmoos.paths import project_paths
        from pmoos.ingest.remark_files import current_file
        selected = current_file(project_paths(p)["remarks_dir"], body.get("remarks_path"))
        rp = str(selected) if selected else None
        launch = body.get("launch")
        if not rp or not launch:
            raise ValueError("Перед поиском откройте сверку ведомости в «Ответах».")
        task = _checked_task(p, body)
        pid = B.start_answers_background(p, object_type=_ot(p), remarks_path=rp, reviewed=launch, **task)
        if not pid:   # D-08: процесс не запустился — причина, а не «Уже идёт.»
            st0 = B.read_answers_state(p)
            if st0.get("status") == "error":
                raise RuntimeError(str(st0.get("message") or "фоновый процесс не запустился"))
        return {"pid": pid, "remarks": Path(rp).name if rp else ""}
    if action == "stop":
        B.stop_answers(p, hard=bool(body.get("hard")))
    return {"ok": True}


def _stale_fix(st: dict, write, label: str, log=None) -> dict:
    """ЗАВИСШИЙ СТАТУС (07.09.2026): фоновый процесс умер (перезапуск сервера,
    закрытое окно), а state остался «running» — интерфейс вечно показывал
    «останавливаюсь после пакета…». Признак смерти — pid процесса не жив
    (точная проверка WinAPI); без pid — нет пульса дольше 15 мин."""
    if st.get("status") not in ("running", "starting"):
        return st
    from datetime import datetime
    from pmoos.index.indexer import _pid_alive
    pid = int(st.get("pid") or 0)
    if pid:
        if _pid_alive(pid) and not _pid_foreign(pid, st):
            return st
        why = f"процесс {pid} завершился"
    else:
        hb = st.get("heartbeat") or st.get("updated_at") or ""
        try:
            age = (datetime.now() - datetime.fromisoformat(hb)).total_seconds()
        except (ValueError, TypeError):
            age = 1e9
        if st.get("status") == "starting":
            # D-08: «starting» без pid — процесс так и не запустился (раньше 15 мин ожидания и
            # «готовое сохранено, повторный запуск продолжит» без причины)
            if age < 90:
                return st
            st.update({"status": "error", "pid": 0,
                       "message": f"⚠ {label}: процесс не запустился — см. журнал "
                                  f"{log or ''} (кнопка «Журнал»)." + _log_tail_note(log, 5)})
            try:
                write(st)
            except Exception:  # noqa: BLE001
                pass
            return st
        if age < 900:
            return st
        why = f"нет пульса {int(age // 60)} мин"
    st.update({"status": "paused", "pid": 0,
               "message": f"⏹ {label} прервался ({why}) — готовое сохранено, "
                          f"повторный запуск продолжит с места остановки." + _log_tail_note(log, 2)})
    try:
        write(st)
    except Exception:  # noqa: BLE001
        pass
    return st


# v0.63: после перезагрузки компьютера посреди индексации / ответов / генерации номер процесса из файла состояния мог
# достаться другой программе. Проверка «процесс жив» отвечала «да», и статус навсегда оставался «идёт» (индексация при
# этом не запускалась: «уже идёт»). Признак: пульса нет дольше 3 минут (он бьётся каждые 5 с), а командная строка
# процесса — не наша. Командную строку узнаём не чаще раза в минуту на процесс.
_FOREIGN_CACHE: dict[int, tuple[float, bool]] = {}


def _pid_foreign(pid: int, st: dict) -> bool:
    import time
    from datetime import datetime
    try:
        age = (datetime.now() - datetime.fromisoformat(st.get("heartbeat") or st.get("updated_at") or "")).total_seconds()
    except (ValueError, TypeError):
        return False                            # пульса нет вовсе — как раньше, верим номеру процесса
    if age < 180:
        return False
    hit = _FOREIGN_CACHE.get(pid)
    now = time.monotonic()
    if hit and now - hit[0] < 60:
        return hit[1]
    try:
        from pmoos.core.session_guard import _cmdline
        cmd = (_cmdline(pid) or "").lower()
    except Exception:  # noqa: BLE001
        cmd = ""
    foreign = bool(cmd) and "pmoos" not in cmd  # не узнали командную строку — не трогаем
    _FOREIGN_CACHE[pid] = (now, foreign)
    return foreign


def api_answers_state(q, body):
    from pmoos.pipeline.block1_answers import read_answers_state, write_answers_state
    p = q["project"]
    from pmoos.pipeline.block1_answers import answers_log_path
    st = _stale_fix(read_answers_state(p), lambda s: write_answers_state(p, s),
                    "Поиск ответов", log=answers_log_path(p))
    return {k: st.get(k) for k in ("status", "message", "total", "done")}


def _ve_override(a: dict) -> list[str]:
    """Тома, в которые вместо верхнего «стало» идёт правка по тому (Т9, п. 1): так раскладывает
    docx_writer._volume_answers — непустое «стало» правки по тому, кроме ссылки на общее поле («см. поле
    edit_shall») при непустом верхнем «стало». Правило одно — volumes.shall_parts (Т9, исполнитель Y1); без него —
    тот же расчёт здесь."""
    try:
        from pmoos.pipeline.volumes import shall_parts
        return [str(t) for t, _s, _f in shall_parts(a) if t]
    except ImportError:
        pass
    try:
        from pmoos.output.docx_writer import _META_RX as meta
    except Exception:  # noqa: BLE001
        meta = re.compile(r"см\.\s*поле|edit_shall|edit_was")
    top = str(a.get("edit_shall") or "").strip()
    out = []
    for tok, ve in (a.get("volume_edits") or {}).items():
        s = str((ve or {}).get("edit_shall") or "").strip() if isinstance(ve, dict) else ""
        if s and not (meta.search(s) and top and not meta.search(top)):
            out.append(str(tok))
    return out


def _force_placeholders(a: dict, project: str = "", texts: "dict | None" = None) -> dict:
    """Ревью v0.59b (F1): docx_writer.force_shall_placeholders — заглушки «стало» по томам так, как их увидит запись
    («____ (уточнить)» сторожа новизны включительно); сбой — {} (карточка тогда считает по сырому тексту).
    v0.59c (ревизия R, apply): у ответа без списка перепроверки сущности ищутся по тексту тома (texts) — как при записи."""
    try:
        from pmoos.output.docx_writer import force_shall_placeholders
        return force_shall_placeholders(a, texts, project)
    except Exception as e:  # noqa: BLE001 — защитная (круг 7): карточка говорит «не удалось проверить», а не молчит
        return _view_check_failed(a, e)


def _card_texts(project: str) -> "dict | None":
    """Тексты томов для карточки (force_shall_placeholders у ответов без списка перепроверки) — только из ТЁПЛОГО кэша
    volumes.volume_texts (после «Проверить размещение»/отметки): первая загрузка томов занимает до полминуты, список
    ответов её ждать не должен; без текстов карточка считает сущности по замечанию и источникам (строже записи)."""
    try:
        from pmoos.paths import project_paths
        from pmoos.pipeline import volumes as V
        cdir = project_paths(project)["root"] / "corr_sources"
        files = sorted(cdir.glob("*.docx")) if cdir.exists() else []
        if files and all(str(f) in V._VOL_TEXTS for f in files):
            return V.volume_texts(project)
    except Exception:  # noqa: BLE001
        pass
    return None


def _page_refs_text(a: dict) -> str:
    """v0.63 (A-13, п. 3): «ссылка на страницу не подтверждена: том 6.2, стр. 81–82 — …» для карточки; сбой — «»."""
    if not a.get("page_refs_unconfirmed"):
        return ""
    try:
        from pmoos.pipeline.volumes import page_refs_text
        return page_refs_text(a)
    except Exception as e:  # noqa: BLE001
        _log(f"[answers] №{a.get('number')}: ссылки на страницы: {e}")
        return ""


def _page_refs_marks(a: dict) -> str:
    """Круг 2 (R3-10): пометки, которые стоят у этих ссылок в документах, — теми же словами для карточки («[⚠ значение
    63,08 т на стр. 81–82 тома 6.2 не найдено — сверить]»); сбой — «»."""
    if not a.get("page_refs_unconfirmed"):
        return ""
    try:
        from pmoos.pipeline.volumes import page_ref_mark
        return "; ".join(dict.fromkeys(page_ref_mark(r) for r in a["page_refs_unconfirmed"] if isinstance(r, dict)))
    except Exception as e:  # noqa: BLE001
        _log(f"[answers] №{a.get('number')}: пометки ссылок на страницы: {e}")
        return ""


def _location_struct_text(a: dict) -> str:
    """v0.62 (R-A-12): причина «адрес правки не сходится с томом» одной строкой (volumes.location_struct_text: по томам
    без повторов); сбой — «»."""
    try:
        from pmoos.pipeline.volumes import location_struct_text
        return location_struct_text(a)
    except Exception as e:  # noqa: BLE001
        _log(f"[answers] №{a.get('number')}: причина адреса: {e}")
        return ""


def _answer_context(project, answers):
    """Единый снимок для списка и последующей записи решения под _ANSWERS_LOCK."""
    from pmoos.output.answers_table import _delivery_statuses
    from pmoos.file_revision import file_revision
    from pmoos.output.issue_sources import _ordinary
    from pmoos.paths import project_paths
    root = project_paths(project)["root"]
    sources = []
    basis = [root / "content_sigs.json", root / "bm25_corpus.pkl"] if any(
        "source_history" in a or a.get("retrieved_sources") or a.get("sources") for a in answers) else []
    for path in [root / "index_state.json", root / "versions.json", *basis,
                 *sorted((root / "corr_sources").glob("*.docx"))]:
        try:
            if not _ordinary(path):
                continue
            info = file_revision(path)
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            sources.append((path.name, "недоступен"))
            continue
        sources.append((path.name, *map(str, info[1:])))
    _, fresh, meta = _delivery_statuses(project, answers)
    from pmoos.output.issue_sources import _read_json, citation_paths
    try:
        aliases = citation_paths(_read_json(root / "index_state.json")) if basis else {}
    except (OSError, ValueError, RuntimeError):
        aliases = {}
    return project, fresh, sources, meta, root / "tmp_uploads", {}, aliases


def _answer_card(raw, context):
    """Редакция учитывает и текст, и источники, и решения по корректировке."""
    import hashlib
    from pmoos.output.answers_table import _with_corr
    project, volumes, sources, meta, uploads, stats, aliases = context
    number = str(raw.get("number", ""))
    a = _with_corr(raw, volumes, meta=meta)
    # При замене исходника с прежним именем до переиндексации нельзя
    # согласовать старую карточку с уже другим листом. Статистика файла
    # общая для всех ссылок на него в рамках одного запроса списка.
    stamps = {}
    refs = [*(raw.get("sources") or []), *(raw.get("retrieved_sources") or [])]
    if isinstance(raw.get("table_bookmarks"), list):
        refs.extend(raw["table_bookmarks"])
    if "source_journal" in raw:
        from pmoos.output.source_review import choices_summary
        refs.extend(choices_summary(raw))
    for src in [*refs, raw.get("edit_was_src")]:
        if not isinstance(src, dict) or not src.get("file"):
            continue
        from pmoos.paths import valid_component, is_link_like
        rel = Path(str(src["file"]).replace("\\", "/"))
        candidates = [rel.name] if valid_component(rel.name) else []
        if (len(rel.parts) > 1 and not rel.anchor and all(valid_component(p) for p in rel.parts)):
            candidates.append(rel.as_posix())
        if len(rel.parts) == 1 and (alias := aliases.get(rel.name)):
            if all(valid_component(p) for p in alias.split("/")):
                candidates.append(alias)
        for filename in candidates:
            if filename in stats:
                stamps[filename] = stats[filename]
                continue
            try:
                file = uploads
                for part in Path(filename).parts:
                    file = file / part
                    if is_link_like(file.lstat()):
                        raise ValueError("Недоступный источник")
                from pmoos.file_revision import file_revision
                from pmoos.output.issue_sources import _ordinary
                stats[filename] = tuple(map(str, file_revision(file)[1:])) if _ordinary(file) else None
            except (OSError, ValueError):
                stats[filename] = None
            stamps[filename] = stats[filename]
    identity = [project, a, volumes.get(number), sources, stamps]
    # Разные старые форматы могут совпасть после преобразования в текст.
    # Сохраняем редакции обычных карточек, у преобразованных сверяем и оригинал.
    original = {key: raw[key] for key in ("missing_data", "attachments", "answer", "user_answer", "needs_ai")
                if key in raw and raw[key] != a.get(key)}
    if original:
        identity.append(original)
    value = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    revision = hashlib.sha256(value.encode("utf-8")).hexdigest()
    if str(a.get("user_answer") or "").strip():
        a = dict(a, answer=a["user_answer"])
    return a, revision


class _CardChanged(ValueError):
    """Пользователь открыл предыдущую редакцию ответа или источников."""


def _verify_card(body, data, number):
    from pmoos.pipeline.block1_answers import answer_by_number
    raw = answer_by_number(data, number)
    # Старые клиенты не присылали редакцию. Новая форма всегда отправляет её
    # явно, в том числе пустое значение, если открыта устаревшая страница.
    if "revision" in body:
        context = _answer_context(body["project"], data.get("answers", []))
        if body["revision"] != _answer_card(raw, context)[1]:
            raise _CardChanged(f"Ответ №{number}, его источники или размещение изменились. "
                             "Скопируйте несохранённый текст и откройте вкладку ответов заново.")
    return raw


def api_answer_input(q, body):
    """Запись и чтение аварийного ввода не изменяют карточку ответа."""
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answer_by_number, load_answers
    from pmoos.pipeline.input_recovery import handle

    def current(project, number):
        data = load_answers(project)
        raw = answer_by_number(data, number)
        card, revision = _answer_card(raw, _answer_context(project, data["answers"]))
        return data, card, revision

    if not isinstance(body, dict) or not isinstance(body.get("project"), str) or not body["project"].strip():
        raise ValueError("Откройте объект.")
    with _ANSWERS_LOCK, existing_project_only():
        return handle(body, current)


def api_answers(q, body):
    from pmoos.output.answer_topic import findings as topic_checks
    from pmoos.output.text_signs import findings as text_checks
    from pmoos.output import quote_location
    from pmoos.pipeline.calc_text import display as calc_display
    from pmoos.pipeline import calc_tasks
    from pmoos.pipeline.table_location import other_struct, reason as table_reason
    from pmoos.pipeline.input_recovery import overview
    from pmoos.pipeline.remark_review import manual
    from pmoos.output.staff_review import requested as staff_request
    from pmoos.output.diesel_review import requested as diesel_request
    from pmoos.output.fee_review import requested as fee_request
    from pmoos.output.wash_review import requested as wash_request
    from pmoos.output.book_tables import card_tables, table_difference
    from pmoos.pipeline.legacy_destination import effective, label, inferred
    from pmoos.pipeline.volume_assignment import mismatch
    from pmoos.pipeline.destination_review import summary as destination_summary
    from pmoos.output.answer_pending import response_reason
    from pmoos.output.answer_changes import issues as change_issues
    from pmoos.answer_fields import failure_reason
    from pmoos.pipeline.block1_answers import generation_notice
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, load_answers
    from pmoos.output.answers_table import card_review
    from pmoos.output.table_bookmarks import entries as table_entries
    out = []
    with _ANSWERS_LOCK:
        stored = load_answers(q["project"]) or {}
        answers = stored.get("answers", [])
        context = _answer_context(q["project"], answers)
        try:
            recovery = overview(q["project"], stored)
        except (OSError, ValueError):
            recovery = {"warning": "Аварийная копия недоступна. Скопируйте ввод отдельно. "
                                   "До проверки объекта история запроса и запись его изменений могут быть недоступны."}
    # v0.59c (ревизия R, apply): тексты томов для заглушек карточки — один раз на запрос и только если есть ответы без
    # списка перепроверки (у перепроверенных сущности берутся из unsupported_entities_shall)
    texts = _card_texts(q["project"]) if any("unsupported_entities_shall" not in a for a in answers) else None
    check_page = quote_location.reviewer(q["project"], texts or {})
    citations = None
    if q.get("citations") == "1":
        from pmoos.output.source_review import citation_report
        citations = citation_report(q["project"], answers)
    from pmoos.pipeline.volume_assignment import availability, display
    details = {}
    missing_books = availability(q["project"], answers, stored.get("target"), details=details)
    for raw in answers:
        a, revision = _answer_card(raw, context)
        a = display(a, missing_books, details)
        if citations and (extra := citations["issues"].get(str(a.get("number", "")))):
            a = dict(a, source_issues=[*extra, *(a.get("source_issues") or [])])
        review = card_review(a)
        from pmoos.output.source_review import already_used, choices_summary, missing_basis
        from pmoos.output.source_labels import card_labels
        srcs = a.get("sources") or []
        if not isinstance(srcs, list) or not all(isinstance(s, dict) for s in srcs):
            srcs = []
        found = [s for s in a.get("retrieved_sources") or [] if isinstance(s, dict)]
        selected_marks = card_labels(srcs, pool="selected", revision=revision)
        found_marks = card_labels(found, pool="found", revision=revision)
        # Карточка не выдаёт результаты поиска за выбранные источники.
        absent = missing_basis(raw, q["project"])
        unverified = not srcs and (review.warning or bool(absent))
        # «правка не завершена» и ПРИЧИНА — по одному правилу с сдаточными (Т9, п. 2: answers_table.ready_info →
        # block1_answers.ready_state); карточка показывает причину вместо устаревшего «ИИ написал «внесено»…»
        not_ready, why = review.incomplete, review.reason
        changes = change_issues(a)
        address_difference = table_difference(a)
        quote_problem = quote_location.reason(a, review=check_page)
        if quote_problem and quote_problem not in changes:
            changes.append(quote_problem)
        task = response_reason(a)
        out.append({k: a.get(k, "") for k in (
            "number", "remark", "answer", "status", "category", "oos_volume",
            "edit_location", "edit_was", "edit_shall", "missing_data",
            "correction", "confidence")}
            | {"revision": revision, "needs_ai": bool(a.get("needs_ai")),
               "error": failure_reason(a["error"]) if a.get("error") else "",
               "generation_notice": generation_notice(a),
               "topic_checks": topic_checks(a),
               "text_checks": text_checks(a),
               "recovery_note": a.get("recovery_note") or "",
               "unsupported_refs": bool(a.get("unsupported_refs")),
               "low_support": bool(a.get("low_support")),
               "source_issues": review.issues,
               "basis_missing": absent,
               "source_selection_failed": bool(a.get("source_selection_issues")),
               "sources_unverified": unverified,
               "source_warning": review.warning or bool(absent),
               "was_verified": bool(a.get("was_verified")) and not quote_problem,
               "quote_problem": quote_problem,
               "top_quote_problem": quote_location.conflict(a) if a.get("volume_edits") else quote_problem,
               "staff_request": staff_request(a),
               "diesel_request": diesel_request(a),
               "fee_request": fee_request(a),
               "wash_request": wash_request(a),
               "remark_tables": card_tables(a.get("remark"), effective(a)),
               "manual_input": manual(raw),
               "manual_start": bool(raw.get("manual_start")),
               "edit_was_unverified": a.get("edit_was_unverified") or "",
               "oos_volume": label(a),
               "volume_problem": mismatch(a),
               "books_restored": bool(a.get("books_restored")),
               "missing_volumes": a.get("missing_volumes") or [],
               "target_volumes": effective(a),
               "destination_from_remark": bool(inferred(a)),
               "review_volumes": list(a.get("review_volumes") or []),
               "destination_history": destination_summary(a),
               "destination_selected": bool(a.get("destination_choice")),
               "volume_edits": {
                   t: dict(ed, was_verified=False, quote_problem=msg)
                   if isinstance(ed, dict) and (msg := quote_location.conflict(
                       dict(ed, edit_location=ed.get("edit_location") or a.get("edit_location")))) else ed
                   for t, ed in (a.get("volume_edits") or {}).items()},
               "unsupported_requisites": a.get("unsupported_requisites") or [],
               "location_mismatch": bool(a.get("location_mismatch")),
               # v0.58: пункт/таблица/приложение «где править» вне адреса замечания — с причиной
               "location_item_mismatch": bool(a.get("location_item_mismatch") or address_difference),
               "location_mismatch_reason": a.get("location_mismatch_reason") or address_difference,
               # v0.62 (A-04): «где править» не сходится с самим томом — {том: причина}
               "location_struct": a.get("location_struct") or {},
               "location_struct_text": _location_struct_text(a),      # R-A-12: одна причина на ответ
               "other_struct_text": _location_struct_text(other_struct(a)),
               "table_address_note": table_reason(q["project"], a),
               # v0.62 (A-03): тома ООС, на которые ссылается ответ, хотя замечание не к ним (другой ПК); ПК томов не
               # известен — мягкая пометка (foreign_volume_soft, правка не уходит в ручные)
               "foreign_volume_refs": a.get("foreign_volume_refs") or [],
               "foreign_volume_soft": a.get("foreign_volume_soft") or [],
               # v0.63 (A-13, п. 3): ссылки ИИ «том X, стр. N», которые страница не подтверждает, — причина одной строкой
               "page_refs_text": _page_refs_text(a),
               "page_refs_marks": _page_refs_marks(a),   # круг 2 (R3-10): пометка в документах — теми же словами
               "unsupported_numbers": a.get("unsupported_numbers") or [],
               "shall_unverified": bool(a.get("shall_unverified")),
               "no_change": bool(a.get("no_change")),
               "answer_overclaims": bool(a.get("answer_overclaims")),
               "foreign_pk_values": a.get("foreign_pk_values") or [],
               "unsupported_entities": _wo_unchecked(a.get("unsupported_entities")),
               # интерфейс их показывает (карточка ответа), но сервер не отдавал — предупреждения молчали
               "unsupported_entities_att": _wo_unchecked(a.get("unsupported_entities_att")),
               # v0.62, R_B (R-07): сторож сверил реквизиты не полностью — своя строка карточки, не «нет в источниках»
               "unchecked_reqs": _unchecked_reqs(a),
               "unchecked_shall": _unchecked_reqs({"unsupported_entities_shall": a.get("unsupported_entities_shall")}),
               # v0.63, круг 7: защитные проверки, не выполненные из-за сбоя программы (названия), и готовая причина —
               # ответ не «чистый»: только вручную, и по отметке «Проверено — внести»
               "checks_failed": _checks_failed(a),
               "checks_failed_note": _checks_failed_note(a),
               # v0.62, R_B (R-03): нормативы, которые справочник программы числит заменёнными/отменёнными (мягко)
               "stale_notes": _stale_notes(a),
               "unsupported_numbers_side": a.get("unsupported_numbers_side") or {},
               # пометки проверки — те же, что в сдаточных документах (Т8, C3): бейджи и «Принять все» от них.
               # У отклонённого — тоже (any_status): бейдж их не показывает, но «✅ Принять» отклонённого ответа
               # с пометками спрашивает подтверждение (перекрёстная проверка Т8)
               "review_flags": review.flags,
               "table_bookmarks": (notes := table_entries(a)),
               "invalid_bookmarks": notes != (a.get("table_bookmarks") or []),
               "edition_blocked": bool(a.get("_edition_error") or a.get("inactive_sources")),
               "correction_warning": " ".join(filter(None, (a.get("_corr_scope"), a.get("_corr_unapplied")))),
               "pending_reason": task or next(iter(changes), ""),
               "change_issues": changes, "response_reason": task,
               "not_ready": bool(not_ready),
               "not_ready_reason": why if not_ready else "",
               # тома, куда идёт правка по тому, а не верхнее «стало» (Т9, п. 1: предупреждение в карточке)
               "ve_override": _ve_override(a),
               "already_in_volume": bool(a.get("already_in_volume")),
               # v0.62, D-02/D-05: пометки не перепроверены после правки/отметки (томов нет или сбой)
               "flags_stale": bool(a.get("flags_stale")),
               # v0.62, D-16: какая модель фактически ответила (запасная — с причиной), сбои прицельного поиска
               "ai_model": a.get("ai_model") or "",
               "ai_fallback": failure_reason(a["ai_fallback"]) if a.get("ai_fallback") else "",
               "context_gaps": [str(x) for x in (a.get("context_gaps") or [])],
               "calc_task": calc_display(a.get("calc_task") or ""),
               "calc_history": calc_tasks.history(a),
               "calc_sources": calc_tasks.compare(a),
               "calc_problem": calc_tasks.problem(a),
               "calc_manual": "calc_task" in (a.get("expert_fields") or ()),
               "calc_numbers": a.get("calc_numbers") or [],
               "was_kept_from_previous": bool(a.get("was_kept_from_previous")),
               "edit_was_candidates": a.get("edit_was_candidates") or [],
               # v0.59, п.1/п.3: решение эксперта «Проверено — внести» по томам ({"6.1": true} / {"*": true}) и
               # значения, которые программа подставила вместо заглушек ИИ (карточка показывает «◈ подставлено»)
               "force_apply": _force_map(a.get("force_apply")),
               "filled_values": [f for f in (a.get("filled_values") or []) if isinstance(f, dict)],
               # исходное «стало» ИИ до подстановки (по томам — внутри volume_edits[том].edit_shall_ai)
               "edit_shall_ai": a.get("edit_shall_ai") or "",
               "filled_values_volume": {str(t): [f for f in (v or []) if isinstance(f, dict)]
                                        for t, v in (a.get("filled_values_volume") or {}).items()}
               if isinstance(a.get("filled_values_volume"), dict) else {},
               # ревью v0.59b (F1, п.1): заглушки, которые останутся в «стало» каждого тома при записи (в т. ч.
               # «____ (уточнить)», которое ставит сама программа вместо неподтверждённого реквизита — №37) — карточка
               # предупреждает у галочки «Проверено — внести» по ним, а не по регэкспу на сыром тексте
               "force_placeholders": _force_placeholders(a, q["project"], texts),
               # v0.63, круг 3 (решение по R63-05): реквизиты «стало», которых программа не подтвердила, — у каждого в
               # карточке действие «реквизит верен» (set_requisite_confirmed); состояние: ai / expert / confirmed
               "requisite_checks": _requisite_checks(a, project=q["project"]),
               # записи без подтверждения, которые программа заглушкой не заменяет (письмо «у другого органа», акт с чужим
               # названием): по отметке «Проверено — внести» правка с ними не внесётся — карточка говорит это у галочки
               "force_blocked": _force_blocked(a, q["project"], texts),
               "attachments": a.get("attachments") or [],
               "edit_was_src": a.get("edit_was_src") or {},
               "excluded_sources": choices_summary(a) if "source_journal" in a else [],
               "found_sources": [dict(file=s.get("file") or "", loc=s.get("loc") or "",
                                      section=s.get("section") or "", used=already_used(a, s),
                                      snippet=s.get("snippet") or s.get("text") or "", citation=mark)
                                 for s, mark in zip(found, found_marks)],
               "sources": [{"file": s.get("file", ""), "loc": s.get("loc", ""),
                            "attribution": s.get("attribution", ""), "n": s.get("n"),
                            "section": s.get("section", ""), "citation": mark,
                            "snippet": s.get("snippet") or s.get("text") or ""}
                           for s, mark in zip(srcs, selected_marks)]})
    meta = context[3]
    from pmoos.output.answer_form import revision as form_revision
    return {"answers": out, "project": q["project"], "form_revision": form_revision(stored),
            **({"citations": {k: v for k, v in citations.items() if k != "issues"}
                | {"affected": len(citations["issues"])}} if citations is not None else {}),
            "diesel_history": (context[4].parent / "diesel_checks").exists(),
            "recovery": recovery,
            "manual_review": bool(stored.get("manual_review")),
            "correction_warning": (meta.get("note") or "Перечень корректировки не прочитан.") if meta.get("broken") else ""}


def api_missing_docs(q, body):
    """Дозагрузка по ответам, включая текущие предложения и прерванные запросы."""
    from pmoos.output.answer_topic import findings
    from pmoos.pipeline.table_location import describe, reason as table_reason
    from pmoos.pipeline import block1_answers as B, reask
    from pmoos.pipeline.supplement_index import inventory
    from pmoos.output.answer_pending import missing_text, pending_reason
    from pmoos.answer_fields import request_view
    from pmoos.output.gaps import distinct_needs, work_for_answer
    from pmoos.output.answers_table import mark_text, oos_volume_label, ru_sections
    p = q["project"]
    with B._ANSWERS_LOCK:
        data = B.load_answers(p) or {}
        jobs, warnings = reask.latest(p, data)
        loaded = inventory(p)
        selection = None
        if q.get("selection") == "1":
            from pmoos.pipeline.project_search import selection as snapshot
            selection = snapshot(p, data)
    from pmoos.pipeline.volume_assignment import availability, display
    details = {}
    missing_books = availability(p, data.get("answers", []), data.get("target"), details=details)
    items = []
    for stored in data.get("answers", []):
        raw = request_view(stored)
        a = display(raw, missing_books, details)
        n = str(a.get("number"))
        att = [str(x) for x in (a.get("attachments") or []) if str(x).strip()]
        miss = missing_text(a)
        task = pending_reason(a)
        ans = str(a.get("user_answer") or a.get("answer") or "")
        need = ans.lstrip().lower().startswith("требуется") or bool(not miss and task)
        work = work_for_answer(a) if not selection else {}
        if not (selection or att or miss or need or work.get("action") or n in loaded or n in jobs):
            continue
        files = sorted(loaded.get(n, []))
        remark = a.get("remark") or ""
        table_note = table_reason(p, a) if not selection else ""
        topic_notes = [item["message"] for item in findings(a)
                       if item["field"] == "missing_data"] if not selection and miss else []
        loc = mark_text(ru_sections(a.get("edit_location") or ""), a, numbers=False)
        items.append({"number": n, "remark": remark if selection else remark[:160], "status": a.get("status"),
                      "attachments": att, "missing_data": miss, "requires": need, "pending_reason": task,
                      "request_warnings": topic_notes,
                      "work": work, "attachment_labels": [mark_text(x, a) for x in distinct_needs(att)] if work else att,
                      "full_remark": remark, "volume": oos_volume_label(a),
                      "location": describe(loc, table_note)
                      + (" [⚠ адрес правки не сходится с томом]" if a.get("location_struct") and not table_note else ""),
                      "loaded": files, "revision": reask.revision(raw, files), "proposal": jobs.get(n),
                      "previous_job": a.get("reask_from") if a.get("status") == "draft" else None})
    return {"items": items, "total": len(items), "warnings": warnings, "running": B.answers_running(p),
            "loaded_total": sum(len(it["loaded"]) for it in items), "selection": selection}


def _checked_task(project, body):
    if "task_revision" not in body:
        return {}
    from pmoos.pipeline.answer_task import check_launch
    check_launch(_cfg(), project, body["task_revision"])
    return {"task_revision": body["task_revision"]}


def api_reask(q, body):
    from pmoos.pipeline import block1_answers as B, reask
    project, action = body["project"], body.get("action")
    if action == "inspect":
        with B._ANSWERS_LOCK:
            return reask.review(project, body)
    with (_single("corr_write", project, "Идёт запись томов. Дождитесь окончания."),
          _corr_file_lock(project), B._ANSWERS_LOCK, B.answer_write_lock(project)):
        if action == "start":
            _checked_task(project, body)
            return reask.start(project, body, _ot(project))
        if action in ("choose", "restore"):
            return reask.review(project, body)
        raise ValueError("Обновите страницу для безопасного повторного поиска.")


def _stale_notes(a: dict) -> list[str]:
    """v0.62, R_B (R-03): строки «⚠ ПО СПРАВОЧНИКУ ПРОГРАММЫ: …» для карточки (те же, что в «Ответах»)."""
    try:
        from pmoos.output.answers_table import stale_notes
        return stale_notes(a)
    except Exception:  # noqa: BLE001 — пометка вторична, карточка важнее
        return []

def _checks_failed(a: dict) -> list:
    """v0.63, круг 7: названия защитных проверок ответа, не выполненных из-за сбоя программы (поле checks_failed)."""
    from pmoos.pipeline.volumes import checks_failed
    return checks_failed(a)


def _checks_failed_note(a: dict) -> str:
    """Причина для карточки: «проверка «…» не выполнена из-за сбоя программы — запустите перепроверку ещё раз; если
    повторится — см. Журнал» («» — все проверки выполнены)."""
    from pmoos.pipeline.volumes import checks_failed, checks_failed_hint
    return checks_failed_hint(checks_failed(a))


def _view_check_failed(a: dict, ex: BaseException) -> dict:
    """v0.63, круг 7: расчёт предупреждения у галочки упал целиком — карточка не молчит: под ключом «!» причина «не
    удалось проверить» (то же, что отдаёт docx_writer._force_shall_view при сбое одного тома); сбой — в журнал."""
    from pmoos.pipeline.volumes import CHECK_WRITE, check_fail_log, checks_failed_hint
    check_fail_log(a.get("number"), CHECK_WRITE, ex, "карточка ответа")
    return {"!": [checks_failed_hint([CHECK_WRITE], "по отметке «Проверено — внести» правка не внесётся; запустите "
                                                   "перепроверку ещё раз")]}


def _unchecked_reqs(a: dict) -> bool:
    """v0.62, R_B (R-07): реквизиты ответа проверены не полностью (сработал предел сторожа) — как в «Ответах»."""
    try:
        from pmoos.output.answers_table import unchecked_notes
        return bool(unchecked_notes(a))
    except Exception:  # noqa: BLE001 — пометка вторична, карточка важнее
        return False


def _wo_unchecked(ents) -> list:
    """Список сущностей без служебной метки «реквизиты в части текста не проверены» (её показывает своя строка)."""
    try:
        from pmoos.output.docx_writer import B_LONG_LABEL
    except Exception:  # noqa: BLE001
        return list(ents or [])
    return [x for x in (ents or []) if str(x) != B_LONG_LABEL]


# Только предложения, реально показанные в предпросмотре этого процесса.
# В памяти остаются отпечатки, а не содержимое проектных документов.
_placement_previews = {}


def _placement_key(number, revision, volume, candidate):
    from pmoos.output.manual_review import _digest
    return _digest([str(number), revision, str(volume), candidate.get("mode") or "replace",
                    candidate.get("text"), candidate.get("heading") or ""])


def _placement_basis(project):
    """Место зависит и от соседних правок, версии индекса и показателей объекта."""
    from pmoos.paths import project_paths
    from pmoos.output.docx_writer import _file_key
    from pmoos.normatives.engine import _user_yaml
    root = project_paths(project)["root"]
    files = ("answers.json", "decisions.jsonl", "pk_scheme.json", "registry.json", "versions.json", "index_state.json",
             "content_sigs.json", "bm25_corpus.pkl")
    keys = []
    for path in [*(root / name for name in files), _user_yaml()]:
        try:
            keys.append(_file_key(path))
        except FileNotFoundError:
            keys.append(None)
    return tuple(keys)


def _remember_placements(project, revision, revisions, volumes, *, basis=None):
    from uuid import uuid4
    keys = set()
    duplicates = set()
    for book in volumes:
        for change in book.get("changes") or []:
            number = str(change.get("number"))
            item = change.get("candidate")
            if change.get("placement_problem") and change.get("review_place") and revisions.get(number):
                keys.add(("review", number, revisions[number], change["review_place"]))
            if (not isinstance(item, dict) or not item.get("text") or change.get("candidate_blocked")
                    or not revisions.get(number)):
                continue
            token = change.get("volume_token") or book.get("volume")
            key = _placement_key(number, revisions[number], token, item)
            if key in keys:
                duplicates.add(key)
            keys.add(key)
    keys.difference_update(duplicates)
    _placement_previews.pop(project, None)
    if len(_placement_previews) >= 8:
        _placement_previews.pop(next(iter(_placement_previews)))
    preview_id = uuid4().hex
    _placement_previews[project] = revision, keys, basis if basis is not None else _placement_basis(project), preview_id
    return preview_id


def api_corr_accept(q, body):
    """УЗЕЛ 1: «Принять место» — найденный программой абзац тома становится «было»."""
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, accept_placement
    if not body.get("revision"):
        raise ValueError("Откройте актуальную карточку и повторите проверку размещения.")
    project = body["project"]
    with _corr_file_lock(project), _ANSWERS_LOCK:
        number = str(body.get("number", ""))
        _, row = _citation_card(body)
        revision, keys, basis, preview_id = _placement_previews.get(project, (None, (), None, None))
        key = _placement_key(number, body["revision"], body.get("volume", ""), body)
        if not preview_id or body.get("preview_id") != preview_id or key not in keys:
            raise ValueError("Место не совпадает с текущим предпросмотром. Повторите проверку размещения.")
        from pmoos.output.placement_source import edition, select_source
        folder = _corr_dir(project, create=False)
        source_files = edition(select_source(folder, str(body.get("volume") or "")))
        if revision != _corr_revision(folder) or basis != _placement_basis(project):
            raise ValueError("Место не совпадает с текущим предпросмотром. Повторите проверку размещения.")
        if row.get("needs_ai") or not str(row.get("user_answer") or row.get("answer") or "").strip():
            raise ValueError("Сначала напишите и сохраните ответ на замечание.")
        if row.get("status") == "rejected":
            raise ValueError("Ответ отклонён. Сначала согласуйте его текст.")
        a = accept_placement(body["project"], number, str(body.get("volume", "")),
                             str(body.get("text", "")), mode=str(body.get("mode") or "replace"),
                             heading=str(body.get("heading") or ""), source_files=source_files)
        _placement_previews.pop(project, None)
    return {"ok": True, "status": a.get("status"), "edit_was": a.get("edit_was", "")}


def api_return_place(q, body):
    """Вернуть правку в черновик, не распространяя прежнюю цитату на другой том."""
    from datetime import datetime
    from pmoos.output.source_review import restore_place
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _save
    project = body["project"]
    token = str(body.get("volume") or "")
    with (_single("corr_write", str(project), "Идёт обработка томов. Повторите действие позже."),
          _corr_file_lock(project), existing_project_only(), _ANSWERS_LOCK):
        data, a = _citation_card(body)
        revision, keys, basis, preview_id = _placement_previews.get(project, (None, (), None, None))
        key = ("review", str(a["number"]), body["revision"], token)
        places = a.get("placements") or {}
        folder = _corr_dir(project, create=False)
        if (not preview_id or body.get("preview_id") != preview_id or key not in keys
                or revision != _corr_revision(folder) or basis != _placement_basis(project)):
            raise ValueError("Повторите проверку размещения перед возвратом места на сверку.")
        if token not in places:
            from pmoos.output.placement_source import leftover, past_choices
            previous = leftover(past_choices(folder), a, token)
            if not previous:
                raise ValueError("Прежнее место не найдено. Повторите проверку размещения.")
            places[token] = {"was": previous, "from_journal": True}
        event = {"at": datetime.now().isoformat(timespec="seconds"), "volume": token,
                 "previous": places[token], "status": a.get("status"), "force_apply": a.get("force_apply")}
        event.update(restore_place(a, token, places[token]))
        a.setdefault("placement_history", []).append(event)
        del places[token]
        if not any(not k.startswith("_") for k in places):
            a.pop("placements", None)
        _update_force(a, {token: False})
        a.update(status="draft", flags_stale=True, edited_at=event["at"])
        _save(project, data)
        _placement_previews.pop(project, None)
    return {"ok": True, "status": "draft", "volume": token}


def _force_map(raw) -> dict:
    """v0.59, п.1: force_apply ответа в виде {том: true} (True — {"*": true}; мусор — {})."""
    if raw is True:
        return {"*": True}
    if not isinstance(raw, dict):
        return {}
    return {str(t): True for t, v in raw.items() if v and str(t).strip()}


# v0.59c, Т14в, п.3: поля ответа, которые пишет ЭКСПЕРТ (edit_answer / accept_placement / set_decisions). Если за время
# перепроверки флагов после отметки (до 30 с, вне замка) хоть одно из них изменилось — флаги, посчитанные по старому
# «стало», в файл не сливаются (их уже пересчитала сама правка эксперта)
_EXPERT_KEYS = ("sources", "source_history", "source_journal", "error", "generation_errors", "needs_ai",
                "calc_task", "calc_history",
                "recovery_note",
                "target_volumes", "destination_choice", "destination_history", "review_volumes",
                "source_target_files", "oos_volume",
                "answer", "correction", "edit_location", "edit_was", "edit_shall", "missing_data", "attachments",
                "volume_edits", "status", "user_answer", "expert_fields", "placements",
                "confirmed_requisites")       # v0.63, круг 3: подтверждения реквизитов — тоже решение эксперта


def _force_volumes(a: dict) -> list[str]:
    """Прежняя индивидуальная правка сама по себе не расширяет список адресатов."""
    from pmoos.pipeline.legacy_destination import effective, adjacent_only
    if adjacent_only(a):
        return []
    return effective(a) or [str(t) for t in (a.get("volume_edits") or {}) if str(t).strip()]


def _update_force(a, changes):
    """Изменить отметки в одной копии, до записи и пересчёта пометок."""
    fa = _force_map(a.get("force_apply"))
    for tok, on in changes.items():
        if on:
            fa[tok] = True
        elif tok == "*":
            fa = {}
        else:
            if fa.pop("*", None):
                fa.update({t: True for t in _force_volumes(a)})
            fa.pop(tok, None)
    if fa:
        a["force_apply"] = fa
    else:
        a.pop("force_apply", None)
    return fa


def _check_force_targets(a, changes):
    from pmoos.pipeline.legacy_destination import adjacent_only
    if any(changes.values()) and adjacent_only(a):
        raise ValueError("Сначала выберите том ООС для правки.")
    allowed = _force_volumes(a)
    for tok, on in changes.items():
        # Снять лишнюю отметку из прежней версии должно быть можно.
        if on and tok != "*" and tok not in allowed:
            raise ValueError(f"№{a.get('number')}. Том {tok} не среди томов-адресатов правки. "
                             "Проверьте назначение и выберите нужный том.")


def _require_force(project, a, *, working=False, tokens=("*",)):
    from pmoos.pipeline.block1_answers import _require_final_text
    from pmoos.pipeline.table_location import require as check_table
    from pmoos.output.source_review import require_current_sources
    st, number = a.get("status"), a.get("number")
    if st not in ("accepted", "edited") or a.get("needs_ai") or a.get("error"):
        raise ValueError(f"ответ №{number} {'отклонён' if st == 'rejected' else 'ещё не принят'} — сначала примите "
                         "ответ (кнопка «Принять»), затем поставьте отметку «Проверено — внести».")
    _require_final_text(a, working=working)
    check_table(project, a, tokens)
    require_current_sources(project, [a])


def set_force_apply(project: str, number: str, volume: str, on: bool, recheck: bool = True,
                    *, card=None) -> dict:
    """v0.59, п.1: «ПРОВЕРЕНО — ВНЕСТИ» (решение эксперта): отметка force_apply[том] ответа — правка этого тома при записи
    вносится, даже если программа увела её вручную содержательным правилом (чужой ПК, противоречие, заглушка, косметика,
    подставленные значения…); структурные защиты остаются. volume «*» — все тома. Снятие галочки — убрать отметку.
    block1_answers.edit_answer новое поле не пропускает (_EDIT_FIELDS) — пишем прямо в answers.json его же атомарной
    записью (_save: tmp + replace) и, как другие решения, строкой в decisions.jsonl.
    recheck=False (ревью v0.59b, F14): флаги не пересчитывать — вызывающий сделает это сам один раз (api_answer_edit:
    несколько галочек + правка полей = одна перепроверка, а не по одной на каждую).
    v0.59c, Т14в, п.3 (гонка отметок): отметка ставится и сохраняется ПОД ЗАМКОМ записи answers.json (быстро), долгая
    перепроверка флагов (загрузка томов, до 30 с) идёт вне замка на копии ответа, затем файл перечитывается и под замком
    в него сливается только СВОЙ ответ — force_apply берётся с диска (вторая галочка за это время не теряется); если за
    это время эксперт правил поля ответа (_EXPERT_KEYS) — флаги не сливаются (их пересчитала сама правка).
    п.5а: снятие галочки тома при отметке «*» раскладывает «*» на явные тома минус снятый (раньше «*» оставалась — галочка
    не снималась). п.5б: у ответа «предложен»/«отклонён» отметка не ставится — запись берёт только принятые и
    исправленные ответы. Совместную правку текста и отметок сохраняет edit_answer."""
    import copy
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _audit_entry, _save, load_answers
    from pmoos.paths import project_paths
    tok = str(volume or "").strip() or "*"
    stale = False
    with _ANSWERS_LOCK:
        data = load_answers(project) or {}
        a = _verify_card(card or {}, data, number)
        if type(on) is not bool:
            raise ValueError("Укажите, поставить или снять отметку.")
        if on:
            # Внешний запрос из карточки требует готового ответа. Внутреннюю
            # рабочую отметку дополнительно проверяет план записи каждого тома.
            _require_force(project, a, working=card is None, tokens=(tok,))
            _check_force_targets(a, {tok: on})
        fa = _update_force(a, {tok: on})
        a["flags_stale"] = True              # до перепроверки (ниже или вызывающим)
        _save(project, data)
        snap = copy.deepcopy(a)
        base = {k: copy.deepcopy(a.get(k)) for k in _EXPERT_KEYS}
    # v0.59b, Т14а, п.5: флаги ответа — заново, как после правки эксперта (edit_answer → volumes._reflag): отметка
    # снимает «значения подставлены программой» (volumes.filled_unreviewed), а сохранённая причина «ПРАВКА НЕ
    # ЗАВЕРШЕНА» (overclaim_reason) без пересчёта продолжала бы требовать «проверить значения, подставленные
    # программой»; снятие отметки — причина возвращается
    if recheck:
        _recheck_answer_flags(project, snap)                 # долго — вне замка, на копии
        with _ANSWERS_LOCK:
            data = load_answers(project) or {}
            cur = next((x for x in data.get("answers", []) if str(x.get("number")) == str(number)), None)
            if cur is not None and all(cur.get(k) == base.get(k) for k in _EXPERT_KEYS) \
                    and _force_map(cur.get("force_apply")) == _force_map(snap.get("force_apply")):
                # ревизия R (apply, 5_same_answer_first_slower): флаги зависят от отметок (filled_unreviewed смотрит
                # forced(том)) — сливаются только если отметки на диске те же, с какими их считали; иначе их уже посчитала
                # (или досчитает) перепроверка той галочки, что изменила отметки, — своё не сливаем
                cur.clear()
                cur.update(snap)
                _save(project, data)
            if cur is not None:
                fa = _force_map(cur.get("force_apply"))      # отметки — с диска (вторая галочка за это время не теряется)
                stale = bool(cur.get("flags_stale"))         # v0.62, D-05: перепроверка не выполнилась — сказать
    what = ("отмечено" if on else "снято") + " «Проверено — внести»" + (" (все тома)" if tok == "*" else f", том {tok}")
    try:
        dec = project_paths(project)["decisions"]
        dec.parent.mkdir(parents=True, exist_ok=True)
        with _ANSWERS_LOCK, dec.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_audit_entry(data, str(number), "force_apply", what), ensure_ascii=False) + "\n")
    except OSError as ex:  # noqa: BLE001 — журнал решений не должен ронять саму отметку
        print(f"[m4] decisions.jsonl: {ex}", flush=True)
    return {"ok": True, "number": str(number), "force_apply": fa, "flags_stale": stale}


def _recheck_answer_flags(project: str, a: dict) -> None:
    """v0.59b, Т14а, п.5: перепроверка флагов ОДНОГО ответа без ИИ после отметки «Проверено — внести» — та же, что
    делает block1_answers.edit_answer (volumes._reflag по текстам томов); томов нет — хотя бы приставка «ПРАВКА НЕ
    ЗАВЕРШЕНА» и её причина (recheck_overclaim). Сбой перепроверки отметку не роняет: flags_stale."""
    from datetime import datetime
    try:
        from pmoos.pipeline.volumes import _reflag, volume_texts
        texts = volume_texts(project)
        if texts:
            _reflag(project, [a], texts)
            a["flags_rechecked_at"] = datetime.now().isoformat(timespec="seconds")
            a.pop("flags_stale", None)
            return
    except Exception as ex:  # noqa: BLE001 — перепроверка вторична, отметка сохраняется
        print(f"[m4] перепроверка флагов №{a.get('number')} после отметки не выполнена: {ex}", flush=True)
    try:
        from pmoos.pipeline.block1_answers import recheck_overclaim
        recheck_overclaim(a)
        a["flags_rechecked_at"] = datetime.now().isoformat(timespec="seconds")
    except Exception:  # noqa: BLE001
        a["flags_stale"] = True


def api_corr_force(q, body):
    """v0.59, п.1: галочка «Проверено — внести в том …» в карточке ответа и в предпросмотре корректировки:
    {project, number, volume, on}."""
    return set_force_apply(body["project"], str(body.get("number", "")), str(body.get("volume", "")),
                           body.get("on", True), card=body)


def _force_blocked(a: dict, project: str, texts: dict | None = None) -> dict:
    """v0.63, круг 3: записи «стало» по томам, из-за которых правка не внесётся и по отметке, хотя заглушек нет
    (docx_writer.force_shall_blocked); сбой — {} (предупреждение карточки вторично, запись отказ даст сама)."""
    try:
        from pmoos.output.docx_writer import force_shall_blocked
        return force_shall_blocked(a, texts, project)
    except Exception as e:  # noqa: BLE001 — защитная (круг 7): карточка говорит «не удалось проверить», а не молчит
        return _view_check_failed(a, e)


def _requisite_checks(a: dict, project: str = "") -> list:
    """v0.63, круг 3: реквизиты «стало», которых программа не подтвердила, с состоянием (ИИ / вписал эксперт / подтвердил
    эксперт) — для строк карточки с действием «реквизит верен»; при сбое явно показываем, что проверка не завершена."""
    try:
        from pmoos.output.docx_writer import requisite_checks
        checks = requisite_checks(a, project=project) if project else requisite_checks(a)
        rows = []
        for c in checks:
            row = {"ent": str(c.get("ent") or ""), "state": str(c.get("state") or "ai")}
            if c.get("kind") == "norm":
                row["kind"] = "norm"
            rows.append(row)
        return rows
    except Exception as e:  # noqa: BLE001
        _log(f"[answers] №{a.get('number')}: реквизиты для подтверждения: {e}")
        return [{"state": "unavailable", "ent": "Проверка реквизитов и нормативных ссылок не завершена."}]


def set_requisite_confirmed(project: str, number: str, entity: str, on: bool, recheck: bool = True,
                            *, card=None) -> dict:
    """v0.63, круг 3 (решение по R63-05): «РЕКВИЗИТ ВЕРЕН» — эксперт сверил с документом реквизит «стало», которого
    программа не нашла в источниках (или нашла у другого органа / с другим названием акта), и подтвердил именно его.
    В answers.json — confirmed_requisites: ключи записей (docx_writer.req_keys: номер и дата / название организации; у
    письма — ещё орган, у акта — название). Запись изменилась — ключ другой, подтверждение не действует. Подтверждённый
    реквизит программа заглушкой не заменяет; правка с ним вносится по отметке «Проверено — внести» с предупреждением во
    всех документах. Отметка «внести» без этого действия реквизит НЕ подтверждает. on=False — снять подтверждение.
    Запись — под замком answers.json; перепроверка флагов ответа — вне замка на копии (как set_force_apply)."""
    import copy
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _audit_entry, _save, load_answers
    from pmoos.paths import project_paths
    from pmoos.output.docx_writer import req_keys, req_text
    ent = str(entity or "").strip()
    if not ent:
        raise ValueError("не указана запись реквизита")
    stale = False
    with _ANSWERS_LOCK:
        data = load_answers(project) or {}
        a = _verify_card(card or {}, data, number)
        from pmoos.pipeline.source_context import current_issues
        if on and (a.get("sources") or "source_history" in a or current_issues(a)):
            from pmoos.output.source_review import require_current_sources
            require_current_sources(project, [a])
        texts = [str(a.get("edit_shall") or "")] + [str((ve or {}).get("edit_shall") or "")
                                                    for ve in (a.get("volume_edits") or {}).values() if isinstance(ve, dict)]
        keys: list[str] = []
        for t in texts:
            keys += [k for k in req_keys(req_text(t), ent) if k not in keys]
        if not keys:
            raise ValueError(f"в «стало» ответа №{number} такой записи нет: «{ent[:120]}» — подтверждать нечего "
                             f"(текст правки изменился — обновите карточку)")
        conf = [str(x) for x in (a.get("confirmed_requisites") or [])]
        conf = [k for k in conf if k not in keys] + (keys if on else [])
        if conf:
            a["confirmed_requisites"] = conf
        else:
            a.pop("confirmed_requisites", None)
        a["flags_stale"] = True
        _save(project, data)
        snap = copy.deepcopy(a)
        base = {k: copy.deepcopy(a.get(k)) for k in _EXPERT_KEYS}
    if recheck:
        _recheck_answer_flags(project, snap)                 # долго — вне замка, на копии
        with _ANSWERS_LOCK:
            data = load_answers(project) or {}
            cur = next((x for x in data.get("answers", []) if str(x.get("number")) == str(number)), None)
            if cur is not None and all(cur.get(k) == base.get(k) for k in _EXPERT_KEYS) \
                    and _force_map(cur.get("force_apply")) == _force_map(snap.get("force_apply")):
                cur.clear()
                cur.update(snap)
                _save(project, data)
            if cur is not None:
                stale = bool(cur.get("flags_stale"))
                conf = [str(x) for x in (cur.get("confirmed_requisites") or [])]
    what = ("реквизит подтверждён экспертом («реквизит верен»): " if on else "подтверждение реквизита снято: ") + ent[:200]
    try:
        dec = project_paths(project)["decisions"]
        dec.parent.mkdir(parents=True, exist_ok=True)
        with _ANSWERS_LOCK, dec.open("a", encoding="utf-8") as f:
            f.write(json.dumps(_audit_entry(data, str(number), "requisite", what), ensure_ascii=False) + "\n")
    except OSError as ex:  # noqa: BLE001 — журнал решений не должен ронять само подтверждение
        print(f"[m4] decisions.jsonl: {ex}", flush=True)
    return {"ok": True, "number": str(number), "entity": ent, "confirmed": bool(on), "confirmed_requisites": conf,
            "flags_stale": stale}


def api_corr_requisite(q, body):
    """v0.63, круг 3: действие «реквизит верен» / «снять подтверждение» у записи в карточке ответа:
    {project, number, entity, on}."""
    if type(body.get("on", True)) is not bool:
        raise ValueError("Укажите, подтвердить реквизит или снять подтверждение.")
    return set_requisite_confirmed(body["project"], str(body.get("number", "")), str(body.get("entity", "")),
                                   body.get("on", True), card=body)


_VE_FIELDS = ("edit_location", "edit_was", "edit_shall")
_VE_NAMES = {"edit_location": "«где»", "edit_was": "«было»", "edit_shall": "«стало»"}


def _clean_volume_edits(raw) -> dict:
    """fields.volume_edits из карточки: {"6.1": {"edit_shall": "…"}} — только «где»/«было»/«стало» строками
    (форма шлёт лишь изменённые поля); прочее отбрасывается."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for tok, f in raw.items():
        if not isinstance(f, dict) or not str(tok).strip():
            continue
        g = {k: str(f.get(k) or "") for k in _VE_FIELDS if k in f}
        if g:
            out[str(tok).strip()] = g
    return out


def _ws(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _citation_card(body):
    from pmoos.pipeline.block1_answers import load_answers
    from pmoos.output.source_review import STALE
    project = body.get("project")
    if not isinstance(project, str) or not project.strip() or not body.get("revision"):
        raise ValueError(STALE)
    data = load_answers(project)
    return data, _verify_card(body, data, str(body.get("number", "")))


def api_destination(q, body):
    """Изменение только по открытой карточке и тому же списку редакций."""
    from pmoos.pipeline import destination_review as dest
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _save, answers_running
    from pmoos.index.indexer import is_running
    if not isinstance(body, dict) or body.get("action") not in ("inspect", "apply"):
        raise ValueError("Неизвестное действие с томами.")
    with _ANSWERS_LOCK:
        data, answer = _citation_card(body)
        project = body["project"]
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь окончания индексации и подготовки ответов.")
        section = str(data.get("target") or _cfg().get("target_section", "OOS") or "OOS")
        if body["action"] == "inspect":
            result = dest.inspect(project, answer, section, body["revision"])
        else:
            result = dest.apply(project, answer, section, body)
        _citation_card(body)
        if body["action"] == "apply":
            if answers_running(project) or is_running(project):
                raise ValueError(dest.STALE)
            _save(project, data)
        return result


def _diesel_protocol(body):
    from pmoos.index.indexer import is_running
    from pmoos.output import diesel_protocol as journal, diesel_review
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answer_write_lock, answers_running

    project, action = body.get("project"), body["action"]
    allowed = {"project", "number", "revision", "action"}
    if action == "diesel_history":
        allowed.add("offset")
    elif action == "diesel_record":
        allowed.update(("token", "note"))
    if not isinstance(project, str) or not project.strip() or set(body) - allowed:
        raise ValueError("Откройте сверку ДЭС заново.")

    def idle():
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")

    with existing_project_only():
        number = body.get("number")
        if action == "diesel_history":
            return journal.history(project, number, offset=body.get("offset", 0))
        record = action == "diesel_record"
        if not isinstance(number, str) or not number.strip() or not isinstance(body.get("revision"), str):
            raise ValueError(journal.STALE)
        if record:
            note = journal.note_text(body.get("note", ""))
            if not isinstance(body.get("token"), str) or len(body["token"]) != 64:
                raise ValueError(journal.STALE)
        idle()
        with _ANSWERS_LOCK:
            _, answer = _citation_card(body)
        # Для записи заново читаем PDF и проверяем сами числа вне замка ответов.
        result = diesel_review.inspect(project, answer)
        if not record:
            with _ANSWERS_LOCK:
                data, answer = _citation_card(body)
            current, token, warning = None, "", ""
            try:
                current = journal.basis(project, data, answer, result)
                token = journal.token(body["revision"], current)
            except (OSError, ValueError) as exc:
                warning = str(exc) if isinstance(exc, ValueError) else "Проверьте доступ к ведомости."
            try:
                log = journal.history(project, number, current=current)
            except (OSError, ValueError):
                log = dict(history=[], warning="Журнал сверок недоступен.")
                token = ""
            log["warning"] = " ".join(filter(None, (warning, log["warning"])))
            return dict(result, protocol=dict(log, token=token))

        with (_corr_file_lock(project, timeout=4), _ANSWERS_LOCK, answer_write_lock(project)):
            idle()
            data, answer = _citation_card(body)
            current = journal.basis(project, data, answer, result)
            if journal.token(body["revision"], current) != body["token"]:
                raise ValueError(journal.STALE)
            stamp = journal.input_stamp(project, current)

            def recheck():
                from pmoos.pipeline.remark_review import _file_id
                from pmoos.paths import project_paths

                _citation_card(body)
                journal.verify_pdf(project, current)
                form = project_paths(project)["remarks_dir"] / current["form"]["name"]
                if (_file_id(form) != current["form"]
                        or journal.input_stamp(project, current, check_bytes=True) != stamp):
                    raise ValueError(journal.STALE)
                idle()

            try:
                saved = journal.save(project, current, note, before_publish=recheck)
            except OSError as exc:
                raise ValueError("Не удалось записать протокол. Проверьте свободное место и доступ к проекту.") from exc
        try:
            log = journal.history(project, number, current=current, focus_note=None if saved else note)
            if journal.input_stamp(project, current) != stamp:
                raise ValueError(journal.STALE)
        except (OSError, ValueError):
            log = dict(history=[], warning="После записи не удалось подтвердить актуальность. Откройте сверку заново.")
        return dict(log, saved=saved)


def _inspect_answer_source(body):
    from pmoos.index.indexer import is_running
    from pmoos.output import diesel_review, fee_review, staff_review, source_review
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answers_running

    action, project = body["action"], body.get("project")
    expected = {"action", "project", "number", "revision"}
    if action in ("wash_fee", "fee_summary", "wash_pos"):
        expected.add("shown_sha")
    if action == "wash_pos" and ("pos_file" in body or "pos_sha" in body):
        expected.update(("pos_file", "pos_sha"))
    if action in ("fee", "wash", "wash_fee", "fee_summary", "wash_pos") and (set(body) != expected or
                            any(not isinstance(s, str) or not s.strip() for s in body.values())):
        raise ValueError(source_review.STALE)

    def idle():
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")

    with existing_project_only():
        with _ANSWERS_LOCK:
            _, answer = _citation_card(body)
        idle()
        if action == "fee_summary":
            from pmoos.output import cost_review
            result = cost_review.inspect(project, answer, body["shown_sha"])
        elif action == "wash_fee":
            from pmoos.output import wash_fee
            result = wash_fee.inspect(project, answer, body["shown_sha"])
        elif action == "wash_pos":
            from pmoos.output import wash_pos_review
            result = wash_pos_review.inspect(project, answer, body["shown_sha"],
                                             pos_file=body.get("pos_file"), pos_sha=body.get("pos_sha"))
        elif action == "wash":
            from pmoos.output import wash_review
            result = wash_review.inspect(project, answer)
        elif action == "fee":
            result = fee_review.inspect(project, answer)
        elif action == "diesel":
            result = diesel_review.inspect(project, answer)
        elif action == "staff_waste":
            from pmoos.output import staff_waste_review
            result = staff_waste_review.inspect(project, answer, body.get("shown_sha"))
        elif action == "staff_pos":
            from pmoos.output import staff_pos_review
            result = staff_pos_review.inspect(project, answer, body.get("shown_sha"))
        else:
            result = staff_review.inspect(project, answer)
        idle()
        with _ANSWERS_LOCK:
            _citation_card(body)
        return result


def api_source_review(q, body):
    from pmoos.output import source_lookup, source_review
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _save, answers_running
    from pmoos.index.indexer import is_running
    action = body.get("action")
    if action in ("diesel_preview", "diesel_record", "diesel_history"):
        return _diesel_protocol(body)
    if "lookup" in body and action not in ("inspect_found", "add_found"):
        raise ValueError(source_review.STALE)
    if action in ("staff", "staff_pos", "staff_waste", "diesel", "fee", "wash", "wash_fee", "fee_summary", "wash_pos"):
        try:
            return _inspect_answer_source(body)
        except FileNotFoundError as exc:
            raise ValueError("Объект или источник больше недоступен. Откройте список объектов заново.") from exc
    if action in ("table_bookmarks", "remove_bookmarks", "clean_bookmarks"):
        from pmoos.output import table_bookmarks
        from pmoos.pipeline.block1_answers import answer_write_lock
        with _ANSWERS_LOCK:
            _, answer = _citation_card(body)
        project = body["project"]
        with _single("source_lookup", project, "Дождитесь завершения сверки источника."):
            if answers_running(project) or is_running(project):
                raise ValueError(source_review.STALE)
            notes, original = table_bookmarks.change(answer, body)
            # Другой процесс может сохранить ответ между чтением редакции и записью.
            with _ANSWERS_LOCK, answer_write_lock(project):
                data, current = _citation_card(body)
                if answers_running(project) or is_running(project):
                    raise ValueError(source_review.STALE)
                table_bookmarks.put(current, body, notes, original)
                _save(project, data)
                return dict(number=current["number"], status=current["status"], table_bookmarks=notes)
    if action not in ("inspect", "apply", "inspect_found", "add_found", "lookup", "books", "quote_location",
                      "check_set", "exclude", "restore"):
        raise ValueError("Неизвестное действие с источником.")
    with _ANSWERS_LOCK:
        _, answer = _citation_card(body)
    project = body["project"]
    ordinal = body.get("ordinal")
    if action in ("inspect", "apply", "inspect_found", "add_found", "exclude"):
        from pmoos.output.source_labels import check_request
        check_request(answer, body, ordinal, found=action in ("inspect_found", "add_found"))
    if action in ("books", "quote_location"):
        from pmoos.output import quote_location, source_books
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")
        with _single("source_lookup", project, "Идёт поиск в документах проекта. Дождитесь окончания."):
            result = (source_books.catalog(body, answer) if action == "books"
                      else quote_location.inspect(body, answer))
        with _ANSWERS_LOCK:
            _citation_card(body)
        return result
    if action == "check_set":
        if any(key in body for key in ("n", "pool", "citation_key", "lookup", "book")):
            raise ValueError(source_review.STALE)
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")
        if "citation_keys" in body:
            from pmoos.output.source_labels import card_labels
            markers = card_labels(answer.get("sources") or [], pool="selected", revision=body["revision"])
            if body["citation_keys"] != [m["key"] for m in markers]:
                raise ValueError(source_review.STALE)
        checks = source_review.check_set(project, answer)
        with _ANSWERS_LOCK:
            _citation_card(body)
        return dict(checks=checks, number=answer["number"])
    if action == "lookup":
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")
        with _single("source_lookup", project, "Идёт поиск в документах проекта. Дождитесь окончания."):
            result = source_lookup.search(answer, body)
        with _ANSWERS_LOCK:
            _citation_card(body)
        return result
    if action in ("inspect", "inspect_found"):
        preview = False
        if "lookup" in body:
            answer, mode = source_lookup.candidate(answer, body, ordinal)
            preview = mode == "target"
        view, _ = source_review.inspect(project, answer, ordinal, found=action == "inspect_found")
        if preview:
            view["warning"] = "Исправляемый том открыт для просмотра. Для обоснования нужен независимый источник."
            for item in view["options"]:
                item["key"] = ""
        with _ANSWERS_LOCK:
            _citation_card(body)
            source_lookup.recheck(body, ordinal)
        return view
    with (_single("corr_write", project, "Идёт запись томов. Дождитесь окончания."),
          _corr_file_lock(project), _ANSWERS_LOCK):
        if answers_running(project) or is_running(project):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")
        data, answer = _citation_card(body)
        if action in ("exclude", "restore"):
            source_review.change_selection(answer, body)
            _citation_card(body)
            _save(project, data)
            return dict(number=answer["number"], status=answer["status"])
        if "lookup" in body:
            candidate, mode = source_lookup.candidate(answer, body, ordinal)
            if mode == "target":
                raise ValueError("Исправляемый том можно только просмотреть.")
            answer["retrieved_sources"] = candidate["retrieved_sources"]
            hit = answer["retrieved_sources"][-1]
            stamp = source_lookup.selection_stamp(project, hit)
        view, choices = source_review.inspect(project, answer, ordinal, found=action == "add_found")
        if "lookup" in body:
            view["lookup_mode"] = mode
        _citation_card(body)
        source_review.apply(answer, body, view, choices)
        if "lookup" in body:
            source_lookup.recheck(body, ordinal)
            if stamp != source_lookup.selection_stamp(project, hit):
                raise ValueError(source_review.STALE)
        _save(project, data)
        return dict(number=answer["number"], status=answer["status"])


def _source_query(query):
    """Не теряем пустые значения и не выбираем одну из двух разных позиций."""
    params = urllib.parse.parse_qs(query, keep_blank_values=True)
    for key, values in params.items():
        if len(values) != 1 or (key in ("ordinal", "pool", "lookup", "book", "citation_key", "page", "n")
                                and not values[0].strip()):
            raise ValueError("Неоднозначный адрес источника. Откройте страницу из карточки заново.")
    return {key: values[0] for key, values in params.items() if values[0]}


def api_source_page(q, raw):
    from pmoos.output import source_lookup, source_page, source_review, issue_sources
    if "book" in q:
        if any(key in q for key in ("citation_key", "pool", "lookup", "ordinal", "n")):
            raise ValueError(source_review.STALE)
        from pmoos.output import source_books
        from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answers_running
        from pmoos.index.indexer import is_running
        with _ANSWERS_LOCK:
            _, answer = _citation_card(q)
        if answers_running(q["project"]) or is_running(q["project"]):
            raise ValueError("Дождитесь завершения индексации и подготовки ответов.")
        result = source_books.read(q, answer, raw)
        with _ANSWERS_LOCK:
            _citation_card(q)
        return result
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK
    with _ANSWERS_LOCK:
        _, answer = _citation_card(q)
        original_answer = answer
        from pmoos.output.source_labels import check_request
        value = q.get("ordinal")
        if type(value) not in (int, str) or not re.fullmatch(r"0|[1-9][0-9]{0,8}", str(value)):
            raise ValueError(source_review.STALE)
        ordinal = int(value)
        check_request(answer, q, ordinal, found=q.get("pool") == "found")
        if "lookup" in q:
            if q.get("pool") != "found":
                raise ValueError(source_review.STALE)
            answer, _ = source_lookup.candidate(answer, q, ordinal)
        source, _, fallback = source_review.reference(answer, ordinal, found=q.get("pool") == "found")
        if fallback and q.get("pool") != "found":
            raise ValueError(source_review.STALE)
    name = issue_sources._relative(source.get("file"))
    root = issue_sources._root(q["project"])
    index = issue_sources._read_json(root / "index_state.json")
    info = next((v for k, v in index.get("files", {}).items() if k.replace("\\", "/") == name), {})
    sha = issue_sources._sha(info.get("raw_sha"))
    if (not sha or any(source.get(k) and issue_sources._sha(source[k]) != sha
                       for k in ("raw_sha", "sha256"))
            or source.get("version") and source["version"] != info.get("version")):
        raise ValueError("Редакция PDF не подтверждена. Сверьте исходный файл и обновите индекс.")
    if source.get("doc_sha"):
        from pmoos.versioning.versions import inactive_files
        context = issue_sources._index(q["project"], index, inactive_files(q["project"]))
        expected = issue_sources._document(q["project"], name, context)[2]
        if expected != issue_sources._sha(source["doc_sha"]):
            raise ValueError("Редакция извлечённого текста не совпадает. Сверьте источник заново.")
    review = q.get("check", "")
    if review not in ("", "noise", "waste", "mass", "tkr", "duration"):
        raise ValueError("Неизвестный вид проверки страницы.")
    if review and issue_sources._sha(q.get("shown_sha")) != sha:
        raise ValueError("Редакция изменилась. Откройте страницу ещё раз.")
    options = {}
    if review == "duration":
        fields = {"project", "number", "revision", "page", "ordinal", "pool", "lookup",
                  "citation_key", "check", "shown_sha"}
        if set(q) - fields or not re.fullmatch(r"[1-9][0-9]{0,6}", str(q.get("page", ""))):
            raise ValueError("Откройте страницу PDF заново и проверьте её номер.")
        options["duration"] = True
    if review == "noise":
        from pmoos.output.noise_request import guard
        options["noise_guard"] = guard(q, original_answer, name, sha)
    result = source_page.read_page(q["project"], name, sha, int(q.get("page", "0")),
                                   raw=raw or None, noise=review == "noise", waste=review == "waste",
                                   mass=review == "mass", tkr=review == "tkr", signs=not review, **options)
    with _ANSWERS_LOCK:
        _citation_card(q)
        source_lookup.recheck(q, ordinal)
    return result


def api_answer_requests(q, body):
    """История одного поля текущей карточки. Изменения идут через штатный редактор."""
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answer_write_lock, load_answers
    from pmoos.pipeline.input_recovery import verify_editor
    from pmoos.pipeline.request_history import preview
    required = {"project", "number", "revision", "scope", "sheet"}
    if (not isinstance(body, dict) or set(body) not in (required, required | {"selected"})
            or not all(isinstance(v, str) and v.strip() for v in body.values())):
        raise ValueError("Откройте карточку и выберите сохранённый запрос.")
    project = body["project"]
    with _ANSWERS_LOCK, existing_project_only(), answer_write_lock(project):
        data = load_answers(project)
        verify_editor(project, data, body)
        raw = _verify_card(body, data, body["number"])
        return preview(project, data, raw, body.get("selected"))


def api_answer_archive(q, body):
    from pmoos.pipeline.answer_archive import archive
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK
    project = body["project"]

    def revision(raw, data):
        context = _answer_context(project, data.get("answers", []))
        return _answer_card(raw, context)[1]

    with _ANSWERS_LOCK:
        return archive(project, body, revision)


def api_answer_edit(q, body):
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, load_answers, answer_write_lock
    with _ANSWERS_LOCK, answer_write_lock(body["project"]):
        data = load_answers(body["project"])
        before = _verify_card(body, data, str(body.get("number", "")))
        guard = None
        if body.get("track_input") is True:
            from pmoos.pipeline.input_recovery import verify_editor
            verify_editor(body["project"], data, body)

            def guard():
                fresh = load_answers(body["project"])
                if fresh != data:
                    raise _CardChanged("При сохранении изменились ответы. Ввод оставлен в редакторе. "
                                     "Сверьте изменения и откройте список заново.")
                verify_editor(body["project"], fresh, body)
                _verify_card(body, fresh, str(body["number"]))

        result = _answer_edit_locked(body, before, guard)
        if body.get("track_input") is True:
            # Пока шла запись, специалист мог набрать следующую фразу. Возвращаем
            # редакцию именно своей записи под тем же замком, не чужой из следующего запроса.
            try:
                from pmoos.pipeline.block1_answers import answer_by_number
                saved = load_answers(body["project"])
                raw = answer_by_number(saved, str(body["number"]))
                context = _answer_context(body["project"], saved["answers"])
                result = dict(result, saved_revision=_answer_card(raw, context)[1])
            except (OSError, KeyError, ValueError):
                pass  # Предыдущая правка уже записана. Оставить новый ввод для просмотра.
        return result


def _edit_marks(project, number, changes):
    """Сохранить группу отметок после общей проверки, под внешним замком карточки."""
    from pmoos.paths import project_paths
    from pmoos.pipeline.block1_answers import _audit_entry, _save, answer_by_number, load_answers
    data = load_answers(project)
    a = answer_by_number(data, number)
    if any(changes.values()):
        _require_force(project, a, tokens=[tok for tok, enabled in changes.items() if enabled])
    before = _force_map(a.get("force_apply"))
    if _update_force(a, changes) == before:
        return dict(a, unchanged=True)
    a["flags_stale"] = True
    _recheck_answer_flags(project, a)
    _save(project, data)
    with project_paths(project)["decisions"].open("a", encoding="utf-8") as f:
        for tok, on in changes.items():
            action = ("отмечено" if on else "снято") + f" «Проверено — внести», том {tok}"
            f.write(json.dumps(_audit_entry(data, number, "force_apply", action), ensure_ascii=False) + "\n")
    return a


def _answer_edit_locked(body, before, guard=None):
    """Ручная правка ответа: ответ / где / было / стало / приложить / не хватает.
    Т9, п. 1: и правки по томам (volume_edits) — раньше в карточке только для чтения, а в том по ним шло их
    «стало», а не исправленное экспертом верхнее (Т9-А: у 15 из 75 ответов правка эксперта молча не доходила до
    тома). Карточка шлёт fields.volume_edits = {"6.1": {изменённые поля}}; принимает их
    block1_answers.edit_answer. Ответ сервера — с предупреждениями (warnings): от edit_answer и свои —
    правка по тому не сохранилась; эксперт поправил верхнее «стало», а в тома идут правки по томам."""
    from pmoos.pipeline.block1_answers import _EDIT_FIELDS, edit_answer
    p, num = body["project"], str(body.get("number", ""))
    if not isinstance(body.get("fields"), dict):
        raise ValueError("Укажите изменённые поля ответа.")
    fields = dict(body["fields"])
    if set(fields).difference((*_EDIT_FIELDS, "volume_edits", "attachments", "force_apply")):
        raise ValueError("Есть неизвестные поля. Обновите карточку и проверьте правку.")
    if any(not isinstance(fields[k], str) for k in _EDIT_FIELDS if k in fields):
        raise ValueError("Текстовые поля ответа должны содержать строки.")
    if "answer" in fields and not fields["answer"].strip():
        raise ValueError("Ответ не может быть пустым. Введите текст или отклоните предложение.")
    if "attachments" in fields and not (isinstance(fields["attachments"], str)
            or isinstance(fields["attachments"], list) and all(isinstance(s, str) for s in fields["attachments"])):
        raise ValueError("Укажите приложения списком или строкой.")
    fa_req = fields.pop("force_apply", {})
    if not isinstance(fa_req, dict) or any(
        not isinstance(tok, str) or not tok.strip() or tok != tok.strip() or type(on) is not bool
        for tok, on in fa_req.items()
    ):
        raise ValueError("Для каждого тома укажите, поставить или снять отметку.")
    if "*" in fa_req and len(fa_req) > 1:
        raise ValueError("Выберите либо все тома, либо отдельные тома.")
    _check_force_targets(before, fa_req)
    if (fa_req or "revision" in body) and "volume_edits" in fields:
        sent = fields["volume_edits"]
        # При обычной правке допустимые тома проверяются после основного адреса.
        allowed = _force_volumes(before) if fa_req else None
        if not isinstance(sent, dict) or any(
            not isinstance(tok, str) or not tok.strip() or tok != tok.strip()
            or (allowed is not None and tok not in allowed) or not isinstance(row, dict) or not row
            or any(k not in _VE_FIELDS or not isinstance(v, str) for k, v in row.items())
            for tok, row in sent.items()
        ):
            raise ValueError("Проверьте номера томов и поля правки перед подтверждением.")
    ve_req = _clean_volume_edits(fields.pop("volume_edits", None))
    if ve_req:
        fields["volume_edits"] = ve_req
    top_before = str(before.get("edit_shall") or "")
    renew = ("revision" in body or "source_history" in before
             or bool(before.get("needs_ai") or before.get("error")))
    if not fields and fa_req:
        res = _edit_marks(p, num, fa_req)
    elif any(fa_req.values()):
        if renew:
            raise ValueError("Сначала сохраните правку и проверьте ответ. Поставьте отметку отдельно.")
        res = edit_answer(p, num, fields, force_changes=fa_req)
    elif fa_req and not renew:
        # Прежняя форма снимает галочки одновременно с текстовой правкой.
        # Список снятий не даёт разрешения поставить новую отметку.
        res = edit_answer(p, num, dict(fields, revoke_force=list(fa_req)))
    elif renew or before.get("confirmed_requisites") or before.get("placements") or before.get("force_apply"):
        res = edit_answer(p, num, fields, renew_approval=True, force_changes=fa_req,
                          **({"before_write": guard} if guard else {}))
    else:
        res = edit_answer(p, num, fields)
    # Снятие прежней отметки можно прислать и с неизменёнными полями.
    if fields and fa_req and not any(fa_req.values()):
        marks = _edit_marks(p, num, fa_req)
        if not marks.get("unchanged"):
            res = dict(marks, warnings=res.get("warnings", [])) if isinstance(res, dict) else (marks, res[1])

    def _lst(w) -> list[str]:
        w = [w] if isinstance(w, str) else list(w or []) if isinstance(w, (list, tuple)) else []
        return [str(x) for x in w if str(x).strip()]
    warns: list[str] = []
    a = res
    if isinstance(res, tuple):                       # (ответ, предупреждения)
        a = res[0] if res else {}
        warns += _lst(res[1] if len(res) > 1 else None)
    a = a if isinstance(a, dict) else {}
    own = "warnings" in a                            # edit_answer сам предупреждает (Т9, Y1) — его тексты главные
    for k in ("warnings", "edit_warnings", "_warnings"):
        warns += _lst(a.get(k))
    cur = a.get("volume_edits") or {}
    for tok, f in ve_req.items():
        got = cur.get(tok) if isinstance(cur, dict) else None
        lost = [k for k, v in f.items() if not isinstance(got, dict) or _ws(got.get(k)) != _ws(v)]
        if lost and not any(tok in w for w in warns):       # о чужом томе edit_answer уже сказал
            warns.append(f"правка по тому {tok} не сохранена ({', '.join(_VE_NAMES[k] for k in lost)}) — "
                         "проверьте том в «Правках по томам» и сохраните ещё раз")
    if not own and "edit_shall" in fields and _ws(top_before) != _ws(a.get("edit_shall")):
        rest = [t for t in _ve_override(a) if "edit_shall" not in (ve_req.get(t) or {})]
        if rest:
            warns.append("верхнее «стало» изменено, но в " + ("том " if len(rest) == 1 else "тома ") +
                         ", ".join(rest) + " идут правки по томам (их «стало») — поправьте и их")
    return {"ok": True, "status": a.get("status"), "warnings": list(dict.fromkeys(warns)),
            "unchanged": bool(a.get("unchanged"))}


def api_page_scan(q, body):
    """Лист по адресу источника или поля «Было». URL уже декодирован parse_qs."""
    from pmoos.output import page_scan
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, load_answers

    def card():
        if "number" in q or "revision" in q:
            with _ANSWERS_LOCK:
                return _verify_card(q, load_answers(q["project"]), q.get("number", ""))
        return None

    before = card()
    result = page_scan.render(q["project"], q.get("file"), q.get("loc", ""), before)
    if before is not None and before != card():
        raise ValueError("Карточка изменилась при открытии листа. Откройте замечание заново.")
    return result


def api_decide(q, body):
    """Решение по ответам. ПАКЕТНОЕ ПРИНЯТИЕ («Принять все», bulk или несколько номеров) принимает только
    непустые ответы БЕЗ пометок проверки (Т8, C3: «Принять все» принимало и ответы с выдумками, числами без
    источника и незавершёнными правками — в таблице пропадал «⚠НЕ ПРОВЕРЕН»). Остальные остаются на проверке:
    их эксперт принимает по одному кнопкой «✅ Принять» после просмотра. Правило — здесь, а не только в
    интерфейсе: любой пакетный вызов его соблюдает.
    Т8, перекрёстная проверка: пакет берёт только НЕРЕШЁННЫЕ ответы («предложен») — отклонённый, принятый и
    исправленный экспертом не трогаются (было: отклонённый ответ с флагами принимался — у отклонённого
    review_flags пуст); пометки считаются без скидки на статус (any_status)."""
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, answer_by_number, load_answers, set_decisions
    from pmoos.output.answers_table import review_flags
    from pmoos.output.answer_pending import pending_reason
    requested = body.get("numbers") or []
    if not isinstance(requested, list) or any(n is None or not str(n).strip() for n in requested):
        raise ValueError("Укажите номера замечаний.")
    project = body["project"]
    st = str(body.get("status", "accepted"))
    changes = body.get("reopen_changes") is True
    if changes and body.get("reopen_sources") is True:
        raise ValueError("Выберите одну причину возврата в черновики.")
    reopen = body.get("reopen_sources") is True or changes
    if reopen and (st != "proposed" or not requested or body.get("user_answer")
                   or not isinstance(body.get("revisions"), dict)):
        raise ValueError("Для возврата на сверку нужны номера и редакции выбранных ответов.")
    if st not in ("accepted", "rejected", "proposed", "edited"):
        raise ValueError("Неизвестный статус ответа.")
    bulk = bool(body.get("bulk") or len(requested) > 1)
    if "user_answer" in body and body["user_answer"] is not None and (
        not isinstance(body["user_answer"], str) or not body["user_answer"].strip()
    ):
        raise ValueError("Введите непустой текст ответа.")
    if body.get("user_answer") and bulk:
        raise ValueError("Сохраните текст каждого ответа отдельно.")
    kept: list[str] = []
    skipped: list[str] = []
    decided: list[str] = []
    missing: list[str] = []
    nums = []
    with _ANSWERS_LOCK:
        data = load_answers(project) or {}
        context = _answer_context(project, data.get("answers", []))
        decisions = []
        blocked = {}
        if bulk and st == "accepted":
            from pmoos.output.source_review import current_source_problems
            wanted = {str(n).strip() for n in requested}
            candidates = [a for a in data.get("answers", []) if str(a.get("number", "")) in wanted
                          and a.get("status", "proposed") == "proposed"]
            blocked = current_source_problems(project, candidates)
        from pmoos.output import quote_location
        check_page = quote_location.reviewer(project)
        for n in dict.fromkeys(str(x).strip() for x in requested):
            try:
                raw = answer_by_number(data, n)
            except KeyError:
                if reopen:
                    raise ValueError(f"Замечание №{n} отсутствует. Обновите список.") from None
                missing.append(n)
                continue
            a, revision = _answer_card(raw, context)
            checked = "revision" in body or "revisions" in body
            versions = body.get("revisions")
            expected = versions.get(n) if isinstance(versions, dict) else body.get("revision")
            if checked and expected != revision:
                raise _CardChanged(f"Ответ №{n}, источники или размещение изменились. "
                                 "Решения не сохранены. Обновите список и проверьте новую редакцию.")
            if body.get("user_answer") and body["user_answer"] != a.get("answer"):
                # Совместимость с ранней формой: новый текст проходит обычную
                # перепроверку, его нельзя подставить в уже согласованную запись.
                return dict(_answer_edit_locked(dict(body, number=n, revision=revision,
                                                      fields={"answer": body["user_answer"]}), raw),
                            count=1, message="Правка сохранена. Проверьте пометки перед согласованием.")
            status = str(a.get("status") or "proposed")
            if reopen:
                nums.append(n)
                decisions.append(dict(number=n, status="draft", expected=raw, reopen_sources=not changes,
                                      reopen_changes=changes))
                continue
            # Пустые предложения отдельно от текстов с замечаниями. Оба
            # варианта остаются открыты, но в счётчиках это разные действия.
            if st == "accepted" and status == "proposed" and not str(a.get("answer") or "").strip():
                skipped.append(n)
                continue
            reason = ""
            if st == "accepted" and not (bulk and status != "proposed"):
                reason = pending_reason(a) or quote_location.reason(a, review=check_page)
            if reason:
                if bulk:
                    kept.append(n)
                    continue
                raise ValueError(f"№{n}. До согласования нужно {reason.rstrip('.')}.")
            if st == "accepted" and (not bulk or status == "proposed"):
                from pmoos.pipeline.source_context import current_issues
                if n in blocked:
                    kept.append(n)
                    continue
                from pmoos.output.source_review import missing_basis
                issues = current_issues(a)
                if not issues and (why := missing_basis(raw, project)):
                    issues = [why]
                if issues:
                    if bulk:
                        kept.append(n)
                        continue
                    raise ValueError(f"№{n}. Не все ссылки подтверждают ответ. {issues[0]}")
            if bulk and st == "accepted" and (status == "draft" or
                                               (status == "proposed" and "source_history" in raw)):
                kept.append(n)
                continue
            if status == st or (bulk and st == "accepted" and status != "proposed"):
                if st == status == "accepted" and not bulk:
                    from pmoos.output.source_review import require_current_sources
                    require_current_sources(project, [raw])
                decided.append(n)
                continue
            if st in ("accepted", "edited"):
                if st == "edited":
                    raise ValueError("Для правки введите новый текст ответа.")
                if a.get("needs_ai") or not str(a.get("answer") or "").strip():
                    skipped.append(n)
                    continue
                if a.get("flags_stale") or a.get("checks_failed") or a.get("error"):
                    if bulk:
                        kept.append(n)
                        continue
                    if a.get("manual_start") and not a.get("sources") and a.get("flags_stale"):
                        raise ValueError(f"№{n}. Нет подтверждённых источников. Загрузите исходные тома "
                                         "и проверьте текст и место правки.")
                    raise ValueError(f"№{n}. Проверка не завершена. Исправьте ошибки и нажмите "
                                     "«Проверить размещение правок», затем сверьте ответ.")
                if review_flags(a, any_status=True) and (bulk or (checked and body.get("confirm_flags") is not True)):
                    kept.append(n)
                    continue
            nums.append(n)
            decisions.append({"number": n, "status": st, "expected": raw})
        if decisions:
            set_decisions(project, decisions)
    msg = f"принято {len(nums)}" if st == "accepted" else f"решений: {len(nums)}"
    if reopen:
        purpose = "ответа с правкой" if changes else "источников"
        msg = f"Возвращено в черновики для сверки {purpose} — {len(nums)}."
    if kept:
        msg += f", оставлено на проверку {len(kept)} (есть пометки)"
    if skipped:
        msg += f", без текста ответа или с заглушкой — {len(skipped)}"
    if decided:
        msg += f", уже решены экспертом (не тронуты) — {len(decided)}"
    if missing:
        msg += ", больше нет замечаний №" + ", ".join(missing)
    return {"ok": True, "count": len(nums), "kept": kept, "kept_count": len(kept),
            "skipped": skipped, "decided": decided, "missing": missing, "message": msg}


def api_export(q, body):
    """v0.63. D-04 (остаток): одиночная кнопка выгрузки при открытом в Word/Excel файле отвечала «[Errno 13] Permission
    denied: 'C:\\…'» — теперь понятная причина, как у «Все сдаточные документы». D-17в: вторая такая же выгрузка по
    тому же объекту (другая вкладка браузера), пока идёт первая, не запускается."""
    p = str(body.get("project") or "")
    with _single("export", p, "выгрузка документов по этому объекту уже выполняется (возможно, в другой вкладке "
                              "браузера) — дождитесь её окончания"):
        try:
            return _export_do(q, body)
        except PermissionError as e:
            from pmoos.output.docx_writer import busy_text
            nm = Path(str(getattr(e, "filename", "") or "")).name
            raise RuntimeError(busy_text([nm], again="нажмите кнопку ещё раз") if nm else
                               "файл результата открыт в другой программе (Word, Excel) — закройте его и нажмите "
                               "кнопку ещё раз") from e


def _export_do(q, body):
    p, kind = body["project"], body.get("kind")
    if kind in ("working_set", "working_set_open"):
        from pmoos.output import working_set
        from pmoos.paths import existing_project_only
        from pmoos.pipeline.volumes import temporary_pk_scheme
        if not isinstance(p, str) or not p.strip() or "path" in body:
            raise ValueError("Откройте нужный объект и соберите рабочие документы заново.")
        with (_single("corr_write", p, "Дождитесь окончания обработки томов."),
              _corr_file_lock(p), existing_project_only(), temporary_pk_scheme()):
            if kind == "working_set":
                return working_set.build(p, expected=body.get("expected"))
            path = working_set.open_file(p, body.get("revision"), body.get("format"))
            return api_open(q, {"path": str(path)})
    if kind in ("answer_form", "answer_form_open"):
        from pmoos.output import answer_form
        from pmoos.paths import existing_project_only
        from pmoos.pipeline.volumes import temporary_pk_scheme
        if not isinstance(p, str) or not p.strip() or "path" in body:
            raise ValueError("Откройте нужный объект и соберите форму заново.")
        with (_single("corr_write", p, "Дождитесь окончания обработки томов."),
              _corr_file_lock(p), existing_project_only(), temporary_pk_scheme()):
            if kind == "answer_form":
                return answer_form.build(p, expected=body.get("expected"))
            path = answer_form.open_file(p, body.get("revision"), body.get("format"))
            return api_open(q, {"path": str(path)})
    if kind == "answers_docx":
        from pmoos.output.answers_table import build_answers_table_docx as f
    elif kind == "answers_xlsx":
        from pmoos.output.answers_table import build_answers_table_xlsx as f
    elif kind == "changes":
        from pmoos.output.changes_table import build_changes_xlsx as f
    elif kind == "gaps":
        from pmoos.output.gaps import build_gaps_xlsx as f
    elif kind == "deliverables":
        # все сдаточные документы разом — перевыпуск после правок ответов (Т8, C8)
        from pmoos.output.answers_table import build_deliverables
        errs: list = []                    # v0.62, D-04: открытый в Excel/Word файл — «не обновлены: …», остальные пишутся
        paths = {k: str(v) for k, v in build_deliverables(p, errors=errs).items()}
        if errs and not paths:
            raise RuntimeError("не обновлены: " + "; ".join(errs))
        return {"paths": paths, "not_updated": errs}
    elif kind == "draft":
        from pmoos.output.section_draft import build_section_draft
        tgt = str(_cfg().get("target_section", "OOS") or "OOS")
        return {"path": str(build_section_draft(p, tgt))}
    elif kind == "uprza_out":
        from pmoos.output.uprza_export import build_uprza_export
        result = build_uprza_export(p)
        issues = result.pop("reconciliation_issues", [])
        traffic = result.pop("traffic_rows", [])
        report, revision = result.pop("report"), result.pop("revision")
        return {"paths": {k: ([str(x) for x in v] if isinstance(v, (list, tuple)) else str(v))
                          for k, v in result.items()}, "reconciliation_issues": issues, "traffic_rows": traffic,
                "report": report, "revision": revision}
    else:
        raise ValueError(f"неизвестная выгрузка: {kind}")
    # Одиночная выгрузка сохраняет привычное имя. Не открываем прежний
    # документ на запись, пока новая копия не прошла проверку.
    from pmoos.output.docx_writer import _atomic_save
    from pmoos.output.working_set import filenames, write_checked
    from pmoos.paths import check_directory, project_paths
    folder = project_paths(p)["out"]
    check_directory(folder)
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / filenames(p)[kind]
    try:
        _atomic_save(dest, lambda tmp: write_checked(tmp, lambda path: f(p, out_path=path)))
    except PermissionError as exc:
        raise PermissionError(exc.errno, exc.strerror, str(dest)) from exc
    return {"path": str(dest)}


def _corr_dir(project: str, *, create=True) -> Path:
    """Исходные тома для корректировки живут ОТДЕЛЬНО от tmp_uploads: их не
    трогают ни индексация, ни «Очистить временные файлы»."""
    from pmoos.paths import check_directory, project_paths
    d = project_paths(project)["root"] / "corr_sources"
    for folder in (d, d / "_orig", d / "_orig" / "_заменённые"):
        check_directory(folder)
    if create:
        d.mkdir(parents=True, exist_ok=True)
    return d


def _corr_file_lock(project: str, *, timeout=0):
    """Та же защита для второго процесса программы с общей папкой данных."""
    import hashlib
    from pmoos.core.filelock import file_lock
    from pmoos.paths import check_directory, data_root, project_slug
    # Служебный файл вне проекта. Иначе опрос старой вкладки возродит удалённый объект.
    locks = data_root() / "locks"
    check_directory(locks)
    key = hashlib.sha256(project_slug(project).casefold().encode("utf-8")).hexdigest()
    return file_lock(locks / f"corr_{key}.lock", timeout=timeout, what="Исходные тома этого объекта")


def _corr_revision(cdir: Path) -> str:
    """Редакция всего видимого комплекта, включая исходники конверсий, без архивов."""
    import hashlib
    from pmoos.output.docx_writer import _file_key
    paths = [*cdir.glob("*.docx"), *(cdir / "_orig").glob("*")]
    files = []
    for path in sorted(paths):
        if path.is_symlink():
            raise ValueError(f"Вместо исходника «{path.name}» найдена ссылка. Проверьте папку томов.")
        if path.is_file():
            files.append((path.relative_to(cdir).as_posix(), _file_key(path)))
    raw = json.dumps([cdir.parent.name, files], ensure_ascii=True)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def _check_corr_revision(cdir: Path, request: dict) -> None:
    # Клиенты до 0.64 не передавали редакцию. Сохранение заменённых файлов обязательно и для них.
    if "source_revision" in request and request["source_revision"] != _corr_revision(cdir):
        raise RuntimeError("Набор исходных томов изменился. Обновите список и повторите действие.")


def api_corr_upload(q, body_bytes):
    """Загрузка ИСХОДНОГО тома раздела для внесения правок: .docx как есть;
    .pdf/.doc/.rtf/.odt приводятся к .docx (pmoos.ingest.convert: LibreOffice /
    Word 2007+ / текст PDF / OCR скана). Оригинал хранится в corr_sources/_orig."""
    from pmoos.ingest.convert import WORD_FORMATS, to_docx
    from pmoos.paths import valid_component
    name = Path(urllib.parse.unquote(q.get("name", "том.docx"))).name
    name = re.sub(_BAD_RX, "_", name)
    if not valid_component(name) or Path(name).suffix.lower() not in WORD_FORMATS:
        raise ValueError("нужен docx / doc / pdf / rtf / odt")
    import tempfile
    from docx import Document
    project = q["project"]
    cdir = _corr_dir(project)
    with (_single("corr_write", str(project), "Идёт обработка томов. Дождитесь окончания и повторите загрузку."),
          _corr_file_lock(project)):
        (cdir / "_orig").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cdir, prefix=".incoming-") as temp:
            stage = Path(temp)
            source = stage / name
            source.write_bytes(body_bytes)
            res = to_docx(source, stage / "converted")
            prepared = res["path"]
            try:
                # Один битый файл при повторной загрузке не должен заменять ни
                # проверенный Word, ни PDF-оригинал другой редакции.
                Document(prepared)
            except Exception as exc:
                raise ValueError("Не удалось открыть том в формате Word. Прежняя версия сохранена.") from exc
            from pmoos.output.volume_origin import check_volume
            from pmoos.paths import project_paths
            check_volume(prepared, incoming=source, folder=cdir, outputs=project_paths(project)["out"])
            dest = cdir / prepared.name
            # Конвертация скана может занять минуты. Проверяем непосредственно перед заменой.
            _check_corr_revision(cdir, q)
            moved, revision = _commit_volume_change(cdir, dest, prepared, source)
            note = res.get("note", "") or ""
            if source.suffix.lower() == ".pdf":
                note = ("Исходник — PDF. Правки на листах появятся в файле «_ПРАВКИ.pdf». "
                        "В «_РАБОЧАЯ_КОПИЯ.docx» сохраняется текст без рамок и штампов. "
                        "Для сохранения оформления Word загрузите исходный DOCX проектировщика. " + note)
            if moved:
                note += " Предыдущие исходники в corr_sources/_orig/_заменённые — " + ", ".join(moved)
            return {"saved": dest.name, "method": res["method"], "note": note.strip(), "source_revision": revision}


def _commit_volume_change(cdir, dest, prepared=None, source=None):
    """Сохранить прежнюю пару при замене и снятии тома. При отказе вернуть всю пару."""
    from pmoos.ingest.convert import WORD_FORMATS
    archived, written = [], []
    backup = cdir / "_orig" / "_заменённые"
    old = [p for p in (cdir / "_orig").glob("*") if p.is_file() and p.suffix.lower() in WORD_FORMATS
           and p.stem.casefold() == dest.stem.casefold()]
    old.extend(p for p in cdir.glob("*.docx") if p.name.casefold() == dest.name.casefold())
    if any(p.is_symlink() or not p.is_file() for p in old) or dest.is_symlink():
        raise ValueError("Проверьте папку исходников. Вместо тома найдена ссылка или папка.")
    try:
        for path in old:
            backup.mkdir(parents=True, exist_ok=True)
            saved = backup / path.name
            n = 2
            while saved.exists() or saved.is_symlink():
                saved = backup / f"{path.stem} ({n}){path.suffix}"
                n += 1
            path.replace(saved)
            archived.append((path, saved))
        if source is not None and source.suffix.lower() != ".docx":
            orig = cdir / "_orig" / source.name
            source.replace(orig)
            written.append((orig, source))
        if prepared is not None:
            prepared.replace(dest)
            written.append((dest, prepared))
        revision = _corr_revision(cdir)
    except Exception as exc:
        blocked = []
        undo = [*reversed(written), *((saved, previous) for previous, saved in reversed(archived))]
        for src, dst in undo:
            try:
                src.replace(dst)
            except OSError:
                blocked.append(src.name)
        if blocked:
            raise RuntimeError(f"Не все исходники восстановлены. Проверьте {', '.join(blocked)} и {backup}.") from exc
        raise RuntimeError("Изменение отменено. Закройте открытые файлы и повторите действие.") from exc
    return [path.name for path, _ in archived], revision


def api_corr_list(q, body):
    """Чтение списка никогда не переписывает пользовательский Word."""
    project = q["project"]
    with (_single("corr_write", str(project), "Идёт обработка томов. Обновите список после её завершения."),
          _corr_file_lock(project)):
        d = _corr_dir(project)
        revision = _corr_revision(d)
        vols = []
        for f in sorted(d.glob("*.docx")):
            pdf = d / "_orig" / f"{f.stem}.pdf"
            from_pdf = pdf.is_file()
            note = ""
            blocked = False
            try:
                from pmoos.output.volume_origin import check_volume
                from pmoos.paths import project_paths
                check_volume(f, folder=d, outputs=project_paths(project)["out"])
            except Exception as exc:
                blocked = True
                note = "Замените исходник перед формированием тома. " + str(exc)[:420]
            if from_pdf and not blocked:
                # Старые конверсии до 0.49 могли содержать «ɋɚɧɤɬ-ɉɟɬɟɪɛɭɪɝ».
                try:
                    from docx import Document
                    from docx.oxml.ns import qn
                    from itertools import islice
                    from pmoos.output.docx_writer import garble_ratio
                    nodes = Document(f).element.body.iter(qn("w:t"))
                    if garble_ratio("".join(t.text or "" for t in islice(nodes, 4000))) >= 0.02:
                        note = "Проверьте кодировку рабочей копии. При искажении текста загрузите PDF заново."
                except Exception as e:  # noqa: BLE001
                    note = f"не удалось проверить кодировку: {str(e)[:80]}"
            vols.append({"name": f.name, "kb": f.stat().st_size // 1024, "note": note,
                         "from_pdf": from_pdf, "orig": pdf.name if from_pdf else "", "blocked": blocked})
        result = {"volumes": vols, "source_revision": revision}
        if vols:
            from pmoos.pipeline.block1_answers import load_answers
            try:
                answers = load_answers(project).get("answers") or []
                result["approved"] = sum(a.get("status") in ("accepted", "edited") for a in answers)
                result["total"] = len(answers)
            except Exception:
                result["answers_error"] = "Не удалось прочитать ответы. Проверьте их на вкладке «Ответы»."
        return result


def api_object_type(q, body):
    """Тип объекта (площадной / линейный) — влияет на распознавание разделов
    ПД. Меняется свободно до индексации; для проиндексированной базы новый
    тип применится при «♻ Переиндексировать заново» (замечание 06.09.2026:
    «опять не поменять тип объекта»)."""
    from pmoos.projects import _projects_lock
    from pmoos.ingest.inventory import set_header
    p = body["project"]
    value = str(body.get("value", "")).strip()
    if value not in ("площадной", "линейный"):
        raise ValueError("тип объекта: «площадной» или «линейный»")
    with _projects_lock():
        rev = set_header(p, "object_type", value, body)
        return _apply_object_type(p, value) | {"header_revision": rev}


def _apply_object_type(p, value):
    applied = "к базе"
    try:
        from pmoos.index.indexer import read_state, write_state
        st = read_state(p)
        if st.get("status") in ("running", "starting"):
            applied = "после индексации (сейчас идёт)"
        elif int(st.get("total_chunks") or 0) == 0:
            st["object_type"] = value
            write_state(p, st)
        else:
            applied = ("при «♻ Переиндексировать заново» (база уже собрана с типом "
                       f"«{st.get('object_type') or '?'}»; для переиндексации в загрузках должны лежать исходные "
                       "файлы всех документов объекта)")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "object_type": value, "applied": applied}


def api_corr_preview(q, body):
    """Перепроверка и размещение на одном снимке, без изменения объекта."""
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.volumes import temporary_pk_scheme
    project = body["project"]
    with (_single("corr_write", str(project), "Идёт обработка томов. Повторите проверку после её завершения."),
          _corr_file_lock(project), existing_project_only(), temporary_pk_scheme()):
        _placement_previews.pop(project, None)
        return _corr_preview_do(project)


def _preview_revisions(project, answers):
    context = _answer_context(project, answers)
    revisions = {str(a.get("number")): _answer_card(a, context)[1] for a in answers}
    if len({n.strip() for n in revisions}) != len(answers) or any(not n.strip() or n == "None" for n in revisions):
        raise ValueError("Номера замечаний отсутствуют или повторяются. Проверьте список ответов.")
    return revisions


def _preview_checks(original, checked):
    """Пометки и предложения показываем отдельно от сохранённых полей специалиста."""
    from pmoos.output.answers_table import review_flags
    result = {}
    if [a.get("number") for a in original] != [a.get("number") for a in checked]:
        raise RuntimeError("При перепроверке изменился состав ответов. Проверьте список замечаний.")
    for before, after in zip(original, checked):
        old = review_flags(before, any_status=True)
        flags = review_flags(after, any_status=True)
        suggestions = {}
        for field in ("answer", "user_answer", "edit_was", "edit_shall", "edit_location"):
            if (before.get(field) or "") != (after.get(field) or ""):
                suggestions[field] = after.get(field) or ""
        for token, edit in (after.get("volume_edits") or {}).items():
            saved = (before.get("volume_edits") or {}).get(token) or {}
            for name, label in (("edit_was", "Было"), ("edit_shall", "Стало"), ("edit_location", "Место")):
                if (edit.get(name) or "") != (saved.get(name) or ""):
                    suggestions[f"Том {token} · {label}"] = edit.get(name) or ""
        changes = []
        for field, label in (("volume_edits", "правки по томам"), ("was_verified", "подтверждение цитаты"),
                             ("edit_was_candidates", "подходящие цитаты"), ("flags_stale", "актуальность пометок"),
                             ("table_checks", "сверка таблиц"), ("filled_values", "подставленные значения")):
            if (before.get(field) or None) != (after.get(field) or None):
                changes.append(label)
        if suggestions or flags != old or changes or after.get("checks_failed"):
            result[str(before["number"])] = {
                "flags": flags, "added": [v for v in flags if v not in old],
                "cleared": [v for v in old if v not in flags],
                "suggestions": suggestions, "changes": changes,
                "was_verified": bool(after.get("was_verified")),
                "candidates": after.get("edit_was_candidates") or []}
    return result


def _corr_preview_do(project):
    from copy import deepcopy
    from pmoos.output.docx_writer import preview_corrections
    from pmoos.output.manual_review import _digest
    from pmoos.pipeline.block1_answers import load_answers, _ANSWERS_LOCK
    from pmoos.pipeline.volumes import reverify_answers
    cdir = _corr_dir(project, create=False)
    revision = _corr_revision(cdir)
    srcs = sorted(cdir.glob("*.docx"))
    if not srcs:
        raise FileNotFoundError("сначала загрузите исходные тома (.docx)")
    with _ANSWERS_LOCK:
        basis = _placement_basis(project)
        original = load_answers(project)
        answers = original.get("answers", [])
        revisions = _preview_revisions(project, answers)
    data = deepcopy(original)
    checked = data.get("answers", [])
    try:
        # Всегда передаём список, даже пустой. Вызов без него сохраняет результат.
        rv = reverify_answers(project, checked)
        if rv.get("error") or rv.get("skipped") or (rv.get("note") and not rv.get("volumes")):
            raise RuntimeError(rv.get("error") or "Не удалось полностью проверить ответы по текстам томов.")
        checks = _preview_checks(answers, checked)
    except Exception as e:  # noqa: BLE001
        return {"reverify": {"error": str(e)[:200] or type(e).__name__}, "answer_revisions": revisions,
                "stats": {}, "volumes": [], "total": 0, "preview_checks": {}}
    out = preview_corrections(project, [str(s) for s in srcs], checked_data=data)
    with _ANSWERS_LOCK:
        if _corr_revision(cdir) != revision:
            raise RuntimeError("За время проверки изменились исходные тома. Повторите проверку размещения.")
        if (basis != _placement_basis(project) or load_answers(project) != original
                or _preview_revisions(project, answers) != revisions):
            raise RuntimeError("За время проверки изменились ответы или данные объекта. Повторите проверку размещения.")
        volumes = out.get("volumes") or []
        if any(book.get("error") for book in volumes):
            out.setdefault("warnings", []).append("Не все тома прочитаны. Выбор места отключён до повторной проверки.")
            for book in volumes:
                for change in book.get("changes") or []:
                    if change.get("candidate"):
                        change["candidate_blocked"] = "Не все тома прочитаны."
        else:
            out["preview_id"] = _remember_placements(project, revision, revisions, volumes, basis=basis)
            out["check_tokens"] = {
                str(a["number"]): _digest(b) for a, b in zip(answers, checked)
                if a.get("flags_stale") and not b.get("checks_failed") and not b.get("flags_stale")}
    out.update(answer_revisions=revisions, reverify=rv, preview_checks=checks)
    return out


def api_save_check(q, body):
    """По явной команде сохранить проверку одной карточки. Согласование отдельно."""
    from copy import deepcopy
    from pmoos.output.manual_review import _digest
    from pmoos.paths import existing_project_only
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK, _save
    from pmoos.pipeline.volumes import reverify_answers, temporary_pk_scheme
    project = body["project"]
    stale = "Результат устарел. Повторите проверку размещения и сверьте изменения."
    with (_single("corr_write", str(project), "Идёт обработка томов. Повторите сохранение позже."),
          _corr_file_lock(project), existing_project_only(), temporary_pk_scheme()):
        revision, _, basis, preview_id = _placement_previews.get(project, (None, (), None, None))
        if not preview_id or body.get("preview_id") != preview_id:
            raise ValueError(stale)
        cdir = _corr_dir(project, create=False)
        with _ANSWERS_LOCK:
            _, row = _citation_card(body)
            if (not row.get("flags_stale") or basis != _placement_basis(project)
                    or revision != _corr_revision(cdir)):
                raise ValueError(stale)
            work = deepcopy(row)
        rv = reverify_answers(project, [work])
        if (rv.get("error") or rv.get("skipped") or not rv.get("volumes") or work.get("checks_failed")
                or work.get("flags_stale") or work.get("status") != row.get("status")
                or body.get("check_token") != _digest(work)):
            raise ValueError(stale)
        with _ANSWERS_LOCK:
            data, current = _citation_card(body)
            if current != row or basis != _placement_basis(project) or revision != _corr_revision(cdir):
                raise ValueError(stale)
            current.clear()
            current.update(work)
            _save(project, data)
            _placement_previews.pop(project, None)
    return {"ok": True, "number": str(work["number"]), "status": work.get("status")}


def api_corr_write(q, body):
    """v0.63, D-17в: «Сформировать откорректированный раздел» с двух вкладок браузера запускал два прохода записи в
    одни и те же файлы (защита v0.62 — только кнопка на своей странице). Второй запрос, пока идёт первый, отклоняется."""
    with _single("corr_write", str(body.get("project") or ""),
                 "запись откорректированного раздела уже выполняется (возможно, в другой вкладке браузера) — "
                 "дождитесь её окончания"):
        with _corr_file_lock(body["project"]):
            return _corr_write_do(q, body)


def _corr_write_do(q, body):
    """СФОРМИРОВАТЬ откорректированный раздел: *_КОРР.docx с правками
    («было»→«стало» по месту с жёлтой заливкой; остальное — по якорям)."""
    from pmoos.output.docx_writer import _require_volume_answers, _source_keys, write_corrected_volumes
    p = body["project"]
    _check_corr_revision(_corr_dir(p), body)
    srcs = sorted(_corr_dir(p).glob("*.docx"))
    if not srcs:
        raise FileNotFoundError("сначала загрузите исходные тома (.docx)")
    # как перед предпросмотром — перепроверка флагов по полному тексту томов (ревью кода Т7: запись
    # без предпросмотра брала флаги до ручных правок)
    try:
        from pmoos.output.source_review import require_current_sources
        from pmoos.pipeline.block1_answers import load_answers, reverify_answers_locked
        answers = load_answers(p).get("answers", [])
        approved = [a for a in answers if a.get("status") in ("accepted", "edited")]
        if not approved:
            return {"outputs": [], "names": [], "report": {}, "reverify_error": "",
                    "failed": [f"Согласовано 0 из {len(answers)}. Проверьте и примите ответы перед записью. "
                               "Тома и ответы не изменены. Рабочие таблицы доступны отдельно."]}
        _require_volume_answers(approved, p)
        require_current_sources(p, approved, manual_plan=True)
        source_keys = _source_keys(srcs)
        rv = reverify_answers_locked(p)
        if rv.get("skipped"):
            raise RuntimeError("За время проверки изменились ответы или решения по замечаниям.")
        if rv.get("error"):
            raise RuntimeError(rv["error"])
        if rv.get("note") and not rv.get("volumes"):
            raise RuntimeError("Не удалось прочитать тексты томов. Проверьте, открываются ли файлы, "
                               "и указан ли номер в их названиях, например «Том 6.1.docx».")
    except Exception as e:  # noqa: BLE001
        _log(f"corr_write: перепроверка не выполнена: {e}")
        # Сохранить последний комплект целиком. Старый перечень не выдаём за результат новой попытки.
        return {"outputs": [], "names": [], "report": {}, "reverify_error": str(e)[:200] or type(e).__name__,
                "failed": ["Файлы не изменены. Проверьте размещение и повторите формирование раздела."]}
    outs, failed = write_corrected_volumes(p, [str(s) for s in srcs],
                                          verified_sources=source_keys, verified_answers=rv["verified_answers"])
    from pmoos.output.docx_writer import last_written_report
    written = last_written_report(p)
    if written and written.get("volumes") and not written.get("report_error"):
        from pmoos.output.manual_review import report_view, release_key
        try:
            current = report_view(p)
            if current.get("review_release") == release_key(p, written):
                written = current
            else:
                written = dict(written, review_error="Обновите вкладку и сверьте последний сохранённый перечень.")
        except Exception as exc:  # noqa: BLE001 — файлы уже записаны, состояние журнала показываем отдельно
            _log(f"corr_write: журнал разбора: {exc}")
            written = dict(written, review_error="Не удалось открыть журнал разбора. Обновите вкладку.")
    return {"outputs": [str(o) for o in outs],
            "names": [o.name for o in outs], "failed": failed,
            # v0.62, D-03: перечень этой записи (и с report_error, если файл не записался), а не прежний с диска
            "report": written, "reverify_error": ""}


def api_corr_report(q, body):
    """Последняя финал-проверка (перечень изменений) — вкладка ВЫГРУЗКА показывает её и после
    перезагрузки страницы (интерфейс Т7: отчёт пропадал)."""
    from pmoos.output.manual_review import report_view
    project = q.get("project") or (body or {}).get("project", "")
    if not project:
        raise ValueError("Выберите объект.")
    with _corr_file_lock(project):
        from pmoos.paths import data_root, project_slug
        if not (data_root() / "projects" / project_slug(project)).is_dir():
            return {}
        if "source_revision" in q:
            _check_corr_revision(_corr_dir(project), q)
        return report_view(project)


def api_corr_review(q, body):
    """Запись рабочей отметки и выгрузка отдельного списка по текущему комплекту."""
    from pmoos.output.manual_review import save_review, export_review
    from pmoos.pipeline.block1_answers import _ANSWERS_LOCK
    project = str(body.get("project") or "").strip()
    if not project:
        raise ValueError("Выберите объект.")
    with _single("corr_write", project, "Идёт запись томов. Повторите после её окончания."):
        with _corr_file_lock(project), _ANSWERS_LOCK:
            if body.get("action") == "export":
                return export_review(project, body)
            if body.get("action") != "save":
                raise ValueError("Неизвестное действие с перечнем.")
            return {"review": save_review(project, body)}


def api_corr_issue(q, body):
    """Проверка комплекта, согласование замечаний и отдельные редакции."""
    return _issue_action(body)


def api_corr_attachment(q, body_bytes):
    """Файл выбирается специалистом для одного требования в одной редакции."""
    return _issue_action(dict(q, action="attachment_upload"), body_bytes)


def _issue_action(body, raw=None):
    from pmoos.output.issue_package import process
    project = body.get("project")
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Выберите объект.")
    project = project.strip()
    with (_single("corr_write", project, "Идёт работа с томами. Дождитесь окончания и повторите."),
          _single("export", project, "Документы уже формируются. Дождитесь окончания и повторите."),
          _corr_file_lock(project)):
        return process(project, body, raw=raw)


def _returned_action(body, raw=None):
    from pmoos.output.returned_docx import process
    project = body.get("project")
    if not isinstance(project, str) or not project.strip():
        raise ValueError("Выберите объект.")
    project = project.strip()
    with (_single("corr_write", project, "Идёт работа с томами. Дождитесь её окончания."),
          _corr_file_lock(project)):
        return process(project, body, raw)


def api_corr_return(q, body):
    return _returned_action(body)


def api_corr_compare(q, body_bytes):
    return _returned_action(q, body_bytes)


def api_corr_delete(q, body):
    project = body["project"]
    name = body.get("name")
    with (_single("corr_write", str(project), "Идёт обработка томов. Дождитесь окончания и повторите удаление."),
          _corr_file_lock(project)):
        d = _corr_dir(project)
        _check_corr_revision(d, body)
        # Принимаем только полное имя из видимого списка. Никаких путей и служебных файлов.
        t = next((p for p in d.glob("*.docx") if p.name == name and p.is_file()), None)
        if t is None:
            raise ValueError("Такого тома нет в списке. Обновите список и повторите действие.")
        moved, revision = _commit_volume_change(d, t)
        return {"ok": True, "archived": moved, "source_revision": revision}


def api_uprza_import(q, body_bytes):
    from pmoos.output.uprza_import import import_uprza_results
    from pmoos.paths import project_paths
    name = Path(urllib.parse.unquote(q.get("name", "результаты.csv"))).name
    from uuid import uuid4
    safe = re.sub(_BAD_RX, "_", Path(name).stem)[:80]
    suffix = Path(name).suffix.lower()
    if suffix not in (".xlsx", ".xlsm", ".csv", ".txt"):
        raise ValueError("Для импорта нужен файл XLSX, CSV или TXT.")
    tmp = project_paths(q["project"])["out"] / f"УПРЗА_{safe}_{uuid4().hex[:12]}{suffix}"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    with tmp.open("xb") as dest:
        dest.write(body_bytes)
    try:
        opts = {k: q[k] for k in ("export_revision", "previous_revision") if k in q}
        if opts.get("previous_revision") == "empty":
            opts["previous_revision"] = ""
        r = import_uprza_results(q["project"], tmp, **opts)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    # v0.63: число превышений — полное (раньше страница считала их по списку, обрезанному до 10)
    return {"rows": len(r["rows"]), "exceedances": r["exceedances"][:10], "exceedances_total": len(r["exceedances"])}


def api_uprza(q, body):
    from pmoos.output.uprza_import import IMPORT_FORMAT, load_uprza_results, result_status, results_path
    from pmoos.output.issue_sources import _hash
    # v0.58: и формат файла импорта — справка вкладки УПРЗА (приёмки Т9–Т11: столбцы нигде не были описаны)
    revision = _hash(results_path(q["project"]))
    res = load_uprza_results(q["project"])
    out = dict(res or {"rows": []}, format_help=IMPORT_FORMAT)
    from pmoos.output.uprza_delivery import previous
    out["last_export"] = previous(q["project"])
    out["import_revision"] = revision
    if res and res.get("rows"):
        out["return_status"], out["return_notice"] = result_status(q["project"], res, out["last_export"])
    if revision != _hash(results_path(q["project"])):
        raise ValueError("Результаты изменились. Откройте УПРЗА заново.")
    if res is None:                             # v0.63: файл результатов есть, но не читается — сказать, а не «не импортированы»
        if results_path(q["project"]).exists():
            out["load_error"] = ("файл результатов УПРЗА повреждён и не читается — импортируйте результаты заново "
                                 "(кнопка выше)")
    return out


def api_uprza_page(q, body):
    from pmoos.output.uprza_participation import read_page
    return read_page(body)


def api_open(q, body):
    """Открыть файл/папку в проводнике — локальное приложение, как в ЭКО.DOC."""
    import os
    from pmoos.paths import data_root
    if "expected_cover" in body:
        from pmoos.output.section_cover import check_preview
        check_preview(body["project"], body["target"], body["revision"], Path(body["path"]), body["expected_cover"],
                      volume=body.get("sheet") == "volume")
    if "expected_gen" in body:
        from pmoos.pipeline.section_status import check_open
        check_open(body["project"], body["target"], Path(body["path"]), body["expected_gen"])
    p = Path(body["path"]).resolve()
    if "expected_uprza" in body:
        from pmoos.output.uprza_delivery import check_open
        check_open(body["project"], p, body["expected_uprza"])
    root = data_root().resolve()
    if root not in p.parents and p != root:      # только внутри данных приложения
        raise PermissionError("путь вне каталога данных")
    if "expected_pdf" in body:
        from pmoos.output.docx_writer import _file_key
        original = Path(body["path"])
        if (p.suffix.lower() != ".pdf" or original.is_symlink() or p != original.absolute()
                or not p.is_file() or _file_key(p) != body["expected_pdf"]):
            raise ValueError("Копия PDF изменилась или недоступна. Снова нажмите «Сверить и показать PDF».")
    if body.get("folder") and p.is_file():
        p = p.parent
    os.startfile(p)
    return {"ok": True}


# ───────────── ОБЪЕКТЫ: удалить / экспорт / импорт (v0.48, ТЗ) ─────────────
def api_project_delete(q, body):
    from pmoos.projects import delete_project
    name = str(body.get("name", "")).strip()
    if not name or body.get("confirm") != name:
        raise ValueError("для удаления передайте confirm = точное имя объекта")
    with _corr_file_lock(name):
        result = delete_project(name)
        _JOBS.pop(name, None)
        return result


def api_project_export(q, body):
    from pmoos.projects import export_project
    out = export_project(str(body.get("name", "")).strip())
    return {"path": str(out), "name": out.name}


def api_project_import(q, body_bytes):
    """RAW: zip экспорта объекта → новый объект (без затирания существующих)."""
    import hashlib
    import io
    from pmoos.projects import RemarkChoiceRequired, import_project
    name = Path(urllib.parse.unquote(q.get("name", "объект.zip"))).name
    if not name.lower().endswith(".zip"):
        raise ValueError("нужен zip экспорта объекта")
    choice = q.get("remark_choice")
    if choice and q.get("archive_sha") != hashlib.sha256(body_bytes).hexdigest():
        raise ValueError("Архив изменился. Выберите его заново.")
    with io.BytesIO(body_bytes) as archive:
        try:
            created = import_project(archive, remark_choice=choice)
        except RemarkChoiceRequired as exc:
            return dict(ok=False, choices=exc.choices, archive_sha=hashlib.sha256(body_bytes).hexdigest())
    warn = _import_base_note(created)           # v0.63 (круг 2): базы поиска в zip нет — сказать и не врать «готово»
    return {"ok": True, "project": created} | ({"warning": warn} if warn else {})


# Круг 3 (R2-01): объект загружен из zip без базы, а база объекта появилась позже (перенесена отдельно — так советует
# само предупреждение). Сверка списка документов с базой открывает базу — поэтому в фоне, по одному разу, с паузой
# между попытками (база может быть занята).
_SYNC_JOBS: dict[str, dict] = {}
_SYNC_RETRY_SEC = 30


def _registry_sync_poll(p: str, st: dict) -> None:
    import time
    try:
        from pmoos.index import registry_sync as RS
        from pmoos.projects import collection_registered
        if not RS.pending(st) or st.get("status") == "running" or not collection_registered(p):
            return
        now = time.monotonic()
        with _JOBS_LOCK:
            job = _SYNC_JOBS.get(p) or {}
            if job.get("running") or now - job.get("t", -1e9) < _SYNC_RETRY_SEC:
                return
            _SYNC_JOBS[p] = {"running": True, "t": now}

        def run():
            try:
                rep = RS.apply(p, _cfg())
                if rep.get("done"):
                    _log(f"объект «{p}»: база поиска найдена — {rep['message']}")
            except Exception as e:  # noqa: BLE001 — база занята или реестр не читается: повтор позже
                _log_api_error("registry_sync", {"project": p}, None, e)
            finally:
                with _JOBS_LOCK:
                    _SYNC_JOBS[p] = {"running": False, "t": time.monotonic()}
        threading.Thread(target=run, daemon=True).start()
    except Exception:  # noqa: BLE001 — сверка вторична, опрос состояния не должен падать
        pass


def _import_base_note(name: str) -> str:
    """Круг 2 (R-D63-01, соседнее место). В zip объекта базы поиска нет (она переносится отдельно — «база в облако /
    из облака»). Если реестр индексации из zip говорит «документы в базе», а коллекции объекта в базе этого компьютера
    нет — состояние приводится к правде (иначе вкладка БАЗА показывала бы «готово N/N», а повторно загруженные файлы
    индексация пропускала бы как «уже в базе») и возвращается текст для пользователя.
    С v0.63 это достижимо и на одном компьютере: удаление объекта стирает его данные поиска по-настоящему, поэтому
    «выгрузил — удалил — загрузил обратно» поиск больше не возвращает (раньше возвращало из-за ошибки D-14)."""
    try:
        from pmoos.index import indexer as I, registry_sync as RS, reindex_guard as RG
        from pmoos.projects import collection_registered
        st = RG.read_state_strict(name)
        docs = RG.indexed_docs(st)
        if not docs:
            return ""
        n = len(docs)
        # круг 3 (R2-01): список документов из zip сохраняется и возвращается, когда база объекта есть, — но не на
        # слово, а после сверки с тем, что действительно лежит в базе (registry_sync)
        st["zip_registry"] = RS.snapshot(st)
        if collection_registered(name):         # база объекта уже здесь (перенесена раньше) — сверить сразу
            I.write_state(name, st)
            try:
                rep = RS.apply(name, _cfg())
            except Exception as e:  # noqa: BLE001 — база занята: сверка выполнится позже (опрос вкладки БАЗА)
                _log(f"загрузка объекта «{name}» из zip: список документов пока не сверен с базой поиска: {e}")
                return ("Объект загружен. Список его документов взят из zip и пока не сверен с базой поиска этого "
                        "компьютера (база сейчас занята) — сверка выполнится сама, когда база освободится.")
            if rep.get("done"):
                _log(f"загрузка объекта «{name}» из zip: {rep['message']}")
                return "" if rep.get("clean") and not rep.get("text_only") else rep["message"]
            return ""
        msg = (f"Объект загружен, но базы поиска в zip нет: {n} "
               f"{RG._plural(n, 'документ', 'документа', 'документов')} придётся загрузить и проиндексировать заново "
               f"(вкладки ЗАГРУЗКА и БАЗА) либо забрать базу целиком — «база_из_облака.bat»: когда база объекта "
               f"появится, список документов восстановится сам и будет сверен с ней. До этого поиск ответов и "
               f"генерация по объекту документов не найдут.")
        st["imported_without_base"] = sorted(docs)[:500]        # какие документы были в базе на прежнем месте
        st.update({"files": {}, "done_files": 0, "total_files": 0, "total_chunks": 0, "done_chunks": 0,
                   "status": "idle", "pid": 0, "current_file": "", "message": "⚠ " + msg})
        I.write_state(name, st)
        _log(f"загрузка объекта «{name}» из zip: базы поиска нет, документов в прежнем реестре {n} — состояние "
             f"индексации сброшено")
        return msg
    except Exception as e:  # noqa: BLE001 — проверка вторична: объект уже загружен
        _log(f"загрузка объекта «{name}» из zip: состояние базы не проверено: {e}")
        return ""


# ───────────── ВЕРСИИ ДОКУМЕНТОВ (ТЗ: видно и выбрано, что использовать) ─────────────
def api_versions(q, body):
    from pmoos.versioning.versions import analyze_versions, inactive_files
    from pmoos.paths import data_root, slugify
    p = q["project"]
    pdir = data_root() / "projects" / slugify(p)
    if not (pdir / "inventory.json").exists() and not (pdir / "index_state.json").exists():
        # объекта нет / ещё ничего не загружено — не создаём versions.json
        # (иначе удалённый объект «воскресает» папкой-призраком)
        return {"groups": [], "warnings": [], "inactive": []}
    data = analyze_versions(p, object_type=_ot(p), preview=True)
    groups = []
    for gkey, g in (data.get("groups") or {}).items():
        groups.append({"key": gkey, "section": g.get("section"), "base": g.get("base"),
                       "versions": g.get("versions") or [], "multi": len(g.get("versions") or []) > 1})
    groups.sort(key=lambda g: (not g["multi"], g["section"] or "", g["base"] or ""))
    result = {"groups": groups, "warnings": data.get("content_warnings") or [],
              "inactive": sorted(inactive_files(p))}
    if data.get("recovery"):
        from pmoos.versioning.recovery import _digest
        result.update(revision=_digest(data), recovered=data["recovery"].get("at"))
        result["inactive"] = sorted(v["file"] for g in groups for v in g["versions"] if not v.get("is_current"))
    return result


def api_version_recovery(q, body):
    """Проверка по запросу. Простой просмотр вкладки не восстанавливает реестр."""
    from pmoos.versioning.recovery import recover
    if not isinstance(body, dict) or not isinstance(body.get("project"), str):
        raise ValueError("Выберите объект.")
    project = body["project"]

    def busy():
        # Импорт модуля ответов тоже обращается к каталогу профиля.
        from pmoos.index.indexer import is_running
        from pmoos.pipeline.block1_answers import answers_running
        return is_running(project) or answers_running(project) or (_JOBS.get(project) or {}).get("running")

    with _single("version_recovery", project, "Идёт проверка реестра этого объекта. Дождитесь окончания."):
        if body.get("action") == "apply":
            with _corr_file_lock(project):
                return recover(body, busy)
        return recover(body, busy)


def api_version_set(q, body):
    from pmoos.versioning import recovery, versions
    project = body["project"]
    with _corr_file_lock(project), versions._versions_lock:
        root = recovery.docs._root(project)
        data = recovery._read_registry(root, project)
        if (data or {}).get("recovery") or body.get("revision"):
            if not data or body.get("revision") != recovery._digest(data):
                raise ValueError(recovery.STALE)
            from pmoos.index.indexer import is_running
            from pmoos.pipeline.block1_answers import answers_running
            if is_running(project) or answers_running(project) or (_JOBS.get(project) or {}).get("running"):
                raise ValueError(recovery.BUSY)
        versions.set_current_version(project, body["group"], body["file"])
    return {"ok": True}


# ───────────── СЕРВИС: модели ИИ (как в ЭКО.DOC) ─────────────
def api_ai_options(q, body):
    from pmoos.core.health import read_health, rank_working, rank_models, TIERS, model_label
    from pmoos.core.local_ai import auto_pick, provider_allowed
    cfg = _cfg()
    h = read_health()
    cur = cfg.default_provider()
    model = cfg.model_for(cur)
    blocked = not model or not provider_allowed(cfg, cur, model)
    h = {p: r for p, r in h.items() if provider_allowed(cfg, p, r.get("best_model", ""))}
    provs = []
    for p in TIERS:
        if not provider_allowed(cfg, p):
            continue
        r = h.get(p) or {}
        models = [m for m in r.get("models") or [] if provider_allowed(cfg, p, m)]
        current = cfg.model_for(p) if provider_allowed(cfg, p, cfg.model_for(p)) else ""
        provs.append({
            "name": p, "tier": model_label(p, r.get("best_model") or current),
            "has_key": bool(cfg.has_key(p)) or p in ("ollama", "ollama_cloud", "ovh"),
            "ok": bool(r.get("ok")), "error": r.get("error", ""),
            "ms": r.get("ms"), "best_model": r.get("best_model", ""),
            "models": rank_models(p, models, top=12) if models else [],
            "current_model": current,
        })
    ranked = [p for p, _ in rank_working(h)]
    with _JOBS_LOCK:
        job = dict(_JOBS.get("__probe__") or {})
    return {"mode": _ai_mode(cfg), "selection_revision": _selection_revision(cfg),
            "ready": _readiness(cfg), "providers": provs, "current": "" if blocked else cur,
            "current_model": "" if blocked else model, "blocked": blocked,
            "current_tier": "" if blocked else model_label(cur, model),
            "ranked": ranked, "single_model": bool(cfg.get("ai.single_model", True)),
            "auto_pick": auto_pick(cfg), "startup": dict(_STARTUP),
            "probe": job,
            # время проверки хранится у каждого провайдера — берём самое свежее
            "checked_at": max((str(v.get("checked_at") or "") for v in h.values()
                               if isinstance(v, dict)), default="").replace("T", " ")}


def api_ai_probe(q, body):
    """Проверить только модели режима, который пользователь видел в момент запуска."""
    cfg = _cfg()
    _expect_mode(cfg, body or {})
    with _JOBS_LOCK:
        if (_JOBS.get("__probe__") or {}).get("running"):
            return {"ok": False, "error": "проверка уже идёт"}
        _JOBS["__probe__"] = {"running": True, "error": ""}

    def run():
        err = ""
        try:
            from pmoos.core.health import probe_all
            if (body or {}).get("apply_profile") is True:
                startup_pick(cfg)
            else:
                probe_all(cfg)
        except Exception as e:  # noqa: BLE001
            err = str(e)[:200]
        with _JOBS_LOCK:
            _JOBS["__probe__"] = {"running": False, "error": err}
    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


def api_ai_select(q, body):
    """Выбор ИИ: mode=auto — лучший рабочий (по ранжированию ТЗ: большие
    бесплатные → локальные → DeepSeek); mode=manual — провайдер и модель вручную."""
    from pmoos.core.health import auto_select, read_health
    cfg = _cfg()
    from pmoos.core.local_ai import provider_allowed, local_only, auto_pick
    mode = body.get("mode", "auto")
    _expect_mode(cfg, body)
    if mode not in ("auto", "auto_pick", "privacy", "manual"):
        raise ValueError("Неизвестный способ выбора модели.")
    for key in ("auto_pick", "single_model"):
        if key in body and not isinstance(body[key], bool):
            raise ValueError("Проверьте переключатели выбора модели.")
    if mode == "privacy":
        policy = body.get("policy")
        if _ai_mode(cfg)["locked"] or policy not in ("local", "free", "all"):
            raise ValueError("Режим обработки изменить нельзя. Проверьте конфигурацию запуска.")
        if policy != "local" and body.get("confirm_cloud") is not True:
            raise ValueError("Подтвердите передачу фрагментов облачной модели.")
        if policy == "all" and body.get("confirm_paid") is not True:
            raise ValueError("Подтвердите возможность платных запросов.")
        if _STARTUP.get("running"):
            raise ValueError("Идёт проверка моделей. Дождитесь её завершения.")
        with _JOBS_LOCK:
            if any(j.get("running") for j in _JOBS.values()):
                raise ValueError("Дождитесь окончания обработки перед сменой режима.")
        was_local = local_only(cfg)
        cfg.set("ai.local_only", policy == "local")
        cfg.set("ai.allow_paid", policy == "all")
        if was_local or policy == "local":
            cfg.set("ai.single_model", True)
            cfg.set("ai.auto_pick", policy != "local")
        if policy == "local":
            cfg.set("ai.default_provider", "ollama")
            from pmoos.core.local_ai import probe
            info = probe(cfg)
            if info.get("best_model") and cfg.model_for("ollama", "answer") not in info.get("models", []):
                for role in ("answer", "review", "extract", "expand"):
                    cfg.set("ai.providers.ollama." + role, info["best_model"])
        elif auto_pick(cfg) and not provider_allowed(cfg, cfg.default_provider(), cfg.model_for(cfg.default_provider())):
            cfg.set("ai.default_provider", "ovh")
            from pmoos.core.freellm import OVH_MODELS
            for role in ("answer", "review", "extract", "expand"):
                if not provider_allowed(cfg, "ovh", cfg.model_for("ovh", role)):
                    cfg.set("ai.providers.ovh." + role, OVH_MODELS[0])
        cfg.save()
        _STARTUP.update(running=False, done_at="", chosen="", note="")
        if "expected_selection" in body:
            return {"mode": _ai_mode(cfg), "selection_revision": _selection_revision(cfg)}
        return _ai_mode(cfg)
    if local_only(cfg):
        # У старых профилей режим выводился из auto_pick. Установка галочки не
        # должна расширять доступ до облака без переключения режима.
        cfg.set("ai.local_only", True)
    if mode == "auto_pick":
        # галочка «проверять при каждом запуске и применять лучшую» (как в ЭКО.DOC);
        # снятая галочка закрепляет текущий выбор
        cfg.set("ai.auto_pick", bool(body.get("auto_pick", True)))
        cfg.save()
        return {"auto_pick": auto_pick(cfg), "selection_revision": _selection_revision(cfg)}
    if mode == "auto":
        p, m = auto_select(cfg, read_health() or None, force=True)
        if not p:
            raise RuntimeError("нет ни одного рабочего провайдера — нажмите «Проверить все»")
        return {"provider": p, "model": m}
    provider = str(body.get("provider", "")).strip()
    model = str(body.get("model", "")).strip()
    if not provider:
        raise ValueError("не указан провайдер")
    model = model or cfg.model_for(provider)
    if not model or not provider_allowed(cfg, provider, model):
        raise ValueError("Модель недоступна в этом режиме. Выберите разрешённую модель из списка.")
    cfg.set("ai.default_provider", provider)
    if model:
        # «одна модель во всех местах»: ВСЕ роли, включая extract/expand —
        # иначе там оставался снятый провайдером слаг (qwen3-32b:free → 404
        # на каждом расширении запроса, 07.09.2026)
        for role in ("answer", "review", "extract", "expand"):
            cfg.set(f"ai.providers.{provider}.{role}", model)
    if "single_model" in body:
        cfg.set("ai.single_model", bool(body["single_model"]))
    if "auto_pick" in body:
        cfg.set("ai.auto_pick", bool(body["auto_pick"]))
    cfg.save()
    result = {"provider": provider, "model": model or cfg.model_for(provider, "answer")}
    if "expected_selection" in body:
        result["selection_revision"] = _selection_revision(cfg)
    return result


# ───────────── ГЕНЕРАЦИЯ РАЗДЕЛА ИИ (фоном) ─────────────
def api_gen_cover(q, body):
    from pmoos.output import section_cover
    from pmoos.paths import existing_project_only
    from pmoos.projects import require_no_leftover
    from pmoos.ingest.inventory import prepare_registered
    p, action, target = body["project"], body.get("action"), body.get("target")
    if body.get("sheet", "cover") not in ("cover", "volume"):
        raise ValueError("Выберите лист оформления ООС.")
    volume = body.get("sheet") == "volume"
    if target != "OOS":
        raise ValueError("Оформление доступно для ООС.")
    if action == "load":
        prepare_registered(p)
    with existing_project_only():
        require_no_leftover(p)
        if action == "load":
            return section_cover.load(p, volume=volume)
        if action == "save":
            return section_cover.save(p, body.get("revision"), body.get("form"), volume=volume)
        if action == "preview":
            return section_cover.preview(p, target, body.get("revision"), volume=volume)
        raise ValueError("Неизвестная операция с оформлением.")


def api_gen(q, body):
    from pmoos.pipeline import section_gen as G
    p, action = body["project"], body.get("action", "start")
    if action == "start":
        from pmoos.projects import require_no_leftover
        require_no_leftover(p)                  # v0.63, D-14: не писать раздел по документам удалённого объекта
        target = str(body.get("target") or _cfg().get("target_section", "OOS") or "OOS")
        options = {}
        if "cover_revision" in body:
            from pmoos.output.section_cover import confirmed
            confirmed(p, target, body["cover_revision"])
            options["cover_revision"] = body["cover_revision"]
        if "volume_revision" in body:
            from pmoos.output.section_cover import confirmed
            confirmed(p, target, body["volume_revision"], volume=True)
            options["volume_revision"] = body["volume_revision"]
        pid = G.start_background(p, target, object_type=_ot(p), paginate=body.get("word_pages") is True, **options)
        return {"pid": pid, "target": target}
    if action == "stop":
        G.stop_generation(p)
    return {"ok": True}


def api_gen_state(q, body):
    from pmoos.pipeline.section_gen import read_state, write_state
    from pmoos.pipeline.section_status import public_state
    p = q["project"]
    from pmoos.pipeline.section_gen import log_path as _lp
    st = _stale_fix(read_state(p), lambda s: write_state(p, s), "Генерация раздела", log=_lp(p))
    return public_state(p, st)


def api_health(q, body):
    from pmoos.core.health import read_health, allowed_working, model_label
    h = read_health()
    return {"providers": [
        {"name": p, "tier": model_label(p, r.get("best_model")),
         "model": (r or {}).get("best_model", ""), "ms": (r or {}).get("ms")}
        for p, r in allowed_working(_cfg(), h)]}


_BAD_RX = re.compile(r'[<>:"|?*]')

# роутинг: имя → (обработчик, «сырое тело»)
ROUTES_JSON = {
    "meta": api_meta, "project_new": api_project_new, "info": api_info,
    "window_ready": api_window_ready,
    "org": api_org, "target": api_target, "ai_task": api_ai_task,
    "fetch_url": api_fetch_url, "copy_folder": api_copy_folder,
    "index": api_index, "index_state": api_index_state, "index_inspect": api_index_inspect,
    "registry": api_registry, "collect": api_collect,
    "reg_set": api_reg_set, "reg_choose": api_reg_choose,
    "answers_ctl": api_answers_ctl, "answers_state": api_answers_state,
    "answers": api_answers, "answer_input": api_answer_input, "decide": api_decide, "export": api_export,
    "uprza": api_uprza, "open": api_open, "health": api_health,
    "uprza_page": api_uprza_page,
    "corr_list": api_corr_list, "corr_preview": api_corr_preview, "save_check": api_save_check,
    "corr_write": api_corr_write, "corr_delete": api_corr_delete,
    "corr_review": api_corr_review,
    "corr_return": api_corr_return,
    "corr_issue": api_corr_issue,
    "project_delete": api_project_delete, "project_export": api_project_export,
    "versions": api_versions, "version_set": api_version_set,
    "version_recovery": api_version_recovery,
    "ai_options": api_ai_options, "ai_probe": api_ai_probe, "ai_select": api_ai_select,
    "gen": api_gen, "gen_state": api_gen_state, "gen_cover": api_gen_cover, "object_type": api_object_type,
}
ROUTES_RAW = {"upload": api_upload, "remarks_upload": api_remarks_upload,
              "remarks_review": api_remarks_review,
              "corr_compare": api_corr_compare,
              "corr_attachment": api_corr_attachment,
              "uprza_import": api_uprza_import, "corr_upload": api_corr_upload,
              "project_import": api_project_import}
def _show_correction_place(sheet, rows, selected, place):
    """В памяти скрыть остальные пометки программы на листе. Исходные пометки остаются."""
    import fitz
    expected = {}
    for i, row in enumerate(rows):
        pages = row.get("pages") or [row.get("page")]
        marks = row.get("preview_marks") or []
        if sheet.number + 1 not in pages:
            continue
        if len(pages) != len(marks):
            raise ValueError("Не удалось проверить места правки. Откройте полный PDF.")
        for j, p in enumerate(pages):
            if p != sheet.number + 1:
                continue
            for name in marks[j]:
                key = (f"STR.RAG №{row['number']}", name)
                if not name or key in expected:
                    raise ValueError("Неоднозначная пометка. Откройте полный PDF.")
                expected[key] = (i, j)
    if (selected, place) not in expected.values():
        raise ValueError("В перечне нет пометки для этого места.")
    for ann in sheet.annots():
        info = ann.info
        key = (info.get("title"), info.get("id"))
        match = expected.pop(key, None)
        if match is not None and match != (selected, place):
            ann.set_flags(ann.flags | fitz.PDF_ANNOT_IS_NO_VIEW)
    if expected:
        raise ValueError("Пометки не совпали с перечнем. Откройте полный PDF.")


def api_correction_page(q, body):
    """Показать конкретную выноску последней сборки. Клиент передаёт индексы, без путей к файлам."""
    from pmoos.output.docx_writer import last_report
    from pmoos.paths import project_paths
    project = q.get("project", "").strip()
    if not project:
        raise ValueError("Выберите объект.")
    report = last_report(project) or {}
    if "release" in q:
        from pmoos.output.manual_review import release_key
        if q["release"] != release_key(project, report):
            raise ValueError("Комплект уже изменился. Обновите вкладку выгрузки.")
    vi, ri = int(q.get("v", -1)), int(q.get("r", -1))
    volumes = report.get("volumes") or []
    if not 0 <= vi < len(volumes):
        raise ValueError("Не найден том. Обновите отчёт.")
    if not report.get("at") or report["at"] != q.get("at"):
        raise ValueError("Комплект уже изменился. Обновите вкладку выгрузки.")
    pdf = volumes[vi].get("pdf") or {}
    rows = pdf.get("rows") or []
    if not 0 <= ri < len(rows) or str(rows[ri].get("number")) != q.get("number"):
        raise ValueError("Для этой правки нет выноски.")
    page = int(rows[ri].get("page") or 0)
    if "place" in q:
        pages = rows[ri].get("pages") or [page]
        place = str(q["place"])
        if (not place.isdecimal() or len(place) > 6 or not isinstance(pages, list)
                or not 0 <= int(place) < len(pages) or pages[0] != page
                or any(type(p) is not int or p < 1 for p in pages)):
            raise ValueError("Для этой правки не найдено выбранное место. Обновите отчёт.")
        page = pages[int(place)]
    root = project_paths(project)["out"].resolve()
    file = (root / Path(pdf.get("output") or "").name).resolve()
    if file.parent != root or file.suffix.lower() != ".pdf":
        raise ValueError("Для тома нет PDF.")
    expected = (report.get("output_keys") or {}).get(file.name)
    if "output_keys" in report and not expected:
        raise ValueError("Лист не подтверждён перечнем комплекта.")
    import hashlib
    data = file.read_bytes()
    if expected and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("PDF изменился после выпуска. Обновите комплект.")
    import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        if not 1 <= page <= len(doc):
            raise ValueError("Лист не найден. Проверьте актуальность PDF.")
        sheet = doc[page - 1]
        if "preview_marks" in rows[ri]:
            _show_correction_place(sheet, rows, ri, int(q.get("place", 0)))
        scale = min(2.4, 1950 / max(1, sheet.rect.width, sheet.rect.height))
        pic = sheet.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, annots=True)
        return "image/png", pic.tobytes("png")


ROUTES_BIN = {"scan": api_scan, "page_scan": api_page_scan, "correction_page": api_correction_page}
ROUTES_JSON["answer_edit"] = api_answer_edit
ROUTES_JSON["answer_archive"] = api_answer_archive
ROUTES_JSON["answer_requests"] = api_answer_requests
ROUTES_JSON["destination"] = api_destination
ROUTES_JSON["source_review"] = api_source_review
ROUTES_RAW["source_page"] = api_source_page
ROUTES_JSON["corr_report"] = api_corr_report
ROUTES_JSON["corr_accept"] = api_corr_accept
ROUTES_JSON["return_place"] = api_return_place
ROUTES_JSON["corr_force"] = api_corr_force           # v0.59, п.1: «Проверено — внести»
ROUTES_JSON["corr_requisite"] = api_corr_requisite   # v0.63, круг 3: «реквизит верен» у записи «стало»
ROUTES_JSON["missing_docs"] = api_missing_docs
ROUTES_JSON["reask"] = api_reask


class _ClientDisconnected(Exception):
    """Соединение прервано до передачи тела целиком."""


class _RequestIncomplete(ValueError):
    """Даже если начало содержит правильный JSON, без хвоста запрос не выполняем."""


def _client_gone(exc: OSError) -> bool:
    import errno
    return (isinstance(exc, (BrokenPipeError, ConnectionAbortedError, ConnectionResetError, TimeoutError))
            or exc.errno in (errno.EPIPE, errno.ECONNABORTED, errno.ECONNRESET)
            or getattr(exc, "winerror", None) in (10053, 10054))


from pmoos.core.transfer_session import Busy as _TransferBusy, TransferSession
_TRANSFER = TransferSession()


def _transfer_background():
    with _JOBS_LOCK:
        return bool(_STARTUP.get("running") or any(
            job.get("running") for group in (_JOBS,_SYNC_JOBS) for job in group.values()))


class Handler(BaseHTTPRequestHandler):
    server_version = "STRRAG"

    def _length(self):
        value = self.headers.get("Content-Length", "0").strip()
        if (not re.fullmatch(r"[0-9]{1,10}", value) or self.headers.get("Transfer-Encoding")
                or (hasattr(self.headers, "get_all") and len(self.headers.get_all("Content-Length", [])) > 1)):
            raise _RequestIncomplete("Не удалось определить размер данных. Повторите отправку.")
        return int(value)

    def _receive(self, n: int, name: str) -> bytes:
        try:
            raw = self.rfile.read(n) if n else b""
        except OSError as exc:
            if not _client_gone(exc):
                raise
            raise _ClientDisconnected from exc
        if raw is None or len(raw) != n:
            detail = {"source_page": "Чтение PDF прервано.", "corr_attachment": "Загрузка приложения прервана.",
                      "corr_compare": "Загрузка DOCX прервана."}
            message = detail.get(name, "Передача данных прервана.")
            raise _RequestIncomplete(message + (" Выберите сохранённый файл ещё раз." if name in ROUTES_RAW
                                               else " Изменения не записаны. Повторите сохранение."))
        return raw

    def log_message(self, fmt, *args):   # тихий лог в консоль сервера
        sys.stderr.write("[gui] " + fmt % args + "\n")

    def _send(self, code: int, ctype: str, data: bytes):
        # Карточка уже могла сохраниться. При перезагрузке страницы нет получателя
        # для повторного ответа. Не скрываем ошибки чтения файлов или самого обработчика.
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        except OSError as exc:
            if not _client_gone(exc):
                raise
            self.close_connection = True
            self.log_message("Окно закрыло соединение при получении ответа HTTP %s", code)

    def _json(self, obj, code=200):
        self._send(code, "application/json; charset=utf-8",
                   json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _route(self, method: str):
        path=urllib.parse.urlparse(self.path).path.strip("/")
        instance=self.headers.get("X-STRRAG-Session")
        browser_request = self.headers.get("Origin") or self.headers.get("Sec-Fetch-Mode")=="cors"
        if (path.startswith("api/") and path!="api/transfer" and
                (instance or browser_request) and instance!=_TRANSFER.instance):
            return self._json({"error":"Это окно предыдущего запуска. Сохраните текст отдельно и откройте новое окно СтройРАГ."},409)
        # Вход в обслуживание только из окна текущего локального процесса.
        if path=="api/transfer":
            if method!="POST":
                return self._json({"error":"Откройте перенос из формы СтройРАГ."},405)
            if (instance!=_TRANSFER.instance or _review_project() or
                    self.headers.get("Origin")!="http://"+self.headers.get("Host","")):
                return self._json({"error":"Перенос доступен только в текущем рабочем окне."},403)
            return self._serve(method)
        if path in ("","index.html"):
            return self._serve(method)
        try:
            with _TRANSFER.request():
                if not _review_project():
                    return self._serve(method)
                from pmoos.paths import existing_project_only
                with existing_project_only():
                    return self._serve(method)
        except _TransferBusy as exc:
            return self._json({"error":str(exc),"transfer_status":True},409)

    def _transfer_call(self,body):
        if isinstance(body,dict) and body.get("action")=="finish":
            status=_TRANSFER.handle({"action":"status"},_transfer_background)
            if not status["sealed"] or status["busy"]:
                return self._json({"error":"Сначала дождитесь окончания переноса."},409)
            self._json({"closed":True})
            self.server.shutdown()
            return
        try:
            result=_TRANSFER.handle(body,_transfer_background)
        except _TransferBusy as exc:
            return self._json({"error":str(exc)},409)
        except ValueError as exc:
            return self._json({"error":str(exc)},400)
        except (OSError, RuntimeError):
            return self._json({"error":"Не удалось проверить базу. Убедитесь, что путь доступен и документы закрыты."},409)
        return self._json(result)

    def _serve(self, method: str):
        # ЗАЩИТА ОТ DNS-REBINDING (ревью): чужой сайт, чей домен резолвится в
        # 127.0.0.1, для браузера same-origin — без проверки Host он мог бы
        # читать данные и запускать reindex. Принимаем только локальные Host.
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        if host not in ("127.0.0.1", "localhost", "[::1]", ""):
            return self._json({"error": "недопустимый Host"}, 403)
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        name = u.path.strip("/")
        if name in ("", "index.html"):
            return self._send(200, "text/html; charset=utf-8", _HTML.read_bytes().replace(
                b"__STRRAG_SESSION__",_TRANSFER.instance.encode("ascii")))
        if not name.startswith("api/"):
            return self._send(404, "text/plain", b"not found")
        name = name[4:]
        if method == "POST":
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + self.headers.get("Host", ""):
                return self._json({"error": "Откройте программу в её собственном окне."}, 403)
        if name == "window_ready" and (method != "POST"
                or self.headers.get("X-STRRAG-Session") != _TRANSFER.instance):
            return self._json({"error": "Подтвердите запуск из текущего окна."}, 403)
        if name == "ai_select" and method != "POST":
            return self._json({"error": "Настройки меняются только из формы."}, 405)
        if name == "uprza_page" and method != "POST":
            return self._json({"error": "Откройте источник из выгрузки УПРЗА."}, 405)
        if name in ("source_page", "source_review") and method != "POST":
            return self._json({"error": "Откройте источник из карточки ответа."}, 405)
        if name in ("corr_compare", "corr_return", "corr_issue", "corr_attachment") and method != "POST":
            return self._json({"error": "Действие доступно через форму сверки Word."}, 405)
        body = None
        try:
            # эндпоинты с проектом в query: пустой проект → понятная ошибка,
            # а не молчаливый «фантомный» проект (найдено ревью)
            if name in ("info", "index_state", "registry", "answers",
                        "answers_state", "uprza", "scan", "upload",
                        "remarks_upload", "remarks_review", "uprza_import", "corr_upload",
                        "corr_list", "versions", "gen_state", "page_scan",
                        "missing_docs"):
                if not q.get("project", "").strip():
                    raise ValueError("не выбран объект/проект — создайте его "
                                     "кнопкой «+ Новый»")
            if _review_project():
                _review_folder()
            _review_request(name, q)
            if name in ROUTES_BIN:
                try:
                    ctype, data = ROUTES_BIN[name](q, None)
                except ValueError as exc:
                    if name != "correction_page":
                        raise
                    return self._json({"error": _err_text(exc)}, 400)
                return self._send(200, ctype, data)
            if name in ROUTES_RAW:
                n = self._length()
                if name == "corr_compare":
                    from pmoos.output.returned_docx import check_size
                    check_size(n)
                if name == "source_page":
                    from pmoos.output.source_page import check_size
                    q = _source_query(u.query)
                    check_size(n)
                if name == "corr_attachment":
                    from pmoos.output.issue_attachments import check_size
                    check_size(n)
                if n > 3_000_000_000:
                    raise ValueError("файл слишком большой")
                raw = self._receive(n, name)
                res = ROUTES_RAW[name](q, raw)
                _log_api_ok(name, q, None, res)
                return self._json(res)
            if name=="transfer":
                length=self._length()
                if not 0<length<=16384:
                    return self._json({"error":"Проверьте параметры переноса."},400)
                try:
                    body=json.loads(self._receive(length,name))
                except (ValueError,RecursionError):
                    return self._json({"error":"Не удалось прочитать параметры переноса."},400)
                return self._transfer_call(body)
            if name in ROUTES_JSON:
                body = {}
                if method == "POST":
                    n = self._length()
                    raw = self._receive(n, name) or b"{}"
                    try:
                        body = json.loads(raw)
                    except UnicodeDecodeError:
                        # curl в русской консоли шлёт cp1251/cp866 — не падаем
                        for enc in ("cp1251", "cp866"):
                            try:
                                body = json.loads(raw.decode(enc))
                                break
                            except (UnicodeDecodeError, json.JSONDecodeError):
                                continue
                        else:
                            raise
                _review_request(name, body)
                res = ROUTES_JSON[name](q, body)
                _log_api_ok(name, q, body, res)
                return self._json(res)
            return self._json({"error": f"нет эндпоинта {name}"}, 404)
        except _ClientDisconnected:
            self.close_connection = True
            self.log_message("Окно закрыло соединение до конца запроса. Действие отменено.")
            return
        except _RequestIncomplete as err:
            self.close_connection = True
            return self._json({"error": str(err)}, 400)
        except Exception as e:  # noqa: BLE001 — ошибка уходит в интерфейс
            changed = isinstance(e, (_SelectionChanged, _CardChanged))
            if name == "ai_select":
                # Ошибка уже известна. Открытие журнала на занятом диске может
                # задержать ответ. Записываем в том же потоке даже при разрыве связи.
                try:
                    return self._json({"error": _err_text(e)}, 409 if changed else 500)
                finally:
                    _log_api_error(name, q, body, e)
            _log_api_error(name, q, body, e)        # v0.63, D-08: и в журнал программы (раньше — только на страницу)
            if changed:
                return self._json({"error": _err_text(e)}, 409)
            if name in {"corr_return", "corr_compare"} and isinstance(e, ValueError):
                from pmoos.output.word_preview import UnreadableText
                if isinstance(e, UnreadableText):
                    return self._json({"error": _err_text(e)}, 422)
            if name in {"reg_choose", "reg_set", "scan", "window_ready"} and isinstance(e, ValueError):
                return self._json({"error": _err_text(e)}, 409)
            if name == "remarks_review":
                from pmoos.pipeline.remark_review import ReviewChanged
                if isinstance(e, ReviewChanged):
                    return self._json({"error": _err_text(e)}, 409)
            return self._json({"error": _err_text(e)}, 500)

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")


def _initialize_profile():
    """Только новый профиль. Старые настройки пользователя не перезаписываем."""
    from pmoos.config import config_path
    from pmoos.core.local_ai import local_only
    if config_path().exists():
        return
    cfg = _cfg()
    if cfg.unread:
        return
    private = local_only(cfg)
    cfg.set("ai.default_provider", "ollama" if private else "ovh")
    cfg.set("ai.allow_paid", False)
    cfg.set("ai.local_only", private)
    cfg.set("ai.single_model", True)
    cfg.set("ai.auto_pick", True)
    cfg.set("storage.keep_sources", True)
    cfg.save()


def startup_background():
    """Как при старте Streamlit-версии: закрыть застрявшие сеансы, подтянуть
    ключи из облака, в фоне проверить провайдеров."""
    try:
        from pmoos.core.session_guard import close_stale_sessions
        close_stale_sessions()
    except Exception:  # noqa: BLE001
        pass
    if _review_project():
        return
    try:
        from pmoos.core.keysync import sync_keys_from_transfer
        from pmoos.core.local_ai import local_only
        cfg = _cfg()
        from pmoos.core.transfer_session import use_default_key_source
        if not local_only(cfg) and cfg.get("ai.sync_keys", True) and use_default_key_source():
            sync_keys_from_transfer()
    except Exception:  # noqa: BLE001
        pass
    try:
        startup_pick(_cfg())
    except Exception:  # noqa: BLE001
        pass


# СОСТОЯНИЕ ПРОВЕРКИ ПРИ ЗАПУСКЕ (для шапки и вкладки СЕРВИС)
_STARTUP: dict = {"running": False, "done_at": "", "chosen": "", "note": "", "auto": True}


def startup_pick(cfg, *, probe=None, select=None) -> dict:
    """КАК В ЭКО.DOC (09.09.2026): при КАЖДОМ запуске — свежая проверка всех
    моделей и применение лучшей (ранжирование ТЗ: большие бесплатные →
    локальные → DeepSeek). Галочка «выбирать при запуске» снята
    (ai.auto_pick=false) — закреплённый вручную выбор не трогаем, только
    проверяем и предупреждаем, если он не работает."""
    from datetime import datetime
    from pmoos.core.health import auto_select, probe_all
    probe = probe or probe_all
    select = select or auto_select
    from pmoos.core.local_ai import auto_pick, provider_allowed, canonical_model, local_only
    auto = auto_pick(cfg)
    _STARTUP.update(running=True, note="проверка моделей при запуске…", auto=auto, chosen="")
    _log("проверка моделей при запуске…")
    chosen, note = "", ""
    try:
        h = probe(cfg) or {}
        if auto:
            p, m = select(cfg, h, force=True)
            chosen = f"{p} · {m}" if p else ""
            note = ("Выбрана модель для ответов" if p
                    else "Проверьте, запущена ли Ollama и установлена ли модель для ответов." if local_only(cfg)
                    else "рабочих провайдеров не найдено — проверьте ключи и сеть")
        else:
            p = cfg.default_provider()
            chosen = f"{p} · {cfg.model_for(p, 'answer') or '—'}"
            if local_only(cfg):
                available = (h.get("ollama") or {}).get("models") or []
                note = ("Модель есть на компьютере. Облачный резерв выключен."
                        if p == "ollama" and cfg.model_for(p, "answer") in available else
                        "Выбранная модель недоступна. Выберите установленную модель Ollama в Сервисе. Облачный резерв выключен.")
            elif not provider_allowed(cfg, p, cfg.model_for(p)):
                chosen = ""
                note = "Выбор закреплён, но модель исключена текущим режимом. Выберите доступную модель в Сервисе."
            elif (h.get(p) or {}).get("ok"):
                note = ("Выбор закреплён. Проверена выбранная модель."
                        if canonical_model(p, h[p].get("best_model")) == canonical_model(p, cfg.model_for(p)) else
                        "Выбор закреплён. Провайдер доступен, выбранная модель не проверена.")
            else:
                note = (f"закреплённый провайдер «{p}» сейчас НЕ работает "
                        f"({(h.get(p) or {}).get('error', '')[:80] or 'нет ответа'}) — "
                        "при вызовах сработает цепочка запасных; включите галочку или "
                        "выберите другой в СЕРВИСе")
    except Exception as e:  # noqa: BLE001
        note = f"проверка при запуске не удалась: {str(e)[:160]}"
    _STARTUP.update(running=False, done_at=datetime.now().isoformat(timespec="seconds"),
                    chosen=chosen, note=note)
    _log(f"модели проверены: {chosen or '—'} — {note}")
    return dict(_STARTUP)


def api_ai_state(q, body):
    """Состояние проверки моделей при запуске (шапка опрашивает до завершения)."""
    with _JOBS_LOCK:
        job = dict(_JOBS.get("__probe__") or {})
    return dict(_STARTUP) | {"probe_running": bool(job.get("running"))}


ROUTES_JSON["ai_state"] = api_ai_state


def _log_tail_note(log, n: int) -> str:
    """D-08: последние строки журнала для сообщения о прерванном/не запустившемся процессе."""
    if not log:
        return ""
    try:
        from pmoos.core.bgcheck import log_tail
        tail = log_tail(log, n)
    except Exception:  # noqa: BLE001
        tail = []
    return ("\nПоследние строки журнала:\n" + "\n".join(tail)) if tail else ""


_LOG_KINDS = {"index": ("pmoos.index.indexer", "log_path"),
              "answers": ("pmoos.pipeline.block1_answers", "answers_log_path"),
              "gen": ("pmoos.pipeline.section_gen", "log_path")}


def api_log_tail(q, body):
    """D-08: хвост журнала фонового процесса — кнопка «Журнал» на вкладках БАЗА, ОТВЕТЫ, ВЫГРУЗКА
    (раньше причина сбоя была только в файле, который интерфейс не показывал)."""
    import importlib
    from pmoos.core.bgcheck import log_tail
    p = str(q.get("project") or "").strip()
    if not p:
        raise ValueError("объект не выбран")
    kind = str(q.get("kind") or "")
    if kind == "server":                        # v0.63, D-08: журнал программы — сбор показателей, выгрузка, запись томов
        path = Path(_log_file())
    elif kind not in _LOG_KINDS:
        raise ValueError(f"неизвестный журнал: {kind}")
    else:
        mod, fn = _LOG_KINDS[kind]
        path = Path(getattr(importlib.import_module(mod), fn)(p))
    try:
        n = min(max(int(q.get("n") or 80), 1), 400)
    except ValueError:
        n = 80
    return {"path": str(path), "exists": path.exists(), "lines": log_tail(path, n)}


ROUTES_JSON["log_tail"] = api_log_tail

# ─────────── v0.63, D-08: журнал программы для действий без своего фонового процесса ───────────
# Сбор показателей, выгрузка сдаточных, запись откорректированных томов, импорт УПРЗА идут в процессе сервера: своего
# журнала у них нет, причина сбоя была только во всплывающем сообщении. Теперь ошибка любого запроса и итог этих
# действий пишутся в gui_server.log, а кнопка «Журнал» на вкладках ДАННЫЕ, ВЫГРУЗКА, УПРЗА показывает его хвост.
_LOG_ACTIONS = {"registry_sync": "сверка списка документов с базой поиска",
                "export": "выгрузка", "corr_write": "запись откорректированного раздела",
                "corr_preview": "проверка размещения правок", "collect": "сбор показателей",
                "uprza_import": "импорт результатов УПРЗА", "corr_upload": "загрузка тома для корректировки"}
_LAST_API_ERR = {"key": "", "t": 0.0}
_ERR_POLL_SEC, _ERR_ACT_SEC = 600, 5
# запросы, которые страница повторяет сама (опрос состояния и перерисовка вкладок)
_POLL_NAMES = {"meta", "info", "index_state", "answers_state", "gen_state", "ai_state", "registry", "answers",
               "missing_docs", "corr_list", "corr_report", "versions", "uprza", "health", "log_tail", "answers_backup",
               "ai_options", "ai_task", "registry_sync"}
_ERR_LIMIT = 600                    # было 400: сообщение о повреждённом файле ответов с путём папки не помещалось


def _err_text(e: Exception) -> str:
    """Текст ошибки для страницы: длинный обрезается С ПОМЕТКОЙ (раньше — молча на 400-м знаке)."""
    s = str(e)
    return s if len(s) <= _ERR_LIMIT else s[:_ERR_LIMIT] + "… (полный текст — в журнале программы gui_server.log)"


def _api_project(q, body) -> str:
    try:
        return str((q or {}).get("project") or (body.get("project") if isinstance(body, dict) else "") or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def _names(v) -> str:
    """Имена файлов из пути / списка / словаря путей — для строки журнала."""
    if isinstance(v, dict):
        v = list(v.values())
    if isinstance(v, (str, Path)):
        v = [v]
    out = []
    for x in v or []:
        if isinstance(x, (list, tuple)):
            out += [Path(str(y)).name for y in x]
        else:
            out.append(Path(str(x)).name)
    return ", ".join(out)


def _log_api_ok(name: str, q, body, res) -> None:
    """Итог действия — строкой в журнал программы (только действия из _LOG_ACTIONS; опросы состояния не пишутся)."""
    try:
        if name not in _LOG_ACTIONS or not isinstance(res, dict):
            return
        p = _api_project(q, body)
        head = _LOG_ACTIONS[name] + (f" · объект «{p}»" if p else "")
        if name == "export":
            kind = str((body or {}).get("kind") or "")
            nu = res.get("not_updated") or []
            _log(f"{head} ({kind}): " + ("готово частично" if nu else "готово") + " — "
                 + (_names(res.get("path") or res.get("paths") or res.get("files") or res.get("folder"))
                    or str((body or {}).get("format") or "—"))
                 + (" · НЕ ОБНОВЛЕНЫ: " + "; ".join(map(str, nu)) if nu else ""))
        elif name == "corr_write":
            bad = [str(x) for x in (res.get("failed") or [])]
            rep_err = str((res.get("report") or {}).get("report_error") or "")
            _log(f"{head}: " + ("готово частично" if bad or rep_err or res.get("reverify_error") else "готово")
                 + " — " + (", ".join(res.get("names") or []) or "тома не записаны")
                 + (" · НЕ ЗАПИСАНО: " + "; ".join(bad) if bad else "")
                 + (f" · перечень изменений: {rep_err}" if rep_err else "")
                 + (f" · перепроверка не выполнена: {res.get('reverify_error')}" if res.get("reverify_error") else ""))
        elif name == "collect":
            _log(f"{head}: " + ("запущен" if res.get("ok") else str(res.get("error") or "не запущен")))
        elif name == "uprza_import":
            _log(f"{head}: веществ {res.get('rows')}, превышений {res.get('exceedances_total')}")
        elif name == "corr_preview":
            rv = res.get("reverify") or {}
            if rv.get("error"):
                _log(f"{head}: перепроверка не выполнена: {rv['error']}")
    except Exception:  # noqa: BLE001 — журнал не должен ронять запрос
        pass


def _log_api_error(name: str, q, body, e: Exception) -> None:
    """Ошибка запроса — в журнал программы: что делали, объект, полный текст; у неожиданных ошибок — место в коде.
    Одна и та же ошибка опроса (страница спрашивает состояние каждые 2,5 с) пишется не чаще раза в минуту."""
    try:
        import time
        import traceback
        p = _api_project(q, body)
        key = f"{name}|{p}|{type(e).__name__}|{e}"
        now = time.monotonic()
        # круг 2 (R-D63-05): время и счётчик повторов — по КАЖДОЙ ошибке (раньше помнилась одна последняя: две
        # чередующиеся ошибки опроса давали 2 880 строк в час). Опрос состояния — не чаще раза в 10 минут на ошибку,
        # действие пользователя — не чаще раза в 5 секунд; при следующей записи — сколько раз повторилась
        seen = _LAST_API_ERR.setdefault("seen", {})
        rec = seen.get(key)
        if rec and now - rec[0] < (_ERR_POLL_SEC if name in _POLL_NAMES else _ERR_ACT_SEC):
            rec[1] += 1
            return
        repeats = rec[1] if rec else 0
        if len(seen) > 200:
            seen.clear()
        seen[key] = [now, 0]
        _LAST_API_ERR.update(key=key, t=now)
        where = ""
        if not isinstance(e, (ValueError, RuntimeError, FileNotFoundError)):
            fr = traceback.extract_tb(e.__traceback__)[-3:]
            where = " | место: " + " ← ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}" for f in reversed(fr))
        _log(f"ОШИБКА · {_LOG_ACTIONS.get(name, name)}" + (f" · объект «{p}»" if p else "")
             + f": {type(e).__name__}: {str(e)[:2000]}" + where
             + (f" (с прошлой записи повторилась ещё {repeats} раз)" if repeats else ""))
    except Exception:  # noqa: BLE001
        pass


def api_answers_backup(q, body):
    """v0.63, D-18: есть ли из чего восстановить повреждённый файл ответов — для кнопки на вкладке ОТВЕТЫ."""
    from pmoos.pipeline.block1_answers import answers_backup_info
    p = str(q.get("project") or "").strip()
    if not p:
        raise ValueError("объект не выбран")
    return answers_backup_info(p)


def api_answers_restore(q, body):
    """v0.63, D-18: восстановить answers.json из резервной копии (раньше — только вручную, с закрытием программы)."""
    from pmoos.pipeline.block1_answers import restore_answers_backup
    p = str(body.get("project") or "").strip()
    if not p:
        raise ValueError("объект не выбран")
    r = restore_answers_backup(p)
    was = {"broken": "файл был повреждён", "missing": "файла ответов не было", "empty": "в файле не было ответов"}
    _log(f"объект «{p}»: ответы восстановлены из резервной копии от {r['when']} (ответов: {r['count']}); "
         f"{was.get(r.get('was'), '')}" + (f", прежний файл сохранён как {r['kept']}" if r.get("kept") else ""))
    return dict(r, ok=True)


ROUTES_JSON["answers_backup"] = api_answers_backup
ROUTES_JSON["answers_restore"] = api_answers_restore


def _no_proxy_opener():
    """D-10: запросы к СВОЕМУ 127.0.0.1 — мимо системного прокси. У пользователя включается
    NekoBox (ProxyServer=127.0.0.1:12338): через него самопроверка «не отвечала» никогда,
    и повторный запуск убивал живой сервер."""
    import urllib.request
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _probe_port(port: int, attempts: int = 3, timeout: float = 5.0) -> str:
    """D-10: кто на порту. 'ours' — ответил НАШ сервер (заголовок Server: STRRAG… у любого
    ответа, в т. ч. ошибки; у старых версий — ещё и «STR.RAG» в version), 'foreign' — ответила
    чужая программа, 'silent' — никто не ответил за attempts попыток по timeout с."""
    import time
    import urllib.error
    op = _no_proxy_opener()
    for i in range(attempts):
        try:
            with op.open(f"http://{HOST}:{port}/api/meta", timeout=timeout) as r:
                if "STRRAG" in (r.headers.get("Server") or ""):
                    return "ours"
                try:
                    ver = str(json.loads(r.read()).get("version", ""))
                except Exception:  # noqa: BLE001
                    ver = ""
                return "ours" if "STR.RAG" in ver else "foreign"
        except urllib.error.HTTPError as e:   # ответ с кодом ошибки — тоже ответ
            return "ours" if "STRRAG" in (e.headers.get("Server") or "") else "foreign"
        except Exception:  # noqa: BLE001 — нет ответа: занят, завис или ещё не слушает
            if i + 1 < attempts:
                time.sleep(0.5)
    return "silent"


def _ours_on(port: int) -> bool:
    """На порту действительно СТРОЙ.RAG? (ревью: чужой сервис на 8747 давал
    ложное «уже работает», и приложение молча не стартовало)."""
    return _probe_port(port) == "ours"


def _owner_is_ours(pid: int) -> bool:
    """D-10: владелец порта — НАШ сервер (по командной строке, а не по слову «python»)."""
    try:
        from pmoos.core.session_guard import _cmdline, _looks_like_ours
        return _looks_like_ours(_cmdline(pid))
    except Exception:  # noqa: BLE001
        return False


def _profile_id() -> str:
    """Сравниваем профиль процессов без передачи пути к данным в браузер."""
    import hashlib
    import os
    from pmoos.paths import data_root
    return hashlib.sha256(os.fsencode(os.path.normcase(data_root().resolve()))).hexdigest()


def _instance_problem(port: int) -> str:
    """Само наличие сервера STR.RAG ещё не означает, что запущен нужный выпуск."""
    import http.client
    from pmoos import VERSION
    connection = http.client.HTTPConnection(HOST, port, timeout=3)
    try:
        connection.request("GET", "/api/meta")
        response = connection.getresponse()
        if response.status != 200:
            return "не удалось проверить версию работающей программы"
        meta = json.loads(response.read(2_000_000))
        if not isinstance(meta, dict) or meta.get("error"):
            return "не удалось проверить версию работающей программы"
        if meta.get("version") != VERSION:
            version = re.search(r"\bv(\d+\.\d+\.\d+)\b", str(meta.get("version", "")))
            return "уже запущена версия " + version[1] if version else "версия работающей программы не подтверждена"
        if (meta.get("review_project") or "") != _review_project():
            return "запущена программа в другом режиме работы"
        if meta.get("profile_id") != _profile_id():
            return "у работающей программы другой или неподтверждённый каталог данных"
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return "не удалось сверить версию или каталог данных"
    finally:
        connection.close()
    return ""


def _prev_instance_port(me: int) -> int | None:
    """D-10: прошлый экземпляр на ТОМ ЖЕ каталоге данных (session.pid) жив и слушает порт —
    его порт. Второй сервер не нужен (встроенная база однопроцессная), а его
    close_stale_sessions закрыл бы первый посреди работы."""
    try:
        from pmoos.core.session_guard import _listening_ports
        from pmoos.paths import data_root
        prev = int((data_root() / "session.pid").read_text(encoding="ascii").strip() or 0)
    except Exception:  # noqa: BLE001
        return None
    if not prev or prev == me:
        return None
    ports = _listening_ports(prev)
    return ports[0] if ports and _owner_is_ours(prev) else None


def _open_url(url: str) -> None:
    """Открыть страницу (как в _open_when_ready: os.startfile надёжнее webbrowser
    под свёрнутым процессом)."""
    import os
    import webbrowser
    try:
        os.startfile(url)  # type: ignore[attr-defined]
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass


def _pid_on_port(port: int) -> int | None:
    """PID процесса, слушающего порт (netstat -ano — точный pid, без разбора
    командной строки; wmic-парсинг переносил длинные строки и убивал сам себя)."""
    import subprocess
    try:
        r = subprocess.run(["netstat", "-ano", "-p", "tcp"],
                           capture_output=True, text=True, errors="replace", timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for line in (r.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[0].upper() == "TCP" \
                    and parts[1].endswith(f":{port}") and parts[3].upper() == "LISTENING":
                return int(parts[4])
    except Exception:  # noqa: BLE001
        pass
    return None


def _kill_pid(pid: int) -> None:
    import subprocess
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _is_python_pid(pid: int) -> bool:
    """Владелец порта — python? (чтобы не прибить чужой сервис на 8747).
    tasklist по одному PID — вывод короткий, без переносов cmdline."""
    import subprocess
    try:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                           capture_output=True, text=True, errors="replace", timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return "python" in (r.stdout or "").lower()
    except Exception:  # noqa: BLE001
        return False


def _parse_port(argv: list[str]) -> int | None:
    """--port N / --port=N в аргументах (второй экземпляр рядом с рабочим)."""
    for i, a in enumerate(argv):
        if a.startswith("--port="):
            v = a.split("=", 1)[1]
        elif a == "--port" and i + 1 < len(argv):
            v = argv[i + 1]
        else:
            continue
        try:
            n = int(v)
        except ValueError:
            return None
        return n if 1024 <= n <= 65535 else None
    return None


# D-11: сообщение пользователю, если main() вышел, не запустив сервер (текст, значок окна)
_START_MSG: tuple[str, int] | None = None


def _preload_word():
    # При первом входе «Ответы» и «Загрузка» одновременно импортируют разные
    # части python-docx. Завершаем взаимные импорты до запуска потоков сервера.
    try:
        import docx.enum.text  # noqa: F401
    except Exception as exc:
        _log(f"Не удалось загрузить модуль Word при запуске ({type(exc).__name__}). Проверьте установку.")


def main(open_browser: bool = True):
    global PORT, _START_MSG
    import os
    import socket
    import time
    import webbrowser
    _START_MSG = None
    from pmoos.paths import profile_location, require_ready
    from pmoos.core.transfer_recovery import on_start
    on_start(profile_location(), open_browser and not os.environ.get("STRRAG_REVIEW_PROJECT"))
    me = os.getpid()
    PORT = _parse_port(sys.argv) or PORT
    # D-10: сперва порт прошлого экземпляра на том же каталоге данных (он мог занять не первый порт)
    prev_port = _prev_instance_port(me)
    order = ([prev_port] if prev_port else []) + [p for p in range(PORT, PORT + 10) if p != prev_port]
    for port in order:
        probe = socket.socket()
        probe.settimeout(0.4)
        busy = probe.connect_ex((HOST, port)) == 0
        probe.close()
        if busy:
            # без прокси, по признаку STRRAG. Доработка: живой наш сервер отвечает за миллисекунды; молчит — сразу
            # сообщение «проверяю…» и ещё одна попытка, всего не больше ~5 с (убийства нет — долго ждать незачем)
            who = _probe_port(port, attempts=1, timeout=0.8)
            if who == "silent":
                close_note = _start_note(f"Программа уже запущена или порт {port} занят — проверяю…")
                try:
                    who = _probe_port(port, attempts=1, timeout=3.0)
                    owner = _pid_on_port(port) if who == "silent" else None
                    busy_ours = bool(owner and owner != me and _owner_is_ours(owner))
                finally:
                    close_note()
            if who == "ours":
                problem = _instance_problem(port)
                if problem:
                    from pmoos import VERSION
                    _START_MSG = (f"{VERSION} не открыт. На порту {port} {problem}.\n\n"
                                  "Работающий экземпляр оставлен без изменений. Сохраните работу, "
                                  "дождитесь конца операций, закройте окно сервера СтройРАГ и повторите запуск.", 0x30)
                    _log(_START_MSG[0])
                    return
                # наш сервер уже РАБОТАЕТ и отвечает — второй не нужен
                # (embedded-Qdrant однопроцессный), просто открываем браузер
                if open_browser:
                    _open_url(f"http://{HOST}:{port}/")
                _log(f"сервер уже работает: http://{HOST}:{port}/")
                return
            if who == "silent":
                # D-10: молчит. Если по командной строке это НАШ сервер — он занят долгой
                # операцией (запись томов, сдаточные…) или завис; снаружи не различить, поэтому
                # НИКОГДА не убиваем (раньше taskkill /F обрывал работу на полуслове):
                # Не открываем неподтверждённую версию. Чужую программу тоже не трогаем.
                if busy_ours:
                    _log(f"сервер уже работает, но не ответил за 4 с (pid {owner}, порт {port}) — "
                         "не трогаю, версия не проверена")
                    _START_MSG = (
                        "СТРОЙ.RAG уже запущен, но сейчас занят (не ответил за несколько секунд) — "
                        "например, записывает тома или сдаточные файлы.\n\n"
                        "Работа продолжается. Не закрывайте сервер во время записи. "
                        "Когда операция завершится, снова запустите СТРОЙРАГ.bat.", 0x40)
                    return
            continue                       # чужой сервис — пробуем следующий порт
        PORT = port
        break
    else:
        _log(f"нет свободного порта {PORT}-{PORT + 9}")
        _START_MSG = (f"СТРОЙ.RAG не запустился: порты {PORT}–{PORT + 9} заняты другими программами.\n\n"
                      "Закройте лишние программы (или перезагрузите компьютер) и запустите "
                      "СТРОЙРАГ.bat снова.", 0x10)
        return
    from pmoos.paths import data_root
    from pmoos.core.transfer import application_lock
    global _TRANSFER
    previous=_TRANSFER
    try:
        with application_lock(data_root()):
            require_ready(data_root())
            _TRANSFER=TransferSession()
            try:
                _run_application(open_browser)
            finally:
                _TRANSFER.wait_on_close()
    finally:
        _TRANSFER=previous


def _run_application(open_browser):
    import time
    import webbrowser
    _initialize_profile()
    _preload_word()
    def prepare():
        with _TRANSFER.request():
            startup_background()
    threading.Thread(target=prepare, daemon=True).start()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    global _WAITING_FOR_WINDOW
    _PAGE_RENDERED.clear()
    _SERVER_VERIFIED.clear()
    checked = _start_folder() is not None
    _WAITING_FOR_WINDOW = checked and open_browser
    if checked and not open_browser:
        threading.Thread(target=_verify_start, args=(PORT,), daemon=True).start()
    if open_browser:
        # открываем браузер ТОЛЬКО когда сервер реально отвечает (не по таймеру:
        # на медленной машине 0.6 с не хватало и открывалась пустая страница)
        def _open_when_ready():
            if not _verify_start(PORT):
                _start_box(f"СтройРАГ не подтвердил готовность на порту {PORT}. "
                           f"Проверьте журнал запуска.\n{_log_file()}")
                return
            url = f"http://{HOST}:{PORT}/"
            opened = False
            # 1) os.startfile — тот же механизм, что `start URL`, надёжнее
            #    webbrowser под свёрнутым/фоновым процессом (у пользователя
            #    webbrowser молчал — в логе не было «браузер открыт»)
            try:
                import os
                os.startfile(url)  # type: ignore[attr-defined]
                opened = True
            except Exception:  # noqa: BLE001
                pass
            if not opened:
                try:
                    webbrowser.open(url)
                    opened = True
                except Exception:  # noqa: BLE001
                    pass
            if not opened:
                # крайний случай: cmd /c start
                try:
                    import subprocess
                    subprocess.run(["cmd", "/c", "start", "", url], timeout=10,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    opened = True
                except Exception:  # noqa: BLE001
                    pass
            _log(f"браузер открыт: {url}" if opened else
                 f"НЕ удалось открыть браузер — откройте вручную: {url}")
        threading.Thread(target=_open_when_ready, daemon=True).start()
    _log(f"СТРОЙ.RAG готов: http://{HOST}:{PORT}/")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001
        _log(f'СБОЙ serve_forever: {e!r}')


def _start_box(text: str, icon: int = 0x10) -> None:
    """D-11: сервер не поднялся (до открытия браузера) — окно с причиной. Окно сервера
    свёрнуто и закрывается вместе с процессом, иначе пользователь не видит НИЧЕГО.
    STRRAG_NO_MSGBOX=1 (проверки) — только журнал и stderr, без окна."""
    import os
    _log("ОКНО ПОЛЬЗОВАТЕЛЮ: " + text.replace("\n", " | "))
    if os.environ.get("STRRAG_NO_MSGBOX"):
        try:
            print(text, file=sys.stderr, flush=True)
        except Exception:  # noqa: BLE001
            pass
        return
    try:
        import ctypes
        # MB_OK | значок | MB_SETFOREGROUND | MB_TOPMOST — поверх браузера и свёрнутых окон
        ctypes.windll.user32.MessageBoxW(None, text, "СТРОЙ.RAG — запуск", icon | 0x10000 | 0x40000)
    except Exception:  # noqa: BLE001 — не Windows / нет рабочего стола
        pass


_UI_NOTES = False      # окна-подсказки при запуске — только при запуске файлом (в проверках — журнал)


def _start_note(text: str):
    """Доработка D-10: подсказка «проверяю…» сразу, не дожидаясь проверки порта — окно без ожидания ответа (в своём
    потоке), закрывается само по окончании проверки. Возвращает функцию «закрыть»."""
    import os
    _log("ПОДСКАЗКА ПОЛЬЗОВАТЕЛЮ: " + text)
    if not _UI_NOTES or os.environ.get("STRRAG_NO_MSGBOX"):
        return lambda: None
    title = "СТРОЙ.RAG — запуск (проверка)"
    import time
    done = threading.Event()
    tid = {"id": 0}
    try:
        import ctypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32

        def show() -> None:
            tid["id"] = kernel32.GetCurrentThreadId()
            if not done.is_set():              # проверка уже кончилась — окно не нужно
                user32.MessageBoxW(None, text, title, 0x40 | 0x10000 | 0x40000)
        th = threading.Thread(target=show, daemon=True)
        th.start()
    except Exception:  # noqa: BLE001
        return lambda: None

    def close() -> None:
        """Перепроверка R-E-15: закрыть ВСЕГДА — признак до показа и WM_CLOSE окнам потока окна, пока поток жив
        (окно, появившееся позже, тоже закроется); не дольше 5 с."""
        done.set()
        try:
            proc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)(
                lambda hwnd, _l: bool(user32.PostMessageW(hwnd, 0x0010, 0, 0)) or True)      # WM_CLOSE
            t_end = time.time() + 5
            while th.is_alive() and time.time() < t_end:
                if tid["id"]:
                    user32.EnumThreadWindows(tid["id"], proc, 0)
                th.join(0.1)
        except Exception:  # noqa: BLE001
            pass
    return close


def _log_file() -> str:
    try:
        from pmoos.paths import data_root
        return str(data_root() / "gui_server.log")
    except Exception:  # noqa: BLE001
        return "gui_server.log"


if __name__ == "__main__":
    from pmoos.paths import TransferPending
    _log(f"старт процесса pid={__import__('os').getpid()} argv={sys.argv}")
    _UI_NOTES = True
    try:
        main(open_browser="--no-browser" not in sys.argv)
    except TransferPending as exc:
        _log(str(exc))
        if "--no-browser" not in sys.argv:
            _start_box(str(exc), 0x30)
        raise SystemExit(1)
    except Exception as e:  # noqa: BLE001 — под pythonw иначе «тихо падает»
        import traceback
        _log("КРИТИЧЕСКИЙ СБОЙ ЗАПУСКА: " + traceback.format_exc())
        _start_box(f"СТРОЙ.RAG не запустился.\n\nПричина: {type(e).__name__}: {str(e)[:300]}\n\n"
                   f"Подробности — в журнале:\n{_log_file()}\n\n"
                   "Если ошибка повторяется — запустите install.bat.")
        raise
    if _START_MSG:
        _start_box(*_START_MSG)
        raise SystemExit(1)
