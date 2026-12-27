"""Перенос базы данных между компьютерами через OneDrive (или любой путь).

Схема «локально работаем — облаком переносим»: живая база (Qdrant + sqlite)
НЕ должна лежать в синхронизируемой папке — OneDrive утаскивает полузаписанные
файлы. Поэтому база всегда живёт в каталоге данных, а сюда встроены две
операции переноса ТОЛЬКО в спокойном состоянии:

    sync_out(dest)  — выгрузить локальную базу в папку переноса (после работы);
    sync_in(dest)   — заменить локальную базу копией из папки переноса.

Уровни защиты (по находкам адверсариального ревью):
  1) отказ, если идёт индексация (живой heartbeat в любом проекте);
  2) замок Qdrant: выгрузка ДЕРЖИТ его всё время копирования (никто не начнёт
     писать в середине снимка); загрузка делает пробу перед стартом;
  3) checkpoint WAL у sqlite-кэшей — копия целостна;
  4) папка выгрузки принимается только пустая/несуществующая или созданная
     нами ранее (наш штамп) — /MIR не сможет стереть случайно указанную
     «D:\\Документы» (наличия чужого projects/ НЕдостаточно);
  5) манифест целостности (_SYNC_MANIFEST.json: число файлов + байты):
     «Забрать» сверяет папку с манифестом и отказывается ставить
     недокачанную OneDrive-копию;
  6) перед «Забрать» локальная база зеркалируется в соседнюю папку
     .pmoos-rag.backup; при сбое копирования — автоматический откат.

venv, pip-cache и models не переносятся (исключаются по АБСОЛЮТНЫМ путям с
обеих сторон — проект с именем «models» внутри projects/ переносится честно):
окружение и модели на каждом компьютере свои.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from ..paths import data_root, qdrant_dir

EXCLUDE_DIR_NAMES = ("venv", "pip-cache", "models")
INFO_NAME = "_SYNC_INFO.txt"
MANIFEST_NAME = "_SYNC_MANIFEST.json"
LAST_NAME = "_SYNC_LAST.json"   # D-13: какой манифест этот компьютер последним выгрузил/забрал
META_FILES = (INFO_NAME, MANIFEST_NAME, LAST_NAME)
SUBDIR = "STR.RAG_BASE"
BACKUP_SUFFIX = ".backup"


def default_dest() -> str:
    """Папка переноса по умолчанию: <OneDrive>/STR.RAG_BASE (если OneDrive есть)."""
    od = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer") or ""
    return str(Path(od) / SUBDIR) if od else ""


def sync_info(dest: str) -> str | None:
    """Строка «кто и когда выгружал» из папки переноса (None, если выгрузки не было)."""
    try:
        p = Path(dest) / INFO_NAME
        return p.read_text(encoding="utf-8", errors="replace").strip() if p.exists() else None
    except OSError:
        return None


def _normalize(dest: str) -> tuple[Path | None, str]:
    """Абсолютный Path папки переноса или (None, причина отказа)."""
    if not dest:
        return None, "Папка переноса не задана (OneDrive не найден — укажите путь)."
    p = Path(dest).expanduser()
    if not p.is_absolute():
        return None, f"Укажите ПОЛНЫЙ путь к папке переноса (сейчас: {dest})."
    p = Path(os.path.normpath(str(p)))
    root = Path(os.path.normpath(str(data_root())))
    if p == root or root in p.parents or p in root.parents:
        return None, ("Папка переноса не может совпадать с каталогом данных "
                      "приложения или лежать внутри него.")
    return p, ""


def _indexing_running() -> str | None:
    from ..index.indexer import read_state  # локальный импорт: не тянуть в тесты
    from ..projects import list_projects

    def _age_sec(ts: str) -> float:
        try:
            return max(0.0, (datetime.now() - datetime.fromisoformat(ts)).total_seconds())
        except (ValueError, TypeError):
            return 1e9  # нечитаемый heartbeat = считаем давно умершим

    from ..pipeline.block1_answers import answers_running  # генерация ответов М4
    for prj in list_projects():
        st = read_state(prj)
        if st.get("status") == "running":
            # поток пульса индексатора пишет heartbeat каждые несколько секунд,
            # даже во время долгих операций; >120 с тишины = заглохший краш
            age = _age_sec(st.get("heartbeat") or st.get("updated_at") or "")
            if age < 120:
                return (f"идёт индексация проекта «{prj}» — дождитесь окончания "
                        f"или нажмите «Стоп» в Модуле 2")
        # ФОНОВЫЙ ПОИСК ОТВЕТОВ тоже пишет в базу проекта (находка аудита:
        # перенос посреди генерации давал рассинхрон answers.json)
        try:
            if answers_running(prj):
                return (f"идёт поиск ответов по проекту «{prj}» — дождитесь "
                        f"окончания или нажмите «Стоп» в Модуле 4")
        except Exception:  # noqa: BLE001
            pass
        # D-13: генерация раздела тоже пишет в проект (контекст, журнал, итоговый DOCX)
        try:
            from ..pipeline.section_gen import is_running as _gen_running
            if _gen_running(prj):
                return (f"идёт генерация раздела по проекту «{prj}» — дождитесь окончания "
                        f"или нажмите «⏹ Остановить» во вкладке ВЫГРУЗКА")
        except Exception:  # noqa: BLE001
            pass
    return None


def _acquire_qdrant():
    """(client, причина_отказа). Держите client открытым на время выгрузки —
    это замок: никто не начнёт писать в базу посреди копирования."""
    try:
        import warnings as _w
        from qdrant_client import QdrantClient
        with _w.catch_warnings():
            _w.filterwarnings("ignore", message="Local mode is not recommended")
            return QdrantClient(path=str(qdrant_dir())), ""
    except RuntimeError as e:
        if "already accessed" in str(e):
            return None, ("база сейчас занята поиском — подождите пару секунд и "
                          "повторите (или закройте вторую вкладку приложения)")
        raise


def _checkpoint_sqlite() -> None:
    """Влить WAL-журналы sqlite-кэшей в основные файлы (копия будет целостной)."""
    root = data_root()
    for db in list(root.glob("*.sqlite")) + list((root / "emb_cache").glob("*.sqlite")):
        try:
            con = sqlite3.connect(str(db), timeout=3)
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            con.close()
        except sqlite3.Error:
            pass  # кэш; в худшем случае пересчитается


def _xd_paths(src: Path, dst: Path) -> list[str]:
    """Абсолютные пути исключаемых каталогов С ОБЕИХ СТОРОН: точное совпадение,
    проект с именем «models» глубже по дереву под исключение не попадает."""
    out: list[str] = []
    for name in EXCLUDE_DIR_NAMES:
        out += [str(src / name), str(dst / name)]
    # ИСХОДНИКИ ТОМОВ НЕ ПЕРЕНОСИМ (просьба пользователя: «хранить только базу
    # и полученные данные»): tmp_uploads каждого проекта — гигабайты PDF,
    # которые после индексации не нужны (чанки уже в базе)
    for base in (src, dst):
        try:
            out += [str(p) for p in (base / "projects").glob("*/tmp_uploads")]
        except OSError:
            pass
        out += _service_dirs(base)   # D-13: _trash, _проверка_*, _wt_* — не данные программы; /MIR их не трогает
    return out


def _robocopy(src: Path, dst: Path) -> tuple[bool, str]:
    """Зеркальное копирование только изменившихся файлов. True = успех."""
    cmd = ["robocopy", str(src), str(dst), "/MIR",
           "/XD", *_xd_paths(src, dst), "/XF", "*.lock", *META_FILES,
           "/R:2", "/W:2", "/NFL", "/NDL", "/NP", "/NJH"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # robocopy пишет в кодировке КОНСОЛИ (на рус. Windows — CP866/OEM), а не UTF-8:
    # с text=True по умолчанию поток-читатель падал UnicodeDecodeError на кириллице
    # в выводе (имена файлов/ошибки), и res.stdout ломался. Декодируем как OEM с
    # заменой нечитаемого — stdout нужен лишь для диагностического «хвоста».
    res = subprocess.run(cmd, capture_output=True, text=True,
                         encoding="oem", errors="replace", creationflags=flags)
    if res.returncode >= 8:  # 0-7 успех, >=8 ошибка
        tail = (res.stdout or "").strip().splitlines()[-6:]
        return False, "robocopy code %d: %s" % (res.returncode, " | ".join(tail))
    return True, ""


def _measure(root: Path, legacy: bool = False) -> tuple[int, int]:
    """(файлов, байт) в дереве без исключаемых каталогов и наших мета-файлов.
    У OneDrive-плейсхолдеров метаданные (имя+размер) доступны без скачивания.
    D-13: служебные папки «_*» верхнего уровня не считаются (legacy=True — как до v0.62, для старых манифестов)."""
    excl = {str(root / n).lower() for n in EXCLUDE_DIR_NAMES}
    if not legacy:
        excl |= {s.lower() for s in _service_dirs(root)}
    try:  # исходники томов не переносятся — и в манифесте не учитываются
        excl |= {str(p).lower() for p in (root / "projects").glob("*/tmp_uploads")}
    except OSError:
        pass
    n_files = n_bytes = 0
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if str(Path(cur) / d).lower() not in excl]
        for f in files:
            if f in META_FILES or f.endswith(".lock"):
                continue
            try:
                n_bytes += (Path(cur) / f).stat().st_size
                n_files += 1
            except OSError:
                n_files += 1  # нечитаемый файл всё равно считаем — несовпадение вскроется
    return n_files, n_bytes


def sync_out(dest: str, force: bool = False) -> tuple[bool, str]:
    """Выгрузить локальную базу в папку переноса. Возвращает (ok, сообщение).
    D-13: более новая выгрузка другого компьютера (которую этот ещё не забирал) без force не
    затирается — сообщение начинается с NEED_CONFIRM."""
    dpath, err = _normalize(dest)
    if dpath is None:
        return False, err
    src = data_root()
    if not (src / "projects").exists():
        return False, f"Локальная база не найдена: {src}"
    # ЗАЩИТА ОТ /MIR: пишем только в пустую/несуществующую папку либо в папку,
    # созданную нами ранее (наш штамп). Наличие чужого projects/ НЕ признак —
    # иначе случайно указанная личная папка была бы стёрта зеркалированием.
    if dpath.exists():
        ours = (dpath / INFO_NAME).exists() or (dpath / MANIFEST_NAME).exists()
        empty = not any(dpath.iterdir())
        if not ours and not empty:
            return False, (f"Папка {dpath} не пустая и не похожа на папку переноса "
                           f"базы. Укажите пустую папку (например, добавьте к пути "
                           f"\\{SUBDIR}) — иначе её содержимое было бы удалено.")
    if not force:
        warn = sync_out_check(str(dpath))
        if warn:
            return False, NEED_CONFIRM + warn
    reason = _indexing_running()
    if reason:
        return False, f"Сейчас нельзя: {reason}."
    lock, reason = _acquire_qdrant()
    if lock is None:
        return False, f"Сейчас нельзя: {reason}."
    try:
        _checkpoint_sqlite()
        # D-13: манифест — признак ЗАКОНЧЕННОЙ выгрузки: снимаем до копирования, пишем в конце.
        # Оборванная выгрузка (смесь старого и нового) иначе принималась «Забрать» как целая.
        try:
            (dpath / MANIFEST_NAME).unlink(missing_ok=True)
        except OSError as e:
            return False, f"Не удалось подготовить папку переноса ({e}). Повторите."
        ok, err = _robocopy(src, dpath)
    finally:
        lock.close()
    if not ok:
        return False, (f"Копирование не удалось ({err}). Выгрузка НЕ завершена — забирать её на "
                       f"другом компьютере нельзя (программа откажется). Повторите выгрузку.")
    from .. import __version__
    n_files, n_bytes = _measure(dpath)
    import uuid
    man = {"files": n_files, "bytes": n_bytes, "version": __version__,
           "host": os.environ.get("COMPUTERNAME", "?"),
           "time": datetime.now().strftime("%d.%m.%Y %H:%M"), "id": uuid.uuid4().hex}
    (dpath / MANIFEST_NAME).write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    _write_last(man)
    (dpath / INFO_NAME).write_text(
        f"Выгружено с компьютера {os.environ.get('COMPUTERNAME', '?')} — "
        f"{datetime.now().strftime('%d.%m.%Y %H:%M')} (v{__version__}, "
        f"файлов {n_files})\n", encoding="utf-8")
    return True, (f"База выгружена в {dpath} ({n_files} файлов). Дождитесь зелёной "
                  f"галочки OneDrive, прежде чем забирать её на другом компьютере.")


def _backup_dir() -> Path:
    """Последняя страховочная копия (D-13: копии — в папках с датой внутри <данные>.backups;
    нет ни одной — прежняя единственная папка <данные>.backup)."""
    root = data_root()
    base = root.parent / (root.name + BACKUPS_SUFFIX)
    try:
        dated = sorted(d for d in base.iterdir() if d.is_dir())
    except OSError:
        dated = []
    return dated[-1] if dated else root.parent / (root.name + BACKUP_SUFFIX)


def sync_in(dest: str, force: bool = False) -> tuple[bool, str]:
    """Заменить локальную базу копией из папки переноса. Возвращает (ok, сообщение).
    D-13: если пропадут объекты или локальные изменения после последнего переноса — без force
    отказ (сообщение начинается с NEED_CONFIRM и перечисляет, что придёт и что пропадёт)."""
    dpath, err = _normalize(dest)
    if dpath is None:
        return False, err
    if not (dpath / MANIFEST_NAME).exists():
        return False, (f"В папке {dpath} нет манифеста выгрузки — это не папка "
                       f"переноса базы (или выгрузка с другого компьютера не "
                       f"завершилась). Сначала нажмите «Выгрузить» там.")
    # МАНИФЕСТ: облако обязано совпасть по числу файлов и байтам — иначе OneDrive
    # ещё не докачал папку, и /MIR поставил бы недокачанный снимок, удалив живое.
    try:
        man = json.loads((dpath / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "Манифест выгрузки не читается — повторите выгрузку на той стороне."
    n_files, n_bytes = _measure(dpath)
    if n_files != int(man.get("files", -1)) or n_bytes != int(man.get("bytes", -1)):
        # выгрузка версии до v0.62 считала и служебные папки «_*» — сверяем и так (D-13)
        n_files, n_bytes = _measure(dpath, legacy=True)
    if n_files != int(man.get("files", -1)) or n_bytes != int(man.get("bytes", -1)):
        return False, (f"OneDrive ещё не досинхронизировал папку переноса: в ней "
                       f"{n_files} файлов ({n_bytes:,} байт), а выгружено "
                       f"{man.get('files')} ({man.get('bytes'):,}). Дождитесь "
                       f"зелёной галочки OneDrive и повторите.")
    reason = _indexing_running()
    if reason:
        return False, f"Сейчас нельзя: {reason}."
    if not force:
        pv = sync_in_preview(str(dpath))
        if pv.get("needs_confirm"):
            return False, NEED_CONFIRM + pv["text"]
    lock, reason = _acquire_qdrant()  # только проба: держать нельзя — /MIR не сможет писать
    if lock is None:
        return False, f"Сейчас нельзя: {reason}."
    lock.close()
    _checkpoint_sqlite()
    # СТРАХОВКА: копия локальной базы в НОВУЮ папку с датой; прежняя удаляется только ПОСЛЕ удачной новой
    # (D-13: раньше — одна папка, и повторное «Забрать» затирало страховку); при сбое — автооткат
    short = _backup_space_problem()
    if short:
        return False, short
    bdir = _new_backup_dir()
    ok, err = _robocopy(data_root(), bdir)
    if not ok:
        import shutil
        shutil.rmtree(bdir, ignore_errors=True)       # недоделанная копия не остаётся на диске
        return False, (f"Не удалось сделать страховочную копию ({err}) — перенос отменён, локальная база "
                       f"не тронута.")
    _prune_backups(keep_dir=bdir)
    from ..pipeline.input_recovery import generation, new_generation
    try:
        previous_generation = generation(data_root())
        new_generation(data_root())
    except (OSError, ValueError):
        return False, "Не удалось отделить незавершённый ввод от новой базы. Перенос отменён."
    ok, err = _robocopy(dpath, data_root())
    if not ok:
        r_ok, r_err = _robocopy(bdir, data_root())
        if r_ok:
            try:
                new_generation(data_root(), previous_generation)
            except (OSError, ValueError):
                return False, ("Прежняя база восстановлена. Ввод до нажатия «Сохранить правку» "
                               "сохранён отдельно, но привязку восстановить не удалось.")
            return False, (f"Копирование из облака сорвалось ({err}) — локальная "
                           f"база АВТОМАТИЧЕСКИ ВОССТАНОВЛЕНА из страховочной "
                           f"копии. Проверьте OneDrive и повторите.")
        return False, (f"Копирование сорвалось ({err}), и откат тоже ({r_err}). "
                       f"Страховочная копия лежит в {bdir} — не удаляйте её и "
                       f"напишите в поддержку/ассистенту.")
    extra = ""
    _write_last(man)
    from .. import __version__
    if str(man.get("version", "")) not in ("", __version__):
        extra = (f" Внимание: база выгружена версией v{man.get('version')}, у вас "
                 f"v{__version__} — обновите приложение на обоих компьютерах "
                 f"(git pull), если появятся странности.")
    return True, (f"Локальная база заменена копией из {dpath} "
                  f"(выгружал {man.get('host', '?')} {man.get('time', '')}). "
                  f"Страховочная копия прежней базы: {bdir}.{extra}")


# ───────────── D-13 (v0.62): не затирать более новое, показывать, что пропадёт ─────────────
NEED_CONFIRM = "НУЖНО ПОДТВЕРЖДЕНИЕ: "
BACKUPS_SUFFIX = ".backups"
KEEP_BACKUPS = 1            # доработка по проверке: одна копия (каждая — полная копия базы, место на диске)
BACKUP_RESERVE = 2 * 1024 ** 3


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write_last(man: dict) -> None:
    try:
        (data_root() / LAST_NAME).write_text(json.dumps(man, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _same_manifest(a: dict | None, b: dict | None) -> bool:
    if not a or not b:
        return False
    if a.get("id") or b.get("id"):
        return a.get("id") == b.get("id")
    return all(str(a.get(k)) == str(b.get(k)) for k in ("host", "time", "files", "bytes"))


def _man_time(man: dict) -> datetime | None:
    try:
        return datetime.strptime(str(man.get("time", "")), "%d.%m.%Y %H:%M")
    except ValueError:
        return None


def sync_out_check(dest: str) -> str | None:
    """Предупреждение перед «в облако», если в облаке выгрузка, которую этот компьютер не видел:
    с ДРУГОГО компьютера (и не та, что он последним забрал/выгрузил) или со временем из будущего.
    None — можно выгружать без вопроса."""
    from datetime import timedelta
    dpath, _err = _normalize(dest)
    if dpath is None:
        return None
    man = _read_json(dpath / MANIFEST_NAME)
    if not man:
        return None
    if _same_manifest(man, _read_json(data_root() / LAST_NAME)):
        return None
    me = os.environ.get("COMPUTERNAME", "?")
    host = str(man.get("host", "") or "?")
    tm = _man_time(man)
    future = bool(tm and tm > datetime.now() + timedelta(minutes=5))
    if host == me and not future:
        return None
    return (f"в папке переноса лежит выгрузка компьютера {host} от {man.get('time', '?')}"
            + (" (время позже текущего)" if future else "")
            + ", которую этот компьютер ещё не забирал. Если выгрузить сейчас, её данные пропадут. "
              "Сначала заберите её («база из облака»), если на том компьютере была работа.")


def _projects_of(root: Path) -> list[str]:
    d = _read_json(root / "projects.json") or {}
    return sorted(str(v) for v in d.values())


def _local_changes(since: datetime | None, limit: int = 6) -> list[str]:
    """Файлы проектов, изменённые на этом компьютере ПОСЛЕ последнего переноса (журналы не в счёт)."""
    if since is None:
        return []
    root = data_root() / "projects"
    out: list[tuple[float, str]] = []
    ts = since.timestamp()
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d != "tmp_uploads"]
        for f in files:
            if f.endswith((".log", "_log.txt", ".lock", ".tmp")) or f in META_FILES:
                continue
            fp = Path(cur) / f
            try:
                m = fp.stat().st_mtime
            except OSError:
                continue
            if m > ts + 60:
                out.append((m, str(fp.relative_to(root))))
    out.sort(reverse=True)
    return [f"{rel} ({datetime.fromtimestamp(m):%d.%m %H:%M})" for m, rel in out[:limit]]


def sync_in_preview(dest: str) -> dict:
    """Что придёт и что пропадёт при «Забрать» (D-13). {text, lost, new, changes, needs_confirm}."""
    dpath, err = _normalize(dest)
    if dpath is None:
        return {"text": err, "needs_confirm": False, "lost": [], "new": [], "changes": []}
    man = _read_json(dpath / MANIFEST_NAME) or {}
    cloud, local = _projects_of(dpath), _projects_of(data_root())
    lost = [p for p in local if p not in cloud]
    new = [p for p in cloud if p not in local]
    last = _read_json(data_root() / LAST_NAME)
    since = None
    if last:
        since = _man_time(last)
    changes = _local_changes(since)
    own_lost, own_repl = _own_files_diff(dpath)
    lines = [f"Придёт: выгрузка компьютера {man.get('host', '?')} от {man.get('time', '?')} "
             f"(v{man.get('version', '?')}, файлов {man.get('files', '?')}); объекты: "
             + (", ".join(cloud) or "—") + "."]
    if new:
        lines.append("Новые объекты: " + ", ".join(new) + ".")
    if lost:
        lines.append("ПРОПАДУТ объекты, которых нет в облаке: " + ", ".join(lost) + ".")
    if changes:
        lines.append("ПРОПАДУТ изменения на этом компьютере после последнего переноса: "
                     + "; ".join(changes) + ".")
    if own_lost:          # перепроверка R-E-16: собственные файлы каталога данных (настройки, справочник, выгрузки)
        lines.append("ПРОПАДУТ (их нет в облаке): " + "; ".join(own_lost) + ".")
    if own_repl:
        lines.append("Будут заменены облачными: " + "; ".join(own_repl) + ".")
    from ..pipeline.input_recovery import has_input
    try:
        pending = has_input(data_root())
    except (OSError, ValueError):
        pending = True
    if pending:
        lines.append("Проверьте незавершённый ввод в «Ответах». Аварийные копии останутся "
                     "на этом компьютере отдельно от новой базы и не появятся в её карточках. "
                     "До замены откройте нужную копию и нажмите «Сохранить правку».")
    if lost or changes or own_lost:
        lines.append("Прежняя база сохранится в страховочной копии (папка с датой рядом с каталогом данных).")
    return {"text": "\n".join(lines), "lost": lost, "new": new, "changes": changes,
            "own_lost": own_lost, "own_replaced": own_repl,
            "needs_confirm": bool(lost or changes or own_lost or pending)}


def _new_backup_dir() -> Path:
    root = data_root()
    base = root.parent / (root.name + BACKUPS_SUFFIX)
    d = base / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    n = 1
    while d.exists():
        n += 1
        d = base / (datetime.now().strftime("%Y-%m-%d_%H-%M-%S") + f"_{n}")
    return d


def _prune_backups(keep: int = KEEP_BACKUPS, keep_dir: Path | None = None) -> None:
    """Хранить последние keep страховочных копий (место на диске); keep_dir — только что сделанная, она остаётся.
    Прежняя единственная папка <данные>.backup (до v0.62) удаляется после первой удачной копии с датой."""
    import shutil
    root = data_root()
    base = root.parent / (root.name + BACKUPS_SUFFIX)
    try:
        dated = sorted(d for d in base.iterdir() if d.is_dir())
    except OSError:
        return
    if keep_dir is not None:
        dated = [d for d in dated if d != keep_dir] + [keep_dir]
    for d in dated[:-keep] if keep > 0 else []:
        shutil.rmtree(d, ignore_errors=True)
    legacy = root.parent / (root.name + BACKUP_SUFFIX)
    if keep_dir is not None and legacy.is_dir():
        shutil.rmtree(legacy, ignore_errors=True)


def _service_dirs(base: Path) -> list[str]:
    """Служебные папки верхнего уровня каталога данных: имя начинается с «_» (_trash — удалённые объекты,
    _проверка_*, _wt_* — проверки и копии кода). Программе для работы не нужны: не переносятся, не входят в
    страховочную копию, /MIR их не удаляет."""
    try:
        return [str(d) for d in base.iterdir() if d.is_dir() and d.name.startswith("_")]
    except OSError:
        return []


def _backup_space_problem() -> str:
    """Сообщение об отказе, если на диске нет места для страховочной копии (размер базы + запас 2 ГБ), иначе «»."""
    import shutil
    root = data_root()
    _n, size = _measure(root)
    try:
        free = shutil.disk_usage(str(root.parent)).free
    except OSError:
        return ""
    need = size + BACKUP_RESERVE
    if free >= need:
        return ""
    gb = 1024 ** 3
    old = _backup_dir()
    hint = (f" Прежнюю страховочную копию можно удалить вручную: {old}." if old.is_dir() else "")
    return (f"Мало места на диске для страховочной копии: нужно {need / gb:.1f} ГБ (копия базы {size / gb:.1f} ГБ "
            f"+ запас 2 ГБ), свободно {free / gb:.1f} ГБ. Освободите место и повторите — локальная база не тронута."
            + hint)


# собственные файлы каталога данных (вне projects/ и базы), которые «Забрать» заменит или удалит (R-E-16)
_OWN_LABELS = {"config.yaml": "настройки программы", "normatives_user.yaml": "свой справочник нормативов",
               "exports": "выгрузки объектов", ".env": "ключи ИИ", "graph": "граф связей", "memory": "память"}
_NOT_OWN = {"projects", "projects.json", "qdrant", "emb_cache", "session.pid", "provider_health.json"}


def _own_files_diff(dpath: Path) -> tuple[list[str], list[str]]:
    """(пропадут, будут заменены) — файлы и папки верхнего уровня каталога данных, кроме базы, проектов, служебных
    «_*», журналов и кэшей: что «Забрать» (/MIR) удалит (нет в облаке) или заменит (в облаке другой)."""
    root = data_root()

    def _digest(files: list[Path], base: Path) -> str:
        """Содержимое небольших файлов (настройки, справочник, выгрузки): файл, изменённый без смены размера
        (config.yaml), тоже «будет заменён» (проверка R_E, v0.62)."""
        import hashlib
        h = hashlib.sha1()
        for f in sorted(files):
            h.update(str(f.relative_to(base)).encode("utf-8", "replace"))
            h.update(f.read_bytes())
        return h.hexdigest()

    def entries(base: Path) -> dict[str, tuple]:
        out: dict[str, tuple] = {}
        try:
            items = list(base.iterdir())
        except OSError:
            return out
        for e in items:
            n = e.name
            if (n in _NOT_OWN or n in EXCLUDE_DIR_NAMES or n in META_FILES or n.startswith("_")
                    or n.endswith((".log", ".lock", ".tmp", ".sqlite", ".sqlite-wal", ".sqlite-shm"))):
                continue
            try:
                files = [f for f in e.rglob("*") if f.is_file()] if e.is_dir() else [e]
                size = sum(f.stat().st_size for f in files)
                # содержимое сравнивается, пока это дёшево (до 50 МБ); большие папки — по числу файлов и размеру
                dig = _digest(files, base) if size <= 50 * 2**20 else ""
                out[n + "\\" if e.is_dir() else n] = (len(files), size, dig)
            except OSError:
                continue
        return out
    loc, cl = entries(root), entries(dpath)

    def label(n: str) -> str:
        lab = _OWN_LABELS.get(n.rstrip("\\"))
        return f"{n} ({lab})" if lab else n
    lost = [label(n) for n in sorted(loc) if n not in cl]
    repl = [label(n) for n in sorted(loc) if n in cl and loc[n] != cl[n]]
    return lost, repl


def _ask(prompt: str) -> bool:
    try:
        ans = input(prompt + " [Y/N]: ")
    except (EOFError, KeyboardInterrupt):
        return False
    return ans.strip().lower() in ("y", "yes", "д", "да")


def main(argv: list[str] | None = None) -> int:
    """Для база_в_облако.bat / база_из_облака.bat: решение пользователя — вводом Y/N.
    Код: 0 — сделано, 1 — отказ/ошибка, 2 — пользователь отменил."""
    import sys
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] not in ("out", "in"):
        print("использование: python -m pmoos.core.transfer out|in [папка]")
        return 1
    dest = args[1] if len(args) > 1 else default_dest()
    if args[0] == "out":
        warn = sync_out_check(dest)
        force = False
        if warn:
            print("ВНИМАНИЕ: " + warn)
            if not _ask("Перезаписать облачную копию данными этого компьютера?"):
                print("Отменено — облачная копия не тронута.")
                return 2
            force = True
        ok, msg = sync_out(dest, force=force)
    else:
        dpath, err = _normalize(dest)
        if dpath is None:
            print(err)
            return 1
        if not (dpath / MANIFEST_NAME).exists():
            ok, msg = sync_in(dest)        # понятный отказ «нет манифеста»
            print(msg)
            return 0 if ok else 1
        pv = sync_in_preview(dest)
        print(pv["text"])
        if not _ask("Заменить локальную базу облачной копией?"):
            print("Отменено — локальная база не тронута.")
            return 2
        ok, msg = sync_in(dest, force=True)
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
