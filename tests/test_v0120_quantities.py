"""Числовая пара в ручном поиске. Позиция и её значения должны остаться в одной цитате."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import source_lookup, source_quantities as q

base = runpy.run_path(str(Path(__file__).with_name("test_v078_lookup_text.py")))
find, context = base["_find"], base["_context"]

ITEM = ("2.7.18 | | Демонтаж сборных элементов с\nпогрузкой и вывозом до площадки "
        "хранения на расстояние 16 км. Марка К 120.45.12 | | пм/т | 112/12.7 | Справочная масса\n= 0.13 т")
RAW = ("2.7.17 | Разборка покрытия | м2/м3 | 8/9\n | | " + ITEM +
       " | |\n | | 2.7.19 | Фрезерование покрытия | шт | 6")
PLAIN = ("2.7.18 \nРазборка бортового камня вручную с погрузкой в транспортное средство "
         "и доставкой на площадку \nп.м./т \n112/12,7 \nВес 1 шт 0,13т")


@pytest.mark.parametrize("query", [
    "112/12.7", "112/12,7", "112 / 12,7", "112/ 12,7", "112 /12,7", "112\u00a0/\u202f12,7",
    "2.7.18 112/12.7", "112/12.7 2.7.18", "п. 2.7.18 112 / 12,7", "112/12,7 пункт 2.7.18",
])
def test_two_spellings_same_evidence(query):
    hits = find(query, RAW, PLAIN + "\n2.7.19 \nСледующая операция.")
    assert len(hits) == 2
    assert {s["snippet"] for s in hits} == {ITEM, PLAIN}
    exact = "112/12,7" if "," in query else "112/12.7"
    assert exact in hits[0]["snippet"]
    assert "разделитель" not in q.notice(query, hits[0]["snippet"])
    assert "разделитель" in q.notice(query, hits[1]["snippet"])


@pytest.mark.parametrize("value", [
    "1112/12.7", "112/12.70", "112/12.72", "112/12.7.2", "112/12.7/2", "112/12.7 /2",
    "112/12.7-18", "112/12.7e3", "1/112/12.7", "1 / 112/12.7", "−112/12.7",
    "- 112/12.7", "112/−12.7", "112 / | 12.7", "112/\n12.7", "112 | 12,7", "112 /   \n12,7",
    "№112/12.7А", "А112/12.7", "112/12,70", "112.0/12.7", "112:12.7",
])
def test_never_extract_part_of_quantity(value):
    assert not find("112 / 12,7", RAW.replace("112/12.7", value))


@pytest.mark.parametrize("units", ["шт", "кг", "т/м3", "м/кг", "м2/м3/т", "км/т", "", "пм/т | код"])
def test_no_decimal_alias_without_matching_units(units):
    assert not find("112/12,7", RAW.replace("пм/т", units))


@pytest.mark.parametrize("query", ['"112/12,7"', '«112/12,7»', '“112/12,7”',
                                   "2.7.19 112/12,7", "2.7.17 112/12.7", "112/12,7 2.7.1"])
def test_no_change_to_quoted_or_cross_item(query):
    assert not find(query, RAW)


def test_quote_is_literal():
    assert not find('"112 / 12.7"', RAW)
    assert find('"112/12.7"', RAW)[0]["snippet"] == ITEM
    assert find('«112/12,7»', PLAIN)[0]["snippet"] == PLAIN
    assert not find('"2.7.18 112/12.7"', RAW)


@pytest.mark.parametrize("line", [
    "2.7.18 | Узел А\n2.7.19 Демонтаж металла\nпм/т | 112/12.7",
    "2.7.18 | Узел А\n2.7.19. | Монтаж | пм/т | 112/12.7",
    "2.7.18 | Узел А | 66 | 2.7.19 | Бетон | пм/т | 112/12.7",
    "2.7.18 Демонтаж пм/т 15/3 2.7.19 Демонтаж пм/т 112/12.7",
    "2.7.18\nРанее принято\n2.7.19. Демонтаж стали\nпм/т | 112/12.7",
    "2.7.18 | Бетон\nПисьмо №112/12.7 от 01.01.2015",
    "2.7.18 | Демонтаж | пм/т | 112/12.7-ПОС",
    "2.7.18 | Демонтаж\n2.7.19) Монтаж | пм/т | 112/12.7",
    "2.7.18 | Демонтаж\nп. 2.7.19 | Монтаж | пм/т | 112/12.7",
    "2.7.18 | Демонтаж | Итого по разделу | пм/т | 112/12.7",
])
def test_no_borrowing_from_another_item(line):
    for pair in ("112/12,7", "112/12.7"):
        assert not find("2.7.18 " + pair, line)


@pytest.mark.parametrize("kind", ["БР", "Марка", "тип", "модель", "обозначение"])
def test_wrapped_designation_is_not_a_point(kind):
    line = ITEM.replace("Марка К 120.45.12", kind + "\n120.45.12 с доставкой")
    row, = find("2.7.18 112/12,7", line)
    assert row["snippet"] == line
    assert not find("120.45.12 112/12,7", line)


@pytest.mark.parametrize("previous", ["γ = 1.45 т/м3", "Плотность 1600 кг/м3"])
@pytest.mark.parametrize("row", [ITEM, PLAIN])
def test_unit_digit_is_not_a_part_of_next_item(previous, row):
    source, = find("112/12.7", previous + "\n" + row)
    assert source["snippet"] == row
    assert "перемешаться" not in q.notice("112/12.7", row)


@pytest.mark.parametrize("prefix", ["1 435 ", "Плотность 3 ", "Марка 3 ", "ВР3 ", "9 "])
def test_unit_exception_is_narrow(prefix):
    from pmoos.output.issue_sources import _numeric_break
    assert _numeric_break(prefix + "2.8 Монтаж", len(prefix))


def test_legacy_forward_slash_no_units():
    hit, = find("33/77", "Письмо № 33/77 направлено проектировщику.")
    assert "33/77" in hit["snippet"]
    assert not find("33 / 77", "Адресат / Номер | 33 | 77. Нужна проверка.")


def test_spaced_match_does_not_cross_cells_or_articles():
    assert not find("33 / 77", "Позиция 33 | м/т | 5 / 77.")
    assert not find("33 / 77", "Количество 33/ \n77 т.")
    assert not find("33 / 77", "Позиция 33.\nТаблица 2.8. Значение / 77.")


@pytest.mark.parametrize("query", ["12,7", "2,7,18", "0,13 т", "120,45,12", "п. 2,7,18", "16,04,2025"])
def test_single_values_and_designations_unaffected(query):
    assert not find(query, RAW + "\nДата 16.04.2025.")


def test_inline_reordered_columns_are_not_stitched_together():
    raw = ("Демонтаж элементов, с\nСправочная\n2.18 доставкой на площадку пм/т 91/12\n"
           "масса = 0.12 т\nСоседняя позиция")
    row, = find("91 / 12", raw)
    assert row["snippet"] == "2.18 доставкой на площадку пм/т 91/12"
    assert "перемешаться" in q.notice("91 / 12", row["snippet"])


def test_exact_not_displaced_at_limit():
    hits = find("112/12,7", *([RAW]*14 + [PLAIN]))
    assert len(hits) == 12 and hits[0]["page_number"] == 15
    assert hits[0]["snippet"] == PLAIN


def test_hint_is_not_part_of_the_source(monkeypatch, tmp_path):
    ctx = context(**{"Ведомость.pdf": [(5, RAW), (6, PLAIN)]})
    body = dict(project="Учебный", number="7", revision="R", query="112/12,7", mode="text")
    answer = dict(number="7", status="draft", sources=[], retrieved_sources=[])
    original = deepcopy(answer)
    monkeypatch.setattr(source_lookup.corpus, "_root", lambda p: tmp_path)
    monkeypatch.setattr(source_lookup.corpus, "_read_json", lambda *a: {})
    monkeypatch.setattr(source_lookup.corpus, "_index", lambda *a: ctx)
    monkeypatch.setattr(source_lookup, "inactive_files", lambda p: set())
    monkeypatch.setattr(source_lookup, "_targets", lambda *a: set())
    first, second = source_lookup.search(answer, body)["items"]
    assert answer == original and first["ordinal"] == second["ordinal"]
    assert first["key"] != second["key"] and "разделитель" in second["quantity_note"]
    for hit, expected in [(first, PLAIN), (second, ITEM)]:
        row, mode = source_lookup.candidate(answer, dict(body, lookup=hit["key"]), hit["ordinal"])
        selected, = row["retrieved_sources"]
        assert selected["snippet"] == expected and "quantity_note" not in selected and mode == "text"
    assert answer == original
