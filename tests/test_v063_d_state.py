# -*- coding: utf-8 -*-
"""v0.63, исполнитель D («тихие падения»): остатки находок D-01…D-18, не закрытые в v0.62.0.

D-18 — повреждённый answers.json восстанавливается из answers.json.bak кнопкой (раньше — только инструкцией «закройте
программу и замените файл»)."""
from __future__ import annotations

import json
from datetime import datetime

import pytest


# ─────────────────────────── D-18: восстановление ответов из резервной копии ───────────────────────────
def _two_saves(project: str):
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import project_paths
    B._save(project, {"answers": [{"number": "1", "answer": "первый"}]})
    B._save(project, {"answers": [{"number": "1", "answer": "первый"}, {"number": "2", "answer": "второй"}]})
    return project_paths(project)["answers"]


def test_d18_restore_from_backup_by_button():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    from pmoos.paths import data_root
    p = _two_saves("Д18")
    whole = p.read_bytes()
    assert S.ROUTES_JSON["answers_restore"] is S.api_answers_restore
    info = S.api_answers_backup({"project": "Д18"}, {})
    assert info["broken"] is False and info["backup"] is True and info["count"] == 1
    with pytest.raises(ValueError) as ei:                  # целый файл копией (она старше) не заменяется
        S.api_answers_restore({}, {"project": "Д18"})
    assert "восстанавливать нечего" in str(ei.value) and p.read_bytes() == whole
    broken = whole[: len(whole) // 2]
    p.write_bytes(broken)                                  # файл обрезан (сбой диска, синхронизация)
    with pytest.raises(B.AnswersFileBroken) as ei:
        B.load_answers("Д18")
    assert "Восстановить из резервной копии" in str(ei.value)   # сообщение называет кнопку
    info = S.api_answers_backup({"project": "Д18"}, {})
    assert info["broken"] is True and info["backup"] is True and info["count"] == 1 and info["when"]
    B.write_answers_state("Д18", {"status": "error", "message": "Ошибка: файл ответов answers.json повреждён (…)"})
    r = S.api_answers_restore({}, {"project": "Д18"})
    assert r["ok"] and r["count"] == 1
    assert [a["number"] for a in B.load_answers("Д18")["answers"]] == ["1"]
    assert p.with_name(r["kept"]).read_bytes() == broken   # повреждённый файл не удалён
    assert json.loads(p.with_name("answers.json.bak").read_text(encoding="utf-8"))   # копия осталась
    assert not list(p.parent.glob("*.tmp"))
    st = B.read_answers_state("Д18")
    assert st["status"] == "paused" and "восстановлены из резервной копии" in st["message"]
    assert "восстановлены из резервной копии" in (data_root() / "gui_server.log").read_text(encoding="utf-8")
    B._save("Д18", {"answers": [{"number": "1", "answer": "изменён"}]})      # дальше работа идёт как обычно
    assert B.load_answers("Д18")["answers"][0]["answer"] == "изменён"


def test_d18_restore_refused_without_backup_and_while_running():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    p = _two_saves("Д18б")
    p.write_text('{"answers": [', encoding="utf-8")
    bak = p.with_name("answers.json.bak")
    B.write_answers_state("Д18б", {"status": "running", "pid": 0,
                                   "heartbeat": datetime.now().isoformat(timespec="seconds")})
    with pytest.raises(RuntimeError) as ei:                # идёт поиск ответов — файл не трогаем
        S.api_answers_restore({}, {"project": "Д18б"})
    assert "идёт поиск ответов" in str(ei.value) and p.read_text(encoding="utf-8") == '{"answers": ['
    B.write_answers_state("Д18б", {"status": "idle"})
    bak.write_text("{обрыв", encoding="utf-8")             # копия тоже не читается
    info = S.api_answers_backup({"project": "Д18б"}, {})
    assert info["broken"] is True and info["backup"] is False
    with pytest.raises(ValueError) as ei:
        S.api_answers_restore({}, {"project": "Д18б"})
    assert "резервной копии" in str(ei.value) and p.read_text(encoding="utf-8") == '{"answers": ['
    assert not list(p.parent.glob("answers_повреждён_*"))  # отказ — ничего не создано
    with pytest.raises(ValueError):
        S.api_answers_backup({}, {})                       # объект не выбран


# ─────────────────────────── D-08: журнал программы (сбор показателей, выгрузка, запись томов) ───────────────────────────
def _serve():
    """Настоящий сервер интерфейса на свободном порту (каталог данных — песочница теста)."""
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer
    import app.gui.server as S
    srv = ThreadingHTTPServer(("127.0.0.1", 0), S.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    base = f"http://127.0.0.1:{srv.server_address[1]}/api/"

    def call(name, body=None, **q):
        import urllib.error
        import urllib.parse
        url = base + name + ("?" + urllib.parse.urlencode(q) if q else "")
        req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode("utf-8"),
                                     method="GET" if body is None else "POST")
        try:
            with opener.open(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return json.loads(e.read().decode("utf-8"))
    return srv, call


def _server_log() -> str:
    from pmoos.paths import data_root
    p = data_root() / "gui_server.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def test_d08_request_errors_and_results_go_to_program_journal(monkeypatch):
    import time
    import app.gui.server as S
    import pmoos.data.registry as R
    from pmoos.projects import register_project
    register_project("Ж")
    monkeypatch.setattr(S, "_LAST_API_ERR", {"key": "", "t": 0.0})
    srv, call = _serve()
    try:
        r = call("export", {"project": "Ж", "kind": "нет-такой"})
        assert "неизвестная выгрузка" in r["error"]
        call("export", {"project": "Ж", "kind": "нет-такой"})          # та же ошибка подряд — одна строка журнала
        log = _server_log()
        assert log.count("ОШИБКА · выгрузка · объект «Ж»: ValueError: неизвестная выгрузка") == 1   # раньше — ничего
        assert datetime.now().strftime("%d.%m.%Y") in log               # с датой: журнал показывается в интерфейсе
        # сбой сбора показателей: причина с местом в коде — в журнале; на странице остаётся job.error
        def boom(project, cfg=None, **k):
            raise OSError("диск недоступен")
        monkeypatch.setattr(R, "extract_from_index", boom)
        assert call("collect", {"project": "Ж"})["ok"] is True
        for _ in range(100):
            job = call("registry", project="Ж")["job"]
            if not job.get("running"):
                break
            time.sleep(0.05)
        assert "диск недоступен" in job["error"]
        log = _server_log()
        assert "сбор показателей · объект «Ж»: запущен" in log
        assert "ОШИБКА · сбор показателей · объект «Ж»: OSError: диск недоступен | место: " in log
        # кнопка «Журнал» вкладок ДАННЫЕ / ВЫГРУЗКА / УПРЗА — журнал программы
        t = call("log_tail", project="Ж", kind="server", n=50)
        assert t["exists"] and t["path"].endswith("gui_server.log")
        assert any("диск недоступен" in ln for ln in t["lines"])
        assert "неизвестный журнал" in call("log_tail", project="Ж", kind="чужой")["error"]
        # длинный текст ошибки на странице обрезан с пометкой, в журнале — целиком
        long = "причина " * 120 + "ХВОСТ"
        monkeypatch.setitem(S.ROUTES_JSON, "export", lambda q, b: (_ for _ in ()).throw(RuntimeError(long)))
        e = call("export", {"project": "Ж", "kind": "draft"})["error"]
        assert "ХВОСТ" not in e and e.endswith("(полный текст — в журнале программы gui_server.log)")
        assert "ХВОСТ" in _server_log()
    finally:
        srv.shutdown()
        srv.server_close()


def test_d08_action_results_logged():
    import app.gui.server as S
    S._log_api_ok("corr_write", {}, {"project": "Ж2"}, {
        "names": ["6.1_КОРР.docx"], "failed": ["✗ том 6.3 не загружен — правки №5 не внесены"],
        "report": {"report_error": "нет места на диске"}, "reverify_error": ""})
    S._log_api_ok("export", {}, {"project": "Ж2", "kind": "deliverables"}, {
        "paths": {"a": "C:/x/out/Ответы.docx"}, "not_updated": ["файл «Таблица.xlsx» открыт в другой программе"]})
    S._log_api_ok("export", {}, {"project": "Ж2", "kind": "gaps"}, {"path": "C:/x/out/Ведомость.xlsx"})
    S._log_api_ok("answers", {"project": "Ж2"}, None, {"answers": []})      # опросы и чтение не пишутся
    S._log_api_ok("export", {}, None, None)                                 # журнал не роняет запрос
    log = _server_log()
    assert "запись откорректированного раздела · объект «Ж2»: готово частично — 6.1_КОРР.docx" in log
    assert "НЕ ЗАПИСАНО: ✗ том 6.3 не загружен" in log and "перечень изменений: нет места на диске" in log
    assert "выгрузка · объект «Ж2» (deliverables): готово частично — Ответы.docx · НЕ ОБНОВЛЕНЫ: файл «Таблица.xlsx»" in log
    assert "выгрузка · объект «Ж2» (gaps): готово — Ведомость.xlsx" in log
    assert "answers" not in log


# ─────────────────────────── D-14: остатки базы удалённого объекта с тем же именем ───────────────────────────
def _files_in_base(project: str) -> set:
    _sandbox_only()
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    store = V.VectorStore(load_config(), dim=8)
    try:
        pts, _ = store.client().scroll(collection_name=V.collection_name(project), limit=500, with_payload=True)
        return {str((pt.payload or {}).get("file")) for pt in pts}
    finally:
        store.close()


def test_d14_leftover_is_dropped_by_first_indexing_and_blocks_search(monkeypatch):
    import numpy as np
    import app.gui.server as S
    import pmoos.index.indexer as I
    import pmoos.index.embeddings as E
    import pmoos.index.vectorstore as V
    import pmoos.data.registry as R
    from pmoos.paths import project_paths
    from pmoos.projects import (register_project, delete_project, collection_listed, leftover_flag, leftover_note)

    class FakeEmbedder:
        def __init__(self, cfg):
            self.dim = 8

        def embed_documents(self, texts, **k):
            return np.random.default_rng(1).random((len(texts), 8), dtype=np.float32)

    class Busy:
        def __init__(self, cfg, dim):
            raise RuntimeError("Локальная база Qdrant занята другим процессом.")
    monkeypatch.setattr(E, "Embedder", FakeEmbedder)
    monkeypatch.setattr(I, "_hf_model_cached", lambda name: True)
    monkeypatch.setattr(R, "extract_from_index", lambda project, cfg=None, **k: {})
    monkeypatch.setattr(R, "summary", lambda project: {"заполнено": 0})
    real_vs = V.VectorStore
    name = "Тёзка"
    try:
        register_project(name)
        up = project_paths(name)["uploads"]
        up.mkdir(parents=True, exist_ok=True)
        (up / "Старый.txt").write_text("Протяжённость участка старого объекта 5,92 км. " * 60, encoding="utf-8")
        I.run_indexing(name)
        V._close_all()
        assert _files_in_base(name) == {"Старый.txt"}
        monkeypatch.setattr(V, "VectorStore", Busy)            # база занята: удаление объекта её не чистит
        assert "данные поиска объекта не удалены" in delete_project(name)["warning"]
        r = S.api_project_new({}, {"name": name})              # новый объект с тем же именем, база всё ещё занята
        assert "удалятся сами при первом запуске индексации" in r["warning"]
        assert leftover_flag(name).exists()
        # предупреждение — постоянной строкой на вкладке БАЗА (раньше — только всплывающее при создании)
        note = S.api_index_state({"project": name}, None)["leftover"]
        assert "данные удалённого объекта" in note and "Запустите индексацию" in note
        # поиск ответов, сбор показателей, генерация по базе удалённого объекта не запускаются
        for call in (lambda: S.api_answers_ctl({}, {"project": name, "action": "start"}),
                     lambda: S.api_collect({}, {"project": name}),
                     lambda: S.api_gen({}, {"project": name, "action": "start"})):
            with pytest.raises(RuntimeError) as ei:
                call()
            assert "удалённого объекта" in str(ei.value)
        S.api_answers_ctl({}, {"project": name, "action": "stop"})    # «Стоп» отметка не блокирует
        # база занята и при индексации — индексация не начинается (смешала бы два объекта), отметка остаётся
        up = project_paths(name)["uploads"]
        up.mkdir(parents=True, exist_ok=True)
        (up / "Новый.txt").write_text("Протяжённость участка нового объекта 7,10 км. " * 60, encoding="utf-8")
        st = I.run_indexing(name)
        assert st["status"] == "error" and "Индексация не начата" in st["message"] and leftover_flag(name).exists()
        # база свободна — первая индексация сама удаляет старые данные
        monkeypatch.setattr(V, "VectorStore", real_vs)
        st = I.run_indexing(name)
        V._close_all()
        assert st["status"] == "done" and list(st["files"]) == ["Новый.txt"]
        assert _files_in_base(name) == {"Новый.txt"}           # на v0.62: {"Старый.txt", "Новый.txt"}
        assert not leftover_flag(name).exists() and leftover_note(name) == ""
        assert S.api_index_state({"project": name}, None)["leftover"] == ""
        # отметка без самой коллекции (её уже удалили иначе) остатком не считается
        leftover_flag("Другой").parent.mkdir(parents=True, exist_ok=True)
        leftover_flag("Другой").write_text("x", encoding="utf-8")
        assert not collection_listed("Другой") and leftover_note("Другой") == ""
    finally:
        monkeypatch.setattr(V, "VectorStore", real_vs)
        V._close_all()


def _sandbox_only():
    """Страховка: помощники этого файла пишут в каталог данных и открывают базу — только во временной папке теста."""
    import os
    from pathlib import Path
    from pmoos.paths import data_root
    real = (Path.home() / ".pmoos-rag").resolve()
    here = Path(data_root()).resolve()
    assert os.environ.get("PMOOS_DATA_DIR") and here != real and real not in here.parents, \
        f"тест вышел из песочницы: каталог данных {here}"


def _index_env(monkeypatch):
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


def test_d14_reindex_from_scratch_really_erases_old_fragments(monkeypatch):
    """«♻ Переиндексировать заново»: до v0.63 встроенная база в Windows не удаляла файл коллекции, и фрагменты файлов,
    которых уже нет среди загруженных, оставались в поиске рядом с новыми."""
    import pmoos.index.vectorstore as V
    from pmoos.paths import qdrant_dir
    I = _index_env(monkeypatch)
    try:
        up = _put("Заново", "Старая редакция.txt", "Площадь участка по старой редакции 12,5 га. ")
        I.run_indexing("Заново")
        V._close_all()
        assert _files_in_base("Заново") == {"Старая редакция.txt"}
        (up / "Старая редакция.txt").unlink(missing_ok=True)       # исходник после индексации программа убирает сама
        _put("Заново", "Новая редакция.txt", "Площадь участка по новой редакции 14,1 га. ")
        # круг 2 (R-D63-01): прежней редакции в загрузках уже нет — стирание только после явного подтверждения перечня
        st = I.run_indexing("Заново", reindex=True)
        V._close_all()
        assert st["status"] == "paused" and _files_in_base("Заново") == {"Старая редакция.txt"}
        st = I.run_indexing("Заново", reindex=True, confirm_lost=st["reindex_blocked"]["sig"])
        V._close_all()
        assert st["status"] == "done"
        assert _files_in_base("Заново") == {"Новая редакция.txt"}      # на v0.62: обе редакции
        # и само удаление: папки с данными коллекции после drop_collection не остаётся
        from pmoos.config import load_config
        store = V.VectorStore(load_config(), dim=8)
        try:
            assert store.drop_collection("Заново") is True
            assert not (qdrant_dir() / "collection" / V.collection_name("Заново")).exists()
            assert store.drop_collection("Заново") is False            # нечего удалять
        finally:
            store.close()
    finally:
        V._close_all()


def test_d14_deleted_object_data_do_not_return_to_namesake(monkeypatch):
    """Удаление объекта при СВОБОДНОЙ базе: до v0.63 данные поиска оставались в папке базы и возвращались новому
    объекту с тем же именем. И то же — для папок, оставленных прежними версиями (в списке базы их нет)."""
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.paths import qdrant_dir
    from pmoos.projects import register_project, delete_project, collection_listed, leftover_flag
    I = _index_env(monkeypatch)
    try:
        register_project("Мост")
        _put("Мост", "Старый.txt", "Длина моста по старому объекту 120 м. ")
        I.run_indexing("Мост")
        V._close_all()
        r = delete_project("Мост")
        V._close_all()
        folder = qdrant_dir() / "collection" / V.collection_name("Мост")
        assert "warning" not in r and not folder.exists() and not collection_listed("Мост")
        assert "warning" not in S.api_project_new({}, {"name": "Мост"})
        _put("Мост", "Новый.txt", "Длина моста по новому объекту 95 м. ")
        I.run_indexing("Мост")
        V._close_all()
        assert _files_in_base("Мост") == {"Новый.txt"}                 # на v0.62: {"Старый.txt", "Новый.txt"}
        # папка, оставленная прежней версией: из списка базы коллекция убрана, файл данных на месте
        register_project("Труба")
        _put("Труба", "Прежний.txt", "Диаметр трубы прежнего объекта 1,5 м. ")
        I.run_indexing("Труба")
        V._close_all()
        from pmoos.projects import _dir_nocreate, forget_project
        import shutil
        shutil.rmtree(_dir_nocreate("Труба"))
        forget_project("Труба")
        meta_p = qdrant_dir() / "meta.json"
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        meta["collections"].pop(V.collection_name("Труба"))
        meta_p.write_text(json.dumps(meta), encoding="utf-8")
        old = qdrant_dir() / "collection" / V.collection_name("Труба")
        assert (old / "storage.sqlite").exists() and collection_listed("Труба")   # остаток виден (v0.62: «нет»)
        assert "warning" not in S.api_project_new({}, {"name": "Труба"})          # база свободна — остаток удалён
        assert not old.exists() and not leftover_flag("Труба").exists()
        _put("Труба", "Свежий.txt", "Диаметр трубы нового объекта 2,0 м. ")
        I.run_indexing("Труба")
        V._close_all()
        assert _files_in_base("Труба") == {"Свежий.txt"}
    finally:
        V._close_all()


# ─────────────────────────── D-04 (остаток): одиночная выгрузка при открытом файле ───────────────────────────
class _Held:
    """Файл «открыт в Excel»: другим разрешено только чтение — запись даёт PermissionError, как у открытого документа."""

    def __init__(self, path):
        self.path, self.h = str(path), None

    def __enter__(self):
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32 = k32
        self.h = k32.CreateFileW(self.path, 0x80000000 | 0x40000000, 1, None, 3, 0x80, None)
        assert self.h not in (None, wintypes.HANDLE(-1).value), "не удалось занять файл"
        return self

    def __exit__(self, *a):
        self.k32.CloseHandle(self.h)


@pytest.mark.skipif(__import__("os").name != "nt", reason="блокировка файла открытой программой — поведение Windows")
def test_d04_single_export_with_file_open_in_excel_gives_clear_reason():
    import app.gui.server as S
    from pathlib import Path
    from pmoos.pipeline import block1_answers as B
    B._save("Д04", {"answers": [{"number": "1", "remark": "з", "answer": "о", "status": "accepted",
                                 "missing_data": "нет справки о фоне"}]})
    first = Path(S.api_export({}, {"project": "Д04", "kind": "gaps"})["path"])
    assert first.exists()
    with _Held(first):
        with pytest.raises(RuntimeError) as ei:            # на v0.62: PermissionError «[Errno 13] Permission denied: 'C:\\…'»
            S.api_export({}, {"project": "Д04", "kind": "gaps"})
    msg = str(ei.value)
    assert first.name in msg and "открыт в другой программе" in msg and "Errno" not in msg
    assert Path(S.api_export({}, {"project": "Д04", "kind": "gaps"})["path"]).exists()   # закрыли — выгрузка проходит


# ─────────────────────────── D-17в: одно действие записи на объект — и с двух вкладок ───────────────────────────
def test_d17_second_write_from_another_tab_is_refused(monkeypatch):
    import threading
    import app.gui.server as S
    started, release, done = threading.Event(), threading.Event(), []

    def slow(q, body):
        started.set()
        release.wait(10)
        return {"names": [], "failed": [], "outputs": [], "report": {}}
    monkeypatch.setattr(S, "_corr_write_do", slow)
    monkeypatch.setattr(S, "_export_do", slow)
    t = threading.Thread(target=lambda: done.append(S.api_corr_write({}, {"project": "Вкл"})))
    t.start()
    assert started.wait(5)
    with pytest.raises(RuntimeError) as ei:                # вторая вкладка браузера, тот же объект
        S.api_corr_write({}, {"project": "Вкл"})
    assert "уже выполняется" in str(ei.value) and "вкладке" in str(ei.value)
    release.set()
    t.join(10)
    assert done and S.api_corr_write({}, {"project": "Вкл"})["names"] == []     # первая закончилась — можно снова
    # выгрузка сдаточных — то же; сбой внутри действия замок не оставляет
    monkeypatch.setattr(S, "_export_do", lambda q, b: (_ for _ in ()).throw(ValueError("сбой")))
    for _ in range(2):
        with pytest.raises(ValueError):
            S.api_export({}, {"project": "Вкл", "kind": "gaps"})
    assert not S._ACTIVE


# ─────────────────────────── «идёт» при чужом процессе с тем же номером ───────────────────────────
def test_stale_running_state_with_foreign_process_under_same_pid(monkeypatch):
    from datetime import timedelta
    import app.gui.server as S
    import pmoos.index.indexer as I
    import pmoos.core.session_guard as G
    monkeypatch.setattr(I, "_pid_alive", lambda pid: True)          # процесс с таким номером жив…
    monkeypatch.setattr(S, "_FOREIGN_CACHE", {})
    asked = []

    def cmdline(pid):
        asked.append(pid)
        return cmds[pid]
    monkeypatch.setattr(G, "_cmdline", cmdline)
    old = (datetime.now() - timedelta(minutes=10)).isoformat(timespec="seconds")
    cmds = {4321: r"C:\Windows\System32\svchost.exe -k netsvcs",                # …но это чужая программа
            4322: r"C:\venv\Scripts\python.exe -m pmoos.pipeline.block1_answers --project X", 4323: ""}
    written = []
    st = S._stale_fix({"status": "running", "pid": 4321, "heartbeat": old}, written.append, "Индексация")
    assert st["status"] == "paused" and "прервал" in st["message"] and written     # на v0.62: «идёт» навсегда
    for pid in (4322, 4323):                               # наш процесс (завис, но жив) и «не узнали» — не трогаем
        st = S._stale_fix({"status": "running", "pid": pid, "heartbeat": old}, written.append, "Поиск ответов")
        assert st["status"] == "running"
    n = len(asked)
    fresh = datetime.now().isoformat(timespec="seconds")
    st = S._stale_fix({"status": "running", "pid": 4321, "heartbeat": fresh}, written.append, "Индексация")
    assert st["status"] == "running"                       # пульс свежий — командную строку не спрашиваем
    S._stale_fix({"status": "running", "pid": 4322, "heartbeat": old}, written.append, "Поиск ответов")
    assert len(asked) == n                                 # и не чаще раза в минуту на процесс


# ─────────────────────────── шаблон номера тома в имени файла — линейное время ───────────────────────────
def test_explicit_volume_regex_is_linear_and_finds_the_same():
    import re
    import time
    from pmoos.output.docx_writer import _EXPLICIT_VOL_RX as RX
    old = re.compile(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)")            # шаблон v0.62
    samples = ["раздел пд №6_оос_том 6.1", "тома №6.2 (корр)", "том№ 6.1.2", "том  №  6.3_изм", "том6.1", "тому 5.1.1.2",
               "том № 6", "томат 6.1", "том №№ 6.1", "оос том", "том 6.1 том 6.2", "том	№  6.3"]
    for t in samples:
        assert [m.group(1) for m in RX.finditer(t)] == [m.group(1) for m in old.finditer(t)], t
    evil = ("том" + " " * 3000) * 20 + "конец"                        # 60 тыс. знаков, номера нет
    t0 = time.perf_counter()
    assert RX.search(evil) is None
    assert time.perf_counter() - t0 < 0.5                              # шаблон v0.62 — несколько секунд


def test_d14_live_collection_of_case_variant_name_is_never_purged(monkeypatch):
    """Windows не различает регистр букв в именах папок: папка живой коллекции «ОПОЧКА» не должна считаться остатком
    объекта «Опочка» и тем более удаляться (страховка к новому удалению папок в v0.63)."""
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    from pmoos.paths import qdrant_dir
    from pmoos.projects import collection_listed, drop_leftover_collection, leftover_flag
    I = _index_env(monkeypatch)
    try:
        _put("ОПОЧКА", "Том.txt", "Протяжённость участка 5,92 км. ")
        I.run_indexing("ОПОЧКА")
        V._close_all()
        live = qdrant_dir() / "collection" / V.collection_name("ОПОЧКА")
        assert (live / "storage.sqlite").exists() and collection_listed("ОПОЧКА")
        assert collection_listed("Опочка") is False            # папка есть (регистр не различается), но она живого объекта
        assert drop_leftover_collection("Опочка") == "" and not leftover_flag("Опочка").exists()
        store = V.VectorStore(load_config(), dim=8)
        try:
            assert store.drop_collection("Опочка") is False     # не «удалена» и не тронута
        finally:
            store.close()
        assert (live / "storage.sqlite").exists()
        assert _files_in_base("ОПОЧКА") == {"Том.txt"}
    finally:
        V._close_all()


def test_d18_broken_answers_message_reaches_page_uncut():
    """Сообщение о повреждённом файле ответов (с путём папки объекта) доходит до страницы целиком: при пределе
    400 знаков конец инструкции («…замените answers.json файлом answers.json.bak») обрезался."""
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    p = _two_saves("ОПОЧКА-ПРОВЕРКА-ОБЪЕКТ-С-ДЛИННЫМ-ИМЕНЕМ")
    p.write_text('{"answers": [{"number": "1", "answer": "обрыв', encoding="utf-8")
    with pytest.raises(B.AnswersFileBroken) as ei:
        B.load_answers("ОПОЧКА-ПРОВЕРКА-ОБЪЕКТ-С-ДЛИННЫМ-ИМЕНЕМ")
    assert len(str(ei.value)) > 400
    shown = S._err_text(ei.value)
    assert shown == str(ei.value) and shown.endswith("файлом answers.json.bak)")


# ─────────────────────────── круг 2, R-D63-02: неснятая отметка об остатках базы ───────────────────────────
def test_r2_stuck_leftover_flag_does_not_erase_own_data(monkeypatch):
    """Опыт проверяющего (E8): отметку не удалось снять после первой индексации (файл занят) — следующая индексация
    (дозагрузка тома) удаляла уже собственную коллекцию объекта, исходники которой программа стёрла."""
    import pathlib
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.projects import (register_project, delete_project, leftover_flag, leftover_note, leftover_state,
                                _set_leftover_flag)
    I = _index_env(monkeypatch)
    real_unlink = pathlib.Path.unlink

    def stuck(self, *a, **k):                              # Windows: файл отметки держит другая программа
        if self.name == "leftover_collection.flag":
            raise PermissionError(13, "Отказано в доступе")
        return real_unlink(self, *a, **k)
    try:
        register_project("Флаг")
        _put("Флаг", "Старый.txt", "Длина моста по старому объекту 120 м. ")
        I.run_indexing("Флаг")
        V._close_all()
        # остаток удалённого тёзки: коллекция в базе есть, объект создан заново с отметкой
        import shutil
        from pmoos.projects import _dir_nocreate, forget_project
        shutil.rmtree(_dir_nocreate("Флаг"))
        forget_project("Флаг")
        register_project("Флаг")
        _set_leftover_flag("Флаг", True)
        assert leftover_state("Флаг") == "active" and "удалённого объекта" in leftover_note("Флаг")
        monkeypatch.setattr(pathlib.Path, "unlink", stuck)
        _put("Флаг", "Новый.txt", "Длина моста по новому объекту 95 м. ")
        st = I.run_indexing("Флаг")                         # первая индексация: остаток удалён, отметка НЕ снялась
        V._close_all()
        assert st["status"] == "done" and _files_in_base("Флаг") == {"Новый.txt"} and leftover_flag("Флаг").exists()
        # отметка больше не действует: вкладка БАЗА не пугает, поиск ответов / сбор / генерация не заблокированы
        assert leftover_state("Флаг") == "void" and leftover_note("Флаг") == ""
        assert S.api_index_state({"project": "Флаг"}, None)["leftover"] == ""
        _put("Флаг", "Ещё.txt", "Ширина моста 12 м. ")
        st = I.run_indexing("Флаг")                         # дозагрузка тома
        V._close_all()
        assert st["status"] == "done"
        assert _files_in_base("Флаг") == {"Новый.txt", "Ещё.txt"}      # на f29a14b: {"Ещё.txt"} — «Новый» стёрт
        monkeypatch.setattr(pathlib.Path, "unlink", real_unlink)
        I.run_indexing("Флаг")                              # файл освободился — устаревшая отметка убирается сама
        V._close_all()
        assert not leftover_flag("Флаг").exists() and _files_in_base("Флаг") == {"Новый.txt", "Ещё.txt"}
    finally:
        monkeypatch.setattr(pathlib.Path, "unlink", real_unlink)
        V._close_all()


def test_r2_leftover_flag_meaning_in_neighbour_cases(monkeypatch):
    import pmoos.index.vectorstore as V
    from pmoos.paths import project_paths
    from pmoos.projects import leftover_flag, leftover_state, _set_leftover_flag
    from pmoos.index import indexer as IX
    I = _index_env(monkeypatch)
    try:
        assert leftover_state("Нет") == "none"
        # файлы объекта только с ошибкой / без текста / пропущены — своих данных в базе нет: отметка действует
        _set_leftover_flag("Сосед", True)
        IX.write_state("Сосед", {"status": "done", "files": {"а.pdf": {"status": "error", "chunks": 0},
                                                               "б.pdf": {"status": "empty", "chunks": 0},
                                                               "в.pdf": {"status": "skipped", "chunks": 0}}})
        assert leftover_state("Сосед") == "active"
        IX.write_state("Сосед", {"status": "done", "files": {"а.pdf": {"status": "done", "chunks": 7}}})
        assert leftover_state("Сосед") == "void"
        # реестр индексации не читается — сомнение: данные НЕ удаляются
        _put("Битый", "Свой.txt", "Собственный документ объекта. ")
        I.run_indexing("Битый")
        V._close_all()
        _set_leftover_flag("Битый", True)
        project_paths("Битый")["index_state"].write_text('{"status": "done", "files": {"Свой.txt": {"sta', encoding="utf-8")
        assert leftover_state("Битый") == "void"
        _put("Битый", "Второй.txt", "Второй документ объекта. ")
        I.run_indexing("Битый")
        V._close_all()
        assert "Свой.txt" in _files_in_base("Битый") and not leftover_flag("Битый").exists()
    finally:
        V._close_all()


# ─────────────────────────── круг 2, R-D63-04: чужая папка под именем-двойником ───────────────────────────
@pytest.mark.skipif(__import__("os").name != "nt", reason="точки в конце имени и связи папок — поведение Windows")
def test_r4_name_with_trailing_dot_or_link_never_touches_another_folder(monkeypatch, tmp_path):
    import subprocess
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    from pmoos.paths import qdrant_dir
    from pmoos.projects import collection_listed, drop_leftover_collection
    I = _index_env(monkeypatch)
    link = None
    try:
        _put("ОПОЧКА", "Том.txt", "Протяжённость участка 5,92 км. ")
        I.run_indexing("ОПОЧКА")
        V._close_all()
        root = qdrant_dir() / "collection"
        live = root / V.collection_name("ОПОЧКА")
        orphan = root / "pmoos_"                               # папка без записи в списке базы (опыт E3 проверяющего)
        orphan.mkdir()
        (orphan / "storage.sqlite").write_bytes(b"x")
        assert (root / "pmoos_ОПОЧКА.").exists()               # Windows: путь с точкой открывает папку без точки
        # «ОПОЧКА.» — не остаток и не удаляется; «.» не удаляет папку «pmoos_»
        assert collection_listed("ОПОЧКА.") is False and collection_listed(".") is False
        assert drop_leftover_collection("ОПОЧКА.") == ""
        store = V.VectorStore(load_config(), dim=8)
        try:
            for bad in ("ОПОЧКА.", ".", "ОПОЧКА .", "ОПОЧКА..."):
                with pytest.raises(RuntimeError) as ei:
                    store.drop_collection(bad)
                assert "заканчивается точкой" in str(ei.value)
            assert store.drop_collection("ОПОЧК") is False     # соседнее имя (начало другого) — ничего не удаляет
        finally:
            store.close()
        assert (live / "storage.sqlite").exists() and (orphan / "storage.sqlite").exists()
        assert _files_in_base("ОПОЧКА") == {"Том.txt"}
        # «+ Новый» не принимает имя с точкой в конце; точка внутри имени — можно
        for bad in ("ОПОЧКА.", "Объект .", "..."):
            with pytest.raises(ValueError) as ei:
                S.api_project_new({}, {"name": bad})
            assert "заканчиваться точкой" in str(ei.value)
        assert S.api_project_new({}, {"name": "Объект v1.2"})["ok"] is True
        # папка коллекции — связь на другое место: своё сообщение, цель цела
        target = tmp_path / "другой диск"
        target.mkdir()
        (target / "storage.sqlite").write_bytes(b"data")
        link = root / V.collection_name("Связь")
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        assert r.returncode == 0, r.stdout.decode("cp866", "replace")
        assert collection_listed("Связь") is True              # данные под этим именем в базе есть
        store = V.VectorStore(load_config(), dim=8)
        try:
            with pytest.raises(RuntimeError) as ei:
                store.drop_collection("Связь")
        finally:
            store.close()
        msg = str(ei.value)
        assert "связь (ссылка) на другое место" in msg and "занят другой программой" not in msg   # было: «…Cannot call rmtree on a symbolic link»
        assert (target / "storage.sqlite").read_bytes() == b"data"
    finally:
        V._close_all()
        if link is not None and link.exists():
            subprocess.run(["cmd", "/c", "rmdir", str(link)], capture_output=True)


def test_r4_busy_file_during_reindex_gives_plain_reason_and_keeps_base(monkeypatch):
    import pmoos.index.vectorstore as V
    from pmoos.paths import qdrant_dir
    I = _index_env(monkeypatch)
    fh = None
    try:
        _put("Занят", "А.txt", "Протяжённость участка 5,92 км. ")
        I.run_indexing("Занят")
        V._close_all()
        _put("Занят", "А.txt", "Протяжённость участка 5,92 км. ")      # документ базы снова в загрузках — сверка пройдена
        _put("Занят", "Б.txt", "Площадь отвода 14,1 га. ")
        fh = open(qdrant_dir() / "collection" / V.collection_name("Занят") / "storage.sqlite", "rb")   # файл держит другая программа
        st = I.run_indexing("Занят", reindex=True)
        V._close_all()
        msg = st["message"]
        assert st["status"] == "error" and "Переиндексация не начата, база не стёрта" in msg
        assert "файл базы занят другой программой" in msg and "storage.sqlite" in msg
        assert "install.bat" not in msg and "зависимости" not in msg and ":\\" not in msg        # без хвоста не к делу и без обрывка пути
        fh.close()
        fh = None
        assert _files_in_base("Занят") == {"А.txt"}                    # база цела и по-прежнему в списке — поиск работает
        st = I.run_indexing("Занят", reindex=True)                      # файл освободился — повтор проходит
        V._close_all()
        assert st["status"] == "done" and _files_in_base("Занят") == {"А.txt", "Б.txt"}
    finally:
        if fh is not None:
            fh.close()
        V._close_all()


# ─────────────────────────── круг 2, R-D63-05: журнал программы ограничен ───────────────────────────
def test_r5_alternating_poll_errors_are_counted_not_repeated(monkeypatch):
    import time
    import app.gui.server as S
    monkeypatch.setattr(S, "_LAST_API_ERR", {"key": "", "t": 0.0})
    clock = {"t": 1000.0}
    monkeypatch.setattr(time, "monotonic", lambda: clock["t"])
    e1, e2 = ValueError("файл состояния индексации повреждён"), ValueError("файл состояния ответов повреждён")
    for _ in range(200):                                   # 200 циклов опроса: две ошибки чередуются
        S._log_api_error("index_state", {"project": "Ж5"}, None, e1)
        S._log_api_error("answers_state", {"project": "Ж5"}, None, e2)
        clock["t"] += 2.5
    lines = [ln for ln in _server_log().splitlines() if "ОШИБКА" in ln]
    assert len(lines) == 2                                 # на f29a14b: 400 строк
    clock["t"] += 600
    S._log_api_error("index_state", {"project": "Ж5"}, None, e1)
    last = _server_log().splitlines()[-1]
    assert "состояния индексации повреждён" in last and "повторилась ещё 199 раз" in last
    # действие пользователя — не опрос: повтор через 6 секунд записывается отдельной строкой, двойное нажатие — нет
    e3 = RuntimeError("файл «Ответы.docx» открыт в другой программе")
    S._log_api_error("export", {}, {"project": "Ж5"}, e3)
    S._log_api_error("export", {}, {"project": "Ж5"}, e3)
    clock["t"] += 6
    S._log_api_error("export", {}, {"project": "Ж5"}, e3)
    assert _server_log().count("ОШИБКА · выгрузка · объект «Ж5»") == 2
    # другой объект — другая ошибка
    S._log_api_error("index_state", {"project": "Другой"}, None, e1)
    assert "объект «Другой»" in _server_log().splitlines()[-1]


def test_r5_journal_is_rotated_with_one_previous_copy_and_keys_are_masked(monkeypatch):
    import app.gui.server as S
    from pmoos.paths import data_root
    monkeypatch.setattr(S, "_LOG_MAX", 2000)
    log = data_root() / "gui_server.log"
    for i in range(60):
        S._log(f"строка журнала номер {i:03d} " + "х" * 60)
    assert log.stat().st_size <= 2000 + 400                # файл не растёт без предела (на f29a14b — растёт)
    old = data_root() / "gui_server.log.1"
    assert old.exists() and sorted(p.name for p in data_root().glob("gui_server.log*")) == ["gui_server.log", "gui_server.log.1"]
    both = old.read_text(encoding="utf-8") + log.read_text(encoding="utf-8")
    assert "номер 059" in log.read_text(encoding="utf-8") and "номер 05" in both
    # ключ из текста ошибки поставщика ИИ в журнал не попадает
    monkeypatch.setenv("GROQ_API_KEY", "gsk_ТестовыйКлюч1234567890")
    monkeypatch.setenv("ОБЫЧНАЯ_ПЕРЕМЕННАЯ", "обычное-значение-без-секрета")
    monkeypatch.setattr(S, "_LAST_API_ERR", {"key": "", "t": 0.0})
    S._log_api_error("ai_probe", {}, {}, RuntimeError(
        "401 Unauthorized: Invalid API Key gsk_ТестовыйКлюч1234567890 (обычное-значение-без-секрета)"))
    tail = log.read_text(encoding="utf-8").splitlines()[-1]
    assert "gsk_ТестовыйКлюч1234567890" not in tail and "Invalid API Key ***" in tail
    assert "обычное-значение-без-секрета" in tail


# ─────────────────────────── круг 2, R-D63-06: файл-замок реестра держит другая программа ───────────────────────────
@pytest.mark.skipif(__import__("os").name != "nt", reason="отказ в доступе к открытому файлу — поведение Windows")
def test_r6_registry_lock_file_held_by_another_program(monkeypatch):
    import threading
    import time
    import pmoos.data.registry as R
    from pmoos.core.filelock import LockBusy
    key = R.INDICATORS[0]["key"]
    R.set_value("Замок6", key, "1")
    lock = R.registry_path("Замок6").with_name("registry.json.lock")
    assert lock.exists()
    monkeypatch.setattr(R, "REG_LOCK_TIMEOUT", 0.6)
    with _Held(lock):                                      # антивирус / синхронизация держат файл-замок открытым
        t0 = time.monotonic()
        with pytest.raises(LockBusy) as ei:                # на f29a14b: сразу PermissionError «[Errno 13] Permission denied…»
            R.set_value("Замок6", key, "2")
        msg = str(ei.value)
        assert time.monotonic() - t0 >= 0.5 and "держит открытым другая программа" in msg and "registry.json.lock" in msg
        assert "Errno" not in msg and "Permission" not in msg
    assert R.load_registry("Замок6")["indicators"][key]["value"] == "1"
    monkeypatch.setattr(R, "REG_LOCK_TIMEOUT", 10.0)
    held = _Held(lock)
    held.__enter__()
    threading.Timer(0.5, lambda: held.__exit__(None, None, None)).start()
    R.set_value("Замок6", key, "3")                        # отпустили за время ожидания — запись проходит
    assert R.load_registry("Замок6")["indicators"][key]["value"] == "3"


# ─────────────────────────── круг 2, R-D63-07: пропавший или пустой файл ответов ───────────────────────────
def test_r7_missing_or_empty_answers_file_is_restored_from_backup():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    for i, damage in enumerate(("missing", "{}", "null", '{"answers": []}', "[]")):
        prj = f"Д7-{i}"
        p = _two_saves(prj)                                # в файле 2 ответа, в резервной копии — 1
        if damage == "missing":
            p.unlink()
        else:
            p.write_text(damage, encoding="utf-8")
        info = S.api_answers_backup({"project": prj}, {})
        assert info["restorable"] is True and info["broken"] is False and info["count"] == 1    # на f29a14b кнопки нет
        assert info["missing"] is (damage == "missing") and info["empty"] is (damage != "missing")
        r = S.api_answers_restore({}, {"project": prj})    # на f29a14b: «файл ответов читается — восстанавливать нечего»
        assert r["ok"] and r["count"] == 1 and r["was"] == ("missing" if damage == "missing" else "empty")
        assert [a["number"] for a in B.load_answers(prj)["answers"]] == ["1"]
        if damage == "missing":
            assert r["kept"] == ""
        else:
            assert r["kept"].startswith("answers_пустой_") and p.with_name(r["kept"]).read_text(encoding="utf-8") == damage
    log = _server_log()
    assert "файла ответов не было" in log and "в файле не было ответов" in log


def test_r7_refusals_say_what_is_wrong_and_empty_file_does_not_wipe_backup():
    import app.gui.server as S
    from pmoos.pipeline import block1_answers as B
    # в файле есть ответы — отказ по делу (а не «файл ответов читается»)
    p = _two_saves("Д7-отказ")
    with pytest.raises(ValueError) as ei:
        S.api_answers_restore({}, {"project": "Д7-отказ"})
    assert "в файле ответов есть ответы (2)" in str(ei.value) and "восстанавливать нечего" in str(ei.value)
    assert S.api_answers_backup({"project": "Д7-отказ"}, {})["restorable"] is False
    # и файл, и копия без ответов — восстанавливать нечего, кнопки нет
    B._save("Д7-пусто", {"answers": []})
    B._save("Д7-пусто", {"answers": []})
    info = S.api_answers_backup({"project": "Д7-пусто"}, {})
    assert info["empty"] is True and info["restorable"] is False
    with pytest.raises(ValueError) as ei:
        S.api_answers_restore({}, {"project": "Д7-пусто"})
    assert "в резервной копии тоже нет ответов" in str(ei.value)
    # объект без файла ответов и без копии — кнопки нет
    assert S.api_answers_backup({"project": "Д7-новый"}, {})["restorable"] is False
    # пустой файл не затирает копию с ответами: первое сохранение после пропажи ответов её сохраняет
    p = _two_saves("Д7-копия")
    bak = p.with_name("answers.json.bak")
    p.write_text("{}", encoding="utf-8")
    B._save("Д7-копия", {"answers": [{"number": "9", "answer": "новый прогон"}]})
    assert [a["number"] for a in json.loads(bak.read_text(encoding="utf-8"))["answers"]] == ["1"]   # на f29a14b копия = «{}»
    B._save("Д7-копия", {"answers": [{"number": "9", "answer": "новый прогон, правка"}]})
    assert [a["number"] for a in json.loads(bak.read_text(encoding="utf-8"))["answers"]] == ["9"]   # дальше — как обычно


# ─────────────────────────── круг 3: посторонние ключи и ключи в кодировке адреса ───────────────────────────
def test_r3_foreign_keys_and_url_encoded_keys_are_masked_in_journal(monkeypatch):
    import time
    import app.gui.server as S
    monkeypatch.setenv("GROQ_API_KEY", "abc+def/ghi=jkl12345")
    known_url = "abc%2Bdef%2Fghi%3Djkl12345"
    secrets = [known_url, known_url.lower(),
               "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.sig",        # Authorization: Bearer <чужой>
               "ZZ99чужойКлюч7788", "sk-proj-AbCdEf0123456789XYZ", "hf_AbCdEfGhIjKlMnOpQrStUv",
               "AIzaSyA-1234567890abcdefghijk", "чужой%2Bтокен%3D1234567890"]
    text = (f"401 при запросе https://api.example/v1?x=1&api_key={secrets[0]} и {secrets[1]}; "
            f"Authorization: Bearer {secrets[2]}; api_key=ZZ99чужойКлюч7788; ключ {secrets[4]} отозван; "
            f"HF {secrets[5]}; ?key={secrets[6]}&q=1; token%3D{secrets[7]}")
    out = S._mask_secrets(text)
    for sec in secrets:
        assert sec not in out, sec                         # на a55a30b все восемь остаются открытыми
    assert "Bearer ***" in out and "api_key=***" in out and "?key=***&q=1" in out and "token%3D***" in out
    # соседние записи — не ключи: не трогаются
    for plain in ("max_tokens=4096 слишком много", "KeyError: 'exceedances_total'", "ключ: значение по умолчанию",
                  "файл key.txt не найден", "Раздел ПД №6_ООС_том 6.1.pdf", "sk-1", "token: нет", "Bearer",
                  "объект «Опочка»: сбор показателей запущен"):
        assert S._mask_secrets(plain) == plain, plain
    evil = ("key=" + " " * 5000) * 40 + "bearer " * 20000   # время линейное
    t0 = time.perf_counter()
    S._mask_secrets(evil)
    assert time.perf_counter() - t0 < 1.5
    S._log("ошибка поставщика: Authorization: Bearer " + secrets[2])
    assert secrets[2] not in _server_log() and "Bearer ***" in _server_log()
