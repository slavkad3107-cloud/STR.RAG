# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-12: bat-файлы всегда с CRLF (в рабочей копии, при выгрузке из git
и в выпуске). С LF cmd.exe режет строки: install.bat из zip GitHub не работал вовсе."""
from __future__ import annotations

import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _bats():
    return sorted(ROOT.glob("*.bat")) + sorted(ROOT.glob("*.cmd"))


def test_d12_every_bat_is_crlf_only():
    assert _bats()
    for bat in _bats():
        data = bat.read_bytes()
        assert data.count(b"\n") == data.count(b"\r\n"), f"{bat.name}: есть переводы строк LF"


def _git(*args):
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("не git-копия (папка выпуска)")
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, timeout=60)


def test_d12_gitattributes_force_crlf_for_bat():
    for bat in _bats():
        r = _git("check-attr", "eol", "--", bat.name)
        assert r.stdout.decode("utf-8", "replace").strip().endswith("eol: crlf"), r.stdout


def test_d12_git_archive_gives_crlf():
    """Архив, как его делает GitHub (git archive на Linux: core.eol=lf, autocrlf=false), — install.bat
    с CRLF. (Git для Windows по умолчанию даёт CRLF при text=auto — поэтому eol задаётся явно.)"""
    r = _git("-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "--worktree-attributes", "--format=tar", "HEAD",
             "install.bat")
    assert r.returncode == 0, r.stderr
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tf:
        data = tf.extractfile("install.bat").read()
    assert data.count(b"\n") == data.count(b"\r\n") > 10


def test_d12_build_release_rejects_lf_bat(tmp_path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import importlib
    br = importlib.import_module("build_release")
    (tmp_path / "ok.bat").write_bytes(b"@echo off\r\necho 1\r\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "bad.cmd").write_bytes(b"@echo off\r\necho 1\n")
    (tmp_path / "note.txt").write_bytes(b"lf\n")
    assert br.bat_lf_problems(tmp_path) == ["sub/bad.cmd"]
