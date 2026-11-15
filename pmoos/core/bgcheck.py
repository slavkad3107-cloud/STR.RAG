# -*- coding: utf-8 -*-
"""D-08 (v0.62): фоновый процесс умер сразу после запуска — причина видна пользователю.

Раньше: Popen без проверки; ребёнок падал на импорте (ModuleNotFoundError, битый venv,
антивирус), состояние 15 минут висело «starting: Запуск фонового процесса…», потом
«прервался — готовое сохранено, повторный запуск продолжит». Причина была только в журнале,
который интерфейс не показывал.

Теперь: через 2,5 с после запуска проверяется, жив ли ребёнок; умер, а состояние так и осталось
«starting»/«running» — статус «error» и последние строки журнала в сообщении.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable

START_CHECK_SEC = 2.5


def log_tail(path: "str | Path", n: int = 5, max_bytes: int = 65536) -> list[str]:
    """Последние n непустых строк журнала (читается только хвост файла; [] — файла нет)."""
    p = Path(path)
    try:
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            data = f.read()
    except OSError:
        return []
    lines = [ln.rstrip() for ln in data.decode("utf-8", errors="replace").replace("\r", "").split("\n")]
    lines = [ln for ln in lines if ln.strip()]
    return lines[-n:] if n else lines


def _pid_alive(pid: int) -> bool:
    try:
        from ..index.indexer import _pid_alive as alive
        return bool(alive(pid))
    except Exception:  # noqa: BLE001
        return False


def dead_start_message(label: str, rc: Any, log_path: "str | Path") -> str:
    tail = log_tail(log_path, 5)
    return (f"⚠ {label}: фоновый процесс завершился сразу после запуска (код {rc}) — работа не началась."
            + ("\nПоследние строки журнала:\n" + "\n".join(tail) if tail else "")
            + f"\nЖурнал целиком — кнопка «Журнал» (файл {log_path}).")


def check_started(proc: Any, *, read_state: Callable[[], dict], write_state: Callable[[dict], Any],
                  log_path: "str | Path", label: str, delay: float = START_CHECK_SEC) -> bool:
    """Подождать до delay с; если ребёнок вышел, а состояние осталось «starting»/«running» его же
    запуска (pid 0, pid ребёнка или мёртвый pid) — записать «error» с хвостом журнала.
    Вернуть True, если записана ошибка. Нормально и быстро завершившийся ребёнок (сам записал
    done/paused/error) не трогается."""
    t_end = time.monotonic() + max(0.0, delay)
    while time.monotonic() < t_end:
        if proc.poll() is not None:
            break
        time.sleep(0.2)
    rc = proc.poll()
    if rc is None:
        return False
    try:
        st = read_state() or {}
    except Exception:  # noqa: BLE001
        return False
    if st.get("status") not in ("starting", "running"):
        return False
    pid = int(st.get("pid") or 0)
    if pid and pid != getattr(proc, "pid", -1) and _pid_alive(pid):
        return False                      # это уже другой, живой запуск
    st.update({"status": "error", "pid": 0, "message": dead_start_message(label, rc, log_path)})
    try:
        write_state(st)
    except Exception:  # noqa: BLE001
        return False
    return True


def watch_start(proc: Any, **kw: Any) -> threading.Thread:
    """То же в фоновом потоке — ответ интерфейсу не задерживается."""
    th = threading.Thread(target=check_started, args=(proc,), kwargs=kw, daemon=True)
    th.start()
    return th
