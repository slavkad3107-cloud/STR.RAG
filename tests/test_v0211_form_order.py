"""Положение номера в ведомости не должно менять ответ, источник или строку печати."""

from hashlib import sha256
from itertools import permutations

import pytest

from pmoos.ingest import remark_form, remark_tables
from pmoos.output import answer_form


_HEADERS = {
    "n": "№ замечания",
    "r": "Замечание",
    "l": "№ листа",
    "t": "Том №",
    "p": "Пункт",
    "s": "Стр. PDF",
    "a": "Ответ",
    "i": "Источник",
}


def _sample(order):
    # Лист в каждой записи совпадает с номером соседнего замечания.
    rows = [[_HEADERS[k] for k in order]]
    for number, sheet, page, volume in (("17", "29", "33", "6.1"), ("29", "17", "21", "6.2")):
        values = dict(n=number, r="Обосновать сроки.", l=sheet, t=volume, p="3.5", s=page, a="", i="")
        rows.append([values[k] for k in order])
    return rows


@pytest.mark.parametrize("order", ["".join(p) for p in permutations("nrlt")])
def test_each_initial_column_keeps_its_position(order):
    rows = _sample(order)
    grid = remark_tables.Table("Проверка", rows)
    extras = {"l": "Лист", "t": "Том"}
    cards = []
    for row in rows[1:]:
        suffix = " ".join(f"{extras[k]} {v}" for k, v in zip(order, row) if k in extras)
        cards.append(dict(number=row[order.index("n")], remark=f"Обосновать сроки. {suffix}"))
    headers, values = remark_form.match(grid, cards)
    assert list(headers[:-2]) == rows[0]
    assert [list(row) for row in values] == rows[1:]
    with pytest.raises(ValueError, match="порядок"):
        remark_form.match(grid, list(reversed(cards)))


@pytest.mark.parametrize(
    "mode",
    [
        "reply",
        "source",
        "formula",
        "repeat",
        "no_number",
        "newlines",
        "stale",
        "split",
        "same_address",
        "second_number",
        "unknown",
        "extra",
        "before_header",
    ],
)
def test_conflicting_columns_or_data_stop_export(mode):
    rows = _sample("lrntai")
    grid = remark_tables.Table("Проверка", rows)
    cards = [
        dict(number="17", remark="Обосновать сроки. Лист 29 Том 6.1"),
        dict(number="29", remark="Обосновать сроки. Лист 17 Том 6.2"),
    ]
    if mode == "reply":
        rows[2][4] = "Уже согласовано"
    elif mode == "source":
        rows[2][5] = "Источник эксперта"
    elif mode == "formula":
        grid.formulas.add((2, 4))
    elif mode == "repeat":
        rows[2][2] = "17"
        cards[1]["number"] = "17"
    elif mode == "no_number":
        rows[2][2] = ""
    elif mode == "newlines":
        rows[2][2] = cards[1]["number"] = "2\n9"
    elif mode == "stale":
        rows[2][0] = "31"
    elif mode == "split":
        for row in rows:
            row[3], row[4] = row[4], row[3]
    elif mode == "same_address":
        rows[0][3] = "Лист"
        for card in cards:
            card["remark"] = card["remark"].replace("Том", "Лист")
    elif mode == "second_number":
        rows[0][3] = "Номер замечания"
    elif mode == "unknown":
        rows[0][3] = "Вид документа"
    elif mode == "extra":
        rows[2].extend(["", "", "Заполненное поле"])
    elif mode == "before_header":
        rows.insert(0, ["", "", "17.3"])
    with pytest.raises(ValueError):
        remark_form.match(grid, cards)


def _input_file(path, rows):
    if path.suffix == ".xlsx":
        import openpyxl

        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(row)
        book.save(path)
        book.close()
    else:
        import docx

        doc = docx.Document()
        tab = doc.add_table(rows=0, cols=len(rows[0]))
        for row in rows:
            for cell, value in zip(tab.add_row().cells, row, strict=True):
                cell.text = value
        doc.save(path)


