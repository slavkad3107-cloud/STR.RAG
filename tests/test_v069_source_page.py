"""Выбор и показ оригинала PDF без обращения к рабочему профилю или ИИ."""
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import time

import fitz
from PIL import Image
import pytest

from pmoos.output import source_page as viewer


class Sample:
    project = "Пример"
    name = "Раздел/Том №2.PDF"

    def __init__(self, base):
        self.root = base / "projects" / self.project
        self.root.mkdir(parents=True)
        self.state = self.root / "index_state.json"
        with fitz.open() as pdf:
            pdf.new_page(width=96, height=150)
            pdf.new_page(width=160, height=90).insert_text((15, 25), "Second page")
            self.raw = pdf.tobytes()
        self.sha = hashlib.sha256(self.raw).hexdigest()
        self.info = dict(raw_sha=self.sha, status="done", chunks=2)
        self.index = dict(status="done", files={self.name: self.info})
        self.save()

    def save(self):
        self.state.write_text(json.dumps(self.index), encoding="utf-8")

    def place(self, location="tmp_uploads", name=None):
        file = self.root / location / (name or self.name)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(self.raw)
        return file

    def read(self, page=2, raw=None):
        return viewer.read_page(self.project, self.name, self.sha, page, raw)


@pytest.fixture
def doc(tmp_path, monkeypatch):
    base = tmp_path / "home"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(base))
    return Sample(base)


def decode(result):
    prefix, data = result["image"].split(",", 1)
    assert prefix == "data:image/png;base64"
    im = Image.open(BytesIO(base64.b64decode(data, validate=True)))
    assert im.format == "PNG"
    return im


@pytest.mark.parametrize("folder", ["tmp_uploads", "corr_sources/_orig"])
def test_source_by_full_path_and_1_based_page(doc, folder):
    path = doc.place(folder)
    r = viewer.read_page(doc.project, doc.name.replace("/", "\\"), doc.sha.upper(), 2)
    assert (r["file"], r["sha256"], r["page"], r["pages"]) == (doc.name, doc.sha, 2, 2)
    assert r["origin"] and decode(r).size == (480, 270)
    assert decode(r).getextrema()[0][0] < 30
    assert decode(doc.read(1)).size == (288, 450)
    assert path.read_bytes() == doc.raw


def test_choose_copy_without_saving_or_basename_fallback(doc):
    for location in ("tmp_uploads", "corr_sources/_orig"):
        doc.place(location, "Том №2.PDF")
    doc.place("corr_sources/_orig/_заменённые")
    before = {p: p.read_bytes() for p in doc.root.rglob("*") if p.is_file()}
    missing = doc.read()
    assert missing["missing"] and missing["reason"] and "image" not in missing
    r = doc.read(raw=doc.raw)
    assert "без сохранения" in r["origin"] and decode(r).size == (480, 270)
    assert doc.read()["missing"]
    assert before == {p: p.read_bytes() for p in doc.root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("name", ["../a.pdf", r"..\x.pdf", "/x.pdf", "dir//x.pdf", "x.pdf:alias.pdf",
                                  "a/./b.pdf", "CON.pdf", r"C:\x.pdf", "x.docx", "x.pdf ", "", None])
def test_invalid_path_even_for_fresh_copy(doc, name):
    doc.index["files"] = {name: doc.info}
    doc.save()
    with pytest.raises(ValueError):
        viewer.read_page(doc.project, name, doc.sha, 1, doc.raw)


@pytest.mark.parametrize("page", [None, 0, -1, True, 1.0, "2", 3])
def test_invalid_page_is_not_corrected_automatically(doc, page):
    with pytest.raises(ValueError, match="страниц"):
        doc.read(page, doc.raw)


def test_changed_local_file_does_not_fall_back_to_another_folder(doc):
    doc.place("corr_sources/_orig")
    doc.place().write_bytes(doc.raw + b"\n")
    with pytest.raises(ValueError, match="сумма"):
        doc.read()


def test_changed_or_invalid_copy_and_forged_digest(doc):
    other = doc.raw + b"\n"
    for data in (other, b"", bytearray(doc.raw), "name.pdf"):
        with pytest.raises(ValueError):
            doc.read(raw=data)
    for digest in ("", None, "z" * 64, hashlib.sha256(other).hexdigest()):
        with pytest.raises(ValueError):
            viewer.read_page(doc.project, doc.name, digest, 1, other)
    doc.info.pop("raw_sha")
    doc.info["doc_sha"] = doc.sha
    doc.save()
    with pytest.raises(ValueError):
        doc.read(raw=doc.raw)


def test_file_identity_missing_duplicate_and_interrupted_index(doc):
    for files in ({}, {"a/" + doc.name: doc.info},
                  {doc.name: doc.info, doc.name.lower(): doc.info},
                  {doc.name: dict(doc.info, status="error")}):
        doc.index["files"] = files
        doc.save()
        with pytest.raises(ValueError):
            doc.read(raw=doc.raw)
    doc.index.update(status="indexing", files={doc.name: doc.info})
    doc.save()
    with pytest.raises(ValueError):
        doc.read(raw=doc.raw)
    doc.state.write_text('{"files":{},' + json.dumps(dict(doc.index, status="done"))[1:], "utf8")
    with pytest.raises(ValueError):
        doc.read(raw=doc.raw)


def test_inactive_edition_and_wrong_owner(doc):
    reg = doc.root.parent.parent / "projects.json"
    reg.write_text(json.dumps({doc.project: "Чужой"}), "utf8")
    with pytest.raises(ValueError):
        doc.read(raw=doc.raw)
    reg.unlink()
    versions = {"groups": {"x": {"versions": [{"file": doc.name, "is_current": False}]}}}
    (doc.root / "versions.json").write_text(json.dumps(versions), "utf8")
    with pytest.raises(ValueError, match="отключена"):
        doc.read(raw=doc.raw)


@pytest.mark.parametrize("index", [True, False])
def test_hardlink_rejected(doc, index):
    path = doc.state if index else doc.place()
    os.link(path, doc.root / "other")
    with pytest.raises(ValueError):
        doc.read()


def test_redirected_parent_rejected(doc, tmp_path):
    dest = tmp_path / "outside"
    dest.mkdir()
    pdf = dest / Path(doc.name).name
    pdf.write_bytes(doc.raw)
    link = (doc.root / "corr_sources/_orig" / doc.name).parent
    link.parent.mkdir(parents=True)
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(dest), str(link))
    else:
        link.symlink_to(dest, target_is_directory=True)
    try:
        with pytest.raises(ValueError, match="ссылк"):
            doc.read()
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()
    assert pdf.read_bytes() == doc.raw


