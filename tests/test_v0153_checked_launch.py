"""Регрессия после смешения выпусков и появления нескольких копий в OneDrive."""
import hashlib
import json
import zipfile

import pytest

from scripts import build_release as br, check_install as ci, start_checked as sc


def seed(root):
    root.mkdir(exist_ok=True)
    records = []
    for rel in sorted(ci._REQUIRED):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = b'__version__ = "0.153.0"\n' if rel == "pmoos/__init__.py" else b"ok"
        path.write_bytes(data)
        records.append(hashlib.sha256(data).hexdigest()+"  "+rel+"\n")
    raw = "".join(records).encode()
    (root / ci.MANIFEST).write_bytes(raw)
    (root / ci.STAMP).write_bytes(ci.receipt("0.153.0", raw))


@pytest.mark.parametrize("name", ["STR.RAG-v0.153.0", "Скачано", "Папка с пробелами"])
def test_complete_package_works_after_move(tmp_path, name):
    seed(tmp_path / name)
    assert not ci.release_errors(tmp_path / name)


@pytest.mark.parametrize("name", ["STR.RAG-v0.67.0", "STR.RAG-v0.153.01", "STR.RAG-v0.153.0 (2)"])
def test_wrong_release_label(tmp_path, name):
    seed(tmp_path / name)
    assert ci.release_errors(tmp_path / name)


@pytest.mark.parametrize("absent", [[ci.STAMP], [ci.MANIFEST], [ci.STAMP, ci.MANIFEST],
                                    ["scripts/check_install.py"], ["pmoos/output/source_outline.py"]])
def test_incomplete_release(tmp_path, absent):
    root = tmp_path / "STR.RAG-v0.153.0"
    seed(root)
    for name in absent:
        (root / name).unlink()
    assert ci.release_errors(root)


@pytest.mark.parametrize("extra", ["pmoos/__init__-DESKTOP-01.py", "MANIFEST-DESKTOP-H9AAHMT.sha256",
                                   "RELEASE-DESKTOP-H9AAHMT.json", "pmoos/untracked.py",
                                   "app/gui/index-Рабочий.html", "scripts/check_install (1).py"])
def test_extra_file(tmp_path, extra):
    seed(tmp_path)
    (tmp_path / extra).write_text("v0.67")
    assert ci.release_errors(tmp_path)


@pytest.mark.parametrize("tail", ["../lost", r"C:\temp", "APP/GUI/SERVER.py",
                                  "app//gui/server.py", "pmoos/__init__.py", "./file"])
def test_repeated_or_malformed_manifest(tmp_path, tail):
    seed(tmp_path)
    path = tmp_path / ci.MANIFEST
    raw = path.read_bytes() + ("0"*64+"  "+tail+"\n").encode()
    path.write_bytes(raw)
    (tmp_path / ci.STAMP).write_bytes(ci.receipt("0.153.0", raw))
    assert ci.release_errors(tmp_path)


def test_archive_reproducible_and_previous_stays_whole(tmp_path, monkeypatch):
    monkeypatch.setenv("STRRAG_RELEASES_DIR", str(tmp_path / "releases"))
    root = br.build()
    archive = root.with_name(root.name + ".zip")
    before = archive.read_bytes()
    assert br.build() == root
    previous, = root.parent.glob("_previous-*")
    assert (previous / archive.name).read_bytes() == before == archive.read_bytes()
    assert not ci.release_errors(previous / root.name)
    archive.write_bytes(b"other")
    with pytest.raises(SystemExit):
        br.build()
    assert archive.read_bytes() == b"other" and not ci.release_errors(root)


def test_zip_only_not_replaced(tmp_path, monkeypatch):
    dest = tmp_path / "releases"
    dest.mkdir()
    monkeypatch.setenv("STRRAG_RELEASES_DIR", str(dest))
    old = dest / f"STR.RAG-v{br.__version__}.zip"
    old.write_bytes(b"only backup")
    with pytest.raises(SystemExit):
        br.build()
    assert old.read_bytes() == b"only backup"


@pytest.mark.parametrize("name", ["x.txt", "../wheel.whl", "/a.whl", "A:wheel.whl", "a/b.whl", r"ab\c.whl"])
def test_wheel_archive_validated_before_extraction(tmp_path, name):
    pack = tmp_path / "a.zip"
    with zipfile.ZipFile(pack, "w") as z:
        z.writestr("first.whl", "test")
        z.writestr(name, "test")
    with pytest.raises(ValueError):
        sc.checked_unpack(pack, hashlib.sha256(pack.read_bytes()).hexdigest(), tmp_path / "open")
    assert not (tmp_path / "open").exists()


def test_bad_delivery_hash(tmp_path):
    pack = tmp_path / "a.zip"
    pack.write_bytes(b"miss")
    with pytest.raises(ValueError, match="описью"):
        sc.checked_unpack(pack, "0"*64, tmp_path / "open")
    assert not (tmp_path / "open").exists()


@pytest.mark.parametrize("issue", ["version", "absent", "empty", "wrong", "no_register"])
def test_profile_guard_never_builds_empty_base(tmp_path, issue):
    kit = tmp_path / "Запуск 0.153"
    kit.mkdir()
    top = "STR.RAG-v0.153.0"
    z = kit / (top + ".zip")
    with zipfile.ZipFile(z, "w") as arc:
        arc.writestr(top + "/RELEASE.json", json.dumps({"version": "0.153.0"}))
    meta = {"version": "0.153.0", "profile": "sample", "archive": hashlib.sha256(z.read_bytes()).hexdigest()}
    profile = tmp_path / "Данные СтройРАГ"
    if issue != "absent":
        profile.mkdir()
        if issue == "empty":
            meta["profile"] = ""
        if issue == "no_register":
            (profile / "projects" / "existing").mkdir(parents=True)
        (profile / "Профиль.txt").write_text("other" if issue == "wrong" else meta["profile"], "utf8")
    (kit / "Поставка.json").write_text(json.dumps(meta), "utf8")
    before = list(profile.rglob("*"))
    with pytest.raises(ValueError):
        sc.prepare(kit, tmp_path / "copy", "0.152.0" if issue=="version" else "0.153.0")
    assert list(profile.rglob("*")) == before
    if issue == "absent":
        assert not profile.exists()


@pytest.mark.parametrize("version,profile,ok", [
    ("same", "local", True), ("same", "old", False), ("same", None, False),
    ("STR.RAG v0.153.01", "local", False), ("STR.RAG v0.67.0", "local", False)])
def test_running_version_and_profile(monkeypatch, version, profile, ok):
    from app.gui import server
    from pmoos import VERSION
    import http.client

    class Conn:
        status = 200

        def request(self, method, path):
            assert (method, path) == ("GET", "/api/meta")

        def getresponse(self):
            return self

        def read(self, n):
            return json.dumps(dict(version=VERSION if version=="same" else version, profile_id=profile)).encode()

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPConnection", lambda *a, **k: Conn())
    monkeypatch.setattr(server, "_profile_id", lambda: "local")
    assert (not server._instance_problem(8875)) == ok
