# -*- coding: utf-8 -*-
"""v0.63, исполнитель D, круг 2 (замечание проверки R-D63-01): «♻ Переиндексировать заново» стирает базу по-настоящему —
и без сверки теряло документы, исходников которых уже нет в загрузках (после индексации программа их удаляет).

Опыт проверяющего: в базе тома 6.1 и 6.2, загружен 6.3, нажата кнопка — в базе остался только 6.3 и «Индексация
завершена». Теперь база не стирается, пока все её документы не лежат в загрузках либо пользователь явно не подтвердил
именно этот перечень потерь."""
from __future__ import annotations

import json
import unicodedata

import pytest


# ─────────────────────────── правило сверки имён (без базы) ───────────────────────────
def test_compare_all_present_and_plain_missing():
    from pmoos.index import reindex_guard as RG
    base = {"Том 6.1.pdf": "", "Том 6.2.pdf": ""}
    r = RG.compare(base, [("Том 6.1.pdf", 10), ("Том 6.2.pdf", 10), ("Том 6.3.pdf", 10)])
    assert r["lost"] == [] and r["sig"] == "" and (r["in_base"], r["in_uploads"]) == (2, 3)
    r = RG.compare(base, [("Том 6.3.pdf", 10)])
    assert r["lost"] == ["Том 6.1.pdf", "Том 6.2.pdf"] and len(r["sig"]) == 12
    assert RG.compare(base, [("Том 6.2.pdf", 10)])["sig"] != r["sig"]       # подпись — именно этого перечня
    assert RG.compare({}, [("Том 6.3.pdf", 10)])["lost"] == []              # в базе пусто — терять нечего


def test_compare_is_tolerant_to_case_letters_form_and_spaces_but_not_more():
    from pmoos.index import reindex_guard as RG
    nfd = unicodedata.normalize("NFD", "Раздел ПД №6 Мероприятий.pdf")       # «й» двумя знаками (так пишет macOS)
    assert nfd != "Раздел ПД №6 Мероприятий.pdf"
    ok = RG.compare({"Раздел ПД №6 Мероприятий.pdf": "", "ТОМ 6.1.PDF": "", "папка\\Отчёт  ИЭИ.docx": ""},
                    [(nfd, 5), ("том 6.1.pdf", 5), ("папка/Отчёт ИЭИ.docx", 5)])
    assert ok["lost"] == []
    # соседние случаи, где сходство только кажущееся, — «не стирать, спросить»
    assert RG.compare({"Том 6.1.pdf": ""}, [("Том 6.1 (2).pdf", 5)])["lost"] == ["Том 6.1.pdf"]
    assert RG.compare({"Том 6.1.pdf": ""}, [("Том 6.1.docx", 5)])["lost"] == ["Том 6.1.pdf"]
    assert RG.compare({"Том 6.1.pdf": ""}, [("Том 6.10.pdf", 5)])["lost"] == ["Том 6.1.pdf"]
    assert RG.compare({"Том 6.1.pdf": ""}, [("Том 6.1.pdf", 0)])["lost"] == ["Том 6.1.pdf"]      # пустой файл — не замена


def test_compare_converted_doc_and_same_name_in_two_folders():
    from pmoos.index import reindex_guard as RG
    # исходник .doc когда-то попал в базу под своим именем, сейчас в загрузках лежит его перевод
    assert RG.compare({"Пояснительная записка.doc": ""}, [("Пояснительная записка (из doc).docx", 5)])["lost"] == []
    assert RG.compare({"Справка.rtf": ""}, [("справка (из RTF).docx", 5)])["lost"] == []
    assert RG.compare({"ПЗ (из doc).docx": ""}, [("ПЗ (из doc).docx", 5)])["lost"] == []          # повторная загрузка
    # а вот это — не тот же документ наверняка: спросить
    assert RG.compare({"ПЗ (из doc).docx": ""}, [("ПЗ.docx", 5)])["lost"] == ["ПЗ (из doc).docx"]
    assert RG.compare({"ПЗ.doc": ""}, [("ПЗ.docx", 5)])["lost"] == ["ПЗ.doc"]
    assert RG.compare({"ПЗ.doc": ""}, [("ПЗ (из pdf).docx", 5)])["lost"] == ["ПЗ.doc"]
    # два разных документа с одним именем в разных папках: один файл загрузок покрывает один документ
    two = {"ИЭИ/Том 1.pdf": "", "ИГИ/Том 1.pdf": ""}
    assert len(RG.compare(two, [("Том 1.pdf", 5)])["lost"]) == 1
    assert RG.compare(two, [("ИГИ/Том 1.pdf", 5), ("ИЭИ/Том 1.pdf", 5)])["lost"] == []
    assert RG.compare(two, [("Том 1.pdf", 5), ("ИГИ/Том 1.pdf", 5)])["lost"] == []
    # круг 3 (R2-02): одноимённый файл из ДРУГОЙ папки — не тот же документ наверняка: спросить
    assert RG.compare(two, [("Том 1.pdf", 5), ("копия/Том 1.pdf", 5)])["lost"] == ["ИЭИ/Том 1.pdf"]


