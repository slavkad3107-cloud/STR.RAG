"""Регрессии на границе запроса и внутри фрагмента распознанного Word."""
from http.client import HTTPMessage
import io
import json
from pathlib import Path
import zipfile

from docx import Document
from docx.oxml import OxmlElement
from lxml import etree
import pytest

from app.gui import server
from pmoos.output import docx_compare as compare
from pmoos.output import returned_docx as returned


def handler(monkeypatch, name, raw, length, *, fail=None):
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    h = object.__new__(server.Handler)
    h.headers = HTTPMessage()
    h.headers["Host"] = "127.0.0.1"
    if length is not None:
        h.headers["Content-Length"] = str(length)
    h.path = "/api/" + name + "?project=test"
    h.codes, h.errors, h.calls = [], [], []
    h.send_response = h.codes.append
    h.send_header = lambda *a: None
    h.end_headers = lambda: None
    h.log_message = lambda *a: None
    h.rfile = io.BytesIO(raw)
    h.wfile = io.BytesIO()
    monkeypatch.setattr(server, "_log_api_error", lambda *a: h.errors.append(a))
    monkeypatch.setattr(server, "_log_api_ok", lambda *a: None)

    def perform(q, data):
        h.calls.append(data)
        if fail:
            raise fail
        return {"ok": True}

    routes = server.ROUTES_RAW if name in server.ROUTES_RAW else server.ROUTES_JSON
    monkeypatch.setitem(routes, name, perform)
    return h


@pytest.mark.parametrize("route", ["answer_edit", "answer_input", "decide", "upload", "remarks_upload",
                                   "corr_upload", "project_import", "remarks_review", "uprza_import"])
def test_truncated_request_never_reaches_operation(monkeypatch, route):
    raw = b'{"ok":true}'
    h = handler(monkeypatch, route, raw, len(raw)+1)
    h._route("POST")
    assert h.codes == [400] and not h.calls and not h.errors
    assert "прервана" in json.loads(h.wfile.getvalue())["error"]


@pytest.mark.parametrize("length", ["-1", "3,2", "+2", "2.0", "xyz", "9"*50])
def test_bad_length(monkeypatch, length):
    h = handler(monkeypatch, "answer_edit", b"{}", length)
    h._route("POST")
    assert h.codes == [400] and not h.calls


@pytest.mark.parametrize("at", ["in", "headers", "body"])
@pytest.mark.parametrize("err", [ConnectionAbortedError, ConnectionResetError, BrokenPipeError, TimeoutError])
def test_closed_connection(monkeypatch, at, err):
    h = handler(monkeypatch, "answer_edit", b"{}", 2)

    def lost(*a):
        raise err()

    if at == "in":
        h.rfile.read = lost
    elif at == "headers":
        h.end_headers = lost
    else:
        h.wfile.write = lost
    h._route("POST")
    assert h.close_connection and not h.errors
    assert h.calls == ([] if at == "in" else [{}])
    assert h.codes == ([] if at == "in" else [200])


def test_failure_inside_save_still_reported(monkeypatch):
    h = handler(monkeypatch, "answer_edit", b"{}", 2, fail=ConnectionResetError("внутренний сбой"))
    h._route("POST")
    assert h.codes == [500] and len(h.errors) == 1 and len(h.calls) == 1


def test_empty_page_request_and_complete_json(monkeypatch):
    for name, raw, expected in (("source_page", b"", b""), ("answer_edit", b'{"x":1}', {"x":1})):
        h = handler(monkeypatch, name, raw, len(raw))
        h._route("POST")
        assert h.codes == [200] and h.calls == [expected]


LEFT = "Результаты вычислений представле"
RIGHT = "ны в таблице 3.33-3.27."
FIXED = "ны в таблицах 3.33–3.35."
W = compare._W


def word(tmp, *, left=LEFT, right=RIGHT, tag="softHyphen", cell=False):
    doc = Document()
    doc.add_paragraph("Сведения о работе техники")
    p = doc.add_table(rows=1, cols=1).cell(0,0).paragraphs[0] if cell else doc.add_paragraph()
    run = p.add_run(left)
    run.bold = True
    if tag:
        run._r.append(OxmlElement("w:"+tag))
    run.add_text(right)
    p.add_run(" Проверено.").italic = True
    doc.add_paragraph("Следующая таблица и примечание")
    doc.save(tmp)
    return p._p


def plan():
    return [dict(number="5", mode="manual", _target_index=1,
                 was=LEFT+RIGHT+" Проверено.", shall=LEFT+FIXED+" Проверено.")]


