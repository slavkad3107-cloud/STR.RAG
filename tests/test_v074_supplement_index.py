"""Проверка адресной догрузки на диске и в реестре одноразового проекта."""
import hashlib
import json
import os
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from pmoos.index import indexer
from pmoos.ingest.uploads import save_bytes
from pmoos.paths import project_paths
from pmoos.pipeline.supplement_index import inventory, verified_files
from pmoos.projects import register_project
from pmoos.versioning import versions

PROJECT = "Учебная проверка приложений"
FIRST = "ЗАМ№31_Справка.pdf"
SECOND = "ЗАМ№31_Справка ред.2.pdf"


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    register_project(PROJECT)
    paths = project_paths(PROJECT)
    assert paths["root"].resolve().is_relative_to(tmp_path.resolve())
    paths["uploads"].mkdir(parents=True, exist_ok=True)
    return paths


def sha(content):
    return hashlib.sha256(content).hexdigest()


def indexed(content, **override):
    return dict({"status": "done", "chunks": 2, "raw_sha": sha(content)}, **override)


def state(paths, files, status="done"):
    paths["index_state"].write_text(json.dumps(dict(files=files, status=status)), encoding="utf-8")


def test_paths_including_zip_and_duplicate_basenames_are_scoped_to_number(paths, monkeypatch):
    assert inventory(PROJECT) == {}
    up = paths["uploads"]
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        archive.writestr("часть/том/лист.pdf", b"pdf")
        archive.writestr("часть/вложение.zip", b"zip")
    saved = save_bytes(PROJECT, "Пакет.zip", buf.getvalue(), remark="31.2")
    assert saved == ["ЗАМ№31.2_часть__том__лист.pdf"] and len(saved.skipped) == 1
    files = {f"Б\\{FIRST}": b"first", f"А/{FIRST}": b"second", "ЗАМ№310_лист.pdf": b"third",
             "ЗАМ№А-2_лист.pdf": b"fourth", "ЗАМ№31_каталог/без_номера.pdf": b"other"}
    for name, raw in files.items():
        path = up / name.replace("\\", "/")
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(raw)
    assert inventory(PROJECT) == {
        "31": [f"А/{FIRST}", f"Б/{FIRST}"], "31.2": list(saved),
        "310": ["ЗАМ№310_лист.pdf"], "А-2": ["ЗАМ№А-2_лист.pdf"],
    }
    state(paths, {f"Б\\{FIRST}": indexed(b"first", raw_sha=sha(b"first").upper()),
                  f"А/{FIRST}": indexed(b"second"), saved[0]: indexed(b"pdf"),
                  "ЗАМ№А-2_лист.pdf": {"status": "error"}, "ЗАМ№310_лист.pdf": None})
    seen = []
    real = indexer._file_sha256
    monkeypatch.setattr(indexer, "_file_sha256", lambda p: seen.append(p) or real(p))
    assert verified_files(PROJECT, "31") == {f"Б\\{FIRST}": sha(b"first"), f"А/{FIRST}": sha(b"second")}
    assert seen == [up / "А" / FIRST, up / "Б" / FIRST]
    assert verified_files(PROJECT, "31.2") == {saved[0]: sha(b"pdf")}


@pytest.mark.parametrize("number", ["", None, True, 31, "31_2", "31/2", "31 "])
def test_invalid_number(paths, number):
    with pytest.raises(ValueError, match="номер"):
        verified_files(PROJECT, number)


@pytest.mark.parametrize(("changes", "message"), [
    (dict(status="error"), "ошибка"), (dict(status="empty"), "нет распознанного текста"),
    (dict(status="skipped"), "пропущена"), (dict(status="pending"), "не проиндексирован"),
    (dict(status=[]), "не проиндексирован"), (dict(chunks=0), "фрагментов"),
    (dict(chunks=True), "фрагментов"), (dict(raw_sha=None), "контрольной суммы"),
    (dict(raw_sha="X" * 64), "контрольной суммы"),
])
def test_one_bad_file_prevents_partial_answer_even_for_duplicate_of_other_remark(paths, changes, message):
    for name, data in [(FIRST, b"copy"), ("ЗАМ№31_План.pdf", b"plan"), ("ЗАМ№1_Справка.pdf", b"copy")]:
        (paths["uploads"] / name).write_bytes(data)
    state(paths, {FIRST: indexed(b"copy", **changes), "ЗАМ№31_План.pdf": indexed(b"plan"),
                  "ЗАМ№1_Справка.pdf": indexed(b"copy")})
    with pytest.raises(ValueError, match=message) as cause:
        verified_files(PROJECT, "31")
    assert FIRST in str(cause.value)


