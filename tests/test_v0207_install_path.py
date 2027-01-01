"""Первый запуск ZIP в Windows. Только локальные команды, без загрузки пакетов."""

import os
from pathlib import Path
import subprocess
import sys
import venv

import pytest


ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows")


def _installer(tmp_path, paths, *, full=True):
    app = tmp_path / "Загрузки СтройРАГ"
    app.mkdir()
    (app / "install.bat").write_bytes((ROOT / "install.bat").read_bytes())
    # Печать маркера вместо реальной установки. В тесте невозможен запуск pip.
    (app / "scripts").mkdir()
    (app / "scripts/install_runtime.py").write_text(
        "import sys; print('selected', sys.executable, *sys.argv[1:])", encoding="utf-8"
    )
    (app / "scripts/check_install.py").write_bytes((ROOT / "scripts/check_install.py").read_bytes())
    (app / "pmoos/core").mkdir(parents=True)
    (app / "pmoos/paths.py").touch()
    if full:
        (app / "pmoos/core/filelock.py").touch()
    env = {k: os.environ[k] for k in ("SystemRoot", "COMSPEC", "WINDIR", "PATHEXT")}
    for key in (
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "TEMP",
        "TMP",
        "PMOOS_DATA_DIR",
        "STRRAG_RELEASES_DIR",
        "OneDrive",
        "HOME",
        "ECODOC_HOME",
        "ECODOC_WORKSPACE",
        "ECODOC_RESULTS",
        "ECODOC_REVISOR_DIR",
        "ECODOC_FEEDBACK_DIR",
    ):
        p = tmp_path / key
        p.mkdir(exist_ok=True)
        env[key] = str(p)
    paths = [*paths, Path(env["SystemRoot"]) / "System32"]
    env.update(PATH=os.pathsep.join(map(str, paths)), PIP_NO_INDEX="1", PIP_CONFIG_FILE=os.devnull)
    result = subprocess.run(
        [env["COMSPEC"], "/d", "/c", "install.bat", "--offline", "--packages-only"],
        cwd=app,
        env=env,
        input=b"\r\n",
        capture_output=True,
        timeout=30,
    )
    assert not list(Path(env["PMOOS_DATA_DIR"]).iterdir())
    return result.returncode, result.stdout.decode("utf8", "replace"), result.stderr.decode("utf8", "replace")


def _python(tmp_path, broken):
    root = tmp_path / ("Устаревший Python" if broken else "Локальный Python")
    venv.EnvBuilder(with_pip=False).create(root)
    if broken:
        (root / "pyvenv.cfg").write_text(f"home = {root / 'absent'}\n", encoding="utf-8")
    return root / "Scripts"


@pytest.mark.parametrize("broken", [True, False])
def test_unavailable_python_has_actionable_message(tmp_path, broken):
    rc, message, error = _installer(tmp_path, [_python(tmp_path, True)] if broken else [tmp_path])
    assert rc == 1 and not error and "selected" not in message
    assert "64-разрядный Python 3.10-3.12" in message and "Add Python to PATH" in message
    assert "заново откройте install.bat" in message


def test_second_interpreter_in_russian_path_gets_all_arguments(tmp_path):
    broken, good = _python(tmp_path, True), _python(tmp_path, False)
    rc, message, error = _installer(tmp_path, [broken, good, Path(sys.executable).parent])
    assert rc == 0 and not error
    assert f"selected {good / 'python.exe'} --offline --packages-only" in message


def test_incomplete_release_points_to_clean_extraction(tmp_path):
    rc, message, error = _installer(tmp_path, [Path(sys.executable).parent], full=False)
    assert rc == 1 and not error and "selected" not in message
    assert "распакуйте ZIP в новую папку" in message
