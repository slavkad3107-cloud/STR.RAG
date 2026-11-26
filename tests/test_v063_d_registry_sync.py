# -*- coding: utf-8 -*-
"""v0.63, исполнитель D, круг 3 (допроверка R_D, R2-01): список документов объекта после загрузки из zip.

Опыт проверяющего: объект загружен из zip (базы в zip нет — реестр сброшен), потом база привезена отдельно, как
советует само предупреждение: в базе оба документа, в реестре 0, вкладка БАЗА «idle 0/0», тома ООС для ответов не
определяются, повторно загруженный том — «дубликат», второй в реестр не возвращается. Теперь реестр из zip сохраняется
и приводится к тому, что действительно лежит в базе, — в любом порядке переноса; если база привезена другая или
неполная — не «готово N/N» по старому списку, а расхождение с именами. Заодно: повреждённый index_state.json при запуске
индексации не обнуляется молча.

Все опыты — на маленькой базе во временной папке теста (страховка _sandbox_only)."""
from __future__ import annotations

import json
import pathlib
import shutil
import time

import pytest

T61 = "Раздел ПД №6_ООС_том 6.1.txt"
T62 = "Раздел ПД №6_ООС_том 6.2.txt"


def _sandbox_only():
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


def _base(project: str) -> dict:
    _sandbox_only()
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    from pmoos.index import registry_sync as RS
    store = V.VectorStore(load_config(), dim=8)
    try:
        return RS.base_documents(store, project)
    finally:
        store.close()


def _object_with_two_volumes(I, name: str) -> dict:
    import pmoos.index.vectorstore as V
    from pmoos.projects import register_project
    register_project(name)
    _put(name, T61, "Протяжённость участка первого комплекса 5,92 км. ")
    _put(name, T62, "Площадь отвода второго комплекса 14,1 га. ")
    st = I.run_indexing(name)
    V._close_all()
    assert st["status"] == "done" and set(st["files"]) == {T61, T62}
    return st


def _wait_synced(I, name: str, sec: float = 20.0) -> dict:
    from pmoos.index import registry_sync as RS
    t0 = time.monotonic()
    while time.monotonic() - t0 < sec:
        st = I.read_state(name)
        if not RS.pending(st):
            return st
        time.sleep(0.1)
    pytest.fail("список документов так и не сверен с базой")


def _drop_object_keep_base(name: str):
    """Объекта на этом компьютере нет, а база его есть (перенесена раньше zip)."""
    from pmoos.projects import _dir_nocreate, forget_project
    shutil.rmtree(_dir_nocreate(name))
    forget_project(name)


