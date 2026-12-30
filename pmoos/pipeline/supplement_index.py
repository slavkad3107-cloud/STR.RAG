"""Документы одного замечания, фактически сохранённые и вошедшие в текущий индекс."""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path

from ..index import indexer
from ..index.registry_sync import pending
from ..ingest.supplements import supplement_number, supplement_prefix
from ..paths import check_directory, is_link_like, project_paths
from ..versioning.versions import _base_name, _read_versions


def inventory(project: str) -> dict[str, list[str]]:
    """Адресные догрузки на диске, в том числе ещё не прошедшие индексацию."""
    root = project_paths(project)["uploads"]
    result: dict[str, list[str]] = {}

    def scan(folder):
        check_directory(folder)
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if not is_link_like(entry.stat(follow_symlinks=False)):
                        scan(Path(entry.path))
                    continue
                number = supplement_number(entry.name)
                if number:
                    rel = Path(entry.path).relative_to(root).as_posix()
                    result.setdefault(number, []).append(rel)

    try:
        if root.exists():
            scan(root)
    except OSError as exc:
        raise ValueError("Не удалось прочитать папку догрузок. Проверьте доступ к файлам проекта.") from exc
    return {n: sorted(names) for n, names in sorted(result.items())}


def _indexed(project, number):
    # _state_files скрывает повреждение реестра, здесь нужно объяснить причину отказа.
    state = indexer.read_state(project)
    if state.get("state_broken") or not isinstance(state.get("files"), dict):
        raise ValueError("Индекс недоступен. Проверьте состояние базы и восстановите индекс.")
    if state.get("status") == "running" or indexer.is_running(project):
        raise ValueError("Идёт индексация. Дождитесь её завершения и повторите запрос.")
    if pending(state) or state.get("imported_without_base"):
        raise ValueError("Индекс ещё не сверен с базой после восстановления. Запустите индексацию.")
    if state.get("status") != "done":
        raise ValueError("Индексация не завершена. Завершите её перед повторным запросом.")
    result = {}
    for rel, info in state["files"].items():
        if supplement_number(rel) != number:
            continue
        name = rel.replace("\\", "/")
        if name in result:
            raise ValueError(f"В индексе повторяется путь «{name}». Проверьте базу.")
        result[name] = (rel, info)
    return result


def _superseded(path, number, names):
    """Отключённый документ можно исключить только при наличии замены в той же группе."""
    registry = _read_versions(path)
    if registry is None:
        return set()
    obsolete = set()
    selected = set()
    for group in registry["groups"].values():
        rows = group.get("versions") if isinstance(group, dict) else None
        if not isinstance(rows, list) or not any(isinstance(v, dict) and
                                                supplement_number(v.get("file")) == number for v in rows):
            continue
        if any(not isinstance(v, dict) or not isinstance(v.get("file"), str)
               or not isinstance(v.get("is_current", False), bool) for v in rows):
            raise ValueError(f"Повреждены сведения о редакциях для замечания №{number}.")
        # Реестр редакций исторически хранит имена, индекс хранит относительные пути.
        matches = {}
        for row in rows:
            file = row["file"].replace("\\", "/")
            if supplement_number(file) != number:
                continue
            paths = [n for n in names if n == file or n.rsplit("/", 1)[-1] == file]
            if len(paths) > 1 or file in matches:
                raise ValueError(f"Неоднозначная редакция «{file}». Различите имена файлов в папках.")
            if paths:
                matches[file] = paths[0]
        if not matches:
            continue
        current = [v["file"].replace("\\", "/") for v in rows if v.get("is_current")]
        chosen = str(group.get("current_file") or "").replace("\\", "/")
        if (len(current) != 1 or current[0] not in matches or (chosen and chosen != current[0])):
            raise ValueError(f"Для замечания №{number} нет доступной активной редакции в группе "
                             f"«{next(iter(matches))}». Проверьте выбор в версиях документов.")
        active = matches[current[0]]
        selected.add(active)
        obsolete.update(other for other in matches.values() if other != active)
    if selected & obsolete:
        raise ValueError(f"Противоречивый выбор активных редакций для замечания №{number}.")
    return obsolete


