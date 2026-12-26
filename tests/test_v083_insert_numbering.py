"""Сохранение списка и структуры при вставке и возврате учебных документов."""
from zipfile import ZipFile

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import parse_xml
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
import pytest
from pmoos.output import docx_writer as w
from pmoos.output import docx_compare as compare, issue_volumes as volumes, returned_docx as returned
from pmoos.output.word_numbering import new_marker

HEAD = "3.5.2. Мероприятия по снижению шума"
BODY = "Описание условий и состава работ по обследованию участка."
TEXT = "Текст уточнения помещён непосредственно под заголовком."
TABLE = "Состав работ.\n|Работа|Место|\n|---|---|\n|Обследование|Север|"


def apply(doc, anchor, tmp_path, *, tab=False, replace=False):
    ix = w._Index(doc)
    idx = next(i for i, par in enumerate(ix.pars) if par._p is anchor._p)
    entry = dict(number="7", idx=idx, k=1, mode="replace" if replace else "insert",
                 was=anchor.text if replace else "", is_table=tab, shall=TABLE if tab else TEXT)
    plan = [entry]
    w._apply_plan(doc, plan, ix)
    path = tmp_path / "результат.docx"
    doc.save(path)
    assert w._checked_rows(path, plan, None)[0]["verified"] is True
    copy = Document(path)
    pars = list(w._all_paragraphs(copy))
    marked = pars[w._mark_positions(copy, pars)["7"][0]]
    return copy, marked, path, plan


def effective_number(par):
    props = [par._p.pPr]
    style = par.style
    while style is not None:
        props.append(style.element.find(qn("w:pPr")))
        style = style.base_style
    for parent in props:
        if parent is not None:
            marker = parent.find(qn("w:numPr") + "/" + qn("w:numId"))
            if marker is not None:
                return marker.get(qn("w:val"))
    return None


@pytest.mark.parametrize("kind", ["List Bullet", "List Number", "derived", "disabled", "default"])
def test_insert_is_not_a_new_list_item(tmp_path, kind):
    d = Document()
    a = d.add_paragraph(HEAD)
    p = d.add_paragraph(BODY)
    if kind == "derived":
        custom = d.styles.add_style("Особый абзац", WD_STYLE_TYPE.PARAGRAPH)
        custom.base_style = d.styles["List Number"]
        p.style = custom
    elif kind == "disabled":
        p.style = "List Number"
        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0
    elif kind == "default":
        d.styles["Normal"].element.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 5
    else:
        p.style = kind
    before = effective_number(p)
    after, marked, _, _ = apply(d, a, tmp_path)
    assert effective_number(marked) in (None, "0")
    assert after.paragraphs[2].text == BODY and effective_number(after.paragraphs[2]) == before


def textbox(doc):
    shape = parse_xml('<w:pict xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                      'xmlns:v="urn:schemas-microsoft-com:vml"><v:shape id="case1">'
                      '<v:textbox><w:txbxContent><w:p/></w:txbxContent></v:textbox></v:shape></w:pict>')
    doc.add_paragraph().add_run()._r.append(shape)
    return Paragraph(next(shape.iter(qn("w:p"))), doc)


@pytest.mark.parametrize("kind", ["body", "frame", "cell"])
def test_next_container_is_not_a_sample(tmp_path, kind):
    d = Document()
    if kind == "cell":
        cells = d.add_table(rows=1, cols=2).rows[0].cells
        a, other = (c.paragraphs[0] for c in cells)
    elif kind == "frame":
        a, other = textbox(d), d.add_paragraph()
    else:
        a, other = d.add_paragraph(), d.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
    a.text = HEAD
    other.text = BODY
    other.style = "List Number"
    other.runs[0].font.name = "Courier New"
    _, marked, _, _ = apply(d, a, tmp_path)
    assert effective_number(marked) in (None, "0")
    assert marked.runs[0].font.name != "Courier New"
    assert marked._p.getparent().tag == a._p.getparent().tag