@pytest.mark.parametrize("cell", [False, True])
@pytest.mark.parametrize("marked", [False, True])
def test_manual_change_after_discretionary_hyphen(tmp_path, cell, marked):
    src, dst = tmp_path/"src.docx", tmp_path/"dest.docx"
    word(src, cell=cell)
    returned._draft(src, dst, plan(), marked=marked)
    assert compare.compare_docx(src, dst, plan())["rows"][0]["match"]
    with zipfile.ZipFile(src) as orig, zipfile.ZipFile(dst) as copy:
        assert [f for f in orig.namelist() if orig.read(f)!=copy.read(f)] == ["word/document.xml"]
        tree = etree.fromstring(copy.read("word/document.xml"))
        mark, = tree.iter(W+"softHyphen")
        assert mark.getprevious().text == LEFT
        assert mark.getnext().text == FIXED
        assert list(tree.iter(W+"i"))
        assert [t.text for t in tree.iter(W+"t")][-2:] == [" Проверено.", "Следующая таблица и примечание"]


@pytest.mark.parametrize("tag", ["br", "tab", "fldChar", "noBreakHyphen", "drawing"])
def test_other_controls_blocked(tmp_path, tag):
    para = word(tmp_path/"src.docx", tag=tag)
    row = plan()[0]
    assert returned._edit_span(para, row["was"], row["shall"]) is None


@pytest.mark.parametrize("left,right,new", [
    ("Перено","с текста","сим текста"), ("Перено","с текста","ска текста"),
    ("Расход 1","2 м³ до","2 м³ после"), ("Лист ","а с подписью","а с номером"),
    ("Исхо","дник","дники"), ("Результат","ы.","ы, повтор.")
])
def test_cannot_change_split_word_or_number(tmp_path,left,right,new):
    para = word(tmp_path/"src.docx",left=left,right=right)
    assert returned._edit_span(para, left+right+" Проверено.", left+new+" Проверено.") is None


def test_reject_removed_or_moved_soft_hyphen(tmp_path):
    src, dst = tmp_path/"src.docx", tmp_path/"dst.docx"
    word(src)
    word(dst, right=FIXED, tag="")
    assert not compare.compare_docx(src, dst, plan())["rows"][0]["match"]
    word(dst, left=LEFT[:-1], right=LEFT[-1]+FIXED)
    assert not compare.compare_docx(src, dst, plan())["rows"][0]["match"]
    word(dst, right=FIXED)
    row = plan()[0]
    row.pop("_target_index")
    assert not compare.compare_docx(src, dst, [row])["rows"][0]["match"]



@pytest.mark.parametrize("kind", ["color", "w", "vertAlign", "math", "space", "heading"])
def test_changed_properties_or_context_of_manual_place(tmp_path, kind):
    src, dst = tmp_path/"src.docx", tmp_path/"dst.docx"
    word(src)
    word(dst, right=FIXED)
    d = Document(dst)
    p = d.paragraphs[1]
    if kind == "math":
        el = OxmlElement("m:oMath")
        v = OxmlElement("m:t")
        v.text = "x=23"
        el.append(v)
        p._p.append(el)
    elif kind == "heading":
        d.paragraphs[0].text = "Перечень источников"
    elif kind == "space":
        del p.runs[-1]._r.find(W+"t").attrib["{http://www.w3.org/XML/1998/namespace}space"]
    else:
        prop = OxmlElement("w:" + kind)
        prop.set(W+"val", {"color": "FFFFFF", "w": "1", "vertAlign": "superscript"}[kind])
        p.runs[0]._r.get_or_add_rPr().append(prop)
    d.save(dst)
    assert not compare.compare_docx(src, dst, plan())["rows"][0]["match"]


@pytest.mark.parametrize("prefix", ["12", "23-", "_"])
def test_no_soft_break_in_code(prefix):
    assert not compare.soft_prefix_unchanged(len(prefix)+2, prefix+"Объект до", prefix+"Объект после")


def test_offline_libraries(tmp_path):
    import hashlib
    from scripts.start_checked import checked_unpack, wheel_archive

    kit = tmp_path/"Запуск"
    kit.mkdir()
    folder = tmp_path/"Библиотеки"
    folder.mkdir()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("lib.whl", b"sample")
    digest = hashlib.sha256(buf.getvalue()).hexdigest()
    with pytest.raises(ValueError, match="Библиотеки"):
        wheel_archive(kit, digest)
    with pytest.raises(ValueError, match="запись"):
        wheel_archive(kit, "../" + digest)
    shared = folder/(digest+".zip")
    shared.write_bytes(buf.getvalue())
    assert wheel_archive(kit, digest) == shared
    checked_unpack(shared, digest, tmp_path/"unpacked")
    assert (tmp_path/"unpacked"/"lib.whl").read_bytes() == b"sample"
    legacy = kit/"Библиотеки_Python311_Win64.zip"
    legacy.write_bytes(b"wrong")
    assert wheel_archive(kit, digest) == legacy
    with pytest.raises(ValueError, match="описью"):
        checked_unpack(wheel_archive(kit, digest), digest, tmp_path/"bad")
    assert not (tmp_path/"bad").exists()
