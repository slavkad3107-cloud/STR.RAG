"""Файлы для передачи. Каждая привязка требует отдельного решения специалиста."""
from __future__ import annotations

from datetime import datetime
import hashlib
from io import BytesIO
from pathlib import Path
import re
import shutil
import stat
from tempfile import TemporaryDirectory
from uuid import uuid4
import zipfile

from ..paths import check_directory, is_link_like
from .docx_writer import _file_key
from .manual_review import _digest, _validate_note
from .returned_docx import PreviewOnly, reject_preview


ACTIONS = ("attachment_upload", "attachment_open", "attachment_accept", "attachment_revoke",
           "attachment_remove")
MAX_BYTES = 64 * 1024**2
FOLDER = "Приложения"
VAULT = "Вложения"
CHANGED = "Приложение или требование изменилось. Проверьте комплект заново."
BAD_FILE = "Приложение изменено или недоступно. Загрузите файл заново и проверьте его."
BAD_LOG = "Повреждён журнал приложений. Проверьте state.json в папке комплектов."
EXTENSIONS = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg"}


def check_size(n):
    if type(n) is not int or not 0 < n <= MAX_BYTES:
        raise ValueError("Выберите непустое приложение размером до 64 МБ.")


def _suffix(name):
    if (not isinstance(name, str) or not name.strip() or len(name) > 240
            or name != name.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]', name)):
        raise ValueError("Проверьте имя файла приложения.")
    ext = Path(name).suffix.lower()
    if ext not in EXTENSIONS or name.startswith("~$"):
        raise ValueError("Приложите PDF, DOCX, XLSX, PNG или JPEG без пароля и макросов.")
    return ext


def _office(blob, ext):
    with zipfile.ZipFile(BytesIO(blob)) as archive:
        files = archive.infolist()
        names = {i.filename.casefold() for i in files}
        entry = "word/document.xml" if ext == ".docx" else "xl/workbook.xml"
        if (len(files) > 12000 or sum(i.file_size for i in files) > 320 * 1024**2
                or entry not in names or "[content_types].xml" not in names or len(names) != len(files)
                or any(i.flag_bits & 1 for i in files)
                or any(n.endswith("vbaproject.bin") or "/macrosheets/" in n or "/activex/" in n for n in names)
                or b"macroenabled" in archive.read("[Content_Types].xml").lower() or archive.testzip()):
            raise ValueError
        if ext == ".docx":
            reject_preview(archive)
    if ext == ".docx":
        from docx import Document
        if Document(BytesIO(blob)).element.body is None:
            raise ValueError
    else:
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(blob), read_only=True, keep_links=False)
        try:
            if not book.worksheets:
                raise ValueError
            for ws in book.worksheets:
                next(ws.iter_rows(max_row=1, max_col=1, values_only=True), None)
        finally:
            book.close()


def validate(blob, name):
    """Формат проверяется до записи. Содержание и назначение подтверждает человек."""
    check_size(len(blob) if isinstance(blob, bytes) else 0)
    ext = _suffix(name)
    try:
        if ext == ".pdf":
            import fitz
            if not blob.startswith(b"%PDF-") or b"%%EOF" not in blob[-4096:]:
                raise ValueError
            with fitz.open(stream=blob, filetype="pdf") as doc:
                if doc.needs_pass or doc.is_repaired or not doc.is_pdf or not doc.page_count:
                    raise ValueError
                doc.load_page(0)
                doc.load_page(doc.page_count-1)
        elif ext in (".docx", ".xlsx"):
            _office(blob, ext)
        else:
            from PIL import Image
            with Image.open(BytesIO(blob)) as image:
                expected = "PNG" if ext == ".png" else "JPEG"
                if image.format != expected or image.width * image.height > 64_000_000:
                    raise ValueError
                image.verify()
            with Image.open(BytesIO(blob)) as image:
                image.load()
    except PreviewOnly:
        raise
    except Exception as exc:
        raise ValueError("Не удалось проверить приложение. Проверьте формат, целостность файла, "
                         "отсутствие пароля и макросов.") from exc


def _path(root, item):
    folder = root / VAULT
    check_directory(folder)
    if not re.fullmatch("[0-9a-f]{32}", item["file_id"]):
        raise ValueError(BAD_LOG)
    return folder / (item["file_id"] + _suffix(item["name"]))


def _verified(path, item):
    try:
        info = path.lstat()
        return (stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                and not is_link_like(info)
                and info.st_size == item["size"] and _file_key(path) == item["sha256"])
    except OSError:
        return False


def active(state):
    """Не восстанавливать старую привязку после снятия, даже для тех же байтов."""
    result = {}
    seen = set()
    for e in state.get("attachment_events", []):
        action, slot = e["action"], e["slot"]
        if (action not in ACTIONS or action == "attachment_open"
                or not re.fullmatch("[0-9a-f]{64}", slot)
                or not re.fullmatch("[0-9a-f]{64}", e["basis"])
                or not re.fullmatch("[0-9a-f]{32}", e["revision"]) or e["revision"] in seen
                or not all(isinstance(e[k], str) for k in ("at", "number", "title", "comment"))):
            raise ValueError(BAD_LOG)
        seen.add(e["revision"])
        old = result.get(slot)
        check_size(e["size"])
        _suffix(e["name"])
        if not re.fullmatch("[0-9a-f]{64}", e["sha256"]) or not re.fullmatch("[0-9a-f]{32}", e["file_id"]):
            raise ValueError(BAD_LOG)
        if action != "attachment_upload":
            if not old or any(old[k] != e[k] for k in ("file_id", "name", "size", "sha256", "number", "title")):
                raise ValueError(BAD_LOG)
            if action != "attachment_remove":
                _validate_note("reviewed", e["comment"])
                if action == "attachment_revoke" and old["action"] != "attachment_accept":
                    raise ValueError(BAD_LOG)
        if action == "attachment_remove":
            result.pop(slot)
        else:
            result[slot] = e
    return result


