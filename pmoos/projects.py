"""Реестр проектов: сопоставление человекочитаемого имени и каталога.

Имена проектов хранятся в data_dir/projects.json как {slug: original_name}.
Сами файлы ПД не сохраняются (требование пользователя) — в каталоге проекта
лежат только карта разделов, версии, граф, ответы и RAG-метаданные.
"""
from __future__ import annotations

import json

from .paths import projects_registry, slugify, data_root


class ProjectsUnreadable(RuntimeError):
    """projects.json есть, но не прочитан — записывать поверх него нельзя (пропали бы имена остальных объектов)."""


def _read(strict: bool = False) -> dict[str, str]:
    """Список объектов {папка: название}. Круг 3 (R2-03): чтение с повторами — в миг замены файла Windows отвечает
    читателю отказом. strict=True — для путей «прочитать — изменить — записать» (создание, удаление объекта): файл
    есть, но не читается — ProjectsUnreadable вместо пустого списка. Раньше в таком случае файл перезаписывался одним
    объектом: объект без inventory.json получал имя своей папки («Объект: №5/2» → «Объект__№5_2»), а пустой, ещё не
    наполненный объект исчезал из списка."""
    import time
    p = projects_registry()
    if not p.exists():
        return {}
    last: Exception | None = None
    for _ in range(5):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError("в файле не словарь")
            return d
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
    import os
    import threading
    import time
    p = projects_registry()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for i in range(10):
            try:
                os.replace(tmp, p)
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


def register_project(name: str) -> str:
    name = (name or "").strip()
    if not name:
        return ""
    data = _read(strict=True)
    data[slugify(name)] = name
    _write(data)
    return name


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


def list_projects() -> list[str]:
    """Имена проектов: из реестра + досканируем каталог projects/ (на всякий случай).
    Незарегистрированные папки-призраки (см. _is_ghost_dir) не показываются и
    подчищаются."""
    import shutil
    try:
        data, readable = _read(strict=True), True
    except ProjectsUnreadable:
        # круг 3 (R2-03): список не прочитан — папки «призраков» не чистим: среди них пустые, ещё не наполненные объекты
        data, readable = {}, False
    names = set(data.values())
    proj_root = data_root() / "projects"
    if proj_root.exists():
        known_slugs = set(data.keys())
        for d in proj_root.iterdir():
            if readable and d.is_dir() and d.name not in known_slugs and _is_ghost_dir(d):
                shutil.rmtree(d, ignore_errors=True)
                continue
            if d.is_dir() and d.name not in known_slugs:
                # пробуем восстановить настоящее имя из inventory.json
                inv = d / "inventory.json"
                real = None
                if inv.exists():
                    try:
                        real = json.loads(inv.read_text(encoding="utf-8")).get("project")
                    except Exception:  # noqa: BLE001
                        real = None
                names.add(real or d.name)
    return sorted(names)


def forget_project(name: str) -> None:
    data = _read(strict=True)
    data.pop(slugify(name), None)
    _write(data)


# ─────────── удалить / экспорт / импорт объекта (v0.48, ТЗ) ───────────
_SKIP_DIRS = {"tmp_uploads", "__pycache__"}


def _dir_nocreate(name: str):
    """Путь каталога проекта БЕЗ создания (paths.project_dir создаёт папку —
    из-за этого проверка «существует ли» всегда была истинной)."""
    return data_root() / "projects" / slugify(name)


def delete_project(name: str) -> dict:
    """«Удалить объект»: папка проекта переносится в _trash (не стирается —
    можно вернуть вручную), коллекция Qdrant удаляется, из реестра — вон."""
    from datetime import datetime
    d = _dir_nocreate(name)
    trashed = ""
    if d.exists():
        trash = data_root() / "_trash"
        trash.mkdir(parents=True, exist_ok=True)
        dst = trash / f"{d.name}_{datetime.now():%Y%m%d_%H%M%S}"
        d.rename(dst)
        trashed = str(dst)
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
    forget_project(name)
    # пока шло удаление, опрос интерфейса мог пересоздать пустую папку —
    # подчищаем призрак сразу (и list_projects его тоже не покажет)
    if d.exists() and _is_ghost_dir(d):
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    return {"ok": True, "trashed": trashed} | ({"warning": db_warn} if db_warn else {})


def export_project(name: str, out_dir=None):
    """«Экспорт объекта» → zip с данными проекта (без временных исходников
    tmp_uploads; RAG-база переносится отдельно кнопками «база в/из облака»)."""
    import zipfile
    from datetime import datetime
    from pathlib import Path
    from .paths import project_dir
    d = project_dir(name)
    out_dir = Path(out_dir) if out_dir else (data_root() / "exports")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"ОБЪЕКТ_{slugify(name)}_{datetime.now():%Y%m%d_%H%M}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_project.json", json.dumps({"project": name}, ensure_ascii=False))
        for p in sorted(d.rglob("*")):
            if p.is_dir() or any(part in _SKIP_DIRS for part in p.relative_to(d).parts):
                continue
            zf.write(p, str(p.relative_to(d)).replace("\\", "/"))
    return out


def import_project(zip_path, *, name: str | None = None) -> str:
    """«Загрузить объект» из zip экспорта. Если объект с таким именем уже есть —
    импортируется под именем «… (импорт)», ничего не затирается."""
    import zipfile
    from pathlib import Path
    with zipfile.ZipFile(str(zip_path)) as zf:
        names = zf.namelist()
        if not name:
            if "_project.json" in names:
                name = json.loads(zf.read("_project.json").decode("utf-8")).get("project")
            elif "inventory.json" in names:
                name = json.loads(zf.read("inventory.json").decode("utf-8")).get("project")
        name = (name or Path(str(zip_path)).stem).strip()
        base = name
        if _dir_nocreate(name).exists():
            name = f"{base} (импорт)"
            k = 2
            while _dir_nocreate(name).exists() and k < 1000:
                name = f"{base} (импорт {k})"
                k += 1
        d = _dir_nocreate(name)
        d.mkdir(parents=True, exist_ok=True)
        for m in names:
            if m == "_project.json" or m.endswith("/"):
                continue
            rel = Path(m.replace("\\", "/"))
            if ".." in rel.parts or rel.is_absolute():
                continue
            dest = d / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(zf.read(m))
    # inventory хранит имя проекта — обновляем под новое имя
    inv = d / "inventory.json"
    if inv.exists():
        try:
            data = json.loads(inv.read_text(encoding="utf-8"))
            data["project"] = name
            inv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    register_project(name)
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
