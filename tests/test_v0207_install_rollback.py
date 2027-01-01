"""Откат библиотек на локальных копиях. Не запускать установку или модели."""

from pathlib import Path
import os
import subprocess
import venv

import pytest

from scripts import install_runtime


def _state(root):
    current = root / "venv"
    previous = root / "_runtime_history/previous_20250101"
    for folder in (current, previous):
        folder.mkdir(parents=True)
        (folder / "pyvenv.cfg").write_bytes(b"fixture")
    (current / "marker").write_bytes(b"current")
    (previous / "marker").write_bytes(b"previous")
    (root / "projects.json").write_bytes(b"project")
    return current, previous


def _snapshot(root):
    return {f.relative_to(root): f.read_bytes() for f in root.rglob("*") if f.is_file()}


@pytest.mark.parametrize("reason", ["missing", "cannot_run", "timeout", "wrong_version"])
def test_failed_backup_probe_keeps_current_install_and_backup(tmp_path, monkeypatch, reason):
    _, previous = _state(tmp_path)
    if reason != "missing":
        (previous / "Scripts").mkdir()
        (previous / "Scripts/python.exe").write_bytes(b"fixture")

    def fail_probe(command, **kwargs):
        assert reason != "missing"
        assert Path(command[0]).parent.parent == previous
        if reason == "cannot_run":
            raise OSError("fixture")
        if reason == "timeout":
            raise subprocess.TimeoutExpired(command, 30)
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(install_runtime.subprocess, "run", fail_probe)
    before = _snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="Откат отменён.*сохранено"):
        install_runtime.rollback(tmp_path)
    assert _snapshot(tmp_path) == before


@pytest.mark.skipif(os.name != "nt", reason="Windows")
def test_backup_needs_python_and_basic_modules_before_replacing_current(tmp_path):
    current, previous = _state(tmp_path)
    venv.EnvBuilder(with_pip=False).create(previous)
    before = _snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="основные библиотеки"):
        install_runtime.rollback(tmp_path)
    assert _snapshot(tmp_path) == before
    # Формально модуль есть, но при загрузке не работает его зависимость.
    libs = previous / "Lib/site-packages"
    for name in (
        "yaml",
        "docx",
        "fitz",
        "openpyxl",
        "qdrant_client",
        "torch",
        "sentence_transformers",
        "rank_bm25",
    ):
        (libs / f"{name}.py").touch()
    (libs / "yaml.py").write_bytes(b"raise ImportError('fixture')")
    before = _snapshot(tmp_path)
    with pytest.raises(RuntimeError, match="основные библиотеки"):
        install_runtime.rollback(tmp_path)
    assert _snapshot(tmp_path) == before
    (libs / "yaml.py").write_bytes(b"")
    install_runtime.rollback(tmp_path)
    assert (current / "marker").read_bytes() == b"previous"
    (kept,) = previous.parent.glob("replaced_*")
    assert (kept / "marker").read_bytes() == b"current"
    assert (tmp_path / "projects.json").read_bytes() == b"project"
