# -*- coding: utf-8 -*-
"""v0.63, исполнитель D («тихие падения»), остатки D-16: путь «🔁 Дозаполнить N ответов» записывает модель, итог
называет ответы без ИИ, пульс не затирает итоговое состояние, фоновый процесс не затирает настройки."""
from __future__ import annotations

import json
import os
import pathlib
import threading

import pytest

VOL = "Раздел ПД №6_ООС_том 6.1.pdf"


def _env(monkeypatch, project: str, remarks: list):
    """Объект с двумя-тремя замечаниями, поиск и ИИ — заглушки (без сети и моделей)."""
    from pmoos.config import load_config
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    monkeypatch.setenv("GROQ_API_KEY", "FAKE-NOT-REAL")
    paths = project_paths(project)
    paths["index_state"].write_text(json.dumps({"status": "done", "total_chunks": 10, "files": {
        f"tmp_uploads/{VOL}": {"section": "OOS", "chunks": 10}}}, ensure_ascii=False), encoding="utf-8")
    paths["remarks_dir"].mkdir(parents=True, exist_ok=True)
    rp = paths["remarks_dir"] / "замечания.txt"
    rp.write_text("x", encoding="utf-8")

    class FakeRetr:
        def __init__(self, cfg, embedder=None, store=None, reranker=None):
            self.embedder, self.reranker = None, None

        def close(self):
            pass

        def file_chunks(self, project, file):
            return []

        def batch_search(self, project, queries, **kw):
            return [[{"id": "v1", "score": 0.9, "text": "Численность работающих составляет 45 человек.",
                      "payload": {"file": VOL, "loc": "стр. 7", "section": "OOS", "chunk_index": 1}}] for _ in queries]
    monkeypatch.setattr(B, "HybridRetriever", FakeRetr)
    monkeypatch.setattr(B, "load_remarks", lambda path, cfg=None: list(remarks))
    cfg = load_config()
    cfg.set("ai.default_provider", "groq")
    cfg.set("ai.providers.groq.answer", "qwen/qwen3.8-27b")
    cfg.set("ai.fallback_provider", "")
    cfg.set("memory.enabled", False)
    cfg.set("retrieval.use_query_expansion", False)
    cfg.set("ai.use_cache", False)
    return cfg, rp


def _answer_json(text: str) -> str:
    return json.dumps({"answer": text, "correction": "", "edit_location": "", "edit_was": "", "edit_shall": "",
                       "attachments": [], "used_sources": [1], "confidence": "high", "missing_data": "",
                       "volume_edits": {}}, ensure_ascii=False)


def _msgs_text(args, kwargs) -> str:
    for v in list(args) + list(kwargs.values()):
        if isinstance(v, list) and v and isinstance(v[0], dict) and "content" in v[0]:
            return "\n".join(str(m.get("content")) for m in v)
    return ""


