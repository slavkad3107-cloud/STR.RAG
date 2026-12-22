"""Сохранность самостоятельных объектов при совпадении имён и повторном импорте на Windows."""

import io
import json
import os
import subprocess
import sys
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from app.gui import server
from pmoos import projects
from pmoos.paths import data_root, project_dir, project_paths, projects_registry, slugify


def _new(name):
    return server.api_project_new({}, {"name": name})


def _archive(name, answer="из архива", extra=()):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("_project.json", json.dumps({"project": name}))
        archive.writestr("answers.json", json.dumps({"answer": answer}))
        for path, content in extra:
            archive.writestr(path, content)
    return buf.getvalue()


def _load(blob):
    return server.api_project_import({"name": "Объект.zip"}, blob)["project"]


@pytest.mark.parametrize(("old", "new"), [
    ("Площадка 1/2", "Площадка 1:2"),
    ("Опочка", "ОПОЧКА"),
    ("Первый корпус", "Первый_корпус"),
    ("Л" * 120 + " 1", "Л" * 120 + " 2"),
])
def test_creation_never_reuses_another_objects_files(old, new):
    assert _new(old)["ok"]
    path = project_paths(old)["answers"]
    path.write_bytes(b"old")
    assert _new(old)["ok"]  # повтор точного имени по-прежнему открывает тот же объект
    before = projects_registry().read_bytes()
    for action in (_new, projects.register_project, projects.forget_project, projects.delete_project, project_dir):
        with pytest.raises(ValueError, match="ту же папку"):
            action(new)
        assert projects_registry().read_bytes() == before and path.read_bytes() == b"old"
    assert projects.list_projects() == [old]
    copy = _load(_archive(new))
    assert copy.endswith(" (импорт)") and project_dir(copy) != path.parent
    assert path.read_bytes() == b"old"


@pytest.mark.parametrize("bad", [".", "..", "Том.", "Д" * 119 + ".1", "con.txt", "LPT1", "NUL", "a\x00b"])
def test_windows_names_checked_by_every_entry_point(bad):
    for action in (_new, projects.register_project, project_dir, lambda n: _load(_archive(n))):
        with pytest.raises(ValueError):
            action(bad)
    assert not projects_registry().exists()
    assert not list(data_root().glob("_import-*"))


def test_orphan_folder_inventory_and_registry_without_folder():
    existing = "Том 1/7"
    path = project_paths(existing)
    path["inventory"].write_text(json.dumps({"project": existing}), encoding="utf-8")
    path["answers"].write_bytes(b"new")
    with pytest.raises(ValueError, match="ту же папку"):
        _new("Том 1:7")
    with pytest.raises(ValueError, match="ту же папку"):
        project_dir("Том 1:7")
    assert _load(_archive("Том 1:7")) == "Том 1:7 (импорт)"
    assert path["answers"].read_bytes() == b"new"
    assert existing in projects.list_projects()
    projects.register_project("Зарезервировано")
    assert not projects._dir_nocreate("Зарезервировано").exists()
    assert _load(_archive("зарезервировано")) == "зарезервировано (импорт)"
    assert "Зарезервировано" in projects.list_projects()


def test_case_variant_never_takes_over_an_unregistered_base():
    existing = data_root() / "qdrant" / "collection" / "pmoos_ТОМ"
    existing.mkdir(parents=True)
    with pytest.raises(ValueError, match="ту же папку"):
        _new("Том")
    assert _load(_archive("Том")) == "Том (импорт)"
    assert existing.exists()


@pytest.mark.parametrize("name", ["Порт", "Порт №2"])
def test_ghost_folder_cannot_open_an_old_collection(name, monkeypatch):
    from pmoos.index.vectorstore import VectorStore
    def busy(*args, **kwargs):
        raise RuntimeError("база занята")
    monkeypatch.setattr(VectorStore, "__init__", busy)
    monkeypatch.setattr(projects, "collection_listed", lambda n: n == name)
    (project_dir(name) / "versions.json").write_text("{}", encoding="utf-8")
    assert "занята" in projects.create_project(name)
    assert projects.leftover_state(name) == "active"
    assert projects.leftover_note(name)


