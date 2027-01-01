"""Четыре рабочих документа одной редакции. Подтверждение и передача остаются в issue_package."""

from datetime import datetime
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from uuid import uuid4
from xml.etree import ElementTree
from zipfile import ZipFile

from ..paths import check_directory, project_paths
from ..pipeline.block1_answers import _ANSWERS_LOCK, answer_write_lock, load_answers
from . import answers_table as answers
from .answer_form import revision
from .docx_writer import _REPORT_NAME
from .issue_package import _hash, _inputs, _verify_documents

_CHANGED = (
    "Ответы, материалы объекта или рабочие файлы изменились. Обновите «Ответы» и соберите документы заново."
)
_MISSING = "Рабочие документы изменены или недоступны. Соберите их заново."
_ID = re.compile(r"([0-9]{8}_[0-9]{6}_[a-f0-9]{12})\.([a-f0-9]{64})")


def filenames(project=None):
    """В отдельной папке не дублируем длинное имя объекта в пути Word и Excel."""
    base = "Ответы_на_замечания"
    if project is not None:
        base += "_" + re.sub(r'[\\/:*?"<>|]+', "_", project)
    return {
        "answers_docx": base + ".docx",
        "answers_xlsx": base + ".xlsx",
        "changes": "ТАБЛИЦА_изменений.xlsx",
        "gaps": "ВЕДОМОСТЬ_недостающих_данных.xlsx",
    }


def writers(project, view):
    from .changes_table import build_changes_xlsx
    from .gaps import build_gaps_xlsx

    return {
        "answers_docx": lambda p: answers._write_answers_docx(project, p, view.rows, view.warning),
        "answers_xlsx": lambda p: answers._write_answers_xlsx(project, p, view.rows, view.warning),
        "changes": lambda p: build_changes_xlsx(project, out_path=p, view=view),
        "gaps": lambda p: build_gaps_xlsx(project, out_path=p, answers=view.rows, prepared=True),
    }


def write_checked(path, write):
    """Даже при верном CRC в ZIP может лежать оборванная разметка или повторная запись."""
    try:
        write(path)
    except PermissionError:
        raise
    except OSError as exc:
        raise OSError(f"Запись прервана. Проверьте место на диске и доступ к файлу «{path.name}».") from exc
    try:
        digest = _hash(path)
        with ZipFile(path) as book:
            names = book.namelist()
            if len(names) != len(set(names)):
                raise ValueError("Повтор записи в документе.")
            for name in names:
                if name.endswith((".xml", ".rels")):
                    with book.open(name) as part:
                        ElementTree.parse(part)
        # Проверяем также CRC, чтение Word и содержимое каждого листа Excel.
        _verify_documents([path])
        if _hash(path) != digest:
            raise ValueError(_MISSING)
        return digest
    except PermissionError:
        raise
    except Exception as exc:
        raise ValueError(f"Файл «{path.name}» не прошёл проверку. Повторите выгрузку.") from exc


def _folder(paths, key):
    out = paths["out"]
    check_directory(out)
    folder = out / ("Рабочие_" + key)
    check_directory(folder)
    return folder


def _basis(project, paths, data):
    # В старых перечнях свежесть зависит от порядка сохранения и журнала решений.
    decisions = paths["decisions"]
    report = paths["out"] / (_REPORT_NAME + ".json")
    stale = report.exists() and report.stat().st_mtime < paths["answers"].stat().st_mtime
    return revision(
        [
            _inputs(project, paths, data=data)[0],
            _hash(decisions) if decisions.exists() or decisions.is_symlink() else None,
            stale,
        ]
    )


def _sources(paths):
    """Короткая повторная проверка изменяемых входов вокруг чтения и непосредственно перед переносом."""
    return tuple(
        _hash(path) if path.exists() or path.is_symlink() else None
        for path in (paths["answers"], paths["versions"], paths["inventory"], paths["decisions"])
    )


def _contents(folder):
    check_directory(folder)
    return {key: _hash(folder / name) for key, name in filenames().items()}


def build(project, *, expected=None):
    paths = project_paths(project)
    with _ANSWERS_LOCK, answer_write_lock(project):
        # Внешний редактор может заменить файл, даже когда другие экземпляры программы ждут замка.
        original = _sources(paths)
        data = load_answers(project)
        if not isinstance(data, dict) or not isinstance(data.get("answers"), list) or not data["answers"]:
            raise ValueError("Сначала подготовьте ответы на замечания.")
        if data.get("project", project) != project:
            raise ValueError("Ответы относятся к другому объекту.")
        rows = data["answers"]
        if data.get("partial") or data.get("count", len(rows)) != len(rows):
            raise ValueError("Ответы сформированы не полностью. Дождитесь окончания и сверьте ведомость.")
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("Не удалось прочитать все ответы. Проверьте список замечаний.")
        if expected is not None and revision(data) != expected:
            raise ValueError(_CHANGED)
        basis = _basis(project, paths, data)
        if _sources(paths) != original:
            raise ValueError(_CHANGED)
    jobs = writers(project, answers._working_rows(project, rows))
    key = datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid4().hex[:12]
    dest = _folder(paths, key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    names = filenames()
    with TemporaryDirectory(dir=dest.parent, prefix="~work-") as tmp:
        stage = Path(tmp) / "docs"
        stage.mkdir()
        hashes = {k: write_checked(stage / name, jobs[k]) for k, name in names.items()}
        with _ANSWERS_LOCK, answer_write_lock(project):
            if basis != _basis(project, paths, data):
                raise ValueError(_CHANGED)
            if hashes != _contents(stage) or set(stage.iterdir()) != {
                stage / name for name in names.values()
            }:
                raise ValueError(_MISSING)
            if _sources(paths) != original:
                raise ValueError(_CHANGED)
            if dest.exists() or dest.is_symlink():
                raise FileExistsError("Папка уже существует. Повторите выгрузку.")
            signature = revision([project, key, basis, hashes])
            stage.rename(dest)
    return dict(
        project=project, revision=key + "." + signature, folder=dest.name, files=names, count=len(rows)
    )


def open_file(project, token, fmt):
    names = filenames()
    match = _ID.fullmatch(token) if isinstance(token, str) else None
    if not match or not isinstance(fmt, str) or (fmt != "folder" and fmt not in names):
        raise ValueError(_MISSING)
    key, signature = match.groups()
    paths = project_paths(project)
    folder = _folder(paths, key)
    with _ANSWERS_LOCK, answer_write_lock(project):
        try:
            original = _sources(paths)
            basis = _basis(project, paths, load_answers(project))
            if revision([project, key, basis, _contents(folder)]) != signature or _sources(paths) != original:
                raise ValueError(_CHANGED)
        except OSError as exc:
            raise ValueError(_MISSING) from exc
    return folder if fmt == "folder" else folder / names[fmt]