def _project(monkeypatch, tmp_path, fmt, rows):
    from app.gui import server
    from pmoos.paths import project_paths
    from pmoos.pipeline import block1_answers as block

    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "profile"))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)
    project = "Сверка столбцов"
    path = tmp_path / ("Замечания." + fmt)
    _input_file(path, rows)
    content = path.read_bytes()
    server.api_project_new({}, {"name": project})
    q = dict(project=project, name=path.name)
    view = server.api_remarks_review(q, content)
    server.api_remarks_review(dict(q, step="drafts", stamp=view["draft_stamp"]), content)
    data = block.load_answers(project)
    for answer in data["answers"]:
        number = answer["number"]
        answer["answer"] = f"Разъяснение для замечания {number}."
        answer["sources"] = [
            dict(
                file=f"Документ-{number}.pdf",
                section="POS",
                text="Тестовый фрагмент",
                loc="стр. 141" if number == "17" else "стр. 162",
            )
        ]
    block._save(project, data)
    return project, project_paths(project), sha256(content).digest()


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize("order", ["nrltai", "rn", "lrntai", "tlnprsai", "ntlr"])
def test_reopen_both_outputs_and_follow_print_links(tmp_path, monkeypatch, fmt, order):
    import docx
    import openpyxl
    from openpyxl.utils import get_column_letter

    rows = _sample(order)
    project, paths, original = _project(monkeypatch, tmp_path, fmt, rows)
    result = answer_form.build(project)
    assert result["total"] == 2 and result["sources"] == 2 and not result["confirmed"]
    path = next(paths["remarks_dir"].glob("*." + fmt))
    assert sha256(path.read_bytes()).digest() == original
    word = docx.Document(answer_form.open_file(project, result["revision"], "docx"))
    wb = openpyxl.load_workbook(answer_form.open_file(project, result["revision"], "xlsx"))
    try:
        (table,) = word.tables
        sheet, printed = wb.worksheets
        n = order.index("n")
        r = order.index("r")
        width = len(order.rstrip("ai"))
        assert len(table.rows) == sheet.max_row == len(rows)
        assert len(table.columns) == sheet.max_column == width + 2
        assert table.columns[n].width < table.columns[r].width
        assert (
            sheet.column_dimensions[get_column_letter(n + 1)].width
            < sheet.column_dimensions[get_column_letter(r + 1)].width
        )
        for pos, original_row in enumerate(rows):
            fields = tuple(cell.text for cell in table.rows[pos].cells)
            assert fields == tuple(cell.value or "" for cell in sheet[pos + 1])
            assert fields[:width] == tuple(original_row[:width])
            if not pos:
                continue
            number = original_row[n]
            other = "29" if number == "17" else "17"
            page = "141" if number == "17" else "162"
            assert f"замечания {number}." in fields[-2] and f"замечания {other}." not in fields[-2]
            assert f"Документ-{number}.pdf" in fields[-1] and f"Документ-{other}.pdf" not in fields[-1]
            assert f"стр. {page}" in fields[-1]
            cell = sheet.cell(pos + 1, n + 1)
            assert cell.font.bold and cell.hyperlink
            first = printed[cell.hyperlink.location.split("!")[-1]]
            assert first.value.startswith(number + "\n")
        seen = set()
        for ref, label, value in printed.iter_rows(min_row=3):
            number, address = ref.value.split("\n")
            assert sheet.cell(sheet[address].row, n + 1).value == number
            assert sheet.cell(1, sheet[address].column).value == label.value
            assert ref.hyperlink.location.endswith("!" + address)
            assert sheet[address].value == value.value
            seen.add(address)
        assert seen == {
            c.coordinate for row in sheet.iter_rows(min_row=2) for c in row if c.column != n + 1 and c.value
        }
    finally:
        wb.close()


