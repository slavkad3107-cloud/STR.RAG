"""Проверки физической ячейки Word, подписи и возвращаемой правки на учебных томах."""

import json
from pathlib import Path
import runpy

import pytest
from docx import Document
from docx.shared import Pt

from pmoos.output import docx_writer as writer, placement_source, word_tables, word_targets
from pmoos.output.docx_compare import compare_docx

flow = runpy.run_path(str(Path(__file__).with_name("test_v065_returned_docx.py")))["flow"]

BASE = "Собранная вода направляется через систему отвода в резервуар для накопления."
CHANGE = BASE.replace("в резервуар", "в герметичный резервуар")
OTHER = "Проект предусматривает раздельный сбор поверхностных вод."
AT = "Том 4.1, п. 2.2"
REMARK = "Уточнить сбор воды."
LABEL = "таблица 8.7"
WHERE = f"{AT}, {LABEL}"


@pytest.fixture(autouse=True)
def reset(monkeypatch):
    monkeypatch.setattr(writer, "_PLAN_PROJECT", {"name": ""})


def document(hits=(7,), captions=None):
    doc = Document()
    doc.add_heading("2.2 Водоотведение", 1)
    doc.add_paragraph("Сведения о системе водоотведения на площадке производства работ.")
    for n in range(7, 11):
        label = (captions or {}).get(n, f"Таблица 8.{n} — Описание участка")
        if label:
            doc.add_paragraph(label)
        table = doc.add_table(rows=2, cols=2)
        for c, v in zip(table._cells, ("Участок", "Решение", f"Площадка {n}", BASE if n in hits else OTHER)):
            c.text = v
        doc.add_paragraph("Конструкции резервуаров и мероприятия по их обслуживанию рассмотрены далее.")
    doc.add_heading("2.3 Решения для площадки обслуживания", 1)
    doc.add_paragraph(OTHER)
    return doc


def apply(doc, out, where=WHERE, remark=REMARK, forced=False):
    a = dict(
        number="5",
        status="accepted",
        remark=remark,
        edit_location=where,
        edit_was=BASE,
        edit_shall=CHANGE,
        was_verified=True,
        target_volumes=["4.1"],
        attachments=[],
    )
    if forced:
        a["force_apply"] = {"4.1": True}
    plan, ix = writer.plan_corrections(doc, [a], "4.1")
    writer._apply_plan(doc, plan, ix, aux_doc=Document())
    writer.repair_structure(doc)
    doc.save(out)
    return plan[0]


@pytest.mark.parametrize(
    "address",
    [
        "табл. 8.7–8.9",
        "таблицы 8.7, 8.8 и 8.9",
        "табл. №8.7; табл.8.8, табл.8.9",
        "Таблицах 8.7 по 8.9",
        "таблиц 8.7‑8.9",
        "ТАБЛ. 8.7 — 8.9",
    ],
)
def test_declared_set(address):
    assert word_tables.numbers(address) == {"8.7", "8.8", "8.9"}


@pytest.mark.parametrize(
    "phrase",
    [
        "до таблицы",
        "перед таблицей",
        "после таблицы",
        "см. также таблицу",
        "выше таблицы",
        "исправить ссылку на таблицу",
    ],
)
def test_prose_context(phrase):
    assert not word_tables.numbers(AT + ", " + phrase + " 8.7")


@pytest.mark.parametrize("forced", [False, True])
@pytest.mark.parametrize(
    "hits,labels,expected",
    [
        ((7,), LABEL, True),
        ((8,), LABEL, False),
        ((7, 9), LABEL, False),
        ((7, 8, 9), "таблицы 8.7–8.9", True),
        ((7, 8, 9, 10), "таблицы 8.7–8.9", False),
        ((7, 9), "таблицы 8.7–8.9", False),
        ((7, 9), "таблицы 8.7 и 8.9", True),
        ((7,), "таблица 8.70", False),
        ((7,), "таблицы 8.7–8.2", False),
        ((7,), "таблицы 8.7–9.1", False),
    ],
)
def test_verified_write(tmp_path, hits, labels, expected, forced):
    doc = document(hits)
    original = [[cell.text for cell in t._cells] for t in doc.tables]
    out = tmp_path / "result.docx"
    row = apply(doc, out, AT + ", " + labels, forced=forced)
    if expected:
        assert row["mode"] == "replace", row["hint"]
        assert writer._checked_rows(out, [row], None)[0]["verified"] is True
        for n in hits:
            original[n - 7][-1] = CHANGE
    else:
        assert row["mode"] == "manual" and not row.get("extra") and not row.get("forced")
        assert "таблиц" in row["hint"].lower() and row["candidate_blocked"]
    assert [[cell.text for cell in t._cells] for t in Document(out).tables] == original


