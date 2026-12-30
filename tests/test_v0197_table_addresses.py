"""Различаем место предлагаемой правки, основание расчёта и адрес в подлинном замечании."""

from copy import deepcopy

import pytest
from docx import Document

from pmoos import table_refs as tr
from pmoos.output.answers_table import review_flags
from pmoos.output.book_tables import card_tables
from pmoos.output.docx_writer import plan_corrections

LOCATION = "Том 8.2, п. 2.2, Таблицы 2.7, 2.8, 2.9"
TARGET = ["таблица " + n + " (том 8.2)" for n in ("2.7", "2.8", "2.9")]
SOURCE = "Для выполнения работ необходимы ведомости (Том 5.2, Том 5.3, Том 5.4)."
REMARK = "Том 8.2, п.2 (лист 17; табл.2.10, табл.2.8, табл.2.9)."


def row(text="", **kw):
    return {"answer": text, "sources": [], **kw}


@pytest.mark.parametrize("heading", ["нумерация таблиц", "таблицы", "в таблицах", "табл."])
@pytest.mark.parametrize("separator", [" ", "   ", "\n", "\u00a0"])
def test_data_request_and_edit_address_are_separate(heading, separator):
    preface = "Не хватает сведений о сроках (том 5.1, стр. 14)." + separator
    preface += "После получения данных правка вносится в: " + LOCATION + "."
    draft = "В томе 8.2 исправляется " + heading + " 2.7, 2.8, 2.9." + separator + SOURCE
    for part in (preface, draft, preface + "\n" + draft):
        a = row(part)
        assert tr.table_warnings(a) == TARGET
        assert "нет подтверждения в выдержках: том 8.2 — таблицы 2.7, 2.8, 2.9" in review_flags(a)


@pytest.mark.parametrize(
    "prefix",
    [
        "Данные из тома 1.4, стр. 82.",
        "Взято из отчёта (файл_том 1.4, стр. 82 (таблица)).",
        "Заполнить «<500 м>».",
    ],
)
def test_location_does_not_inherit_quantity_or_page(prefix):
    a = row(prefix + " После получения данных правка вносится в: Том 8.2, таблица 2.8 (стр. 77).")
    assert tr.table_warnings(a) == ["таблица 2.8 (том 8.2), стр. 77"]


@pytest.mark.parametrize(
    "src",
    [
        "согласно ведомости",
        "с учетом графика",
        "на основании ведомостей",
        "по данным проекта",
        "в соответствии с графиком",
    ],
)
@pytest.mark.parametrize("field", ["edit_location", "edit_shall"])
def test_foreign_input_inside_statement(src, field):
    part = f"Перечень, сформированный {src} (Том 5.1, 5.2, стр. 100), представлен в таблице 8.7."
    a = row(target_volumes=["8.2"], **{field: part})
    assert tr.table_warnings(a) == ["таблица 8.7 (том 8.2)"]
    assert "сверить том" in tr.table_warnings(row(part))[0]


@pytest.mark.parametrize(
    "note",
    [
        "принято значение 5,92 км по том 3.1.2, стр. 22",
        "согласно данным отчёта, том 3.1.2, стр. 22",
        "по данным тома 3.1.2, стр. 22",
    ],
)
def test_keep_measurement_but_not_page_from_input(note):
    a = row(f"В таблице 4.3 тома 8.2 расстояние 5,92 км ({note}).")
    warnings = tr.table_warnings(a)
    assert "таблица 4.3 (том 8.2)" in warnings
    assert any("сверить" in m and "5,92 км" in m for m in warnings)
    assert not any("стр. 22" in m or "том 3.1.2" in m for m in warnings)


@pytest.mark.parametrize("letter", ["А", "Б", "В"])
def test_context_for_manual_and_per_volume_changes(letter):
    a = row(volume_edits={})
    for i in [1, 2, 3]:
        text = f"Смета {letter} приведена в таблице 4.{7 if i < 3 else 8}. Объёмы уточнены по данным смежной книги (том 5.{i})."
        a["volume_edits"][f"8.{i}"] = {"edit_shall": text}
        a.setdefault("edit_shall", text)
    assert tr.table_warnings(a) == ["таблица 4.7 (том 8.1)", "таблица 4.7 (том 8.2)", "таблица 4.8 (том 8.3)"]
    a["edit_shall"] = "См. таблицу 6.9."
    assert "таблица 6.9" in tr.table_warnings(a)


