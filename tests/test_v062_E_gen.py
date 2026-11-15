# -*- coding: utf-8 -*-
"""v0.62, исполнитель E, D-15: генерация раздела — сбой ИИ/поиска не выдаётся за «данных нет», «Стоп» не затирает
полный документ, мусор ИИ не печатается как текст, подраздел без ссылок помечен. ИИ и поиск — заглушки."""
from __future__ import annotations

import re
import time
import types
import zipfile

import pytest


@pytest.fixture
def G():
    from pmoos.pipeline import section_gen
    return section_gen


GOOD = ("СТАТУС: ДОСТАТОЧНО\nУчасток расположен в Опочецком округе Псковской области вне населённых пунктов "
        "[ИЭИ.pdf, стр. 38]. Рельеф участка равнинный [ИЭИ.pdf, стр. 38].")
FRAG = "Участок расположен в Опочецком округе Псковской области вне населённых пунктов. Рельеф участка равнинный."


def _env(tmp_path, monkeypatch, name):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    from pmoos.projects import register_project
    register_project(name)

    def retrieve(q):
        return [{"text": FRAG, "payload": {"file": "ИЭИ.pdf", "loc": "стр. 38", "page_number": 38, "text": FRAG}}]
    return retrieve


def _unit(msgs) -> str:
    u = next((m["content"] for m in msgs if m["role"] == "user"), "")
    m = re.search(r"ПОДРАЗДЕЛ (\d+(?:\.\d+)?):", u)
    return m.group(1) if m else "?"


def _doc_text(path) -> str:
    from docx import Document
    d = Document(str(path))
    return "\n".join(p.text for p in d.paragraphs) + "\n" + "\n".join(
        c.text for t in d.tables for row in t.rows for c in row.cells)


