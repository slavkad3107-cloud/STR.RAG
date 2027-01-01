"""Корректировка Word сохраняет стили внутри цитаты или оставляет её специалисту."""

from __future__ import annotations

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.shared import RGBColor, Pt

from pmoos.output import docx_writer as writer
from test_v073_shape import OLD, NEW, _volume, _answer, _project, _element, _xml


def corrected(tmp_path, doc, target, row, mode="replace"):
    path = target._p.getroottree().getpath(target._p)
    project, src = _project(tmp_path, doc, row)
    initial = src.read_bytes()
    preview = writer.preview_corrections(project, [src])
    (change,) = preview["volumes"][0]["changes"]
    assert change["mode"] == mode, change["hint"]
    files, errors = writer.write_corrected_volumes(project, [src])
    assert not errors and src.read_bytes() == initial
    (out,) = [f for f in files if f.name == "Том 6.2_КОРР.docx"]
    reopened = Document(out)
    (result,) = writer.last_report(project)["volumes"][0]["rows"]
    assert result["mode"] == mode
    if mode == "manual":
        assert not result.get("verified")
        assert _xml(reopened.element.body) == _xml(Document(src).element.body)
        assert not list(reopened.comments)
    else:
        assert result["verified"] is True
        assert len(list(reopened.comments)) == 1
    return reopened.element.xpath(path)[0]


@pytest.fixture(autouse=True)
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    monkeypatch.delenv("STRRAG_REVIEW_MANIFEST", raising=False)


@pytest.mark.parametrize("where", ["body", "cell"])
@pytest.mark.parametrize("word", ["три", "четыре", "двенадцать"])
@pytest.mark.parametrize("split", [True, False])
def test_changed_word_keeps_the_quoted_style(tmp_path, where, word, split):
    doc, target = _volume(where)
    target.clear()
    left, right = OLD.split("две")
    first = target.add_run(left)
    for part in ("дв", "е") if split else ("две",):
        run = target.add_run(part)
        run.bold = True
        run.font.size = Pt(11)
        run.font.name = "Arial"
    last = target.add_run(right)
    last.italic = True
    p = corrected(tmp_path, doc, target, _answer(OLD, OLD.replace("две", word)))
    assert "".join(p.xpath("./w:r/w:t/text()")) == OLD.replace("две", word)
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:t/text()") == [word]
    assert p.xpath("./w:r[w:rPr/w:b]/w:t/text()") == [word]
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:rPr/w:sz/@w:val") == ["22"]
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:rPr/w:rFonts/@w:ascii") == ["Arial"]
    assert _xml(p.xpath("./w:r")[0]) == _xml(first._r)
    assert _xml(p.xpath("./w:r")[-1]) == _xml(last._r)


@pytest.mark.parametrize("kind", ["subscript", "superscript"])
@pytest.mark.parametrize("prefix", [True, False])
def test_lifted_index_outside_changed_word_survives(tmp_path, kind, prefix):
    doc, target = _volume()
    target.clear()
    if not prefix:
        target.add_run(OLD + " ")
    target.add_run("NO" if kind == "subscript" else "м")
    digit = target.add_run("2")
    setattr(digit.font, kind, True)
    target.add_run(". " + OLD if prefix else ".")
    was = target.text
    shall = was.replace("две", "три")
    p = corrected(tmp_path, doc, target, _answer(was, shall))
    assert "".join(p.xpath("./w:r/w:t/text()")) == shall
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:t/text()") == ["три"]
    assert _xml(p.xpath("./w:r[w:rPr/w:vertAlign]")[0]) == _xml(digit._r)


