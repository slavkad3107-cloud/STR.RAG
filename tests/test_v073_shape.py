"""Подлинный DOCX с разделами и полями. Проверка повторно открытого результата записи."""

import json
from copy import deepcopy
from zipfile import ZipFile

import pytest
from docx import Document
from docx.enum.section import WD_SECTION_START
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor
from lxml import etree

from pmoos.output import docx_writer as writer
from pmoos.paths import project_paths


OLD = "В ходе испытаний предусмотрены две контрольные точки наблюдения."
NEW = "В ходе испытаний предусмотрены три контрольные точки наблюдения."
TITLE = "Мероприятия по охране окружающей среды"
TOPIC = "1. Контроль шума на строительной площадке"
HEADER = "Производственный контроль в период строительства"
NEIGHBOR = "В период эксплуатации предусмотрены четыре контрольные точки наблюдения."


def _element(tag, **attrs):
    child = OxmlElement("w:" + tag)
    for key, value in attrs.items():
        child.set(qn("w:" + key), value)
    return child


def _field(paragraph, code, result):
    paragraph.add_run()._r.append(_element("fldChar", fldCharType="begin"))
    instr = _element("instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = " " + code + " "
    paragraph.add_run()._r.append(instr)
    paragraph.add_run()._r.append(_element("fldChar", fldCharType="separate"))
    paragraph.add_run(result)
    paragraph.add_run()._r.append(_element("fldChar", fldCharType="end"))


def _frame(section):
    section.page_width = Mm(210)
    section.page_height = Mm(297)
    section.top_margin = section.bottom_margin = Mm(26)
    section.left_margin = Mm(28)
    section.right_margin = Mm(22)
    frame = _element("pgBorders", offsetFrom="page")
    for side in ("top", "left", "bottom", "right"):
        frame.append(_element(side, val="single", sz="6", space="24", color="354D65"))
    section._sectPr.insert_element_before(frame, "w:cols", "w:docGrid")


def _volume(where="body"):
    """Учебный том Word без конвертации. Возвращаем именно абзац запланированной замены."""
    doc = Document()
    for style in ("Normal", "Title", "Heading 1"):
        st = doc.styles[style]
        st.font.name = "Times New Roman"
        st.font.size = Pt({"Normal": 12, "Title": 18, "Heading 1": 15}[style])
        st.font.color.rgb = RGBColor.from_string("172B3E")
        for border in st.element.xpath("./w:pPr/w:pBdr"):
            border.getparent().remove(border)
        for font in st.element.xpath("./w:rPr/w:rFonts"):
            for attr in list(font.attrib):
                if attr.casefold().endswith("theme"):
                    del font.attrib[attr]
    _frame(doc.sections[0])
    cover = doc.add_paragraph("УЧЕБНЫЙ ОБЪЕКТ")
    cover.paragraph_format.space_before = Pt(72)
    cover.paragraph_format.space_after = Pt(120)
    cover.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title = doc.add_paragraph(TITLE, "Title")
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    label = doc.add_paragraph("Том 6.2")
    label.alignment = WD_ALIGN_PARAGRAPH.CENTER
    label.runs[0].bold = True
    version = doc.add_paragraph("Учебный пример     •     2026")
    version.paragraph_format.space_before = Pt(160)
    version.alignment = WD_ALIGN_PARAGRAPH.CENTER
    # Второй раздел наследует рамку, но не колонтитулы титула.
    section = doc.add_section(WD_SECTION_START.NEW_PAGE)
    section._sectPr.insert_element_before(_element("pgNumType", start="2"), "w:cols", "w:docGrid")
    section.header.is_linked_to_previous = False
    section.footer.is_linked_to_previous = False
    section.header.paragraphs[0].add_run(HEADER).font.size = Pt(10)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run("Том 6.2      Лист ")
    _field(footer, "PAGE", "2")
    doc.add_paragraph("Содержание", "Title")
    toc = doc.add_paragraph()
    toc.paragraph_format.tab_stops.add_tab_stop(Mm(156), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
    _field(toc, r'TOC \o "1-1" \h \z \u', TOPIC + "\t3")
    heading = doc.add_heading("", level=1)
    heading.paragraph_format.page_break_before = True
    heading._p.append(_element("bookmarkStart", id="14", name="_Toc14"))
    heading.add_run(TOPIC)
    heading._p.append(_element("bookmarkEnd", id="14"))
    doc.add_paragraph("Уровни звука сравнивают с расчётными значениями у ближайших жилых домов.")
    body = doc.add_paragraph(OLD if where == "body" else "Измерения проводят после выхода техники на рабочий режим.")
    body.paragraph_format.first_line_indent = Mm(10)
    doc.add_paragraph("Таблица 1. Контрольные точки").paragraph_format.keep_with_next = True
    table = doc.add_table(rows=3, cols=2, style="Table Grid")
    table.autofit = False
    table.rows[0]._tr.get_or_add_trPr().append(_element("tblHeader"))
    for j, width in enumerate((Mm(42), Mm(118))):
        table.columns[j].width = width
        for cell in table.columns[j].cells:
            cell.width = width
    for i, row in enumerate((("Период", "Программа наблюдений"),
                             ("Строительство", OLD if where == "cell" else "Измеряют шум от строительной техники."),
                             ("Эксплуатация", NEIGHBOR))):
        for j, text in enumerate(row):
            cell = table.cell(i, j)
            cell.text = text
            cell.paragraphs[0].runs[0].font.size = Pt(11)
            if not i:
                cell._tc.get_or_add_tcPr().append(_element("shd", fill="DCE9F3"))
                cell.paragraphs[0].runs[0].bold = True
    doc.add_paragraph("Результаты измерений заносят в журнал наблюдений.")
    return doc, body if where == "body" else table.cell(1, 1).paragraphs[0]


def _answer(was=OLD, shall=NEW):
    return dict(number="7", status="accepted", remark="Уточнить количество контрольных точек.",
                target_volumes=["6.2"], answer="Количество уточнено.", was_verified=True,
                edit_was=was, edit_shall=shall, edit_location="Том 6.2, раздел 1.")


def _project(root, doc, row):
    project = "Проверка формы"
    pp = project_paths(project)
    assert pp["root"].resolve().is_relative_to(root.resolve())
    pp["answers"].parent.mkdir(parents=True, exist_ok=True)
    pp["answers"].write_text(json.dumps({"answers": [row]}, ensure_ascii=False), encoding="utf-8")
    src = pp["root"] / "corr_sources" / "Том 6.2.docx"
    src.parent.mkdir(parents=True, exist_ok=True)
    doc.save(src)
    return project, src


def _xml(el):
    return etree.tostring(el, method="c14n", exclusive=True)


def _same_except_target(src, out, location):
    """Сравнение всего тела с исключением ровно одного абзаца по исходному пути."""
    with ZipFile(src) as old, ZipFile(out) as new:
        assert not new.testzip()
        for part in old.namelist():
            if part.startswith(("word/footer", "word/header", "word/styles", "word/settings")):
                assert _xml(etree.fromstring(old.read(part))) == _xml(etree.fromstring(new.read(part))), part
    before, after = Document(src), Document(out)
    for d, wanted in ((before, OLD), (after, NEW)):
        assert len(d.sections) == 2 and len(d.tables) == 1
        assert len(d.element.xpath("//w:sectPr/w:pgBorders")) == 2
        assert r' TOC \o "1-1" \h \z \u ' in d.element.xpath("//w:instrText/text()")
        targets = d.element.xpath(location)
        assert len(targets) == 1
        p = targets[0]
        assert "".join(p.xpath(".//w:t/text()")) == wanted
        if "/w:tc" in location:
            assert p.xpath(".//w:r[w:t/text()]/w:rPr/w:sz/@w:val") == ["22"]
        if wanted == NEW:
            assert len(p.xpath(".//w:commentReference")) == 1
            comment, = list(d.comments)
            assert "№7" in comment.text and OLD in comment.text
            assert p.xpath(".//w:r[w:t]/w:rPr/w:highlight/@w:val") == ["yellow"]
        # Оставляем свойства самого абзаца, включая отступы и разрыв.
        for child in list(p):
            if child.tag != qn("w:pPr"):
                p.remove(child)
    assert _xml(before.element.body) == _xml(after.element.body)


@pytest.mark.parametrize("where", ["body", "cell"])
def test_full_writer_preserves_volume_except_the_chosen_paragraph(tmp_path, monkeypatch, where):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume(where)
    location = target._p.getroottree().getpath(target._p)
    project, src = _project(tmp_path, doc, _answer())
    original = src.read_bytes()
    preview = writer.preview_corrections(project, [src])
    assert preview["stats"] == dict(replace=1, insert=0, manual=0, skip=0)
    assert src.read_bytes() == original
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors and src.read_bytes() == original
    output, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    _same_except_target(src, output, location)


@pytest.mark.parametrize("protected", ["header", "field", "not_found"])
def test_no_fallback_to_a_similar_row_or_service_text(tmp_path, monkeypatch, protected):
    """Соседняя строка таблицы похожа на искомую фразу, но относится к другому периоду."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    if protected == "field":
        target.add_run(" См. лист ")
        _field(target, "PAGEREF _Toc14", "3")
        target.add_run(".")
    else:
        target.text = "Оборудование устанавливают у кромки строительной площадки."
        if protected == "header":
            doc.sections[1].header.paragraphs[0].text = OLD
    project, src = _project(tmp_path, doc, _answer())
    preview = writer.preview_corrections(project, [src])
    assert preview["stats"] == dict(replace=0, insert=0, manual=1, skip=0)
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors
    out, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    before, after = Document(src), Document(out)
    assert _xml(before.element.body) == _xml(after.element.body)
    assert _xml(before.sections[1].header._element) == _xml(after.sections[1].header._element)
    assert not list(after.comments)


def _inline(parent, tag, value, **attrs):
    wrapper = _element(tag, **attrs)
    run = _element("r")
    node = _element("t")
    node.text = value
    run.append(node)
    wrapper.append(run)
    parent._p.append(wrapper)


def _decorate(target, kind):
    """Метки и слова ДО и ПОСЛЕ цитаты не входят в область правки."""
    target.clear()
    if kind == "bookmark":
        target._p.append(_element("bookmarkStart", id="88", name="WordMark"))
    if kind == "break":
        target.add_run().add_break(WD_BREAK.PAGE)
    if kind == "tab":
        target.add_run("Пункт А\t")
    if kind == "styles":
        target.add_run("Контрольный участок. ").bold = True
    if kind == "short":
        target.add_run("На участке. " + OLD + " 5.")
    elif kind == "split":
        target.add_run("Участок А\t" + OLD[:30])
        target.add_run(OLD[30:] + " 5.").italic = True
    else:
        target.add_run(OLD)
    if kind == "bookmark":
        target._p.append(_element("bookmarkEnd", id="88"))
    if kind == "styles":
        target.add_run(" Проверка на месте.").italic = True
    if kind == "link":
        target.add_run(" См. ")
        _inline(target, "hyperlink", "содержание тома.", anchor="_Toc14")
    if kind == "simple":
        target.add_run(" См. лист ")
        _inline(target, "fldSimple", "3", instr=" PAGEREF _Toc14 ")


@pytest.mark.parametrize("kind", ["simple", "break", "link", "bookmark", "styles", "tab", "short", "split"])
def test_full_writer_replaces_only_the_requested_range(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    _decorate(target, kind)
    path = target._p.getroottree().getpath(target._p)
    project, src = _project(tmp_path, doc, _answer())
    assert writer.preview_corrections(project, [src])["stats"]["replace"] == 1
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors
    output, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    row, = writer.last_report(project)["volumes"][0]["rows"]
    assert row["verified"] is True
    d = Document(output)
    p = d.element.xpath(path)[0]
    assert "".join(p.xpath("./w:r/w:t/text()")) == "".join(target._p.xpath("./w:r/w:t/text()")).replace(OLD, NEW)
    changed = "три" if kind == "split" else NEW
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:t/text()") == [changed]
    assert p.xpath("./w:commentRangeStart/following-sibling::*[1]/w:t/text()") == [changed]
    assert p.xpath("./w:commentRangeEnd/preceding-sibling::*[1]/w:t/text()") == [changed]
    if kind == "short":
        assert p.xpath("./w:r/w:t/text()") == ["На участке. ", NEW, " 5."]
    elif kind == "split":
        # Курсив начинается внутри цитаты, а не только после неё.
        assert _xml(p.xpath("./w:r[w:tab]")[0]) == _xml(target.runs[0]._r)
        assert p.xpath("./w:r/w:t/text()") == ["Участок А", NEW[:30], " ", "три", NEW[34:] + " 5."]
        assert p.xpath("./w:r[w:rPr/w:i]/w:t/text()") == [" ", "три", NEW[34:] + " 5."]
        assert p.xpath("./w:r[w:rPr/w:i and w:rPr/w:highlight]/w:t/text()") == ["три"]
    else:
        # Заменяем только отмеченный прогон обратно на исходный. Никаких
        # отличий позиции, оформления и содержимого соседей не допускается.
        original, = [r._r for r in target.runs if r.text == OLD]
        start, = p.xpath("./w:commentRangeStart")
        for node in p.xpath("./w:r[w:rPr/w:highlight]|./w:commentRangeEnd|./w:r[w:commentReference]"):
            p.remove(node)
        p.replace(start, deepcopy(original))
        assert _xml(p) == _xml(target._p)


@pytest.mark.parametrize("force", [False, True])
def test_cannot_cut_across_bookmark_even_by_force(tmp_path, monkeypatch, force):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    target.clear()
    target.add_run(OLD[:20])
    target._p.append(_element("bookmarkStart", id="88", name="WordMark"))
    target.add_run(OLD[20:])
    target._p.append(_element("bookmarkEnd", id="88"))
    project, src = _project(tmp_path, doc, dict(_answer(), force_apply={"6.2": force}))
    assert writer.preview_corrections(project, [src])["stats"]["manual"] == 1
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors
    output, = [file for file in files if file.name == "Том 6.2_КОРР.docx"]
    assert _xml(Document(output).element.body) == _xml(Document(src).element.body)
    row, = writer.last_report(project)["volumes"][0]["rows"]
    assert row["mode"] == "manual" and not row.get("verified")


def test_same_words_with_moved_page_break_do_not_pass_verification(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    _decorate(target, "break")
    path = target._p.getroottree().getpath(target._p)
    plan, ix = writer.plan_corrections(doc, [_answer()], "6.2")
    assert writer._apply_plan(doc, plan, ix)["replace"] == 1
    out = tmp_path / "результат.docx"
    doc.save(out)
    assert writer.verify_corrected(out, plan)[0]["verified"] is True
    changed = Document(out)
    p = changed.element.xpath(path)[0]
    page_break, = p.xpath("./w:r[w:br]")
    p.append(page_break)
    changed.save(out)
    assert writer.verify_corrected(out, plan)[0]["verified"] is False


def test_second_unsafe_occurrence_cannot_leave_the_first_one_changed(tmp_path, monkeypatch):
    """Проверяем и обычный план, и защиту перед первой записью уже собранного плана."""
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    extra = doc.add_paragraph(OLD)
    plan, ix = writer.plan_corrections(doc, [_answer()], "6.2")
    assert plan[0]["mode"] == "replace" and len(plan[0]["extra"]) == 1
    extra.clear()
    extra.add_run(OLD[:20])
    _inline(extra, "fldSimple", "3", instr=" PAGEREF _Toc14 ")
    extra.add_run(OLD[20:])
    snapshot = _xml(doc.element.body)
    new_plan, _ = writer.plan_corrections(doc, [_answer()], "6.2")
    assert new_plan[0]["mode"] == "manual"
    aux = Document()
    assert writer._apply_plan(doc, plan, ix, aux_doc=aux)["manual"] == 1
    assert target.text == OLD and _xml(doc.element.body) == snapshot
    path, notes = tmp_path / "том.docx", tmp_path / "ручные.docx"
    doc.save(path)
    aux.save(notes)
    row, = writer.verify_corrected(path, plan, notes)
    assert row["mode"] == "manual" and not row.get("verified")


def test_fuzzy_search_cannot_flatten_a_formatted_neighbour(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc, target = _volume()
    _decorate(target, "styles")
    target.runs[1].text = OLD.replace("две контрольные", "две\u00a0контрольные")
    plan, _ = writer.plan_corrections(doc, [_answer()], "6.2")
    assert plan[0]["mode"] == "manual" and "форматирован" in plan[0]["hint"]