def test_d15_ai_unavailable_is_failure_not_insufficient_data(G, tmp_path, monkeypatch):
    retrieve = _env(tmp_path, monkeypatch, "СБОЙ")

    def chat(cfg, msgs, **kw):
        raise RuntimeError("cohere: Error code: 429 - Too Many Requests | последний запасной: Request timed out.")
    out = G.run_section_gen("СБОЙ", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    st = G.read_state("СБОЙ")
    assert st["status"] == "partial" and "Сформировано 0 из 31" in st["message"]
    assert "31 — сбой ИИ/поиска" in st["message"] and "повторный запуск сделает только их" in st["message"]
    assert "НЕПОЛНЫЙ_0-из-31" in out.name
    txt = _doc_text(out)
    assert "сбой ИИ — модель недоступна" in txt and "429" in txt
    assert "недостаточными" not in txt                        # не «ИИ счёл данные недостаточными»
    assert "Повторите генерацию" in txt                       # ведомость: не «что добавить в базу»
    assert "ДОКУМЕНТ НЕПОЛНЫЙ" in txt


def test_d15_search_failure_is_not_no_data(G, tmp_path, monkeypatch):
    """Настоящий default_retriever, класс поиска бросает «база занята» — раньше «в базе нет данных» и «Готово»."""
    import sys
    _env(tmp_path, monkeypatch, "ПОИСК")
    msg = "Локальная база Qdrant занята другим процессом"

    class FakeRetr:
        def __init__(self, cfg):
            pass

        def batch_search(self, *a, **k):
            raise RuntimeError(msg)

        def _load_corpus(self, project):
            raise RuntimeError(msg)

        def close(self):
            pass
    fake = types.ModuleType("pmoos.retrieval.hybrid")
    fake.HybridRetriever = FakeRetr
    monkeypatch.setitem(sys.modules, "pmoos.retrieval.hybrid", fake)
    calls = []
    out = G.run_section_gen("ПОИСК", "OOS", chat=lambda c, m, **k: calls.append(1) or GOOD, object_type="линейный")
    txt = _doc_text(out)
    assert "сбой поиска по базе проекта" in txt and msg in txt
    assert "не найдено фрагментов" not in txt
    assert G.read_state("ПОИСК")["status"] == "partial" and not calls


def test_d15_failed_units_redone_only_on_rerun(G, tmp_path, monkeypatch):
    retrieve = _env(tmp_path, monkeypatch, "ПОВТОР")
    bad = {"2.3", "5.1", "6.2", "9.1", "11.2"}

    def chat(cfg, msgs, **kw):
        if _unit(msgs) in bad:
            raise RuntimeError("Connection error")
        return GOOD
    G.run_section_gen("ПОВТОР", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    assert G._partial_path("ПОВТОР").exists()                # готовые 26 сохранены для повтора
    assert "Сформировано 26 из 31; 5 — сбой" in G.read_state("ПОВТОР")["message"]
    calls = []
    out = G.run_section_gen("ПОВТОР", "OOS", retrieve=retrieve, chat=lambda c, m, **k: calls.append(_unit(m)) or GOOD,
                            object_type="линейный")
    assert sorted(calls) == sorted(bad)
    st = G.read_state("ПОВТОР")
    assert st["status"] == "done" and out.name == "ГЕНЕРАЦИЯ_OOS_ПОВТОР.docx"
    assert not G._partial_path("ПОВТОР").exists()


def test_d15_stop_writes_incomplete_file_and_keeps_full_document(G, tmp_path, monkeypatch):
    retrieve = _env(tmp_path, monkeypatch, "СТОП")
    full = G.run_section_gen("СТОП", "OOS", retrieve=retrieve, chat=lambda c, m, **k: GOOD, object_type="линейный")
    before = full.read_bytes()
    n = {"k": 0}

    def chat(cfg, msgs, **kw):
        n["k"] += 1
        if n["k"] == 3:
            G.stop_generation("СТОП")
        return GOOD
    G._partial_path("СТОП").unlink(missing_ok=True)
    out = G.run_section_gen("СТОП", "OOS", retrieve=retrieve, chat=chat, object_type="линейный")
    assert out != full and out.name == "ГЕНЕРАЦИЯ_OOS_СТОП_НЕПОЛНЫЙ_3-из-31.docx"
    assert full.read_bytes() == before                           # полный документ не тронут
    assert "ДОКУМЕНТ НЕПОЛНЫЙ: генерация остановлена — сформировано 3 из 31" in _doc_text(out)
    assert G.read_state("СТОП")["status"] == "paused"


GARBAGE = {
    "1": "<!doctype html><meta charset=\"utf-8\"><title>403</title>403 Forbidden",
    "2.1": '{"error": {"code": "1305", "message": "The service may be temporarily overloaded"}}',
    "2.2": "Извините, я не могу выполнить этот запрос. Пожалуйста, уточните задачу и предоставьте данные.",
    "2.3": "I'm sorry, but I cannot help with that request. As an AI language model I do not have access. " * 2,
    "2.5": "### Гидрогеологические условия",
    "2.6": ("Конечно! Вот подраздел, который вы просили. Надеюсь, это поможет вам в работе над проектной "
            "документацией. Если нужно что-то изменить — дайте знать, я с радостью помогу доработать текст."),
    "2.7": "null",
    "2.8": "Traceback (most recent call last):\n  File \"server.py\", line 10\nKeyError: 'choices'",
    "3": "СТАТУС: ДОСТАТОЧНО\n" + "Участок расположен в Опочецком округе Псковской области у дороги. " * 12,
}


def test_d15_incoherent_answers_become_placeholders(G, tmp_path, monkeypatch):
    retrieve = _env(tmp_path, monkeypatch, "МУСОР")
    out = G.run_section_gen("МУСОР", "OOS", retrieve=retrieve, chat=lambda c, m, **k: GARBAGE.get(_unit(m), GOOD),
                            object_type="линейный")
    txt = _doc_text(out)
    for bad in ("403 Forbidden", "temporarily overloaded", "Извините, я не могу", "I'm sorry", "Надеюсь, это поможет",
                "KeyError", "Traceback"):
        assert bad not in txt, bad
    assert txt.count("в ответе ИИ нет связного текста") >= 9
    assert "одна и та же фраза повторена" in txt
    assert "Рельеф участка равнинный" in txt                     # нормальные подразделы на месте
    assert G.read_state("МУСОР")["status"] == "partial"


def test_d15_answer_without_status_accepted_only_if_coherent(G, tmp_path, monkeypatch, capsys):
    retrieve = _env(tmp_path, monkeypatch, "БЕЗСТАТУСА")
    plain = GOOD.split("\n", 1)[1]                               # связный текст со ссылками, но без «СТАТУС»
    out = G.run_section_gen("БЕЗСТАТУСА", "OOS", retrieve=retrieve, chat=lambda c, m, **k: plain,
                            object_type="линейный")
    assert "Рельеф участка равнинный" in _doc_text(out)
    assert "нет строки «СТАТУС»" in capsys.readouterr().out      # не молча
    short = "Основной источник загрязнения атмосферы на участке — автотранспорт."
    assert G._incoherent(short) == ""                            # со строкой «СТАТУС» — как раньше
    assert "СТАТУС" in G._incoherent(short, strict=True)         # без статуса и без содержания — не текст
    assert G._incoherent("Сведения приняты.") == "слишком короткий ответ без ссылок на источники"


def test_d15_no_refs_mark(G):
    t = "Основной источник загрязнения — автотранспорт. Выбросы не нормируются."
    m = G.mark_no_refs(t)
    assert m.startswith("◈ ПРОВЕРИТЬ: в подразделе нет ни одной ссылки на исходные данные") and m.endswith(t)
    assert G.mark_no_refs("Рельеф равнинный [ИЭИ.pdf, стр. 38].") == "Рельеф равнинный [ИЭИ.pdf, стр. 38]."
    assert G.mark_no_refs("◈ ВНЕСТИ: данные о фоне.") == "◈ ВНЕСТИ: данные о фоне."   # одни пометки — не трогаем
    r = {"n": "5.2", "text": m}
    assert any("нет ни одной ссылки" in c for c in G._checks_of(r))  # пометка и в ведомости «◈ ПРОВЕРИТЬ»


def test_d15_docx_write_is_atomic(G, tmp_path, monkeypatch):
    _env(tmp_path, monkeypatch, "АТОМ")
    res = [{"n": "2.1", "chapter": "Местоположение", "level": 2, "sources": [],
            "text": "Участок расположен в Опочецком округе [ИЭИ.pdf, стр. 38]. " * 40}]
    out = G._write_docx("АТОМ", "OOS", "ПМООС", res, "")
    before = out.read_bytes()
    orig = zipfile.ZipFile.writestr
    k = {"n": 0}

    def boom(self, *a, **kw):
        k["n"] += 1
        if k["n"] >= 4:
            raise OSError(28, "No space left on device")
        return orig(self, *a, **kw)
    monkeypatch.setattr(zipfile.ZipFile, "writestr", boom)
    with pytest.raises(OSError):
        G._write_docx("АТОМ", "OOS", "ПМООС", res, "")
    assert out.read_bytes() == before
    assert sorted(p.name for p in out.parent.iterdir()) == [out.name]


def test_d15_incoherent_linear_time(G):
    junk = ("аб " * 20000) + ("\n" * 20000) + ("извините " * 3000) + (" " * 20000)
    t0 = time.time()
    G._incoherent(junk, strict=True)
    G.mark_no_refs(junk)
    assert time.time() - t0 < 1.0
