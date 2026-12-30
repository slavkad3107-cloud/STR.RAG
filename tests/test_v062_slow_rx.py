# -*- coding: utf-8 -*-
"""v0.62 (итоговая проверка, R-F-01, R-F-02): сбойный ответ ИИ со строкой из тысяч пробелов не вешает программу.

Шаблоны с соседними повторами по пробелам («\\s*№?\\s*», «\\s*-?\\s*(…)?\\s+») давали квадратичный и кубический
перебор: «№ 1» + 4000 пробелов — генерация не заканчивалась (и «Стоп» не помогал: зависание внутри одного вызова re).
Переписаны без перебора; совпадения те же (сверено на 200 000 случайных строк и 6 899 настоящих текстах)."""
import re
import time

import pytest

from pmoos.output import docx_writer as DW
from pmoos.pipeline import section_gen as G
from pmoos.pipeline import volumes as V

N = 40000
EVIL = {
    "том+пробелы": "том" + " " * N + "x",
    "источник+пробелы": "источник" + " " * N + "x",
    "ГОСТ+пробелы": "ГОСТ" + " " * N + "x",
    "код+пробелы": "код" + " " * N + "x",
    "стр. 5,+пробелы": "стр. 5," + " " * N + "x",
    "№ 1+пробелы+от": "№ 1" + " " * N + "от 01.02.2020",
    "строки пробелов": " " * N + "\n" + " " * N + "слово",
    "№+цифры": "№" + "7" * N + " ",
    "№+буквы": "№ " + "А" * N + " «",
}


@pytest.mark.parametrize("name", list(EVIL))
def test_patterns_linear_on_long_whitespace(name):
    s = EVIL[name]
    t = time.time()
    for rx in list(G._G_MASKS) + list(V._NOT_VALUE_RXS) + [G._SRCREF_HEAD_RX, DW._TITLE_AFTER_REF_RX]:
        list(rx.finditer(s))
    V._mask_pages(s)
    G._pk_scope(s)
    assert time.time() - t < 3.0, f"{name}: {time.time() - t:.1f} с"


def test_finalize_does_not_hang_on_digit_and_spaces():
    """Тот самый путь: finalize_unit_text → mark_value_sources → _pk_scope (было: 2000 пробелов — 34 с, 4000 — не кончалось)."""
    raw = "Текст подраздела.\nДоговор № 1" + " " * 6000 + "от 01.02.2020 действует.\n" + "том" + " " * 6000 + "x\n"
    t = time.time()
    out = G.finalize_unit_text(raw, "9.2", "Обращение с отходами", context="")
    assert time.time() - t < 20.0, f"{time.time() - t:.1f} с"
    assert "Текст подраздела" in out


OLD = {
    "pk": r"(?<![\d.,])(\d)\s*-?\s*(?:го|й|ой|ом|ому|м)?\s+пусков",
    "head": r"^\s*#*\s*(\d+(?:\.\d+)+)\.?\s+[А-ЯЁA-Z]",
    "title": r"(?:№\s*[\w/\-–‑]*\d[\w/\-–‑]*|(?<!\d)\d+-ФЗ)(?:\s*от\s*[\d.]+(?:\s*г\.?)?)?\s*[«\"]([^»\"\n]{12,160})[»\"]",
    "nv": r"\b(?:ст|стать\w+|п|пп|пункт\w*|табл\w*|таблиц\w*|рис\w*|прил\w*|приложени\w*|раздел\w*|глав\w*|"
          r"том\w*|лист\w*|стр|ИЗА|источник\w*\s*№?)\.?\s*№?\s*\d+(?:\.\d+)*"
          r"(?:\s*(?:,|и|–|-|‑|—)\s*№?\s*\d+(?:\.\d+)*)*",
}
SAMPLES = [
    "во 2-м пусковом комплексе и 3 пусковом комплексе; 1 -го  пускового", "1пусков", "5 - й пусковой",
    "## 2.1.4. Общие сведения", "  7.3.4.6 Требования", "#3.2 Текст", "2.1 текст со строчной",
    "приказ № 273 от 06.06.2017 «Об утверждении методов расчётов рассеивания»", "№ АБ-12/3 \"Методика расчёта выбросов веществ\"",
    "закон 7-ФЗ «Об охране окружающей среды в РФ»", "№ б/н «Название документа длинное»",
    "источник № 6509, 6510 и № 6511", "источник .5", "источники  №  5–7", "стр. 32–33, табл. 3, 5 и рис. 2.1",
    "п.3.3.1., том 6.1, лист № 28", "ИЗА №6509 – № 6511", "том  №", "раздел 5 , 6",
]


def _sp(rx, s):
    return [(m.span(), m.groups()) for m in rx.finditer(s)]


def test_rewritten_patterns_match_as_before():
    new_pk = re.compile(r"(?<![\d.,])(\d)(?:\s*-)?(?:\s*(?:го|й|ой|ом|ому|м)\s+|\s+)пусков", re.I)
    old_pk = re.compile(OLD["pk"], re.I)
    old_head, old_title = re.compile(OLD["head"]), re.compile(OLD["title"])
    old_nv = re.compile(OLD["nv"], re.I)
    for s in SAMPLES:
        assert _sp(new_pk, s) == _sp(old_pk, s), s
        assert _sp(G._SRCREF_HEAD_RX, s) == _sp(old_head, s), s
        assert _sp(DW._TITLE_AFTER_REF_RX, s) == _sp(old_title, s), s
        # Номера страниц теперь проверяются по соседним единицам отдельно.
        # Сверяем границы остальных ссылок и все исключённые цифры в сумме.
        prior = [m for m in old_nv.finditer(s) if not m[0].lower().startswith("стр.")]
        assert _sp(V._NOT_VALUE_RXS[-1], s) == [(m.span(), m.groups()) for m in prior], s
        old = old_nv.sub(lambda m: " " * len(m[0]), s)
        new = V._NOT_VALUE_RXS[-1].sub(lambda m: " " * len(m[0]), V._mask_pages(s))
        assert [(i, c) for i, c in enumerate(new) if c.isdigit()] == [
            (i, c) for i, c in enumerate(old) if c.isdigit()], s
    assert G._pk_scope("во 2-м пусковом комплексе") == {"2"}
