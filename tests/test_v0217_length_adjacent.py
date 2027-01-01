"""Показатель в соседней строке не продолжает длину предыдущего участка."""

import pytest

from test_v0212_source_lengths import find


@pytest.mark.parametrize("title", ["Длина участка, м\n20", "Длина участка 20 м", "Длина участ-\nка, м\n20"])
@pytest.mark.parametrize("other", ["Радиус кривой", "Уровень воды", "Отметка насыпи", "Диаметр"])
def test_distinct_linear_measurement_does_not_confirm_length(title, other):
    text = f"{title}\n{other} 1240 м"
    assert not find("Длина участка 1240 м", text)
    assert not find("Длина участка 1,24 км", text)
    assert find("Длина участка 20 м", text)
    assert find(other + " 1,24 км", text)
    assert find("1,24 км", text)