# ─────────────────────────── правило сверки (без базы) ───────────────────────────
def test_reconcile_rules():
    from pmoos.index import registry_sync as RS
    zreg = {"files": {"А.pdf": {"status": "done", "chunks": 10, "section": "OOS", "raw_sha": "s1"},
                      "Б.pdf": {"status": "done", "chunks": 7, "section": "POS"},
                      "Скан.pdf": {"status": "empty", "chunks": 0, "error": "без текста"}},
            "status": "done", "message": "Готово"}
    # база совпадает со списком — подтверждение, записи из zip целы (раздел, отпечаток)
    st = {"status": "idle", "files": {}, "zip_registry": json.loads(json.dumps(zreg)), "imported_without_base": ["А.pdf"]}
    rep = RS.reconcile(st, {"А.pdf": {"chunks": 10, "section": "OOS"}, "Б.pdf": {"chunks": 7, "section": "POS"}})
    assert rep["clean"] and st["status"] == "done" and (st["done_files"], st["total_files"]) == (2, 2)
    assert st["files"]["А.pdf"] == {"status": "done", "chunks": 10, "section": "OOS", "raw_sha": "s1"}
    assert st["files"]["Скан.pdf"]["status"] == "empty"            # история загрузок — как была
    assert st["message"] == "Список документов сверен с базой поиска: 2 документа."
    assert not RS.pending(st) and "imported_without_base" not in st and "registry_mismatch" not in st
    # база неполная, с чужим документом и другим числом фрагментов — расхождение с именами, не «готово 2/2»
    st = {"status": "idle", "files": {}, "zip_registry": json.loads(json.dumps(zreg))}
    rep = RS.reconcile(st, {"А.pdf": {"chunks": 4, "section": "OOS"}, "Чужой.pdf": {"chunks": 3, "section": "IEI"}})
    assert not rep["clean"] and rep["missing"] == ["Б.pdf"] and rep["extra"] == ["Чужой.pdf"]
    assert rep["changed"] == [("А.pdf", 10, 4)]
    assert (st["done_files"], st["total_files"]) == (2, 3) and set(st["files"]) == {"А.pdf", "Чужой.pdf", "Скан.pdf"}
    assert st["files"]["А.pdf"]["chunks"] == 4 and st["files"]["Чужой.pdf"]["section"] == "IEI"
    msg = st["message"]
    assert msg.startswith("⚠ База поиска объекта не совпадает со списком документов: в базе 2, в списке было 2.")
    assert "В базе НЕТ 1: «Б.pdf»" in msg and "В списке не было 1: «Чужой.pdf»" in msg
    assert "«А.pdf» — в базе 4, в списке было 10" in msg
    assert st["registry_mismatch"]["missing"] == ["Б.pdf"]
    # своя свежая запись важнее записи из zip; база пуста — список пуст и всё названо отсутствующим
    st = {"status": "idle", "files": {"А.pdf": {"status": "done", "chunks": 12, "section": "OOS", "raw_sha": "новый"}},
          "zip_registry": json.loads(json.dumps(zreg))}
    RS.reconcile(st, {"А.pdf": {"chunks": 12, "section": "OOS"}})
    assert st["files"]["А.pdf"]["raw_sha"] == "новый"
    st = {"status": "idle", "files": {}, "zip_registry": json.loads(json.dumps(zreg))}
    rep = RS.reconcile(st, {})
    assert rep["missing"] == ["А.pdf", "Б.pdf"] and st["status"] == "idle" and (st["done_files"], st["total_files"]) == (0, 2)
    # регистр и вид косой черты в имени — тот же документ
    st = {"status": "idle", "files": {}, "zip_registry": {"files": {"ООС/Том.pdf": {"status": "done", "chunks": 2}}}}
    assert RS.reconcile(st, {"оос\\том.PDF": {"chunks": 2, "section": "OOS"}})["clean"]
    assert RS.pending({"registry_lost": "x.json"}) and not RS.pending({"files": {}}) and not RS.pending({})


# ─────────────────────────── оба порядка переноса на настоящей маленькой базе ───────────────────────────
def test_zip_first_then_base_restores_registry_checked_against_base(monkeypatch, tmp_path):
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.paths import qdrant_dir
    from pmoos.projects import export_project, delete_project, collection_registered
    I = _env(monkeypatch)
    monkeypatch.setattr(S, "_SYNC_JOBS", {})
    try:
        st0 = _object_with_two_volumes(I, "Перенос")
        z = export_project("Перенос").read_bytes()
        cloud = tmp_path / "облако"
        shutil.copytree(qdrant_dir(), cloud)                    # «база в облако»
        delete_project("Перенос")
        V._close_all()
        r = S.api_project_import({"name": "Перенос.zip"}, z)   # сначала zip
        assert "базы поиска в zip нет" in r["warning"] and "список документов восстановится сам" in r["warning"]
        st = I.read_state("Перенос")
        assert st["files"] == {} and st["status"] == "idle" and set(st["zip_registry"]["files"]) == {T61, T62}
        assert S.api_index_state({"project": "Перенос"}, None)["status"] == "idle"     # базы нет — ничего не происходит
        shutil.copytree(cloud, qdrant_dir(), dirs_exist_ok=True)     # потом «база_из_облака.bat», как советует сообщение
        assert collection_registered("Перенос")
        S.api_index_state({"project": "Перенос"}, None)         # вкладка БАЗА опрашивает состояние — сверка в фоне
        st = _wait_synced(I, "Перенос")
        V._close_all()
        assert set(st["files"]) == {T61, T62}                   # на 8285739: {} — «в базе 2 документа, в реестре 0»
        assert st["files"][T61] == st0["files"][T61] and st["files"][T62] == st0["files"][T62]   # раздел, отпечаток — целы
        assert st["status"] == "done" and (st["done_files"], st["total_files"]) == (2, 2)
        assert st["message"] == "Список документов сверен с базой поиска: 2 документа."
        out = S.api_index_state({"project": "Перенос"}, None)
        assert out["status"] == "done" and out["done_files"] == 2
        from pmoos.pipeline import volumes as VOL
        assert {f for f, fi in VOL._state_files("Перенос").items() if fi.get("section") == st0["files"][T61]["section"]} == {T61, T62}
        # повторно загруженный том не ломает список: оба документа в реестре, в базе без дублей
        _put("Перенос", T61, "Протяжённость участка первого комплекса 5,92 км. ")
        st = I.run_indexing("Перенос")
        V._close_all()
        assert st["status"] == "done" and {k for k, v in st["files"].items() if v["status"] == "done"} == {T61, T62}
        assert set(_base("Перенос")) == {T61, T62}
    finally:
        V._close_all()