def _selection(project, number, paths, *, allow_empty=False):
    indexed = _indexed(project, number)
    found = set(inventory(project).get(number, []))
    names = found.union(indexed)
    if not names:
        if allow_empty:
            return {}
        raise ValueError(f"Нет догруженных файлов для замечания №{number}. Добавьте документ в карточке.")
    inactive = _superseded(paths["versions"], number, names)
    selected = {}
    revisions = {}
    for name in sorted(names - inactive):
        if name not in found:
            if "/" in name:
                raise ValueError(f"Файл «{name}» отсутствует в загрузках. Восстановите из копии проекта "
                                 "эту редакцию вместе с путём в папке загрузок и запустите индексацию.")
            original = name.rsplit("/", 1)[-1].partition("_")[2]
            raise ValueError(f"Файл «{name}» отсутствует в загрузках. В карточке замечания №{number} "
                             f"снова добавьте исходный файл «{original}» той же редакции "
                             "и запустите индексацию.")
        if name not in indexed:
            raise ValueError(f"Файл «{name}» ещё не проиндексирован. Запустите индексацию.")
        rel, info = indexed[name]
        status = info.get("status") if isinstance(info, dict) else None
        if status != "done":
            why = {"error": "ошибка индексации", "empty": "нет распознанного текста",
                   "skipped": "индексация пропущена, возможен дубликат"}.get(str(status), "не проиндексирован")
            raise ValueError(f"Файл «{name}» — {why}. Проверьте документ и повторите индексацию.")
        if type(info.get("chunks")) is not int or info["chunks"] <= 0:
            raise ValueError(f"В индексе нет фрагментов «{name}». Проверьте распознавание текста.")
        expected = info.get("raw_sha")
        from ..ingest.workbook import outdated, update_notice
        if outdated(rel, info):
            raise ValueError(update_notice([name]))
        if not isinstance(expected, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", expected):
            raise ValueError(f"В индексе нет контрольной суммы «{name}». Повторите индексацию.")
        # Реестр мог сохраниться от прежней индексации. Отсутствие отметки
        # «неактивная» не означает, что можно взять сразу две версии.
        folder, _, filename = name.rpartition("/")
        key = (folder.casefold(), str(info.get("section") or "UNKNOWN"), _base_name(filename))
        if key in revisions:
            raise ValueError(f"Не выбрана одна активная редакция для «{revisions[key]}» и «{name}». "
                             "Запустите индексацию и выберите нужный файл в версиях документов.")
        revisions[key] = name
        selected[rel] = expected.lower()
    return selected


def _attributes(path):
    try:
        info = path.lstat()
    except OSError as exc:
        raise ValueError(f"Файл «{path.name}» недоступен. Проверьте папку загрузок.") from exc
    if not stat.S_ISREG(info.st_mode) or is_link_like(info):
        raise ValueError(f"Вместо документа «{path.name}» обнаружена ссылка или специальный файл.")
    if not info.st_size:
        raise ValueError(f"Файл «{path.name}» пуст. Загрузите документ с данными.")
    return info.st_size, info.st_mtime_ns, info.st_ino


def verified_files(project: str, number: str, *, allow_empty=False) -> dict[str, str]:
    """Вернуть точные ключи индекса и SHA-256 исходных байтов. Частичный набор недопустим."""
    if not supplement_prefix(number):
        raise ValueError("Укажите номер замечания для проверки догрузки.")
    paths = project_paths(project)
    selected = _selection(project, number, paths, allow_empty=allow_empty)
    stamps = {}
    for rel, expected in selected.items():
        # Имя уже найдено в uploads. В качестве ключа поиска оставляем написание из индекса.
        path = paths["uploads"] / rel.replace("\\", "/")
        stamps[path] = _attributes(path)
        digest = indexer._file_sha256(path)
        if not digest:
            raise ValueError(f"Не удалось прочитать «{rel}». Проверьте доступ к файлу.")
        if digest != expected:
            raise ValueError(f"Файл «{rel}» изменился после индексации. Загрузите верную редакцию "
                             "или повторите индексацию.")
    if (selected != _selection(project, number, paths, allow_empty=allow_empty)
            or any(_attributes(path) != stamp for path, stamp in stamps.items())):
        raise ValueError("Во время проверки изменились файлы или выбор редакций. Повторите запрос.")
    return selected
