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
  5) сверка относительных имён, размеров и SHA-256 файлов, для старых
     манифестов при приёме доступна только проверка счётчиков;
  6) перед «Забрать» проверяется новая страховочная копия в соседней
     папке .backups. При сбое замены выполняется автоматический откат.

venv, pip-cache и models не переносятся (исключаются по АБСОЛЮТНЫМ путям с
обеих сторон — проект с именем «models» внутри projects/ переносится честно):
окружение и модели на каждом компьютере свои.
"""

from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import os
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path

from .. import paths
from ..paths import data_root, profile_location, qdrant_dir, require_ready
from . import transfer_recovery as recovery
from . import transfer_snapshot as snap

EXCLUDE_DIR_NAMES = ("venv", "pip-cache", "models")
INFO_NAME = "_SYNC_INFO.txt"
MANIFEST_NAME = "_SYNC_MANIFEST.json"
LAST_NAME = "_SYNC_LAST.json"  # D-13: какой манифест этот компьютер последним выгрузил/забрал
META_FILES = (INFO_NAME, MANIFEST_NAME, LAST_NAME)
SUBDIR = "STR.RAG_BASE"
BACKUP_SUFFIX = ".backup"


def default_dest() -> str:
    """Папка переноса по умолчанию: <OneDrive>/STR.RAG_BASE (если OneDrive есть)."""
    for variable in ("OneDrive", "OneDriveConsumer"):
        od = os.environ.get(variable)
        if od and Path(od).is_absolute() and Path(od).is_dir():
            return str(Path(od) / SUBDIR)
    return ""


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
    if not root.is_absolute() or not p.name or not root.name:
        return None, "Укажите полный путь к отдельной папке, кроме корня диска."
    if os.name == "nt" and any(
        part.endswith((" ", ".")) or ":" in part for path in (root, p) for part in path.parts[1:]
    ):
        return None, "Проверьте имена папок, лишние пробелы, двоеточия или точки в конце."
    try:
        snap.check_path(root)
        snap.check_path(p)
        dest_real = p.resolve()
        root_real = root.resolve()
        for protected in (
            root_real,
            root_real.with_name(root_real.name + BACKUPS_SUFFIX),
            root_real.with_name(root_real.name + BACKUP_SUFFIX),
        ):
            if dest_real == protected or protected in dest_real.parents or dest_real in protected.parents:
                return None, "Папка переноса не может пересекаться с каталогом данных и страховочных копий."
    except (OSError, ValueError, RuntimeError):
        return None, "Укажите обычную доступную папку без ссылок и перенаправлений."
    return p, ""


def _indexing_running() -> str | None:
    from ..index.indexer import read_state  # локальный импорт: не тянуть в тесты
    from ..projects import list_projects
    from ..paths import existing_project_only

    def _age_sec(ts: str) -> float:
        try:
            return max(0.0, (datetime.now() - datetime.fromisoformat(ts)).total_seconds())
        except (ValueError, TypeError):
            return 1e9  # нечитаемый heartbeat = считаем давно умершим

    from ..pipeline.block1_answers import answers_running  # генерация ответов М4

    with existing_project_only():
        return _check_work(list_projects(cleanup=False), read_state, answers_running, _age_sec)


def _check_work(projects, read_state, answers_running, _age_sec):
    for prj in projects:
        st = read_state(prj)
        if st.get("status") == "running":
            # поток пульса индексатора пишет heartbeat каждые несколько секунд,
            # даже во время долгих операций; >120 с тишины = заглохший краш
            age = _age_sec(st.get("heartbeat") or st.get("updated_at") or "")
            if age < 120:
                return f"идёт индексация проекта «{prj}» — дождитесь окончания или нажмите «Стоп» в Модуле 2"
        # ФОНОВЫЙ ПОИСК ОТВЕТОВ тоже пишет в базу проекта (находка аудита:
        # перенос посреди генерации давал рассинхрон answers.json)
        try:
            if answers_running(prj):
                return (
                    f"идёт поиск ответов по проекту «{prj}» — дождитесь "
                    f"окончания или нажмите «Стоп» в Модуле 4"
                )
        except Exception:  # noqa: BLE001
            pass
        # D-13: генерация раздела тоже пишет в проект (контекст, журнал, итоговый DOCX)
        try:
            from ..pipeline.section_gen import is_running as _gen_running

            if _gen_running(prj):
                return (
                    f"идёт генерация раздела по проекту «{prj}» — дождитесь окончания "
                    f"или нажмите «⏹ Остановить» во вкладке ВЫГРУЗКА"
                )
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
            return None, (
                "база сейчас занята поиском — подождите пару секунд и "
                "повторите (или закройте вторую вкладку приложения)"
            )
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
    for name in (*EXCLUDE_DIR_NAMES, "_transfer", "_answer_input"):
        out += [str(src / name), str(dst / name)]
    # Исключаем временные загрузки томов. Файлы корректировки, включая
    # corr_sources/_orig, нужны на другом компьютере и входят в перенос.
    for base in (src, dst):
        try:
            out += [str(p) for p in (base / "projects").glob("*/tmp_uploads")]
        except OSError:
            pass
        out += _service_dirs(
            base
        )  # D-13: _trash, _проверка_*, _wt_* — не данные программы; /MIR их не трогает
    return out


def _robocopy(src: Path, dst: Path) -> tuple[bool, str]:
    """Зеркальное копирование только изменившихся файлов. True = успех."""
    cmd = [
        "robocopy",
        str(src),
        str(dst),
        "/MIR",
        "/XJ",
        "/XD",
        *_xd_paths(src, dst),
        "/XF",
        "*.lock",
        *META_FILES,
        *(str(base / name) for base in (src, dst) for name in snap.MACHINE_FILES),
        "/R:2",
        "/W:2",
        "/NFL",
        "/NDL",
        "/NP",
        "/NJH",
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # robocopy пишет в кодировке КОНСОЛИ (на рус. Windows — CP866/OEM), а не UTF-8:
    # с text=True по умолчанию поток-читатель падал UnicodeDecodeError на кириллице
    # в выводе (имена файлов/ошибки), и res.stdout ломался. Декодируем как OEM с
    # заменой нечитаемого — stdout нужен лишь для диагностического «хвоста».
    guard = recovery.writer(dst) if recovery.pending(dst) else nullcontext({})
    with guard as handles:
        res = subprocess.run(
            cmd, capture_output=True, text=True, encoding="oem", errors="replace", creationflags=flags,
            **handles,
        )
    if res.returncode >= 8:  # 0-7 успех, >=8 ошибка
        tail = (res.stdout or "").strip().splitlines()[-6:]
        return False, "robocopy code %d: %s" % (res.returncode, " | ".join(tail))
    return True, ""


def _measure(root: Path, legacy: bool = False, *, include_machine=False) -> tuple[int, int]:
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
            if not include_machine and Path(cur) == root and snap.machine_file(f):
                continue
            if f.lower() in {v.lower() for v in META_FILES} or f.lower().endswith(".lock"):
                continue
            try:
                n_bytes += (Path(cur) / f).stat().st_size
                n_files += 1
            except OSError:
                n_files += 1  # нечитаемый файл всё равно считаем — несовпадение вскроется
    return n_files, n_bytes


def _our_folder(folder):
    if not (folder / "projects").is_dir():
        return False
    man = _read_json(folder / MANIFEST_NAME)
    if snap.valid_header(man) and _man_time(man):
        return True
    # При оборванной повторной отправке осталась только отметка прежней выгрузки.
    import re

    return not (folder / MANIFEST_NAME).exists() and bool(
        re.fullmatch(
            r"Выгружено с компьютера .+ — \d{2}\.\d{2}\.\d{4} \d{2}:\d{2} \(v[\d.]+, файлов \d+\)",
            sync_info(str(folder)) or "",
        )
    )


def _problem(source, files):
    if not (source / "projects").is_dir() or not any(
        key.startswith("projects/") or (key == "projects.json" and _projects_of(source)) for key in files
    ):
        return "В копии нет базы проектов. Проверьте выбранную папку."
    from ..projects import _owners, ProjectsUnreadable

    registry = _read_json(source / "projects.json")
    if registry:
        try:
            _owners(registry)
        except ProjectsUnreadable:
            return "Реестр projects.json неоднозначен. Проверьте имена и папки объектов."
    if not registry or not all(isinstance(v, str) and v.strip() for v in registry.values()):
        return "Не удалось подтвердить реестр объектов projects.json. Откройте и проверьте исходную базу."
    from ..paths import slugify

    for name in registry.values():
        if not (source / "projects" / slugify(name)).is_dir():
            return f"Не найдена папка объекта «{name}». Проверьте реестр projects.json и комплектность базы."


def _permissions(source):
    """Режим следующего старта. Не загружаем настройки другой базы в процесс."""
    import yaml
    from ..config import Config
    from .local_ai import configured_local_only

    path = source / "config.yaml"
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError, yaml.YAMLError, RecursionError):
        raise snap.Incomplete(
            "Не удалось прочитать config.yaml. Проверьте настройки в исходной базе."
        ) from None
    if not isinstance(raw, dict) or not isinstance(raw.get("ai", {}), dict):
        raise snap.Incomplete("Проверьте раздел ИИ в config.yaml исходной базы.")
    cfg = Config(raw)
    return 0 if configured_local_only(cfg) else 2 if cfg.get("ai.allow_paid") is True else 1


def _policy_change(folder):
    local = _permissions(data_root())
    received = _permissions(folder)
    return {
        "cloud": received > 0 and local == 0,
        "paid": received == 2 and local < 2,
        "mode": (
            "только локальные модели",
            "облачные запросы без платного резерва",
            "облачные запросы с платным резервом",
        )[received],
    }


def _verify_destination(folder, stamp):
    if not folder.exists() or not any(folder.iterdir()):
        return
    try:
        man, files = _incoming(folder)
        if man != stamp[1] or files != stamp[2]:
            raise snap.Incomplete("Папка изменилась.")
    except (OSError, ValueError) as exc:
        raise snap.Incomplete(
            "Прежняя копия неполная или в папку добавили файлы. "
            "Чтобы ничего не потерять, укажите другую пустую папку."
        ) from exc


def _incoming(dpath):
    if not (dpath / MANIFEST_NAME).exists():
        raise snap.Incomplete(
            "В папке нет манифеста выгрузки. Проверьте путь и дождитесь завершения выгрузки."
        )
    snap.capture(dpath, inspect_only=True)
    man = _read_json(dpath / MANIFEST_NAME)
    if not snap.valid_header(man) or not _man_time(man):
        raise snap.Incomplete("Манифест выгрузки не читается. Повторите выгрузку на исходном компьютере.")
    # До 0.191 метка запуска и журнал входили в исходную опись, но не
    # должны заменять данные данного ПК. Сначала проверяем полную опись.
    old = man.get("schema") != 3
    n_files, n_bytes = _measure(dpath, include_machine=old)
    if (n_files, n_bytes) != (man["files"], man["bytes"]) and snap.counted_service_dirs(man):
        # Старые версии считали и служебные папки верхнего уровня.
        n_files, n_bytes = _measure(dpath, legacy=True, include_machine=True)
    if (n_files, n_bytes) != (man["files"], man["bytes"]):
        raise snap.Incomplete(
            f"Папка неполная или OneDrive ещё не досинхронизировал данные. "
            f"В ней {n_files} файлов ({n_bytes:,} байт), а выгружено "
            f"{man['files']} ({man['bytes']:,}). Дождитесь окончания копирования."
        )
    incoming = snap.capture(dpath, include_machine=old)
    snap.validate(man, incoming)
    if old:
        incoming = {name: value for name, value in incoming.items() if not snap.machine_file(name)}
    if reason := _problem(dpath, incoming):
        raise snap.Incomplete(reason)
    return man, incoming


def _local_state(root):
    """Метка текущей установки и ввод, который ещё не попал в ответы."""
    from ..pipeline.input_recovery import generation

    key = generation(root)
    history = root / "_answer_input"
    notes = snap.fingerprint(snap.capture(history)) if history.is_dir() else None
    marker = root / "Профиль.txt"
    identity = snap._hash(marker, marker.lstat()) if marker.exists() else None
    return key, notes, identity


def _preview_stamp(folder):
    root = data_root()
    return (
        root,
        _read_json(folder / MANIFEST_NAME),
        snap.capture(folder) if folder.exists() else None,
        snap.capture(root),
        _local_state(root),
    )


_open_profiles = ContextVar("transfer_open_profiles", default=frozenset())


@contextmanager
def application_lock(root):
    """Запуск и внешняя команда переноса не могут открыть один профиль одновременно."""
    from .filelock import LockBusy, file_lock

    marker = root.with_name(root.name + ".app.lock")
    if os.path.lexists(marker):
        snap._check(marker.lstat())
    key = root.resolve()
    if key in _open_profiles.get():
        raise snap.Incomplete("Профиль занят. Сначала завершите операцию с этой базой.")
    try:
        with file_lock(marker, timeout=0.25, what="профиль СтройРАГ"):
            token = _open_profiles.set(_open_profiles.get() | {key})
            try:
                yield
            finally:
                _open_profiles.reset(token)
    except LockBusy as exc:
        raise snap.Incomplete(
            "Профиль занят. Завершите перенос или откройте его из работающего СтройРАГ."
        ) from exc


def _guarded(operation, dest, force, expected, *, in_app=False):
    from .filelock import LockBusy, file_lock

    try:
        folder, reason = _normalize(dest)
        if folder is None:
            return False, reason
        root = data_root()
        marker = root.with_name(root.name + ".transfer.lock")
        if os.path.lexists(marker):
            snap._check(marker.lstat())
        if os.environ.get("STRRAG_REVIEW_PROJECT"):
            return False, "Перенос недоступен в проверочной копии. Откройте рабочий профиль."
        own = nullcontext() if in_app else application_lock(root)
        with own, file_lock(marker, timeout=1, what="перенос базы"):
            require_ready(root)
            if recovery.pending(folder):
                return False, "В этой папке приём базы не завершён. Используйте отдельную папку переноса."
            snap.check_path(root.with_name(root.name + BACKUPS_SUFFIX))
            if expected is not None and _preview_stamp(folder) != expected:
                return False, "Копия изменилась после просмотра. Проверьте её заново."
            ok, msg = operation(str(folder), force, expected)
            if ok and expected is not None and operation is _sync_out:
                from .transfer_session import remember
                msg += remember(root, folder, False)
            return ok, msg
    except (LockBusy, snap.Incomplete, paths.TransferPending) as exc:
        return False, str(exc)
    except (OSError, ValueError, RuntimeError) as exc:
        return False, f"Перенос не завершён ({type(exc).__name__}). Проверьте путь, место и доступ к файлам."


def _verified_copy(src, dst, expected):
    """Проверить и источник, и результат. В коде успеха robocopy нет сверки байтов."""
    import shutil

    try:
        if dst.exists():
            snap.capture(dst, inspect_only=True)
        else:
            dst.mkdir(parents=True, exist_ok=False)
        ok, reason = _robocopy(src, dst)
        if not ok:
            return False, reason
        if snap.capture(src) != expected:
            return False, "Источник изменился во время переноса"
        actual = snap.capture(dst)
        if actual != expected and actual.keys() == expected.keys():
            # robocopy пропускает файлы с тем же размером и временем. Повторяем
            # только эти записи, без принудительного копирования всей базы.
            for key, entry in expected.items():
                if entry == actual[key]:
                    continue
                source, target = src / key, dst / key
                if entry[0] != actual[key][0] or source.stat().st_mtime_ns != target.stat().st_mtime_ns:
                    return False, "После переноса содержимое файлов отличается"
                shutil.copy2(source, target)
            if snap.capture(src) != expected:
                return False, "Источник изменился при повторном копировании"
            actual = snap.capture(dst)
        if actual != expected:
            return False, "Копия не совпадает с исходной базой"
        return True, ""
    except snap.Incomplete as exc:
        return False, str(exc)
    except (OSError, ValueError, RuntimeError) as exc:
        return False, f"Не удалось скопировать и сверить базу ({type(exc).__name__})"


def sync_out(dest: str, force: bool = False, *, expected=None) -> tuple[bool, str]:
    return _guarded(_sync_out, dest, force, expected)


def _same_local(before, after):
    # При открытии пустого индекса Qdrant создаёт служебный meta.json.
    # SQLite может перенести журнал кэша в его основной файл.
    def stable(files):
        return {
            key: v
            for key, v in files.items()
            if not (
                (key == "qdrant/meta.json" and key not in before)
                or (
                    ("/" not in key or key.startswith("emb_cache/"))
                    and key.endswith((".sqlite", ".sqlite-wal", ".sqlite-shm"))
                )
            )
        }

    return stable(before) == stable(after)


def _sync_out(dest: str, force: bool, expected) -> tuple[bool, str]:
    """Выгрузить локальную базу в папку переноса. Возвращает (ok, сообщение).
    D-13: более новая выгрузка другого компьютера (которую этот ещё не забирал) без force не
    затирается — сообщение начинается с NEED_CONFIRM."""
    dpath, err = _normalize(dest)
    if dpath is None:
        return False, err
    src = data_root()
    if not (src / "projects").is_dir():
        return False, f"Локальная база не найдена: {src}"
    # ЗАЩИТА ОТ /MIR: пишем только в пустую/несуществующую папку либо в папку,
    # созданную нами ранее (наш штамп). Наличие чужого projects/ НЕ признак —
    # иначе случайно указанная личная папка была бы стёрта зеркалированием.
    if dpath.exists():
        snap.capture(dpath, inspect_only=True)
        ours = _our_folder(dpath)
        empty = not any(dpath.iterdir())
        if not ours and not empty:
            return False, (
                f"Папка {dpath} не пустая и не похожа на папку переноса "
                f"базы. Укажите пустую папку (например, добавьте к пути "
                f"\\{SUBDIR}) — иначе её содержимое было бы удалено."
            )
    snap.capture(src, inspect_only=True)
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
        files = snap.capture(src)
        if reason := _problem(src, files):
            return False, reason
        if expected is not None:
            if _local_state(src) != expected[4]:
                return False, "Профиль или незавершённый ввод изменился. Проверьте заново."
            current = snap.capture(dpath) if dpath.exists() else None
            if (
                src != expected[0]
                or current != expected[2]
                or not _same_local(expected[3], files)
                or _read_json(dpath / MANIFEST_NAME) != expected[1]
            ):
                return False, "Копия или локальная база изменилась после подтверждения. Проверьте заново."
        if dpath.exists() and any(dpath.iterdir()) and not _our_folder(dpath):
            return False, "Папка переноса изменилась. Укажите пустую папку."
        (dpath / MANIFEST_NAME).unlink(missing_ok=True)
        ok, err = _verified_copy(src, dpath, files)
        if not ok:
            return False, (
                f"Копирование не удалось ({err}). Выгрузка НЕ завершена. "
                "Не забирайте эту папку с другого компьютера. Повторите выгрузку."
            )
        from .. import __version__
        import uuid

        n_files = len(files)
        man = {
            "files": n_files,
            "bytes": sum(v[0] for v in files.values()),
            "version": __version__,
            "host": os.environ.get("COMPUTERNAME", "?"),
            "time": datetime.now().strftime("%d.%m.%Y %H:%M"),
            "id": uuid.uuid4().hex,
            "schema": 3,
            "content_sha256": snap.fingerprint(files),
        }
        snap.atomic_text(
            dpath / INFO_NAME,
            f"Выгружено с компьютера {man['host']} — {man['time']} (v{__version__}, файлов {n_files})\n",
        )
        # Манифест публикуем последним. До этого принимать папку нельзя.
        snap.atomic_text(dpath / MANIFEST_NAME, json.dumps(man, ensure_ascii=False))
        _write_last(man, files)
    finally:
        lock.close()
    return True, (
        f"База выгружена в {dpath}. Проверено файлов по содержимому — {n_files}. "
        "Если папка синхронизируется, дождитесь окончания синхронизации на обоих компьютерах."
    )


def _dated(base: Path):
    import re

    snap.check_path(base)
    dated = []
    for d in base.iterdir():
        match = re.fullmatch(r"(\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d)(?:_(\d{1,8}))?", d.name)
        if not match:
            continue
        try:
            snap.check_path(d)
            when = datetime.strptime(match[1], "%Y-%m-%d_%H-%M-%S")
        except (ValueError, OSError):
            continue
        if (
            (d / "projects").is_dir()
            or (d / "qdrant").is_dir()
            or (_read_json(d / LAST_NAME) or {}).get("backup_digest")
        ):
            dated.append((when, int(match[2] or 1), d))
    return [entry[2] for entry in sorted(dated)]


def _backup_dir() -> Path:
    """Последняя страховочная копия (D-13: копии — в папках с датой внутри <данные>.backups;
    нет ни одной — прежняя единственная папка <данные>.backup)."""
    root = profile_location()
    base = root.parent / (root.name + BACKUPS_SUFFIX)
    try:
        dated = _dated(base)
    except (OSError, ValueError):
        dated = []
    return dated[-1] if dated else root.parent / (root.name + BACKUP_SUFFIX)


def sync_in(dest: str, force: bool = False, *, expected=None) -> tuple[bool, str]:
    return _guarded(_sync_in, dest, force, expected)


def _sync_in(dest: str, force: bool, expected, *, before_install=None) -> tuple[bool, str]:
    """Заменить локальную базу копией из папки переноса. Возвращает (ok, сообщение).
    D-13: если пропадут объекты или локальные изменения после последнего переноса — без force
    отказ (сообщение начинается с NEED_CONFIRM и перечисляет, что придёт и что пропадёт)."""
    dpath, err = _normalize(dest)
    if dpath is None:
        return False, err
    man, incoming = _incoming(dpath)
    if expected is not None and (data_root(), man, incoming) != expected[:3]:
        return False, "Выбранная копия изменилась. Проверьте заново."
    snap.capture(data_root(), inspect_only=True)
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
    root = data_root()
    previous = snap.capture(root)
    if expected is not None and not _same_local(expected[3], previous):
        return False, "Локальная база изменилась после подтверждения. Проверьте заново."
    prior = _backup_dir()
    if previous == incoming and prior.parent == root.with_name(root.name + BACKUPS_SUFFIX):
        if _read_json(dpath / MANIFEST_NAME) != man or snap.capture(dpath) != incoming:
            return False, "Копия изменилась после просмотра. Проверьте её заново."
        _write_last(man, incoming)
        note = ""
        if expected is not None:
            from .transfer_session import remember
            note = remember(root, dpath, True)
        return True, (
            f"Файлы уже совпадают. Данные и незавершённый ввод не менялись. "
            f"Прежняя страховочная копия сохранена в {prior}. " + (_LEGACY_NOTICE if snap.legacy(man) else "") + note
        )
    short = _backup_space_problem()
    if short:
        return False, short
    bdir = _new_backup_dir()
    snap.check_path(bdir)
    bdir.mkdir(parents=True, exist_ok=False)
    ok, err = _verified_copy(root, bdir, previous)
    if not ok:
        import shutil

        shutil.rmtree(bdir, ignore_errors=True)
        return False, (
            f"Не удалось сделать страховочную копию ({err}). Перенос отменён, локальная база не тронута."
        )
    result = _install_snapshot(root, dpath, man, incoming, bdir, previous, expected, before_install)
    if not result[0] and prior.is_dir() and not recovery.pending(root):
        # Убираем лишь новый дубликат после отказа или успешного отката.
        # Если данные изменились либо откат не доказан, сохраняем обе копии.
        import shutil

        try:
            if snap.capture(root) == previous and snap.capture(bdir) == previous:
                shutil.rmtree(bdir, ignore_errors=True)
        except (ValueError, OSError):
            pass
    return result


def _install_snapshot(root, dpath, man, incoming, bdir, previous, expected, before_install):
    from ..pipeline.input_recovery import generation, new_generation

    record = None
    try:
        if (
            snap.capture(bdir) != previous
            or _read_json(dpath / MANIFEST_NAME) != man
            or snap.capture(dpath) != incoming
            or snap.capture(root) != previous
            or (expected is not None and _local_state(root) != expected[4])
        ):
            return False, "Копия или локальная база изменилась до замены. Проверьте заново."
        previous_generation = generation(root)
        record = recovery.begin(root, bdir, previous, previous_generation)
        if expected is not None:
            from .transfer_session import protect_received_settings

            protect_received_settings(root, dpath)
        if before_install:
            before_install()
        new_generation(root)
        next_generation = generation(root)
        if next_generation == previous_generation:
            raise snap.Incomplete("Не удалось отделить ввод до переноса. База не заменена.")
    except (OSError, ValueError) as exc:
        if record:
            recovery.finish(root, record, restored=True, started=False)
        return False, str(exc) if isinstance(exc, snap.Incomplete) else "Не удалось подготовить страховку и ввод. Перенос отменён."
    try:
        if snap.capture(root) != previous:
            raise snap.Incomplete("Локальная база изменилась")
    except (KeyboardInterrupt, ValueError, OSError):
        try:
            recovery.finish(root, record, restored=True, started=False)
        except (OSError, ValueError):
            return (
                False,
                f"Записи сохранены. Проверьте привязку ввода. Страховочная копия находится в {bdir}.",
            )
        return False, "Локальная база могла измениться. Замена отменена. Проверьте данные заново."
    try:
        ok, err = _verified_copy(dpath, root, incoming)
        if ok and _read_json(dpath / MANIFEST_NAME) != man:
            ok, err = False, "За время переноса изменился манифест"
    except KeyboardInterrupt:
        ok, err = False, "Перенос прерван"
    if not ok:
        try:
            if snap.capture(bdir) != previous:
                raise snap.Incomplete
            r_ok, r_err = _verified_copy(bdir, root, previous)
        except (KeyboardInterrupt, OSError, ValueError):
            r_ok, r_err = False, "не удалось подтвердить содержимое страховочной копии"
        if r_ok:
            try:
                recovery.finish(root, record, restored=True)
            except (OSError, ValueError):
                return False, (
                    "Прежние файлы восстановлены. Привязка ввода или настройки не подтверждены. "
                    "Повторите запуск рабочим ярлыком."
                )
            return False, (
                f"Получение копии прервано ({err}) — локальная "
                f"база АВТОМАТИЧЕСКИ ВОССТАНОВЛЕНА из страховочной "
                f"копии. Проверьте выбранную папку и повторите."
            )
        return False, (
            f"Копирование сорвалось ({err}), и откат тоже ({r_err}). "
            f"Страховочная копия лежит в {bdir} — не удаляйте её и "
            f"повторите запуск рабочим ярлыком для восстановления."
        )
    warning = ""
    try:
        _store_last(root, man, incoming)
        if expected is not None:
            from .transfer_session import remember
            warning = remember(root, dpath, True)
        recovery.finish(root, record, installed=incoming, next_generation=next_generation)
    except (OSError, ValueError):
        return False, (
            f"Завершить сверку не удалось. Не используйте новую базу. Страховочная копия в {bdir}. "
            "Запустите программу прежним ярлыком для восстановления."
        )
    _prune_backups(keep_dir=bdir)
    extra = (" " + _LEGACY_NOTICE) if snap.legacy(man) else ""
    extra += warning
    from .. import __version__

    if str(man.get("version", "")) not in ("", __version__):
        extra += (
            f" Выгрузка создана в версии {man.get('version')}. Здесь установлена "
            f"{__version__}. Для переноса используйте одинаковые версии на обоих компьютерах."
        )
    return True, (
        f"Локальная база заменена копией из {dpath} "
        f"(выгружал {man.get('host', '?')} {man.get('time', '')}). "
        f"Страховочная копия прежней базы: {bdir}.{extra}"
    )


# ───────────── D-13 (v0.62): не затирать более новое, показывать, что пропадёт ─────────────
NEED_CONFIRM = "НУЖНО ПОДТВЕРЖДЕНИЕ: "
BACKUPS_SUFFIX = ".backups"
KEEP_BACKUPS = 1  # доработка по проверке: одна копия (каждая — полная копия базы, место на диске)
BACKUP_RESERVE = 2 * 1024**3


def _read_json(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


_LEGACY_NOTICE = (
    "В старой копии нет контрольных сумм. При выгрузке записаны только количество файлов "
    "и общий размер. Проверьте происхождение и содержимое копии."
)


def _store_last(root, man, files):
    dest = root / LAST_NAME
    text = json.dumps(dict(man, project_files=snap.project_files(files)), ensure_ascii=False)
    snap.atomic_text(dest, text)
    if dest.read_bytes() != text.encode("utf8"):
        raise OSError("Не удалось проверить метку получения")


def _write_last(man: dict, files) -> None:
    try:
        _store_last(data_root(), man, files)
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
    return (
        f"в папке переноса лежит выгрузка компьютера {host} от {man.get('time', '?')}"
        + (" (время позже текущего)" if future else "")
        + ", которую этот компьютер ещё не забирал. Если выгрузить сейчас, её данные пропадут. "
        "Сначала заберите её («база из облака»), если на том компьютере была работа."
    )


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


def sync_in_preview(dest: str, *, stamp=None) -> dict:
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
    local_files = stamp[3] if stamp else snap.capture(data_root())
    other_files = stamp[2] if stamp else (snap.capture(dpath) if dpath.exists() else {})
    if last and isinstance(last.get("project_files"), dict):
        previous = last["project_files"]
        current = snap.project_files(local_files)
        for name in sorted(previous.keys() | current.keys()):
            if not name.startswith("projects/") or ".." in Path(name).parts:
                if len(changes) < 6:
                    changes.append("повреждена запись о прошлом переносе")
                continue
            if current.get(name) != previous.get(name) and len(changes) < 6:
                rel = str(Path(name).relative_to("projects"))
                if not any(item.startswith(rel + " (") for item in changes):
                    changes.append(rel)
    own_lost, own_repl = _own_files_diff(dpath, local_files, other_files)
    lines = [
        f"Придёт: выгрузка компьютера {man.get('host', '?')} от {man.get('time', '?')} "
        f"(v{man.get('version', '?')}, файлов {man.get('files', '?')}); объекты: "
        + (", ".join(cloud) or "—")
        + "."
    ]
    if man and snap.legacy(man):
        lines.append(_LEGACY_NOTICE)
    if new:
        lines.append("Новые объекты: " + ", ".join(new) + ".")
    if lost:
        lines.append("ПРОПАДУТ объекты, которых нет в получаемой копии: " + ", ".join(lost) + ".")
    if changes:
        lines.append(
            "ПРОПАДУТ изменения на этом компьютере после последнего переноса: " + "; ".join(changes) + "."
        )
    if own_lost:  # перепроверка R-E-16: собственные файлы каталога данных (настройки, справочник, выгрузки)
        lines.append("ПРОПАДУТ (их нет в получаемой копии): " + "; ".join(own_lost) + ".")
    if own_repl:
        lines.append("Будут заменены облачными: " + "; ".join(own_repl) + ".")
    from ..pipeline.input_recovery import has_input

    try:
        pending = has_input(data_root())
    except (OSError, ValueError):
        pending = True
    if pending:
        lines.append(
            "Проверьте незавершённый ввод в «Ответах». Аварийные копии останутся "
            "на этом компьютере отдельно от новой базы и не появятся в её карточках. "
            "До замены откройте нужную копию и нажмите «Сохранить правку»."
        )
    if lost or changes or own_lost or own_repl:
        lines.append("Прежняя база сохранится в страховочной копии (папка с датой рядом с каталогом данных).")
    return {
        "text": "\n".join(lines),
        "lost": lost,
        "new": new,
        "changes": changes,
        "own_lost": own_lost,
        "own_replaced": own_repl,
        "needs_confirm": bool(lost or changes or own_lost or own_repl or pending),
    }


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
    Удаляем только свои проверенные снимки. Старые копии без контрольной суммы сохраняем."""
    import shutil

    root = data_root()
    base = root.parent / (root.name + BACKUPS_SUFFIX)
    try:
        dated = _dated(base)
    except (OSError, ValueError):
        return
    if keep_dir is not None:
        dated = [d for d in dated if d != keep_dir] + [keep_dir]
    for d in dated[:-keep] if keep > 0 else []:
        marker = (_read_json(d / LAST_NAME) or {}).get("backup_digest")
        try:
            if marker and snap.fingerprint(snap.capture(d)) == marker:
                shutil.rmtree(d, ignore_errors=True)
        except (ValueError, OSError):
            continue
    legacy = root.parent / (root.name + BACKUP_SUFFIX)
    try:
        snap.check_path(legacy)
    except (ValueError, OSError):
        return
    if keep_dir is not None and (legacy / "projects").is_dir():
        try:
            if list(legacy.iterdir()) == [legacy / "projects"]:
                (legacy / "projects").rmdir()
                legacy.rmdir()
        except OSError:
            pass