def availability(root, current):
    return {slot: _verified(_path(root, item), item) for slot, item in current.items()}


def _label(seq, pos, name):
    clean = re.sub(r"[^\w .()№-]", "_", Path(name).stem).strip(" .")
    return f"{seq:03d}_{pos:02d}_{clean[:46].rstrip(' .') or 'Файл'}{_suffix(name)}"


def describe(a, seq, titles, basis, current, available):
    items = []
    for pos, title in enumerate(titles, 1):
        slot = _digest([str(a["number"]), a.get("remark"), pos, title])
        row = dict(slot=slot, title=title, name="", filename="", size=0, sha256="", verified=False,
                   available=False, comment="", decided_at="", reason="Выберите файл для этого требования.")
        items.append(row)
        e = current.get(slot)
        if not e:
            continue
        row.update(name=e["name"], size=e["size"], sha256=e["sha256"], available=available[slot])
        if not row["available"]:
            row["reason"] = BAD_FILE
        elif e["basis"] != basis:
            row["reason"] = "Изменились основания. Заново сверьте приложение с требованием."
        elif e["action"] == "attachment_accept":
            row.update(verified=True, filename=FOLDER + "/" + _label(seq, pos, e["name"]),
                       comment=e["comment"], decided_at=e["at"], reason="Подтверждено для включения в комплект.")
        elif e["action"] == "attachment_revoke":
            row.update(comment=e["comment"], decided_at=e["at"], reason="Подтверждение отозвано. Файл не включён.")
        else:
            row["reason"] = "Сверьте документ с требованием и подтвердите включение в комплект."
    return items


def _copy(root, event, dest):
    src = _path(root, event)
    if not _verified(src, event):
        raise ValueError(BAD_FILE)
    with src.open("rb") as source, dest.open("xb") as target:
        shutil.copyfileobj(source, target, 1024**2)
    if not _verified(dest, event):
        raise ValueError(BAD_FILE)
    validate(dest.read_bytes(), event["name"])


def preview(root, event):
    """Word и Excel не должны получить на редактирование файл журнала."""
    folder = root.parent / "Просмотр приложений"
    check_directory(folder)
    folder.mkdir(exist_ok=True)
    label = event["file_id"][:12] + "_" + _label(1, 1, event["name"])[7:]
    dest = folder / label
    if dest.exists() and _verified(dest, event):
        validate(dest.read_bytes(), event["name"])
        return dest
    if dest.exists() or dest.is_symlink():
        dest = folder / (uuid4().hex[:12] + "_" + label[13:])
    with TemporaryDirectory(dir=folder) as td:
        staged = Path(td) / label
        _copy(root, event, staged)
        staged.rename(dest)
    return dest


def change(root, body, raw, card, basis, current, commit):
    """Пишем новый файл до фиксации указателя. Прежняя редакция остаётся доступной."""
    action = body["action"]
    slot = body.get("slot")
    row = next((r for r in card["attachments"] if r["slot"] == slot), None)
    if not row:
        raise ValueError(CHANGED)
    old = current.get(slot)
    event = dict(action=action, slot=slot, number=card["number"], title=row["title"], basis=basis,
                 at=datetime.now().isoformat(timespec="seconds"), revision=uuid4().hex, comment="")
    if action == "attachment_upload":
        name = body.get("name")
        validate(raw, name)
        event.update(file_id=uuid4().hex, name=name, size=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        if old and row["available"] and old["sha256"] == event["sha256"] and old["name"] == name:
            raise ValueError("Этот файл уже привязан. Проверьте его и зафиксируйте решение.")
        path = _path(root, event)
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / path.name
            stage.write_bytes(raw)
            if not _verified(stage, event) or path.exists() or path.is_symlink():
                raise ValueError(BAD_FILE)
            stage.rename(path)
            try:
                commit(event)
            except BaseException:
                path.rename(stage)
                raise
        return
    if not old:
        raise ValueError(CHANGED)
    if action == "attachment_open":
        if not row["available"]:
            raise ValueError(BAD_FILE)
        return {"path": str(preview(root, old))}
    if action in ("attachment_accept", "attachment_revoke"):
        if (action == "attachment_revoke") != row["verified"]:
            raise ValueError(CHANGED)
        comment = body.get("comment")
        _validate_note("reviewed", comment)
        event["comment"] = comment.strip()
        if action == "attachment_accept":
            path = _path(root, old)
            if not row["available"] or not _verified(path, old):
                raise ValueError(BAD_FILE)
            validate(path.read_bytes(), old["name"])
    elif action != "attachment_remove":
        raise ValueError(CHANGED)
    event.update({k: old[k] for k in ("file_id", "name", "size", "sha256")})
    commit(event)


def include(root, current, view, docs):
    """В выпуск идут только одобренные приложения. Источники поиска остаются в базе."""
    folder = docs / FOLDER
    emitted = {}
    for card in view["answers"]:
        for row in card["attachments"]:
            if not row["verified"]:
                if view["ready"] or row["filename"]:
                    raise ValueError(CHANGED)
                continue
            e = current[row["slot"]]
            rel = row["filename"]
            dest = docs / rel
            if (dest.parent != folder or rel in emitted or e["action"] != "attachment_accept"
                    or e["number"] != card["number"] or e["sha256"] != row["sha256"]):
                raise ValueError(CHANGED)
            folder.mkdir(exist_ok=True)
            _copy(root, e, dest)
            if dest.suffix.lower() == ".docx":
                with zipfile.ZipFile(dest) as book:
                    reject_preview(book)
            emitted[rel] = e["sha256"]
    return emitted
