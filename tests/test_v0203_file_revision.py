"""Изменение данных с прежними размером и обеими датами."""

import os

from pmoos import file_revision as rev


def test_small_file_with_identical_change_and_write_times(tmp_path, monkeypatch):
    monkeypatch.setattr(rev, "_change", lambda *_: 12345)
    path = tmp_path / "example.dat"
    path.write_bytes(b"a" * 8192)
    stamp = rev.file_revision(path)
    assert rev.file_revision(path) == stamp
    old = path.stat()
    path.write_bytes(b"a" * 4096 + b"b" + b"a" * 4095)
    os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
    after = rev.file_revision(path)
    assert stamp[:-1] == after[:-1]
    assert stamp != after == rev.file_revision(path)
