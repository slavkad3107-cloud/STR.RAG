"""Проверка смены библиотек после успешной проверки данных. Внешние команды подменены."""

import subprocess
import zipfile

import pytest

from scripts import check_install, start_checked as launcher
from test_v0154_review_profile import profile, sha, write


@pytest.mark.parametrize("outcome", ["new", "reuse", "pip", "imports", "profile", "manifest", "switch"])
def test_failed_preparation_keeps_prior_choice(tmp_path, monkeypatch, outcome):
    data, _, spec = profile(tmp_path)
    if outcome == "manifest":
        spec["manifest"] = "0" * 64
    kit = tmp_path / "Программа"
    kit.mkdir()
    top = "STR.RAG-v1.2.3"
    archive = kit / (top + ".zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(top + "/RELEASE.json", '{"version": "1.2.3"}')
    wheels = kit / "Библиотеки_Python311_Win64.zip"
    with zipfile.ZipFile(wheels, "w") as z:
        z.writestr("dummy.whl", b"fixture only")
    meta = dict(version="1.2.3", profile="separate", review=spec, archive=sha(archive), wheels=sha(wheels))
    write(kit / "Поставка.json", meta)
    previous = tmp_path / "STRRAG" / "runtime" / "env-previous"
    previous.mkdir(parents=True)
    pointer = previous.parent / ("python311-" + sha(wheels) + ".txt")
    pointer.write_text(previous.name, "ascii")
    (previous / "untouched").write_bytes(b"old")
    original_data = {p: sha(p) for p in data.rglob("*") if p.is_file()}
    attempts = []

    def check(exe, app, env):
        if previous in exe.parents:
            return outcome == "reuse"
        return outcome != "imports"

    def run(args, **kw):
        attempts.append(args)
        if outcome == "pip":
            raise subprocess.CalledProcessError(1, args)

    def switching(candidate, target):
        raise PermissionError("test switch")

    old_check = launcher.profile_check
    calls = []

    def validate(folder, token):
        if calls and outcome == "profile":
            raise ValueError("test profile")
        calls.append(folder)
        old_check(folder, token)

    monkeypatch.setattr(launcher.sys, "path", launcher.sys.path[:])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(check_install, "release_errors", lambda app: [])
    monkeypatch.setattr(launcher, "_check", check)
    monkeypatch.setattr(launcher, "profile_check", validate)
    monkeypatch.setattr(launcher.subprocess, "run", run)
    if outcome == "switch":
        monkeypatch.setattr(launcher, "_select", switching)
    errors = {
        "pip": subprocess.CalledProcessError,
        "imports": RuntimeError,
        "profile": ValueError,
        "manifest": ValueError,
        "switch": PermissionError,
    }
    if outcome in errors:
        with pytest.raises(errors[outcome]):
            launcher.prepare(kit, tmp_path / "stage", "1.2.3", review=True)
    else:
        _, exe, env = launcher.prepare(kit, tmp_path / "stage", "1.2.3", review=True)
        assert env["STRRAG_REVIEW_PROJECT"] == "Тест"
        assert exe.parent.parent.name == pointer.read_text("ascii")
    assert (pointer.read_text("ascii") != previous.name) == (outcome == "new")
    assert (not attempts) == (outcome == "reuse")
    assert (previous / "untouched").read_bytes() == b"old"
    assert original_data == {p: sha(p) for p in data.rglob("*") if p.is_file()}