def test_added_missing_empty_and_replaced_without_changing_size_or_mtime(paths):
    state(paths, {})
    with pytest.raises(ValueError, match="Нет догруженных"):
        verified_files(PROJECT, "31")
    path = paths["uploads"] / FIRST
    path.write_bytes(b"old")
    with pytest.raises(ValueError, match="ещё не проиндексирован"):
        verified_files(PROJECT, "31")
    state(paths, {FIRST: indexed(b"old")})
    original = path.stat()
    path.write_bytes(b"new")
    os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns))
    with pytest.raises(ValueError, match="изменился"):
        verified_files(PROJECT, "31")
    path.write_bytes(b"")
    with pytest.raises(ValueError, match="пуст"):
        verified_files(PROJECT, "31")
    path.unlink()
    with pytest.raises(ValueError, match="отсутствует"):
        verified_files(PROJECT, "31")


def test_busy_incomplete_or_damaged_index_and_unreadable_input(paths, monkeypatch):
    (paths["uploads"] / FIRST).write_bytes(b"data")
    table = {FIRST: indexed(b"data")}
    paths["index_state"].write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="недоступен"):
        verified_files(PROJECT, "31")
    for status in ("running", "paused", "error", "idle"):
        state(paths, table, status)
        with pytest.raises(ValueError, match="Идёт|не завершена"):
            verified_files(PROJECT, "31")
    state(paths, table)
    with monkeypatch.context() as m:
        m.setattr(indexer, "is_running", lambda project: True)
        with pytest.raises(ValueError, match="Идёт"):
            verified_files(PROJECT, "31")
    monkeypatch.setattr(indexer, "_file_sha256", lambda path: "")
    with pytest.raises(ValueError, match="прочитать"):
        verified_files(PROJECT, "31")


@pytest.mark.parametrize("flag", [{"zip_registry": {}}, {"registry_lost": "broken.json"},
                                  {"imported_without_base": True}])
def test_archived_registry_cannot_stand_in_for_live_index(paths, flag):
    (paths["uploads"] / FIRST).write_bytes(b"old")
    saved = dict(status="done", files={FIRST: indexed(b"old")}, **flag)
    paths["index_state"].write_text(json.dumps(saved), encoding="utf-8")
    with pytest.raises(ValueError, match="сверен с базой"):
        verified_files(PROJECT, "31")


def revisions(paths):
    assert save_bytes(PROJECT, "Справка.pdf", b"old", remark="31") == [FIRST]
    state(paths, {FIRST: indexed(b"old")})
    assert save_bytes(PROJECT, "Справка.pdf", b"new", remark="31") == [SECOND]
    with pytest.raises(ValueError, match="не проиндексирован"):
        verified_files(PROJECT, "31")
    state(paths, {FIRST: indexed(b"old"), SECOND: indexed(b"new")})
    key, = versions.analyze_versions(PROJECT)["groups"]
    return key


def test_manual_selection_of_old_revision_is_respected_even_if_newer_missing(paths):
    key = revisions(paths)
    assert verified_files(PROJECT, "31") == {SECOND: sha(b"new")}
    versions.set_current_version(PROJECT, key, FIRST)
    assert versions.inactive_files(PROJECT) == {SECOND}
    (paths["uploads"] / SECOND).unlink()
    registry = paths["versions"]
    before = registry.read_bytes(), registry.stat().st_mtime_ns
    assert verified_files(PROJECT, "31") == {FIRST: sha(b"old")}
    assert (registry.read_bytes(), registry.stat().st_mtime_ns) == before
    versions.set_current_version(PROJECT, key, SECOND)
    with pytest.raises(ValueError, match="отсутствует"):
        verified_files(PROJECT, "31")


