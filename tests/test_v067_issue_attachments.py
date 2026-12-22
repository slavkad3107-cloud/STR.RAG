"""Полный цикл приложений и первоисточников на вымышленных документах."""
from io import BytesIO
from pathlib import Path
import hashlib
import json
import zipfile

from docx import Document
from openpyxl import Workbook, load_workbook
import pytest

from app.gui import server
from pmoos.output import issue_package as pack, issue_attachments as att
from test_v066_issue_package import Object


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))


def blob(ext="docx", text="Сведения о точке наблюдения."):
    file = BytesIO()
    if ext == "docx":
        doc = Document()
        doc.add_paragraph(text)
        doc.save(file)
    elif ext == "xlsx":
        book = Workbook()
        book.active["A1"] = text
        book.save(file)
    elif ext == "pdf":
        import fitz
        with fitz.open() as pdf:
            page = pdf.new_page()
            page.insert_text((70, 70), "Study")
            pdf.save(file)
    else:
        from PIL import Image
        Image.new("RGB", (44, 44), "blue").save(file, format="PNG" if ext == "png" else "JPEG")
    return file.getvalue()


class Flow(Object):
    def __init__(self, titles=None, **kw):
        super().__init__(attachments=titles or ["Протокол измерений"], requires_docs=True, **kw)
        self.change()

    def upload(self, view, data=None, name="Протокол.docx", pos=0, **kw):
        args = dict(project=self.name, revision=view["revision"], name=name, number="7",
                    slot=view["answers"][0]["attachments"][pos]["slot"])
        return server.api_corr_attachment(dict(args, **kw), data if data is not None else blob())

    def act(self, action, view, pos=0, **kw):
        args = dict(number="7", slot=view["answers"][0]["attachments"][pos]["slot"],
                    comment="Проверено содержание и назначение")
        return self.call("attachment_" + action, view, **dict(args, **kw))

    def prepared(self):
        return self.act("accept", self.upload(self.call()))

    def stored(self):
        return next((self.root / att.VAULT).glob("*.docx"))


def test_separate_preview_accept_issue_and_revoke():
    f = Flow()
    previous = f.paths["answers"].read_bytes()
    initial = f.call()
    assert not initial["blocked"] and not initial["ready"]
    a = initial["answers"][0]
    assert a["sources"][0]["verified"] and not a["eligible"]
    assert a["attachments"][0]["title"] == "Протокол измерений"
    payload = blob()
    uploaded = f.upload(initial, payload, name="=Протокол.docx")
    entry = uploaded["answers"][0]["attachments"][0]
    assert entry["available"] and not entry["verified"] and not entry["filename"]
    assert entry["sha256"] == hashlib.sha256(payload).hexdigest()
    preview = Path(f.act("open", uploaded)["path"])
    assert preview.read_bytes() == payload and preview != f.stored()
    preview.write_bytes(b"edited")
    second = Path(f.act("open", uploaded)["path"])
    assert second != preview and second.read_bytes() == payload and f.stored().read_bytes() == payload
    with pytest.raises(ValueError):
        f.act("accept", uploaded, comment="  ")
    accepted = f.act("accept", uploaded, comment="=A1")
    assert accepted["answers"][0]["eligible"] and not accepted["ready"]
    ready = f.approve()
    assert ready["ready"]
    saved = f.call("build", ready)
    folder = f.root / saved["history"][0]["label"]
    target = saved["answers"][0]["attachments"][0]["filename"]
    assert target.startswith("Приложения/") and (folder / pack.DOCS / target).read_bytes() == payload
    with zipfile.ZipFile(folder / pack.ARCHIVE) as z:
        assert len(z.namelist()) == 6 and z.read(target) == payload
        assert "Условия.docx" not in z.namelist() and pack.CONTROL not in z.namelist()
    doc = Document(next((folder / pack.DOCS).glob("Ответы*.docx")))
    assert target in "\n".join(c.text for t in doc.tables for c in t._cells)
    book = load_workbook(folder / pack.CONTROL)
    assert book["Приложения"]["D2"].value == "=Протокол.docx"
    assert book["Приложения"]["E2"].value == target
    assert book["Приложения"]["G2"].data_type == "s" and book["Приложения"]["G2"].value == "=A1"
    assert book["Первоисточники"]["E2"].value == f.after
    book.close()
    with pytest.raises(ValueError):
        f.act("revoke", saved, comment="")
    revoked = f.act("revoke", saved)
    assert not revoked["ready"] and not revoked["answers"][0]["complete"]
    assert revoked["history"][0]["available"] and revoked["history"][0]["warning"]
    working = f.call("build", revoked)
    work = f.root / working["history"][0]["label"]
    assert not (work / pack.DOCS / att.FOLDER).exists() and not (work / pack.ARCHIVE).exists()
    reaccepted = f.act("accept", working, comment="=A1")
    assert not reaccepted["ready"] and reaccepted["answers"][0]["eligible"]
    assert f.paths["answers"].read_bytes() == previous


