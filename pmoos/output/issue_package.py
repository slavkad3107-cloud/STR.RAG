"""Отдельные неизменяемые выпуски. Все операции вызываются под замком corr_write объекта."""
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4
import zipfile

from ..paths import check_directory, data_root, is_link_like, project_paths, project_slug
from ..pipeline.block1_answers import _ANSWERS_LOCK, load_answers
from ..versioning.versions import inactive_files
from . import issue_register as register
from . import issue_attachments as attachments
from . import issue_sources
from .answers_table import build_issue_documents
from .docx_writer import _atomic_save, _file_key, _REPORT_NAME, last_report
from .issue_volumes import inspect_volumes
from .manual_review import _digest, _validate_note, report_view, release_key
from .returned_docx import _directory


STALE = "Данные или решения изменились. Проверьте комплект заново."
DAMAGED = "Не удалось прочитать журнал комплектов. Сохраните папку «Комплекты» и проверьте state.json."
MISSING = "Редакция удалена, изменена или открыта для записи. Проверьте файлы в папке «Комплекты»."
CONTROL = "КОНТРОЛЬ_КОМПЛЕКТА.xlsx"
RECORD = "Состав.json"
DOCS = "Документы"
ARCHIVE = "Для_передачи.zip"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _hash(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or is_link_like(info):
        raise ValueError(f"Файл «{path.name}» заменён ссылкой или недоступен.")
    return _file_key(path)


def _remark_files(paths):
    from ..ingest.remark_files import versions
    return versions(paths["remarks_dir"])


def _check_requirements(paths, data, *, for_decision=False):
    """Старые табличные задания читаем локально, без ИИ и запуска Word."""
    from ..ingest.remarks import table_remarks
    files = _remark_files(paths)
    expected = data.get("remarks_file")
    next_step = ("Откройте «Ответы» и повторите сверку ведомости." if for_decision
                 else "Обновите ответы и сформируйте раздел.")
    if expected:
        if not files or expected != {"name": files[0].name, "sha256": _hash(files[0])}:
            raise ValueError("Файл замечаний изменился или недоступен. " + next_step)
    if not files:
        return
    path = files[0]
    try:
        # Даже при той же сумме старый импорт мог взять графу с ответами.
        rows = table_remarks(path)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Не удалось прочитать файл замечаний. Проверьте его и обновите ответы.") from exc
    if not rows:
        if expected:  # Нет табличного разбора. Не вызываем ни Word, ни модель.
            return
        raise ValueError("Старый список не привязан к файлу замечаний. " + next_step)
    answers = [(str(a.get("number")), (a.get("remark") or "").split()) for a in data["answers"]]
    required = [(str(r.number), r.text.split()) for r in rows]
    if for_decision and data.get("partial"):
        # Поиск прерван или ещё идёт. Нельзя подтвердить чужой вопрос под тем же номером.
        available = {number for number, _ in answers}
        required = [(number, text) for number, text in required if number in available]
    if required != answers:
        raise ValueError("Номера или текст замечаний изменились. " + next_step)


def _inputs(project, paths, *, data=None):
    """Содержимое, а не только размер и дата. Учитываем и вновь добавленные тома."""
    root, out = paths["root"], paths["out"]
    source = root / "corr_sources"
    for folder in (out, source, source / "_orig"):
        check_directory(folder)
    files = [root / name for name in (
        "versions.json", "inventory.json", "pk_scheme.json", "registry.json", "index_state.json")]
    context = {f.name: _hash(f) for f in files if f.exists()}
    context["remarks"] = [(f.name, _hash(f)) for f in _remark_files(paths)]
    if data is None:
        data = load_answers(project)
    if not isinstance(data, dict):
        raise ValueError("Проверьте список ответов на замечания.")
    context["source_files"] = issue_sources.input_stamp(project, data.get("answers") or [])
    # В том числе перед фиксацией решения и переносом готового комплекта из временной папки.
    from ..pipeline.destination_review import issue_stamp
    if selected := issue_stamp(project, data.get("answers") or []):
        context["destination_files"] = selected
    files += [root / "manual_review.json", paths["answers"], out / (_REPORT_NAME + ".json"),
              out / (_REPORT_NAME + ".docx")]
    for f in source.glob("*.docx"):
        files.extend([f, source / "_orig" / (f.stem + ".pdf")])
    report = last_report(project)
    for name in report.get("output_keys", {}):
        if not name or Path(name).name != name or ":" in name:
            raise ValueError("В перечне есть неверное имя файла. Сформируйте раздел заново.")
        files.append(out / name)
    key = release_key(project, report)
    for i in range(len(report.get("volumes", []))):
        folder = _directory(project, key, i)
        files.append(folder / "review.json")
        files.extend(folder.glob("*.docx"))
    hashes = {f.relative_to(root).as_posix(): _hash(f) for f in files if f.exists() or f.is_symlink()}
    return _digest([project, hashes, context]), _digest(context)


def _read(root):
    path = root / "state.json"
    try:
        if path.is_symlink():
            raise ValueError
        if not path.exists():
            if root.exists() and any(f.name != attachments.VAULT for f in root.iterdir()):
                raise ValueError
            return dict(revision="", active="", history=[], events=[])
        _hash(path)
        state = json.loads(path.read_text(encoding="utf-8"))
        if state.pop("checksum") != _digest(state) or not re.fullmatch("[0-9a-f]{32}", state["revision"]):
            raise ValueError
        ids = set()
        for h in state["history"] + ([state["pending"]] if "pending" in state else []):
            if (not re.fullmatch("[0-9a-f]{32}", h["id"]) or h["id"] in ids
                    or not re.fullmatch(r"[0-9]+_(РАБОЧИЙ|СВЕРЕННЫЙ)_[0-9_]+", h["label"])
                    or not isinstance(h["files"], dict) or type(h["ready"]) is not bool
                    or not all(k in h for k in ("at", "source", "open_count"))):
                raise ValueError
            ids.add(h["id"])
        if state["active"] not in [""] + [entry["id"] for entry in state["history"]]:
            raise ValueError
        for e in state["events"]:
            if (e["decision"] not in ("approve", "revoke")
                    or not all(isinstance(e[k], str) for k in ("number", "at", "key"))):
                raise ValueError
            _validate_note("reviewed", e["comment"])
        attachments.active(state)
        return state
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as exc:
        raise ValueError(DAMAGED) from exc


def _write(root, state):
    state["revision"] = uuid4().hex
    payload = json.dumps(dict(state, checksum=_digest(state)), ensure_ascii=False, indent=1)
    _atomic_save(root / "state.json", lambda p: p.write_text(payload, encoding="utf-8"))


def _contents(folder):
    check_directory(folder)
    docs = folder / DOCS
    check_directory(docs)
    extra = docs / attachments.FOLDER
    dirs = [folder, docs]
    check_directory(extra)
    if extra.exists():
        dirs.append(extra)
    return {f.relative_to(folder).as_posix(): _hash(f)
            for d in dirs for f in d.iterdir() if f not in dirs}


def _recover(root, state):
    """Между публикацией папки и сменой указателя мог выключиться компьютер."""
    if "pending" not in state:
        return
    entry = state.pop("pending")
    target = root / entry["label"]
    if target.exists():
        state["history"].append(entry)
        try:
            if _contents(target) == entry["files"]:
                state["active"] = entry["id"]
        except (OSError, ValueError):
            pass
    _write(root, state)


def _history(root, state, source):
    rows = []
    for h in reversed(state["history"]):
        try:
            available = _contents(root / h["label"]) == h["files"]
        except (OSError, ValueError):
            available = False
        warning = "" if h["source"] == source else "Сохранённая редакция отличается от текущей проверки."
        rows.append(dict(id=h["id"], label=h["label"], at=h["at"], ready=h["ready"],
                         active=h["id"] == state["active"], open_count=h["open_count"],
                         available=available, warning=warning if available else MISSING))
    return rows


def _verify_documents(paths):
    from docx import Document
    from openpyxl import load_workbook
    for f in paths:
        with zipfile.ZipFile(f) as book:
            if book.testzip() is not None:
                raise ValueError(f"Ошибка при проверке файла «{f.name}».")
        if f.suffix == ".docx":
            Document(f)
        elif f.suffix == ".xlsx":
            workbook = load_workbook(f, read_only=True)
            try:
                for sheet in workbook:
                    for _ in sheet.values:
                        pass
            finally:
                workbook.close()
        else:
            raise ValueError(f"Неизвестный тип файла «{f.name}».")


def _prepare(folder, project, data, view, files, source, seq, root, current):
    docs = folder / DOCS
    docs.mkdir()
    built = build_issue_documents(project, docs, register.decisions(view), answers=data["answers"])
    if (set(built) != {"answers_docx", "answers_xlsx", "changes", "gaps"}
            or len(set(built.values())) != 4 or set(docs.iterdir()) != set(built.values())):
        raise ValueError("Не все таблицы сформированы. Проверьте документы и повторите.")
    for item in files:
        if not item["filename"]:
            continue
        dest = docs / item["filename"]
        if dest.exists():
            raise ValueError("Совпали имена документов. Проверьте тома.")
        shutil.copyfile(item["path"], dest)
        if _hash(dest) != item["sha256"]:
            raise ValueError(STALE)
    register.write_register(folder / CONTROL, view)
    _verify_documents([folder / CONTROL, *docs.iterdir()])
    expected = {p.name: _hash(p) for p in docs.iterdir()}
    expected.update(attachments.include(root, current, view, docs))
    ready = view["ready"]
    if ready:
        with zipfile.ZipFile(folder / ARCHIVE, "x", zipfile.ZIP_DEFLATED) as z:
            for name in sorted(expected):
                z.write(docs / name, name)
        with zipfile.ZipFile(folder / ARCHIVE) as z:
            if len(z.namelist()) != len(expected) or set(z.namelist()) != set(expected):
                raise ValueError("Не удалось проверить состав ZIP.")
            import hashlib
            for name, digest in expected.items():
                with z.open(name) as part:
                    check = hashlib.sha256()
                    for block in iter(lambda: part.read(1024 * 1024), b""):
                        check.update(block)
                    if check.hexdigest() != digest:
                        raise ValueError("Содержимое ZIP отличается от проверенных документов.")
    stamp = datetime.now()
    label = "СВЕРЕННЫЙ" if ready else "РАБОЧИЙ"
    entry = dict(id=uuid4().hex, at=stamp.isoformat(timespec="seconds"), ready=ready, source=source,
                 open_count=sum(not a["complete"] for a in view["answers"]),
                 label=f"{seq:03d}_{label}_{stamp:%Y%m%d_%H%M%S_%f}")
    record = dict(entry, project=project, warnings=view["warnings"], answers=view["answers"],
                  volumes=view["volumes"], files=_contents(folder))
    if {k.removeprefix(DOCS + "/"): v for k, v in record["files"].items()
            if k.startswith(DOCS + "/")} != expected:
        raise ValueError(STALE)
    (folder / RECORD).write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    entry["files"] = dict(record["files"], **{RECORD: _hash(folder / RECORD)})
    return entry


def _inspect(project, paths, context):
    data = load_answers(project)
    if not isinstance(data, dict) or not data.get("answers"):
        raise ValueError("Сначала подготовьте ответы на замечания.")
    if not isinstance(data["answers"], list) or not all(isinstance(a, dict) for a in data["answers"]):
        raise ValueError("Проверьте список ответов на замечания.")
    _check_requirements(paths, data)
    rep = report_view(project)
    if rep.get("broken") or rep.get("report_error") or not rep.get("volumes"):
        raise ValueError("Сначала сформируйте откорректированный раздел и перечень томов.")
    if rep.get("review_error"):
        raise ValueError(rep["review_error"])
    if rep.get("stale") or rep.get("changed"):
        raise ValueError(rep.get("stale_note") or STALE)
    if paths["versions"].exists():
        versions = json.loads(paths["versions"].read_text(encoding="utf-8-sig"))
        if not isinstance(versions, dict) or not isinstance(versions.get("groups", {}), dict):
            raise ValueError("Проверьте перечень редакций исходных документов.")
    index = {}
    if paths["index_state"].exists():
        index = json.loads(paths["index_state"].read_text(encoding="utf-8-sig"))
        if not isinstance(index, dict) or not isinstance(index.get("files", {}), dict):
            raise ValueError("Проверьте список файлов на вкладке «База».")
    files = inspect_volumes(project, rep)
    excluded = inactive_files(project)
    sources = issue_sources.inspect_sources(project, data["answers"], index, excluded)

    def evaluate(current, available):
        return register.evaluate(data, rep, files, excluded, context, sources, current, available, project=project)

    return data, files, evaluate


def process(project, body, *, raw=None):
    action = body.get("action")
    if action not in ("inspect", "approve", "revoke", "build", "open", "restore", *attachments.ACTIONS):
        raise ValueError("Неизвестное действие с комплектом.")
    if action == "attachment_upload" and raw is None:
        raise ValueError("Выберите файл приложения.")
    if not (data_root() / "projects" / project_slug(project)).is_dir():
        raise ValueError("Объект не найден.")
    paths = project_paths(project)
    root = paths["root"] / "Комплекты"
    check_directory(root)
    state = _read(root)
    _recover(root, state)
    original_revision = state["revision"]
    current = attachments.active(state)
    available = None
    inputs = None

    def verify():
        check_directory(root)
        if _read(root)["revision"] != original_revision:
            raise ValueError(STALE)
        if available is not None and attachments.availability(root, current) != available:
            raise ValueError(STALE)
        if inputs is not None and _inputs(project, paths)[0] != inputs:
            raise ValueError(STALE)

    try:
        available = attachments.availability(root, current)
        inputs, context = _inputs(project, paths)
        data, files, evaluate = _inspect(project, paths, context)
        view, keys, bases = evaluate(current, available)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError) as exc:
        warning = (str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError)
                   else "Не удалось прочитать рабочие файлы. Закройте документы и повторите проверку. История сохранена.")
        view = dict(volumes=[], answers=[], warnings=[warning], blocked=True)
        keys = {}

    def snapshot():
        register.apply_events(view, keys, state["events"])
        source = _digest([inputs, view["volumes"], view["answers"], view["warnings"]])
        history = _history(root, state, source)
        view.update(project=project, history=history, revision=_digest([source, state["revision"], history]))
        return source

    source = snapshot()
    verify()
    if action == "inspect":
        return view
    if body.get("revision") != view["revision"]:
        raise ValueError(STALE)
    if action in ("open", "restore"):
        entry = next((h for h in view["history"] if h["id"] == body.get("id")), None)
        if not entry or not entry["available"]:
            raise ValueError(MISSING)
        folder = root / entry["label"]
        with _ANSWERS_LOCK:
            verify()
            stored = next(h for h in state["history"] if h["id"] == entry["id"])
            if _contents(folder) != stored["files"]:
                raise ValueError(MISSING)
            if action == "open":
                return {"path": str(folder)}
            state["active"] = entry["id"]
            _write(root, state)
    elif view["blocked"]:
        raise ValueError(view["warnings"][0])
    elif action in attachments.ACTIONS:
        n = body.get("number")
        card = next((c for c in view["answers"] if c["number"] == n), None)
        if not card:
            raise ValueError(attachments.CHANGED)

        def commit(event):
            with _ANSWERS_LOCK:
                verify()
                state.setdefault("attachment_events", []).append(event)
                root.mkdir(exist_ok=True)
                _write(root, state)

        result = attachments.change(root, body, raw, card, bases[n], current, commit)
        if result is not None:
            verify()
            return result
        current = attachments.active(state)
        available = attachments.availability(root, current)
        view, keys, bases = evaluate(current, available)
    elif action in ("approve", "revoke"):
        n = body.get("number")
        card = next((c for c in view["answers"] if c["number"] == n), None)
        if not card or not card["eligible"] or card["complete"] != (action == "revoke"):
            raise ValueError("Сначала проверьте все основания и текущее решение по замечанию.")
        comment = body.get("comment")
        _validate_note("reviewed", comment)
        state["events"].append(dict(number=n, key=keys[n], at=_now(), decision=action,
                                    comment=comment.strip()))
        with _ANSWERS_LOCK:
            verify()
            root.mkdir(exist_ok=True)
            _write(root, state)
    else:
        with TemporaryDirectory(dir=paths["root"], prefix=".issue-") as tmp:
            stage = Path(tmp)
            entry = _prepare(stage, project, data, view, files, source, len(state["history"])+1,
                             root, current)
            with _ANSWERS_LOCK:
                verify()
                root.mkdir(exist_ok=True)
                target = root / entry["label"]
                if target.exists() or target.is_symlink() or _contents(stage) != entry["files"]:
                    raise ValueError(STALE)
                _write(root, dict(state, pending=entry))
                stage.rename(target)
                try:
                    state["history"].append(entry)
                    state["active"] = view["created"] = entry["id"]
                    _write(root, state)
                except BaseException:
                    target.rename(stage)
                    raise
    snapshot()
    return view