@pytest.mark.parametrize("volumes", ["Том 8.1, 8.2, 8.3", "тома 8.1–8.3", "Том 8.1, том 8.2 и том 8.3"])
@pytest.mark.parametrize("word", ["Таблица", "таблицы", "табл."])
def test_location_can_have_common_tables_and_volumes(volumes, word):
    a = row(edit_location=f"{volumes}, п. 3.1, {word} 3.2, 4.3")
    assert set(tr.table_warnings(a)) == {
        f"таблица {n} (том 8.{i})" for n in ["3.2", "4.3"] for i in [1, 2, 3]
    }


@pytest.mark.parametrize("tail", ["4.3 м", "4.3 км", "4.3 т/год", "2024 г.", "4.3 мм"])
def test_singular_location_excludes_measurements(tail):
    assert tr.table_labels("Таблица 3.1, " + tail, in_location=True) == {"3.1"}
    assert tr.table_labels("Таблица 3.1, 4.2") == {"3.1"}


@pytest.mark.parametrize("head", ["Табл. 4.2.", "Таблица 4.2.", "Таблица 4.2 (том 8.2)."])
def test_that_caption_keeps_measurement(head):
    a = row(head + " Высота ИЗА 7010 составляет 25 м.")
    assert any("сверить по ячейке 25 м" in s for s in tr.table_warnings(a))


def test_keep_previous_value_for_see_table():
    a = row("Высота ИЗА 7010 составляет 25 м. См. таблицу 4.2.")
    assert any("25 м" in s for s in tr.table_warnings(a))


def test_explicit_pair_is_not_a_product():
    a = row("В таблице 2.2 тома 8.1, стр. 10. В таблице 2.3 тома 8.2, стр. 30.")
    assert tr.table_warnings(a) == ["таблица 2.2 (том 8.1), стр. 10", "таблица 2.3 (том 8.2), стр. 30"]


@pytest.mark.parametrize(
    "text",
    ["Таблица 2.2 тома 8.1 и таблица 2.3 тома 8.2", "В таблице 2.2 на стр. 20 и таблице 2.3 на стр. 21"],
)
def test_ambiguous_pairs_are_manual(text):
    warns = tr.table_warnings(row(text))
    assert len(warns) == 1 and "сверить" in warns[0] and "2.3" in warns[0] and "2.2" in warns[0]


@pytest.mark.parametrize(
    "other",
    [
        "ГОСТ Р 1.1-2020",
        "СНиП 2.04-99",
        "СП 3.4",
        "«Рекомендации по проверке измерений», 2004 г.",
        "«Методика измерений»",
    ],
)
def test_external_caption_cannot_be_proved_by_local_doc(other):
    old = "Механизмы находятся на эксплуатационном участке строительной площадки."
    text = f"Механизмы учитываются согласно {other} (табл.2.7, примечание 1)."
    doc = Document()
    doc.add_paragraph("Таблица 2.7. Исходные данные")
    doc.add_paragraph(old)
    a = row(
        number="1",
        status="accepted",
        target_volumes=["8.2"],
        edit_was=old,
        edit_shall=text,
        was_verified=True,
        sources=[{"file": "Том 8.2.pdf", "loc": "стр. 3", "snippet": "Таблица 2.7"}],
    )
    warnings = tr.table_warnings(a)
    assert len(warnings) == 1 and "указанному изданию" in warnings[0] and "том 8.2" not in warnings[0]
    plan, _ = plan_corrections(doc, [a], "8.2")
    assert plan[0]["mode"] == "manual" and "изданию" in plan[0]["hint"]


