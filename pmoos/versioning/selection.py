"""Проверка сохранённого выбора редакций без перестройки реестра по загрузкам."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import re

from ..paths import check_directory, data_root, project_slug, valid_component

DAMAGED = ("Не удалось прочитать реестр редакций. Проверьте versions.json в резервной копии "
           "этого объекта. Не заменяйте его файлом другого проекта.")
EMPTY = ("Реестр редакций отсутствует или пуст. Откройте «Загрузка» → «Версии документов» "
         "и проверьте состав базы перед восстановлением реестра.")
CONFLICT = ("Не удалось однозначно определить действующую редакцию. Сверьте выбор документов "
            "на вкладке «Загрузка» и проверьте реестр редакций.")
DIFFERENT = ("Индекс и список редакций различаются. Сверьте состав и актуальные версии документов "
             "на вкладке «Загрузка».")


class EditionError(ValueError):
    """Проверяемую редакцию нельзя установить. Сам ответ остаётся доступным."""


class DuplicateFile(EditionError):
    """Один и тот же путь одновременно встречается в нескольких строках."""


def unusable(source):
    return (source.get("verified") is False or source.get("inactive") or source.get("source_conflict")
            or source.get("error") or source.get("status") in ("error", "deleted", "skipped", "empty"))


def _same_hash(a, b):
    return (isinstance(a, str) and isinstance(b, str) and bool(re.fullmatch(r"[a-fA-F0-9]{64}", a))
            and a.casefold() == b.casefold())


class Excluded:
    """Поиск хранит путь, прежние списки часто хранят одно имя."""

    def __init__(self, names):
        self.names = {name.replace("\\", "/").casefold() for name in names}

    def __contains__(self, name):
        rel = str(name).replace("\\", "/").casefold()
        return rel in self.names or rel.rsplit("/", 1)[-1] in self.names


def _path(name):
    if not isinstance(name, str) or not name.strip():
        raise EditionError(DAMAGED)
    name = name.replace("\\", "/")
    if not all(valid_component(part) for part in name.split("/")):
        raise EditionError(DAMAGED)
    return name.casefold()


def _names(files):
    result = {}
    for value in files:
        name = _path(value)
        base = name.rsplit("/", 1)[-1]
        if base in result:
            raise EditionError(CONFLICT)
        result[base] = name
    return result


@dataclass(frozen=True)
class Selection:
    entries: dict
    disabled: frozenset
    present: bool
    catalog: dict = field(default_factory=dict)

    def check(self, files, *, chapter=False):
        """Старый реестр может хранить одно имя без относительного пути."""
        indexed = _names(files)
        if not self.entries:
            if self.present and indexed:
                raise EditionError(EMPTY)
            if len(indexed) > 1 and not (chapter and _distinct_volumes(files)):
                raise EditionError(EMPTY)
            if not indexed:
                return self
        names = _names(self.entries)
        catalog = {}
        disabled = set(self.disabled)
        folded = {_path(name) for name in disabled}
        for name, info in files.items():
            path = _path(name)
            base = path.rsplit("/", 1)[-1]
            stored = names.get(base)
            if self.entries and (not stored or ("/" in stored and "/" in path and stored != path)):
                raise EditionError(f"В реестре редакций не найден документ «{name}». {DIFFERENT}")
            row = self.entries.get(stored, {})
            if not isinstance(info, dict):
                raise EditionError(DIFFERENT)
            for k in ("raw_sha", "doc_sha"):
                if row.get(k) and info.get(k) and not _same_hash(row[k], info[k]):
                    raise EditionError(f"Не совпала редакция документа «{name}». {DIFFERENT}")
            catalog[base] = (stored if stored and "/" in stored else path, {**row, **info})
            if stored in folded:
                disabled.update((name, name.replace("\\", "/").rsplit("/", 1)[-1]))
        return replace(self, catalog=catalog, disabled=frozenset(disabled))

    def warning(self, answer):
        if not self.entries and answer.get("inactive_sources"):
            return EMPTY
        # Выдержка могла остаться в ответе и после удаления лишней книги.
        # Старые карточки хранили только имя, новый полный путь не сокращаем.
        for src in answer.get("sources") or ():
            if not isinstance(src, dict) or not src.get("file"):
                if self.catalog or self.entries:
                    return "В ссылке нет имени документа. Откройте «Сверить источники»."
                continue
            if unusable(src):
                return f"В ссылке на «{src['file']}» отмечена ошибка. Откройте «Сверить источники»."
            try:
                path = _path(src["file"])
            except EditionError:
                return "Проверьте имя документа в источниках ответа."
            base = path.rsplit("/", 1)[-1]
            if not self.catalog:
                # В архиве без индекса выбор всё ещё может явно исключать книгу.
                if self.entries and path not in self.entries and base not in self.entries:
                    if "/" in path or base not in _names(self.entries):
                        return f"В реестре редакций нет документа «{src['file']}». Сверьте источник заново."
                continue
            target, info = self.catalog.get(base, ("", {}))
            if (not target or ("/" in path and path != target)
                    or info.get("error") or info.get("status") not in (None, "done")
                    or ("chunks" in info and (type(info["chunks"]) is not int or info["chunks"] < 1))):
                return f"Документ «{src['file']}» не найден в действующей базе. Сверьте источник заново."
            for key in ("raw_sha", "sha256", "doc_sha", "version"):
                expected = info.get("raw_sha" if key == "sha256" else key)
                actual = src.get(key)
                # Подпись извлечённого текста дополнительно хранится в корпусе,
                # для неё отсутствие поля в старом индексе не означает подмену.
                if not actual or (key == "doc_sha" and not expected):
                    continue
                if not (expected == actual if key == "version" else _same_hash(expected, actual)):
                    return f"Редакция документа «{src['file']}» изменилась. Сверьте источник заново."
        return ""


def parse(data, project):
    if data is None:
        return Selection({}, frozenset(), False)
    if not isinstance(data, dict) or not isinstance(data.get("groups"), dict):
        raise EditionError(DAMAGED)
    if project and data.get("project") not in (None, "", project):
        raise EditionError("Реестр редакций относится к другому объекту. Сверьте название и копию проекта.")
    entries = {}
    disabled = set()
    for group in data["groups"].values():
        rows = group.get("versions") if isinstance(group, dict) else None
        if not isinstance(rows, list) or not rows:
            raise EditionError(DAMAGED)
        current = group.get("current_file")
        current = _path(current) if current not in (None, "") else None
        chosen = []
        for row in rows:
            if not isinstance(row, dict):
                raise EditionError(DAMAGED)
            path = _path(row.get("file"))
            if path in entries:
                raise DuplicateFile(CONFLICT)
            if "is_current" in row and type(row["is_current"]) is not bool:
                raise EditionError(CONFLICT)
            entries[path] = row
            if row.get("is_current", len(rows) == 1):
                chosen.append(path)
            else:
                disabled.add(row["file"])
                if "/" in path:
                    rel = row["file"].replace("\\", "/")
                    disabled.update((rel, rel.replace("/", "\\"), rel.rsplit("/", 1)[-1]))
        # У одиночной книги старый формат сохранял имя даже при отключении.
        if len(rows) == 1 and current and current == path and not chosen:
            continue
        if (len(rows) > 1 and len(chosen) != 1) or (current and chosen != [current]):
            raise EditionError(CONFLICT)
    _names(entries)
    return Selection(entries, frozenset(disabled), True)


def load(path, project):
    """Единственное чтение. Отсутствие файла отличается от ошибки разбора."""
    from . import recovery
    try:
        data = recovery._json(path)
        return data, parse(data, project)
    except EditionError:
        raise
    except (OSError, ValueError, TypeError, RecursionError, AttributeError) as exc:
        raise EditionError(DAMAGED) from exc


def _distinct_volumes(files):
    """Старые проекты ООС могли содержать только разные книги без реестра."""
    from .recovery import _token
    if not all(isinstance(info, dict) and info.get("section") == "OOS" for info in files.values()):
        return False
    try:
        tokens = {_token(name) for name in files}
    except ValueError:
        return False
    return all(tokens) and len(tokens) == len(files)


def require_ready(index, *, allow_rollback=False):
    """После отката доступен прежний корпус. Новое согласование требует готового индекса."""
    if index.get("edition_conflict"):
        from ..index.registry_sync import edition_notice
        raise EditionError(edition_notice(index["edition_conflict"]))
    if not index.get("error") and index.get("status") in (None, "done"):
        return
    if (allow_rollback and index.get("status") == "error" and not index.get("pid")
            and re.fullmatch(r"[a-f0-9]{32}", str(index.get("rollback_generation", "")))
            and index.get("files") and isinstance(index["files"], dict)
            and all(isinstance(info, dict) and info.get("status") == "done" and not info.get("error")
                    for info in index["files"].values())):
        return
    raise EditionError("Индекс ещё не готов. Проверьте состояние на вкладке «База» и повторите сверку.")


def read(project, *, files=None, check_index=False, chapter=False, search=False):
    """Не переносить успешно прочитанное состояние между разными действиями."""
    from . import recovery, versions
    try:
        folder = data_root() / "projects" / project_slug(project)
        check_directory(folder.parent)
        check_directory(folder)
        with versions._versions_lock:
            _, selection = load(folder / "versions.json", project)
            if check_index and files is None:
                index = recovery._json(folder / "index_state.json", {})
                require_ready(index, allow_rollback=chapter or search)
                files = index.get("files", {})
            if files is not None:
                if not isinstance(files, dict):
                    raise EditionError(DIFFERENT)
                selection = selection.check(files, chapter=chapter)
            return selection
    except EditionError:
        raise
    except (OSError, ValueError, TypeError, RecursionError, AttributeError) as exc:
        raise EditionError(DIFFERENT) from exc


def problems(project, answers):
    """Отключённые ссылки охраняем и для ответов без журнала замен."""
    from .versions import inactive_sources
    rows = [a for a in answers if a.get("sources") or a.get("inactive_sources")]
    if not rows:
        return {}
    try:
        state = read(project, check_index=True)
    except EditionError as exc:
        return {str(a.get("number", "")): str(exc) for a in rows}
    notes = {}
    for row in rows:
        if warning := state.warning(row):
            notes[str(row.get("number", ""))] = warning
        elif disabled := inactive_sources(row, state.disabled):
            notes[str(row.get("number", ""))] = (
                "Использована отключённая редакция: " + ", ".join(disabled)
                + ". Откройте «Сверить источники» и выберите подтверждение из действующей редакции.")
    return notes
