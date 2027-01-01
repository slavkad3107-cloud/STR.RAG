"""Текст выбранного основания в рабочей паре. Только учебные данные."""

from copy import deepcopy

import pytest

from pmoos.output import answer_form as form


TABLE = "Состав | Шифр | Число\nМодуль С | Т-22 | 4"
PRIVATE = "Внутреннее пояснение к выбору."
TARGET = "Проверяемый документ.pdf"


def example(*texts):
    answer = dict(
        number="7",
        status="draft",
        sources=[],
        retrieved_sources=[],
        source_history=[],
        table_bookmarks=[dict(file=TARGET, page=2, number="4.3")],
    )
    checked = []
    for i, text in enumerate(texts):
        found = dict(file="Справка.pdf", loc="стр. 12", section="POS", snippet=text, n=4, doc_sha="a" * 64)
        src = dict(found, attribution="specialist")
        event = dict(
            action="add_found",
            position=i,
            found_ordinal=i,
            note=PRIVATE,
            at="2026-03-05",
            previous=found,
            replacement=src,
            old_text=text,
            old_loc=src["loc"],
            new_loc=src["loc"],
        )
        answer["sources"].append(src)
        answer["retrieved_sources"].append(found)
        answer["source_history"].append(event)
        checked.append(dict(file=src["file"], loc=src["loc"], text=text, verified=True))
    return answer, checked


def test_only_current_verified_choice_appears_with_address():
    item, refs = example(TABLE, "Устаревший фрагмент.")
    refs[1].update(verified=False, reason="Редакция заменена.")
    before = deepcopy((item, refs))
    result = form._references(item, refs)
    assert result.count(TABLE) == 1 and "Выбор специалиста" in result
    assert result.count("стр. 12") == 2 and result.count("Справка.pdf") == 2
    assert result.index("позиция 1") < result.index(TABLE) < result.index("позиция 2")
    assert "Редакция заменена" in result and "Устаревший фрагмент" not in result
    assert PRIVATE not in result and TARGET not in result
    assert before == (item, refs)


@pytest.mark.parametrize("mode", ["automatic", "no_history", "different_search", "different_text", "missing"])
def test_do_not_suggest_choice_without_a_verifiable_match(mode):
    item, refs = example(TABLE)
    if mode == "automatic":
        item["sources"][0].pop("attribution")
        item.pop("source_history")
    elif mode == "no_history":
        item.pop("source_history")
    elif mode == "different_search":
        item["retrieved_sources"] = []
    elif mode == "different_text":
        refs[0]["text"] = "Чужая цитата."
    else:
        refs[0].pop("text")
    result = form._references(item, refs)
    assert "стр. 12" in result and "Выбор специалиста" not in result
    assert TABLE not in result and "Чужая цитата" not in result


def test_bookmarks_without_basis_are_not_sources():
    item, _ = example()
    assert form._references(item, []) == "Источники ответа не указаны."


@pytest.mark.parametrize("text", ["Х" * 597 + " 123,45", "Узел\n" * 12 + "45", "Ячейка\x00текст"])
def test_no_broken_number_or_invalid_content(text):
    item, refs = example(text, TABLE)
    result = form._references(item, refs)
    assert result.count("стр. 12") == 2 and TABLE in result
    assert text[:3] not in result and text[-3:] not in result


def test_cell_budget_protects_all_addresses():
    item, refs = example("М" * 318 + "0", "Н" * 318 + "1")
    result = form._references(item, refs)
    assert result.count("стр. 12") == 2 and "ММ" in result and "НН" not in result
    assert "в карточке ответа" in result
    refs[0]["file"] = "Ж" * 32500 + ".pdf"
    item["sources"][0]["file"] = item["retrieved_sources"][0]["file"] = refs[0]["file"]
    result = form._references(item, refs)
    assert result.count("стр. 12") == 2 and "ММ" not in result and "НН" not in result
    assert len(result.encode("utf-16-le")) <= 2 * 32767


