"""Суточная масса и исходные условия — независимые примеры без данных объектов."""
from copy import deepcopy
from decimal import Decimal
from fractions import Fraction

import pytest

from pmoos.output import answer_changes, mass_product, wash_review
from pmoos.output.answer_pending import pending_reason
from pmoos.output.docx_writer import _require_volume_answers

BAD = "0,008 × 125 = 0,96 т"
GOOD = "0,008 × 125 = 1,000 т"
ASK = "Уточнить количество образования отходов от установки мойки колёс автотранспорта. Том 8.2, п.5.1."


def card(**extra):
    return {**dict(number="11", remark=ASK, answer="Масса за период определена по исходным данным.",
                   target_volumes=["8.2"], oos_volume="ООС_том 8.2.pdf", status="accepted"), **extra}


@pytest.mark.parametrize("text", [
    BAD, "Масса по расчёту " + BAD, "0,96 т = 0,008 × 125.", "М = 0.008*125=0.96т.",
    "Масса 8 кг/сут. × 125 дней = 960 кг", "0,008 т/сут х 125 сут. = 0,96 т",
    "0,008 × 25 × 5 = 0,96 тонны", "0,008 × 25 × 5 × 1 × 1 × 1 = 0,96 т",
    "0,008\u00a0⋅\u202f125 = 0,96 т", "Произведение 0,008 ×\n125 = 0,96 т",
    "Вместо " + GOOD + " принято " + BAD, "Исправили ошибку. Стало " + BAD,
    "По данным источника «" + BAD + "».", "Принимается «" + BAD + "».",
    "Расчёт п. 5.1 " + BAD, "- " + BAD, "Масса в тексте\n- " + BAD,
    "Ошибку исправили, расчёт даёт " + BAD, "Результат " + BAD + " (0,60 м³).",
    "Установлено " + BAD + ". Ошибка в названии исправлена.", "Принимаем " + BAD + ". Ошибки исключены.",
    "В источнике «" + BAD + "». Принимаем это равенство без изменений.",
    "За период было рассчитано " + BAD,
])
def test_bad_product_rejected_at_each_gate(text):
    row = card(answer=text)
    before = deepcopy(row)
    assert ("1000 кг" if "кг" in text else "1,000 т") in pending_reason(row)
    with pytest.raises(ValueError, match="умножение"):
        _require_volume_answers([row])
    assert before == row


@pytest.mark.parametrize("text", [
    GOOD, "0,008 × 120 = 0,96 т", "0,005 × 135 ≈ 0,68 т", "0,005 × 135 = 0,68 т",
    "0,008 × 125 = 1000 кг/м³", "0,008 т/сут × 125 сут = 1000 кг",
    "0,008 × 125 = 0,96 м³", "0,008 × 125 = 0,96 тыс. руб.",
    "0,010 + 0,008 × 125 = 1,01 т", "2 / 0,008 × 125 = 31250 т", "2 × 10^-6 × 125 = 0,00025 т",
    "1 × 2 × 3 × 4 × 5 × 6 × 7 = 5040 т", "Вместо " + BAD + " принято " + GOOD,
    "В томе указано «За период " + BAD + "». Это ошибка. Верный расчёт " + GOOD,
    "Было " + BAD + ". Стало " + GOOD, "В исходном тексте ошибочно напечатано " + BAD,
    "Равенство " + BAD + " является ошибочным.", "Напечатано " + BAD + ", что неверно.",
    BAD + " не сходится. Верно " + GOOD, "Предельная концентрация С = < 45 мг/л.",
    "В книге напечатано " + BAD + ". Ошибка умножения. Правильный итог — 1 т.",
    "В источнике «" + BAD + "». Не принимаем это равенство без изменений.",
    "В источнике «" + BAD + "». Верно " + GOOD + ". Принимаем это равенство без изменений.",
])
def test_correct_or_outside_scope(text):
    assert not mass_product.reason(card(answer=text))