def test_replacement_during_open(doc, monkeypatch):
    file = doc.place()
    other = doc.place("tmp_uploads", "other.pdf")
    original = Path.open
    def replace(path, *a, **kw):
        if path == file:
            other.replace(path)
        return original(path, *a, **kw)
    monkeypatch.setattr(Path, "open", replace)
    with pytest.raises(ValueError, match="изменился"):
        doc.read()


def test_index_changes_during_render(doc, monkeypatch):
    def render(data, page):
        doc.index["index_generation"] = 2
        doc.save()
        return 2, "stale"
    monkeypatch.setattr(viewer, "_render", render)
    with pytest.raises(ValueError, match="изменился"):
        doc.read(raw=doc.raw)


def test_source_changes_during_render(doc, monkeypatch):
    p = doc.place("corr_sources/_orig")

    def render(data, page):
        p.write_bytes(b"new")
        return 2, "stale"

    monkeypatch.setattr(viewer, "_render", render)
    with pytest.raises(ValueError, match="изменился"):
        doc.read()


def test_linked_project_registry_rejected_before_reading_owner(doc):
    reg = doc.root.parent.parent / "projects.json"
    reg.write_bytes(b"{}")
    os.link(reg, doc.root / "other.json")
    with pytest.raises(ValueError, match="индексе"):
        doc.read(raw=doc.raw)


def test_limits_for_http_disk_memory_and_bitmap(doc, monkeypatch):
    viewer.check_size(0)
    viewer.check_size(viewer.MAX_PDF_BYTES)
    for size in (True, -1, viewer.MAX_PDF_BYTES + 1):
        with pytest.raises(ValueError):
            viewer.check_size(size)
    monkeypatch.setattr(viewer, "_MAX_EDGE", 100)
    assert max(decode(doc.read(raw=doc.raw)).size) <= 100
    monkeypatch.setattr(viewer, "MAX_PDF_BYTES", len(doc.raw) - 1)
    doc.place()
    for data in (None, doc.raw):
        with pytest.raises(ValueError, match="МБ"):
            doc.read(raw=data)


@pytest.mark.parametrize("data", [b"invalid", b"%PDF-1.6\nxyz"])
def test_corrupt_document_even_with_valid_digest(doc, data):
    doc.sha = doc.info["raw_sha"] = hashlib.sha256(data).hexdigest()
    doc.save()
    with pytest.raises(ValueError, match="PDF"):
        doc.read(raw=data)


def test_concurrent_requests_use_pdfium_serially(doc, monkeypatch):
    original = viewer._render
    def render(data, page):
        assert viewer._PDF_LOCK.locked()
        time.sleep(0.005)
        return original(data, page)
    monkeypatch.setattr(viewer, "_render", render)
    with ThreadPoolExecutor(4) as pool:
        pages = list(pool.map(lambda n: doc.read(n, doc.raw), [1, 2] * 4))
    assert [decode(r).size for r in pages] == [(288, 450), (480, 270)] * 4
