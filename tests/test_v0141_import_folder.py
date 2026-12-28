"""Краткий отказ Windows в конце распаковки архива."""
from pathlib import Path
import time

import pytest

from pmoos import projects


@pytest.mark.parametrize("error,failures", [(5, 1), (32, 2), (33, 5), (5, 6), (None, 1)])
def test_transient_directory(tmp_path, monkeypatch, error, failures):
    source, dest = tmp_path / "data", tmp_path / "project"
    source.mkdir()
    (source / "value").write_bytes(b"copy")
    rename = Path.rename
    calls, waits = [], []

    def blocked(path, target):
        calls.append(path)
        if len(calls) <= failures:
            exc = PermissionError("busy")
            exc.winerror = error
            raise exc
        return rename(path, target)

    monkeypatch.setattr(Path, "rename", blocked)
    monkeypatch.setattr(time, "sleep", waits.append)
    if failures >= 6 or error is None:
        with pytest.raises(PermissionError, match="права доступа" if error else "busy"):
            projects._move_import(source, dest)
        assert not dest.exists() and (source / "value").read_bytes() == b"copy"
        assert len(waits) == failures - 1
    else:
        projects._move_import(source, dest)
        assert not source.exists() and (dest / "value").read_bytes() == b"copy"
        assert len(waits) == failures
    assert len(calls) == len(waits) + 1 and sum(waits) < 1.3


def test_competing_folder_during_retry(tmp_path, monkeypatch):
    source, dest = tmp_path / "data", tmp_path / "project"
    source.mkdir()
    (source / "value").write_bytes(b"copy")

    def blocked(path, target):
        exc = PermissionError("busy")
        exc.winerror = 5
        raise exc

    def another_owner(delay):
        dest.mkdir()
        (dest / "value").write_bytes(b"original")

    monkeypatch.setattr(Path, "rename", blocked)
    monkeypatch.setattr(time, "sleep", another_owner)
    with pytest.raises(FileExistsError, match="уже появилась"):
        projects._move_import(source, dest)
    assert (dest / "value").read_bytes() == b"original"
    assert (source / "value").read_bytes() == b"copy"
