# -*- coding: utf-8 -*-
"""Межпроцессный замок на файл состояния (v0.63, D-09).

Зачем: интерфейс (процесс сервера) и фоновая индексация (отдельный процесс) пишут один и тот же
`registry.json`. Замок потока (`threading.RLock`) действует только внутри одного процесса: значение
показателя, вписанное вручную в ту долю секунды, когда автосбор в конце индексации записывает свою
копию, молча пропадало.

Как: блокировка одного байта в файле-замке средствами ОС (`msvcrt.locking` в Windows, `fcntl.flock`
в остальных системах). Блокировка принадлежит открытому файлу: процесс умер или убит — ОС снимает её
сама, «зависшего» замка от умершего процесса не бывает. Внутри процесса потоки идут по очереди
(`RLock`), повторный вход из того же потока блокировку ОС второй раз не берёт.

Если замок не взят за `timeout` секунд — исключение `LockBusy` с понятным текстом (кто держит и
что делать), а не молчаливая запись «поверх».
"""
from __future__ import annotations

import contextlib
import os
import threading
import time
from datetime import datetime
from pathlib import Path

_LOCK_BYTE = 1 << 20          # блокируется байт далеко за текстом «кто держит» — текст читают другие процессы
_GUARD = threading.Lock()
_STATE: dict[str, dict] = {}  # путь замка → {"rlock", "fh", "depth"}


class LockBusy(RuntimeError):
    """Замок не взят за отведённое время — файл сейчас записывает другая задача."""


def _try_os_lock(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(_LOCK_BYTE)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


def _os_unlock(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(_LOCK_BYTE)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass


def holder_note(lock_path: "str | Path") -> str:
    """Кто держит замок (по записи в файле-замке): «процесс 1234, с 12:30:05» или «»."""
    try:
        with open(lock_path, "rb") as f:
            txt = f.read(200).decode("utf-8", "replace").strip()
    except OSError:
        return ""
    return txt.splitlines()[0][:120] if txt else ""


@contextlib.contextmanager
def file_lock(lock_path: "str | Path", *, timeout: float = 15.0, poll: float = 0.05, what: str = "файл"):
    """with file_lock(путь_замка, what="реестр показателей"): … — чтение-изменение-запись под общим замком
    всех процессов. Не взят за timeout секунд — LockBusy."""
    lp = Path(lock_path)
    key = str(lp)
    with _GUARD:
        st = _STATE.setdefault(key, {"rlock": threading.RLock(), "fh": None, "depth": 0})
    t_end = time.monotonic() + max(0.0, float(timeout))
    if not st["rlock"].acquire(timeout=max(0.0, float(timeout))):
        raise LockBusy(f"{what} сейчас записывает другая задача этой программы — подождите несколько секунд и "
                       f"повторите")
    try:
        if st["depth"] == 0:
            lp.parent.mkdir(parents=True, exist_ok=True)
            # круг 2 (R-D63-06): файл-замок может держать открытым посторонняя программа (антивирус, синхронизация,
            # просмотр) — раньше это давало сразу «[Errno 13] Permission denied: '…registry.json.lock'»
            while True:
                try:
                    fh = open(lp, "a+b")
                    break
                except OSError as e:
                    if time.monotonic() >= t_end:
                        raise LockBusy(
                            f"{what}: служебный файл «{lp.name}» держит открытым другая программа (антивирус, "
                            f"синхронизация или просмотр файла) — за {float(timeout):g} с он не освободился. "
                            f"Подождите и повторите; если повторяется — закройте программу, которая его держит"
                        ) from e
                    time.sleep(poll)
            try:
                while not _try_os_lock(fh):
                    if time.monotonic() >= t_end:
                        who = holder_note(lp)
                        raise LockBusy(
                            f"{what} сейчас записывает другая задача" + (f" ({who})" if who else "")
                            + f" — за {float(timeout):g} с она не закончила. Подождите и повторите; если так "
                              f"повторяется — дождитесь конца индексации или перезапустите программу")
                    time.sleep(poll)
                try:                                   # «кто держит» — для сообщения другому процессу
                    fh.seek(0)
                    fh.truncate(0)
                    fh.write(f"процесс {os.getpid()}, с {datetime.now():%H:%M:%S}\n".encode("utf-8"))
                    fh.flush()
                except OSError:
                    pass
            except BaseException:
                fh.close()
                raise
            st["fh"] = fh
        st["depth"] += 1
        try:
            yield
        finally:
            st["depth"] -= 1
            if st["depth"] == 0 and st["fh"] is not None:
                _os_unlock(st["fh"])
                try:
                    st["fh"].close()
                except OSError:
                    pass
                st["fh"] = None
    finally:
        st["rlock"].release()