def test_d16_refill_path_records_model_and_names_answers_without_ai(monkeypatch):
    from pmoos.core import ai_providers as AI
    import pmoos.core.health as H
    from pmoos.ingest.remarks import Remark
    from pmoos.pipeline import block1_answers as B
    remarks = [Remark(number="1", text="Замечание ПЕРВОЕ: уточнить численность."),
               Remark(number="2", text="Замечание ВТОРОЕ: уточнить численность работающих."),
               Remark(number="3", text="Замечание ТРЕТЬЕ: уточнить режим работы.")]
    cfg, rp = _env(monkeypatch, "Д16доз", remarks)
    monkeypatch.setattr(H, "read_health", lambda: {})
    monkeypatch.setattr(H, "fallback_order", lambda cfg: [])
    # прошлый прогон: №1 принят экспертом, №2 и №3 — без ответа ИИ (заглушки), как после сбоя провайдера
    B._save("Д16доз", {"answers": [
        {"number": "1", "remark": remarks[0].text, "answer": "Принятый ответ.", "status": "accepted"},
        {"number": "2", "remark": remarks[1].text, "answer": "", "needs_ai": True, "status": "proposed",
         "error": "429"},
        {"number": "3", "remark": remarks[2].text, "answer": "", "needs_ai": True, "status": "proposed",
         "error": "429"}]})
    seen = {"2": 0, "3": 0}

    def fake(base, key, model, *a, **k):
        txt = _msgs_text(a, k)
        if "ВТОРОЕ" in txt:                         # первый ответ — не JSON, повтор — годный (путь «Повтор JSON»)
            seen["2"] += 1
            return "Вот ответ: численность 45 человек" if seen["2"] == 1 else _answer_json("Численность — 45 человек.")
        seen["3"] += 1
        return "Извините, не могу ответить."         # №3: ИИ так и не дал разбираемого ответа
    monkeypatch.setattr(AI, "_openai_like", fake)
    out = B.run_block1("Д16доз", cfg, remarks_path=rp, object_type="линейный")     # = кнопка «🔁 Дозаполнить 2 ответов»
    by = {str(a["number"]): a for a in out["answers"]}
    assert by["1"]["answer"] == "Принятый ответ." and by["1"]["status"] == "accepted" and "ai_model" not in by["1"]
    assert by["2"]["answer"].startswith("Численность — 45") and not by["2"].get("needs_ai")
    assert by["2"]["ai_model"] == "groq · qwen/qwen3.8-27b"                    # модель записана и в пути дозаполнения
    assert seen["2"] == 2
    assert by["3"].get("needs_ai") is True
    assert out["provenance"]["answer_models"].get("groq · qwen/qwen3.8-27b", 0) >= 1
    st = B.read_answers_state("Д16доз")
    assert st["status"] == "done" and st["message"].startswith("Готово: 3 ответов.")
    assert "без ответа ИИ: 1" in st["message"] and "Дозаполнить" in st["message"]   # раньше — просто «Готово: 3 ответов.»
    # все ответы получены — итог без приписки
    monkeypatch.setattr(AI, "_openai_like", lambda *a, **k: _answer_json("Режим работы — односменный."))
    out2 = B.run_block1("Д16доз", cfg, remarks_path=rp, object_type="линейный")
    by2 = {str(a["number"]): a for a in out2["answers"]}
    assert by2["3"]["ai_model"] == "groq · qwen/qwen3.8-27b" and not by2["3"].get("needs_ai")
    assert by2["2"]["answer"] == by["2"]["answer"]                    # готовый ответ не переспрашивается
    assert B.read_answers_state("Д16доз")["message"] == "Готово: 3 ответов."


def _race(monkeypatch, mod, read_name, write, start_beat, project):
    """Пульс прочитал «running»; в этот миг главный поток пишет итог. Итог не должен быть затёрт."""
    import time as _time
    real_read = getattr(mod, read_name)
    real_sleep = _time.sleep
    fired = {"n": 0}
    writer: list = []

    def read_hook(p):
        st = real_read(p)
        if threading.current_thread().name == "beat-under-test" or fired["n"] == 0 and \
                threading.current_thread() is not threading.main_thread():
            if fired["n"] == 0:
                fired["n"] = 1
                t = threading.Thread(target=lambda: write(project, dict(st, status="done", pid=0, message="ИТОГ")))
                t.start()
                writer.append(t)
                t.join(0.4)                          # без замка итог успевает записаться здесь, до записи пульса
        return st
    monkeypatch.setattr(mod, read_name, read_hook)
    monkeypatch.setattr(_time, "sleep", lambda s: real_sleep(0.05 if s == 5 else s))
    write(project, {"status": "running", "pid": os.getpid(), "message": "Пакет 1…", "total": 3, "done": 1})
    start_beat(project)
    for _ in range(100):
        if writer and not writer[0].is_alive():
            break
        real_sleep(0.05)
    real_sleep(0.3)
    monkeypatch.setattr(mod, read_name, real_read)
    return real_read(project)