def test_base_first_then_zip_keeps_registry_and_names_real_differences(monkeypatch):
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.config import load_config
    from pmoos.index import registry_sync as RS
    from pmoos.projects import export_project
    I = _env(monkeypatch)
    try:
        # база на месте и совпадает со списком из zip — без предупреждения, список подтверждён
        st0 = _object_with_two_volumes(I, "Сначала база")
        z = export_project("Сначала база").read_bytes()
        _drop_object_keep_base("Сначала база")
        r = S.api_project_import({"name": "x.zip"}, z)
        V._close_all()
        assert "warning" not in r
        st = I.read_state("Сначала база")
        assert st["files"] == st0["files"] and st["status"] == "done" and not RS.pending(st)
        assert st["message"] == "Список документов сверен с базой поиска: 2 документа."
        # база привезена ДРУГАЯ: тома 6.2 в ней нет, зато есть документ, которого не было в списке из zip
        z_old = export_project("Сначала база").read_bytes()
        _put("Сначала база", "Справка о фоне.txt", "Фоновые концентрации приняты по справке. ")
        I.run_indexing("Сначала база")
        V._close_all()
        store = V.VectorStore(load_config(), dim=8)
        try:
            store.delete_by_file("Сначала база", T62)
        finally:
            store.close()
        _drop_object_keep_base("Сначала база")
        r = S.api_project_import({"name": "x.zip"}, z_old)
        V._close_all()
        w = r["warning"]
        assert w.startswith("⚠ База поиска объекта не совпадает со списком документов: в базе 2, в списке было 2.")
        assert f"В базе НЕТ 1: «{T62}»" in w and "В списке не было 1: «Справка о фоне.txt»" in w
        st = I.read_state("Сначала база")
        assert set(st["files"]) == {T61, "Справка о фоне.txt"}  # список = то, что действительно в базе
        assert (st["done_files"], st["total_files"]) == (2, 3) and st["message"] == w     # не «готово 2/2» по старому
        assert st["registry_mismatch"]["missing"] == [T62] and not RS.pending(st)
        assert st["files"]["Справка о фоне.txt"]["note"].startswith("есть в базе поиска")
    finally:
        V._close_all()


def test_same_zip_twice_and_own_indexing_after_zip_without_base(monkeypatch):
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.index import registry_sync as RS
    from pmoos.projects import export_project, delete_project, list_projects
    I = _env(monkeypatch)
    try:
        _object_with_two_volumes(I, "Дважды")
        z = export_project("Дважды").read_bytes()
        delete_project("Дважды")
        V._close_all()
        r1 = S.api_project_import({"name": "Дважды.zip"}, z)
        st1 = json.dumps(I.read_state("Дважды"), sort_keys=True, ensure_ascii=False)
        r2 = S.api_project_import({"name": "Дважды.zip"}, z)    # тот же zip ещё раз — отдельный объект «… (импорт)»
        assert r1["project"] == "Дважды" and r2["project"] == "Дважды (импорт)" and "базы поиска в zip нет" in r2["warning"]
        st1b = I.read_state("Дважды")
        st1b.pop("updated_at", None), st1b.pop("heartbeat", None)
        before = json.loads(st1)
        before.pop("updated_at", None), before.pop("heartbeat", None)
        assert st1b == before and {"Дважды", "Дважды (импорт)"} <= set(list_projects())    # первый объект не тронут
        # базу так и не привезли: том загружен заново и проиндексирован — список = то, что в базе; отметка снята
        _put("Дважды", T61, "Протяжённость участка первого комплекса 5,92 км. ")
        st = I.run_indexing("Дважды")
        V._close_all()
        assert st["status"] == "done" and {k for k, v in st["files"].items() if v.get("status") == "done"} == {T61}
        assert not RS.pending(st) and set(_base("Дважды")) == {T61}
        # круг 4: недостающим называется только том, которого в базе нет и ПОСЛЕ индексации (6.1 только что вошёл)
        assert f"в базе по-прежнему нет 1: «{T62}»" in st["message"] and st["message"].count(T61) == 0
        assert st["registry_mismatch"] == {"missing": [T62], "extra": [], "changed": []}
    finally:
        V._close_all()


