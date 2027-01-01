"""Сверка явных условий в русских подписях учебных таблиц шума."""

from pathlib import Path
import runpy

import pytest

from pmoos.output import noise_sum


_check = runpy.run_path(str(Path(__file__).with_name("test_v0205_noise_context.py")))["_check"]


@pytest.mark.parametrize(
    "a,b,suffix,reason",
    [
        ("насоса с 7 до 23 ч", "вентилятора с 23 до 7 ч", "", "время"),
        ("насоса 7-23 ч", "вентилятора 23-7 ч", "", "время"),
        ("насоса с 7:00 по 19:00", "вентилятора с 19:00 по 23:00", "", "время"),
        ("насоса (дн.)", "вентилятора (ноч.)", "", "время"),
        ("насоса в точке №1", "вентилятора в точке №2", "", "точка"),
        ("насоса в КТ1", "вентилятора в КТ2", "", "точка"),
        ("насоса в КТ1", "вентилятора в РТ1", "", "точка"),
        ("насоса в РТ-1-А", "вентилятора в РТ-1-Б", "", "точка"),
        ("насоса", "вентилятора", " в точках №1 и №2", "точка"),
        ("насоса", "вентилятора", " в точках №№ 1, 2", "точка"),
        ("насоса", "вентилятора", " в РТ1, 2, 08:00-20:00", "точка"),
        ("насоса", "ПДУ", "", "показатель"),
        ("насоса", "допустимый уровень", "", "показатель"),
        ("насоса", "вентилятора (LwA)", "", "показатель"),
        ("насоса", "снижение с учётом поправки", "", "показатель"),
    ],
)
def test_incompatible_conditions_from_printed_pdf(a, b, suffix, reason):
    table = _check(a, b, suffix, extra="39,8")
    assert table["status"] == "unavailable" and not table["calculated"] and not table["interval"]
    assert table["total"] == "43" and table["rows"][0]["value"] == "39,8"
    assert reason in " ".join(table["warnings"])
    assert "индивидуальная сумма" not in str(table) and "гипотеза" not in str(table)
    assert "individual" not in table


@pytest.mark.parametrize(
    "a,b,suffix",
    [
        ("насоса", "вентилятора", " в РТ1, 08:00-20:00"),
        ("насоса", "вентилятора", " в РТ1, 7-23 ч"),
        ("насоса с 7 до 23 ч", "вентилятора с 07:00 по 23:00", ""),
        ("насоса с учетом ослабления", "вентилятора с учётом ослабления", ""),
        ("насоса в КТ1", "вентилятора в контрольной точке №1", ""),
        ("насоса 4-5", "вентилятора 7-8", ""),
    ],
)
def test_repeated_point_and_period_are_not_a_point_list(a, b, suffix):
    table = _check(a, b, suffix)
    assert table["status"] == "match" and table["calculated"] == "43,01"


def test_point_word_ending_is_not_a_letter_identifier():
    assert not noise_sum._points("в расчётной точке")
    assert not noise_sum._points("в точке с ограждением")
    assert noise_sum._points("в расчётной точке А") == {"РТА"}
    assert not noise_sum._modes("за 30 дн.")
