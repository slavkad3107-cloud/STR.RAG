"""Учебные таблицы дБА. Раздельно проверяем арифметику, условия и принадлежность строк."""

import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import noise_individual, noise_review, noise_sum

pytest.importorskip("fitz")
_fixture = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_tables.py")))
_ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]


def _check(a, b, suffix="", *, extra="", heading="Одновременная работа насоса и вентилятора"):
    rows = (
        _fixture["HEAD"],
        ("", heading, extra),
        ("1", f"Работа {a}, La, дБА", "40,0"),
        ("2", f"Работа {b}, La, дБА", "40,0"),
        ("3", "La сумм, дБА", "43"),
    )
    caption = "Таблица 12.77. Уровни шума при одновременной работе установок" + suffix
    raw = _fixture["_pdf"](rows, caption=caption)
    (t,) = noise_review._review(raw, 1)["tables"]
    return t


@pytest.mark.parametrize(
    "a,b,suffix,reason",
    [
        ("насоса в РТ1", "вентилятора в РТ2", "", "точка"),
        ("насоса в РТ1", "вентилятора", "", "точка"),
        ("насоса в расчётной точке № 1", "вентилятора в расчётной точке № 2", "", "точка"),
        ("насоса", "вентилятора", " в РТ1 и РТ2", "точка"),
        ("насоса", "вентилятора", " в РТ1 и 2", "точка"),
        ("насоса", "вентилятора", " в РТ 4–6", "точка"),
        ("насоса в RT1", "вентилятора в RT2", "", "точка"),
        ("насоса в РТ1", "вентилятора в РТ1'", "", "точка"),
        ("насоса в РТ1.1", "вентилятора в РТ1.2", "", "точка"),
        ("насоса в РТ1", "вентилятора в РТ1", " в РТ3", "точка"),
        ("насоса днём", "вентилятора ночью", "", "время"),
        ("насоса в дневное время", "вентилятора в ночное время", "", "время"),
        ("насоса с 08:00 до 09:00", "вентилятора с 10:00 до 11:00", "", "время"),
        ("насоса", "вентилятора (уровень звуковой мощности)", "", "показатель"),
        ("насоса", "снижение уровня от экрана", "", "показатель"),
    ],
)
def test_unlike_terms_have_no_numeric_conclusion(a, b, suffix, reason):
    t = _check(a, b, suffix, extra="39,8")
    assert t["status"] == "unavailable" and not t["calculated"] and not t["interval"]
    assert t["total"] == "43" and t["rows"][0]["value"] == "39,8"
    assert reason in " ".join(t["warnings"])
    assert "индивидуальная сумма" not in " ".join(t["warnings"])
    assert "гипотеза" not in " ".join(t["warnings"])
    assert "individual" not in t


@pytest.mark.parametrize("suffix", [" в РТ4 днём", " в РТ4", " в РТ4'", " с 08:00 до 09:00"])
def test_same_names_in_one_point_and_time_are_two_numbered_sources(suffix):
    unit = "насоса" + suffix
    t = _check(unit, unit, heading="Одновременная работа двух насосов")
    assert t["status"] == "match" and t["calculated"] == "43,01"
    assert [r["ordinal"] for r in t["rows"]] == ["", "1", "2"]


def _source(number, equipment, level, point="РТ5"):
    return dict(
        table=number,
        page=42,
        title_page=41,
        equipment=equipment,
        value=level,
        point=point,
        page_size=[200, 300],
        cell_boxes=[[20, 40, 100, 50]],
        title_size=[200, 300],
        title_boxes=[[20, 10, 100, 20]],
    )


