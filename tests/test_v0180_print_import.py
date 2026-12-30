"""Чтение собственной выгрузки и адреса на продолжениях печатного листа."""
import pytest
from openpyxl import Workbook, load_workbook

from pmoos.ingest.remarks import table_remarks
from pmoos.output.answers_table import save_xlsx
from pmoos.output.print_layout import PRINT_TITLE


def _book(path, number="31", flags=" ⚠ПРОВЕРИТЬ ⚠БЕЗ ОПОРЫ"):
    wb = Workbook()
    ws = wb.active
    ws.title = "Ответы на замечания"
    ws.append(["№", "ТИП", "ТОМ ООС", "ЗАМЕЧАНИЕ", "ОТВЕТ", "ИСТОЧНИК", "СТАТУС"])
    ws.append([number + flags, "Проверка", "4", "Какова температура?", "Данные\n" * 75, "Лист 12", "проверить"])
    save_xlsx(wb, path)
    return load_workbook(path)


@pytest.mark.parametrize("number", ["007", "12-а", "А-07", "E32", "№ 12/Б", "2-1.11.14.25.01", "01.20"])
@pytest.mark.parametrize("flags", ["", " ⚠НЕ ПРОВЕРЕН", " ⚠ПРОВЕРИТЬ ⚠БЕЗ ОПОРЫ",
                                   " ✗ОТКЛОНЁН", " ⚠НЕ ПРОВЕРЕН ⚠БЕЗ ОПОРЫ"])
def test_number_and_warning_in_each_part(tmp_path, number, flags):
    path = tmp_path / "Ответы.xlsx"
    book = _book(path, number, flags)
    page = book[PRINT_TITLE]
    assert book.active["A2"].value == number + flags
    assert sum(page.column_dimensions[k].width for k in "ABC") <= 96
    assert page.page_setup.fitToWidth == 1
    parts = []
    for a, b, c in page.iter_rows(min_row=3):
        prefix, address = a.value.rsplit("\n", 1)
        assert prefix == number + flags
        assert a.hyperlink.location == f"'Ответы на замечания'!{address}"
        assert a.data_type == "s" and a.hyperlink.target is None
        if address == "E2":
            parts.append(c.value)
    assert len(parts) >= 5 and "".join(parts) == book.active["E2"].value
    before = path.read_bytes()
    assert [(r.number, r.text) for r in table_remarks(path)] == [(number, "Какова температура?")]
    assert path.read_bytes() == before


def test_reopen_old_snapshot_uses_current_source(tmp_path):
    path = tmp_path / "Сверка.xlsx"
    book = _book(path)
    sheet = book[PRINT_TITLE]
    # В 0.179 длинный номер — в A2 отдельным полем, в остальных строках лишь адрес.
    for a, b, c in sheet.iter_rows(min_row=3):
        a.value = a.value.splitlines()[-1]
    sheet.title = "Сохранённый снимок"
    book.move_sheet(sheet, offset=-1)
    ws = book["Ответы на замечания"]
    ws["D2"] = "Новая редакция замечания?"
    ws.append(["2", "Текст", "4", "Дополнительный вопрос?", "", "", ""])
    book.save(path)
    assert [(r.number, r.text) for r in table_remarks(path)] == [
        ("31", "Новая редакция замечания?"), ("2", "Дополнительный вопрос?")]


@pytest.mark.parametrize("mode", ["removed", "hidden", "veryHidden", "renamed"])
def test_orphan_snapshot_does_not_replace_source(tmp_path, mode):
    path = tmp_path / "Печать.xlsx"
    book = _book(path)
    if mode == "removed":
        book.remove(book.active)
    elif mode == "renamed":
        book.active.title = "Другая таблица"
    else:
        book.active.sheet_state = mode
    book.save(path)
    with pytest.raises(ValueError, match="исходный лист"):
        table_remarks(path)


@pytest.mark.parametrize("title", ["Для печати", "Печать · Разбор", "Список 2"])
def test_keep_other_lists_even_with_print_title(tmp_path, title):
    path = tmp_path / "Два.xlsx"
    book = _book(path)
    book[PRINT_TITLE].title = "Снимок"
    source = book.create_sheet(title)
    source.append(["№", "Замечание"])
    source.append(["2", "Важное замечание из второго списка."])
    book.save(path)
    with pytest.raises(ValueError, match="несколько списков"):
        table_remarks(path)