@pytest.mark.parametrize("kind", ["cell", "frame", "separator"])
def test_nested_table_or_frame_cannot_gain_numbers_or_lose_separator(tmp_path, kind):
    d = Document()
    a = textbox(d) if kind == "frame" else d.add_table(rows=1, cols=1).cell(0, 0).paragraphs[0]
    a.text = HEAD
    result, marked, path, plan = apply(d, a, tmp_path, tab=True)
    child = marked._p.getnext()
    if kind == "separator":
        child.getparent().remove(child.getnext())
    else:
        target = child if kind == "frame" else next(child.iter(qn("w:p")))
        target.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 5
    result.save(path)
    assert not w.verify_corrected(path, plan)[0]["verified"]
    with pytest.raises(RuntimeError):
        w._checked_rows(path, plan, None)


def test_replace_does_not_remove_existing_list_number(tmp_path):
    d = Document()
    p = d.add_paragraph(BODY, style="List Number")
    before = effective_number(p)
    _, marked, _, _ = apply(d, p, tmp_path, replace=True)
    assert effective_number(marked) == before not in (None, "0")


def test_ordinary_format_remains_available(tmp_path):
    d = Document()
    a = d.add_paragraph(HEAD)
    p = d.add_paragraph(BODY, style="Body Text")
    p.runs[0].font.name = "Arial"
    _, marked, _, _ = apply(d, a, tmp_path)
    assert marked.style.style_id == p.style.style_id and marked.runs[0].font.name == "Arial"


@pytest.mark.parametrize("kind", ["next", "last", "inherited", "default"])
def test_heading_must_not_add_an_entry_to_contents(tmp_path, kind):
    doc = Document()
    a = doc.add_heading(HEAD, level=2)
    if kind == "next":
        doc.add_heading("Следующий раздел", level=2)
    elif kind == "inherited":
        style = doc.styles.add_style("Особый заголовок", WD_STYLE_TYPE.PARAGRAPH)
        style.base_style = doc.styles["Heading 1"]
        doc.add_paragraph("Другой раздел", style=style)
    elif kind == "default":
        level = doc.styles["Heading 1"].element.pPr.find(qn("w:outlineLvl"))
        from copy import deepcopy
        doc.styles["Normal"].element.get_or_add_pPr().append(deepcopy(level))
    result, marked, path, plan = apply(doc, a, tmp_path)
    assert marked.style.name == "Normal"
    outline = marked._p.pPr.find(qn("w:outlineLvl"))
    assert outline.get(qn("w:val")) == "9"
    outline.set(qn("w:val"), "1")
    result.save(path)
    assert not w.verify_corrected(path, plan)[0]["verified"]


@pytest.mark.parametrize("text", [
    "1. Запись", "3) Запись", "а) Запись", "• Запись", "1.2. Запись", "(1) Запись",
    "1.Запись", "1)Запись", "1 . Запись", "1.\u200b Запись", "Б) Запись", "iv. Запись", "– Запись",
    "1.1) Запись", "(1.1) Запись", "(2.3.4) Запись", "3.5.2)Запись",
])
def test_explicit_marker_does_not_duplicate_word_list(tmp_path, text):
    doc = Document()
    p = doc.add_paragraph(BODY, style="List Number")
    e = dict(number="4", mode="replace", was=BODY, shall=text, idx=0, k=1, is_table=False)
    w._apply_plan(doc, [e], w._Index(doc), Document())
    assert p.text == BODY and e["mode"] == "manual" and "маркер" in e["hint"]


@pytest.mark.parametrize("text", ["1.03.2026 года", "3.5.2 Требования", "1,5 м", "12.5 м", "1.25", "12 м"])
def test_plain_number_is_not_a_label(text):
    assert not new_marker(BODY, text)