@pytest.mark.parametrize(
    "label", ["Таблица 8.7", "ТАБЛИЦА № 8.7.", "Табл. 8.7 – Отвод", "Таблица 8.7: Отвод"]
)
def test_caption_split_runs(tmp_path, label):
    doc = document()
    p = doc.paragraphs[2]
    p.text = label[:3]
    p.add_run(label[3:]).bold = True
    doc.tables[0]._tbl.addprevious(Document().add_paragraph("")._p)
    assert apply(doc, tmp_path / "sample.docx")["mode"] == "replace"


@pytest.mark.parametrize(
    "labels",
    [
        {7: ""},
        {7: "Таблица 8.7 содержит перечень работ."},
        {7: "См. таблицу 8.7"},
        {7: "Таблица 8.7.1"},
        {7: "Таблица 8.7а"},
        {7: "Таблица 8.7 ... 59"},
        {8: "Таблица 8.7"},
        {7: "8.7 Водоотведение"},
    ],
)
def test_no_guessing(tmp_path, labels):
    entry = apply(document(captions=labels), tmp_path / "sample.docx")
    assert entry["mode"] == "manual" and "таблиц" in entry["hint"].lower()


@pytest.mark.parametrize(
    "remark",
    [AT + " (лист 12; табл. 8.7).", "Том 4.1, табл. 8.7.", "Уточнить данные в таблице 8.7 тома 4.1."],
)
@pytest.mark.parametrize("where", [AT, AT + ", таблица 8.8"])
def test_remark_independently(tmp_path, where, remark):
    entry = apply(document([8]), tmp_path / "result.docx", where, remark)
    assert entry["mode"] == "manual", entry


@pytest.mark.parametrize(
    "where,remark,ok",
    [
        (AT, REMARK, True),
        (AT + ", перед таблицей 8.7", REMARK, True),
        (WHERE, REMARK, False),
        (AT, AT + " (лист 12; табл. 8.7, табл. 8.8).", False),
    ],
)
def test_prose_outside_table(tmp_path, where, remark, ok):
    doc = document([])
    doc.paragraphs[1].text = BASE
    row = apply(doc, tmp_path / "sample.docx", where, remark)
    assert (row["mode"] == "replace") == ok, row["hint"]


def test_reopen_checks_caption_again(tmp_path):
    out = tmp_path / "sample.docx"
    row = apply(document(), out)
    doc = Document(out)
    doc.paragraphs[2].text = "Таблица 8.77"
    doc.save(out)
    verified = writer.verify_corrected(out, [row])[0]
    assert verified["verified"] is False and "8.77" in verified["note"]
    with pytest.raises(RuntimeError, match="не подтверждено"):
        writer._checked_rows(out, [row], None)


@pytest.mark.parametrize("marker", [None, 0, False, True, "1", 2])
@pytest.mark.parametrize("key", ["location_answer", "where", "location", "remark"])
def test_old_report(tmp_path, marker, key):
    row = dict(number="5", mode="replace", **{key: WHERE})
    report = dict(
        release_id="sample",
        placement_check=2,
        quantity_check=1,
        word_table_check=marker,
        volumes=[dict(volume="Том 4.1.docx", rows=[row])],
    )
    assert "заново" in placement_source.report_problem(report, [], tmp_path)
    assert not placement_source.report_problem(dict(report, word_table_check=1), [], tmp_path)
    row[key] = AT
    assert not placement_source.report_problem(report, [], tmp_path)


def manual(where=WHERE):
    return dict(number="5", mode="manual", location=where, was=BASE, shall=CHANGE, _volume_token="4.1")


@pytest.mark.parametrize(
    "variant", ["correct", "wrong", "other point", "changed caption", "changed heading", "changed page"]
)
def test_verify_returned(tmp_path, variant):
    doc = document([8] if variant == "wrong" else [7])
    src, dst = tmp_path / "src.docx", tmp_path / "dst.docx"
    row = manual()
    if variant == "other point":
        doc.tables[0].cell(1, 1).text = OTHER
        doc.paragraphs[-1].text = BASE
        row = manual(AT)
    if variant == "changed page":
        marker = doc.paragraphs[0].insert_paragraph_before()
        run = marker.add_run("стр. 1")
        run.font.size = Pt(9)
        run.bold = True
        row = manual(WHERE + ", стр. 1")
    doc.save(src)
    if variant == "other point":
        doc.paragraphs[-1].text = CHANGE
    else:
        doc.tables[int(variant == "wrong")].cell(1, 1).text = CHANGE
    if variant == "changed caption":
        doc.paragraphs[2].text = "Таблица 8.77"
    if variant == "changed heading":
        doc.paragraphs[0].text = "2.1 Канализация"
    if variant == "changed page":
        doc.paragraphs[0].runs[0].text = "стр. 2"
    doc.save(dst)
    result = compare_docx(src, dst, [row])["rows"][0]
    assert result["match"] == (variant == "correct"), result
    assert result["match"] or "адрес" in result["reason"]


