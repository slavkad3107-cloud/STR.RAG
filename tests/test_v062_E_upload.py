# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-06: входные документы не теряются молча. Архив/файлы .doc/.rtf/.odt
переводятся в .docx (как исходные тома), .xls и прочее — «НЕ добавлено» с причиной; страница копит
итоги и показывает сводку в конце (успех не затирает ошибку)."""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def prj(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "data"))
    from pmoos.projects import register_project
    register_project("ЗАГР")
    return "ЗАГР"


@pytest.fixture
def fake_convert(monkeypatch):
    """to_docx: .doc «переводится», .rtf — нет программы (как без LibreOffice/Word 2010+)."""
    from pmoos.ingest import convert

    def to_docx(src, dst_dir, prefer=None, timeout=900):
        src, dst_dir = Path(src), Path(dst_dir)
        if src.suffix.lower() == ".rtf":
            raise RuntimeError("не удалось привести к .docx — soffice: LibreOffice не установлен")
        dst_dir.mkdir(parents=True, exist_ok=True)
        out = dst_dir / (src.stem + ".docx")
        out.write_bytes(b"PK-docx-" + src.read_bytes())
        return {"path": out, "method": "soffice", "note": "сконвертировано LibreOffice"}
    monkeypatch.setattr(convert, "to_docx", to_docx)
    monkeypatch.setattr(convert, "soffice_path", lambda: "soffice")        # LibreOffice «есть»
    from pmoos.ingest import uploads
    monkeypatch.setattr(uploads, "_WORD_OK", False)                         # Word 2003 — не подходит


def _zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, d in files.items():
            z.writestr(n, d)
    return buf.getvalue()


def test_d06_zip_reports_skipped_and_converts(prj, fake_convert):
    """Архив «ИРД_от_заказчика.zip» (pdf, 2×.doc, .xls, .rtf, .dwg): раньше сохранён 1, о прочих ни слова."""
    from pmoos.ingest.uploads import save_bytes
    from pmoos.paths import project_paths
    data = _zip({"ИРД/справка_ЦГМС.pdf": b"%PDF-1.4 x", "ИРД/письмо.doc": b"DOC1", "ИРД/фон.doc": b"DOC2",
                 "ИРД/ведомость.xls": b"XLS", "ИРД/акт.rtf": b"{\\rtf1 x}", "ИРД/план.dwg": b"DWG"})
    r = save_bytes(prj, "ИРД_от_заказчика.zip", data)
    assert sorted(r) == ["ИРД__письмо (из .doc).docx", "ИРД__справка_ЦГМС.pdf", "ИРД__фон (из .doc).docx"]
    skipped = dict(r.skipped)
    assert set(skipped) == {"ИРД__ведомость.xls", "ИРД__акт.rtf", "ИРД__план.dwg"}
    assert ".xlsx" in skipped["ИРД__ведомость.xls"]
    assert ".docx" in skipped["ИРД__акт.rtf"]
    assert "не поддерживается" in skipped["ИРД__план.dwg"]
    up = project_paths(prj)["uploads"]
    assert sorted(p.name for p in up.iterdir()) == sorted(r)          # исходников .doc в загрузках нет
    assert len(r.notes) == 2


def test_d06_single_file_skipped_not_exception(prj, fake_convert):
    from pmoos.ingest.uploads import save_bytes
    r = save_bytes(prj, "ведомость.xls", b"XLS")
    assert list(r) == [] and "сохраните файл как .xlsx" in r.skipped[0][1]
    r = save_bytes(prj, "справка.doc", b"DOC")
    assert list(r) == ["справка (из .doc).docx"] and not r.skipped


def test_d06_server_upload_returns_skipped(prj, fake_convert):
    import app.gui.server as S
    out = S.api_upload({"project": prj, "name": "ведомость.xls"}, b"XLS")
    assert out["saved"] == [] and out["skipped"][0]["name"] == "ведомость.xls"
    out = S.api_upload({"project": prj, "name": "ЗАМ.zip"}, _zip({"а.pdf": b"%PDF", "б.doc": b"D"}))
    assert sorted(out["saved"]) == ["а.pdf", "б (из .doc).docx"] and out["notes"]


@pytest.mark.skipif(not __import__("pmoos.ingest.convert", fromlist=["x"]).soffice_path(),
                    reason="LibreOffice не установлен")
def test_d06_real_rtf_conversion_with_libreoffice(prj):
    """Настоящий перевод (LibreOffice есть): .rtf из архива становится .docx с тем же текстом."""
    from docx import Document
    from pmoos.ingest.uploads import save_bytes
    from pmoos.paths import project_paths
    import time
    rtf = rb"{\rtf1\ansi Spravka CGMS: fonovye koncentracii.\par}"
    for _try in range(3):     # LibreOffice после предыдущего теста (test_convert_sources_to_docx) может ещё закрываться
        r = save_bytes(prj, "a.zip", _zip({"spravka.rtf": rtf}))
        if list(r):
            break
        time.sleep(3)
    assert list(r) == ["spravka (из .rtf).docx"], r.skipped
    d = Document(str(project_paths(prj)["uploads"] / "spravka (из .rtf).docx"))
    assert "fonovye" in " ".join(p.text for p in d.paragraphs)


# ───────────── страница: сводка в конце, успех не затирает ошибку ─────────────
_STUBS = r"""
const _els = {};
function _el(id) {
  if (!_els[id]) _els[id] = {id, innerHTML: "", textContent: "", value: "", disabled: false, dataset: {},
    style: {}, classList: {toggle(){}, contains(){ return false; }, add(){}, remove(){}},
    appendChild(){}, after(){}, click(){}, set outerHTML(v) { this._outer = v; }, get outerHTML() { return this._outer || ""; }};
  return _els[id];
}
globalThis.document = {getElementById: _el, createElement: () => _el("tmp"), querySelectorAll: () => []};
globalThis.localStorage = {getItem: () => null, setItem(){}};
globalThis.setInterval = () => 0;
globalThis.window = globalThis;
globalThis._toasts = [];
globalThis._fetchImpl = async (url) => ({json: async () => ({error: "старт страницы в проверке не нужен"})});
globalThis.fetch = (url, opt) => _fetchImpl(url, opt);
"""

_CHECK = r"""
(async () => {
  await new Promise(r => setTimeout(r, 30));
  P = "ЗАГР";
  const _t = toast; toast = (t, e) => { _toasts.push([t, !!e]); };
  refreshHeader = async () => {}; renderUpload = () => {}; loadMissingDocs = () => {}; renderExport = async () => {};
  _fetchImpl = async (url) => {
    if (url.includes("upload") && url.includes(".doc")) return {json: async () => ({saved: ["письмо.docx"], skipped: [], notes: ["письмо.doc → письмо.docx"]})};
    if (url.includes("upload") && url.includes(".xls")) return {json: async () => ({saved: [], skipped: [{name: "ведомость.xls", reason: "сохраните файл как .xlsx"}]})};
    if (url.includes("upload") && url.includes("bad")) return {json: async () => ({error: "диск переполнен"})};
    if (url.includes("corr_upload") && url.includes("bad")) return {json: async () => ({error: "не удалось привести к .docx"})};
    if (url.includes("corr_upload")) return {json: async () => ({saved: "6.1.docx", note: ""})};
    return {json: async () => ({saved: ["справка.pdf"], skipped: []})};
  };
  const f = n => ({name: n});
  await upFiles([f("справка.pdf"), f("письмо.doc"), f("ведомость.xls"), f("bad.pdf")]);
  const out = {upToasts: _toasts.slice(), upReport: window._upReport};
  _toasts.length = 0;
  await corrUpload([f("bad.pdf"), f("6.1.docx")]);
  out.corrToasts = _toasts.slice();
  out.corrBox = _el("corrBox").textContent;
  console.log(JSON.stringify(out));
})();
"""


def test_d06_page_summary_not_overwritten(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("node не установлен")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    js = re.search(r"<script>\s*(.*?)\s*</script>", html, re.S).group(1)
    f = tmp_path / "page.js"
    f.write_text(_STUBS + "\n" + js + "\n" + _CHECK, encoding="utf-8")
    r = subprocess.run([node, str(f)], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[:800]
    out = json.loads(r.stdout.decode("utf-8").strip().splitlines()[-1])
    last_text, last_err = out["upToasts"][-1]
    assert last_err and "НЕ добавлено: 2" in last_text, out["upToasts"]
    assert "ведомость.xls" in out["upReport"] and "диск переполнен" in out["upReport"]
    assert "Добавлено файлов: 2" in out["upReport"]
    last_text, last_err = out["corrToasts"][-1]
    assert last_err and "НЕ загружено: 1" in last_text
    assert "НЕ загружен: bad.pdf" in out["corrBox"]