@pytest.mark.parametrize("ext", ["pdf", "docx", "xlsx", "png", "jpg", "jpeg"])
def test_checked_file_formats(ext):
    payload = blob(ext)
    att.validate(payload, f"Акт.{ext.upper()}")
    with pytest.raises(ValueError):
        att.validate(payload[:16], "Акт." + ext)


@pytest.mark.parametrize("name", ["../x.docx", r"..\x.docx", "c:x.docx", "Замена.exe",
                                 "Акт.docm", "~$временный.docx", "вредный\u202eтест.docx", "x.pdf", "x.png"])
def test_file_name_and_contents_checked(name):
    with pytest.raises(ValueError):
        att.validate(blob(), name)


def test_wrong_mime_size_encrypted_and_duplicate_records():
    for value in (0, -1, att.MAX_BYTES+1):
        with pytest.raises(ValueError):
            att.check_size(value)
    with pytest.raises(ValueError):
        att.validate(blob("xlsx"), "Том.docx")
    data = BytesIO()
    with zipfile.ZipFile(data, "w") as z, zipfile.ZipFile(BytesIO(blob())) as src:
        for name in src.namelist():
            z.writestr(name, src.read(name))
        z.writestr("word/vbaProject.bin", b"test")
    with pytest.raises(ValueError):
        att.validate(data.getvalue(), "Акт.docx")
    import fitz
    with fitz.open(stream=blob("pdf"), filetype="pdf") as doc:
        locked = doc.tobytes(encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="sample", user_pw="sample")
    with pytest.raises(ValueError):
        att.validate(locked, "Акт.pdf")


def test_two_required_same_name_different_contents_no_partial_zip():
    f = Flow(["Акт отбора", "Справка"])
    first = f.prepared()
    assert not first["answers"][0]["eligible"]
    partial = f.call("build", first)
    working = f.root / partial["history"][0]["label"]
    assert not (working / pack.ARCHIVE).exists()
    assert len(list((working / pack.DOCS / att.FOLDER).iterdir())) == 1
    other = blob(text="Второй документ.")
    second = f.upload(partial, other, pos=1)
    both = f.act("accept", second, 1)
    assert both["answers"][0]["eligible"]
    final = f.call("build", f.approve())
    with zipfile.ZipFile(f.root / final["history"][0]["label"] / pack.ARCHIVE) as z:
        names = [name for name in z.namelist() if name.startswith(att.FOLDER + "/")]
        assert len(names) == 2 and z.read(names[1]) == other and z.read(names[0]) != other


def test_replace_wrong_slot_remove_and_late_tab():
    f = Flow()
    current = f.prepared()
    with pytest.raises(ValueError):
        f.upload(current, slot="wrong")
    with pytest.raises(ValueError):
        f.upload(current, number="8")
    ready = f.approve()
    with pytest.raises(ValueError):
        f.upload(current, blob(text="Новая редакция"))
    stored = f.stored()
    replaced = f.upload(ready, blob(text="Новая редакция"))
    assert not replaced["answers"][0]["eligible"] and not replaced["ready"]
    removed = f.act("remove", replaced)
    assert not removed["answers"][0]["attachments"][0]["name"]
    assert stored.exists()
    returned = f.upload(removed, stored.read_bytes())
    assert not returned["answers"][0]["attachments"][0]["verified"]
    with pytest.raises(ValueError):
        f.act("open", ready)


