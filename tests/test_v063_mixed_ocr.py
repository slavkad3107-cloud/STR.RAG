"""Смешанные PDF. Короткий лист с собственным текстом и скан в том же файле."""
import pytest

from pmoos.ingest import loaders as L


def mixed(path, *, header=False):
    import fitz
    with fitz.open() as image:
        p = image.new_page(width=340, height=160)
        p.insert_text((20, 85), "SCAN DATA 2359", fontsize=20)
        png = p.get_pixmap(dpi=120).tobytes("png")
    with fitz.open() as pdf:
        p = pdf.new_page(width=340, height=400)
        p.insert_textbox(p.rect, "Text from the first page. " * 28, fontsize=11)
        p = pdf.new_page(width=340, height=160)
        p.insert_image(p.rect, stream=png)
        if header:
            p.insert_text((14, 14), "Page 2", fontsize=10)
        pdf.new_page(width=340, height=160)
        pdf.save(str(path))
    return path


@pytest.mark.parametrize("header", [False, True])
def test_unread_scan_keeps_first_page_and_reports_second_not_empty_third(tmp_path, monkeypatch, header):
    src = mixed(tmp_path / "mixed.pdf", header=header)
    monkeypatch.setattr(L, "_ocr_page", lambda *args: "")
    pages = L.extract_pdf(src)
    assert pages.unread_pages == {2: "ocr"} and pages.total_pages == 3
    assert "Text from the first page." in pages[0]["text"]
    assert "стр. 2" in pages.problem()
    assert L.extract_file(src, ocr=False).unread_pages == {2: "disabled"}
    assert L.extract_pdf(src, max_pages=1).unread_pages == {2: "limit", 3: "limit"}


@pytest.mark.parametrize("found", ["Page 2", "Page\n2", "Page 2.", "Page 2 —", "?", "...",
                                   "(cid:1)(cid:2)(cid:3)", "ɉɈɈɋ Ʌɢɫɬ 45"])
def test_ocr_found_only_header_or_garbage(tmp_path, monkeypatch, found):
    src = mixed(tmp_path / "header.pdf", header=True)
    monkeypatch.setattr(L, "_ocr_page", lambda *args: found)
    pages = L.extract_pdf(src)
    assert pages.unread_pages == {2: "ocr"}


def test_ocr_short_result_complements_header(tmp_path, monkeypatch):
    src = mixed(tmp_path / "short.pdf", header=True)
    monkeypatch.setattr(L, "_ocr_page", lambda *args: "2359")
    pages = L.extract_pdf(src)
    assert not pages.unread_pages
    assert any(p["loc"] == "стр. 2" and "2359" in p["text"] and "Page 2" in p["text"] for p in pages)


def test_pure_text_short_page_does_not_require_ocr(tmp_path, monkeypatch):
    import fitz
    src = tmp_path / "text.pdf"
    with fitz.open() as doc:
        doc.new_page().insert_text((20, 35), "Short useful text")
        doc.save(str(src))
    monkeypatch.setattr(L, "_ocr_page", lambda *args: "")
    pages = L.extract_pdf(src)
    assert not pages.unread_pages and "Short useful text" in pages[0]["text"]


def test_remark_and_ocr_converter_reject_partial_document(tmp_path, monkeypatch):
    from pmoos.ingest import remarks, convert
    src = mixed(tmp_path / "mixed.pdf")
    monkeypatch.setattr(L, "_ocr_page", lambda *args: "")
    monkeypatch.setattr(remarks, "_ai_extract", lambda *a: pytest.fail("Неполный текст передан ИИ"))
    with pytest.raises(RuntimeError, match="стр. 2"):
        remarks.load_remarks(src, {})
    with pytest.raises(RuntimeError, match="стр. 2"):
        convert._convert_ocr_text(src, tmp_path / "partial.docx")
    assert not (tmp_path / "partial.docx").exists()


def test_embedded_engine_requires_all_languages_and_runs_on_caller_thread(tmp_path, monkeypatch):
    import threading
    from pmoos.paths import data_root
    folder = data_root() / "models" / "tessdata"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "rus.traineddata").write_bytes(b"test")
    assert not L._local_tessdata("rus+eng")
    (folder / "eng.traineddata").write_bytes(b"test")
    assert L._local_tessdata("rus+eng") == folder
    assert not L._local_tessdata("../rus+eng")
    use = []

    def fake(pix, lang, root):
        use.append((lang, root, threading.current_thread()))
        return "SCAN DATA 2359"

    monkeypatch.setattr(L, "_external_ocr", lambda: False)
    monkeypatch.setattr(L, "_ocr_png_local", fake)
    monkeypatch.setattr(L, "_ocr_cache_get", lambda key: None)
    monkeypatch.setattr(L, "_ocr_cache_put", lambda key, text: None)
    pages = L.extract_pdf(mixed(tmp_path / "mixed.pdf"))
    assert not pages.unread_pages
    assert use and all(v == ("rus+eng", folder, threading.current_thread()) for v in use)
    assert any(p["loc"] == "стр. 2" and "2359" in p["text"] for p in pages)


