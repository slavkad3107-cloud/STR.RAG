"""Размещение правок и адреса в документах с обычными и оформленными заголовками."""
import fitz
import pytest
from docx import Document
from docx.shared import Pt

from pmoos.output import docx_writer as writer
from pmoos.output import pdf_patch as pdf
from pmoos.output import placement_address as address
from pmoos.output import placement_source as source

BEFORE = "Собранная вода направляется через систему отвода в резервуар для накопления."
AFTER = BEFORE.replace("в резервуар", "в герметичный резервуар")
QUOTE = "The water is collected in a storage tank"


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(writer, "_PLAN_PROJECT", {"name": ""})


def plan(first, second, *, where="Том 4.1, п. 2.2", prefix="", style=None, remark="Уточнить сбор воды."):
    doc = Document()
    for i, body in enumerate((first, second), 1):
        doc.add_paragraph(f"{prefix}2.{i} водоотведение на участке {i}.", style=style)
        doc.add_paragraph("Сведения о системе водоотведения на участке производства работ.")
        doc.add_paragraph(body)
        doc.add_paragraph("Описание устройства резервуаров и мероприятий по его обслуживанию.")
    item = dict(number="7", status="accepted", remark=remark, edit_location=where, edit_was=BEFORE,
                edit_shall=AFTER, was_verified=True, target_volumes=["4.1"], attachments=[])
    rows, _ = writer.plan_corrections(doc, [item], "4.1")
    return rows[0]


@pytest.mark.parametrize("prefix, style", [("", None), ("Раздел ", None), ("Пункт ", None),
                                            ("п. ", None), ("", "Heading 2")])
@pytest.mark.parametrize("first,second,expected", [(BEFORE, "Отдельный участок.", False),
                                                   (BEFORE, BEFORE, False),
                                                   ("Отдельный участок.", BEFORE, True)])
def test_numbered_place(first, second, expected, prefix, style):
    row = plan(first, second, prefix=prefix, style=style)
    if expected:
        assert row["mode"] == "replace" and not row.get("extra")
    else:
        assert row["mode"] == "manual" and not row.get("extra")
        assert "п. 2.1" in row["hint"] and row["candidate_blocked"]
        assert writer._pdf_items([row], None)[0]["place_unreliable"]


@pytest.mark.parametrize("where", ["п. 2.1, п. 2.2", "пп. 2.1 и 2.2", "пп. 2.1, 2.2",
                                   "пункты 2.1 и 2.2", "п. 2.1 и п. 2.2"])
def test_all_named_places_are_required(where):
    both = plan(BEFORE, BEFORE, where="Том 4.1, "+where)
    assert both["mode"] == "replace" and len(both["extra"]) == 1
    partial = plan(BEFORE, "Вода отводится отдельно.", where="Том 4.1, "+where)
    assert partial["mode"] == "manual" and "п. 2.2" in partial["hint"]


@pytest.mark.parametrize("where", ["Том 4.1", "Том 4.1, п. 2.1", ""])
def test_instruction_inside_remark(where):
    entry = plan(BEFORE, "Нет сбора.", where=where,
                 remark="Изменить описание. Том 4.1, п. 2.1 и п. 2.2.")
    assert entry["mode"] == "manual" and "2.2" in entry["hint"]


def test_foreign_points_are_not_an_address():
    text = "Том 4.1, п. 2.2; том 4.2, п. 2.3. Сверить с п. 4.5 документа."
    assert address.remark_points(text, "4.1") == {"2.2"}
    assert address.remark_points(text, "4.2") == {"2.3"}
    assert address.remark_points(text, "4.3") == set()


def test_formula_and_list_do_not_change_heading():
    doc = Document()
    for line in ["3.2. Расчёты", "15 lg r/ro, дБА", "10 lg n*t/T", "19) Работа техники.", BEFORE]:
        doc.add_paragraph(line)
    ix = writer._Index(doc)
    assert not address.conflict(ix, [(3, 2)], "Том 4.1, п. 3.2")
    assert address.conflict(ix, [(3, 2)], "п. 3.20")