def test_incomplete_genitive_list_is_not_inserted():
    doc = Document()
    old = "Техника согласована для работы на территории строящегося объекта."
    doc.add_paragraph("Таблица 2.7. Техника")
    doc.add_paragraph(old)
    a = row(
        number="1",
        status="accepted",
        edit_was=old,
        was_verified=True,
        edit_shall="Описание таблиц 2.7, 2.8, 2.9 дано в разделе работ.",
        sources=[{"file": "Том 8.2.pdf", "loc": "стр. 3", "snippet": "Таблица 2.8"}],
    )
    plan, _ = plan_corrections(doc, [a], "8.2")
    assert plan[0]["mode"] == "manual" and "2.9" in plan[0]["hint"]


@pytest.mark.parametrize("empty", [[], None, False, {}, {"not": "a list"}])
def test_search_cannot_override_empty_choice(empty):
    hit = {"file": "Том 8.2.pdf", "loc": "стр. 2", "snippet": "Таблица 2.7"}
    a = row("Таблица 2.7 тома 8.2.", retrieved_sources=[hit], sources=empty)
    assert tr.table_warnings(a) == TARGET[:1]
    del a["sources"]
    assert tr.table_warnings(a) == []


def test_cache_must_be_rebuilt_after_change_of_rules():
    title = "Таблица 2.7"
    file = "Том 8.2.pdf"
    a = row(title, sources=[{"file": file, "loc": "стр. 2", "snippet": "Таблица 2.7"}])
    a["table_checks"] = {"sources": tr._key(list(tr._excerpts(a))), "results": {tr._key([title, ""]): []}}
    before = deepcopy(a)
    assert "актуальной" in tr.table_warnings(a)[0]
    assert a == before
    corpus = {"grid_tables": {file: {(2, title): {2: ["Масса | 1"]}}}}
    assert tr.refresh_table_checks(a, corpus)
    assert not tr.table_warnings(a)
    assert not tr.refresh_table_checks(a, corpus)
    a["sources"] = []
    assert tr.table_warnings(a)


def test_location_and_answer_cache_differ():
    value = "Таблица 2.7, 3.8"
    a = row(value, edit_location=value)
    assert tr.refresh_table_checks(a, {"pages": {("doc", 2): []}})
    assert len(a["table_checks"]["results"]) == 2
    assert "таблица 3.8" in tr.table_warnings(a)


def test_grouping_keeps_distinct_pages_and_volumes():
    items = TARGET + [
        TARGET[0] + ", стр. 31",
        TARGET[1] + ", стр. 31",
        "таблица 2.7 (том 8.3)",
        "таблица Б.4",
    ]
    assert tr.format_missing(items) == (
        "таблица 2.9 (том 8.2); том 8.2, в тексте указана стр. 31 — таблицы 2.7, 2.8; таблица 2.7 (том 8.3); таблица Б.4"
    )


@pytest.mark.parametrize(
    "bad",
    [
        None,
        [],
        ["8.1"],
        ["8.2", "8.3"],
        ["8.2/1"],
        ["8.2.pdf"],
        ["файл_том 8.2"],
        ["8.2, том 8.3"],
        "8.2",
        {},
    ],
)
def test_quick_links_require_a_single_matching_target(bad):
    assert not card_tables(REMARK, bad)


@pytest.mark.parametrize(
    "text",
    [
        None,
        {},
        42,
        "Том 8.2 (таблица 1.1) внешнего справочника.",
        "Том 8.2 (табл. 2.1–2.14).",
        "В разделе приведена таблица 2.8.",
        "Не том 8.2 (таблица 2.7).",
    ],
)
def test_quick_links_cannot_be_guessed(text):
    assert not card_tables(text, ["8.2"])


def test_quick_links_are_from_the_remark_and_sorted():
    assert card_tables(REMARK, ["8.2"]) == ["2.8", "2.9", "2.10"]


@pytest.mark.parametrize(
    "data",
    [
        "Данные получены из ПОС (том 5.2).",
        "Для уточнения необходимы данные ПОС (том 5.2, том 5.3).",
        "Суммы уточнены по Ведомостям (том 5.2).",
        "Сведения приведены по ведомости (том 5.2).",
        "Данные взяты из ПОС (том 5.2).",
    ],
)
@pytest.mark.parametrize("order", [0, 1])
def test_data_note_either_side(data, order):
    table = "Сроки занесены в таблицу 2.7."
    text = table + " " + data if order else data + " " + table
    assert tr.table_warnings(row(edit_shall=text, target_volumes=["8.2"])) == TARGET[:1]