def test_partial_file_not_indexed_and_retry_keeps_original_until_success(monkeypatch):
    import numpy as np
    from pmoos.index import embeddings, indexer, vectorstore
    from pmoos.data import registry
    from pmoos.paths import project_paths
    from pmoos.config import load_config
    calls = []

    class LocalEmbedder:
        def __init__(self, cfg):
            self.dim = 8

        def embed_documents(self, texts, **kwargs):
            calls.extend(texts)
            return np.random.default_rng(42).random((len(texts), 8), dtype=np.float32)

    monkeypatch.setattr(embeddings, "Embedder", LocalEmbedder)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda name: True)
    monkeypatch.setattr(registry, "extract_from_index", lambda project, cfg=None, **kwargs: {})
    monkeypatch.setattr(registry, "summary", lambda project: {"заполнено": 0})
    project = "Смешанный"
    folder = project_paths(project)["uploads"]
    folder.mkdir(exist_ok=True, parents=True)
    src = mixed(folder / "ПЗ.pdf")
    cfg = load_config()
    cfg.set("storage.keep_sources", False)
    monkeypatch.setattr(L, "_ocr_page", lambda *args: "")
    try:
        state = indexer.run_indexing(project, cfg)
        meta = state["files"][src.name]
        assert meta["status"] == "error" and not meta["chunks"]
        assert meta["unread_pages"] == {"2": "ocr"} and meta["total_pages"] == 3
        assert src.exists() and not calls and "Исходники сохранены" in state["message"]
        assert "стр. 2" in indexer.problem_files(indexer.read_state(project))[0]["error"]
        cfg.set("storage.keep_sources", True)
        monkeypatch.setattr(L, "_ocr_page", lambda *args: "Successfully recognized scan data on page 2. " * 4)
        after = indexer.run_indexing(project, cfg)
        assert not indexer.problem_files(after)
        assert after["files"][src.name]["status"] == "done"
        assert any("recognized" in t for t in calls) and src.exists()

        # Полная переиндексация раньше успевала удалить хорошую базу ещё до распознавания.
        from unittest.mock import patch
        before = dict(after["files"])
        with patch.object(vectorstore.VectorStore, "drop_collection", side_effect=AssertionError("До проверки нельзя")) as drop:
            monkeypatch.setattr(L, "_ocr_page", lambda *args: "")
            for enabled, limit in [(True, 0), (False, 0), (True, 1)]:
                cfg.set("ocr.enabled", enabled)
                cfg.set("ocr.max_pages", limit)
                failed = indexer.run_indexing(project, cfg, reindex=True)
                assert failed["status"] == "paused" and failed["files"] == before
                assert "стр. 2" in failed["message"] and "база не тронута" in failed["message"]
            cfg.set("ocr.enabled", True)
            cfg.set("ocr.max_pages", 0)
            monkeypatch.setattr(L, "_ocr_page", lambda *args: "Successfully recognized scan data on page 2. " * 4)
            with patch.object(LocalEmbedder, "embed_documents", side_effect=RuntimeError("недоступна модель")):
                failed = indexer.run_indexing(project, cfg, reindex=True)
                assert failed["status"] == "paused" and "недоступна модель" in failed["message"]
            with patch.object(L, "extract_file", return_value=[]):
                failed = indexer.run_indexing(project, cfg, reindex=True)
                assert failed["status"] == "paused" and failed["files"] == before
            drop.assert_not_called()
        store = vectorstore.VectorStore(cfg, dim=8)
        try:
            assert store.existing_files(project) == {src.name}
        finally:
            store.close()
        calls.clear()
        with patch.object(L, "extract_file", wraps=L.extract_file) as extract:
            success = indexer.run_indexing(project, cfg, reindex=True)
            assert success["status"] == "done" and success["files"][src.name]["status"] == "done"
            assert any("recognized" in t for t in calls)
            extract.assert_called_once()
    finally:
        vectorstore._close_all()

def test_multiframe_tiff_uses_each_page_once(tmp_path, monkeypatch):
    from PIL import Image
    from io import BytesIO

    def fake_ocr(data, lang):
        with Image.open(BytesIO(data)) as frame:
            return {1: "Первый текст", 2: "Второй текст", 3: ""}[frame.getpixel((1, 1))[0]]

    src = tmp_path / "scans.tif"
    frames = [Image.new("RGB", (4, 4), (i, 0, 0)) for i in range(1, 4)]
    frames[0].save(src, save_all=True, append_images=frames[1:])
    monkeypatch.setattr(L, "_ocr_page", fake_ocr)
    pages = L.extract_file(src)
    assert [p["text"] for p in pages] == ["Первый текст", "Второй текст"]
    assert pages.unread_pages == {3: "ocr"} and "стр. 3" in pages.problem()
    assert L.extract_file(src, max_pages=2).unread_pages == {3: "limit"}
