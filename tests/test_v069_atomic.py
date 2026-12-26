"""Повтор записи состояния при временной блокировке файла в Windows."""
import os
import time

import pytest

from pmoos.output.docx_writer import _atomic_save


@pytest.mark.parametrize("winerror,blocks,tries", [(5, 2, 3), (32, 1, 2), (33, 8, 6), (19, 1, 1)])
def test_locked_destination(tmp_path, monkeypatch, winerror, blocks, tries):
    dest = tmp_path / "review.json"
    dest.write_bytes(b"old")
    calls = []
    writes = []
    replace = os.replace

    def blocked(tmp, path):
        assert path.read_bytes() == b"old"
        calls.append(tmp)
        if len(calls) <= blocks:
            err = PermissionError("locked")
            err.winerror = winerror
            raise err
        replace(tmp, path)

    def write(tmp):
        writes.append(tmp)
        tmp.write_bytes(b"new")

    monkeypatch.setattr(os, "replace", blocked)
    monkeypatch.setattr(time, "sleep", lambda _: None)
    if blocks >= tries:
        with pytest.raises(PermissionError):
            _atomic_save(dest, write)
        assert dest.read_bytes() == b"old"
    else:
        _atomic_save(dest, write)
        assert dest.read_bytes() == b"new"
    assert len(writes) == 1 and calls == writes * tries
    assert list(tmp_path.iterdir()) == [dest]


def test_nested_writes_are_isolated(tmp_path):
    dest = tmp_path / "state.json"

    def outer(tmp):
        tmp.write_bytes(b"outer")
        _atomic_save(dest, lambda inner: inner.write_bytes(b"inner"))
        assert dest.read_bytes() == b"inner"

    _atomic_save(dest, outer)
    assert dest.read_bytes() == b"outer"
    assert list(tmp_path.iterdir()) == [dest]
