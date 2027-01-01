"""Только учебные окружения, без установки программ и обращения к сети."""

import hashlib
from pathlib import Path
import subprocess
import zipfile

import pytest

from scripts import check_install, start_checked as launcher


@pytest.mark.parametrize(
    "stop",
    [
        "venv",
        "install",
        "check",
        "interrupt",
        "imports",
        "switch",
        "committed",
        "success",
        "reuse",
    ],
)
def test_abort_discards_only_unselected_new_environment(tmp_path, monkeypatch, stop):
    kit = tmp_path / "Программа"
    kit.mkdir()
    wheels = kit / "Библиотеки_Python311_Win64.zip"
    with zipfile.ZipFile(wheels, "w") as archive:
        archive.writestr("demo.whl", b"fixture only")
    digest = hashlib.sha256(wheels.read_bytes()).hexdigest()
    cache = tmp_path / "Среды"
    previous, other = cache / "env-previous", cache / "env-other"
    for folder in (previous, other):
        folder.mkdir(parents=True)
        (folder / "test").write_bytes(b"old")
    pointer = cache / f"python311-{digest}.txt"
    pointer.write_bytes(previous.name.encode("ascii"))
    monkeypatch.setattr(check_install, "release_errors", lambda app: [])
    selected = launcher._select
    created = []

    def run(args, **kw):
        if "venv" in args:
            folder = Path(args[-1])
            created.append(folder)
            (folder / "test").write_bytes(b"new")
        if "install" in args and stop == "interrupt":
            raise KeyboardInterrupt
        if stop in ("venv", "install", "check") and stop in args:
            raise subprocess.CalledProcessError(1, args)

    def choose(venv, target):
        if stop == "switch":
            raise PermissionError("test switch")
        selected(venv, target)
        if stop == "committed":
            raise KeyboardInterrupt

    def check(exe, app, env):
        return stop == "reuse" if previous in exe.parents else stop != "imports"

    monkeypatch.setattr(launcher.subprocess, "run", run)
    monkeypatch.setattr(launcher, "_select", choose)
    monkeypatch.setattr(launcher, "_check", check)
    run_args = kit, tmp_path, digest, cache, {}
    errors = {
        "interrupt": KeyboardInterrupt,
        "committed": KeyboardInterrupt,
        "imports": RuntimeError,
        "switch": PermissionError,
    }
    installed = stop in ("success", "committed")
    for _ in range(1 if installed or stop == "reuse" else 3):
        if stop in ("success", "reuse"):
            exe = launcher.runtime(*run_args)
            assert exe.parent.parent.name == pointer.read_text("ascii")
        else:
            with pytest.raises(errors.get(stop, subprocess.CalledProcessError)):
                launcher.runtime(*run_args)
        kept = {previous, other, pointer}
        if installed:
            kept.add(created[-1])
            assert (created[-1] / "test").read_bytes() == b"new"
        assert set(cache.iterdir()) == kept
        assert pointer.read_text("ascii") == (created[-1].name if installed else previous.name)
        assert all((folder / "test").read_bytes() == b"old" for folder in (previous, other))
        assert bool(created) == (stop != "reuse")


def test_abort_while_validating_profile(tmp_path):
    with pytest.raises(ValueError, match="profile"):
        with launcher._selection() as new:
            folder = new(tmp_path, tmp_path / "pointer")
            (folder / "test").write_bytes(b"new")
            raise ValueError("profile")
    assert not folder.exists()


def test_directory_identity_mismatch_keeps_files(tmp_path):
    folder = tmp_path / "env-new"
    folder.mkdir()
    marker = folder / "test"
    marker.write_bytes(b"untouched")
    launcher._discard_new(folder, tmp_path / "pointer", tmp_path.lstat())
    assert marker.read_bytes() == b"untouched"


def test_cleanup_failure_reports_path_without_masking_original_error(tmp_path, monkeypatch, capsys):
    def locked(path):
        raise PermissionError("test lock")

    monkeypatch.setattr(launcher.shutil, "rmtree", locked)
    with pytest.raises(RuntimeError, match="initial failure"):
        with launcher._selection() as new:
            folder = new(tmp_path, tmp_path / "pointer")
            raise RuntimeError("initial failure")
    assert folder.is_dir()
    assert str(folder) in capsys.readouterr().err
