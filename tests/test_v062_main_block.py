# -*- coding: utf-8 -*-
"""v0.62: блок `if __name__ == "__main__":` — последний в модуле.

Генерация раздела, поиск ответов, индексация и перевыпуск сдаточных запускаются как `python -m <модуль>`.
Код, дописанный ПОСЛЕ этого блока, при таком запуске ещё не определён → NameError в фоновом процессе, а тесты
(которые импортируют модуль целиком) этого не видят. Так было при слиянии веток аудита v0.62."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_MAIN_RX = re.compile(r'^if __name__ == ["\']__main__["\']\s*:')


def _modules():
    for pat in ("pmoos/**/*.py", "app/**/*.py", "modules/*.py", "scripts/*.py"):
        yield from sorted(ROOT.glob(pat))


def test_main_block_is_last_everywhere():
    bad = []
    for p in _modules():
        lines = p.read_text(encoding="utf-8").splitlines()
        idx = [i for i, ln in enumerate(lines) if _MAIN_RX.match(ln)]
        if not idx:
            continue
        j = idx[-1] + 1
        while j < len(lines) and (lines[j].startswith((" ", "\t")) or not lines[j].strip()):
            j += 1
        if any(ln.strip() for ln in lines[j:]):
            bad.append(f"{p.relative_to(ROOT)}: строка {j + 1}")
    assert bad == [], bad


@pytest.mark.parametrize("mod, args", [
    ("pmoos.output.answers_table", ["__НЕТ_ТАКОГО_ОБЪЕКТА__"]),
    ("pmoos.pipeline.section_gen", ["--help"]),
])
def test_background_entry_points_start_without_name_error(mod, args, tmp_path):
    env = {"PMOOS_DATA_DIR": str(tmp_path), "PYTHONIOENCODING": "utf-8", "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    r = subprocess.run([sys.executable, "-m", mod, *args], cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    assert "NameError" not in (r.stderr or "") + (r.stdout or ""), r.stderr[-2000:]