def test_compare_same_content_under_another_name_and_message_text():
    from pmoos.index import reindex_guard as RG
    shas = {"Новое имя.pdf": "aaa", "Другой.pdf": "bbb"}
    r = RG.compare({"Старое имя.pdf": "aaa"}, [("Новое имя.pdf", 5), ("Другой.pdf", 5)], sha_of=shas.get)
    assert r["lost"] == []                                                # тот же файл под другим именем
    r = RG.compare({"Старое имя.pdf": "ccc"}, [("Новое имя.pdf", 5)], sha_of=shas.get)
    assert r["lost"] == ["Старое имя.pdf"]
    r = RG.compare({"Старое имя.pdf": ""}, [("Новое имя.pdf", 5)], sha_of=shas.get)   # отпечатка в реестре нет — спросить
    assert r["lost"] == ["Старое имя.pdf"]
    blk = RG.compare({f"папка/Том {i}.pdf": "" for i in range(1, 14)}, [("Том 99.pdf", 5)])
    msg = RG.message(blk)
    assert msg.startswith("В базе 13 документов, в загрузках 1 файл. После переиндексации из поиска пропадут 13: ")
    assert "«Том 1.pdf»" in msg and "и ещё 3" in msg and "папка" not in msg and msg.count("«") == 10
    assert "Загрузите эти файлы снова" in msg and "подтвердите, что они больше не нужны" in msg
    one = RG.message(RG.compare({"Том 6.1.pdf": "", "Том 6.2.pdf": ""}, [("Том 6.2.pdf", 5), ("Том 6.3.pdf", 5)]))
    assert one.startswith("В базе 2 документа, в загрузках 2 файла. После переиндексации из поиска пропадёт 1: «Том 6.1.pdf».")


# ─────────────────────────── настоящая индексация на своей маленькой базе ───────────────────────────
def _sandbox_only():
    """Страховка: помощники этого файла пишут в каталог данных и открывают базу — только во временной папке теста."""
    import os
    from pathlib import Path
    from pmoos.paths import data_root
    real = (Path.home() / ".pmoos-rag").resolve()
    here = Path(data_root()).resolve()
    assert os.environ.get("PMOOS_DATA_DIR") and here != real and real not in here.parents, \
        f"тест вышел из песочницы: каталог данных {here}"


def _env(monkeypatch):
    _sandbox_only()
    import numpy as np
    import pmoos.index.indexer as I
    import pmoos.index.embeddings as E
    import pmoos.data.registry as R

    class FakeEmbedder:
        def __init__(self, cfg):
            self.dim = 8

        def embed_documents(self, texts, **k):
            return np.random.default_rng(1).random((len(texts), 8), dtype=np.float32)
    monkeypatch.setattr(E, "Embedder", FakeEmbedder)
    monkeypatch.setattr(I, "_hf_model_cached", lambda name: True)
    monkeypatch.setattr(R, "extract_from_index", lambda project, cfg=None, **k: {})
    monkeypatch.setattr(R, "summary", lambda project: {"заполнено": 0})
    return I


