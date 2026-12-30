"""Незавершённое получение базы. Доступно до чтения .env и запуска рабочего окружения."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import uuid

from .. import paths
from . import transfer_snapshot as snap

FAIL = (
    "Нельзя подтвердить завершение переноса. Сохраните профиль и папку .backups. "
    "Проверьте доступ к файлам и страховочной копии. База не открыта."
)


def pending(root):
    try:
        paths.require_ready(root)
    except paths.TransferPending:
        return True
    return False


def _file(path, limit=65536):
    st = path.lstat()
    snap._check(st)
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        raise snap.Incomplete(FAIL)
    return path.read_bytes().decode("utf8")


def _identity(root):
    snap.check_path(root)
    st = root.stat()
    if not st.st_ino:
        raise snap.Incomplete(FAIL)
    marker = root / "Профиль.txt"
    try:
        info = marker.lstat()
    except FileNotFoundError:
        tag = None
    else:
        snap._check(info)
        tag = snap._hash(marker, info)[1]
    return [os.path.normcase(str(root.resolve())), st.st_dev, st.st_ino, tag]


def _journal(root):
    folder = root / "_transfer"
    snap.check_path(folder)
    return folder / "receiving.json"


def _last(path):
    try:
        return _file(path, 64 * 1024**2)
    except FileNotFoundError:
        return None


def begin(root, backup, previous, generation):
    from .transfer import LAST_NAME

    journal = _journal(root)
    journal.parent.mkdir(exist_ok=True)
    paths.require_ready(root)
    try:
        settings = _file(journal.with_name("folder.json"), 32768)
    except FileNotFoundError:
        settings = None
    last = _last(root / LAST_NAME)
    if last is not None:
        folder = backup / "_transfer"
        folder.mkdir()
        snap.atomic_text(folder / "last.json", last)
    record = dict(
        schema=1,
        profile=_identity(root),
        backup=backup.name,
        last=snap.fingerprint(last),
        digest=snap.fingerprint(previous),
        generation=generation,
        settings=settings,
    )
    text = json.dumps(record, ensure_ascii=False)
    if len(text.encode("utf8")) > 65536:
        raise snap.Incomplete(FAIL)
    # Обе записи готовы до первого изменения настроек или поколения ввода.
    proof = {"backup_digest": record["digest"], "receipt": snap.fingerprint(record)}
    snap.atomic_text(backup / LAST_NAME, json.dumps(proof))
    _previous_last(backup, record)
    if json.loads(_file(backup / LAST_NAME)) != proof:
        raise snap.Incomplete(FAIL)
    snap.atomic_text(journal, text)
    if _read(root) != (record, backup):
        raise snap.Incomplete(FAIL)
    return record


def _read(root):
    from .transfer import LAST_NAME, BACKUPS_SUFFIX

    record = json.loads(_file(_journal(root)))
    if (
        not isinstance(record, dict)
        or record.get("schema") != 1
        or record.get("profile") != _identity(root)
        or not isinstance(record.get("backup"), str)
        or not re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(?:_\d{1,8})?", record["backup"])
        or not isinstance(record.get("generation"), str)
        or not re.fullmatch("[0-9a-f]{16}", record["generation"])
        or not isinstance(record.get("digest"), str)
        or not re.fullmatch("[0-9a-f]{64}", record["digest"])
        or "settings" not in record
        or not isinstance(record["settings"], (str, type(None)))
    ):
        raise snap.Incomplete(FAIL)
    backup = root.with_name(root.name + BACKUPS_SUFFIX) / record["backup"]
    snap.check_path(backup)
    proof = json.loads(_file(backup / LAST_NAME))
    if proof != {"backup_digest": record["digest"], "receipt": snap.fingerprint(record)}:
        raise snap.Incomplete(FAIL)
    return record, backup


def finish(root, record, *, restored=False, installed=None, started=True, next_generation=None):
    """Снять запрет последним действием. После обрыва повторно используем ту же страховку."""
    from .transfer import LAST_NAME

    active, backup = _read(root)
    if active != record:
        raise snap.Incomplete(FAIL)
    journal = _journal(root)
    folder = root / "_answer_input"
    settings = journal.with_name("folder.json")
    if restored:
        last = _previous_last(backup, record)
        if _last(root / LAST_NAME) != last:
            if last is None:
                (root / LAST_NAME).unlink(missing_ok=True)
            else:
                snap.atomic_text(root / LAST_NAME, last)
        snap.check_path(folder)
        folder.mkdir(exist_ok=True)
        snap.atomic_text(folder / "generation", record["generation"])
        if _last(settings) != record["settings"]:
            if record["settings"] is None:
                settings.unlink(missing_ok=True)
            else:
                snap.atomic_text(settings, record["settings"])
        expected = record["generation"], record["settings"], last
        if started:
            snap.atomic_text(journal.with_name("restored.json"), '{"restored":true}')
    else:
        expected = next_generation, _last(settings), _last(root / LAST_NAME)
        _checked_backup(root, record, backup)
        if installed is None or snap.capture(root) != installed or next_generation == record["generation"]:
            raise snap.Incomplete(FAIL)
    if _read(root) != (record, backup):
        raise snap.Incomplete(FAIL)
    if restored and started and snap.fingerprint(snap.capture(root)) != record["digest"]:
        raise snap.Incomplete("После возврата файлы изменились. Проверьте копии и повторите запуск.")
    snap.check_path(folder)
    if expected != (_file(folder / "generation"), _last(settings), _last(root / LAST_NAME)):
        raise snap.Incomplete(FAIL)
    journal.unlink()


def _previous_last(backup, record):
    folder = backup / "_transfer"
    snap.check_path(folder)
    last = _last(folder / "last.json")
    if snap.fingerprint(last) != record.get("last"):
        raise snap.Incomplete(FAIL)
    return last


@contextmanager
def writer(root):
    """Дескриптор без общего доступа переживает родителя в robocopy.

    Пока предыдущий процесс может дописывать файлы, возврат к резерву запрещён.
    Пустой файл блокировки остаётся, значение имеет только открытый дескриптор.
    """
    if os.name != "nt":
        yield {}
        return
    import ctypes
    from ctypes import wintypes as w

    lock = _journal(root).with_name("writer.lock")
    if os.path.lexists(lock):
        snap._check(lock.lstat())
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    create.restype = w.HANDLE
    close = api.CloseHandle
    close.argtypes = [w.HANDLE]
    close.restype = w.BOOL
    handle = create(str(lock), 0xC0000000, 0, None, 4, 0x80, None)
    if handle == w.HANDLE(-1).value:
        raise snap.Incomplete(
            "Файлы переноса заняты или недоступны. Дождитесь окончания копирования и повторите запуск."
        )
    try:
        os.set_handle_inheritable(handle, True)
        info = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [handle]})
        yield {"startupinfo": info, "close_fds": True}
    finally:
        close(handle)


def _checked_backup(root, record, backup):
    if _read(root) != (record, backup):
        raise snap.Incomplete(FAIL)
    _previous_last(backup, record)
    files = snap.capture(backup)
    if snap.fingerprint(files) != record["digest"]:
        raise snap.Incomplete(
            "Страховочная копия повреждена или изменилась. Сохраните обе папки. Восстановление остановлено."
        )
    return files


def _restore(root, confirm):
    from . import transfer as t

    with writer(root):
        pass
    record, backup = _read(root)
    previous = _checked_backup(root, record, backup)
    current = snap.capture(root)
    different = current != previous
    if different:
        need = (
            sum(item[0] for item in current.values())
            + sum(item[0] for item in previous.values())
            + 64 * 1024**2
        )
        if shutil.disk_usage(root).free < need:
            raise snap.Incomplete(
                f"Для сохранения прерванной копии и возврата требуется до {need / 1024**3:.2f} ГБ. Освободите место и повторите запуск."
            )
    message = (
        f"Получение базы не завершено.\n\nРабочая папка\n{root}\n\nПроверенная страховочная копия\n{backup}\n\n"
        "Закройте все окна СтройРАГ. Будут возвращены прежние документы, ответы и настройки. "
        "Если файлы различаются, текущее состояние будет сохранено отдельно. "
        "Отказ оставит базу закрытой.\n\nВернуть прежнюю базу?"
    )
    if confirm(message) is not True:
        return False, "Восстановление отменено. Данные не открыты. При следующем запуске можно повторить."
    saved = None
    if different:
        saved = backup.with_name("Прервано-" + backup.name + "-" + uuid.uuid4().hex[:12])
        saved.mkdir()
        ok, _ = t._verified_copy(root, saved, current)
        if not ok:
            raise snap.Incomplete(
                f"Не удалось сохранить прерванную копию. Проверьте место и доступ к папке {saved}."
            )
    _checked_backup(root, record, backup)
    if snap.capture(root) != current or (saved and snap.capture(saved) != current):
        raise snap.Incomplete(
            "Файлы изменились во время проверки. Закройте окна СтройРАГ и повторите запуск."
        )
    if different:
        ok, _ = t._verified_copy(backup, root, previous)
        if not ok:
            raise snap.Incomplete(
                f"Возврат прерван. Прежняя база сохранена в {backup}. Устраните причину и повторите запуск."
            )
    if snap.capture(root) != previous:
        raise snap.Incomplete(FAIL)
    try:
        notes = sum(1 for _ in (root / "_answer_input").glob(record["generation"] + "*/*.json"))
        detail = (
            (
                f" Копий незавершённого ввода — {notes}. Проверьте раздел «Ответы». При смене папки объекта "
                "ввод может остаться отдельно в _answer_input."
            )
            if notes
            else ""
        )
    except OSError:
        detail = " Проверьте копии незавершённого ввода в _answer_input."
    _checked_backup(root, record, backup)
    if saved is not None and snap.capture(saved) != current:
        raise snap.Incomplete(FAIL)
    copies = list(backup.parent.glob("Прервано-" + backup.name + "-*"))
    finish(root, record, restored=True)
    return True, (
        "Прежняя база восстановлена. После открытия проверьте объект и режим ИИ. "
        "Обновление доступа из OneDrive отключено до нового получения базы."
        + detail
        + (
            f"\n\nФайлы прерванной операции сохранены в папке\n{saved}"
            if saved
            else (f"\n\nСм. папки «Прервано-{backup.name}-…» в\n{backup.parent}" if copies else "")
        )
    )


def recover(root: Path, confirm):
    """Вход только из локального запуска. Сервер не предоставляет команды восстановления."""
    from .transfer import application_lock

    if os.environ.get("STRRAG_REVIEW_PROJECT"):
        return False, "В режиме сверки восстановление недоступно."
    try:
        snap.check_path(root)
        with application_lock(root):
            if not pending(root):
                return False, "Незавершённого получения базы нет."
            return _restore(root, confirm)
    except snap.Incomplete as exc:
        return False, str(exc)
    except (OSError, ValueError, RuntimeError, RecursionError):
        return False, FAIL


def _message(text, question=False):
    import ctypes

    result = ctypes.windll.user32.MessageBoxW(
        None, text, "СтройРАГ · Возврат прежней базы", 0x10000 | (0x134 if question else 0x40)
    )
    return result == 6


def on_start(root, interactive):
    if not pending(root):
        return
    if not interactive or os.name != "nt" or os.environ.get("STRRAG_NO_MSGBOX"):
        paths.require_ready(root)
    ok, note = recover(root, lambda text: _message(text, True))
    if not ok:
        raise paths.TransferPending(note)
    _message(note)
    paths.require_ready(root)
