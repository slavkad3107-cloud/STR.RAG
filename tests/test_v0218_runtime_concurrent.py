"""Параллельная подготовка и прерывания. Только учебные каталоги и файлы."""

from concurrent.futures import ThreadPoolExecutor
import errno
import os
from pathlib import Path

import pytest

from scripts import check_install, start_checked as launcher


def previous(tmp_path):
    old = tmp_path / "env-previous"
    old.mkdir()
    (old / "marker").write_bytes(b"old")
    pointer = tmp_path / ("python311-" + "a" * 64 + ".txt")
    pointer.write_bytes(old.name.encode("ascii"))
    return pointer, old


def test_preparation_lock_is_per_bundle_and_released_after_selection(tmp_path):
    pointer, old = previous(tmp_path)

    def create(target):
        with launcher._selection() as new:
            return new(tmp_path, target)

    with ThreadPoolExecutor(max_workers=1) as pool, launcher._selection() as allocate:
        first = allocate(tmp_path, pointer)
        with pytest.raises(RuntimeError, match="подготовка"):
            pool.submit(create, pointer).result(timeout=3)
        assert pointer.read_text("ascii") == old.name
        another = tmp_path / ("python311-" + "b" * 64 + ".txt")
        assert pool.submit(create, another).result(timeout=3).name == another.read_text("ascii")
    assert pointer.read_text("ascii") == first.name
    assert create(pointer) != first and first.is_dir()
    assert (old / "marker").read_bytes() == b"old"


def test_another_selection_does_not_make_a_published_folder_disposable(tmp_path, monkeypatch):
    pointer, old = previous(tmp_path)
    other = tmp_path / "env-other"
    other.mkdir()
    select = launcher._select
    readers = []

    def interrupted(folder, target):
        select(folder, target)
        readers.append(tmp_path / target.read_text("ascii") / "in-use")
        # Ещё один запуск успел выбрать другую среду.
        staged = other / "new.txt"
        staged.write_bytes(other.name.encode("ascii"))
        os.replace(staged, target)
        raise KeyboardInterrupt

    monkeypatch.setattr(launcher, "_select", interrupted)
    with pytest.raises(KeyboardInterrupt):
        with launcher._selection() as allocate:
            (allocate(tmp_path, pointer) / "in-use").write_bytes(b"active")
    assert readers[0].read_bytes() == b"active"
    assert pointer.read_text("ascii") == other.name
    assert (old / "marker").read_bytes() == b"old"


@pytest.mark.parametrize("running", [False, True])
def test_late_abort_retains_only_an_environment_still_in_use(tmp_path, running):
    pointer, old = previous(tmp_path)
    with pytest.raises(RuntimeError, match="late"):
        with launcher._selection() as allocate:
            assert allocate.in_use is False
            venv = allocate(tmp_path, pointer)
            allocate.in_use = True
            if not running:
                allocate.in_use = False
            raise RuntimeError("late")
    assert venv.exists() == running
    assert pointer.read_text("ascii") == old.name
    assert (old / "marker").read_bytes() == b"old"
    with launcher._selection() as allocate:
        assert allocate(tmp_path, pointer) != venv


def test_enospc_before_new_environment_does_not_lose_previous(tmp_path, monkeypatch):
    pointer, old = previous(tmp_path)
    write = Path.write_text

    def full(path, *args, **kwargs):
        if path.name == getattr(launcher, "_PENDING", "chosen.txt"):
            raise OSError(errno.ENOSPC, "full")
        return write(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", full)
    with pytest.raises(OSError) as exc:
        with launcher._selection() as allocate:
            allocate(tmp_path, pointer)
    assert exc.value.errno == errno.ENOSPC
    assert set(tmp_path.iterdir()) == {old, pointer}
    assert pointer.read_text("ascii") == old.name


def test_do_not_unpack_again_if_another_start_finished_during_check(tmp_path, monkeypatch):
    pointer, old = previous(tmp_path)
    second = tmp_path / "env-second"
    second.mkdir()

    def changed(*args):
        pointer.write_bytes(second.name.encode("ascii"))
        return False

    monkeypatch.setattr(check_install, "release_errors", lambda app: [])
    monkeypatch.setattr(launcher, "_check", changed)
    monkeypatch.setattr(launcher, "wheel_archive", lambda *a: pytest.fail("Повторная распаковка"))
    with pytest.raises(RuntimeError, match="повторите|Повторите"):
        launcher.runtime(tmp_path, tmp_path, "a" * 64, tmp_path, {})
    assert set(tmp_path.iterdir()) == {old, second, pointer}
    assert pointer.read_text("ascii") == second.name
