"""Проверки на искусственной таблице, без PDF и рабочих проектов."""
from copy import deepcopy
import json

import pytest

from pmoos.output.waste_math import calculate


def _sample():
    common = dict(days="3", K="3/8", K_printed="0,375", K_raw="3 / 8 = 0,375")
    return dict(rows=[
        dict(role="Рабочие", unit="на 1 рабочего", N="2.0", people="3", rho="0,5",
             V="2,250", M="1,125", **common),
        dict(role="Сотрудники", unit="на 1 сотрудник а", N="0,5", people="2", rho="0.25",
             V="0,375", M="0,094", **common),
    ], total=dict(V="2,625", M="1,219", V_per_day="0,875", M_per_day="0,406"), issues=[])


def _checks(result):
    return {c["label"]: c for c in result["checks"]}


def test_independent_checks_do_not_change_source():
    table = _sample()
    before = deepcopy(table)
    result = calculate(table)
    assert before == table
    assert result == json.loads(json.dumps(result, allow_nan=False))
    assert len(result["checks"]) == len(_checks(result)) == 18
    for c in result["checks"]:
        assert c["ok"] is True and c["printed"] == c["calculated"]
        assert c["basis"] and c["label"] and isinstance(c["unit"], str)
    assert _checks(result)["Рабочие. Масса по дроби K"]["basis"] == "2.0 × 3 × (3/8) × 0,5"
    assert _checks(result)["Объём в день"]["basis"] == "2,625 / 3"
    assert all(isinstance(s, str) for s in result["notes"])


def test_printed_factor_and_exact_fraction_are_separate():
    table = _sample()
    row = table["rows"][0]
    row.update(K_raw="3/8=0,38", K_printed="0,38", V="2,280", M="1,140")
    table.update(rows=[row], total={"V": "2,280", "M": "1,140"})
    result = calculate(table)
    checks = _checks(result)
    assert checks["Рабочие. K после знака равенства"]["ok"] is True  # 0,375 → 0,38
    assert checks["Рабочие. Объём по напечатанному K"]["ok"] is True
    assert checks["Рабочие. Объём по дроби K"]["ok"] is False
    assert checks["Рабочие. Объём по дроби K"]["calculated"] == "2,250"
    assert checks["Рабочие. Масса по дроби K"]["calculated"] == "1,125"
    assert checks["Рабочие. Масса по напечатанному K"]["calculated"] == "1,140"
    assert not any("в день" in label for label in checks)
    notes = " ".join(result["notes"])
    assert "По дроби K без округления строк получается 2,250 м³ и 1,125 т" in notes
    assert "По напечатанному K без округления строк получается 2,280 м³ и 1,140 т" in notes
    row.update(K_raw="3/8=0,37", K_printed="0,37")
    assert not _checks(calculate(table))["Рабочие. K после знака равенства"]["ok"]


def test_daily_from_printed_total_and_distinct_sums():
    table = _sample()
    table["rows"][0].update(V="2,520")
    result = calculate(table)
    c = _checks(result)
    assert not c["Объём. Сумма напечатанных строк"]["ok"]
    assert c["Объём. Сумма напечатанных строк"]["calculated"] == "2,895"
    assert c["Объём в день"]["ok"] and c["Масса в день"]["ok"]
    assert c["Рабочие. Масса по дроби K"]["ok"]
    assert not c["Рабочие. Масса по напечатанному объёму"]["ok"]
    assert "2,625 м³ и 1,219 т" in " ".join(result["notes"])


