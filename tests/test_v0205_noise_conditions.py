"""Ошибки сопоставления расчётных точек и условий в печатной таблице."""

from pathlib import Path
import runpy

import pytest

from pmoos.output.noise_review import _review
from pmoos.output.noise_sum import assess

_fixture = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_tables.py")))


def _table(a, b, suffix=""):
    rows = (
        _fixture["HEAD"],
        ("", "Одновременная работа насоса и вентилятора", "39,2"),
        ("1", f"Насос {a}, La, дБА", "40,0"),
        ("2", f"Вентилятор {b}, La, дБА", "40,0"),
        ("3", "La сумм, дБА", "43"),
    )
    raw = _fixture["_pdf"](rows, caption=_fixture["CAP"] + suffix)
    (t,) = _review(raw, 1)["tables"]
    assert t["total"] == "43" and not t["issues"]
    assert len(t["rows"]) == 3 and t["rows"][0]["value"] == "39,2"
    return t


@pytest.mark.parametrize(
    "a,b,suffix,reason",
    [
        ("в РТ1, 2-й этаж", "в РТ1, 3-й этаж", "", "этаж"),
        ("на 2-м этаже", "на 3 этаже", "", "этаж"),
        ("на 2-м этаже", "на 3 этаже", " на 2 этаже", "этаж"),
        ("этаж №2", "этаж 4", "", "этаж"),
        ("в РТ1 на высоте 1,5 м", "в РТ1 на высоте 4,5 м", "", "высота"),
        ("в РТ1 (h=1.5 м)", "в РТ1 (Н=4,5 м)", "", "высота"),
        ("в РТ1, 1,5 м", "в РТ1, 4,5 м", "", "высота"),
        ("в РТ1 на высоте 1,5 м", "в РТ1", "", "высота"),
        ("на период строительства", "при эксплуатации", "", "стадия"),
        ("при строительстве", "на этапе эксплуатации", "", "стадия"),
        ("", "в период эксплуатации", " при строительстве", "стадия"),
    ],
)
def test_separate_locations_or_phases(a, b, suffix, reason):
    t = _table(a, b, suffix)
    assert t["status"] == "unavailable"
    assert not t["calculated"] and not t["interval"] and "individual" not in t
    assert reason in " ".join(t["warnings"])
    assert "гипотеза" not in " ".join(t["warnings"])


@pytest.mark.parametrize(
    "a,b,suffix",
    [
        ("в РТ1, 2-й этаж", "в РТ1, 2 этаж", ""),
        ("в РТ1,2 этаж", "в РТ1, 2-й этаж", ""),
        ("на 2-м этаже", "этаж №2", ""),
        ("в РТ1 (h=1.5 м)", "в РТ1 на высоте 1,50 м", ""),
        ("в РТ1, 1,5 м", "в РТ1, 1.50 м", ""),
        ("в РТ1, высота источника 5 м", "в РТ1, высота источника 10 м", ""),
        ("при строительстве", "на этапе строительства", ""),
        ("при эксплуатации", "", " в период эксплуатации"),
        ("", "", " на 1-м этаже"),
    ],
)
def test_same_location_and_different_source_heights(a, b, suffix):
    t = _table(a, b, suffix)
    assert t["status"] == "match" and t["calculated"] == "43,01", t
    assert assess(t)["interval"] == t["interval"]
