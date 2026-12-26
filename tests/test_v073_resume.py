"""Подраздел не должен теряться из-за краткой блокировки файла при синхронизации."""
import os
from pathlib import Path

import pytest

from pmoos.pipeline import section_gen as gen
from pmoos.projects import register_project


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    name = "Промежуточное сохранение"
    register_project(name)
    return name


def _units(count):
    return {str(k): {"n": str(k), "text": "Подраздел " + str(k)} for k in range(1, count + 1)}


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_temporary_lock_retries_without_regeneration(project, monkeypatch, winerror):
    real = os.replace
    path = gen._partial_path(project)
    gen._save_partial(project, "a", _units(1))
    attempts = []

    def blocked(src, dst):
        if Path(dst) == path:
            attempts.append(src)
            if len(attempts) < 3:
                err = PermissionError("locked")
                err.winerror = winerror
                raise err
        real(src, dst)

    monkeypatch.setattr(os, "replace", blocked)
    gen._save_partial(project, "a", _units(3))
    assert len(attempts) == 3 and len(set(attempts)) == 1
    assert not gen._reserve_path(project).exists()
    assert gen._load_partial(project, "a") == _units(3)


def test_missing_commit_recovers_newest_matching_checkpoint(project, monkeypatch):
    path = gen._partial_path(project)
    gen._save_partial(project, "a", _units(1))
    previous = path.read_bytes()
    write = gen._write_snapshot

    def locked(p, payload):
        if path == p:
            raise PermissionError
        write(p, payload)

    with monkeypatch.context() as m:
        m.setattr(gen, "_write_snapshot", locked)
        gen._save_partial(project, "a", _units(3))
    assert path.read_bytes() == previous
    assert gen._load_partial(project, "a") == _units(3)
    assert gen._load_partial(project, "b") == {}
    gen._save_partial(project, "a", _units(4))
    assert gen._load_partial(project, "a") == _units(4)
    path.write_text("{", "utf-8")
    assert gen._load_partial(project, "a") == _units(3)


def test_both_writes_fail_stop_and_keep_last_success(project, monkeypatch):
    gen._save_partial(project, "a", _units(1))

    def full(*args):
        raise OSError("no space")

    monkeypatch.setattr(gen, "_write_snapshot", full)
    with pytest.raises(RuntimeError, match="Формирование остановлено"):
        gen._save_partial(project, "a", _units(2))
    assert gen._load_partial(project, "a") == _units(1)
    with pytest.raises(RuntimeError, match="источники подразделов"):
        gen._save_context(project, [], "", "")


@pytest.mark.parametrize("name", ["versions.json", "pk_scheme.json", "index_state.json", "content_sigs.json"])
def test_no_resume_against_changed_material(project, name):
    def signature(typ="линейный", indicators=""):
        return gen._partial_sig("OOS", "", [], project=project, object_type=typ, indicators_t=indicators)

    initial = signature()
    assert initial != signature("площадной")
    assert initial != signature(indicators="Объём работ изменён")
    (gen._partial_path(project).parent / name).write_text('{"revision": 2}', "utf-8")
    assert initial != signature()
