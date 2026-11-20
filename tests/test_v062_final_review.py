# -*- coding: utf-8 -*-
"""v0.62, итоговая проверка сведённой версии (R-F-03, R-F-05, R-F-07, R-F-09)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pmoos.output import answers_table as AT
from pmoos.output import docx_writer as DW

ROOT = Path(__file__).resolve().parent.parent


def test_rf03_no_mark_inside_standing_mark():
    a = {"foreign_volume_refs": ["6.3"]}
    t = ("Протяжённость 3,82705 [◈ подставлено из источника ответа: том 6.3, стр. 22 — проверить] км; "
         "см. Том 6.3, приложение 4.2.")
    out = AT._mark_fvol(t, a)
    assert "том 6.3, стр. 22 — проверить]" in out                 # пометка подстановки цела, внутри неё ничего нет
    assert out.count(AT.MARK_FVOL) == 1 and f"Том 6.3 {AT.MARK_FVOL}, приложение 4.2" in out
    # без стоящих пометок — как раньше
    assert AT._mark_fvol("см. Том 6.3, приложение 4.2.", a) == f"см. Том 6.3 {AT.MARK_FVOL}, приложение 4.2."


@pytest.mark.parametrize("hint0, why, expect", [
    ("в «стало» посторонние символы (арабское письмо: «بناء») — проверить текст и внести вручную; место не принято",
     "в «стало» посторонние символы (арабское письмо: «بناء») — проверить текст", "место не принято"),
    ("адрес не сходится с томом; при замене: «было» — фрагмент таблицы: захватывает текст вне таблицы и ячейку таблицы",
     "«было» — фрагмент таблицы: захватывает текст вне таблицы и ячейку таблицы", "адрес не сходится с томом"),
    ("совсем другая причина; ещё одна", "«было» — фрагмент таблицы: захватывает ячейки", "совсем другая причина; ещё одна"),
    ("", "какая-то причина отказа длинная", ""),
    ("коротко", "нет", "коротко"),
])
def test_rf05_refusal_reason_not_repeated(hint0, why, expect):
    assert DW._drop_repeated_reason(hint0, why) == expect


def _page_js() -> str:
    h = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    return "\n".join(m.group(1) for m in re.finditer(r"<script[^>]*>([\s\S]*?)</script>", h))


@pytest.mark.skipif(shutil.which("node") is None, reason="нужен node")
def test_rf07_card_says_volume_not_loaded(tmp_path):
    js = _page_js()
    m = re.search(r"function placeHint\(a\) \{[\s\S]*?\n\}", js)
    assert m, "нет placeHint"
    script = ("const esc = s => String(s); const window = {_placeMissing: {'50': ['6.3']}};\n" + m.group(0) +
              "\nconsole.log(JSON.stringify([placeHint({number: 50}), placeHint({number: 7})]));")
    f = tmp_path / "t.js"
    f.write_text(script, encoding="utf-8")
    r = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    miss, plain = json.loads(r.stdout)
    assert "том 6.3 не загружен" in miss and "загрузите том" in miss
    assert plain.startswith("нажмите «🔎 Проверить размещение правок»")


def test_rf09_no_raw_json_after_rebuild():
    js = _page_js()
    assert "JSON.stringify(r.paths)" not in js
    assert "window._placeMissing = {};" in js


def test_rb3_history_mention_rule():
    """R_B (3-я проверка): «Актуализированная редакция СНиП …» в названии свода правил — история, не устаревшая ссылка;
    «Вместо СП … применён СП 42.13330.2016», «Ранее расчёт был выполнен по СП 42.13330.2016» — ссылка текста, помечается."""
    refs = lambda s: [r for r, _ in DW.stale_normatives(s)]
    assert not any("23-03-2003" in r for r in
                   refs("СП 51.13330.2011 «Защита от шума. Актуализированная редакция СНиП 23-03-2003»"))
    assert any("42.13330.2016" in r for r in refs("Вместо СП 42.13330.2011 применён СП 42.13330.2016."))
    assert any("42.13330.2016" in r for r in refs("Ранее расчёт был выполнен по СП 42.13330.2016."))
    assert not any("2.07.01-89" in r for r in refs("по СП 42.13330.2026 (ранее СНиП 2.07.01-89)"))


def test_rb3_one_budget_for_long_texts():
    assert DW._B_MAX_COSTLY_LONG == DW._B_MAX_COSTLY == 300
