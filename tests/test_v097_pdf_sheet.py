"""Повторное открытие проверочной копии, координаты и соответствие целому листу."""
import base64
from copy import deepcopy
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import runpy

import pytest
from PIL import Image, ImageChops

from pmoos.output import pdf_reference as pr

old = runpy.run_path(str(Path(__file__).with_name("test_v096_pdf_reference.py")))


def _pdf(second, first=b"<"+b"1"*32+b">"):
    return (b"%PDF-1.7\n12 0 obj\n<</Type/XRef/Info 2 0 R/Root 1 0 R/ID[" + first + second
            + b"]/Size 13/W[1 4 1]/Length 0>>\nstream\nendstream\nendobj\n\nstartxref\n9\n%%EOF\n")


_HEX = b"<"+b"2"*32+b">"


@pytest.mark.parametrize("second", [
    b"<"+b"A"*32+b">", b"(0123456789ABCDEF)", rb"(\366XIcy_\365\017zS!8g\001Qp)",
    rb"(\(\)\\\n\033\001\005\01212345678)", b"("+rb"\377"*16+b")"
])
def test_both_encodings_of_revision_id(tmp_path, second):
    a, b = _pdf(_HEX), _pdf(second)
    assert a != b and pr._same_copy(a, b) and pr._same_copy(b, a)
    path, sample = tmp_path/"том · 0123456789ab.pdf", tmp_path/"новый.pdf"
    sample.write_bytes(a)
    path.write_bytes(b)
    assert pr.existing_copy(tmp_path, "том · ", sample) == (path, sha256(b).hexdigest())
    assert path.read_bytes() == b


@pytest.mark.parametrize("change", ["first", "invalid", "early", "other", "junk", "short",
                                    "new_key", "number", "garbage", "too_many", "delim"])
def test_match_requires_exactly_one_allowed_field(change):
    source = _pdf(_HEX)
    altered = {
        "first": _pdf(_HEX, b"<"+b"3"*32+b">"),
        "invalid": _pdf(b"<"+b"z"*32+b">"),
        "early": source.replace(b"/Info", b"/Else"),
        "other": source.replace(b"%PDF-1.7", b"%PDF-1.5"),
        "junk": source+b"\n",
        "short": _pdf(b"(abcd)"),
        "new_key": _pdf(b"(0123456789ABCDEF)/Other 1"),
        "number": source.replace(b"\n9\n", b"\n8\n"),
        "garbage": _pdf(b"(0123456789ABCDEF"),
        "too_many": _pdf(b"(0123456789ABCDEFG)"),
        "delim": _pdf(b"(01234567)(ABCDEF)"),
    }[change]
    assert not pr._same_copy(source, altered)


def test_other_editions_and_names_are_left_alone(tmp_path):
    original = _pdf(_HEX)
    files = {"другой · 123456abcdef.pdf": original, "том · заметка.pdf": original,
             "том · 123456abcdef.pdf": original+b"annotation", "sample": original}
    for name, raw in files.items():
        (tmp_path/name).write_bytes(raw)
    (tmp_path/"том · 333333333333.pdf").mkdir()
    assert pr.existing_copy(tmp_path, "том · ", tmp_path/"sample") is None
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()} == files


@pytest.fixture(scope="module")
def images():
    raw, hint = old["_sample"]()
    data, proof = pr.build(raw, hint)
    return raw, data, hint, proof


def test_recorded_box_is_exact_difference(images):
    raw, data, hint, proof = images
    a, b = [pr._render(x, hint["page"]) for x in (raw, data)]
    assert list(a.size) == list(b.size) == proof["page_size"]
    assert list(ImageChops.difference(a, b).getbbox()) == proof["changed"]
    assert pr._check_images(proof) == [pr._pixels(a), pr._pixels(b)]


@pytest.mark.parametrize("case", ["swap", "wrong_volume", "pages", "page", "key", "crop", "size",
                                  "box", "base64", "reused", "approval", "sheet", "same", "other"])
def test_wrong_sheets_never_confirmed(images, tmp_path, case):
    raw, data, hint, record = images
    src, dst = tmp_path/"source.pdf", tmp_path/"proof.pdf"
    src.write_bytes(raw)
    dst.write_bytes(data)
    q = deepcopy(record)
    if case == "swap":
        for key in ("page", "image"):
            a, b = "before_"+key, "after_"+key
            q[a], q[b] = q[b], q[a]
    if case == "wrong_volume":
        # На чужом листе изменена та же строка. Обе картинки и рамка согласованы.
        for key in ("before_page", "after_page"):
            head, body = q[key].split(",", 1)
            img = Image.open(io.BytesIO(base64.b64decode(body)))
            img.putpixel((1, 1), (1, 2, 3))
            out = io.BytesIO()
            img.save(out, format="PNG")
            q[key] = head+","+base64.b64encode(out.getvalue()).decode()
        assert pr._check_images(q) != pr._check_images(record)
    if case == "pages":
        q["pages"] += 1
    if case == "page":
        q["page"] = True
    if case == "key":
        q["sha256"] = q["source_sha256"]
    if case == "crop":
        q["crop"][0] += 1
    if case == "size":
        q["page_size"][0] += 1
    if case == "box":
        q["changed"][3] += 1
    if case == "base64":
        q["after_page"] = "data:image/png;base64,abc"
    if case == "reused":
        q["reused"] = "false"
    if case == "approval":
        q["accepted"] = True
    if case == "sheet":
        q["sheet"] += 1
    if case == "same":
        q["after_image"] = q["before_image"]
    if case == "other":
        src.write_bytes(data)
    with pytest.raises(ValueError, match="[А-Яа-я]"):
        pr._check_transfer(q, hint, dst, sha256(raw).hexdigest(), source=src)
    assert dst.read_bytes() == data