def test_poll_opens_base_only_when_registry_is_pending_and_base_is_there(monkeypatch):
    import app.gui.server as S
    from pmoos.index import indexer as I, registry_sync as RS
    import pmoos.projects as PR
    _sandbox_only()
    calls, registered = [], {"v": False}
    monkeypatch.setattr(RS, "apply", lambda p, cfg=None, store=None: (calls.append(p), {"done": False})[1])
    monkeypatch.setattr(PR, "collection_registered", lambda name: registered["v"])
    monkeypatch.setattr(S, "_SYNC_JOBS", {})
    I.write_state("Опрос", {"status": "done", "files": {"А.pdf": {"status": "done", "chunks": 3}}})
    S.api_index_state({"project": "Опрос"}, None)
    time.sleep(0.2)
    assert calls == []                                          # сверять нечего — база не открывается
    I.write_state("Опрос", {"status": "idle", "files": {}, "zip_registry": {"files": {"А.pdf": {"status": "done", "chunks": 3}}}})
    S.api_index_state({"project": "Опрос"}, None)
    time.sleep(0.2)
    assert calls == []                                          # базы объекта нет — не открывается
    registered["v"] = True
    S.api_index_state({"project": "Опрос"}, None)
    time.sleep(0.3)
    assert calls == ["Опрос"]
    S.api_index_state({"project": "Опрос"}, None)               # следующий опрос через 2,5 с — не раньше чем через 30 с
    time.sleep(0.2)
    assert calls == ["Опрос"]
    I.write_state("Опрос", {"status": "running", "pid": 0, "files": {}, "zip_registry": {"files": {}}})
    monkeypatch.setattr(S, "_SYNC_JOBS", {})
    S.api_index_state({"project": "Опрос"}, None)
    time.sleep(0.2)
    assert calls == ["Опрос"]                                   # идёт индексация — сверит сам процесс


