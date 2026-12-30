"""Реестр проектов: сопоставление человекочитаемого имени и каталога.

Имена проектов хранятся в data_dir/projects.json как {slug: original_name}.
Сами файлы ПД не сохраняются (требование пользователя) — в каталоге проекта
лежат только карта разделов, версии, граф, ответы и RAG-метаданные.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from .core.filelock import file_lock
from .paths import check_directory, data_root, project_slug, projects_registry, slugify, valid_component


class ProjectsUnreadable(RuntimeError):
    """projects.json есть, но не прочитан — записывать поверх него нельзя (пропали бы имена остальных объектов)."""


@contextmanager
def _projects_lock():
    # Сначала восстанавливаем журнал, пока папка и имя прежнего владельца на месте.
    # Порядок всегда один и тот же. Оба замка допускают повторный вход из своего потока
    # (удаление вызывает forget_project и открывает Qdrant).
    from .index.safe_reindex import recover_pending, switch_lock
    with switch_lock():
        recover_pending()
        with file_lock(data_root() / "projects.json.lock", what="список объектов"):
            yield


def _key(slug: str) -> str:
    return slug.rstrip(". ").casefold()


def _owners(data: dict[str, str]) -> dict[str, str]:
    result = {}
    for slug, owner in data.items():
        if not isinstance(owner, str) or not owner.strip():
            raise ProjectsUnreadable("в списке объектов есть неверная запись — проверьте projects.json")
        for key in (_key(slug), _key(slugify(owner))):
            if key in result and result[key] != owner:
                raise ProjectsUnreadable(
                    f"объекты «{result[key]}» и «{owner}» используют одну папку — нужна сверка projects.json")
            result[key] = owner
    return result


# Последний проверенный реестр ускоряет частые project_paths и доступен при временной
# блокировке чтения без изменения файла. Регистрация всегда перечитывает реестр под замком.
_OWNER_SNAPSHOT: tuple[tuple, dict[str, str]] = ((), {})


def _signature(path: Path, info: os.stat_result) -> tuple:
    return path, info.st_ino, info.st_mtime_ns, info.st_size


def _conflict(name: str, owner: str):
    raise ValueError(f"объект «{name}» использует ту же папку, что и «{owner}». "
                     "Выберите другое название. Для длинного имени измените первые 120 символов.")


def check_project_owner(name: str, slug: str) -> None:
    """Запрос по иному имени не должен открыть файлы владельца, даже в обход создания объекта."""
    global _OWNER_SNAPSHOT
    path = projects_registry()
    try:
        signature = _signature(path, path.stat())
    except FileNotFoundError:
        owner = None
    else:
        cached, owners = _OWNER_SNAPSHOT
        if cached != signature:
            owners = _owners(_read(strict=True))
            _OWNER_SNAPSHOT = signature, owners
        owner = owners.get(_key(slug))
    if owner is None:
        # Реестр мог пропасть при переносе. Оригинальное название обычно сохранилось в описи.
        folder = path.parent / "projects" / slug
        if (folder / "inventory.json").is_file():
            owner = _folder_owner(folder)
    if owner is not None and owner != name.strip():
        _conflict(name, owner)


def _read(strict: bool = False) -> dict[str, str]:
    """Список объектов {папка: название}. Круг 3 (R2-03): чтение с повторами — в миг замены файла Windows отвечает
    читателю отказом. strict=True — для путей «прочитать — изменить — записать» (создание, удаление объекта): файл
    есть, но не читается — ProjectsUnreadable вместо пустого списка. Раньше в таком случае файл перезаписывался одним
    объектом: объект без inventory.json получал имя своей папки («Объект: №5/2» → «Объект__№5_2»), а пустой, ещё не
    наполненный объект исчезал из списка."""
    import time
    p = projects_registry()
    last: Exception | None = None
    for _ in range(5):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("в файле не словарь")
            return d
        except FileNotFoundError:
            return {}
        except Exception as e:  # noqa: BLE001 — занят, обрезан или испорчен
            last = e
            time.sleep(0.1)
    if strict:
        raise ProjectsUnreadable(
            f"список объектов не прочитан ({type(last).__name__}) — изменение не записано, чтобы не стереть названия "
            f"остальных объектов. Повторите через несколько секунд; если повторяется — файл {p} повреждён: удалите "
            f"его, список восстановится по папкам объектов")
    return {}


def _write(data: dict[str, str]) -> None:
    """Запись через временный файл с повторами замены (круг 3, R2-03): обрыв записи не оставит список обрезанным."""
    global _OWNER_SNAPSHOT
    import threading
    import time
    p = projects_registry()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # У служебного файла после os.replace останется тот же идентификатор.
        snapshot = _signature(p, tmp.stat()), _owners(data)
        for i in range(10):
            try:
                os.replace(tmp, p)
                _OWNER_SNAPSHOT = snapshot
                break
            except PermissionError as e:
                if i == 9:
                    raise RuntimeError("список объектов не сохранён: файл projects.json занят другой программой — "
                                       "повторите через несколько секунд") from e
                time.sleep(0.15)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _folders() -> dict[str, Path]:
    root = data_root() / "projects"
    check_directory(root)
    if not root.exists():
        return {}
    result = {}
    for entry in root.iterdir():
        key = _key(entry.name)
        if key in result:
            _conflict(entry.name, result[key].name)
        result[key] = entry
    return result


def _folder_owner(folder: Path) -> str | None:
    """Если реестр утрачен, прежнее имя объекта может сохраниться в описи."""
    check_directory(folder)
    try:
        inv = json.loads((folder / "inventory.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise ProjectsUnreadable(f"не удалось проверить владельца папки «{folder.name}» по inventory.json") from e
    if not isinstance(inv, dict):
        raise ProjectsUnreadable(f"ошибка в описи объекта «{folder.name}»")
    return str(inv["project"]).strip() if inv.get("project") else None


def _check_owner(name: str, data: dict[str, str]) -> bool:
    """Проверка под замком реестра. True, если объект уже известен по списку или каталогу."""
    slug = project_slug(name)
    owner = _owners(data).get(_key(slug))
    if owner is not None and owner != name:
        _conflict(name, owner)
    folder = _folders().get(_key(slug))
    if folder is not None:
        check_directory(folder)
        if owner is None:
            # Опрос вкладки после удаления заново создаёт пустую папку. Это
            # ещё не объект и не доказательство принадлежности старой базы.
            if folder.name == slug and _is_ghost_dir(folder):
                return False
            actual = _folder_owner(folder) or folder.name
            if actual != name or folder.name != slug:
                _conflict(name, actual)
    elif _dir_nocreate(name).exists():  # короткое имя Windows (8.3)
        _conflict(name, str(_dir_nocreate(name).resolve().name))
    return owner is not None or folder is not None


def _register(name: str, *, protect_leftovers: bool = False) -> bool:
    data = _read(strict=True)
    known = _check_owner(name, data)
    slug = project_slug(name)
    if data.get(slug) == name:
        return False
    if not known:
        for existing in _collection_slugs():
            if _key(existing) == _key(slug) and existing != slug:
                _conflict(name, existing)
        if protect_leftovers and collection_listed(name):
            # Даже при обрыве сразу после записи реестра поиск не должен
            # получить доступ к документам прежнего объекта.
            _set_leftover_flag(name, True)
            if leftover_state(name) != "active":
                raise RuntimeError("не удалось закрыть доступ к прежней базе поиска — выберите другое имя объекта")
    data[slug] = name
    _write(data)
    return not known


def register_project(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return ""
    with _projects_lock():
        _register(name)
    return name


def create_project(name: str) -> str:
    """Регистрация и проверка остатков выполняются вместе, чтобы не удалить базу соседнего запроса."""
    name = name.strip()
    with _projects_lock():
        return drop_leftover_collection(name) if _register(name, protect_leftovers=True) else ""


_GHOST_FILES = {"versions.json", "leftover_collection.flag"}


def _is_ghost_dir(d) -> bool:
    """Папка-«призрак»: создана автоматически (paths.project_dir делает mkdir
    при любом чтении состояния — опрос вкладок каждые 2,5 с) уже ПОСЛЕ
    удаления объекта. В ней нет ничего, кроме служебной versions.json /
    пустых подпапок. 07.09.2026: «не работает удаление объекта» — объект
    уезжал в _trash, а через секунду «воскресал» пустым из такого призрака."""
    for p in d.rglob("*"):
        if p.is_file() and p.name not in _GHOST_FILES:
            return False
    return True


def list_projects(*, cleanup: bool = True) -> list[str]:
    """Имена проектов: из реестра + досканируем каталог projects/ (на всякий случай).
    Незарегистрированные папки-призраки (см. _is_ghost_dir) не показываются и
    подчищаются. Для проверки перед переносом cleanup=False оставляет их на месте."""
    with _projects_lock():
        return _list_projects(cleanup=cleanup)


def _list_projects(*, cleanup: bool = True) -> list[str]:
    try:
        data, readable = _read(strict=True), True
    except ProjectsUnreadable:
        # круг 3 (R2-03): список не прочитан — папки «призраков» не чистим: среди них пустые, ещё не наполненные объекты
        data, readable = {}, False
    known_slugs = _owners(data)
    names = set(data.values())
    for key, d in _folders().items():
        if key in known_slugs or not d.is_dir():
            continue
        check_directory(d)
        if readable and _is_ghost_dir(d):
            if cleanup:
                shutil.rmtree(d, ignore_errors=True)
            continue
        try:
            real = _folder_owner(d) or d.name
        except ProjectsUnreadable:
            real = d.name
        names.add(real if slugify(real) == d.name else d.name)
    return sorted(names)


def forget_project(name: str) -> None:
    with _projects_lock():
        data = _read(strict=True)
        _check_owner(name, data)
        data.pop(project_slug(name), None)
        _write(data)


# ─────────── удалить / экспорт / импорт объекта (v0.48, ТЗ) ───────────
_SKIP_DIRS = {"tmp_uploads", "__pycache__"}


def _dir_nocreate(name: str):
    """Путь каталога проекта БЕЗ создания (paths.project_dir создаёт папку —
    из-за этого проверка «существует ли» всегда была истинной)."""
    return data_root() / "projects" / project_slug(name)


def delete_project(name: str) -> dict:
    """«Удалить объект»: папка проекта переносится в _trash (не стирается —
    можно вернуть вручную), коллекция Qdrant удаляется, из реестра — вон."""
    with _projects_lock():
        _check_owner(name, _read(strict=True))
        return _delete_project(name)


def _delete_project(name: str) -> dict:
    from datetime import datetime
    d = _dir_nocreate(name)
    trashed = ""
    if d.exists():
        trash = data_root() / "_trash"
        trash.mkdir(parents=True, exist_ok=True)
        dst = trash / f"{d.name}_{datetime.now():%Y%m%d_%H%M%S_%f}"
        d.rename(dst)
        trashed = str(dst)
    try:
        forget_project(name)
    except Exception:
        # Ошибка реестра не должна оставлять объект без его папки и поисковой базы.
        if trashed:
            dst.rename(d)
        raise
    db_warn = ""
    try:
        from .index.vectorstore import VectorStore
        from .config import load_config
        store = VectorStore(load_config(), dim=1024)
        try:
            store.drop_collection(name)
        finally:
            store.close()
    except Exception as e:  # noqa: BLE001 — базы могло и не быть
        # v0.62, D-14: «базы нет» и «база занята» — разные вещи; занята — данные поиска остались, сказать об этом
        if collection_listed(name):
            db_warn = (f"данные поиска объекта не удалены — база занята ({_busy_why(e)}). Повторите после окончания: "
                       f"при создании объекта «{name}» старые данные поиска удалятся сами")
    if not db_warn and collection_listed(name):
        db_warn = (f"данные поиска объекта не удалены — повторите после окончания индексации, поиска ответов или "
                   f"генерации: при создании объекта «{name}» старые данные поиска удалятся сами")
    # пока шло удаление, опрос интерфейса мог пересоздать пустую папку —
    # подчищаем призрак сразу (и list_projects его тоже не покажет)
    if d.exists() and _is_ghost_dir(d):
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "trashed": trashed} | ({"warning": db_warn} if db_warn else {})


def export_project(name: str, out_dir=None):
    """«Экспорт объекта» → zip с данными проекта (без временных исходников
    tmp_uploads; RAG-база переносится отдельно кнопками «база в/из облака»)."""
    # Архив должен включать поиск и реестр одной и той же редакции.
    with _projects_lock():
        return _export_project(name, out_dir)


def _export_project(name: str, out_dir):
    from datetime import datetime
    from .paths import project_dir
    from .ingest.remark_files import versions
    d = project_dir(name)
    out_dir = Path(out_dir) if out_dir else (data_root() / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"ОБЪЕКТ_{slugify(name)}_{datetime.now():%Y%m%d_%H%M%S_%f}.zip"
    # ZIP хранит время с шагом в две секунды. За это время могли смениться
    # несколько ведомостей, в том числе с разными именами.
    meta = {"project": name}
    forms = versions(d / "remarks")
    if forms:
        meta["remarks_order"] = [[f.name, f.stat().st_mtime_ns] for f in forms]
    with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_project.json", json.dumps(meta, ensure_ascii=False))
        for p in sorted(d.rglob("*")):
            if p.is_dir() or any(part in _SKIP_DIRS for part in p.relative_to(d).parts):
                continue
            zf.write(p, str(p.relative_to(d)).replace("\\", "/"))
    return out


class RemarkChoiceRequired(ValueError):
    """Двухсекундная дата старого ZIP не различает последние ведомости."""

    def __init__(self, choices):
        super().__init__("Выберите действующую ведомость из архива.")
        self.choices = choices


def _restore_remarks(stage, order, zip_dates, choice):
    """Вернуть порядок выбора файла, не используя имена из метаданных как пути."""
    from datetime import datetime
    from .ingest.remark_files import versions
    folder = stage / "remarks"
    files = versions(folder)
    if order is None:
        # У старого архива нет подтверждения, какая из последних ведомостей
        # действовала. Привязка старых ответов тоже не доказывает её приоритет.
        dates = {}
        for path in files:
            stamp = zip_dates.get(path.name)
            if stamp:
                try:
                    dates[path] = datetime(*stamp).timestamp()
                except (ValueError, OSError, OverflowError):
                    continue
        if len(files) > 1:
            latest = max(dates.values(), default=0)
            ties = [f for f in files if dates.get(f) == latest] if len(dates) == len(files) else files
            if len(ties) > 1:
                options = sorted(f.name for f in ties)
                if choice not in options:
                    raise RemarkChoiceRequired(options)
                chosen = next(f for f in ties if f.name == choice)
                # Не ставим время в будущем относительно архива.
                for f in ties:
                    dates[f] = latest if f == chosen else latest-2
        for path, seconds in dates.items():
            os.utime(path, (seconds, seconds))
        if len(files) > 1 and versions(folder)[0] != max(dates, key=dates.get):
            raise ValueError("Не удалось восстановить текущую ведомость из архива.")
        return
    error = "Не удалось восстановить порядок ведомостей. Проверьте архив объекта."
    if not isinstance(order, list) or not all(
            isinstance(row, list) and len(row) == 2 and isinstance(row[0], str)
            and type(row[1]) is int and 0 <= row[1] < 2**63 for row in order):
        raise ValueError(error)
    names = [row[0] for row in order]
    times = dict(order)
    if len(times) != len(names) or set(times) != {p.name for p in files}:
        raise ValueError(error)
    for path in files:
        os.utime(path, ns=(path.stat().st_atime_ns, times[path.name]))
    if [p.name for p in versions(folder)] != names:
        # Например, перенос с наносекундной ФС на NTFS. Сохраняем приоритет
        # исходной редакции даже при округлении времени в новом хранилище.
        latest = max(times.values())
        by_name = {p.name: p for p in files}
        for i, name in enumerate(names):
            path = by_name[name]
            latest = min(latest, times[name])
            os.utime(path, ns=(path.stat().st_atime_ns, latest))
            latest -= 2_000_000_000
        if [p.name for p in versions(folder)] != names:
            raise ValueError(error)


def _unpack_project(zip_path, stage: Path, name: str | None, remark_choice=None):
    """Распаковка в отдельную пустую папку. Ни один файл существующего объекта не открывается для записи."""
    seen = set()
    zip_dates = {}
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            path = member.filename.replace("\\", "/")
            parts = path.removesuffix("/").split("/")
            if not all(valid_component(part) for part in parts) or path.casefold() in seen:
                raise ValueError(f"недопустимое или повторяющееся имя в архиве объекта «{path}»")
            seen.add(path.casefold())
            if member.is_dir():
                continue
            dest = stage.joinpath(*parts)
            if len(parts) == 2 and parts[0] == "remarks":
                zip_dates[parts[1]] = member.date_time
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, dest.open("xb") as dst:
                shutil.copyfileobj(src, dst)

    def metadata(filename: str) -> dict | None:
        p = stage / filename
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
        except ValueError as e:
            raise ValueError(f"не удалось прочитать файл {filename} в архиве объекта") from e
        if not isinstance(data, dict):
            raise ValueError(f"неверный формат файла {filename} в архиве объекта")
        return data

    meta = metadata("_project.json")
    inventory = metadata("inventory.json")
    if meta is None and inventory is None:
        raise ValueError("в архиве нет описания объекта — выберите ZIP, сохранённый кнопкой «Экспорт»")
    base = name or (meta or {}).get("project") or (inventory or {}).get("project")
    _restore_remarks(stage, (meta or {}).get("remarks_order"), zip_dates, remark_choice)
    project_slug(base)  # проверяем исходное название до подбора свободного имени
    (stage / "_project.json").unlink(missing_ok=True)
    owners = {item["project"] for item in (meta, inventory) if item and isinstance(item.get("project"), str)
              and item["project"]}
    return base.strip(), inventory, next(iter(owners)) if len(owners) == 1 else None


def _collection_slugs() -> set[str]:
    root = data_root() / "qdrant" / "collection"
    if not root.is_dir():
        return set()
    return {p.name[6:] for p in root.iterdir() if p.name.startswith("pmoos_")}


def _import_name(base: str, data: dict[str, str]) -> str:
    """Имя должно быть свободно и в реестре (даже без папки), и на диске (даже без реестра)."""
    used = set(_owners(data)) | set(_folders())
    # Совпадение имени исходного объекта с ранее перенесённой базой штатно.
    # Новому имени с суффиксом нельзя подхватывать чужую базу.
    used.update(_key(s) for s in _collection_slugs() if s != slugify(base))
    for i in range(len(used) + 2):
        suffix = "" if not i else (" (импорт)" if i == 1 else f" (импорт {i})")
        candidate = base if not suffix else base[:120 - len(suffix)].rstrip() + suffix
        if _key(project_slug(candidate)) not in used and not _dir_nocreate(candidate).exists():
            return candidate
    raise ValueError("не удалось подобрать свободное название для импортируемого объекта")


def _move_import(source: Path, destination: Path) -> None:
    """Распакованный каталог иногда ненадолго занят в Windows. Не заменяем чужую папку."""
    import time
    for attempt in range(6):
        if os.path.lexists(destination):
            raise FileExistsError("Папка с таким именем уже появилась. Повторите импорт с другим именем.")
        try:
            source.rename(destination)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            if attempt == 5:
                raise PermissionError("Не удалось переместить папку при импорте. Проверьте права доступа, "
                                      "закройте открытые файлы и повторите импорт.") from exc
            time.sleep(0.08 * (attempt + 1))


def import_project(zip_path, *, name: str | None = None, remark_choice=None) -> str:
    """Импорт нового объекта. Долгая распаковка идёт вне замка, выбор имени и регистрация — под замком."""
    with tempfile.TemporaryDirectory(dir=data_root(), prefix="_import-") as work:
        stage = Path(work) / "data"
        stage.mkdir()
        try:
            base, inventory, owner = _unpack_project(zip_path, stage, name, remark_choice)
        except zipfile.BadZipFile as e:
            raise ValueError("архив объекта повреждён — проверьте ZIP и повторите импорт") from e
        with _projects_lock():
            data = _read(strict=True)
            name = _import_name(base, data)
            if owner and name != owner and (stage / "versions.json").is_file():
                # Переносим только однозначную принадлежность. Повреждённые или
                # чужие данные оставляем как есть, для сверки с резервной копией.
                from .versioning.selection import load, EditionError
                try:
                    registry, _ = load(stage / "versions.json", owner)
                except EditionError:
                    registry = None
                if registry and registry.get("project") == owner:
                    registry["project"] = name
                    (stage / "versions.json").write_text(
                        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
            if inventory is not None:
                inventory["project"] = name
                (stage / "inventory.json").write_text(
                    json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
            dest = _dir_nocreate(name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            _move_import(stage, dest)
            try:
                data[project_slug(name)] = name
                _write(data)
            except Exception:
                # Нет записи в реестре — убрать только что созданную копию из списка объектов.
                _move_import(dest, stage)
                raise
            return name


# ─────────── v0.62, D-14: данные поиска, оставшиеся от удалённого объекта ───────────
def collection_listed(name: str) -> bool:
    """Есть ли коллекция объекта во встроенной базе — по её списку (qdrant/meta.json), без открытия базы."""
    from .index.vectorstore import collection_name
    from .paths import qdrant_dir
    cn = collection_name(name)
    try:
        meta = json.loads((qdrant_dir() / "meta.json").read_text(encoding="utf-8"))
        cols = meta.get("collections") or {}
        if cn in cols:
            return True
        # живая коллекция объекта, имя которого отличается только регистром букв: её папка (Windows регистр в именах
        # папок не различает) — не «остаток» этого объекта
        if any(str(c).casefold() == cn.casefold() for c in cols):
            return False
    except Exception:  # noqa: BLE001 — базы нет или не читается
        pass
    # v0.63, D-14: коллекции в списке нет, а папка с её данными осталась (так «удаляли» версии до 0.63: Windows не давал
    # стереть открытый файл) — при создании коллекции с тем же именем эти данные вернулись бы
    # круг 2 (R-D63-04): сверяется настоящее имя папки на диске — путь с точкой в конце («pmoos_X.») открыл бы папку
    # ДРУГОЙ коллекции («pmoos_X»)
    try:
        from pathlib import Path
        from .index.vectorstore import real_collection_entry
        entry = real_collection_entry(qdrant_dir() / "collection", cn)
        return entry is not None and (Path(entry.path) / "storage.sqlite").exists()
    except OSError:
        return False


def collection_registered(name: str) -> bool:
    """Круг 3 (R2-01): коллекция объекта именно в СПИСКЕ базы (qdrant/meta.json) — по ней работает поиск. Папка-остаток
    без записи в списке (collection_listed её тоже видит) поиском не используется и «базой объекта» не считается."""
    from .index.vectorstore import collection_name
    from .paths import qdrant_dir
    try:
        meta = json.loads((qdrant_dir() / "meta.json").read_text(encoding="utf-8"))
        return collection_name(name) in (meta.get("collections") or {})
    except Exception:  # noqa: BLE001 — базы нет или список не читается
        return False


def _busy_why(e: Exception) -> str:
    s = str(e)
    return ("идёт индексация, поиск ответов или генерация, или открыто второе окно программы"
            if "занята" in s or "already accessed" in s else s[:120])


def drop_leftover_collection(name: str) -> str:
    """Новый объект с именем, у которого в базе остались данные поиска удалённого объекта (удаление при занятой базе),
    — удалить их сейчас; база занята — вернуть предупреждение (иначе старые фрагменты смешались бы с новыми, а старая
    редакция тома считалась бы «дубликатом»)."""
    if not collection_listed(name):
        return ""
    try:
        from .index.vectorstore import VectorStore
        from .config import load_config
        store = VectorStore(load_config(), dim=1024)
        try:
            store.drop_collection(name)
        finally:
            store.close()
    except Exception as e:  # noqa: BLE001
        _set_leftover_flag(name, True)
        return (f"в базе остались данные поиска удалённого объекта «{name}», удалить их сейчас нельзя — база занята "
                f"({_busy_why(e)}). Они удалятся сами при первом запуске индексации (или кнопкой «♻ Переиндексировать "
                f"заново»); до этого поиск ответов, сбор показателей и генерация раздела для объекта отключены")
    if not collection_listed(name):
        _set_leftover_flag(name, False)
        return ""
    _set_leftover_flag(name, True)
    return (f"в базе остались данные поиска удалённого объекта «{name}» — они удалятся сами при первом запуске "
            f"индексации (или кнопкой «♻ Переиндексировать заново»); до этого поиск ответов, сбор показателей и "
            f"генерация раздела для объекта отключены")


# ─────────── v0.63, D-14: отметка «в базе — данные удалённого объекта с этим именем» ───────────
# В v0.62 об этом говорило одно всплывающее сообщение при создании объекта (7 секунд). Пропустил — и первая индексация
# смешивала старые фрагменты с новыми, а «Найти ответы» без индексации отвечал по документам удалённого объекта.
def leftover_flag(name: str):
    return _dir_nocreate(name) / "leftover_collection.flag"


def _set_leftover_flag(name: str, on: bool) -> None:
    try:
        f = leftover_flag(name)
        if on:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text("в базе поиска остались данные удалённого объекта с этим именем; удалятся при индексации\n",
                         encoding="utf-8")
        else:
            f.unlink(missing_ok=True)
    except OSError as e:
        print(f"[projects] отметка об остатках базы объекта «{name}» не обновлена: {e}", flush=True)


def leftover_state(name: str) -> str:
    """Круг 2 (R-D63-02): что означает отметка об остатках базы.
    «none» — отметки нет. «active» — отметка есть, и объект ещё ни разу не индексировался: данные в базе под его именем
    — остаток удалённого тёзки. «void» — отметка есть, но у объекта уже есть проиндексированные файлы (в базе его
    СОБСТВЕННЫЕ данные — отметку просто не удалось снять) либо реестр индексации не читается (сомнение — не удалять)."""
    import time
    try:
        if not leftover_flag(name).exists():
            return "none"
    except OSError:
        return "none"
    p = _dir_nocreate(name) / "index_state.json"
    if not p.exists():
        return "active"
    for _ in range(4):                          # в миг замены файла Windows отвечает читателю отказом — повторить
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(st, dict) and (st.get("registry_lost") or isinstance(st.get("zip_registry"), dict)):
                return "void"                   # круг 3: реестр потерян или ещё не сверен с базой — не удалять
            files = st.get("files") if isinstance(st, dict) else None
            if files is None:
                return "active" if isinstance(st, dict) else "void"
            if not isinstance(files, dict):
                return "void"
            return "void" if any(isinstance(fi, dict) and fi.get("status") == "done" and int(fi.get("chunks") or 0) > 0
                                 for fi in files.values()) else "active"
        except (OSError, ValueError, TypeError):
            time.sleep(0.1)
    return "void"


def clear_leftover_flag(name: str) -> bool:
    """Снять отметку об остатках базы (с повторами: файл мог быть занят антивирусом или синхронизацией). Не падает;
    → снята ли. Неснятая отметка безвредна: при проиндексированных файлах она не действует (leftover_state → «void»)."""
    import time
    f = leftover_flag(name)
    err: Exception | None = None
    for _ in range(5):
        try:
            f.unlink(missing_ok=True)
            return True
        except OSError as e:
            err = e
            time.sleep(0.1)
    print(f"[projects] отметка об остатках базы объекта «{name}» не снята ({type(err).__name__}) — она больше не "
          f"действует: у объекта есть свои проиндексированные файлы", flush=True)
    return False


def leftover_note(name: str) -> str:
    """Текст постоянного предупреждения (вкладка БАЗА) и отказа запускать поиск по чужим данным; «» — остатков нет.
    Отметка без самой коллекции (её уже удалили) и отметка у объекта, который уже индексировался, не действуют."""
    try:
        if leftover_state(name) != "active" or not collection_listed(name):
            return ""
    except OSError:
        return ""
    return (f"в базе поиска остались данные удалённого объекта с таким же именем «{name}». Запустите индексацию на "
            f"вкладке БАЗА — она сначала удалит старые данные. До этого поиск ответов, сбор показателей и генерация "
            f"раздела отключены: они работали бы по документам удалённого объекта")


def require_no_leftover(name: str) -> None:
    """Перед поиском ответов, сбором показателей, генерацией: остатки базы удалённого объекта — понятный отказ."""
    note = leftover_note(name)
    if note:
        raise RuntimeError(note[0].upper() + note[1:])