@pytest.mark.parametrize("case", ["current", "changed", "missing", "folder", "folder_changed", "word"])
def test_check_again_when_opened(tmp_path, monkeypatch, case):
    from app.gui import server
    from pmoos import paths
    monkeypatch.setattr(paths, "data_root", lambda: tmp_path)
    opened = []
    monkeypatch.setattr(os, "startfile", opened.append, raising=False)
    path = tmp_path/("копия.docx" if case == "word" else "копия.pdf")
    if case != "missing":
        path.write_bytes(b"edited" if "changed" in case else b"saved")
    req = dict(path=str(path), folder="folder" in case, expected_pdf=sha256(b"saved").hexdigest())
    if case in {"current", "folder"}:
        server.api_open(None, req)
        assert opened == [path.parent if req["folder"] else path]
    else:
        with pytest.raises(ValueError, match="Копия PDF"):
            server.api_open(None, req)
        assert not opened


@pytest.mark.parametrize("case", ["ok", "stale", "late", "crop", "size", "frame", "image",
                                  "hash", "sheet", "point", "reused", "load", "same"])
def test_review_controls(tmp_path, case):
    state = old["ui"](tmp_path, "const kind="+json.dumps(case)+";\n"+"""
    const rep=report(), key="a".repeat(64), png="data:image/png;base64,";
    const phrase="в таблице 8.16-8.12",replacement="в таблицах 8.16–8.18";
    const r=rep.volumes[1].rows[0];
    rep.source_keys={"Том 6.1.pdf":key};r.remark="Уточнить нумерацию таблиц.";
    r.target={index:4,place:"Абзац 5",before:"ны "+phrase+".",after:"ны "+replacement+"."};
    const reply={path:"copy.pdf",source_sha256:key,sha256:"b".repeat(64),point:"8.5",sheet:8,
      page:9,pages:50,phrase,replacement,reused:true,page_size:[1000,1500],changed:[150,450,250,480],
      crop:[100,400,700,600],before_image:png+"AAAA",after_image:png+"AQAA",
      before_page:png+"AQAB",after_page:png+"AQAC"};
    if(kind==="crop")reply.crop[1]=490;
    if(kind==="size")reply.page_size[1]=null;
    if(kind==="frame")reply.changed[0]=-1;
    if(kind==="image")delete reply.before_page;
    if(kind==="hash")reply.sha256="x";
    if(kind==="point")reply.point=null;
    if(kind==="sheet")reply.sheet="false";
    if(kind==="reused")reply.reused="false";
    if(kind==="same")reply.before_page=reply.after_page;
    _replies.corr_return=()=>reply;
    let fail;
    openPath=(path,folder,error,expected)=>{fail=error;out.open=[path,folder,expected];};
    show(rep);inspectChange(1,0);await field("pdfTrial").onclick();await tick();
    out.shown=!field("pdfTrialView").hidden;
    if(out.shown){
      const img=field("pdfPageImage");out.after=img.src;
      out.box=field("pdfPageBox").style;
      field("pdfPageBefore").onclick();out.before=img.src;
      field("pdfPageZoom").onclick();out.zoom=field("pdfPageCanvas").style.width;
      field("pdfPageMark").onclick();out.hidden=field("pdfPageBox").hidden;
      field("pdfPageAfter").onclick();
      field("pdfTrialOpen").onclick();
      if(kind==="load")img.onerror();
      if(kind==="stale")fail(new Error("Копия изменилась"));
      if(kind==="late"){
        field("pdfTrialBack").onclick();
        await field("pdfTrial").onclick();await tick();
        fail(new Error("Старое сообщение"));
      }
      out.visible=!field("pdfTrialView").hidden;
      out.status=field("pdfTrialStatus").textContent;
    }
    """)
    assert state["shown"] == (case in {"ok", "late", "stale", "load"})
    if state["shown"]:
        assert state["after"].endswith("AQAC") and state["before"].endswith("AQAB")
        assert state["open"] == ["copy.pdf", False, "b"*64]
        assert "1000px" in state["zoom"] and state["hidden"]
        assert state["box"]["left"] == "15%" and state["box"]["top"] == "30%"
        assert state["visible"] == (case in {"ok", "late"})
        if state["visible"]:
            assert "сверена сохранённая" in state["status"]