@pytest.mark.parametrize("hdr,reason", [(2, "стр. 1"), (3, "последовательность")])
def test_numbered_pdf_page(hdr, reason):
    doc = Document()
    for n in (1, hdr):
        marker = doc.add_paragraph().add_run("стр. "+str(n))
        marker.bold = True
        marker.font.size = Pt(9)
        doc.add_paragraph(BEFORE)
    ix = writer._Index(doc)
    assert reason in address.conflict(ix, [(1, 1)], "стр. 2")
    assert not address.conflict(ix, [(1, 1)], "лист 2")
    if hdr == 2:
        assert not address.conflict(ix, [(3, 1)], "стр. 2")
        assert address.conflict(ix, [(1, 3)], "стр. 1–2")


@pytest.mark.parametrize("loc", ["пункт 5.2", "раздел 2", "пп. 2.1, 2.2", "стр. 15"])
def test_previous_automatic_report_needs_recheck(loc, tmp_path):
    r = dict(mode="replace", number="1", location_answer=loc)
    rep = dict(release_id="earlier", placement_check=1, volumes=[dict(volume="Том 4.1.docx", rows=[r])])
    assert "заново" in source.report_problem(rep, [], tmp_path)
    assert not source.report_problem(dict(rep, placement_check=2), [], tmp_path)
    r["mode"] = "manual"
    assert not source.report_problem(rep, [], tmp_path)


def book(tmp_path):
    path = tmp_path / "source.pdf"
    with fitz.open() as doc:
        for i in range(3):
            pg = doc.new_page()
            pg.insert_text((44, 60), ("First site testing upper ground", "Later location lower ground",
                                      "Appendices to drawings")[i])
            if i < 2:
                pg.insert_text((44, 80), QUOTE)
        doc.set_toc([[1, "Original", 1], [2, "Enclosure", 3], [3, "Detail", 3]])
        doc.set_toc_item(1, kind=fitz.LINK_GOTO, pno=3, to=fitz.Point(70, 212),
                         zoom=1.5, title="Enclosure")
        doc.save(path)
    return path


def annotate(tmp_path, **values):
    src = book(tmp_path)
    before = src.read_bytes()
    target = tmp_path / "result.pdf"
    item = dict(number="8", edit_was=QUOTE, edit_shall="New text for the marked section.")
    result = pdf.annotate_pdf(src, [dict(item, **values)], target)
    assert src.read_bytes() == before
    with fitz.open(src) as old, fitz.open(target) as new:
        assert old.get_toc(simple=False) == new.get_toc(simple=False)[:3]
        assert [p.read_contents() for p in old] == [p.read_contents() for p in new]
        highlights = [p.number+1 for p in new for mark in p.annots() if mark.type[1] == "Highlight"]
        notes = [a.info["content"] for p in new for a in p.annots() if a.type[1] == "Text"]
        assert all(level == 1 for level, _, _ in new.get_toc()[3:])
        assert all(page > 0 for _, _, page in new.get_toc()[3:])
    return result["rows"][0], highlights, notes


@pytest.mark.parametrize("values", [{}, dict(contexts=[dict(before="unknown location nowhere")]),
                                    dict(contexts=[dict(before="ground")]), dict(location_mismatch=True),
                                    dict(occurrences=3), dict(found_texts=[QUOTE]),
                                    dict(edit_was=QUOTE+" yesterday morning", edit_location="стр. 2",
                                         edit_shall=QUOTE+" tomorrow afternoon")])
def test_ambiguous_anchor_is_not_highlighted(tmp_path, values):
    row, marks, notes = annotate(tmp_path, **values)
    assert not marks and len(notes) == 1 and "ВРУЧНУЮ" in notes[0]
    assert row["status"] == "сводка на стр. 1" and row["page"] == 1


def test_bookmarks_and_two_equal_quotes(tmp_path):
    row, marks, notes = annotate(tmp_path, occurrences=2)
    assert row["pages"] == marks == [1, 2] and len(notes) == 2


