"""Проверочная замена в копии PDF. Исходные документы и сеть не нужны."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from pmoos.output import pdf_reference as pr
from pmoos.output import returned_docx as rd

fitz = pytest.importorskip("fitz")
ui = runpy.run_path(str(Path(__file__).with_name("test_v065_return_ui.py")))["run"]


@pytest.mark.parametrize("dash", ["-", "–", "\u00ad"])
def test_previously_corrected_numbers_still_require_the_plural(dash):
    fixture = runpy.run_path(str(Path(__file__).with_name("test_v095_table_reference.py")))
    lines = fixture["LINES"].copy()
    lines[6] = "ны в таблице 7.9" + dash + "7.10."
    assert fixture["hint"](lines)["after"] == fixture["NEW"]
    lines[6] = lines[6].replace("таблице", "таблицах")
    assert not fixture["hint"](lines)


def _sample():
    try:
        path = str(pr._font_path())
    except ValueError:
        pytest.skip("Для отрисовки образца нужен штатный шрифт Windows")
    with fitz.open() as doc:
        page = doc.new_page(width=540, height=720)
        font = fitz.Font(fontfile=path)
        page.insert_font(fontname="T1", fontfile=path)
        resource = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(page.xref, "Resources", doc.xref_object(resource))
        doc.xref_set_key(page.get_fonts()[0][0], "BaseFont", "/TimesNewRomanPSMT")

        def line(s, y, x=50):
            codes = "".join("%04X" % font.has_glyph(ord(c)) for c in s)
            return f"q\n0 0 540 720 re\nW* n\nBT\n/T1 12 Tf\n{x} {y} Td\n<{codes}>Tj\nET\nQ\n"

        prev = "Шум машин. Результаты вычислений представле-"
        old = "ны в таблице 8.16-8.12."
        new = "ны в таблицах 8.16–8.18."
        data = line("Лист 12", 674) + line(prev, 630) + line(old, 616)
        captions = [dict(number="8.16", title="Результаты вычислений", page=1),
                    dict(number="8.17", title="Иная работа", page=1),
                    dict(number="8.18", title="Грунт", page=1),
                    dict(number="8.19", title="Допустимые уровни", page=1)]
        for k, item in enumerate(captions):
            data += line("Таблица " + item["number"] + ". " + item["title"], 589-k*22)
        ref = doc.get_new_xref()
        doc.update_object(ref, "<<>>")
        doc.update_stream(ref, data.encode())
        page.set_contents(ref)
        doc.new_page().insert_text((32, 54), "same")
        doc.set_toc([[1, "Раздел", 1], [1, "Следующий", 2]])
        return doc.tobytes(), dict(page=1, sheet=12, point="8.5", text=old, after=new, prev=prev,
                                    phrase="в таблице 8.16-8.12", replacement="в таблицах 8.16–8.18",
                                    captions=captions[:-1], following=captions[-1])


def test_edit_retains_reading_order_and_other_pages(tmp_path):
    raw, hint = _sample()
    src, dst = tmp_path / "Исходник.pdf", tmp_path / "Проверка.pdf"
    src.write_bytes(raw)
    proof = pr.create(src, sha256(raw).hexdigest(), hint, dst)
    assert proof["source_sha256"] == sha256(raw).hexdigest()
    assert proof["sha256"] == sha256(dst.read_bytes()).hexdigest() and src.read_bytes() == raw
    assert proof["page"] == 1 and proof["pages"] == 2 and proof["font_size"] == 12
    assert proof["before_image"].startswith("data:image/png;base64,")
    assert proof["before_image"] != proof["after_image"]
    with fitz.open(src) as old, fitz.open(dst) as new:
        assert old.get_toc() == new.get_toc() and old[1].read_contents() == new[1].read_contents()
        text = lambda p: " ".join(w[-1] for w in pr._words(p))
        assert text(new[0]) == text(old[0]).replace(hint["text"], hint["after"])
        assert "представле- ны в таблицах 8.16–8.18. Таблица" in text(new[0])


@pytest.mark.parametrize("kind", ["shared", "form", "signature", "annotation", "rotation", "crop",
                                  "stamp", "next_title", "last_title", "following", "prev",
                                  "old", "new", "outside", "invisible", "strike", "clip", "wrong_size",
                                  "covered_number", "covered_sheet", "oc", "orphan_widget"])
def test_does_not_issue_unverified_copy(kind):
    raw, h = _sample()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        ref, = page.get_contents()
        data = page.read_contents()
        if kind == "shared":
            doc[1].set_contents(ref)
        elif kind == "signature":
            doc.xref_set_key(doc.pdf_catalog(), "Perms", "<< /DocMDP 1 0 R >>")
        elif kind == "form":
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "<</SigFlags 3 /Fields []>>")
        elif kind == "annotation":
            page.add_text_annot((40, 100), "Проверка")
        elif kind == "rotation":
            page.set_rotation(90)
        elif kind == "crop":
            page.set_cropbox(fitz.Rect(1, 0, 539, 720))
        elif kind == "stamp":
            h["sheet"] += 1
        elif kind == "next_title":
            h["captions"][1]["number"] = "8.20"
        elif kind == "last_title":
            h["captions"][2]["title"] = "Другая техника"
        elif kind == "following":
            h["following"]["page"] = 2
        elif kind == "prev":
            h["prev"] = h["prev"].replace("представле-", "представлд-")
        elif kind == "old":
            h["text"] = h["after"]
        elif kind == "new":
            h["after"] = "Без диапазона"
        elif kind == "outside":
            data += b"\nq 0 G 1 w 172 613 m 172 630 l S Q"
        elif kind == "invisible":
            data += b"\nq 1 g 112 608 45 21 re f Q"
        elif kind == "strike":
            data += b"\nq 1 G 15 w 115 620 m 170 620 l S Q"
        elif kind == "covered_number":
            data += b"\nq 1 g 98 559 18 21 re f Q"
        elif kind == "covered_sheet":
            data += b"\nq 1 g 76 669 15 14 re f Q"
        elif kind == "oc":
            layer = doc.add_ocg("Другой вариант", on=False)
            doc.xref_set_key(page.xref, "Resources/Properties", f"<< /Hidden {layer} 0 R >>")
        elif kind == "orphan_widget":
            w = fitz.Widget()
            w.field_type = fitz.PDF_WIDGET_TYPE_SIGNATURE
            w.field_name = "Подпись"
            w.rect = fitz.Rect(50, 20, 130, 48)
            doc[1].add_widget(w)
            doc.xref_set_key(doc.pdf_catalog(), "AcroForm", "null")
        elif kind == "clip":
            data = data.replace(b"540 720 re", b"144 720 re")
        elif kind == "wrong_size":
            data = data.replace(b"12 Tf", b"6 Tf")
        doc.update_stream(ref, data)
        with pytest.raises(ValueError):
            pr.build(doc.tobytes(), h)


def test_wrong_digest_prevents_worker(tmp_path, monkeypatch):
    file = tmp_path / "Исходник.pdf"
    file.write_bytes(b"old")
    monkeypatch.setattr(pr.subprocess, "run", lambda *a, **k: pytest.fail("Запуск при другой редакции"))
    with pytest.raises(ValueError):
        pr.create(file, sha256(b"new").hexdigest(), {}, tmp_path / "out.pdf")
    assert list(tmp_path.iterdir()) == [file]


@pytest.mark.parametrize("issue", ["timeout", "wrong_result", "missing", "no_marker"])
def test_failed_worker_does_not_confirm_a_copy(tmp_path, monkeypatch, issue):
    source, staged = tmp_path / "orig.pdf", tmp_path / "out.pdf"
    source.write_bytes(b"original")
    digest = sha256(source.read_bytes()).hexdigest()
    hint = dict(page=3, phrase="было", replacement="стало")
    monkeypatch.setenv("PROVIDER_API_KEY", "example")

    def worker(command, **kw):
        assert "PROVIDER_API_KEY" not in kw["env"] and str(source) not in command
        if issue == "timeout":
            raise pr.subprocess.TimeoutExpired(command, 60)
        if issue == "no_marker":
            return SimpleNamespace(stdout=b"{}")
        if issue == "wrong_result":
            staged.write_bytes(b"other")
        image = "data:image/png;base64,AA=="
        r = dict(hint, source_sha256=digest, sha256="0"*64, before_image=image, after_image=image)
        return SimpleNamespace(stdout=pr._MARKER + json.dumps(r).encode())

    monkeypatch.setattr(pr.subprocess, "run", worker)
    with pytest.raises(ValueError):
        pr.create(source, digest, hint, staged)


@pytest.mark.parametrize("kind", ["no_target", "no_pdf", "no_sha", "no_sheet", "wrong_target",
                                  "stale", "source_changed", "output_changed", "ok"])
def test_only_confirmed_target_and_edition(tmp_path, monkeypatch, kind):
    source, pdf = tmp_path / "Том.docx", tmp_path / "Том.pdf"
    source.write_bytes(b"word")
    pdf.write_bytes(b"pdf")
    site = dict(index=2, place="Абзац 3", before="Было", after="Стало")
    hint = dict(index=2, place="Абзац 3", text="Было", after="Стало", page=2, sheet=1, point="5.9")
    row = dict(number="7", mode="manual", target=site)
    vol = dict(volume=source.name, rows=[row])
    rep = dict(source_keys={pdf.name: rd._file_key(pdf)})
    req = dict(row_index=0, number="7")
    monkeypatch.setattr(rd, "_pdf_path", lambda *a: None if kind == "no_pdf" else pdf)
    monkeypatch.setattr(rd, "_choose", lambda *a: {"reference": hint})
    monkeypatch.setattr(rd, "project_paths", lambda *a: dict(root=tmp_path))
    if kind == "no_target":
        del row["target"]
    if kind == "no_sha":
        rep["source_keys"].clear()
    if kind == "wrong_target":
        site["index"] += 1
    if kind == "no_sheet":
        hint["sheet"] = 0

    def worker(original, digest, proposal, dst):
        dst.write_bytes(b"separate")
        if kind == "source_changed":
            pdf.write_bytes(b"updated")
        return {"sha256": rd._file_key(dst) if kind != "output_changed" else "0"*64}

    def context(*a):
        if kind == "stale":
            raise ValueError(rd.CHANGED)
        return rep, vol, None

    monkeypatch.setattr(pr, "create", worker)
    monkeypatch.setattr(rd, "_context", context)
    if kind != "ok":
        with pytest.raises(ValueError):
            rd._reference_pdf("Тест", req, rep, vol, source)
        assert not list((tmp_path / "Проверка PDF").glob("*"))
    else:
        path = Path(rd._reference_pdf("Тест", req, rep, vol, source)["path"])
        assert path.parent == tmp_path / "Проверка PDF" and path.read_bytes() == b"separate"
    assert source.read_bytes() == b"word" and "comparison" not in row


@pytest.mark.parametrize("kind", ["ok", "wrong_sha", "other_phrase", "same_pdf", "no_image"])
def test_ui_displays_only_the_selected_pdf(tmp_path, kind):
    result = ui(tmp_path, "const kind=" + json.dumps(kind) + ";\n" + """
    const rep=report(), key="a".repeat(64), image="data:image/png;base64,AA==";
    rep.source_keys={"Том 6.1.pdf":key};
    const r=rep.volumes[1].rows[0];
    r.remark="Уточнить нумерацию таблиц.";
    const phrase="в таблице 8.16-8.12", replacement="в таблицах 8.16–8.18";
    r.target={index:4,place:"Абзац 5",before:"ны "+phrase+".",after:"ны "+replacement+"."};
    _replies.corr_return=(url,opt)=>{
      sent.push(JSON.parse(opt.body));
      return {path:"copy.pdf",source_sha256:kind==="wrong_sha"?"x":key,sha256:kind==="same_pdf"?key:"b".repeat(64),
        page:9,pages:50,sheet:8,point:"8.5",before_image:image,after_image:kind==="no_image"?"":image,
        phrase:kind==="other_phrase"?"Чужое место":phrase,replacement};
    };
    show(rep);inspectChange(1,0);await field("pdfTrial").onclick();await tick();
    out.shown=!field("pdfTrialView").hidden;out.opened=opened;out.sent=sent;
    out.status=field("pdfTrialStatus").textContent;
    if(out.shown)await field("pdfTrialOpen").onclick();
    """)
    req, = result["sent"]
    assert req["action"] == "reference_pdf" and req["number"] == "1.2" and req["revision"] == "задание 1"
    assert "path" not in req and "after" not in req
    assert result["shown"] == (kind == "ok")
    if result["shown"]:
        assert result["opened"] == ["copy.pdf"] and "лист 8" in result["status"]
    else:
        assert not result["opened"]
