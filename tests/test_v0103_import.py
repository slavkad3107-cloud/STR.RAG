"""Регрессии повторного чтения форм, нумерации и проверки при выдаче."""
import os

import docx
import openpyxl
import pytest

from pmoos.ingest import remarks as R
from pmoos.ingest.remark_files import current_file, save_version, versions
from pmoos.output.issue_package import _check_requirements, _hash

OWN = ["№", "ТИП", "ТОМ ООС", "ЗАМЕЧАНИЕ", "ОТВЕТ", "ИСТОЧНИК", "СТАТУС"]
OTHER = "Ответ. Данные приняты с учётом внесённых изменений." * 6


def pairs(rows):
    return [(v.number, v.text) for v in R._remarks_from_rows(rows)]


def make_file(path, *tables):
    if path.suffix == ".docx":
        d = docx.Document()
        for rows in tables:
            t = d.add_table(len(rows), max(map(len, rows)))
            for row, data in zip(t.rows, rows):
                for cell, value in zip(row.cells, data):
                    cell.text = str(value)
        d.save(path)
    else:
        wb = openpyxl.Workbook()
        for i, rows in enumerate(tables):
            ws = wb.create_sheet() if i else wb.active
            for row in rows:
                ws.append(row)
        wb.save(path)
        wb.close()
    return path


@pytest.mark.parametrize("flag", ["", " ⚠НЕ ПРОВЕРЕН", " ⚠ПРОВЕРИТЬ", " ✗ОТКЛОНЁН", " ⚠БЕЗ ОПОРЫ",
                                  " ⚠ПРОВЕРИТЬ ⚠БЕЗ ОПОРЫ", " ✗ОТКЛОНЁН ⚠БЕЗ ОПОРЫ"])
def test_marks_only_in_exported_form(flag):
    q = "Срок?"
    num = "2-1.11.14.25.01"
    row = [num+flag, "Вода", "6", q, OTHER, OTHER, "принято"]
    assert pairs([OWN, row]) == [(num, q)]
    assert pairs([["№", "Замечание"], [num+flag, q]]) == [(num+flag, q)]


@pytest.mark.parametrize("title", ["Замечание", "Текст замечаний", "Содержание замечания",
                                   "ЗАМЕЧАНИЯ ЭКСПЕРТА", "Замечания\nэкспертизы", "Вывод о несоответствии",
                                   "Содержание", "Суть замечания", "Текст замечания госэкспертизы"])
def test_headings_and_context(title):
    head = ["№ п/п", "Ответ на замечание", "Основание", "№ замечания", title, "Ссылка на материалы"]
    rows = [["Перечень замечаний"], [], head, ["1", OTHER, "п. 5", "12-а", "Шум?", "Том 5"], head,
            ["2", OTHER, "", "13", "Расчёт.", ""]]
    assert pairs(rows) == [("12-а", "Шум? Том 5 п. 5"), ("13", "Расчёт.")]


@pytest.mark.parametrize("ext", [".docx", ".xlsx", ".xlsm"])
def test_named_column_outside_active_sheet_and_legacy_check(ext, tmp_path):
    other = [["Наименование", "Цена"]] + [["Материал", "2"]]*4
    form = [OWN, ["14 ⚠ПРОВЕРИТЬ", "Вода", "6.2", "Исправить.", OTHER, OTHER, "ок"]]
    path = make_file(tmp_path / ("Список"+ext), other, form)
    assert [(r.number, r.text) for r in R.load_remarks(path, {})] == [("14", "Исправить.")]
    paths = dict(remarks_dir=tmp_path)
    data = {"answers": [dict(number="14", remark="Исправить.")]}
    _check_requirements(paths, data)
    data["remarks_file"] = dict(name=path.name, sha256=_hash(path))
    _check_requirements(paths, data)
    data["answers"][0]["remark"] = OTHER
    with pytest.raises(ValueError, match="текст"):
        _check_requirements(paths, data)


@pytest.mark.parametrize("ext", [".docx", ".xlsx"])
@pytest.mark.parametrize("bad", [
    [["№", "Ответ на замечание"], ["7", OTHER]],
    [["Итоги"], ["Ответ", "№"], [OTHER, "7"]],
    [["№", "Замечание", "Содержание замечания"], ["7", OTHER, "Запрос"]],
    [["№", "Замечание", "Ответ"], ["7", "", OTHER]],
    [["№", "Замечание"], ["", "Требование."]],
    [["№", "Замечание"], ["7", "Верно?"], ["Замечание", "№"], ["Срок?", "8"]],
    [["№", "Замечание"]],
    [["1", OTHER, "Две графы."], ["2", OTHER, "Вторая строка."]],
])
def test_no_guess_and_no_model(tmp_path, ext, bad, monkeypatch):
    def no(*a, **k):
        pytest.fail("Нельзя передавать ошибочную таблицу в модель")
    monkeypatch.setattr(R, "_ai_extract", no)
    path = make_file(tmp_path / ("Список"+ext), bad)
    with pytest.raises(ValueError):
        R.load_remarks(path, {})


