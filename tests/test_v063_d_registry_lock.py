"""v0.63, D-09 (остаток): общий файловый замок на запись registry.json для всех процессов.

Интерфейс (процесс сервера) и автосбор показателей в конце индексации (отдельный процесс) пишут один файл. Замок потока
из v0.62 между процессами не действует: значение, вписанное вручную в ту долю секунды, когда автосбор записывает свою
копию, пропадало. Тесты — с НАСТОЯЩИМ вторым процессом (subprocess), без моделей и сети."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
P = "Замок"


def _child(code: str) -> subprocess.Popen:
    """Второй процесс с тем же каталогом данных (PMOOS_DATA_DIR теста)."""
    pre = textwrap.dedent(f"""
        import sys, time, os
        sys.path.insert(0, {str(ROOT)!r})
        sys.dont_write_bytecode = True
        from pathlib import Path
        import pmoos.data.registry as R
        P = {P!r}
        FLAG = Path(os.environ["PMOOS_DATA_DIR"]) / "child.flag"
    """)
    return subprocess.Popen([sys.executable, "-c", pre + textwrap.dedent(code)], cwd=str(ROOT),
                            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def _wait_flag(proc: subprocess.Popen, sec: float = 30.0) -> Path:
    flag = Path(os.environ["PMOOS_DATA_DIR"]) / "child.flag"
    t0 = time.monotonic()
    while not flag.exists():
        if proc.poll() is not None or time.monotonic() - t0 > sec:
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            pytest.fail(f"второй процесс не дошёл до отметки (код {proc.poll()}): {out[-800:]}")
        time.sleep(0.02)
    return flag


def _finish(proc: subprocess.Popen) -> str:
    out, _ = proc.communicate(timeout=60)
    txt = out.decode("utf-8", "replace")
    assert proc.returncode == 0, txt[-800:]
    return txt


def test_d09_manual_value_survives_collect_in_other_process():
    """Автосбор в другом процессе дошёл до записи своей копии; в этот миг эксперт вписывает значение. На main
    (v0.62) значение пропадало: сбор перечитал реестр ДО ввода, а записал ПОСЛЕ."""
    import pmoos.data.registry as R
    key = R.INDICATORS[0]["key"]
    R.set_value(P, R.INDICATORS[1]["key"], "7")            # реестр уже существует
    proc = _child("""
        import pmoos.index.vectorstore as V

        class _Client:
            def scroll(self, **k):
                return [], None

        class FakeStore:
            def __init__(self, cfg, dim): pass
            def client(self): return _Client()
            def close(self): pass
        V.VectorStore = FakeStore
        R.render_source_page = lambda *a, **k: b""
        _real_save = R.save_registry

        def slow_save(project, reg):                       # медленный диск: между «перечитал» и «записал» — 1,5 с
            FLAG.write_text("saving", encoding="utf-8")
            time.sleep(1.5)
            _real_save(project, reg)
        R.save_registry = slow_save
        R.extract_from_index(P, cfg=object())
        print("collected")
    """)
    _wait_flag(proc)
    R.set_value(P, key, "5,92")                            # эксперт вписал значение, пока другой процесс пишет реестр
    _finish(proc)
    rec = R.load_registry(P)["indicators"][key]
    assert rec.get("value") == "5.92" and rec.get("source") == "manual"
    assert R.load_registry(P)["indicators"][R.INDICATORS[1]["key"]]["value"] == "7"


def test_d09_lock_waits_for_other_process_and_times_out_with_clear_message(monkeypatch):
    import pmoos.data.registry as R
    from pmoos.core.filelock import LockBusy
    key = R.INDICATORS[0]["key"]
    proc = _child("""
        with R.registry_lock(P):
            FLAG.write_text(str(os.getpid()), encoding="utf-8")
            time.sleep(3.0)
        print("released")
    """)
    holder = _wait_flag(proc).read_text(encoding="utf-8")   # pid процесса-держателя (у venv python.exe — запускалка)
    monkeypatch.setattr(R, "REG_LOCK_TIMEOUT", 0.4)
    with pytest.raises(LockBusy) as ei:                    # не взят за отведённое время — понятный отказ, не запись
        R.set_value(P, key, "1")
    msg = str(ei.value)
    assert "реестр показателей" in msg and f"процесс {holder}" in msg and "повторите" in msg
    assert not (R.load_registry(P).get("indicators") or {}).get(key, {}).get("value")
    monkeypatch.setattr(R, "REG_LOCK_TIMEOUT", 20.0)
    t0 = time.monotonic()
    R.set_value(P, key, "2")                               # ждёт, пока второй процесс отпустит, и записывает
    assert time.monotonic() - t0 > 0.5
    _finish(proc)
    assert R.load_registry(P)["indicators"][key]["value"] == "2"


def test_d09_lock_of_dead_process_does_not_block():
    """Процесс умер, держа замок (убит, закрыли окно): замок ОС снят вместе с процессом — ждать нечего."""
    import pmoos.data.registry as R
    key = R.INDICATORS[0]["key"]
    proc = _child("""
        with R.registry_lock(P):
            FLAG.write_text("locked", encoding="utf-8")
            time.sleep(120)
    """)
    _wait_flag(proc)
    proc.kill()
    proc.wait(timeout=30)
    t0 = time.monotonic()
    R.set_value(P, key, "3")
    assert time.monotonic() - t0 < 5.0
    assert R.load_registry(P)["indicators"][key]["value"] == "3"
    lock = R.registry_path(P).with_name("registry.json.lock")
    assert lock.exists()                                   # файл-замок остался, но никого не держит


def test_d09_lock_reentrant_and_threads_in_one_process():
    import threading
    import pmoos.data.registry as R
    keys = [m["key"] for m in R.INDICATORS[:4]]
    with R.registry_lock(P):
        with R.registry_lock(P):                           # повторный вход того же потока — без взаимной блокировки
            R.set_value(P, keys[0], "10")
    errs: list = []

    def work(k, v):
        try:
            for _ in range(15):
                R.set_value(P, k, v)
        except Exception as e:  # noqa: BLE001
            errs.append(e)
    th = [threading.Thread(target=work, args=(k, str(i + 1))) for i, k in enumerate(keys)]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert not errs
    inds = R.load_registry(P)["indicators"]
    assert [inds[k]["value"] for k in keys] == ["1", "2", "3", "4"]
    json.loads(R.registry_path(P).read_text(encoding="utf-8"))   # файл цел