@pytest.mark.parametrize("title", ["Для печати", "Печать · Разбор"])
def test_user_sheet_is_not_a_snapshot(tmp_path, title):
    path = tmp_path / "Форма.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = title
    sheet.append(["№", "Замечание"])
    sheet.append(["001", "Сверить источник."])
    book.save(path)
    assert [r.number for r in table_remarks(path)] == ["001"]


@pytest.mark.parametrize("where,value", [("A3", "№"), ("D3", "Лишняя графа"), ("C3", "=1+2"),
                                         ("A1", None), ("A25", "Новый вопрос")])
def test_changed_structure_needs_review(tmp_path, where, value):
    path = tmp_path / "Проверка.xlsx"
    book = _book(path)
    book[PRINT_TITLE][where].value = value
    book.save(path)
    with pytest.raises(ValueError, match="структура печатной копии"):
        table_remarks(path)


@pytest.mark.parametrize("number", ["я"*81, "перенос\nC4", "6\uf043", "X"*300])
def test_unusual_number_is_a_field_and_not_a_link_target(tmp_path, number):
    book = _book(tmp_path / "Сверка.xlsx", number, "")
    rows = list(book[PRINT_TITLE].iter_rows(min_row=3))
    assert rows[0][0].hyperlink.location == "'Ответы на замечания'!A2"
    assert rows[0][2].value == number.replace("\uf043", "[U+F043]")
    assert book.active["A2"].value == number
    assert all(a.value == a.hyperlink.location.split("!")[-1] for a, b, c in rows)
    if "\uf043" in number:
        assert "сверьте" in rows[0][1].value


def test_primary_formula_still_blocks_reading(tmp_path):
    path = tmp_path / "Проверка.xlsx"
    book = _book(path)
    book.active["D2"] = "=1+1"
    book.save(path)
    with pytest.raises(ValueError, match="формула"):
        table_remarks(path)


@pytest.mark.parametrize("mask,expected", [("0000", "0012"), ("000000", "000012"), ("General", "12")])
def test_number_format_is_kept_on_paper_and_on_input(tmp_path, mask, expected):
    wb = Workbook()
    ws = wb.active
    ws.title = "Ответы на замечания"
    ws.append(["№", "Замечание"])
    ws.append([12, "Проверить отметки."])
    ws["A2"].number_format = mask
    path = save_xlsx(wb, tmp_path / "Номера.xlsx")
    saved = load_workbook(path)
    assert saved.active["A2"].value == 12 and saved.active["A2"].number_format == mask
    assert saved[PRINT_TITLE]["A3"].value == expected + "\nB2"
    assert [r.number for r in table_remarks(path)] == [expected]


def test_two_real_tables_both_with_print_layout(tmp_path):
    book = Workbook()
    for ws, name in [(book.active, "Ответы на замечания"), (book.create_sheet(), "Таблица изменений")]:
        ws.title = name
        ws.append(["№", "Замечание"])
        ws.append(["1", "Сверить расходы."])
    path = save_xlsx(book, tmp_path / "Оба.xlsx")
    with pytest.raises(ValueError, match="несколько списков") as exc:
        table_remarks(path)
    assert "Для печати" not in str(exc.value) and "Печать · " not in str(exc.value)


def test_snapshot_of_179(tmp_path):
    book = Workbook()
    ws = book.active
    ws.title = "Ответы на замечания"
    ws.append(["№", "Замечание"])
    ws.append(["12-а", "Проверить высоту выпуска."])
    page = book.create_sheet("Для печати")
    page.append(["Ответы на замечания"])
    page.append(["№ / ячейка", "Графа", "Снимок при выгрузке. Правки и фильтры в Excel здесь не отражаются."])
    page.append(["12-а\nB2", "ЗАМЕЧАНИЕ", "Проверить исходную редакцию."])
    path = tmp_path / "Старая.xlsx"
    book.save(path)
    assert [(r.number, r.text) for r in table_remarks(path)] == [("12-а", "Проверить высоту выпуска.")]