# ─────────────────────────── повреждённый реестр индексации ───────────────────────────
def test_broken_index_state_is_kept_aside_and_rebuilt_from_base(monkeypatch):
    import pmoos.index.vectorstore as V
    from pmoos.paths import project_paths
    from pmoos.projects import leftover_state, _set_leftover_flag
    I = _env(monkeypatch)
    try:
        st0 = _object_with_two_volumes(I, "Обрыв")
        sp = project_paths("Обрыв")["index_state"]
        whole = sp.read_text(encoding="utf-8")
        # один сбой чтения (файл в этот миг заменяют) — реестр цел, копий нет
        real = pathlib.Path.read_text
        left = {"n": 1}

        def flaky(self, *a, **k):
            if self.name == "index_state.json" and left["n"] > 0:
                left["n"] -= 1
                raise PermissionError(13, "Процесс не может получить доступ к файлу")
            return real(self, *a, **k)
        monkeypatch.setattr(pathlib.Path, "read_text", flaky)
        assert set(I.read_state("Обрыв")["files"]) == {T61, T62}     # на 8285739: {} — «idle», реестр считался пустым
        monkeypatch.setattr(pathlib.Path, "read_text", real)
        assert I._keep_broken_state("Обрыв") == "" and not list(sp.parent.glob("index_state_повреждён_*"))
        # файл обрезан — при запуске индексации копия кладётся рядом, список восстанавливается по базе
        broken = whole[: len(whole) // 2]
        sp.write_text(broken, encoding="utf-8")
        _set_leftover_flag("Обрыв", True)                       # и неснятая отметка об остатках при этом не действует
        _put("Обрыв", "Том 6.3.txt", "Численность работающих третьего комплекса 45 человек. ")
        st = I.run_indexing("Обрыв")
        V._close_all()
        kept = list(sp.parent.glob("index_state_повреждён_*.json"))
        assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == broken        # на 8285739: копии нет
        done = {k for k, v in st["files"].items() if v.get("status") == "done"}
        assert done == {T61, T62, "Том 6.3.txt"} and set(_base("Обрыв")) == done        # на 8285739: в реестре один 6.3
        assert st["files"][T61]["section"] == st0["files"][T61]["section"] and st["files"][T61]["chunks"] == st0["files"][T61]["chunks"]
        assert "был повреждён и восстановлен по базе поиска" in st["message"] and kept[0].name in st["message"]
        assert "registry_lost" not in st and "registry_note" not in st
        # отметка «реестр потерян» сама по себе: остатки базы не удаляются, пока список не восстановлен
        sp.write_text(broken, encoding="utf-8")
        _set_leftover_flag("Обрыв", True)
        assert leftover_state("Обрыв") == "void"
        name = I._keep_broken_state("Обрыв")
        assert name.startswith("index_state_повреждён_") and I.read_state("Обрыв")["registry_lost"] == name
        assert leftover_state("Обрыв") == "void"
        assert "был повреждён" in I.read_state("Обрыв")["message"]
    finally:
        V._close_all()


def test_broken_index_state_is_not_overwritten_by_any_state_write(monkeypatch):
    """Не только запуск индексации: любая запись состояния (смена типа объекта, отмена переиндексации) раньше молча
    заменяла повреждённый реестр пустым."""
    import app.gui.server as S
    from pmoos.index import indexer as I
    from pmoos.paths import project_paths
    _sandbox_only()
    for i, act in enumerate((lambda p: S.api_object_type({}, {"project": p, "value": "линейный"}),
                             lambda p: I.write_state(p, {"status": "idle", "files": {}}))):
        prj = f"Запись{i}"
        sp = project_paths(prj)["index_state"]
        broken = '{"status": "done", "files": {"Том 6.1.pdf": {"status": "done", "chu'
        sp.write_text(broken, encoding="utf-8")
        monkeypatch.setattr(I, "_STATE_CHECKED", set())        # «новый процесс»
        act(prj)
        kept = list(sp.parent.glob("index_state_повреждён_*.json"))
        assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == broken      # на 8285739: копии нет
        assert I.read_state(prj)["registry_lost"] == kept[0].name
        I.write_state(prj, dict(I.read_state(prj), message="ещё запись"))            # дальше — обычные записи, копий не прибавляется
        assert len(list(sp.parent.glob("index_state_повреждён_*.json"))) == 1
    # целый файл и отсутствующий файл — без копий и отметок
    I.write_state("Целый", {"status": "done", "files": {}})
    monkeypatch.setattr(I, "_STATE_CHECKED", set())
    I.write_state("Целый", {"status": "done", "files": {}})
    assert "registry_lost" not in I.read_state("Целый")
    assert not list(project_paths("Целый")["index_state"].parent.glob("index_state_повреждён_*"))


# ─────────────────────────── круг 4: три наблюдения второй допроверки ───────────────────────────
def test_r4_indexing_summary_names_only_documents_still_missing_after_it(monkeypatch):
    """«zip без базы → загружен один том → Индексировать»: итог называл недостающим и только что проиндексированный
    том 6.1 — перечень был посчитан до индексации."""
    import app.gui.server as S
    import pmoos.index.vectorstore as V
    from pmoos.projects import export_project, delete_project
    I = _env(monkeypatch)
    try:
        for name, upload, still in (("Итог1", [T61], [T62]), ("Итог2", [T61, T62], []), ("Итог3", ["Иной.txt"], [T61, T62])):
            _object_with_two_volumes(I, name)
            z = export_project(name).read_bytes()
            delete_project(name)
            V._close_all()
            S.api_project_import({"name": name + ".zip"}, z)
            for f in upload:
                _put(name, f, f"Текст документа {f} для повторной индексации. ")
            st = I.run_indexing(name)
            V._close_all()
            msg = st["message"]
            assert st["status"] == "done" and "registry_rep" not in st
            for f in upload:                                # проиндексированное этим запуском недостающим не названо
                assert msg.count(f) == 0, (name, msg)       # на 91e067f: «В базе НЕТ 2: том 6.1, том 6.2»
            if still:
                assert f"в базе по-прежнему нет {len(still)}: " + ", ".join(f"«{x}»" for x in still) in msg
                assert st["registry_mismatch"]["missing"] == still
            else:
                assert "по-прежнему нет" not in msg and "НЕТ" not in msg and "registry_mismatch" not in st
    finally:
        V._close_all()


def test_r4_broken_state_file_is_visible_on_base_tab_before_any_write():
    """Пока повреждённый index_state.json никто не записывал, вкладка БАЗА показывала пустое состояние без слова о
    повреждении."""
    import app.gui.server as S
    from pmoos.index import indexer as I
    from pmoos.paths import project_paths
    _sandbox_only()
    sp = project_paths("Видно")["index_state"]
    broken = '{"status": "done", "files": {"Том 6.1.pdf": {"status": "done", "chu'
    sp.write_text(broken, encoding="utf-8")
    out = S.api_index_state({"project": "Видно"}, None)
    assert out["status"] == "idle"
    assert "Файл состояния индексации повреждён" in out["message"]          # на 91e067f: message == None
    assert "восстановится по базе" in out["message"] and "копия" in out["message"]
    assert sp.read_text(encoding="utf-8") == broken and len(list(sp.parent.iterdir())) == 1    # показ ничего не пишет
    assert I.read_state("Видно").get("state_broken") is True
    # первая запись: признак в файл не попадает, копия кладётся рядом, отметка «восстановить по базе» ставится
    st = I.read_state("Видно")
    st["object_type"] = "линейный"
    I._STATE_CHECKED.discard(str(sp))
    I.write_state("Видно", st)
    saved = json.loads(sp.read_text(encoding="utf-8"))
    assert "state_broken" not in saved and saved["registry_lost"].startswith("index_state_повреждён_")
    assert "state_broken" not in I.read_state("Видно")
    # соседние случаи: целый файл, файла нет — никакого предупреждения
    I.write_state("Цел", {"status": "done", "files": {}, "message": "Готово"})
    assert S.api_index_state({"project": "Цел"}, None)["message"] == "Готово"
    assert "state_broken" not in I.read_state("Нету") and not S.api_index_state({"project": "Нету"}, None)["message"]


def test_r4_restoring_empty_list_from_base_is_not_reported_as_mismatch(monkeypatch):
    """После восстановления списка по базе шло «⚠ не совпадает… в списке было 0» — читалось как ошибка."""
    import pmoos.index.vectorstore as V
    from pmoos.index import registry_sync as RS
    from pmoos.paths import project_paths
    base = {"А.pdf": {"chunks": 10, "section": "OOS"}, "Б.pdf": {"chunks": 7, "section": "POS"}}
    st = {"status": "idle", "files": {}, "registry_lost": "index_state_повреждён_1.json"}
    rep = RS.reconcile(st, dict(base))
    assert rep["clean"] and rep["restored"] and "registry_mismatch" not in st
    assert st["message"] == ("Список проиндексированных документов был повреждён и восстановлен по базе поиска: "
                             "2 документа (копия повреждённого файла: index_state_повреждён_1.json).")
    assert "⚠" not in st["message"] and "не совпадает" not in st["message"]        # на 91e067f: «⚠ … в списке было 0»
    assert st["files"]["А.pdf"]["note"] == "запись восстановлена по базе поиска" and (st["done_files"], st["total_files"]) == (2, 2)
    # соседние случаи: база пуста; настоящее расхождение списка из zip по-прежнему называется расхождением
    st = {"status": "idle", "files": {}, "registry_lost": "к.json"}
    assert "документов в базе нет" in RS.reconcile(st, {})["message"] and "⚠" not in st["message"]
    st = {"status": "idle", "files": {}, "zip_registry": {"files": {"А.pdf": {"status": "done", "chunks": 10}}}}
    rep = RS.reconcile(st, {"Чужой.pdf": {"chunks": 3, "section": "IEI"}})
    assert not rep["clean"] and not rep["restored"] and st["message"].startswith("⚠ База поиска объекта не совпадает")
    # целиком, через индексацию: итог — «восстановлен», без «не совпадает»
    I = _env(monkeypatch)
    try:
        _object_with_two_volumes(I, "Восст")
        sp = project_paths("Восст")["index_state"]
        sp.write_text(sp.read_text(encoding="utf-8")[:40], encoding="utf-8")
        I._STATE_CHECKED.discard(str(sp))
        _put("Восст", "Том 6.3.txt", "Численность работающих третьего комплекса 45 человек. ")
        st = I.run_indexing("Восст")
        V._close_all()
        assert "был повреждён и восстановлен по базе поиска: 2 документа" in st["message"]
        assert "не совпадает" not in st["message"] and "В списке не было" not in st["message"] and "registry_mismatch" not in st
        assert {k for k, v in st["files"].items() if v.get("status") == "done"} == {T61, T62, "Том 6.3.txt"}
    finally:
        V._close_all()