@pytest.mark.parametrize("numbers,ok", [([7], False), ([7, 8], True), ([7, 9], False)])
def test_manual_sites(tmp_path, numbers, ok):
    doc = document()
    src, dst = tmp_path / "src.docx", tmp_path / "dst.docx"
    doc.save(src)
    sites = []
    from pmoos.output.docx_compare import text_blocks

    blocks = text_blocks(src)
    for n in numbers:
        before = f"Площадка {n}"
        after = f"Новая площадка {n}"
        i = next(i for i, (_, text) in enumerate(blocks) if text == before)
        sites.append(dict(index=i, before=before, after=after, place=blocks[i][0]))
        doc.tables[n - 7].cell(1, 0).text = after
    doc.save(dst)
    row = dict(manual(AT + ", таблицы 8.7 и 8.8"), _sites=sites)
    result = word_targets.compare(src, dst, [row])["rows"][0]
    assert result["match"] == ok, result


def test_wrong_button_target_and_saved_recheck(flow):
    doc = document([8])
    doc.save(flow.initial)
    flow.data["volumes"][0]["rows"][0].update(location=WHERE.replace("4.1", "6.1"), was=BASE, shall=CHANGE)
    flow.data["output_keys"][flow.initial.name] = writer._file_key(flow.initial)
    flow.report_file.write_text(json.dumps(flow.data), "utf8")
    index = flow.call("search", query=BASE, start=0)["hits"][0]["index"]
    with pytest.raises(ValueError, match="8.8"):
        flow.call("target", index=index, before=BASE, after=CHANGE)
    doc.tables[1].cell(1, 1).text = CHANGE
    path = flow.out / "Сверка.docx"
    doc.save(path)
    returned = flow.upload(path.read_bytes())
    assert returned["returned"]["matches"] == 0 and "8.8" in returned["rows"][0]["comparison"]["reason"]
    with pytest.raises(ValueError, match="совпадение"):
        flow.call("accept", comment="Проверено")


@pytest.mark.parametrize(
    "remark",
    [
        AT + ", таблица 8.7. Ошибочные данные.",
        "Том 4.1, табл. 8.7. Исправить.",
        "Уточнить решение в таблицах 8.7–8.8 тома 4.1.",
        "Подтвердить. " + AT + ", табл. 8.7. Привести решение.",
    ],
)
@pytest.mark.parametrize("where", [AT, AT + ", таблица 8.9"])
def test_remark_with_explanation(tmp_path, remark, where):
    entry = apply(document([9]), tmp_path / "result.docx", where, remark)
    assert entry["mode"] == "manual", entry
    rep = dict(
        placement_check=2,
        quantity_check=1,
        volumes=[dict(volume="Том 4.1.docx", rows=[dict(manual(where), mode="replace", remark=remark)])],
    )
    assert "заново" in placement_source.report_problem(rep, [], tmp_path)


def test_lists_with_context():
    assert not word_tables.numbers("Перед таблицей 8.4 и таблицей 8.5")
    assert not word_tables.numbers("До таблицы 8.7 и таблицы 8.9")
    with pytest.raises(word_tables.IncompleteRange):
        word_tables.numbers("В таблицах 8.7 и 8.9а")


@pytest.mark.parametrize(
    "variant",
    [
        "exact",
        "altered",
        "caption",
        "extra",
        "scope",
        "sheet",
        "volume",
        "no target",
        "wrong book",
        "wrong sheet",
        "right sheet",
    ],
)
def test_narrative_preceding_tables(tmp_path, variant):
    fixture = runpy.run_path(str(Path(__file__).with_name("test_v095_table_reference.py")))
    doc = Document()
    for line in fixture["LINES"]:
        doc.add_paragraph(line)
    src, dst = tmp_path / "orig.docx", tmp_path / "after.docx"
    doc.save(src)
    row = dict(
        manual("Том 6.1, п. 7.2.4, таблицы 7.9 и 7.10"),
        remark=fixture["REMARK"],
        _volume_token="6.1",
        _volume_name=fixture["FILE"],
        _target_index=6,
        was=fixture["OLD"],
        shall=fixture["NEW"],
    )
    if variant == "volume":
        row["_volume_name"] = "Том 6.2.docx"
    if variant == "altered":
        row["shall"] = row["shall"].replace("7.10", "7.12")
    if variant == "scope":
        row["location"] += ", 7.11"
    if variant == "sheet":
        doc.paragraphs[3].text = "22"
    if variant == "wrong book":
        row["location"] = row["location"].replace("6.1", "6.2")
    if variant == "wrong sheet":
        row["location"] += " (лист 15)"
    if variant == "right sheet":
        row["location"] += " (лист 14)"
    if variant == "caption":
        doc.paragraphs[7].text = "Таблица 7.3."
    if variant == "extra":
        row["shall"] += " Результат изменён."
    if variant == "no target":
        row.pop("_target_index")
    doc.paragraphs[6].text = row["shall"]
    doc.save(dst)
    result = compare_docx(src, dst, [row])["rows"][0]
    assert result["match"] == (variant in ("exact", "right sheet")), result