@pytest.mark.parametrize("left,right", [("«", "»"), ('"', '"'), ("‘", "’"), ("'", "'"), ("„", "“"), ("“", "”")])
def test_diagnostic_quote_is_not_a_proposed_value(left, right):
    claim = left + BAD + right
    assert not mass_product.reason(card(answer=f"На листе 10 записано {claim}. В этой записи ошибка умножения."))
    assert not mass_product.reason(card(answer=f"Запись {claim} — арифметическая ошибка. Верный расчёт {GOOD}."))
    assert mass_product.reason(card(answer=f"Уточнённая масса составляет {claim}."))
    assert mass_product.reason(card(edit_shall=claim))


@pytest.mark.parametrize("text", ["Q = <производительность, м3/сут>", "N=<дней>", "Q = <?>", "N = <…>",
                                  "Q = <>", "N=<___>", "Вместо Q = <расход> принято Q = <уточнить>"])
def test_open_variables(text):
    row = card(edit_shall=text)
    assert "Стало" in mass_product.reason(row)
    assert "заполнить" in pending_reason(row)
    assert "заполнить" in answer_changes.unsafe_replacement(row, "8.2", "", text)
    with pytest.raises(ValueError, match="заполнить"):
        _require_volume_answers([row])


def test_actual_field_and_volume_precedence():
    assert not mass_product.reason(card(answer=BAD, user_answer=GOOD, edit_was=BAD, edit_shall=GOOD))
    assert mass_product.reason(card(answer=GOOD, user_answer=BAD))
    assert not mass_product.reason(card(no_change=True, edit_shall=BAD))
    row = card(edit_shall=GOOD, target_volumes=["8.2", "8.3"], volume_edits={"8.3": {"edit_shall": BAD}})
    assert "8.3" in mass_product.reason(row)
    assert "8.3" in pending_reason(row)
    assert not mass_product.reason(card(calc_task=BAD, missing_data=BAD, sources=[{"text": BAD}]))


def test_retain_precision_before_conversion():
    data = dict(limits=["3200", "100", "220", "20"], flow="0,75", hours="2", humidity="33",
                density="1,57", daily="0,008", mass="0,96", days=125)
    calc = wash_review._calculate(data)
    expected = Fraction(3100 + 200, 1_000_000) * Fraction(3, 4) * 2 * Fraction(100, 67) * 125
    value = Fraction(Decimal(calc["period_m3"].replace(",", ".")))
    assert abs(value - expected / Fraction(157, 100)) < Fraction(1, 2000)
    assert len({calc[k] for k in ("period_m3", "m3", "printed_m3")}) == 3


@pytest.mark.parametrize("remark", [ASK, ASK.replace(". Том", " . Том"), ASK.replace("п.5.1.", "пункт 5.1 ."),
                                     ASK.replace(". Том", " и сверить исходные данные. Том")])
def test_one_line_for_direct_request_only(monkeypatch, remark):
    data = dict(volume="8.2", hits=[dict(page=33, sheet=31), dict(page=34, sheet=32)],
                inputs=dict(hours="2", days=125, flow="0,75", humidity="33", appendix="7"))
    monkeypatch.setattr(wash_review.fee, "_inspect_volume", lambda *args, **kw: deepcopy(data))
    row = card(remark=remark)
    assert wash_review.requested(row) == {"volume": "8.2"}
    query = wash_review.inspect("Учебный", row)["data_request"]
    assert "\n" not in query and all(t in query for t in ("8.2", "31 и 32", "33 и 34", "0,75 м³/ч",
                                                           "33 %", "приложение 7", "нефтепродуктов"))
    fee = card(remark="Сверить расчёт платы за размещение отходов за период реконструкции. Том 8.2, п. 7.4.")
    assert wash_review.requested(fee)
    assert "data_request" not in wash_review.inspect("Учебный", fee)
    assert not wash_review.requested(card(remark="Не требуется " + remark))