@pytest.mark.parametrize("variant", [BODY, BODY.lower(), BODY.replace(" ", "  ", 1)])
def test_second_numbered_site_blocks_whole_automatic_replacement(variant):
    doc = Document()
    a = doc.add_paragraph(BODY)
    b = doc.add_paragraph(variant, style="List Number")
    e = dict(number="4", mode="replace", was=BODY, shall="1. " + TEXT, idx=0, k=1,
             extra=[dict(idx=1, k=1)], is_table=False)
    w._apply_plan(doc, [e], w._Index(doc), Document())
    assert e["mode"] == "manual" and a.text == BODY and b.text == variant


def test_marker_inside_paragraph_is_not_a_second_label():
    doc = Document()
    a = doc.add_paragraph("Вступление. " + BODY + " Конец.", style="List Number")
    e = dict(number="4", mode="replace", was=BODY, shall="1. " + TEXT, idx=0, k=1, is_table=False)
    w._apply_plan(doc, [e], w._Index(doc), Document())
    assert e["mode"] == "replace" and "Вступление. 1. " + TEXT + " Конец." in a.text


@pytest.mark.parametrize("extra", ["same", "space", "case"])
def test_preview_shows_numbering_conflict_before_recording(extra):
    import runpy
    from pathlib import Path
    sample = runpy.run_path(str(Path(__file__).with_name("test_v056d_corr.py")))
    p, rel = sample["P1"], sample["REL"]
    again = {"same": p, "space": p.replace(" ", "  ", 1), "case": p.lower()}[extra]
    doc = sample["_doc"](["1. Общие сведения", p, rel, rel, rel,
                          "2.1.4. Земельные ресурсы", again, rel, rel, rel])
    doc.paragraphs[6].style = "List Number"
    plan, ix = w.plan_corrections(doc, [sample["_ans"]("7", p, "1. " + sample["SH"])])
    assert plan[0]["mode"] == "manual" and "маркер" in plan[0]["hint"]
    w._apply_plan(doc, plan, ix, Document())
    assert doc.paragraphs[1].text == p and doc.paragraphs[6].text == again


def test_combining_numbered_paragraphs_requires_separate_edits():
    doc = Document()
    p = doc.add_paragraph(BODY)
    q = doc.add_paragraph("Другая строка", style="List Number")
    e = dict(number="4", mode="replace", was=p.text + " " + q.text, shall=TEXT, idx=0, k=2, is_table=False)
    w._apply_plan(doc, [e], w._Index(doc), Document())
    assert e["mode"] == "manual" and p.text == BODY and q.text == "Другая строка"


@pytest.mark.parametrize("kind", ["direct", "derived", "default", "list", "disabled", "normal"])
def test_draft_and_final_package_recheck_explicit_number(tmp_path, kind):
    doc = Document()
    p = doc.add_paragraph(BODY)
    if kind == "direct":
        p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 5
    elif kind == "derived":
        child = doc.styles.add_style("Элемент", WD_STYLE_TYPE.PARAGRAPH)
        child.base_style = doc.styles["List Number"]
        p.style = child
    elif kind == "default":
        doc.styles["Normal"].element.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 5
    elif kind in {"list", "disabled"}:
        p.style = "List Number"
        if kind == "disabled":
            p._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId().val = 0
    src, dst, outside = [tmp_path / f"{n}.docx" for n in ("original", "draft", "manual")]
    doc.save(src)
    after = "1. " + TEXT
    p.runs[0].text = after
    doc.save(outside)
    manual = [dict(place="Абзац 1", before=BODY, after=after)]
    from pmoos.output.word_numbering import check_sites
    plan = [dict(number="1", mode="manual", was=BODY, shall=after, _target_index=0)]
    if kind in {"disabled", "normal"}:
        check_sites(src, manual)
        returned._draft(src, dst, plan)
        volumes._check_parts(src, outside, manual, [])
    else:
        with pytest.raises(ValueError, match="номер или маркер"):
            check_sites(src, manual)
        with pytest.raises(ValueError, match="номер или маркер"):
            check_sites(src, [dict(manual[0], index=0)])
        with pytest.raises(ValueError, match="номер или маркер"):
            returned._draft(src, dst, plan)
        assert not dst.exists()
        with pytest.raises(ValueError, match="номер или маркер"):
            volumes._check_parts(src, outside, manual, [])
    # Без второго номера на тех же стилях замена остаётся доступной.
    returned._draft(src, dst, [dict(plan[0], shall=TEXT)])
    volumes._check_parts(src, dst, [dict(manual[0], after=TEXT)], [])