def _put(project: str, fname: str, text: str):
    _sandbox_only()
    from pmoos.paths import project_paths
    up = project_paths(project)["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    (up / fname).write_text(text * 60, encoding="utf-8")
    return up


def _base(project: str) -> set:
    _sandbox_only()
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    store = V.VectorStore(load_config(), dim=8)
    try:
        return store.existing_files(project)
    finally:
        store.close()


def _two_volumes_then_third(I, project: str):
    """Опыт проверяющего: том 6.1 → индексация; том 6.2 → индексация (исходники программа удаляет); загружен 6.3."""
    import pmoos.index.vectorstore as V
    up = _put(project, "Том 6.1.txt", "Протяжённость участка первого комплекса 5,92 км. ")
    I.run_indexing(project)
    V._close_all()
    _put(project, "Том 6.2.txt", "Площадь отвода второго комплекса 14,1 га. ")
    I.run_indexing(project)
    V._close_all()
    assert _base(project) == {"Том 6.1.txt", "Том 6.2.txt"} and not list(up.iterdir())
    _put(project, "Том 6.3.txt", "Численность работающих третьего комплекса 45 человек. ")
    return up


def test_reindex_does_not_erase_documents_missing_from_uploads_without_confirmation(monkeypatch):
    import pmoos.index.vectorstore as V
    I = _env(monkeypatch)
    try:
        _two_volumes_then_third(I, "Опыт")
        st = I.run_indexing("Опыт", reindex=True)                 # кнопка «♻ Переиндексировать заново»
        V._close_all()
        assert _base("Опыт") == {"Том 6.1.txt", "Том 6.2.txt"}    # на f29a14b: {"Том 6.3.txt"} и «Индексация завершена»
        blk = st["reindex_blocked"]
        assert st["status"] == "paused" and blk["lost"] == ["Том 6.1.txt", "Том 6.2.txt"]
        assert "Переиндексация не начата" in st["message"] and "База пока не тронута" in st["message"]
        assert "В базе 2 документа, в загрузках 1 файл" in st["message"] and "«Том 6.1.txt», «Том 6.2.txt»" in st["message"]
        assert set(st["files"]) == {"Том 6.1.txt", "Том 6.2.txt"}  # реестр проиндексированного тоже цел
        # чужая или устаревшая подпись — не подтверждение
        st = I.run_indexing("Опыт", reindex=True, confirm_lost="000000000000")
        V._close_all()
        assert st["status"] == "paused" and _base("Опыт") == {"Том 6.1.txt", "Том 6.2.txt"}
        # обычная «▶ Индексировать» после отказа просто добавляет новый том и снимает отказ
        st = I.run_indexing("Опыт")
        V._close_all()
        assert st["status"] == "done" and "reindex_blocked" not in st
        assert _base("Опыт") == {"Том 6.1.txt", "Том 6.2.txt", "Том 6.3.txt"}
    finally:
        V._close_all()


def test_reindex_erases_only_with_exact_confirmation_and_it_does_not_stick(monkeypatch):
    import pmoos.index.vectorstore as V
    I = _env(monkeypatch)
    try:
        _two_volumes_then_third(I, "Опыт2")
        sig = I.run_indexing("Опыт2", reindex=True)["reindex_blocked"]["sig"]
        V._close_all()
        st = I.run_indexing("Опыт2", reindex=True, confirm_lost=sig)     # второе, явное подтверждение
        V._close_all()
        assert st["status"] == "done" and "reindex_blocked" not in st
        assert _base("Опыт2") == {"Том 6.3.txt"} and set(st["files"]) == {"Том 6.3.txt"}
        # подтверждение не «залипает»: следующая переиндексация с новым файлом снова спрашивает
        _put("Опыт2", "Том 6.4.txt", "Режим работы четвёртого комплекса односменный. ")
        st = I.run_indexing("Опыт2", reindex=True)
        V._close_all()
        assert st["status"] == "paused" and st["reindex_blocked"]["lost"] == ["Том 6.3.txt"]
        assert st["reindex_blocked"]["sig"] != sig and _base("Опыт2") == {"Том 6.3.txt"}
        st = I.run_indexing("Опыт2", reindex=True, confirm_lost=sig)     # прежняя подпись к новому перечню не подходит
        V._close_all()
        assert st["status"] == "paused" and _base("Опыт2") == {"Том 6.3.txt"}
    finally:
        V._close_all()


def test_reindex_proceeds_without_questions_when_all_documents_are_in_uploads(monkeypatch):
    import pmoos.index.vectorstore as V
    I = _env(monkeypatch)
    try:
        _put("Полный", "Том 6.1.txt", "Протяжённость участка 5,92 км. ")
        I.run_indexing("Полный")
        V._close_all()
        # том загружен повторно под тем же именем (новая редакция, другой регистр букв в имени) + ещё один
        _put("Полный", "ТОМ 6.1.TXT", "Протяжённость участка по новой редакции 6,10 км. ")
        _put("Полный", "Том 6.2.txt", "Площадь отвода 14,1 га. ")
        st = I.run_indexing("Полный", reindex=True)
        V._close_all()
        assert st["status"] == "done" and "reindex_blocked" not in st
        assert {f.casefold() for f in _base("Полный")} == {"том 6.1.txt", "том 6.2.txt"}
        # объект без базы: стирать нечего — вопросов нет
        _put("Новый", "А.txt", "Текст нового объекта. ")
        assert I.run_indexing("Новый", reindex=True)["status"] == "done"
        V._close_all()
        assert _base("Новый") == {"А.txt"}
    finally:
        V._close_all()


def test_reindex_checks_the_base_itself_and_refuses_when_check_fails(monkeypatch):
    import pmoos.index.vectorstore as V
    from pmoos.index import reindex_guard as RG
    from pmoos.paths import project_paths
    I = _env(monkeypatch)
    try:
        _two_volumes_then_third(I, "Расхожд")
        # реестр проиндексированного потерян (файл состояния заменён пустым), а фрагменты в базе лежат
        sp = project_paths("Расхожд")["index_state"]
        sp.write_text(json.dumps({"status": "done", "files": {}}), encoding="utf-8")
        assert RG.check("Расхожд")["lost"] == []                  # по реестру терять нечего…
        st = I.run_indexing("Расхожд", reindex=True)
        V._close_all()
        assert st["status"] == "paused" and st["reindex_blocked"]["lost"] == ["Том 6.1.txt", "Том 6.2.txt"]   # …по базе — есть
        assert _base("Расхожд") == {"Том 6.1.txt", "Том 6.2.txt"}
        # базу не удалось прочитать — не стирать, сказать причину
        real = V.VectorStore.existing_files
        monkeypatch.setattr(V.VectorStore, "existing_files",
                            lambda self, project: (_ for _ in ()).throw(RuntimeError("база не читается (имитация)")))
        st = I.run_indexing("Расхожд", reindex=True, confirm_lost=st["reindex_blocked"]["sig"])
        V._close_all()
        monkeypatch.setattr(V.VectorStore, "existing_files", real)
        assert st["status"] == "paused" and "не удалось сверить" in st["message"] and "база не читается" in st["message"]
        assert "reindex_blocked" not in st and _base("Расхожд") == {"Том 6.1.txt", "Том 6.2.txt"}
    finally:
        V._close_all()


# ─────────────────────────── сервер, фоновый запуск, командная строка ───────────────────────────
def _registry(project: str, files: dict, **extra):
    from pmoos.index import indexer as I
    I.write_state(project, dict({"status": "done", "pid": 0, "files": {
        k: {"status": "done", "chunks": v} for k, v in files.items()}}, **extra))


def test_server_reindex_asks_first_and_passes_confirmation_only_for_this_run(monkeypatch):
    import app.gui.server as S
    import pmoos.index.indexer as I
    calls = []
    monkeypatch.setattr(I, "start_background", lambda p, **k: (calls.append(k), 4321)[1])
    _registry("Срв", {"Том 6.1.pdf": 10, "Том 6.2.pdf": 12, "Пустой.pdf": 0})
    _put("Срв", "Том 6.3.pdf", "x")
    r = S.api_index({}, {"project": "Срв", "action": "reindex"})
    nc = r["need_confirm"]
    assert "pid" not in r and not calls                           # процесс не запущен, база не тронута
    assert nc["lost"] == ["Том 6.1.pdf", "Том 6.2.pdf"] and (nc["in_base"], nc["in_uploads"]) == (2, 1)
    assert "пропадут 2: «Том 6.1.pdf», «Том 6.2.pdf»" in nc["message"]
    assert "need_confirm" in S.api_index({}, {"project": "Срв", "action": "reindex", "confirm_lost": "не-та"})
    assert "need_confirm" in S.api_index({}, {"project": "Срв", "action": "reindex", "confirm_lost": ""})
    assert not calls
    r = S.api_index({}, {"project": "Срв", "action": "reindex", "confirm_lost": nc["sig"]})
    assert r == {"pid": 4321} and calls[-1]["reindex"] is True and calls[-1]["confirm_lost"] == nc["sig"]
    r = S.api_index({}, {"project": "Срв", "action": "reindex"})          # следующий раз — снова вопрос
    assert "need_confirm" in r and len(calls) == 1
    # обычная индексация и переиндексация «все документы на месте» идут без вопросов
    assert S.api_index({}, {"project": "Срв", "action": "start"}) == {"pid": 4321}
    assert calls[-1]["reindex"] is False and calls[-1]["confirm_lost"] == ""
    _put("Срв", "том 6.1.PDF", "x")
    _put("Срв", "Том 6.2.pdf", "x")
    assert S.api_index({}, {"project": "Срв", "action": "reindex"}) == {"pid": 4321}
    assert calls[-1]["reindex"] is True and calls[-1]["confirm_lost"] == ""


def test_server_reindex_refuses_when_registry_unreadable_and_handles_block_from_indexer(monkeypatch):
    import app.gui.server as S
    import pmoos.index.indexer as I
    from pmoos.paths import project_paths
    calls = []
    monkeypatch.setattr(I, "start_background", lambda p, **k: (calls.append(k), 77)[1])
    _put("Бит", "Том.pdf", "x")
    project_paths("Бит")["index_state"].write_text('{"status": "done", "files": {"Том 6.1.pdf": {"sta', encoding="utf-8")
    with pytest.raises(RuntimeError) as ei:                       # реестр не читается — отказ, не стирание
        S.api_index({}, {"project": "Бит", "action": "reindex"})
    assert "база не тронута" in str(ei.value) and "реестр проиндексированных файлов" in str(ei.value) and not calls
    # отказ, записанный самим процессом индексации (документ есть в базе, но не в реестре): страница получает его из
    # состояния, подтверждение этой подписи сервер пропускает, «Отмена» убирает отказ
    blk = {"in_base": 1, "in_uploads": 1, "lost": ["Забытый.pdf"], "sig": "abcabcabcabc", "message": "В базе 1 документ…"}
    _registry("Забыт", {}, reindex_blocked=blk)
    _put("Забыт", "Том.pdf", "x")
    assert S.api_index_state({"project": "Забыт"}, None)["reindex_blocked"] == blk
    assert S.api_index({}, {"project": "Забыт", "action": "reindex", "confirm_lost": "abcabcabcabc"}) == {"pid": 77}
    assert calls[-1]["confirm_lost"] == "abcabcabcabc" and "reindex_blocked" not in I.read_state("Забыт")
    _registry("Забыт", {}, reindex_blocked=blk)
    assert S.api_index({}, {"project": "Забыт", "action": "reindex_cancel"}) == {"ok": True}
    st = I.read_state("Забыт")
    assert "reindex_blocked" not in st and "база не изменена" in st["message"]


def test_command_line_reindex_needs_explicit_confirmation_flag(monkeypatch):
    import sys
    import pmoos.index.indexer as I
    seen = []
    monkeypatch.setattr(I, "run_indexing", lambda project, **k: seen.append((project, k)))
    monkeypatch.setattr(I, "_start_heartbeat", lambda project: None)
    monkeypatch.setattr(sys, "argv", ["indexer", "--project", "КС", "--reindex"])
    assert I._main() == 0
    assert seen[-1][1]["reindex"] is True and seen[-1][1]["confirm_lost"] == ""       # без флага — run_indexing сам откажет
    monkeypatch.setattr(sys, "argv", ["indexer", "--project", "КС", "--reindex", "--confirm-lost", "abcabcabcabc"])
    assert I._main() == 0 and seen[-1][1]["confirm_lost"] == "abcabcabcabc"
    # фоновый запуск из интерфейса передаёт подпись только при переиндексации с подтверждением
    args = []

    class P:
        pid = 5

        def poll(self):
            return None
    monkeypatch.setattr(I.subprocess, "Popen", lambda a, **k: (args.append(a), P())[1])
    import pmoos.core.bgcheck as BG
    monkeypatch.setattr(BG, "watch_start", lambda *a, **k: None)
    _put("КС", "Том.pdf", "x")
    I.start_background("КС", reindex=True, confirm_lost="abcabcabcabc")
    assert args[-1][-3:] == ["--reindex", "--confirm-lost", "abcabcabcabc"]
    I.write_state("КС", {"status": "idle"})
    I.start_background("КС", reindex=True)
    assert args[-1][-1] == "--reindex" and "--confirm-lost" not in args[-1]
    I.write_state("КС", {"status": "idle"})
    I.start_background("КС", confirm_lost="abcabcabcabc")                  # не переиндексация — подпись не передаётся
    assert "--confirm-lost" not in args[-1] and "--reindex" not in args[-1]


# ─────────────────────────── соседние места: загрузка объекта из zip, имена из архива ───────────────────────────
def test_import_from_zip_without_base_tells_the_truth_and_reupload_is_indexed(monkeypatch):
    """«Выгрузил — удалил — загрузил обратно»: до v0.63 поиск возвращался (удаление данные не стирало). Теперь базы
    нет, а реестр из zip говорил «готово» — повторно загруженные файлы пропускались бы как «уже в базе»."""
    import shutil
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.projects import register_project, export_project, delete_project, collection_listed
    I = _env(monkeypatch)
    try:
        register_project("Перенос")
        _put("Перенос", "Том 6.1.txt", "Протяжённость участка 5,92 км. ")
        _put("Перенос", "Том 6.2.txt", "Площадь отвода 14,1 га. ")
        I.run_indexing("Перенос")
        V._close_all()
        z = export_project("Перенос")
        data = z.read_bytes()
        assert "warning" not in delete_project("Перенос")        # удаление объекта — данные поиска стёрты по-настоящему
        V._close_all()
        assert not collection_listed("Перенос")
        r = S.api_project_import({"name": "Перенос.zip"}, data)
        assert r["project"] == "Перенос"
        assert "базы поиска в zip нет" in r["warning"] and "2 документа придётся загрузить и проиндексировать заново" in r["warning"]
        st = I.read_state("Перенос")
        assert st["files"] == {} and st["status"] == "idle" and "базы поиска в zip нет" in st["message"]   # не «готово 2/2»
        assert st["imported_without_base"] == ["Том 6.1.txt", "Том 6.2.txt"]
        _put("Перенос", "Том 6.1.txt", "Протяжённость участка 5,92 км. ")
        st = I.run_indexing("Перенос")
        V._close_all()
        assert st["status"] == "done" and _base("Перенос") == {"Том 6.1.txt"}   # до правки: файл пропущен, база пуста
        # соседний случай: база объекта на месте (перенесена отдельно) — состояние из zip не трогается
        z2 = export_project("Перенос")
        shutil.rmtree(__import__("pmoos.projects", fromlist=["_dir_nocreate"])._dir_nocreate("Перенос"))
        from pmoos.projects import forget_project
        forget_project("Перенос")
        r = S.api_project_import({"name": "Перенос.zip"}, z2.read_bytes())
        assert "warning" not in r and set(I.read_state("Перенос")["files"]) == {"Том 6.1.txt"}
        # объект, который не индексировался, — без предупреждения
        register_project("Чистый")
        z3 = export_project("Чистый")
        shutil.rmtree(__import__("pmoos.projects", fromlist=["_dir_nocreate"])._dir_nocreate("Чистый"))
        forget_project("Чистый")
        assert "warning" not in S.api_project_import({"name": "Чистый.zip"}, z3.read_bytes())
    finally:
        V._close_all()


def test_compare_archive_names_and_all_convertible_formats():
    from pmoos.index import reindex_guard as RG
    from pmoos.ingest.uploads import CONVERTIBLE
    # файл из архива лежит в базе как «подпапка__Том.pdf»; тот же файл, загруженный отдельно, узнаётся по содержимому
    shas = {"Том 6.1.pdf": "aaa"}
    assert RG.compare({"ООС__Том 6.1.pdf": "aaa"}, [("Том 6.1.pdf", 5)], sha_of=shas.get)["lost"] == []
    assert RG.compare({"ООС__Том 6.1.pdf": "bbb"}, [("Том 6.1.pdf", 5)], sha_of=shas.get)["lost"] == ["ООС__Том 6.1.pdf"]
    assert RG.compare({"ООС__Том 6.1.pdf": "bbb"}, [("оос__том 6.1.PDF", 5)], sha_of=shas.get)["lost"] == []
    # перевод «X (из <формат>).docx» узнаётся для всех форматов, которые переводит загрузка, и только для них
    for ext in sorted(e.lstrip(".") for e in CONVERTIBLE):
        assert RG.compare({f"Записка.{ext}": ""}, [(f"Записка (из {ext}).docx", 5)])["lost"] == [], ext
    assert RG.compare({"Записка.xls": ""}, [("Записка (из xls).docx", 5)])["lost"] == ["Записка.xls"]
    assert RG.compare({"Записка.doc": ""}, [("Записка (из rtf).docx", 5)])["lost"] == ["Записка.doc"]


# ─────────────────────────── круг 3, R2-02: одноимённые файлы из разных папок ───────────────────────────
def test_r2_02_same_file_name_in_another_folder_is_not_the_same_document(monkeypatch):
    from pmoos.index import reindex_guard as RG
    # опыт проверяющего: в базе документы папки ПОС, в загрузках одноимённые файлы папки ООС
    base = {"ПОС/ПЗ.pdf": "", "ПОС/Содержание.pdf": ""}
    r = RG.compare(base, [("ООС/ПЗ.pdf", 5), ("ООС/Содержание.pdf", 5)])
    assert r["lost"] == ["ПОС/ПЗ.pdf", "ПОС/Содержание.pdf"]      # на 402b4e9: [] — база стиралась без вопроса
    # соседние случаи: та же папка (в другом регистре), файл в корне, вложенная папка, перевод из doc, содержимое
    assert RG.compare(base, [("пос/пз.PDF", 5), ("ПОС\Содержание.pdf", 5)])["lost"] == []
    assert RG.compare(base, [("ПЗ.pdf", 5), ("Содержание.pdf", 5)])["lost"] == []              # загружены отдельно
    assert RG.compare({"ПЗ.pdf": ""}, [("ООС/ПЗ.pdf", 5)])["lost"] == []                       # в базе — из корня
    assert RG.compare({"ПОС/кн1/ПЗ.pdf": ""}, [("ПОС/кн2/ПЗ.pdf", 5)])["lost"] == ["ПОС/кн1/ПЗ.pdf"]
    assert RG.compare({"ПОС/ПЗ.doc": ""}, [("ООС/ПЗ (из doc).docx", 5)])["lost"] == ["ПОС/ПЗ.doc"]
    assert RG.compare({"ПОС/ПЗ.doc": ""}, [("ПОС/ПЗ (из doc).docx", 5)])["lost"] == []
    shas = {"ООС/ПЗ.pdf": "aaa"}
    assert RG.compare({"ПОС/ПЗ.pdf": "aaa"}, [("ООС/ПЗ.pdf", 5)], sha_of=shas.get)["lost"] == []   # то же содержимое — достаточно
    assert RG.compare({"ПОС/ПЗ.pdf": "bbb"}, [("ООС/ПЗ.pdf", 5)], sha_of=shas.get)["lost"] == ["ПОС/ПЗ.pdf"]
    # настоящая индексация: документы ПОС не пропадают без вопроса
    import pmoos.index.vectorstore as V
    from pmoos.paths import project_paths
    I = _env(monkeypatch)
    try:
        up = project_paths("Папки")["uploads"]
        (up / "ПОС").mkdir(parents=True, exist_ok=True)
        (up / "ПОС" / "ПЗ.txt").write_text("Пояснительная записка ПОС: срок строительства 14 месяцев. " * 60, encoding="utf-8")
        I.run_indexing("Папки")
        V._close_all()
        doc = next(iter(_base("Папки")))
        assert doc.replace("\\", "/") == "ПОС/ПЗ.txt"
        (up / "ООС").mkdir(parents=True, exist_ok=True)
        (up / "ООС" / "ПЗ.txt").write_text("Пояснительная записка ООС: выбросы 3,55 т/год. " * 60, encoding="utf-8")
        st = I.run_indexing("Папки", reindex=True)
        V._close_all()
        assert st["status"] == "paused" and st["reindex_blocked"]["lost"] == [doc]
        assert _base("Папки") == {doc}
    finally:
        V._close_all()


# ─────────────────────────── круг 3: переиндексация при пустых загрузках ───────────────────────────
def test_r3_reindex_with_empty_uploads_is_refused_at_once_with_what_really_happens(monkeypatch):
    import app.gui.server as S
    import pmoos.index.indexer as I
    import pmoos.index.vectorstore as V
    from pmoos.index import reindex_guard as RG
    from pmoos.paths import project_paths
    calls = []
    _sandbox_only()
    monkeypatch.setattr(I, "start_background", lambda p, **k: (calls.append(k), 9)[1])
    _registry("Пусто", {f"Том {i}.pdf": 10 for i in range(1, 55)})
    with pytest.raises(RuntimeError) as ei:                # на a55a30b: блок «стереть базу… (пропадёт: 54)»
        S.api_index({}, {"project": "Пусто", "action": "reindex"})
    msg = str(ei.value)
    assert "в загрузках нет файлов" in msg and "переиндексировать нечего" in msg and "база не тронута" in msg
    assert msg == RG.EMPTY_UPLOADS and not calls
    # соседние случаи: только пустой файл или файл неподдерживаемого формата — тоже «нет файлов»
    up = project_paths("Пусто")["uploads"]
    up.mkdir(parents=True, exist_ok=True)
    (up / "Том 1.pdf").write_bytes(b"")
    (up / "Записка.doc").write_bytes(b"not converted")
    with pytest.raises(RuntimeError) as ei:
        S.api_index({}, {"project": "Пусто", "action": "reindex", "confirm_lost": "что угодно"})
    assert str(ei.value) == RG.EMPTY_UPLOADS and not calls
    (up / "Том 1.pdf").write_bytes(b"%PDF-1.4 x")           # появился настоящий файл — обычный вопрос с перечнем
    assert len(S.api_index({}, {"project": "Пусто", "action": "reindex"})["need_confirm"]["lost"]) == 53
    assert S.api_index({}, {"project": "Пусто", "action": "start"}) == {"pid": 9}    # обычная индексация не затронута
    # сам процесс (командная строка) при пустых загрузках говорит то же и базу не трогает
    # (monkeypatch.undo() здесь нельзя: 26.11.2026 он снял и изоляцию каталога данных — см. conftest.py)
    I = _env(monkeypatch)
    try:
        _put("Пусто2", "Том 6.1.txt", "Протяжённость участка 5,92 км. ")
        I.run_indexing("Пусто2")
        V._close_all()
        st = I.run_indexing("Пусто2", reindex=True, confirm_lost="x")
        V._close_all()
        assert st["message"] == RG.EMPTY_UPLOADS and _base("Пусто2") == {"Том 6.1.txt"}
        assert "Нет файлов для индексации" in I.run_indexing("Пусто2")["message"]     # обычный запуск — как раньше
    finally:
        V._close_all()


# ─────────────────────────── изоляция каталога данных в тестах ───────────────────────────
def test_data_dir_isolation_survives_monkeypatch_undo(monkeypatch):
    """monkeypatch.undo() в теле теста не должен возвращать настоящий каталог данных пользователя (26.11.2026 так
    тест этой ветки проиндексировал объект в настоящей базе)."""
    import os
    from pathlib import Path
    from pmoos.paths import data_root
    before = os.environ.get("PMOOS_DATA_DIR")
    assert before and Path(data_root()).resolve() == Path(before).resolve()
    monkeypatch.setenv("ЛЮБАЯ_ПОДМЕНА", "1")
    monkeypatch.undo()
    assert os.environ.get("PMOOS_DATA_DIR") == before          # на a55a30b: None — дальше шёл настоящий каталог
    _sandbox_only()
