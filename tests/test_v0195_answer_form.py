"""Независимая проверка формы и передачи именно сохранённой редакции."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest
from docx import Document
from openpyxl import Workbook, load_workbook

from app.gui import server
from pmoos.ingest import remark_form as source
from pmoos.ingest.remark_tables import Table
from pmoos.ingest.remarks import table_remarks
from pmoos.output import answer_form as form, answers_table as answers
from pmoos.output.print_layout import _parts
from pmoos.paths import project_paths

PROJECT = "Площадка"
HEAD = [
    "№",
    "Вывод о несоответствии",
    "Ссылка на материалы",
    "Основание",
    "Ответ",
    "Источник, раздел, файл, страница",
]
ROWS = [
    ["004", "Уточнить состав работ.", "Том 2.4, лист 10.", "Нет данных.", "", ""],
    ["12-а", "Уточнить состав работ.", "Том 2.5, лист 11.", "Уточнить проект.", "", ""],
]


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def items(rows=ROWS):
    return [
        dict(
            number=r[0],
            remark=" ".join(r[1:4]),
            status="draft",
            answer=f"Требуется проверить перечень на листе {n}.",
            sources=[],
        )
        for n, r in enumerate(rows, 1)
    ]


def save(paths, data):
    paths["answers"].write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def create(fmt="xlsx", *, marked=True, rows=ROWS, header=HEAD, change=None):
    paths = project_paths(PROJECT)
    paths["remarks_dir"].mkdir(parents=True, exist_ok=True)
    file = paths["remarks_dir"] / ("Список." + fmt)
    values = [header, *rows]
    if fmt == "xlsx":
        b = Workbook()
        for row in values:
            b.active.append(row)
        if change:
            change(b.active)
        b.save(file)
    else:
        d = Document()
        tab = d.add_table(rows=0, cols=len(header))
        for row in values:
            for c, t in zip(tab.add_row().cells, row):
                c.text = t
        if change:
            change(tab)
        d.save(file)
    data = dict(project=PROJECT, answers=items(rows), count=len(rows), partial=False)
    if marked:
        data["remarks_file"] = dict(name=file.name, sha256=sha(file))
    save(paths, data)
    return paths, file, data


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize("marked", [True, False])
@pytest.mark.parametrize("size", [2, 3, 4, 5, 6])
def test_all_original_fields_in_order(fmt, marked, size):
    rows = [r[:size] for r in ROWS]
    paths, f, data = create(fmt, marked=marked, rows=rows, header=HEAD[:size])
    form_in = source.read_form(paths, data)
    assert form_in.headers == tuple(HEAD[: min(size, 4)] + HEAD[4:])
    assert form_in.legacy != marked
    assert form_in.digest == sha(f)
    assert form_in.rows == tuple(tuple(r[:4]) for r in rows)


@pytest.mark.parametrize("fmt", ["xlsx", "docx"])
@pytest.mark.parametrize(
    "which",
    [
        "number",
        "letter",
        "zero",
        "word",
        "place",
        "basis",
        "order",
        "extra",
        "missing",
        "partial",
        "count",
        "project",
        "revision",
        "no_hash",
        "name",
        "newer",
    ],
)
def test_failed_match_leaves_files_intact(fmt, which):
    paths, f, data = create(fmt)
    rows = data["answers"]
    a = rows[0]
    if which == "number":
        a["number"] = "003"
    if which == "letter":
        rows[1]["number"] = "12-a"
    if which == "zero":
        a["number"] = "4"
    if which == "word":
        a["remark"] = a["remark"].replace("работ", "работы")
    if which == "place":
        a["remark"] = a["remark"].replace("2.4", "2.5")
    if which == "basis":
        a["remark"] = a["remark"].replace("Нет данных.", "")
    if which == "order":
        rows.reverse()
    if which == "extra":
        rows.append(dict(a, number="7"))
    if which == "missing":
        rows.pop()
    data["count"] = len(rows)
    if which == "count":
        data["count"] = 99
    if which == "partial":
        data["partial"] = True
    if which == "project":
        data["project"] = "Другой"
    if which == "revision":
        data["remarks_file"]["sha256"] = "0" * 64
    if which == "no_hash":
        data["remarks_file"] = None
    if which == "name":
        data["remarks_file"]["name"] = "старый." + fmt
    if which == "newer":
        other = f.with_name("Вторая." + fmt)
        other.write_bytes(f.read_bytes())
        os.utime(f, (1000, 1000))
    save(paths, data)
    before = (sha(f), sha(paths["answers"]))
    with pytest.raises(ValueError):
        form.build(PROJECT)
    assert (sha(f), sha(paths["answers"])) == before
    assert not list(paths["out"].glob("Форма_*"))


@pytest.mark.parametrize("pos", [0, 1, 4, 5])
@pytest.mark.parametrize("fmt", ["docx", "xlsx"])
def test_missing_input_or_filled_response(fmt, pos):
    rows = [r.copy() for r in ROWS]
    rows[0][pos] = "" if pos < 2 else "Сохранённый текст"
    paths, file, data = create(fmt, rows=rows)
    with pytest.raises(ValueError):
        source.read_form(paths, data)
    assert sha(file) == data["remarks_file"]["sha256"]


@pytest.mark.parametrize("column", range(6))
def test_formula_is_not_plain_text(column):
    paths, _, data = create(change=lambda ws: setattr(ws.cell(2, column + 1), "value", "=7+1"))
    with pytest.raises(ValueError, match="формул|граф"):
        source.read_form(paths, data)


@pytest.mark.parametrize("where", ["row", "column", "invisible", "nested", "second"])
def test_hidden_or_ambiguous_sheet(where):
    def edit(x):
        if where == "row":
            x.row_dimensions[2].hidden = True
        if where == "column":
            x.column_dimensions["C"].hidden = True
        if where == "invisible":
            x.cell(1, 1).paragraphs[0].runs[0].font.hidden = True
        if where == "nested":
            x.cell(1, 4).add_table(1, 1).cell(0, 0).text = "Старое решение"
        if where == "second":
            x.parent.create_sheet().append(HEAD)

    paths, _, data = create("docx" if where in {"invisible", "nested"} else "xlsx", change=edit)
    with pytest.raises(ValueError):
        source.read_form(paths, data)


@pytest.mark.parametrize("raw", ["004", "12-А", "12-а"])
def test_physical_duplicates_before_any_renumbering(raw):
    case = ROWS + [list([raw, *ROWS[0][1:]])]
    with pytest.raises(ValueError, match="повторяется"):
        source.match(Table("Лист", [HEAD, *case]), items(case))


def test_old_list_with_two_candidates():
    paths, f, data = create(marked=False)
    f.with_name("Ещё одна.xlsx").write_bytes(f.read_bytes())
    with pytest.raises(ValueError, match="несколько"):
        source.read_form(paths, data)


def test_same_number_header_separate_from_first_line():
    merged = [key + ("\n" + value if value else "") for key, value in zip(HEAD, ROWS[0])]
    merged[-1] = "Источник, раздел, файл,\nстраница"
    table = Table("Ведомость", [*source._pdf_header(merged), ROWS[1]])
    assert source.match(table, items())[1][0] == tuple(ROWS[0][:4])


@pytest.mark.parametrize("changed", ["answer", "remark", "returned", "xlsx", "docx", "new_sheet"])
def test_previously_built_pair_cannot_open_after_change(changed):
    paths, file, data = create()
    release = form.build(PROJECT)
    token = release["revision"]
    xlsx = form.open_file(PROJECT, token, "xlsx")
    docx = form.open_file(PROJECT, token, "docx")
    if changed == "new_sheet":
        file.with_name("Новая.xlsx").write_bytes(file.read_bytes())
    elif changed == "returned":
        (paths["root"] / "manual_review.json").write_text("[]")
    else:
        p = dict(remark=file, answer=paths["answers"], xlsx=xlsx, docx=docx)[changed]
        st = p.stat()
        if changed == "answer":
            data["answers"][0]["answer"] = data["answers"][0]["answer"].replace("1", "5")
            save(paths, data)
        else:
            p.write_bytes(p.read_bytes()[:-1] + bytes([p.read_bytes()[-1] ^ 1]))
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        assert p.stat().st_size == st.st_size
    for fmt in ("docx", "xlsx"):
        with pytest.raises(ValueError):
            form.open_file(PROJECT, token, fmt)


@pytest.mark.parametrize("change", ["answers", "missing", "error", "new_sheet", "basis"])
def test_no_half_results_or_replaced_files(monkeypatch, change):
    paths, f, data = create()
    first = form.build(PROJECT)
    directory = paths["out"] / first["folder"]
    hashes = {p.name: sha(p) for p in directory.iterdir()}
    real = form._excel

    def race(*args):
        real(*args)
        if change == "error":
            raise PermissionError("Таблица открыта")
        if change == "missing":
            f.rename(f.with_suffix(".old"))
        if change == "answers":
            data["answers"][0]["answer"] = "Другая запись"
            save(paths, data)
        if change == "new_sheet":
            f.with_name("Другой.xlsx").write_bytes(f.read_bytes())
        if change == "basis":
            paths["inventory"].write_text("{}")

    monkeypatch.setattr(form, "_excel", race)
    with pytest.raises((ValueError, PermissionError)):
        form.build(PROJECT)
    assert list(paths["out"].glob("Форма_*")) == [directory]
    assert not list(paths["out"].glob("~form*"))
    assert {p.name: sha(p) for p in directory.iterdir()} == hashes


@pytest.mark.parametrize("length", [32768, 40000])
def test_no_truncation(length):
    paths, _, data = create()
    data["answers"][0]["answer"] = "Данные " + ("а" * length)
    save(paths, data)
    with pytest.raises(ValueError, match="ячейки"):
        form.build(PROJECT)
    assert not list(paths["out"].glob("Форма_*"))


def test_response_has_all_sources_and_no_search_substitution():
    paths, f, data = create()
    a, b = data["answers"]
    a.update(
        status="edited",
        user_answer="Ручная редакция.",
        sources=[
            dict(n=n, file="Материалы.docx", section="OOS", loc=f"стр. {n % 2 + 1}", snippet="Фрагмент.")
            for n in (12, 3, 4, 7, 9, 10)
        ],
    )
    b["retrieved_sources"] = [dict(file="Нельзя.docx")]
    save(paths, data)
    before = (sha(paths["answers"]), sha(f))
    result = form.build(PROJECT, expected=form.revision(data))
    assert (
        result["total"] == 2 and result["sources"] == 6 and result["missing"] == 1 and not result["confirmed"]
    )
    doc = form.open_file(PROJECT, result["revision"], "docx")
    book = form.open_file(PROJECT, result["revision"], "xlsx")
    for path in (doc, book):
        assert [(r.number, r.text) for r in table_remarks(path)] == [
            (a["number"], a["remark"]) for a in data["answers"]
        ]
    sheet = load_workbook(book)
    assert "Для печати" in sheet.sheetnames
    values = [[c or "" for c in row] for row in sheet.active.values]
    assert values == [[c.text for c in row.cells] for row in Document(doc).tables[0].rows]
    assert values[0] == HEAD and values[1][:4] == ROWS[0][:4]
    assert "Ручная редакция." in values[1][4] and "Требуется проверить" not in values[1][4]
    assert values[1][5].count("Материалы.docx") == 6 and "[10]" in values[1][5]
    assert values[2][5] == "Источники ответа не указаны." and "Черновик" in values[2][4]
    assert before == (sha(paths["answers"]), sha(f))
    sheet.close()


@pytest.mark.parametrize("text", ["=5+1", "+12", "@A3", "-3", "#REF!"])
def test_original_column_as_text(text):
    rows = [r.copy() for r in ROWS]
    rows[0][3] = text
    create("docx", rows=rows)
    result = form.build(PROJECT)
    xlsx = form.open_file(PROJECT, result["revision"], "xlsx")
    book = load_workbook(xlsx)
    cell = book.active["D2"]
    assert cell.value == text and cell.data_type == "s"
    assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    book.close()


def test_server_routes_check_pair(monkeypatch):
    _, _, data = create()
    body = dict(project=PROJECT, kind="answer_form", expected=form.revision(data))
    with pytest.raises(ValueError):
        server.api_export({}, dict(body, expected="a"))
    opened = []
    monkeypatch.setattr(os, "startfile", lambda p: opened.append(Path(p)), raising=False)
    first, second = server.api_export({}, body), server.api_export({}, body)
    assert first["revision"] != second["revision"]
    command = dict(project=PROJECT, kind="answer_form_open", revision=first["revision"], format="xlsx")
    for val in (
        dict(path="C:/other"),
        dict(revision="../outside.test"),
        dict(format=".docx"),
        dict(format="xlsx.cmd"),
    ):
        with pytest.raises(ValueError):
            server.api_export({}, dict(command, **val))
    assert not opened
    for fmt in ("xlsx", "docx"):
        assert server.api_export({}, dict(command, format=fmt))["ok"]
        assert opened[-1].suffix == "." + fmt and opened[-1].parent.name == first["folder"]


def test_prefix_space_survives_review_marks():
    text = "ПРАВКА НЕ ЗАВЕРШЕНА — требуется: проверить источник.\nЧерновик ответа: В разделе есть таблица."
    assert answers._mark_answer(text, {"answer": text}).endswith("\nЧерновик ответа: В разделе есть таблица.")


@pytest.mark.parametrize("pos", [437, 459, 469, 482])
def test_paragraph_is_not_split_mid_notice(pos):
    message = "Том 2. Исходный PDF не исправлен."
    text = ("текст " * 100)[:pos] + "\n" + message + "\n" + "продолжение " * 35
    parts = list(_parts(text))
    assert "".join(parts) == text and any(message in p for p in parts)


def pdf_grid(path, mode="plain"):
    import fitz

    cols = [26, 87, 269, 420, 523, 627, 745]
    with fitz.open() as doc:
        for i in range(2 if mode == "two_pages" else 1):
            page = doc.new_page(width=800, height=488)
            page.insert_font(fontname="Demo", fontbuffer=fitz.Font("helv").buffer)
            merged = mode in ("merged", "merged_filled")
            rows = (
                [HEAD[:5] + ["Источник"], *ROWS]
                if mode != "two_pages"
                else (([HEAD[:5] + ["Источник"], ROWS[0]]) if not i else [ROWS[1]])
            )
            for y in range(len(rows) + 1):
                if not (merged and y == 1):
                    page.draw_line((cols[0], 26 + y * 34), (cols[-1], 26 + y * 34))
            for x in cols:
                page.draw_line((x, 26), (x, 26 + len(rows) * 34))
            for n, row in enumerate(rows):
                for j, (x, cell) in enumerate(zip(cols, row)):
                    if n == 1 and j == 5 and mode == "merged_filled":
                        cell = "раздел"
                    if not cell:
                        continue
                    hide = 3 if mode == "hidden" and n == 1 and j == 1 else 0
                    page.insert_text(
                        (x + 4, 46 + 34 * n), cell, fontname="Demo", fontsize=9, render_mode=hide
                    )
            masking = fitz.Rect(90, 63, 260, 90)
            if mode in ("covered", "rotated_cover"):
                page.draw_rect(masking, fill=(1, 1, 1))
            if mode == "stamp":
                page.add_rect_annot(masking).update()
            if mode.startswith("rotated"):
                page.set_rotation({"rotated180": 180, "rotated270": 270}.get(mode, 90))
            if mode == "outside":
                page.insert_text((38, 200), "20. Ещё одно замечание.", fontname="Demo")
        doc.save(path)


@pytest.mark.parametrize(
    "mode",
    ["plain", "two_pages", "merged", "merged_filled", "hidden", "covered", "stamp", "rotated", "outside"],
)
def test_pdf_reads_real_cells_and_flags_unsupported_input(tmp_path, mode):
    path = tmp_path / "Замечания.pdf"
    pdf_grid(path, mode)
    if mode in {"plain", "merged", "two_pages", "rotated"}:
        before = sha(path)
        grid = source._read(path)
        assert sha(path) == before
        h, r = source.match(grid, items())
        assert len(h) == 6
        assert r == tuple(tuple(row[:4]) for row in ROWS)
    else:
        with pytest.raises(ValueError):
            source._read(path)


@pytest.mark.parametrize("kind", ["docx", "xlsx"])
def test_case_sensitive_original_number_and_distinct_locations(kind):
    rows = [r.copy() for r in ROWS]
    rows[0][0] = "a4"
    paths, file, data = create(kind, rows=rows)
    data["answers"][0]["number"] = "A4"
    with pytest.raises(ValueError, match="Номер"):
        source.read_form(paths, data)


def test_confirming_a_quote_does_not_confirm_the_conclusion():
    item = {
        "number": "14",
        "status": "accepted",
        "answer": "Внесены изменения.",
        "sources": [
            dict(n=9, section="OOS", file="Основа.pdf", loc="стр. 1"),
            dict(n=4, section="OOS", file="Основа.pdf", loc="стр. 1"),
        ],
    }
    checked = [
        dict(verified=True, file="Основа.pdf", loc="стр. 1"),
        dict(verified=False, reason="Проверить место", file="Основа.pdf", loc="стр. 1"),
    ]
    refs = form._references(item, checked)
    assert refs.count("Основа.pdf") == 2 and refs.count("Выдержка сверена по индексу") == 1
    assert refs.index("[9]") < refs.index("[4]") and "Проверить место" in refs
    assert "нет" not in refs.lower()


@pytest.mark.parametrize("mode", ["rotated180", "rotated270", "rotated_cover"])
def test_rotated_pdf_preserves_bytes_and_checks_masks(tmp_path, mode):
    path = tmp_path / "Записи.pdf"
    pdf_grid(path, mode)
    before = sha(path)
    if mode == "rotated_cover":
        with pytest.raises(ValueError):
            source._read(path)
    else:
        grid = source._read(path)
        assert source.match(grid, items())[1] == tuple(tuple(row[:4]) for row in ROWS)
    assert sha(path) == before


@pytest.mark.parametrize(
    "kind", ["direct", "character", "based", "paragraph", "table", "white", "visible", "unused"]
)
def test_applied_word_styles(kind):
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import RGBColor

    def change(tab):
        styles = tab.part.document.styles
        p = tab.cell(1, 1).paragraphs[0]
        run = p.runs[0]
        if kind == "white":
            run.font.color.rgb = RGBColor(255, 255, 255)
        elif kind == "direct":
            run.font.hidden = True
        elif kind == "paragraph":
            p.style = styles.add_style("Особый", WD_STYLE_TYPE.PARAGRAPH)
            p.style.font.hidden = True
        elif kind == "table":
            tab.style = styles.add_style("Особый", WD_STYLE_TYPE.TABLE)
            tab.style.font.hidden = True
        else:
            style = styles.add_style("Отрывок", WD_STYLE_TYPE.CHARACTER)
            style.font.hidden = kind != "visible"
            if kind == "based":
                child = styles.add_style("Потомок", WD_STYLE_TYPE.CHARACTER)
                child.base_style = style
                style = child
            if kind != "unused":
                run.style = style

    paths, f, data = create("docx", change=change)
    old = sha(f)
    if kind in {"visible", "unused"}:
        assert source.read_form(paths, data).rows[0][1] == ROWS[0][1]
    else:
        with pytest.raises(ValueError, match="скрытый|белый"):
            source.read_form(paths, data)
    assert old == sha(f)


@pytest.mark.parametrize(
    "case",
    [
        "mask",
        "empty",
        "spaces",
        "literal",
        "white",
        "indexed",
        "theme",
        "same",
        "contrast",
        "normal",
        "format",
        "escaped",
        "other",
    ],
)
def test_excel_applied_formats(case):
    from openpyxl.styles import Color, Font, PatternFill

    def change(ws):
        c = ws["B2"]
        formats = {
            "mask": ";;;",
            "empty": '0;-0;0;""',
            "spaces": "0;-0;0; ",
            "literal": '0;-0;0;"@"',
            "format": "0;-0;0;@",
            "escaped": r'0\;0";;;"',
        }
        if case in formats:
            c.number_format = formats[case]
        elif case == "other":
            from openpyxl.styles import NamedStyle

            ws.parent.add_named_style(NamedStyle(name="Запасной", number_format=";;;"))
        else:
            color = {
                "normal": "000000",
                "theme": Color(theme=0),
                "indexed": Color(indexed=9),
                "same": "AABBCC",
            }.get(case, "FFFFFF")
            c.font = Font(color=color)
            if case in {"contrast", "same"}:
                c.fill = PatternFill("solid", fgColor="AABBCC" if case == "same" else "FF000000")

    paths, f, data = create("xlsx", change=change)
    old = sha(f)
    if case in {"normal", "contrast", "format", "escaped", "other"}:
        assert source.read_form(paths, data).rows[0][1] == ROWS[0][1]
    else:
        with pytest.raises(ValueError, match="шрифт|формат"):
            source.read_form(paths, data)
    assert old == sha(f)
