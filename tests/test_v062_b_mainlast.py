# -*- coding: utf-8 -*-
"""v0.62, аудит B: модули, которые запускаются как «python -m …» (генерация из интерфейса — pmoos.pipeline.section_gen,
перевыпуск сдаточных — pmoos.output.answers_table), — блок «if __name__ == "__main__"» последний в файле: код, дописанный
после него, при таком запуске ещё не определён (NameError). Тесты, импортирующие модуль, этого не видят."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("rel", ["pmoos/pipeline/section_gen.py", "pmoos/output/answers_table.py",
                                 "pmoos/pipeline/block1_answers.py", "pmoos/output/docx_writer.py",
                                 "pmoos/pipeline/volumes.py"])
def test_main_block_is_last(rel):
    tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
    mains = [i for i, n in enumerate(tree.body) if isinstance(n, ast.If) and isinstance(n.test, ast.Compare)
             and isinstance(n.test.left, ast.Name) and n.test.left.id == "__name__"]
    assert not mains or mains[-1] == len(tree.body) - 1, f"{rel}: после блока __main__ есть код"