@pytest.mark.parametrize("old_registry", [False, True])
def test_missing_or_outdated_registry_does_not_allow_two_revisions(paths, old_registry):
    (paths["uploads"] / FIRST).write_bytes(b"old")
    if old_registry:
        versions.analyze_versions(PROJECT)
    (paths["uploads"] / SECOND).write_bytes(b"new")
    state(paths, {FIRST: indexed(b"old"), SECOND: indexed(b"new")})
    with pytest.raises(ValueError, match="активная редакция") as exc:
        verified_files(PROJECT, "31")
    assert FIRST in str(exc.value) and SECOND in str(exc.value)


@pytest.mark.parametrize("active", ["ЗАМ№310_Справка.pdf", "ЗАМ№31_нет.pdf"])
def test_inactive_without_matching_current_in_same_group_fails(paths, active):
    for name in (FIRST, "ЗАМ№31_План.pdf"):
        (paths["uploads"] / name).write_bytes(b"one")
    state(paths, {FIRST: indexed(b"one"), "ЗАМ№31_План.pdf": indexed(b"one")})
    groups = {"one": {"versions": [{"file": FIRST, "is_current": False},
                                   {"file": active, "is_current": True}]},
              "two": {"versions": [{"file": "ЗАМ№31_План.pdf", "is_current": True}]}}
    paths["versions"].write_text(json.dumps({"groups": groups}), encoding="utf-8")
    with pytest.raises(ValueError, match="активной редакции"):
        verified_files(PROJECT, "31")
    paths["versions"].write_text("?", encoding="utf-8")
    with pytest.raises(ValueError, match="реестр редакций"):
        verified_files(PROJECT, "31")


def test_revision_switch_during_read_rejected(paths, monkeypatch):
    key = revisions(paths)
    real = indexer._file_sha256

    def switch(path):
        digest = real(path)
        versions.set_current_version(PROJECT, key, FIRST)
        return digest

    monkeypatch.setattr(indexer, "_file_sha256", switch)
    with pytest.raises(ValueError, match="изменились"):
        verified_files(PROJECT, "31")


def test_only_addressed_uploads_survive_automatic_cleanup(paths):
    up = paths["uploads"]
    (up / "том").mkdir()
    files = [up / FIRST, up / "том" / "ЗАМ№А-2_Лист.pdf", up / "Обычный.pdf", up / "ЗАМ№_Лист.pdf"]
    for file in files:
        file.write_bytes(b"pdf")
    table = {FIRST: indexed(b"pdf")}
    state(paths, table)
    report = indexer._cleanup_sources(files, dict(files=table), {})
    assert report.startswith("2 файлов")
    assert [f.exists() for f in files] == [True, True, False, False]
    assert verified_files(PROJECT, "31") == {FIRST: sha(b"pdf")}