def test_frame_table_is_verified_by_rows_on_return(tmp_path):
    doc = Document()
    anchor = textbox(doc)
    anchor.text = HEAD
    doc.add_paragraph("Ручная правка отдельно.")
    _, _, path, plan = apply(doc, anchor, tmp_path, tab=True)
    blocks, _ = compare._read(path)
    with ZipFile(path) as book:
        pars = volumes._paragraphs(volumes._part(book, "word/document.xml"), len(blocks))
        idx = next(i for i, block in enumerate(blocks) if block.text == "Обследование | Север")
        volumes._check_auto(book, pars, blocks, {len(blocks)-1}, plan)
        for changed in [{idx}, {idx-1}, {idx-2}]:
            with pytest.raises(ValueError):
                volumes._check_auto(book, pars, blocks, changed, plan)
        with pytest.raises(ValueError):
            volumes._check_auto(book, pars, blocks, set(), [dict(plan[0], shall=TABLE.replace("Север", "Юг"))])


@pytest.mark.parametrize("kind", ["narrow", "smaller_grid", "unknown"])
def test_seven_columns_must_not_overflow_narrow_or_unmeasured_cell(kind):
    from docx.shared import Twips
    doc = Document()
    tbl = doc.add_table(rows=1, cols=1)
    cell = tbl.cell(0, 0)
    if kind == "narrow":
        cell.width = Twips(2160)
    elif kind == "smaller_grid":
        tbl.columns[0].width = Twips(2160)
    else:
        cell._tc.tcPr.tcW.set(qn("w:type"), "pct")
    cell.text = HEAD
    before = w._paragraph_signature(doc.element.body)
    row = "| Река | Участок | Отбор | Класс | Группа | Время | Проба |"
    e = dict(number="7", idx=0, k=1, mode="insert", was="", is_table=True,
             shall=HEAD + "\n" + row + "\n" + row)
    stats = w._apply_plan(doc, [e], w._Index(doc), Document())
    assert stats["manual"] == 1 and not stats["insert"] and "отдельно" in e["hint"]
    assert w._paragraph_signature(doc.element.body) == before


@pytest.mark.parametrize("kind", ["grid", "layout", "table", "cell"])
def test_width_of_nested_table_is_checked_after_saving(tmp_path, kind):
    from docx.shared import Twips
    from pmoos.output.word_table_width import room, fits
    doc = Document()
    outer = doc.add_table(rows=1, cols=2)
    cell = outer.cell(0, 0)
    cell.width = Twips(2160)
    cell.text = HEAD
    result, marked, path, plan = apply(doc, cell.paragraphs[0], tmp_path, tab=True)
    table = marked._p.getnext()
    assert room(marked._p) == 1944 and fits(table, 1944, 2)
    if kind == "grid":
        table.tblGrid.gridCol_lst[0].set(qn("w:w"), "2800")
    elif kind == "layout":
        table.tblPr.find(qn("w:tblLayout")).set(qn("w:type"), "autofit")
    elif kind == "table":
        table.tblPr.find(qn("w:tblW")).set(qn("w:w"), "8640")
    else:
        next(table.iter(qn("w:tcW"))).set(qn("w:w"), "2160")
    result.save(path)
    assert not w.verify_corrected(path, plan)[0]["verified"]
