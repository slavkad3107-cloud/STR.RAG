# -*- coding: utf-8 -*-
"""v0.63, исполнитель D: пускач СТРОЙРАГ.bat. Проверка настоящих bat-файлов собранного выпуска v0.62.0 на песочнице
(отчёт D_падения\ИСПРАВЛЕНИЯ_v063.md, п. 4) показала: без окружения bat отвечал по-английски."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_d11_no_environment_message_is_russian_and_bat_matches_generator():
    raw = (ROOT / "СТРОЙРАГ.bat").read_bytes()
    txt = raw.decode("cp866")
    assert "Environment not found" not in txt                      # было: «[ERROR] Environment not found. Run install.bat first.»
    assert "[ОШИБКА] Окружение программы не найдено. Сначала запустите install.bat" in txt
    assert raw.count(b"\r\n") == raw.count(b"\n") and b"\r\r" not in raw       # только CRLF
    sys.path.insert(0, str(ROOT / "scripts"))
    import make_bats
    assert make_bats.build().encode("cp866") == raw


@pytest.mark.skipif(os.name != "nt", reason="bat-файл — Windows")
def test_d11_real_bat_without_environment_says_what_to_do(tmp_path):
    """Настоящий запуск bat в пустой песочнице: окружения нет — русское сообщение, код 1, сервер не запускается."""
    work = tmp_path / "app"
    work.mkdir()
    shutil.copy2(ROOT / "СТРОЙРАГ.bat", work / "СТРОЙРАГ.bat")
    data = tmp_path / "data"
    data.mkdir()
    env = dict(os.environ, PMOOS_DATA_DIR=str(data))
    r = subprocess.run(["cmd", "/c", str(work / "СТРОЙРАГ.bat")], cwd=str(work), env=env, stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60)
    out = r.stdout.decode("cp866", "replace")
    assert r.returncode == 1
    assert "[ОШИБКА] Окружение программы не найдено. Сначала запустите install.bat" in out
    assert not list(data.iterdir())                                # ничего не создано и не запущено