def test_volume_is_not_a_length():
    a = row("В томе 8.2 см. табл. 2.7. В томе 8.1 см. табл. 2.8.")
    assert tr.table_warnings(a) == [TARGET[0], "таблица 2.8 (том 8.1)"]
    assert any("25 см" in m for m in tr.table_warnings(row("Высота 25 см. См. таблицу 2.7.")))


def test_group_display_does_not_remove_distinct_pages():
    message = tr.format_missing([TARGET[0], TARGET[0] + ", стр. 7", TARGET[0] + ", стр. 41"])
    assert message.count("2.7") == 2 and "стр. 7" in message and "стр. 41" in message


@pytest.mark.parametrize("word", ["таблицах", "таблице", "таблица", "таблиц", "табл.", "табл"])
@pytest.mark.parametrize("sep", ["-", "–", "—", "−", "‑", "‐", "‒"])
def test_dash_does_not_hide_middle_number(word, sep):
    a = row(f"Сроки в {word} 2.7{sep}2.9.", sources=[{"snippet": "Таблица 2.7\nТаблица 2.9"}])
    assert tr.table_warnings(a) == ["таблица 2.8"]


@pytest.mark.parametrize("sep", ["; ", " / ", " и № ", " − "])
def test_lists_inside_sentence(sep):
    a = row(f"В томе 8.2 см. табл. 2.7{sep}2.8.")
    assert tr.table_warnings(a) == TARGET[:2]


@pytest.mark.parametrize(
    "bad",
    ["отсутствует в проекте", "исключена", "не представлена", "не существует", "не найдена", "не приведена"],
)
def test_denial_is_not_a_heading(bad):
    title = "Таблица 2.7 " + bad + "."
    a = row("См. таблицу 2.7.", sources=[{"snippet": title}])
    assert tr.table_warnings(a) == ["таблица 2.7"]
    assert not tr.table_caption(title)


@pytest.mark.parametrize("detail", ["лист 98", "п. 5.2", "п.5.2", "пункт 5.2", "лист № 13"])
def test_caption_alone_never_confirms_section_or_printed_leaf(detail):
    a = row(
        "В таблице 2.7 (том 8.2, " + detail + ").",
        sources=[{"file": "Том 8.2.pdf", "loc": "стр. 98", "snippet": "5.4. Заголовок\nТаблица 2.7"}],
    )
    assert any("сверить по оригиналу" in s for s in tr.table_warnings(a))
    assert not tr.local_table_reference(a["answer"])


def test_section_in_other_document_stays_separate():
    s = (
        "В п. 2.1 тома 8.2 (Таблица 2.7) "
        + "описание монтажных работ и сроков " * 4
        + "согласно постановлению, п.40."
    )
    a = row(s, sources=[{"file": "Том 8.2.pdf", "snippet": "Таблица 2.7"}])
    assert tr.table_warnings(a) == ["таблица 2.7 (том 8.2) — сверить по оригиналу п. 2.1"]


def test_additional_measurement_after_comma():
    a = row("В таблице 2.7 тома 8.2 уточнена высота, принято значение 4,21 м по тому 3.1, стр. 16.")
    notes = tr.table_warnings(a)
    assert TARGET[0] in notes
    assert "4,21 м" in " ".join(notes) and "стр. 16" not in " ".join(notes)


def test_semicolon_can_complete_address():
    a = row(
        "В томе 8.2; сведения приведены в таблице 2.7.",
        sources=[{"file": "Том 8.3.pdf", "snippet": "Таблица 2.7"}],
    )
    assert tr.table_warnings(a) == TARGET[:1]


def test_standard_after_table():
    a = row("Данные из таблицы 2.7 СП 111.2024.", sources=[{"file": "Том 8.2.pdf", "snippet": "Таблица 2.7"}])
    assert "изданию" in tr.table_warnings(a)[0]