def test_missing_original_remains_visible_and_linebreaks_are_portable():
    item, refs = example(TABLE.replace("\n", "\r\n"))
    refs[0]["proof"] = "Исходный файл в загрузках не хранится."
    result = form._references(item, refs)
    assert "Подлинник не загружен" in result and TABLE in result and "\r" not in result


@pytest.mark.parametrize("sha", ["doc_sha", "raw_sha", "sha256"])
def test_choice_requires_identified_edition_for_each_source(sha):
    item, refs = example("Первый фрагмент.", TABLE)
    for record in (item["sources"][0], item["retrieved_sources"][0]):
        record.pop("doc_sha")
    before = deepcopy(item)
    result = form._references(item, refs)
    assert item == before
    assert "Первый фрагмент" not in result and "не закреплена" in result
    assert TABLE in result and result.count("Выбор специалиста") == 1
    for record in (item["sources"][0], item["retrieved_sources"][0]):
        record[sha] = "a" * 64
    refs[0]["sha256"] = "a" * 64
    assert "Первый фрагмент" in form._references(item, refs)


@pytest.mark.parametrize("field", ["file", "loc"])
def test_same_fragment_at_another_address_must_not_appear(field):
    item, refs = example(TABLE)
    refs[0][field] = "Чужой адрес"
    with pytest.raises(ValueError, match="Адрес сверенной"):
        form._references(item, refs)


@pytest.mark.parametrize("invalid", ["\x00", "\ufffe", "\uffff"])
def test_unprintable_quote_does_not_break_other_sources(invalid):
    item, refs = example(f"Повреждён{invalid} итог 43,1", TABLE)
    result = form._references(item, refs)
    assert "Повреждён" not in result and "43,1" not in result
    assert result.count("стр. 12") == 2 and TABLE in result and "непечатаемые" in result


@pytest.mark.parametrize("damage", ["lost", "changed"])
def test_damage_to_history_keeps_addresses_and_explains_how_to_reselect(damage):
    item, refs = example(TABLE, "Второй фрагмент.")
    if damage == "lost":
        item.pop("source_history")
    else:
        item["source_history"][0]["old_text"] = "Иная редакция."
    result = form._references(item, refs)
    assert result.count("стр. 12") == 2 and result.count("Выдержка сверена по индексу") == 2
    assert "Выберите фрагмент заново" in result
    assert TABLE not in result and "Второй фрагмент." not in result and PRIVATE not in result


@pytest.mark.parametrize("full", ["А" * 597 + "1,3", "Строка\r\n" * 11 + "1,3"])
def test_budget_uses_full_text_without_truncating_decimal(full):
    item, refs = example(full, "Итог 90,01")
    result = form._references(item, refs)
    assert result.count("стр. 12") == 2
    assert full.replace("\r\n", "\n") in result
    assert "Итог" not in result and "в карточке ответа" in result


def test_only_attributed_source_gets_an_excerpt_in_mixed_list():
    item, refs = example(TABLE, "Строка из поиска.")
    item["sources"][0] = item["retrieved_sources"][0].copy()
    item["source_history"].pop(0)
    result = form._references(item, refs)
    assert TABLE not in result and "Строка из поиска." in result
    assert "Выберите фрагмент заново" not in result
    assert result.count("стр. 12") == 2 and result.count("Выбор специалиста") == 1


@pytest.mark.parametrize("token", ["\x00", "\ufffe", "\uffff"])
def test_quote_warning_does_not_displace_address_in_nearly_full_cell(token):
    item, refs = example("Данные" + token)
    long_name = "Д" * 32675 + ".pdf"
    refs[0]["file"] = item["sources"][0]["file"] = item["retrieved_sources"][0]["file"] = long_name
    result = form._references(item, refs)
    assert len(result.encode("utf-16-le")) <= 2 * 32767
    assert long_name in result and "стр. 12" in result and token not in result
