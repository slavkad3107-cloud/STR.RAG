"""Проверка рабочих форм. Выдача, исходные ячейки и карточки остаются независимыми."""

from copy import deepcopy

import pytest
from openpyxl import Workbook, load_workbook

from pmoos.output import answer_form as form, print_layout
from pmoos.output.form_task import task_text
from test_v0213_form_task import sample


@pytest.mark.parametrize(
    "body",
    [
        "Уточнённые значения приведены на листе 24 в приложении.",
        "Выполнена оценка шума в приложении 4. Требования соблюдены.",
        "Указана проектная мощность. Строительство будет выполнено летом.",
        "Перечень изменён, прежний ответ «Расчёт будет уточнён» исключён.",
    ],
)
def test_substantive_text_after_acknowledgement_is_not_a_promise(body):
    card = sample("Замечание №4.7 принято. " + body)
    before = deepcopy(card)
    assert not task_text(card)
    assert body in form._response(card)
    assert before == card


def test_suppressed_task_does_not_replace_selected_expert_answer_or_notes():
    card = sample(user_answer="См. приложение к пояснительной записке.", expert_fields=["answer"])
    before = deepcopy(card)
    response = form._response(card)
    assert card["user_answer"] in response
    assert "Исходный черновик доступен" not in response
    assert before == card


def test_uncertain_multi_volume_location_includes_original_question_and_scope():
    remark = "Проверить количество материалов по ведомостям. Том 2.8 и Том 4.1."
    card = sample(remark=remark, missing_data="", target_volumes=["2.8", "4.1"])
    response = form._response(card)
    assert "Ответ не подготовлен" in response
    assert remark in response
    assert "в каждом" in response and card["edit_location"] not in response
    assert "будет уточнён" not in response


def test_no_guesses_from_a_long_question_or_a_quoted_promise():
    for value in ("Проверить материалы. " * 70, "Расчёт будет уточнён после получения сведений."):
        card = sample(remark=value, missing_data="")
        response = task_text(card)
        assert "каждое требование" in response and value not in response


def test_distinguish_sheet_in_question_from_page_in_card():
    card = sample(
        remark="Проверить объёмы работ. Том 2.8, лист 24.", edit_location="Том 2.8, таблица 8.3, стр. 27"
    )
    before = deepcopy(card)
    text = form._response(card)
    assert "лист" in text and "штампе" in text and "PDF" in text and "стр. 27" in text
    assert "не подготовлен" in text and "Расчёт будет" not in text
    assert before == card


@pytest.mark.parametrize(
    "state,label",
    [
        ("draft", "Черновик"),
        ("proposed", "Черновик"),
        ("rejected", "Отклонено"),
        ("accepted", "Для сверки"),
        ("edited", "Для сверки"),
        ("", "Для сверки"),
    ],
)
@pytest.mark.parametrize("number_column", [0, 2])
def test_continue_the_status_outside_the_text_and_keep_original_links(tmp_path, state, label, number_column):
    book = Workbook()
    tab = book.active
    tab.title = "Ответы на замечания"
    head = ["№ замечания", "Пункт", "Замечание", "Ответ", "Источник"]
    value = "Принято. " + "Продолжение текста с номером и формулами 123. " * 54
    row = ["6.2", "17", "Замечание. " * 126, value, "Лист 18. " * 139]
    head[0], head[number_column] = head[number_column], head[0]
    row[0], row[number_column] = row[number_column], row[0]
    tab.append(head)
    tab.append(row)
    print_layout.prepare_book(
        book,
        answer_form=True,
        number_column=number_column,
        answer_labels=(form._print_label(dict(status=state, answer=value)),),
    )
    path = tmp_path / "Печать.xlsx"
    book.save(path)
    saved = load_workbook(path)
    assert [cell.value for cell in saved.active[2]] == row
    pieces = []
    for cells in saved[print_layout.PRINT_TITLE].iter_rows(min_row=3):
        ref, caption, part = [c.value for c in cells]
        address = ref.splitlines()[-1]
        assert cells[0].hyperlink.location.endswith("!" + address)
        if address == "D2":
            assert (label in caption) == bool(pieces)
            assert "6.2\nD2" == ref
            pieces.append(part)
        else:
            assert label not in caption
    assert len(pieces) > 2 and "".join(pieces) == value


def test_wrong_label_count_stops_print_copy():
    book = Workbook()
    book.active.title = "Ответы на замечания"
    book.active.append(["№", "Замечание", "Ответ", "Источник"])
    book.active.append(["12", "Вопрос", "Текст", "Лист 3"])
    with pytest.raises(ValueError, match="пометок"):
        print_layout.prepare_book(book, answer_form=True, answer_labels=("Отклонено", "Черновик"))


def test_general_printing_unaffected():
    book = Workbook()
    book.active.title = "Ответы на замечания"
    book.active.append(["№", "Замечание", "Ответ", "Источник"])
    book.active.append(["12", "Вопрос", "Строка. " * 270, "Лист 3"])
    print_layout.prepare_book(book)
    assert all("Черновик" not in row[1] for row in list(book[print_layout.PRINT_TITLE].values)[2:])


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize("marked", [True, False])
def test_numbers_in_notice_follow_written_documents_after_manual_revision(monkeypatch, tmp_path, fmt, marked):
    from app.gui import server
    from docx import Document
    from test_v0195_answer_form import PROJECT, create, save

    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)
    paths, file, data = create(fmt, marked=marked)
    a, c = data["answers"]
    data["answers"][0] = sample(
        number=a["number"], remark=a["remark"], target_volumes=["2.4"], edit_location="Том 2.4, лист 10."
    )
    data["answers"][1] = sample(
        number=c["number"], remark=c["remark"], target_volumes=["2.5"], edit_location="Том 2.5, лист 11."
    )
    save(paths, data)

    def verify(expected):
        before = paths["answers"].read_bytes()
        result = server.api_export({}, dict(project=PROJECT, kind="answer_form"))
        assert result["task_numbers"] == expected
        assert "print_labels" not in result
        w = Document(form.open_file(PROJECT, result["revision"], "docx")).tables[0]
        x = load_workbook(form.open_file(PROJECT, result["revision"], "xlsx")).active
        for n in (1, 2):
            assert w.cell(n, 4).text == x.cell(n + 1, 5).value
            assert ("Исходный черновик доступен" in w.cell(n, 4).text) == (w.cell(n, 0).text in expected)
        assert before == paths["answers"].read_bytes()
        return w

    verify(["004", "12-а"])
    manual = "Объёмы работ уточнены в представленном документе."
    item = server.api_answers(dict(project=PROJECT), None)["answers"][0]
    server.api_answer_edit(
        {}, dict(project=PROJECT, number="004", revision=item["revision"], fields={"answer": manual})
    )
    assert manual in verify(["12-а"]).cell(1, 4).text