def test_unique_context(tmp_path):
    row, marks, notes = annotate(tmp_path, contexts=[{"before": "later location lower ground"}])
    assert marks == [2] and row["page"] == 2


def test_page_conflict(tmp_path):
    row, marks, notes = annotate(tmp_path, contexts=[{"before": "later location lower ground"}],
                                 edit_location="стр. 1")
    assert not marks and "расхождение" in row["reason"]


def test_no_report_of_invisible_highlight(tmp_path, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("test")
    monkeypatch.setattr(fitz.Page, "add_highlight_annot", fail)
    with pytest.raises(ValueError, match="выделить цитату"):
        annotate(tmp_path, occurrences=2)


@pytest.mark.parametrize("delimiter", ["-", "–", "—", " по "])
def test_range_requires_middle(delimiter):
    book = Document()
    for i in range(1, 4):
        book.add_paragraph(f"Пункт 2.{i} Водоотведение")
        book.add_paragraph(BEFORE)
    ix = writer._Index(book)
    loc = "Том 4.1, пп. 2.1" + delimiter + "2.3"
    for field in ("address", "remark"):
        ctx = {field: loc, "token": "4.1"}
        ctx.setdefault("address", "Том 4.1")
        assert "2.2" in address.conflict(ix, [(1, 1), (5, 1)], **ctx)
        assert not address.conflict(ix, [(1, 1), (3, 1), (5, 1)], **ctx)


@pytest.mark.parametrize("pair", ["2.1–3.2", "2.2–2.1", "2.1–2.50000", "1–9999999"])
def test_range_with_unclear_boundaries_needs_review(pair):
    target = "Том 4.1, пп. " + pair
    assert "диапазона" in address.conflict(None, [(1, 1)], target)
    assert address.addressed(target, "", "4.1")


def test_two_pages_need_two_confirmations(tmp_path):
    row, marks, _ = annotate(tmp_path, contexts=[{"before": "later location lower ground"}],
                             edit_location="стр. 1 и 2")
    assert not marks and "расхождение" in row["reason"]


def test_page_labels_do_not_turn_sheet_into_page():
    assert address.pages("лист 5, стр. 6–8") == {6, 7, 8}
    assert address.pages("Том 4.1", "Том 4.1, стр. 4 и 7", "4.1") == {4, 7}


@pytest.mark.parametrize("loc,refused", [
    ("п. 1, п. 2.4 (стр. 1)", False),
    ("п. 1, п. 2.4 (стр. 2)", False),
    ("п. 1, п. 2.4 (стр. 3)", True),
    ("п. 1, п. 2.4, стр. 1", True),
    ("п. 1, п. 2.4, стр. 1 и 2", False),
    ("п. 1, п. 3.4 (стр. 1)", True),
    ("п. 1, п. 2.4 (стр. 1 и 3)", True),
])
def test_same_phrase_and_an_initial_page(loc, refused):
    doc = Document()
    for i, heading in enumerate(("1. Начальная часть", "2.4. Сведения об участке"), 1):
        marker = doc.add_paragraph().add_run("стр. "+str(i))
        marker.bold = True
        marker.font.size = Pt(9)
        doc.add_paragraph(heading)
        doc.add_paragraph(BEFORE)
    ix = writer._Index(doc)
    assert bool(address.conflict(ix, [(2, 1), (5, 1)], loc)) is refused


@pytest.mark.parametrize("applied,labels,ok", [
    (True, ["п. 1", "п. 2.4"], True),
    (True, ["п. 1", "п. 1"], False),
    (True, ["п. 1", "п. 2.5"], False),
    (True, [], False),
    (False, ["п. 1", "п. 2.4"], False),
])
def test_one_parenthesized_page_when_word_has_two_checked_sections(tmp_path, applied, labels, ok):
    row, marks, _ = annotate(tmp_path, occurrences=2, edit_location="п. 1, п. 2.4 (стр. 1)",
                             applied=applied, place_labels=labels)
    assert marks == ([1, 2] if ok else [])
    assert (row["status"] == "аннотация") is ok
