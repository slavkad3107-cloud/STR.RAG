"""Проверка сокращённых примеров по сохранённым решениям, только чтение."""
from __future__ import annotations

from collections import Counter, OrderedDict
from dataclasses import dataclass
import hashlib
import json
import threading

from ..file_revision import file_revision
from ..paths import check_directory, data_root, existing_project_only, project_slug


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


def basis(answer):
    # Номер и итоговая пара сверяются отдельно. Не кладём том, путь или
    # содержимое журнала в общую память вместе с примером.
    return _digest({key: answer[key] for key in (
        "sources", "source_history", "source_journal", "destination_choice",
        "edit_was", "edit_shall", "volume_edits") if key in answer})


@dataclass(frozen=True)
class Decision:
    text: str
    basis: str
    books: str

    def matches(self, row):
        from . import _reviewed_text
        return (self.text == _reviewed_text(row)
                and ("decision_basis" not in row or self.basis == row["decision_basis"])
                and ("books" not in row or self.books == row["books"]))


@dataclass(frozen=True)
class Review:
    revision: tuple
    files: tuple
    allowed: dict

    def accepts(self, row):
        actual = self.allowed.get(str(row.get("number", "")))
        return bool(actual and actual.matches(row))


# Один компактный результат на объект. Не храним в нём ответы, корпуса и документы.
_CACHE = OrderedDict()
_LOCK = threading.Lock()
_UNAVAILABLE = Review((), (), {})
_ERRORS = (OSError, ValueError, RuntimeError, TypeError, KeyError, AttributeError, IndexError, OverflowError)


def _revision(folder, files):
    from ..output.issue_sources import _ordinary, _upload
    root = folder.parent.parent
    check_directory(folder.parent)
    check_directory(folder)
    check_directory(root / "qdrant")
    paths = [root / "projects.json", root / "qdrant" / ".reindex-pending.json"]
    paths.extend(folder / name for name in ("answers.json", "inventory.json", "versions.json",
                                           "index_state.json", "content_sigs.json", "bm25_corpus.pkl"))
    paths.extend(_upload(folder, name) for name in files)
    return tuple(file_revision(path) if _ordinary(path) else None for path in paths)


def inputs(project):
    """Метка на входе и выходе пакетного обучения, в том числе при исчезновении папки."""
    from ..output.issue_sources import _ordinary
    folder = data_root() / "projects" / project_slug(project)
    stamp = _revision(folder, ())
    return stamp, _ordinary(folder / "answers.json")


def unchanged(project, state):
    """При сверке нескольких отобранных проектов первый мог смениться за время чтения последнего."""
    try:
        folder = data_root() / "projects" / project_slug(project)
        if state is None:
            return not inputs(project)[1]
        return state.revision == _revision(folder, state.files)
    except _ERRORS:
        return False


def _book_identity(row, catalog):
    result = []
    for source in row.get("sources") or ():
        key = str(source.get("file", "")).replace("\\", "/").rsplit("/", 1)[-1].casefold()
        name, info = catalog.get(key, ("", {}))
        result.append([name, info.get("raw_sha"), info.get("doc_sha"), info.get("version")])
    return _digest(result)


def _inspect(project, folder, before):
    from . import _from_answer, _usable
    from ..output.issue_sources import _root
    from ..output.source_ledger import read
    from ..output.source_review import current_source_problems
    from ..pipeline.volumes import checks_failed
    from ..versioning.recovery import _json
    from ..versioning.selection import read as selection, EditionError

    data = _json(_root(project) / "answers.json")
    rows = data.get("answers")
    if (data.get("project") not in (None, "", project) or not isinstance(rows, list)
            or not all(isinstance(a, dict) for a in rows)):
        return _UNAVAILABLE
    counts = Counter(str(a.get("number", "")) for a in rows)
    candidates, uploads = [], set()
    for a in rows:
        number = str(a.get("number", ""))
        if (not number or counts[number] != 1 or a.get("status") not in ("accepted", "edited")
                or not isinstance(a.get("remark"), str)):
            continue
        try:
            if checks_failed(a) or not _usable(a):
                continue
            if a.get("sources") or "source_history" in a or "source_journal" in a:
                read(a)
            uploads.update(s["file"] for s in a.get("sources") or () if isinstance(s.get("file"), str))
            candidates.append(a)
        except _ERRORS:
            continue
    files = tuple(sorted(uploads))
    if files:
        # У ранней карточки могло быть только имя, а в индексе указан путь.
        index = _json(folder / "index_state.json", {})
        catalog = index.get("files") or {}
        if isinstance(catalog, dict):
            aliases = {name.casefold() for name in files if "/" not in name and "\\" not in name}
            uploads.update(n for n in catalog if n.replace("\\", "/").rsplit("/", 1)[-1].casefold() in aliases)
            files = tuple(sorted(uploads))
    stamp = _revision(folder, files) if files else before
    if stamp[:len(before)] != before:
        return _UNAVAILABLE
    problems = current_source_problems(project, candidates)
    catalog = {}
    if any(a.get("sources") and str(a["number"]) not in problems for a in candidates):
        try:
            catalog = selection(project, check_index=True).catalog
        except EditionError:
            return _UNAVAILABLE
    allowed = {}
    for a in candidates:
        n = str(a["number"])
        if n not in problems:
            item = _from_answer(a)
            allowed[n] = Decision(item["checked_text"], item["decision_basis"], _book_identity(a, catalog))
    if _revision(folder, files) != stamp:
        return _UNAVAILABLE
    return Review(stamp, files, allowed)


def review(project):
    """None только при отсутствии файла. Недоступные данные не разрешают ни одного номера."""
    try:
        folder = data_root() / "projects" / project_slug(project)
        check_directory(folder.parent)
        check_directory(folder)
        from ..output.issue_sources import _ordinary
        if not _ordinary(folder / "answers.json"):
            return None
        key = (folder, project)
        with _LOCK:
            previous = _CACHE.get(key)
        if previous and previous.revision == _revision(folder, previous.files):
            return previous
        # Не держим замок памяти при проверке редакций и чтении корпуса.
        with existing_project_only():
            result = _inspect(project, folder, _revision(folder, ()))
        if result is not _UNAVAILABLE:
            with _LOCK:
                _CACHE[key] = result
                _CACHE.move_to_end(key)
                if len(_CACHE) > 512:
                    _CACHE.popitem(last=False)
        return result
    except _ERRORS:
        return _UNAVAILABLE


def requires_review(row):
    # Форматы Claude и 0.145 хранили проект и дату даже без подписи решения.
    # Одиночные пары без проекта и явные автономные записи храним отдельно.
    return bool(row.get("project") and row.get("standalone") is not True) or "decision_basis" in row


def legacy_pair(row):
    return not any(k in row for k in ("ts", "checked_text", "decision_basis", "books"))