@pytest.mark.parametrize("ext", [".docx", ".xlsx"])
def test_two_possible_sources(tmp_path, ext):
    a = [["№", "Замечания"], ["9", "Дайте пояснения"]]
    path = make_file(tmp_path / ("Список"+ext), a, a)
    with pytest.raises(ValueError, match="несколько списков"):
        R.load_remarks(path, {})


def test_no_header_number_mentioned_in_first_row():
    rows = [["1", "Проверить № паспорта."], ["2", "Уточнить текст замечания."]]
    assert pairs(rows) == list(map(tuple, rows))


@pytest.mark.parametrize("heading", ["Том", "Номер тома", "Том ООС", "Том ПД",
                                     "Адрес замечания", "Раздел ПД", "Пункт", "Лист"])
def test_external_address_cannot_change_silently(heading):
    head = ["№", "Замечание", heading, "Ответ"]
    a = pairs([head, ["12", "Сверить", "6.2", OTHER]])
    b = pairs([head, ["12", "Сверить", "6.3", OTHER]])
    assert a != b and "6.2" in a[0][1] and "6.3" in b[0][1]


@pytest.mark.parametrize("source,expected", [
    ("1 1 1.2", "1 1.3 1.2"), ("1.2 1 1", "1.2 1 1.3"),
    ("1 1 1.3 1 1.2", "1 1.4 1.3 1.5 1.2"), ("2 2 2", "2 2.2 2.3"),
    ("1 1 1.2 1.2", "1 1.3 1.2 1.2.2")])
def test_duplicate_suffixes_are_free(source, expected):
    rows = [[n, f"Вопрос {i}"] for i, n in enumerate(source.split())]
    assert pairs([["№", "Замечание"], *rows]) == list(zip(expected.split(), [r[1] for r in rows]))


def test_read_old_doc_again(tmp_path, monkeypatch):
    path = tmp_path / "Пример.doc"
    path.write_bytes(b"doc")
    stale = make_file(tmp_path / "Пример.converted.docx", [["№", "Замечание"], ["1", "Прежний текст"]])
    original = stale.read_bytes()
    monkeypatch.setattr(R, "_convert_doc_with_word",
                        lambda old, new: make_file(new, [["№", "Замечание"], ["2", "Новый текст"]]))
    assert R.load_remarks(path, {}) == [R.Remark("2", "Новый текст")]
    assert stale.read_bytes() == original and current_file(tmp_path) == path


def test_changed_upload_and_wrong_object(tmp_path):
    a = save_version(tmp_path, "Замечание.xlsx", b"first")
    os.utime(a, (100, 100))
    b = save_version(tmp_path, a.name, b"second")
    (tmp_path / "~$Служебное.docx").write_bytes(b"open")
    assert a.read_bytes() == b"first" and b.read_bytes() == b"second"
    os.utime(b, (100, 100))
    assert versions(tmp_path) == [b, a] and current_file(tmp_path, b) == b
    for wrong in (a, tmp_path.parent / b.name):
        with pytest.raises(ValueError):
            current_file(tmp_path, wrong)


@pytest.mark.parametrize("name,data", [("~$1.docx", b"text"), ("Пустой.xlsx", b""), ("CON", b"text")])
def test_invalid_upload(tmp_path, name, data):
    with pytest.raises(ValueError):
        save_version(tmp_path, name, data)
    assert not list(tmp_path.iterdir())



def test_possible_continuation(tmp_path):
    p = make_file(tmp_path / "Данные.xlsx", [["№", "Замечание"], ["10", "Первый текст"]],
                  [["11", "Второй текст"]])
    with pytest.raises(ValueError, match="продолжение"):
        R.load_remarks(p, {})


@pytest.mark.parametrize("column", ["A", "B", "C", "D"])
def test_cell_formula_in_input_and_padded_id(tmp_path, column):
    f = tmp_path / "Таблица.xlsx"
    w = openpyxl.Workbook()
    ws = w.active
    ws.append(["№", "Замечание", "Ссылка на материалы", "Ответ"])
    ws.append([12, "Сверить", "Том 5", ""])
    ws["A2"].number_format = "0000"
    ws[column+"2"] = '="Том 6"'
    w.save(f)
    w.close()
    if column == "D":
        assert R.load_remarks(f, {}) == [R.Remark("0012", "Сверить Том 5")]
    else:
        with pytest.raises(ValueError, match="формула"):
            R.load_remarks(f, {})
