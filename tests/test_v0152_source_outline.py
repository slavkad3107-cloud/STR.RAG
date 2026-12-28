"""Закладки берутся из того же PDF и не являются выбранными ссылками."""
from types import SimpleNamespace
import pytest
import fitz

from pmoos.output import source_outline as toc


def document(tree, changes=None):
    with fitz.open() as pdf:
        for i in range(5):
            pdf.new_page(width=130, height=155).insert_text((15, 30), str(i+1))
        if tree:
            pdf.set_toc(tree)
        for i, val in (changes or {}).items():
            ref = pdf.get_outline_xrefs()[i]
            pdf.xref_set_key(ref, "A", val)
        return pdf.tobytes()


def scan(*args):
    return toc.outline(document(*args), 5)


def test_same_title_separate_physical_pages_in_tree_order():
    d = scan([[1, "ВР", -1], [2, "Листы и виды", -1],
              [3, "Лист1", 5], [3, "Лист1", 3], [3, "Лист1", 1]])
    assert not d["bookmark_status"]
    assert d["bookmarks"] == [dict(page=n, title="Лист1", parent="ВР / Листы и виды") for n in (5, 3, 1)]


@pytest.mark.parametrize("blank", [" ", "\u200b", "\ufeff", "я"*2300])
def test_unlabelled_group_cannot_inherit_sibling(blank):
    marks = scan([[1, "Том 6.2", -1], [2, blank, -1], [3, "День", -1], [4, "Лист1", 1],
                  [3, "Ночь", -1], [4, "Лист1", 2], [2, "Иное", 3]])["bookmarks"]
    assert [(m["page"], m["parent"]) for m in marks] == [(1, "Том 6.2 / День"), (2, "Том 6.2 / Ночь"), (3, "Том 6.2")]


@pytest.mark.parametrize("action", [
    "null", "<</S/GoTo/D[null/Fit]>>", "<</S/GoTo/D/None>>", "<</S/GoTo/D[22/Fit]>>",
    "<</S/GoToR/F(Other.pdf)/D[2/Fit]>>", "<</S/URI/URI(https://example.invalid)>>",
    "<</S/Launch/F(Other.pdf)>>", "<</S/GoToE/D[0/Fit]>>",
])
def test_no_fallback_to_first_page_or_external_book(action):
    d = scan([[1, "Титул", 1], [1, "Другой файл", 3], [1, "Последний", 5]], {1: action})
    assert [(m["title"], m["page"]) for m in d["bookmarks"]] == [("Титул", 1), ("Последний", 5)]


def test_named_destination_local_and_remote():
    with fitz.open() as doc:
        for i in range(5):
            doc.new_page()
        doc.set_toc([[1, "Здесь", 1], [1, "В другой книге", 1]])
        doc.xref_set_key(doc.pdf_catalog(), "Dests", f"<</Real [{doc.page_xref(2)} 0 R /Fit]>>")
        first, second = doc.get_outline_xrefs()
        doc.xref_set_key(first, "A", "null")
        doc.xref_set_key(first, "Dest", "/Real")
        doc.xref_set_key(second, "A", "<</S/GoToR/F(Other.pdf)/D/Real>>")
        result = toc.outline(doc.tobytes(), 5)
    assert result["bookmarks"] == [dict(page=3, title="Здесь", parent="")]


def test_title_whitespace_and_script_direction_controls():
    item, = scan([[1, "Схема\t<Б>   & план\u202e", 4]])["bookmarks"]
    assert item == dict(title="Схема <Б> & план", page=4, parent="")


def test_no_toc_is_normal():
    assert scan([]) == dict(bookmarks=[], bookmark_status="")


def test_wrong_length_no_guess():
    assert toc.outline(document([[1, "Пункт", 2]]), 6)["bookmarks"] == []


@pytest.mark.parametrize("limit,amount", [("_MAX_ROWS", 2), ("_MAX_CHARS", 4), ("_MAX_NODES", 2)])
def test_bounded_tree(monkeypatch, limit, amount):
    monkeypatch.setattr(toc, limit, amount)
    d = scan([[1, "П1", 1], [1, "П2", 2], [1, "П3", 3]])
    assert d["bookmark_status"] and [item["page"] for item in d["bookmarks"]] == [1, 2]


@pytest.mark.parametrize("idx", [-1, None, False, 0.0, "0", 5, 100000])
def test_broken_target_never_becomes_a_real_title(idx):
    api = SimpleNamespace(FPDFBookmark_GetAction=lambda _: None)
    bookmark = SimpleNamespace(get_dest=lambda: SimpleNamespace(get_index=lambda: idx))
    assert toc._local(bookmark, api, 5) is None


def test_bad_marks_do_not_block_the_page(monkeypatch):
    def broken(*_):
        raise RuntimeError("сломано дерево")
    monkeypatch.setattr(toc, "_collect", broken)
    d = scan([[1, "Титул", 1]])
    assert d["bookmark_status"] and d["bookmarks"] == []


@pytest.mark.parametrize("kind", ["double", "fractional", "zero", "last", "indirect"])
def test_verify_explicit_addresses(kind):
    with fitz.open() as pdf:
        for i in range(5):
            pdf.new_page()
        pdf.set_toc([[1, "Опора", 3], [1, "Заголовок", 5]])
        mark = pdf.get_outline_xrefs()[0]
        if kind == "double":
            pdf.xref_set_key(mark, "Dest", f"[{pdf.page_xref(0)} 0 R/Fit]")
        elif kind == "indirect":
            addr = pdf.get_new_xref()
            pdf.update_object(addr, f"[{pdf.page_xref(2)} 0 R/Fit]")
            pdf.xref_set_key(mark, "A", "null")
            pdf.xref_set_key(mark, "Dest", f"{addr} 0 R")
        else:
            address = {"fractional": "1.5", "zero": "0", "last": "4"}[kind]
            pdf.xref_set_key(mark, "A", f"<</S/GoTo/D[{address}/Fit]>>")
        result = toc.outline(pdf.tobytes(), 5)
    want = {"double": [], "fractional": [], "zero": [1], "last": [5], "indirect": [3]}[kind]
    assert [row["page"] for row in result["bookmarks"]] == want + [5]


@pytest.mark.parametrize("key,expected", [("A", []), ("B", []), ("C", [3]), ("D", [1])])
def test_named_destination_must_also_use_a_whole_page(key, expected):
    with fitz.open() as pdf:
        for i in range(5):
            pdf.new_page()
        pdf.set_toc([[1, "Том", 1]])
        tree = ("<< /Dests << /Names [(A) [1.5 /Fit] (B) << /D [2.4 /Fit] >> "
                f"(C) [{pdf.page_xref(2)} 0 R /Fit] (D) << /D [{pdf.page_xref(0)} 0 R /Fit] >>] >> >>")
        pdf.xref_set_key(pdf.pdf_catalog(), "Names", tree)
        mark, = pdf.get_outline_xrefs()
        pdf.xref_set_key(mark, "A", "null")
        pdf.xref_set_key(mark, "Dest", f"({key})")
        result = toc.outline(pdf.tobytes(), 5)
    assert [row["page"] for row in result["bookmarks"]] == expected