def _service_dirs(base: Path) -> list[str]:
    """Служебные папки верхнего уровня каталога данных: имя начинается с «_» (_trash — удалённые объекты,
    _проверка_*, _wt_* — проверки и копии кода). Программе для работы не нужны: не переносятся, не входят в
    страховочную копию, /MIR их не удаляет."""
    import stat
    return [str(d) for d in base.iterdir() if d.name.startswith("_") and stat.S_ISDIR(d.lstat().st_mode)]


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
    gb = 1024**3
    old = _backup_dir()
    hint = f" Прежнюю страховочную копию можно удалить вручную: {old}." if old.is_dir() else ""
    return (
        f"Мало места на диске для страховочной копии: нужно {need / gb:.1f} ГБ (копия базы {size / gb:.1f} ГБ "
        f"+ запас 2 ГБ), свободно {free / gb:.1f} ГБ. Освободите место и повторите — локальная база не тронута."
        + hint
    )


# собственные файлы каталога данных (вне projects/ и базы), которые «Забрать» заменит или удалит (R-E-16)
_OWN_LABELS = {
    "config.yaml": "настройки программы",
    "normatives_user.yaml": "свой справочник нормативов",
    "exports": "выгрузки объектов",
    ".env": "ключи ИИ",
    "graph": "граф связей",
    "memory": "память",
}
_NOT_OWN = {"projects", "projects.json", "qdrant", "emb_cache", "session.pid", "provider_health.json"}