def test_d16_answers_heartbeat_does_not_overwrite_final_state(monkeypatch):
    from pmoos.pipeline import block1_answers as B
    st = _race(monkeypatch, B, "read_answers_state", B.write_answers_state, B._start_ans_heartbeat, "Пульс")
    assert st["status"] == "done" and st["message"] == "ИТОГ"        # на v0.62: снова «running» — потом «прервался»


def test_d16_generation_heartbeat_does_not_overwrite_final_state(monkeypatch):
    from pmoos.pipeline import section_gen as G
    st = _race(monkeypatch, G, "read_state", G.write_state, G._heartbeat, "ПульсГен")
    assert st["status"] == "done" and st["message"] == "ИТОГ"


def test_d16_background_model_update_keeps_settings_changed_meanwhile(monkeypatch):
    """Фоновый процесс (ответы идут час) запомнил настройки при старте. Пользователь за это время сменил раздел.
    Когда процесс записывал «проверенная модель сработала», он сохранял ВСЮ свою копию — раздел возвращался."""
    from pmoos.config import load_config
    from pmoos.core import ai_providers as AI
    import pmoos.core.health as H
    monkeypatch.setenv("GROQ_API_KEY", "FAKE-NOT-REAL")
    base = load_config()
    base.set("target_section", "OOS")
    base.set("ai.providers.groq.answer", "openai/gpt-oss-120b")
    base.set("ai.fallback_provider", "")
    base.save()
    cfg = load_config()                              # копия фонового процесса
    user = load_config()                             # пользователь в СЕРВИСЕ сменил раздел, пока процесс работал
    user.set("target_section", "IEI")
    user.save()
    monkeypatch.setattr(H, "read_health", lambda: {"groq": {"best_model": "openai/gpt-oss-20b"}})
    monkeypatch.setattr(H, "fallback_order", lambda cfg: [])

    def fake(base_url, key, model, *a, **k):
        if model == "openai/gpt-oss-120b":
            raise AI.LLMError("404 model not found")
        return '{"answer": "ok"}'
    monkeypatch.setattr(AI, "_openai_like", fake)
    AI.batch_chat(cfg, [[{"role": "user", "content": "вопрос"}]], provider="groq", role="answer", json_mode=True,
                  use_cache=False)
    disk = load_config()
    assert disk.get("target_section") == "IEI"                        # на v0.62: снова «OOS»
    assert disk.get("ai.providers.groq.answer") == "openai/gpt-oss-20b"  # сама находка записана
    assert cfg.get("ai.providers.groq.answer") == "openai/gpt-oss-20b"
    # модель этой роли за это время сменил сам пользователь — его выбор не затирается
    user = load_config()
    user.set("ai.providers.groq.answer", "vybor-polzovatelya")
    user.save()
    cfg2 = load_config()
    cfg2.set("ai.providers.groq.answer", "openai/gpt-oss-120b")           # копия процесса — ещё со старой моделью
    AI.batch_chat(cfg2, [[{"role": "user", "content": "вопрос 2"}]], provider="groq", role="answer", json_mode=True,
                  use_cache=False)
    assert load_config().get("ai.providers.groq.answer") == "vybor-polzovatelya"


def test_config_save_survives_interrupted_write(monkeypatch):
    from pmoos.config import load_config, config_path
    cfg = load_config()
    cfg.set("target_section", "IEI")
    cfg.save()
    real = pathlib.Path.write_text

    def half(self, data, *a, **k):
        if self.name.startswith("config.yaml"):
            real(self, data[: len(data) // 3], *a, **k)               # запись оборвалась (нет места, сбой диска)
            raise OSError(28, "No space left on device")
        return real(self, data, *a, **k)
    monkeypatch.setattr(pathlib.Path, "write_text", half)
    cfg.set("target_section", "OOS")
    with pytest.raises(OSError):
        cfg.save()
    monkeypatch.setattr(pathlib.Path, "write_text", real)
    assert load_config().get("target_section") == "IEI"               # на v0.62: обрезанный файл → настройки по умолчанию
    assert not list(config_path().parent.glob("config.yaml.*.tmp"))