@pytest.mark.parametrize("kind", ["two", "word", "gap", "remove"])
@pytest.mark.parametrize("force", [True, False])
def test_change_without_one_style_cannot_flatten_text(tmp_path, kind, force):
    doc, target = _volume()
    left, right = OLD.split("две")
    target.text = left
    if kind == "word":
        target.add_run("дв").italic = True
        target.add_run("е").bold = True
    else:
        target.add_run("две").bold = True
    target.add_run(right)
    shall = {
        "two": NEW.replace("В ходе", "После"),
        "word": NEW,
        "gap": OLD.replace("две", "две новые"),
        "remove": OLD.replace("две контрольные ", ""),
    }[kind]
    corrected(tmp_path, doc, target, dict(_answer(OLD, shall), force_apply={"6.2": force}), "manual")


def test_short_removal_does_not_pick_a_neighbouring_style():
    doc, target = _volume()
    left, right = OLD.split("две")
    target.text = left
    target.add_run("две").bold = True
    target.add_run(right)
    span = writer._literal_span(target, OLD)
    after = OLD.replace("две ", "")
    assert writer._styled_change(target, (span, after, after)) is None
    assert target.text == OLD


@pytest.mark.parametrize(
    "kind",
    [
        "hidden",
        "white",
        "webHidden",
        "specVanish",
        "strike",
        "dstrike",
        "compressed",
        "rPrChange",
        "pPrChange",
        "delText",
        "docDefaults",
        "character",
        "paragraph",
        "table",
    ],
)
def test_invisible_marks_and_revisions_require_a_person(tmp_path, kind):
    style_case = kind in {"character", "paragraph", "table"}
    doc, target = _volume("cell" if kind == "table" else "body")
    run = target.runs[0]
    if style_case:
        typ = {
            "character": WD_STYLE_TYPE.CHARACTER,
            "paragraph": WD_STYLE_TYPE.PARAGRAPH,
            "table": WD_STYLE_TYPE.TABLE,
        }[kind]
        parent = doc.styles.add_style("Особый способ печати", typ)
        parent.font.strike = True
        child = doc.styles.add_style("По базовому стилю", typ)
        child.base_style = parent
        if kind == "character":
            run.style = child
        elif kind == "paragraph":
            target.style = child
        else:
            doc.tables[0].style = child
    elif kind == "docDefaults":
        props = doc.styles.element.xpath("./w:docDefaults/w:rPrDefault/w:rPr")[0]
        props.append(_element("vanish"))
    elif kind == "hidden":
        run.font.hidden = True
    elif kind == "white":
        run.font.color.rgb = RGBColor(255, 255, 255)
    elif kind == "compressed":
        run._r.get_or_add_rPr().append(_element("w", val="10"))
    elif kind == "pPrChange":
        target._p.get_or_add_pPr().append(_element(kind))
    elif kind == "delText":
        old = _element(kind)
        old.text = "Удалённый фрагмент."
        run._r.append(old)
    else:
        run._r.get_or_add_rPr().append(_element(kind))
    corrected(tmp_path, doc, target, dict(_answer(), force_apply={"6.2": True}), "manual")


@pytest.mark.parametrize("toggle", ["0", "false", "off"])
def test_switched_off_properties_do_not_block(tmp_path, toggle):
    doc, target = _volume()
    props = target.runs[0]._r.get_or_add_rPr()
    for name in ("vanish", "strike", "dstrike"):
        props.append(_element(name, val=toggle))
    p = corrected(tmp_path, doc, target, _answer())
    assert p.xpath("./w:r[w:rPr/w:highlight]/w:t/text()") == [NEW]


def test_update_of_second_occurrence_blocks_all_before_any_write():
    doc, target = _volume()
    second = doc.add_paragraph(OLD)
    plan, ix = writer.plan_corrections(doc, [_answer()], "6.2")
    assert plan[0]["mode"] == "replace" and len(plan[0]["extra"]) == 1
    second.runs[0].font.strike = True
    saved = _xml(doc.element.body)
    assert writer._apply_plan(doc, plan, ix, aux_doc=Document())["manual"] == 1
    assert _xml(doc.element.body) == saved and target.text == OLD