def _own_files_diff(dpath: Path, local_files=None, other_files=None) -> tuple[list[str], list[str]]:
    """(пропадут, будут заменены) — файлы и папки верхнего уровня каталога данных, кроме базы, проектов, служебных
    «_*», журналов и кэшей: что «Забрать» (/MIR) удалит (нет в облаке) или заменит (в облаке другой)."""

    def entries(files):
        out = {}
        for name, value in files.items():
            n, sep, rel = name.partition("/")
            if n in _NOT_OWN or n.endswith((".log", ".tmp", ".sqlite", ".sqlite-wal", ".sqlite-shm")):
                continue
            out.setdefault(n + "\\" if sep else n, {})[rel] = value
        return out

    loc = entries(snap.capture(data_root()) if local_files is None else local_files)
    cl = entries(snap.capture(dpath) if other_files is None else other_files)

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
    if args == ["recover"]:
        try:
            ok, text = recovery.recover(profile_location(), _ask)
        except (KeyboardInterrupt, EOFError):
            print("Восстановление прервано. Проверьте прежнюю копию и повторите запуск.")
            return 2
        print(text)
        return 0 if ok else 1
    if not args or len(args) > 2 or args[0] not in ("out", "in"):
        print("Использование: python -m pmoos.core.transfer out|in [папка] или python -m pmoos.core.transfer recover")
        return 1
    dest = args[1] if len(args) > 1 else default_dest()
    try:
        require_ready(profile_location())
        if not dest:
            dest = input("Укажите полный путь к папке переноса (Enter — отмена): ")
        dest = dest.strip().strip('"')
        if not dest:
            print("Перенос отменён.")
            return 2
        dpath, err = _normalize(dest)
        if dpath is None:
            print(err)
            return 1
        root = data_root()
        print(f"Локальные данные: {root}\nПапка переноса: {dpath}")
        if args[0] == "out":
            if dpath.exists() and any(dpath.iterdir()) and not _our_folder(dpath):
                print("Укажите пустую папку или папку предыдущей выгрузки СтройРАГ.")
                return 1
            stamp = _preview_stamp(dpath)
            if stamp[1] and snap.legacy(stamp[1]):
                print(_LEGACY_NOTICE)
            _verify_destination(dpath, stamp)
            if reason := _problem(root, stamp[3]):
                print(reason)
                return 1
            if warn := sync_out_check(str(dpath)):
                print("ВНИМАНИЕ: " + warn)
            elif stamp[1]:
                print(f"Предыдущую копию создал {stamp[1].get('host')} {stamp[1].get('time')}.")
            source = root
            prompt = "Выгрузить локальную базу и заменить содержимое папки переноса?"
            operation = sync_out
        else:
            man, files = _incoming(dpath)
            stamp = (root, man, files, snap.capture(root), _local_state(root))
            print(sync_in_preview(str(dpath), stamp=stamp)["text"])
            source = dpath
            policy = _policy_change(dpath)
            print("Режим ИИ после запуска — " + policy["mode"])
            if policy["cloud"] and not _ask("Разрешить передачу фрагментов облачной модели?"):
                return 2
            if policy["paid"] and not _ask("Разрешить платные запросы?"):
                return 2
            prompt = "Заменить локальную базу проверенной копией?"
            operation = sync_in
        print(
            "В копию входят данные объектов и сохранённые документы корректировки. "
            "Используйте личную папку, доступную только вам."
        )
        if (source / ".env").exists():
            print("ВНИМАНИЕ! В копию входят настройки доступа из .env.")
        if not _ask(prompt):
            print("Перенос отменён. Обе базы сохранены без изменений.")
            return 2
        ok, msg = operation(str(dpath), force=True, expected=stamp)
        print(msg)
        return 0 if ok else 1
    except (KeyboardInterrupt, EOFError):
        print("Перенос прерван. Перед повтором проверьте копии.")
        return 2
    except (snap.Incomplete, paths.TransferPending) as exc:
        print(str(exc))
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Не удалось выполнить перенос ({type(exc).__name__}). Проверьте путь и доступ к файлам.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