def _parsed(values=("27", "31"), original=("31", "27"), extra="", point="РТ5"):
    heading = "Одновременная работа насоса и вентилятора"
    table = dict(
        number="7.18",
        caption="Сводка в РТ5",
        start=61,
        end=61,
        total="32",
        total_page=61,
        heading=heading,
        rows=[
            dict(ordinal="", name=heading, value=extra),
            dict(ordinal="1", name="Работа насоса, La, дБА", value=values[0]),
            dict(ordinal="2", name="Работа вентилятора, La, дБА", value=values[1]),
        ],
        issues=[],
    )
    for i, row in enumerate(table["rows"]):
        y = 20 + i * 25
        row.update(page=61, cell_boxes=[[10, y, 40, y + 20], [40, y, 140, y + 20], [140, y, 190, y + 20]])
    t = noise_sum.assess(table)
    src = [_source("7.3", "насос", original[0], point), _source("7.7", "вентилятор", original[1], point)]
    t["individual"] = noise_individual._comparison(t, src)
    assert noise_individual.consistent(t)
    return t


def test_summary_point_wins_over_same_point_in_the_pair_of_other_sources():
    t = _parsed(point="РТ6")
    assert not t["individual"]["calculated"]
    assert all(r["source"]["point"] == "РТ6" for r in t["individual"]["rows"])


def test_same_total_does_not_confirm_assignment_and_keeps_links(tmp_path):
    t = _parsed(("27,00", "31,00"), ("31,0", "27,0"))
    assert t["status"] == "match"
    _ui(
        tmp_path,
        "const t={...table,..."
        + json.dumps(t)
        + "};\n"
        + """
const saved=JSON.stringify(t);
fetchNoise=()=>reportData([t]);
await openSource(true);await click("noiseCheck");
const html=result().innerHTML;
assert.match(html,/Сходится только сумма по строкам/);
assert.match(html,/разница в строках 1, 2/);
assert.equal((html.match(/Значения различаются/g)||[]).length,2);
assert.doesNotMatch(html,/строку выше|ПДК|нормы соблюдены|превышение установлено/);
await click("noiseRowSource0_0");assert.equal(child("sourceNumber").value,42);assert.ok(marker());
await click("noiseRowTitle0_0");assert.equal(child("sourceNumber").value,41);assert.ok(marker());
await click("noiseRow0_2");assert.equal(child("sourceNumber").value,61);assert.ok(marker());
await click("noiseCopy");
assert.match(copied[0],/Номера строк — 1, 2/);
assert.equal(JSON.stringify(t),saved);
""",
    )


def test_check_neighbors_only_when_sequence_really_exists(tmp_path):
    t = _parsed(("27,0", "23,0"), ("31,0", "27,0"), "31.00")
    _ui(
        tmp_path,
        "const t="
        + json.dumps(t)
        + ";\n"
        + """
const words=()=>noiseText(filename,[t]);
assert.match(words(),/строку выше, начиная с подзаголовка/);
assert.match(noiseReport([t]),/строку выше/);
assert.doesNotMatch(words(),/ПДК|заменено|подтверждено|исправлено/);
t.individual.rows[1].relation="possible";assert.doesNotMatch(words(),/строку выше/);
assert.match(noiseReport([t]),/Условно, если техника с разными названиями совпадает/);
t.individual.rows[1].relation="name";
t.individual.rows[1].source.value="27,0000000000000001";assert.doesNotMatch(words(),/строку выше/);
t.individual.rows[1].source.value="23";assert.equal(noiseFindings(t).differences,"1");
t.individual.rows[0].source.value="+027.000";assert.equal(noiseFindings(t).differences,"");
""",
    )


def test_survey_point_and_source_point_are_distinct(tmp_path):
    t = _parsed(("27,0", "23,0"), ("31,0", "27,0"), "31.00", point="РТ6")
    _ui(
        tmp_path,
        "const t="
        + json.dumps(t)
        + ";\n"
        + """
assert.match(noiseText(filename,[t]),/Точка индивидуальных расчётов отличается/);
assert.doesNotMatch(noiseText(filename,[t]),/Расчётные точки различаются/);
assert.doesNotMatch(noiseText(filename,[t]),/строку выше/);
assert.ok(noiseReport([t]).includes("РТ6"));
""",
    )