def test_refuse_wrong_delivery_order_even_after_source_check(tmp_path, monkeypatch):
    project, paths, _ = _project(monkeypatch, tmp_path, "xlsx", _sample("lrntai"))
    original = answer_form.answers._delivery_rows

    def reversed_rows(*args, **kwargs):
        rows, warning = original(*args, **kwargs)
        return list(reversed(rows)), warning

    monkeypatch.setattr(answer_form.answers, "_delivery_rows", reversed_rows)
    with pytest.raises(ValueError, match="номер строки"):
        answer_form.build(project)
    assert not list(paths["out"].rglob("*.xlsx"))
    assert not list(paths["out"].rglob("*.docx"))


def test_pdf_still_requires_first_column_to_be_number(tmp_path, monkeypatch):
    from pmoos.pipeline import block1_answers as block

    rows = _sample("lrntai")
    project, paths, _ = _project(monkeypatch, tmp_path, "xlsx", rows)
    data = block.load_answers(project)
    path = tmp_path / "Данные.pdf"
    path.write_bytes(b"%PDF")
    data["remarks_file"] = {"name": path.name, "sha256": sha256(path.read_bytes()).hexdigest()}
    monkeypatch.setattr(remark_form, "versions", lambda folder: [path])
    monkeypatch.setattr(remark_form, "_pdf_table", lambda p: remark_tables.Table("Проверка", rows))
    with pytest.raises(ValueError, match="PDF"):
        remark_form.read_form(paths, data)


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
def test_moved_number_after_merged_title(tmp_path, fmt):
    from pmoos.ingest.remarks import table_remarks

    path = tmp_path / ("Служебное название." + fmt)
    source = _sample("lrntai")
    _input_file(path, [["Ведомость", "", "", "", "", ""], *source])
    if fmt == "docx":
        from docx import Document

        doc = Document(path)
        doc.tables[0].cell(0, 0).merge(doc.tables[0].cell(0, 5))
        doc.save(path)
    else:
        from openpyxl import load_workbook

        book = load_workbook(path)
        book.active.merge_cells("A1:F1")
        book.save(path)
        book.close()
    parsed = [dict(number=r.number, remark=r.text) for r in table_remarks(path)]
    _, rows = remark_form.match(remark_form._read(path), parsed)
    assert rows == tuple(tuple(row[:-2]) for row in source[1:])


def test_print_continuations_keep_long_number_when_number_is_last():
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "Ответы на замечания"
    sheet.append(["Замечание", "Номер замечания", "Ответ", "Источник"])
    number = "17.2.3.5.8.13.21.34-а"
    text = "Первое предложение. " * 480
    sheet.append([text, number, "Проверка.", "Файл."])
    answer_form.print_layout.prepare_book(book, answer_form=True, number_column=1)
    first, printed = book.worksheets
    assert first["B2"].hyperlink and not first["A2"].hyperlink
    continuation = []
    for ref, label, content in printed.iter_rows(min_row=3):
        identity, address = ref.value.split("\n")
        assert identity == number
        if address == "A2":
            continuation.append(content.value)
            assert label.value.startswith("Замечание")
    assert len(continuation) > 1 and "".join(continuation) == text
    book.close()


@pytest.mark.parametrize("title", ["17.3", "7а", "№ 21-б", "A-19", "31.1.7"])
def test_number_before_heading_is_not_a_title(title):
    grid = remark_tables.Table("Проверка", [[title], ["№", "Замечание"], ["7", "Обосновать."]])
    with pytest.raises(ValueError, match="Перед заголовком"):
        remark_form.match(grid, [dict(number="7", remark="Обосновать.")])