@pytest.mark.parametrize(
    "remark",
    [
        "Том 4.1 п. 2.2 табл. 8.7. Уточнить сведения.",
        "Том 4.1, п. 2.2, таблица 8.7 — уточнить сведения.",
        "Том 4.1, п. 2.2, таблица 8.7\nУточнить сведения.",
        "Том 4.1, п. 2.2 (лист 14), таблица 8.7. Уточнить решение.",
        "Уточнить сведения в таблице 8.7 в томе 4.1.",
    ],
)
def test_direct_address_variants(tmp_path, remark):
    row = apply(document([8]), tmp_path / "result.docx", AT, remark)
    assert row["mode"] == "manual", row
    assert "8.8" in row["hint"]


@pytest.mark.parametrize(
    "case",
    [
        "hidden",
        "parent",
        "white",
        "underline number",
        "three dots",
        "wrong row",
        "wrong column",
        "wrong volume",
    ],
)
def test_ambiguous_or_mismatched(tmp_path, case):
    from docx.enum.style import WD_STYLE_TYPE
    from docx.shared import RGBColor

    doc = document()
    p = doc.paragraphs[2]
    where = WHERE
    if case in ("hidden", "parent"):
        style = doc.styles.add_style("Invisible", WD_STYLE_TYPE.CHARACTER)
        style.font.hidden = True
        if case == "parent":
            sub = doc.styles.add_style("Inherited", WD_STYLE_TYPE.CHARACTER)
            sub.base_style = style
            style = sub
        p.runs[0].style = style
    elif case == "white":
        p.runs[0].font.color.rgb = RGBColor(255, 255, 255)
    elif case == "underline number":
        p.text = "Таблица 8.7а"
    elif case == "three dots":
        where += "...8.9"
    elif case == "wrong row":
        where += ", строка 1, графа 2"
    elif case == "wrong column":
        where += ", строка 2, столбец 1"
    else:
        src, dst = tmp_path / "source.docx", tmp_path / "returned.docx"
        doc.save(src)
        doc.tables[0].cell(1, 1).text = CHANGE
        doc.save(dst)
        result = compare_docx(src, dst, [manual(WHERE.replace("4.1", "4.2"))])["rows"][0]
        assert not result["match"] and "том 4.1" in result["reason"]
        return
    row = apply(doc, tmp_path / "result.docx", where)
    assert row["mode"] == "manual" and not row.get("forced"), row


@pytest.mark.parametrize("name", ["столбец", "ячейка", "графа", "колонка"])
def test_right_row_and_column(tmp_path, name):
    out = tmp_path / "result.docx"
    row = apply(document(), out, WHERE + ", строка 2, " + name + " 2")
    assert row["mode"] == "replace", row["hint"]
    assert writer._checked_rows(out, [row], None)[0]["verified"] is True


@pytest.mark.parametrize("where", [AT, WHERE, WHERE + ", строка 2, графа 2"])
@pytest.mark.parametrize("column", [1, 2])
def test_cell_in_instruction(tmp_path, where, column):
    note = WHERE + f", строка 2, графа {column}. Уточнить описание резервуара для накопления собранной воды."
    row = apply(document(), tmp_path / "doc.docx", where, note)
    assert (row["mode"] == "replace") == (column == 2), row["hint"]
    if column == 1:
        assert "графа 2" in row["hint"] and row.get("address_problem")


@pytest.mark.parametrize("case", ["repeated", "number", "list", "dots", "dash", "second"])
def test_uncertain_row_numbers(tmp_path, case):
    doc = document()
    where = WHERE + ", строка 2, графа 2"
    if case == "repeated":
        doc.tables[0].add_row().cells[1].text = BASE
        where = WHERE
    elif case == "number":
        doc.tables[0].cell(0, 0).text = "№ строки"
        doc.tables[0].cell(1, 0).text = "1"
    else:
        sep = dict(list=" и ", dots="…", dash="‑", second="...")[case]
        where = WHERE + ", строки 2" + sep + "3, графа 2"
    assert apply(doc, tmp_path / "doc.docx", where)["mode"] == "manual"
