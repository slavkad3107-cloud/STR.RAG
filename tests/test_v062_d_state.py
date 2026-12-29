"""v0.62, проверяющий D («тихие падения»): D-18 (answers.json.bak, битый файл), D-09 (ручные значения показателей
во время сбора), D-14 (удаление объекта при занятой базе), D-07 (ошибки и пустые файлы индексации), D-16 (кто
ответил, «было» только из тома, сбои прицельного поиска, неразбираемый ответ не в кэш). Без моделей и сети."""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest


# ─────────────────────────── D-18: резервная копия answers.json, понятная ошибка ───────────────────────────
def test_d18_backup_and_clear_error():
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    B._save("Д18", {"answers": [{"number": "1", "answer": "первый"}]})
    B._save("Д18", {"answers": [{"number": "1", "answer": "второй"}, {"number": "2", "answer": "x"}]})
    p = project_paths("Д18")["answers"]
    bak = p.with_name("answers.json.bak")
    assert json.loads(bak.read_text(encoding="utf-8"))["answers"][0]["answer"] == "первый"   # прежняя версия
    raw = p.read_text(encoding="utf-8")
    p.write_text(raw[: len(raw) // 2], encoding="utf-8")                                     # обрезан
    with pytest.raises(B.AnswersFileBroken) as ei:
        B.load_answers("Д18")
    msg = str(ei.value)
    assert "answers.json.bak" in msg and "ответов: 1" in msg and "замените answers.json" in msg
    assert isinstance(ei.value, ValueError)                    # прежние обработчики ValueError работают как раньше
    B._save("Д18", {"answers": []})                            # битый файл резервную копию не затирает
    assert json.loads(bak.read_text(encoding="utf-8"))["answers"][0]["answer"] == "первый"


def test_d18_background_message_names_real_button(monkeypatch):
    from pmoos.pipeline import block1_answers as B
    monkeypatch.setattr(B, "run_block1", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("сеть")))
    monkeypatch.setattr(sys, "argv", ["x", "--project", "Д18б"])
    B._main()
    msg = B.read_answers_state("Д18б")["message"]
    assert "⏯" not in msg and "«① Сверить и найти ответы»" in msg
    monkeypatch.setattr(B, "run_block1", lambda *a, **k: (_ for _ in ()).throw(B.AnswersFileBroken("файл ответов повреждён")))
    B._main()
    msg = B.read_answers_state("Д18б")["message"]
    assert "повреждён" in msg and "Готовые ответы сохранены" not in msg


# ─────────────────────────── D-09: ручной ввод во время сбора показателей ───────────────────────────
def test_d09_manual_value_survives_collect(monkeypatch):
    import pmoos.data.registry as R
    import pmoos.index.vectorstore as V

    class _Pt:
        def __init__(self, i):
            self.id = i
            self.payload = {"text": "общие положения", "file": "том.pdf", "loc": "стр. 1", "section": "OOS"}

    class _Client:
        def scroll(self, **k):
            off = k.get("offset") or 0
            time.sleep(0.3)
            return [_Pt(off + j) for j in range(3)], (off + 3 if off < 9 else None)

    class FakeStore:
        def __init__(self, cfg, dim):
            pass

        def client(self):
            return _Client()

        def close(self):
            pass
    monkeypatch.setattr(V, "VectorStore", FakeStore)
    monkeypatch.setattr(R, "render_source_page", lambda *a, **k: b"")
    key = R.INDICATORS[0]["key"]
    th = threading.Thread(target=lambda: R.extract_from_index("Д09", cfg=object()))
    th.start()
    time.sleep(0.5)
    R.set_value("Д09", key, "5,92")                      # эксперт вписал значение, пока идёт сбор
    th.join()
    rec = R.load_registry("Д09")["indicators"][key]
    assert rec["value"] == "5.92" and rec["source"] == "manual"


# ─────────────────────────── D-14: удаление объекта при занятой базе ───────────────────────────
def _fake_store(monkeypatch, busy: bool, dropped: list):
    import pmoos.index.vectorstore as V
    from pmoos.paths import qdrant_dir

    class FS:
        def __init__(self, cfg, dim):
            if busy:
                raise RuntimeError("Локальная база Qdrant занята другим процессом.")

        def drop_collection(self, name):
            dropped.append(name)
            meta = json.loads((qdrant_dir() / "meta.json").read_text(encoding="utf-8"))
            meta["collections"].pop(V.collection_name(name), None)
            (qdrant_dir() / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            return True

        def close(self):
            pass
    monkeypatch.setattr(V, "VectorStore", FS)


def _listed(name):
    from pmoos.paths import qdrant_dir
    from pmoos.index.vectorstore import collection_name
    (qdrant_dir() / "meta.json").write_text(json.dumps({"collections": {collection_name(name): {}}, "aliases": {}}),
                                            encoding="utf-8")


def test_d14_delete_with_busy_db_warns_and_new_object_drops_leftover(monkeypatch):
    from pmoos.projects import register_project, delete_project, collection_listed
    register_project("Автодорога")
    _listed("Автодорога")
    dropped: list = []
    _fake_store(monkeypatch, busy=True, dropped=dropped)
    r = delete_project("Автодорога")
    assert r["ok"] and "данные поиска объекта не удалены" in r.get("warning", "")
    assert collection_listed("Автодорога")
    # новый объект с тем же именем: база занята — предупреждение; свободна — остатки удаляются
    import app.gui.server as S
    r2 = S.api_project_new({}, {"name": "Автодорога"})
    assert "Переиндексировать заново" in r2.get("warning", "")
    from pmoos.projects import delete_project as _dp
    _dp("Автодорога")
    _fake_store(monkeypatch, busy=False, dropped=dropped)
    r3 = S.api_project_new({}, {"name": "Автодорога"})
    assert "warning" not in r3 and dropped == ["Автодорога"] and not collection_listed("Автодорога")
    # существующий объект при «+ Новый» с его именем не трогается
    _listed("Автодорога")
    S.api_project_new({}, {"name": "Автодорога"})
    assert collection_listed("Автодорога")


# ─────────────────────────── D-07: ошибки и пустые файлы индексации ───────────────────────────
def test_d07_errors_and_empty_files_counted_sources_kept(monkeypatch):
    import os
    import numpy as np
    import fitz
    import pytesseract
    import pmoos.index.indexer as I
    import pmoos.index.embeddings as E
    import pmoos.data.registry as R
    from pmoos.paths import project_paths

    class FakeEmbedder:
        def __init__(self, cfg):
            self.dim = 8

        def embed_documents(self, texts, **k):
            return np.random.default_rng(1).random((len(texts), 8), dtype=np.float32)
    monkeypatch.setattr(E, "Embedder", FakeEmbedder)
    monkeypatch.setattr(I, "_hf_model_cached", lambda name: True)
    monkeypatch.setattr(R, "extract_from_index", lambda project, cfg=None, **k: {})
    monkeypatch.setattr(R, "summary", lambda project: {"заполнено": 0})
    monkeypatch.setattr(pytesseract, "image_to_string",
                        lambda *a, **k: (_ for _ in ()).throw(pytesseract.TesseractNotFoundError()))
    up = project_paths("Д07")["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    (up / "ПЗ.txt").write_text("Протяжённость участка 5,92 км. " * 80, encoding="utf-8")
    src = fitz.open(); p0 = src.new_page(); p0.insert_text((72, 100), "SPRAVKA N 7794"); pix = p0.get_pixmap(dpi=60)
    sc = fitz.open(); p1 = sc.new_page(); p1.insert_image(p1.rect, pixmap=pix); sc.save(str(up / "Справка (скан).pdf"))
    sc.close(); src.close()
    st = I.run_indexing("Д07")
    try:
        assert st["files"]["Справка (скан).pdf"]["status"] == "empty"
        assert "без текста 1: Справка (скан).pdf" in st["message"]
        assert "Исходники сохранены" in st["message"] and "Исходники удалены" not in st["message"]
        assert sorted(f.name for f in up.iterdir()) == ["ПЗ.txt", "Справка (скан).pdf"]
        pr = I.problem_files(st)
        assert pr == [{"file": "Справка (скан).pdf", "status": "empty", "error": I.EMPTY_REASON}]
        import app.gui.server as S
        assert S.api_index_state({"project": "Д07"}, None)["problems"] == pr
        (up / "Битый.pdf").write_bytes(b"%PDF-1.7\n" + os.urandom(2000))
        st2 = I.run_indexing("Д07")
        assert "с ошибкой 1: Битый.pdf" in st2["message"]
    finally:
        import pmoos.index.vectorstore as V
        V._close_all()


# ─────────────────────────── D-16: кто ответил; неразбираемый ответ не в кэш ───────────────────────────
def _groq_cfg(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "FAKE-NOT-REAL")
    from pmoos.config import load_config
    cfg = load_config()
    cfg.set("ai.providers.groq.answer", "openai/gpt-oss-120b")
    cfg.set("ai.fallback_provider", "")
    return cfg


def test_d16_fallback_model_recorded(monkeypatch):
    from pmoos.core import ai_providers as AI
    import pmoos.core.health as H
    cfg = _groq_cfg(monkeypatch)
    monkeypatch.setattr(H, "read_health", lambda: {"groq": {"best_model": "openai/gpt-oss-20b"}})
    monkeypatch.setattr(H, "fallback_order", lambda cfg: [])

    def fake(base, key, model, *a, **k):
        if model == "openai/gpt-oss-120b":
            raise AI.LLMError("429 Too Many Requests")
        return '{"answer": "ok"}'
    monkeypatch.setattr(AI, "_openai_like", fake)
    res = AI.batch_chat(cfg, [[{"role": "user", "content": "вопрос"}]], provider="groq", role="answer",
                        json_mode=True, use_cache=False)
    ai = res[0]["ai"]
    assert ai["model"] == "openai/gpt-oss-20b" and ai["fallback"] is True and "429" in ai["reason"]
    monkeypatch.setattr(AI, "_openai_like", lambda *a, **k: '{"answer": "ok"}')
    res2 = AI.batch_chat(cfg, [[{"role": "user", "content": "вопрос 2"}]], provider="groq", role="answer",
                         json_mode=True, use_cache=False)
    assert res2[0]["ai"] == {"provider": "groq", "model": "openai/gpt-oss-20b"}   # модель роли обновлена прошлым вызовом


def test_d16_unparseable_json_not_cached(monkeypatch):
    from pmoos.core import ai_providers as AI
    cfg = _groq_cfg(monkeypatch)
    calls = []

    def fake(*a, **k):
        calls.append(1)
        return "Извините, не могу ответить на этот вопрос."
    monkeypatch.setattr(AI, "_openai_like", fake)
    msgs = [{"role": "user", "content": "вопрос для кэша"}]
    for _ in range(2):
        AI._chat_once(cfg, msgs, provider="groq", role="answer", model=None, temperature=0.1, max_tokens=100,
                      json_mode=True, use_cache=True)
    assert len(calls) == 2                                     # раньше второй раз — из кэша (та же заглушка навсегда)
    monkeypatch.setattr(AI, "_openai_like", lambda *a, **k: (calls.append(1), '{"answer": "да"}')[1])
    for _ in range(2):
        AI._chat_once(cfg, msgs + [{"role": "user", "content": "x"}], provider="groq", role="answer", model=None,
                      temperature=0.1, max_tokens=100, json_mode=True, use_cache=True)
    assert len(calls) == 3                                     # разбираемый ответ кэшируется, как раньше


VOL = "Раздел ПД №6_ООС_том 6.1.pdf"
POS = "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf"
WAS_VOL = "Численность работающих на строительной площадке составляет 45 человек."
POS_TXT = "Общая численность работающих на строительстве принята 52 человека (таблица 7.1 ПОС)."


def test_d16_targeted_search_failure_no_foreign_was_and_gap(monkeypatch):
    from pmoos.config import load_config
    from pmoos.core import ai_providers as AI
    from pmoos.ingest.remarks import Remark
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    from pmoos.output.answers_table import review_flags
    project_paths("Д16")["index_state"].write_text(json.dumps({"status": "done", "total_chunks": 20, "files": {
        f"tmp_uploads/{VOL}": {"section": "OOS", "chunks": 10},
        f"tmp_uploads/{POS}": {"section": "POS", "chunks": 10}}}, ensure_ascii=False), encoding="utf-8")

    class FakeRetr:
        def __init__(self, cfg, embedder=None, store=None, reranker=None):
            self.embedder, self.reranker = None, None

        def close(self):
            pass

        def file_chunks(self, project, file):
            raise RuntimeError("Локальная база Qdrant занята другим процессом (имитация)")

        def batch_search(self, project, queries, **kw):
            files, chunks, sections = kw.get("files"), kw.get("chunks"), kw.get("sections")
            if files or chunks or (sections and sections != ["OOS"] and kw.get("top", 8) <= 2):
                raise RuntimeError("Локальная база Qdrant занята другим процессом (имитация)")
            if sections == ["OOS"]:
                return [[{"id": "v1", "score": 0.9, "text": WAS_VOL, "payload": {"file": VOL, "section": "OOS"}}]
                        for _ in queries]
            return [[{"id": "p1", "score": 0.8, "text": POS_TXT,
                      "payload": {"file": POS, "loc": "стр. 12", "section": "POS", "chunk_index": 9}}] for _ in queries]
    monkeypatch.setattr(B, "HybridRetriever", FakeRetr)

    def fake_chat_once(cfg, messages, **kw):          # ИИ цитирует «было» из того, что ему дали, — из ПОС
        return json.dumps({"answer": "Численность приведена в соответствие с ПОС.", "correction": "",
                           "edit_location": "Том 6.1, п. 3.2", "edit_was": POS_TXT,
                           "edit_shall": "Численность работающих составляет 52 человека.", "attachments": [],
                           "used_sources": [1], "confidence": "high", "missing_data": "", "volume_edits": {}},
                          ensure_ascii=False)
    monkeypatch.setattr(AI, "_chat_once", fake_chat_once)
    cfg = load_config()
    cfg.set("memory.enabled", False)
    cfg.set("retrieval.use_query_expansion", False)
    a = B._answer_pack("Д16", cfg, "линейный",
                       [Remark(number="7", text="Том 6.1, п. 3.2. Численность работающих не соответствует ПОС.")], [])[0]
    assert a["was_verified"] is False and (a.get("edit_was_src") or {}).get("file") != POS   # раньше: «подтверждено»
    assert "стр. 12" not in a["edit_location"]                # страница чужого документа не дописывается
    assert any("поиск по тому 6.1 не выполнен" in g for g in a["context_gaps"])
    assert "поиск выполнен не полностью" in review_flags(a, any_status=True)
