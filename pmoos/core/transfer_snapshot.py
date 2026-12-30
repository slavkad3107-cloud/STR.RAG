"""Проверка состава базы до и после копирования.

Пути берём только из текущего дерева. В опись пишем общий отпечаток
упорядоченного списка относительных имён, размеров и SHA-256 файлов.
Сами значения настроек и содержимое документов в опись не добавляем.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid

from ..paths import check_directory, is_link_like

# Только в корне профиля. Одноимённые документы внутри объектов переносим.
MACHINE_FILES = ("Профиль.txt", "session.pid", "gui_server.log", "gui_server.log.1", "provider_health.json")
_MACHINE = {name.lower() for name in MACHINE_FILES}


def machine_file(relative):
    return relative.lower() in _MACHINE


class Incomplete(ValueError):
    """Файлы недоступны, не совпадают или изменились в процессе чтения."""


def check_path(path):
    for folder in (*reversed(path.parents), path):
        check_directory(folder)


def _identity(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _check(info):
    if is_link_like(info) or stat.S_ISLNK(info.st_mode):
        raise Incomplete("В папке обнаружено перенаправление пути. Укажите обычный каталог.")
    if not stat.S_ISDIR(info.st_mode) and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
        raise Incomplete("Нужны обычные файлы базы без связанных копий.")


def _members(root, names, omitted, include_machine):
    check_path(root)
    stack = [root]
    while stack:
        folder = stack.pop()
        for path in folder.iterdir():
            st = path.lstat()
            name = path.name.lower()
            _check(st)
            if stat.S_ISDIR(st.st_mode):
                if folder == root and machine_file(name):
                    raise Incomplete("Папка занимает место локального служебного файла. Проверьте копию.")
                if folder == root and (name in omitted or name.startswith("_")):
                    continue
                if (
                    name == "tmp_uploads"
                    and folder.parent.name.lower() == "projects"
                    and folder.parent.parent == root
                ):
                    continue
                stack.append(path)
            else:
                if folder == root and name in {"_transfer", "_answer_input"}:
                    raise Incomplete("Файл занимает место служебной папки переноса или ввода.")
                if folder == root and not include_machine and machine_file(name):
                    continue
                if name not in names and not name.endswith(".lock"):
                    yield path.relative_to(root).as_posix(), st


def _hash(path, before):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            value.update(chunk)
    after = path.lstat()
    _check(after)
    if _identity(before) != _identity(after):
        raise Incomplete("Файл изменился во время чтения. Закройте программу и повторите перенос.")
    return before.st_size, value.hexdigest()


def capture(root, *, inspect_only=False, include_machine=False):
    from .transfer import EXCLUDE_DIR_NAMES, META_FILES

    names = {f.lower() for f in META_FILES}
    omitted = {d.lower() for d in EXCLUDE_DIR_NAMES}
    if inspect_only:
        for _ in _members(root, names, omitted, include_machine):
            pass
        return
    before = dict(_members(root, names, omitted, include_machine))
    files = {}
    for key, st in before.items():
        try:
            files[key] = _hash(root / key, st)
        except OSError as exc:
            raise Incomplete(f"Не удалось прочитать файл «{key}». Закройте его и проверьте доступ.") from exc
    after = dict(_members(root, names, omitted, include_machine))
    if before.keys() != after.keys() or any(_identity(st) != _identity(after[k]) for k, st in before.items()):
        raise Incomplete("Состав базы изменился. Закройте программу и повторите перенос.")
    return files


def fingerprint(files):
    return hashlib.sha256(
        json.dumps(files, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def legacy(manifest):
    version = str(manifest.get("version", ""))
    parts = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.\d+)?", version)
    return (
        "content_sha256" not in manifest
        and "schema" not in manifest
        and bool(parts and tuple(map(int, parts.groups())) < (0, 190))
    )


def counted_service_dirs(manifest):
    version = manifest.get("version", "").lstrip("v")
    return legacy(manifest) and tuple(map(int, version.split(".")[:2])) < (0, 62)


def valid_header(manifest):
    return (
        isinstance(manifest, dict)
        and all(type(manifest.get(k)) is int and manifest[k] >= 0 for k in ("files", "bytes"))
        and all(isinstance(manifest.get(k), str) and manifest[k].strip() for k in ("host", "time", "version"))
        and (
            legacy(manifest)
            or (
                type(manifest.get("schema")) is int
                and manifest["schema"] in (2, 3)
                and isinstance(manifest.get("content_sha256"), str)
                and re.fullmatch(r"[a-f0-9]{64}", manifest["content_sha256"])
                and isinstance(manifest.get("id"), str)
                and manifest["id"]
            )
        )
    )


def project_files(files):
    return {
        name: data[1]
        for name, data in files.items()
        if name.startswith("projects/") and not name.endswith((".log", "_log.txt", ".tmp"))
    }


def validate(manifest, files):
    if not valid_header(manifest):
        raise Incomplete("Неполный манифест выгрузки. Повторите выгрузку на исходном компьютере.")
    if legacy(manifest):
        return
    if manifest.get("content_sha256") != fingerprint(files):
        raise Incomplete(
            "Содержимое или имена файлов не совпадают с манифестом. "
            "Дождитесь окончания копирования или повторите выгрузку на исходном компьютере."
        )


def atomic_text(path: Path, text: str):
    tmp = path.with_name(f".transfer-{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("x", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