def test_unknown_collection_marker_failure_blocks_registration(monkeypatch):
    monkeypatch.setattr(projects, "collection_listed", lambda n: True)
    monkeypatch.setattr(projects, "_set_leftover_flag", lambda *a: None)
    with pytest.raises(RuntimeError, match="прежней базе"):
        projects.create_project("Порт")
    assert not projects_registry().exists()


def test_registry_failure_on_delete_keeps_original_folder(monkeypatch):
    _new("Старый")
    answers = project_paths("Старый")["answers"]
    answers.write_bytes(b"old")

    def failed(*args):
        raise OSError("нет места")
    monkeypatch.setattr(projects, "_write", failed)
    with pytest.raises(OSError, match="нет места"):
        projects.delete_project("Старый")
    assert answers.read_bytes() == b"old"
    assert projects.list_projects() == ["Старый"]


def test_long_project_keeps_identity_and_all_copies():
    name = "А" * 120
    _new(name)
    path = project_paths(name)
    path["inventory"].write_text(json.dumps({"project": name, "organization": "Завод"}), encoding="utf-8")
    path["answers"].write_bytes(b"old")
    archive = projects.export_project(name)
    path["answers"].write_bytes(b"new")
    assert projects.export_project(name) != archive
    copy = _load(archive.read_bytes())
    second = projects.import_project(archive)
    assert copy.endswith(" (импорт)") and second.endswith(" (импорт 2)")
    assert len({slugify(n) for n in (name, copy, second)}) == 3
    assert path["answers"].read_bytes() == b"new"
    for n in (copy, second):
        pp = project_paths(n)
        assert pp["answers"].read_bytes() == b"old"
        assert json.loads(pp["inventory"].read_text(encoding="utf-8")) == {"project": n, "organization": "Завод"}


@pytest.mark.parametrize("extra", [
    [("inventory.json", "{")],
    [("ANSWERS.json", "{}")],
    [("../other.txt", "x")],
    [("a/CON.txt", "x")],
    [("d:other.txt", "x")],
    [("A./file.txt", "x")],
])
def test_bad_archive_is_not_partially_published(extra):
    with pytest.raises(ValueError):
        _load(_archive("Ошибка", extra=extra))
    assert not projects_registry().exists()
    assert not projects._dir_nocreate("Ошибка").exists()
    assert not list(data_root().glob("_import-*"))


def test_import_rolls_back_if_registry_write_fails(monkeypatch):
    _new("Готовый")
    path = project_paths("Готовый")["answers"]
    path.write_bytes(b"new")
    before = projects_registry().read_bytes()

    def failed(*args):
        raise OSError("нет места")
    monkeypatch.setattr(projects, "_write", failed)
    with pytest.raises(OSError, match="нет места"):
        _load(_archive("Готовый"))
    assert path.read_bytes() == b"new"
    assert projects_registry().read_bytes() == before
    assert projects.list_projects() == ["Готовый"]
    assert not projects._dir_nocreate("Готовый (импорт)").exists()
    assert not list(data_root().glob("_import-*"))


def test_import_and_creation_serialized():
    start = threading.Barrier(6)

    def work(i):
        start.wait(timeout=10)
        if i < 4:
            return _load(_archive("Том 6/1", str(i)))
        return projects.register_project(f"Объект {i}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(work, range(6)))
    assert len(set(results)) == 6
    assert sorted(results) == projects.list_projects()
    for i, name in enumerate(results[:4]):
        assert json.loads(project_paths(name)["answers"].read_text(encoding="utf-8"))["answer"] == str(i)


def test_two_processes_do_not_lose_project_records():
    env = dict(os.environ, PMOOS_DATA_DIR=str(data_root()), PYTHONDONTWRITEBYTECODE="1")
    cmd = "from pmoos.projects import register_project; import sys; " \
          "[register_project(sys.argv[1] + str(i)) for i in range(10)]"
    programs = [subprocess.Popen([sys.executable, "-B", "-c", cmd, prefix], env=env,
                                 cwd=Path(__file__).resolve().parents[1]) for prefix in ("A", "B")]
    assert [p.wait(timeout=30) for p in programs] == [0, 0]
    assert set(projects.list_projects()) == {prefix + str(i) for prefix in ("A", "B") for i in range(10)}