def test_conditional_rounding_never_overrides_mismatch():
    row = _sample()["rows"][0]
    row.update(K_raw="3/8", K_printed="", V="2,2", M="1,110")
    table = dict(rows=[row], total=dict(V="2,200", M="1,110"))
    result = calculate(table)
    assert _checks(result)["Рабочие. Объём по дроби K"]["calculated"] == "2,3"
    assert not _checks(result)["Рабочие. Объём по дроби K"]["ok"]
    notes = " ".join(result["notes"])
    assert "усечении K до сотых (0,37)" in notes and "даёт 0,38" in notes
    assert "При K = 0,37 без округления строк получается 2,220 м³ и 1,110 т" in notes
    assert "округлить строки до разрядов таблицы, получится 2,200 м³ и 1,110 т" in notes
    row["M"] = "1,125"
    assert "усечении" not in " ".join(calculate(table)["notes"])


def test_rounding_is_exact_beyond_float_precision():
    row = _sample()["rows"][0]
    row.update(days="1", K="1/2", K_printed="", K_raw="1/2", people="1", rho="1",
               N="2,0099999999999999999999999999999", V="1,00", M="1,00")
    table = dict(rows=[row], total={"V": "1,00", "M": "1,00"})
    assert all(c["ok"] for c in calculate(table)["checks"])
    row["N"] = "2,01"
    assert _checks(calculate(table))["Рабочие. Объём по дроби K"]["calculated"] == "1,01"


def test_different_days_do_not_choose_a_daily_denominator():
    table = _sample()
    table["rows"][1]["days"] = "2"
    result = calculate(table)
    assert not _checks(result)["Сотрудники. Рабочие дни"]["ok"]
    assert not any("в день" in label for label in _checks(result))
    assert any("Суточные значения не проверены" in n for n in result["notes"])


def test_different_bases_and_missing_printed_k_are_not_mixed():
    table = _sample()
    table["rows"][1].update(K="3/4", K_raw="3 / 4", K_printed="")
    result = calculate(table)
    c = _checks(result)
    assert c["Сотрудники. Объём по дроби K"]["calculated"] == "0,750"
    assert "Сотрудники. Объём по напечатанному K" not in c
    assert c["Рабочие. Объём по напечатанному K"]["ok"]
    notes = " ".join(result["notes"])
    assert "Сверьте базу расчёта" in notes and "лишь в части строк" in notes
    assert "По напечатанному K без округления строк" not in notes
    assert "3,000 м³" in notes


def test_total_mismatch_alone_does_not_suggest_changing_k():
    row = _sample()["rows"][0]
    row.update(K_raw="3/8", K_printed="", V="2,3", M="1,1")
    result = calculate(dict(rows=[row], total={"V": "2,25", "M": "1,125"}))
    assert _checks(result)["Объём. Сумма напечатанных строк"]["ok"] is False
    assert not any("до сотых" in n for n in result["notes"])


@pytest.mark.parametrize("changes", [
    dict(unit="на 1 сотрудника"), dict(days="0"), dict(rho="0,0"), dict(people="2,5"),
    dict(K="0/8", K_raw="0/8"), dict(K="3/0", K_raw="3/0"), dict(K="3/8=0,375"),
    dict(K_raw="3/8=0,3"), dict(K_printed=None), dict(K_printed="0,3 т", K_raw="3/8=0,3 т"),
    dict(K_raw="3/8=0,3 75"),
    dict(N="0.2.3"), dict(N="-1"), dict(V=""), dict(M="—"), dict(M="2" * 1000),
    dict(rho=float("nan")), dict(people=True), dict(precision={"N": 2}),
])
def test_bad_row_rejected(changes):
    table = _sample()
    table["rows"][0].update(changes)
    with pytest.raises(ValueError):
        calculate(table)


def test_repeated_category_and_unresolved_extraction():
    table = _sample()
    table["rows"].append(deepcopy(table["rows"][0]))
    with pytest.raises(ValueError, match="Повтор"):
        calculate(table)
    for invalid in [None, {}, dict(table, rows=[]), dict(_sample(), issues=["Две таблицы"]),
                    dict(_sample(), total={}), dict(_sample(), total=dict(V="0", M="0", V_per_day="0"))]:
        with pytest.raises(ValueError):
            calculate(invalid)