@pytest.mark.parametrize(
    "counter,number", [("Порядок", "№ замечания"), ("№ п/п", "№ пункта"), ("№ п/п", "№ замечания")]
)
@pytest.mark.parametrize("fmt", ["docx", "xlsx"])
def test_service_number_stays_in_source_and_never_selects_the_answer(
    tmp_path, monkeypatch, fmt, counter, number
):
    from docx import Document
    from openpyxl import load_workbook
    from pmoos.pipeline.block1_answers import load_answers

    rows = [
        [counter, "Замечание", number, "Ответ", "Источник (том, файл, страница)"],
        ["29", "Сверить состав.", "17", "", ""],
        ["17", "Сверить состав.", "29", "", ""],
    ]
    project, paths, _ = _project(monkeypatch, tmp_path, fmt, rows)
    data = load_answers(project)
    assert [(a["number"], a["remark"]) for a in data["answers"]] == [
        ("17", "Сверить состав."),
        ("29", "Сверить состав."),
    ]
    ticket = answer_form.build(project)["revision"]
    doc = Document(answer_form.open_file(project, ticket, "docx"))
    wb = load_workbook(answer_form.open_file(project, ticket, "xlsx"))
    try:
        (table,) = doc.tables
        for i, row in enumerate(rows):
            fields = [c.text for c in table.rows[i].cells]
            assert fields == [c.value or "" for c in wb.active[i + 1]]
            if not i:
                assert fields == rows[0]
                continue
            assert fields[:3] == row[:3] and fields[0] != fields[2]
            assert f"замечания {row[2]}." in fields[3] and f"Документ-{row[2]}.pdf" in fields[4]
            assert wb.active.cell(i + 1, 3).hyperlink and not wb.active.cell(i + 1, 1).hyperlink
    finally:
        wb.close()


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize("count", [7, 8, 9, 10, 11])
def test_wide_forms_keep_fields_and_print_links(tmp_path, monkeypatch, fmt, count):
    from docx import Document
    from openpyxl import load_workbook
    from pmoos.pipeline.block1_answers import load_answers

    heads = [
        "Замечание",
        "Раздел ПД",
        "Том",
        "Пункт",
        "№ листа",
        "Стр. PDF",
        "№ таблицы",
        "Порядок",
        "Основание",
        "Ссылка на материалы",
    ]
    fields = [
        "Сравнить значения.",
        "5",
        "3.2",
        "7.2",
        "29",
        "33",
        "7.3–7.5",
        "29",
        "Проверить.",
        "Приложение 1.",
    ]
    rows = [heads[: count - 1] + ["№ замечания", "Ответ", "Источник"], fields[: count - 1] + ["17", "", ""]]
    project, paths, _ = _project(monkeypatch, tmp_path, fmt, rows)
    data = load_answers(project)["answers"][0]
    assert data["number"] == "17" and "Лист 29 Страница PDF 33" in data["remark"]
    if count >= 8:
        assert "Таблица 7.3–7.5" in data["remark"]
    ticket = answer_form.build(project)["revision"]
    doc = Document(answer_form.open_file(project, ticket, "docx"))
    wb = load_workbook(answer_form.open_file(project, ticket, "xlsx"))
    try:
        assert round(doc.sections[0].page_width.mm) == 420
        sheet, printed = wb.worksheets
        assert sum(d.width for d in sheet.column_dimensions.values()) <= 201
        assert sheet.freeze_panes == "A2"
        for i, row in enumerate(rows):
            word = [c.text for c in doc.tables[0].rows[i].cells]
            assert word == [c.value or "" for c in sheet[i + 1]]
            assert word[:count] == row[:count]
        assert sheet.cell(2, count).hyperlink
        assert "Документ-17.pdf" in sheet.cell(2, count + 2).value
        seen = {}
        for link, field, text in printed.iter_rows(min_row=3):
            n, addr = link.value.split("\n")
            assert n == "17" and link.hyperlink.location.endswith("!" + addr)
            assert sheet.cell(1, sheet[addr].column).value == field.value
            seen[addr] = seen.get(addr, "") + text.value
        assert seen == {c.coordinate: c.value for c in sheet[2] if c.column != count}
    finally:
        wb.close()


@pytest.mark.parametrize("label", ["Таблица", "Табл.", "№ таблицы", "Номер таблицы", "Таблица №", "№ табл."])
@pytest.mark.parametrize("value", ["3.1–3.3", "Табл. 3.2", "Таблица 3.3"])
def test_table_is_a_distinct_address_and_never_a_remark_number(label, value):
    raw = remark_tables.Table("Исходник", [["№", label, "Замечание"], ["17", value, "Пояснить."]])
    suffix = "Таблица " + value if value.startswith("3.") else value
    assert remark_tables.parse_tables([raw]) == [("17", "Пояснить. " + suffix)]