@pytest.mark.parametrize("case", ["missing", "changed"])
def test_tampered_attachment_excluded_from_working_issue(case):
    f = Flow()
    f.prepared()
    ready = f.approve()
    file = f.stored()
    if case == "missing":
        file.unlink()
    else:
        file.write_bytes(blob(text="Подмена"))
    with pytest.raises(ValueError):
        f.call("build", ready)
    v = f.call()
    assert not v["ready"] and not v["answers"][0]["attachments"][0]["available"]
    with pytest.raises(ValueError):
        f.act("open", v)
    work = f.call("build", v)
    assert not (f.root / work["history"][0]["label"] / pack.DOCS / att.FOLDER).exists()


def test_history_detects_forged_included_attachment():
    f = Flow()
    f.prepared()
    built = f.call("build", f.approve())
    folder = f.root / built["history"][0]["label"]
    next((folder / pack.DOCS / att.FOLDER).iterdir()).write_bytes(b"changed")
    assert not f.call()["history"][0]["available"]
    assert f.call()["ready"]


def test_new_report_keeps_file_but_requires_fresh_decision():
    f = Flow()
    f.prepared()
    f.approve()
    f.rep["release_id"] = "next"
    f.save()
    view = f.call()
    row = view["answers"][0]["attachments"][0]
    assert row["available"] and not row["verified"] and not view["ready"]


def test_upload_error_does_not_replace_agreement(monkeypatch):
    f = Flow()
    f.prepared()
    v = f.approve()

    def fail(*a):
        raise OSError("Имитируем нехватку места")

    monkeypatch.setattr(pack, "_atomic_save", fail)
    with pytest.raises(OSError):
        f.upload(v, blob(text="Другая редакция"))
    assert f.call() == v
    assert len(list((f.root / att.VAULT).glob("*.docx"))) == 1


def test_independent_missing_data_stays_open():
    f = Flow(missing_data="Требуется исходное измерение.")
    assert not f.prepared()["answers"][0]["eligible"]


def test_changed_volume_decision_cancels_attachment_consent():
    f = Flow()
    f.prepared()
    f.approve()
    f.change(revoke=True)
    row = f.call()["answers"][0]["attachments"][0]
    assert row["available"] and not row["verified"]
    f.change()
    assert not f.call()["answers"][0]["attachments"][0]["verified"]


def test_recheck_before_publish_after_attachment_substitution(monkeypatch):
    f = Flow()
    f.prepared()
    ready = f.approve()
    original = att.include

    def replace(*args):
        items = original(*args)
        f.stored().write_bytes(blob(text="После проверки"))
        return items

    monkeypatch.setattr(att, "include", replace)
    with pytest.raises(ValueError):
        f.call("build", ready)
    assert f.call()["history"] == []


@pytest.mark.parametrize("what", ["corpus", "copy", "new_original"])
def test_changes_in_primary_source_invalidate_issue(what):
    f = Flow()
    f.prepared()
    ready = f.approve()
    if what == "corpus":
        (f.paths["root"] / "bm25_corpus.pkl").write_bytes(b"corrupt")
    elif what == "copy":
        state = json.loads(f.paths["index_state"].read_text("utf-8"))
        state["files"]["Условия.docx"]["raw_sha"] = "e"*64
        f.paths["index_state"].write_text(json.dumps(state), "utf-8")
    else:
        f.paths["uploads"].mkdir(exist_ok=True)
        (f.paths["uploads"] / "Условия.docx").write_bytes(blob(text="Другая редакция."))
    assert not f.call()["ready"]
    with pytest.raises(ValueError):
        f.call("build", ready)