def test_indexing_adds_only_supplement_groups_after_other_volumes_cleaned(paths, monkeypatch):
    """Действующий индексатор, локальные тексты. Внешние модели и хранилище заменены."""
    from pmoos.config import Config
    from pmoos.data import registry
    from pmoos.index import embeddings, vectorstore

    collected = []
    model = SimpleNamespace(dim=1, embed_documents=lambda texts: [[1.0]] * len(texts))
    # При следующей загрузке индексатор проверяет отпечатки уже записанных фрагментов.
    points = []
    coll = SimpleNamespace(name=vectorstore.collection_name(PROJECT))
    client = SimpleNamespace(get_collections=lambda: SimpleNamespace(collections=[coll]),
                             scroll=lambda **kw: (points, None))
    store = SimpleNamespace(ensure_collection=lambda p: None, existing_doc_shas=lambda p: set(),
                            client=lambda: client, count=lambda p: len(points), close=lambda: None,
                            upsert_chunks=lambda p, chunks, vectors: points.extend(
                                SimpleNamespace(id=c["id"], payload=dict(c["payload"], text=c["text"]))
                                for c in chunks))
    monkeypatch.setattr(embeddings, "Embedder", lambda cfg: model)
    monkeypatch.setattr(vectorstore, "VectorStore", lambda cfg, dim: store)
    monkeypatch.setattr(indexer, "_hf_model_cached", lambda _: True)
    monkeypatch.setattr(registry, "extract_from_index", lambda p, cfg: collected.append(versions.inactive_files(p)))
    monkeypatch.setattr(registry, "summary", lambda p: {"заполнено": 0})

    def run():
        outcome = indexer.run_indexing(PROJECT, Config({"storage": {"keep_sources": False}}))
        assert outcome["status"] == "done", outcome["message"]
        assert (paths["root"] / "bm25_corpus.pkl").is_file()
        assert "Не удалось обновить редакции" not in outcome["message"]

    up = paths["uploads"]
    for name in ("ПЗ.txt", "ПЗ_корр.txt"):
        (up / name).write_text(f"Пояснительная записка {name} по объекту. " * 25, encoding="utf-8")
    key, = versions.analyze_versions(PROJECT)["groups"]
    original = versions.set_current_version(PROJECT, key, "ПЗ.txt")["groups"][key]
    run()
    assert not list(up.iterdir())
    old, new, last = [(f"Таблица {i}. Исходные данные расчёта по объекту. " * 25).encode() for i in range(3)]
    one, = save_bytes(PROJECT, "Справка.txt", old, remark="31")
    run()
    assert verified_files(PROJECT, "31") == {one: sha(old)}
    two, = save_bytes(PROJECT, "Справка.txt", new, remark="31")
    run()
    assert verified_files(PROJECT, "31") == {two: sha(new)}
    assert collected[-1] == {"ПЗ_корр.txt", one}
    pairs = versions.analyze_versions(PROJECT, preview=True)["groups"]
    assert pairs[key] == original
    addition, = set(pairs) - {key}
    versions.set_current_version(PROJECT, addition, one)
    three, = save_bytes(PROJECT, "Справка.txt", last, remark="31")
    run()
    assert verified_files(PROJECT, "31") == {one: sha(old)}
    assert collected[-1] == {"ПЗ_корр.txt", two, three}
    assert versions.analyze_versions(PROJECT, preview=True)["groups"][key] == original
    before = paths["versions"].stat().st_mtime_ns
    run()
    assert paths["versions"].stat().st_mtime_ns == before


@pytest.mark.parametrize("old_registry", [False, True])
def test_restore_missing_old_upload_before_registering_new_revision(paths, old_registry):
    up = paths["uploads"]
    save_bytes(PROJECT, "Справка.pdf", b"old", remark="31")
    state(paths, {FIRST: indexed(b"old")})
    if old_registry:
        versions.analyze_versions(PROJECT)
        before = paths["versions"].read_bytes()
    (up / FIRST).unlink()
    assert save_bytes(PROJECT, "Справка.pdf", b"new", remark="31") == [SECOND]
    state(paths, {FIRST: indexed(b"old"), SECOND: indexed(b"new")})
    versions.register_supplements(PROJECT, indexer.read_state(PROJECT), list(up.iterdir()))
    if old_registry:
        assert paths["versions"].read_bytes() == before
    else:
        assert not paths["versions"].exists()
    with pytest.raises(ValueError, match="снова добавьте исходный файл «Справка.pdf»") as exc:
        verified_files(PROJECT, "31")
    assert FIRST in str(exc.value)
    assert save_bytes(PROJECT, "Справка.pdf", b"old", remark="31") == [FIRST]
    versions.register_supplements(PROJECT, indexer.read_state(PROJECT), list(up.iterdir()))
    assert verified_files(PROJECT, "31") == {SECOND: sha(b"new")}


def test_unindexed_or_failed_editions_do_not_replace_group_or_block_other_numbers(paths):
    up = paths["uploads"]
    (up / FIRST).write_bytes(b"old")
    key, = versions.analyze_versions(PROJECT)["groups"]
    (up / SECOND).write_bytes(b"new")
    other = "ЗАМ№32_Справка.pdf"
    (up / other).write_bytes(b"ok")
    state(paths, {FIRST: indexed(b"old"), SECOND: indexed(b"new", status="skipped"), other: indexed(b"ok")})
    versions.register_supplements(PROJECT, indexer.read_state(PROJECT), list(up.iterdir()))
    groups = json.loads(paths["versions"].read_text("utf-8"))["groups"]
    assert len(groups) == 2 and groups[key]["current_file"] == FIRST
    assert verified_files(PROJECT, "32") == {other: sha(b"ok")}
    with pytest.raises(ValueError, match="пропущена"):
        verified_files(PROJECT, "31")