def test_identical_table_aliases_block_even_in_different_columns():
    grid = remark_tables.Table(
        "Проверка", [["№", "Таблица", "Замечание", "№ табл."], ["7", "4", "Сверить.", "3"]]
    )
    with pytest.raises(ValueError, match="Две графы"):
        remark_tables.parse_tables([grid])


def test_legacy_card_without_table_is_not_silently_matched():
    grid = remark_tables.Table("Проверка", [["№", "Таблица", "Замечание"], ["7", "4", "Сверить."]])
    with pytest.raises(ValueError, match="не совпадает"):
        remark_form.match(grid, [dict(number="7", remark="Сверить.")])


def test_two_counters_are_not_interchangeable():
    grid = remark_tables.Table(
        "Проверка", [["Порядок", "№ п/п", "№ замечания", "Замечание"], ["9", "5", "7", "Сверить."]]
    )
    with pytest.raises(ValueError, match="несколько граф порядка"):
        remark_form.match(grid, [dict(number="7", remark="Сверить.")])


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
def test_wide_blank_final_optional_field_preserves_width(tmp_path, fmt):
    rows = [
        ["№", "Замечание", "Том", "Пункт", "Лист", "Стр. PDF", "№ таблицы", "Раздел", "Основание"],
        ["7", "Сверить.", "4.1", "3", "21", "25", "3.2", "5", ""],
    ]
    path = tmp_path / ("Ведомость." + fmt)
    _input_file(path, rows)
    grid = remark_form._read(path)
    headers, values = remark_form.match(
        grid,
        [dict(number="7", remark="Сверить. Том 4.1 Пункт 3 Лист 21 Страница PDF 25 Таблица 3.2 Раздел 5")],
    )
    assert len(headers) == 11 and values == (tuple(rows[1]),)


def test_service_number_merge_is_not_a_valid_sequence():
    grid = remark_tables.Table(
        "Проверка",
        [["Порядок", "№ замечания", "Замечание"], ["1", "7", "Сверить."], ["", "8", "Обосновать."]],
        merged=[(1, 2, 0, 0)],
    )
    with pytest.raises(ValueError, match="объединённые"):
        remark_form.match(grid, [dict(number="7", remark="Сверить."), dict(number="8", remark="Обосновать.")])


@pytest.mark.parametrize("number_at", [0, 5, 10])
def test_wide_word_table_reserves_space_for_complete_headings(number_at):
    inputs = [
        "Порядок",
        "Ссылка на материалы",
        "Основание",
        "Раздел ПД",
        "Том",
        "Пункт",
        "Лист",
        "Стр. PDF",
        "№ таблицы",
        "Замечание",
    ]
    inputs.insert(number_at, "№ замечания")
    headers = (*inputs, "Ответ", "Источник")
    form = remark_form.Form("Ведомость.xlsx", "", headers, (), False, number_at, inputs.index("Замечание"))
    widths = answer_form._word_widths(form)
    assert sum(widths) == 396 and min(widths) >= 15
    columns = dict(zip(headers, widths, strict=True))
    assert columns["№ замечания"] >= 22
    assert columns["Ссылка на материалы"] >= 24
    assert columns["Основание"] > columns["Том"]
    assert columns["Лист"] < columns["№ таблицы"] < columns["Замечание"]
    assert columns["Ответ"] > columns["Замечание"] and columns["Источник"] > columns["Замечание"]


def test_a4_widths_are_unchanged_for_standard_form():
    headers = ("№", "Замечание", "Ссылка на материалы", "Основание", "Ответ", "Источник")
    assert answer_form._word_widths(remark_form.Form("Форма.xlsx", "", headers, (), False)) == [
        13,
        44,
        32,
        31,
        89,
        64,
    ]
