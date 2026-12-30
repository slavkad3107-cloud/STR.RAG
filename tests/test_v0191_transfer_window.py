"""Пользователь переносит всю базу, с отдельным согласием на выбранные папки."""

import http.client
import json
import os
from pathlib import Path
import threading
import time

import pytest

from app.gui import server
from pmoos.core import transfer as t
from pmoos.core import transfer_snapshot as snap
from pmoos.core.transfer_session import Busy, TransferSession

ANSWER = Path("projects/A/answers.json")


@pytest.fixture
def pair(tmp_path, monkeypatch):
    root, folder = tmp_path / "Профиль", tmp_path / "Копия & файл!"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(root))
    for k in ("OneDrive", "OneDriveConsumer", "STRRAG_REVIEW_PROJECT", "STRRAG_REVIEW_MANIFEST"):
        monkeypatch.delenv(k, raising=False)
    (root / ANSWER).parent.mkdir(parents=True)
    (root / ANSWER).write_text("first")
    (root / "projects.json").write_text('{"A":"A"}')
    (root / "Профиль.txt").write_text("local")
    monkeypatch.setattr(t, "_acquire_qdrant", lambda: (type("Lock", (), {"close": lambda _: None})(), ""))
    sess = TransferSession()
    monkeypatch.setattr(server, "_TRANSFER", sess)
    monkeypatch.setattr(server, "_JOBS", {})
    monkeypatch.setattr(server, "_SYNC_JOBS", {})
    monkeypatch.setattr(server, "_STARTUP", {})
    return root, folder, sess


def call(sess, action, **kw):
    return sess.handle(dict(action=action, **kw), server._transfer_background)


def start(sess, folder, direction="out"):
    shown = call(sess, "preview", direction=direction, folder=str(folder))
    return dict(direction=direction, folder=str(folder), ticket=shown["ticket"], confirm=True)


@pytest.fixture
def uploaded(pair):
    root, folder, sess = pair
    assert t.sync_out(str(folder))[0]
    (root / ANSWER).write_text("second")
    return root, folder, sess


@pytest.mark.parametrize("filename", snap.MACHINE_FILES)
def test_machine_files_are_not_replaced(pair, filename):
    root, folder, sess = pair
    (root / filename).write_text("local")
    nested = ANSWER.parent / filename
    (root / nested).write_text("inside")
    assert call(sess, "apply", **start(sess, folder))["ok"]
    assert not (folder / filename).exists() and (folder / nested).read_text() == "inside"
    assert t._read_json(folder / t.MANIFEST_NAME)["schema"] == 3
    (root / filename).write_text("second")
    (root / nested).write_text("previous")
    res = call(sess, "apply", **start(sess, folder, "in"))
    assert res["ok"] and res["restart"]
    assert (root / filename).read_text() == "second" and (root / nested).read_text() == "inside"
    assert not (t._backup_dir() / filename).exists()


@pytest.mark.parametrize("version", ["0.47.0", "0.189.0", "0.190.0"])
@pytest.mark.parametrize("broken", [False, True])
def test_original_manifest_includes_machine_files(uploaded, version, broken):
    root, folder, sess = uploaded
    for name in snap.MACHINE_FILES:
        (folder / name).write_text("old")
    original = snap.capture(folder, include_machine=True)
    man = t._read_json(folder / t.MANIFEST_NAME)
    man.update(version=version, files=len(original), bytes=sum(item[0] for item in original.values()))
    if version == "0.190.0":
        man.update(schema=2, content_sha256=snap.fingerprint(original))
    else:
        man.pop("schema")
        man.pop("content_sha256")
        if version == "0.47.0":
            man.pop("id")
    (folder / t.MANIFEST_NAME).write_text(json.dumps(man))
    if broken:
        (folder / "Профиль.txt").write_text("new" if version == "0.190.0" else "newer")
        with pytest.raises(ValueError):
            start(sess, folder, "in")
        assert (root / ANSWER).read_text() == "second"
    else:
        request = start(sess, folder, "in")
        assert call(sess, "apply", **request)["ok"]
        assert (root / ANSWER).read_text() == "first"
    assert (root / "Профиль.txt").read_text() == "local"
    assert not (root / "session.pid").exists()


@pytest.mark.parametrize("direction", ["out", "in"])
@pytest.mark.parametrize(
    "key,bad",
    [
        ("confirm", 1),
        ("confirm", False),
        ("confirm", "yes"),
        ("confirm", None),
        ("direction", "other"),
        ("direction", None),
        ("direction", "flip"),
        ("folder", "other"),
        ("ticket", "other"),
        ("ticket", None),
        ("folder", []),
        ("folder", ""),
    ],
)
def test_one_exact_confirmation(uploaded, direction, key, bad):
    root, folder, sess = uploaded
    request = start(sess, folder, direction)
    if bad == "flip":
        bad = "in" if direction == "out" else "out"
    if key == "folder" and bad == "other":
        bad = str(root.parent / "Other")
    with pytest.raises(ValueError):
        call(sess, "apply", **{**request, key: bad})
    assert (root / ANSWER).read_text() == "second" and (folder / ANSWER).read_text() == "first"
    assert not t._backup_dir().exists()
    assert not (root / "_transfer").exists()


@pytest.mark.parametrize(
    "what",
    ["profile", "marker", "draft", "generation", "local", "folder", "consent", "expire", "cancel", "other"],
)
def test_changed_since_preview(uploaded, monkeypatch, what):
    root, folder, sess = uploaded
    request = start(sess, folder, "in")
    if what == "profile":
        monkeypatch.setenv("PMOOS_DATA_DIR", str(root.parent / "another"))
    if what == "marker":
        (root / "Профиль.txt").write_text("other")
    if what == "draft":
        p = root / "_answer_input" / ("0" * 16 + "_1") / "1.json"
        p.parent.mkdir(parents=True)
        p.write_text("{}")
    if what == "generation":
        from pmoos.pipeline.input_recovery import new_generation

        new_generation(root)
    if what == "local":
        (root / ANSWER).write_text("third")
    if what == "folder":
        (folder / ANSWER).write_text("wrong")
    if what == "consent":
        request.pop("confirm")
    if what == "expire":
        from pmoos.core import transfer_session

        monkeypatch.setattr(
            transfer_session, "time", type("clock", (), {"monotonic": lambda: time.monotonic() + 901})
        )
    if what == "cancel":
        assert call(sess, "cancel", ticket=request["ticket"])["cancelled"]
    if what == "other":
        start(sess, folder, "in")
    try:
        assert not call(sess, "apply", **request)["ok"]
    except ValueError:
        pass
    assert not sess.sealed and not t._backup_dir().exists()
    assert (root / ANSWER).read_text() == ("third" if what == "local" else "second")


def test_out_on_empty_then_receive_from_different_profile(uploaded, monkeypatch):
    root, folder, sess = uploaded
    other = root.parent / "Пустой"
    other.mkdir()
    (other / "Профиль.txt").write_text("new")
    monkeypatch.setenv("PMOOS_DATA_DIR", str(other))
    with pytest.raises(ValueError):
        start(sess, folder, "out")
    request = start(sess, folder, "in")
    answer = call(sess, "apply", **request)
    assert answer["ok"] and answer["restart"]
    assert (other / ANSWER).read_text() == "first"
    assert (other / "Профиль.txt").read_text() == "new"
    assert call(sess, "status")["result"] == answer
    with pytest.raises(Busy):
        call(sess, "apply", **request)
    with pytest.raises(Busy), sess.request():
        pytest.fail()
    again = TransferSession()
    assert call(again, "setup")["folder"] == str(folder)
    old = t._backup_dir()
    (other / "gui_server.log").write_text("more")
    (other / "session.pid").write_text("7")
    repeat = call(again, "apply", **start(again, folder, "in"))
    assert repeat["ok"] and not repeat["restart"] and t._backup_dir() == old


@pytest.mark.parametrize("name", ["projects.json", "Профиль.txt", "session.pid"])
def test_unusable_source(uploaded, name):
    root, folder, sess = uploaded
    if name == "projects.json":
        (root / name).unlink()
    else:
        (root / name).unlink(missing_ok=True)
        (root / name).mkdir()
    with pytest.raises(ValueError):
        start(sess, folder)
    assert (folder / ANSWER).read_text() == "first"


@pytest.mark.parametrize("label", ["startup", "probe", "sync", "job", "index"])
def test_busy_background(pair, label, monkeypatch):
    root, folder, sess = pair
    if label == "startup":
        server._STARTUP["running"] = True
    if label == "probe":
        server._JOBS["__probe__"] = {"running": True}
    if label == "job":
        server._JOBS["Other"] = {"running": True}
    if label == "sync":
        server._SYNC_JOBS["B"] = {"running": True}
    if label == "index":
        monkeypatch.setattr(t, "_indexing_running", lambda: "идёт индексация")
    with pytest.raises(Busy):
        start(sess, folder)
    assert not folder.exists()


@pytest.mark.parametrize("action", ["setup", "preview", "apply", "status", "cancel", "finish"])
def test_not_in_review(pair, action, monkeypatch):
    root, folder, sess = pair
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT", "A")
    with pytest.raises(ValueError):
        call(sess, action, folder=str(folder), direction="out", confirm=True)
    with pytest.raises(ValueError):
        server._review_request("transfer", {})
    assert not t.sync_out(str(folder), force=True)[0] and not folder.exists()


def test_kinds_of_pending_input(uploaded):
    root, folder, sess = uploaded
    p = root / "_answer_input" / ("0" * 16 + "_1") / "entry.json"
    p.parent.mkdir(parents=True)
    p.write_text('{"text":"sample-note"}')
    with pytest.raises(Busy, match="незавершённый"):
        start(sess, folder, "in")
    view = call(sess, "preview", direction="out", folder=str(folder))
    assert "несохранённый" in view["note"] and "sample-note" not in str(view)
    p.write_text('{"text":"different"}')
    assert not call(sess, "apply", direction="out", folder=str(folder), ticket=view["ticket"], confirm=True)[
        "ok"
    ]


def test_preference_and_credentials(pair, monkeypatch):
    root, folder, sess = pair
    fake = root.parent / "Office"
    fake.mkdir()
    monkeypatch.setenv("OneDrive", str(fake))
    (root / ".env").write_text("sample=private")
    assert call(sess, "setup")["folder"] == str(fake / t.SUBDIR)
    info = call(sess, "preview", direction="out", folder='"' + str(folder) + '"')
    assert ".env" in info["note"] and "sample=private" not in str(info)
    assert call(sess, "setup")["folder"] == str(fake / t.SUBDIR)
    assert call(sess, "apply", direction="out", folder=str(folder), ticket=info["ticket"], confirm=True)["ok"]
    assert call(sess, "setup")["folder"] == str(folder)
    assert not (folder / "_transfer").exists()
    with pytest.raises(Busy):
        call(sess, "apply", direction="out", folder=str(folder), ticket=info["ticket"], confirm=True)


def test_loaded_file_does_not_redirect_profile(pair, monkeypatch):
    from pmoos import config

    root, folder, sess = pair
    (root / ".env").write_text("PMOOS_DATA_DIR=other\nSTRRAG_REVIEW_PROJECT=test\nSTRRAG_LOCAL_ONLY=0\n")
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1")
    monkeypatch.setattr(config, "APP_ROOT", root)
    monkeypatch.chdir(root)
    config._load_env()
    assert t.data_root() == root and "STRRAG_REVIEW_PROJECT" not in os.environ
    assert os.environ["STRRAG_LOCAL_ONLY"] == "1"


def test_exclusive_waits_for_current_activity(pair):
    root, folder, sess = pair
    event = threading.Event()
    started = threading.Event()

    def run():
        with sess.request():
            started.set()
            event.wait(5)

    th = threading.Thread(target=run)
    th.start()
    try:
        assert started.wait(3)
        with pytest.raises(Busy):
            start(sess, folder)
    finally:
        event.set()
        th.join()
    assert start(sess, folder)["ticket"]


def test_new_activity_blocked_while_moving(pair):
    root, folder, sess = pair
    with sess.exclusive(lambda: False):
        assert call(sess, "status")["busy"]
        with pytest.raises(Busy):
            call(sess, "setup")
        with pytest.raises(Busy):
            start(sess, folder)
        with pytest.raises(Busy), sess.request():
            pytest.fail()
    assert call(sess, "setup")["profile"] == str(root)


def test_failed_copy_and_rollback(uploaded, monkeypatch):
    root, folder, sess = uploaded
    req = start(sess, folder, "in")
    real = t._robocopy

    def fail(source, dst):
        if dst == root:
            return False, "error"
        return real(source, dst)

    monkeypatch.setattr(t, "_robocopy", fail)
    answer = call(sess, "apply", **req)
    assert not answer["ok"] and answer["restart"] and str(t._backup_dir()) in answer["message"]
    assert t._backup_dir().exists()
    assert call(sess, "status")["result"] == answer
    with pytest.raises(Busy), sess.request():
        pytest.fail()


@pytest.fixture
def endpoint(pair):
    root, folder, sess = pair
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, args=(0.03,))
    thread.start()

    def ask(action="setup", method="POST", url="/api/transfer", instance=True, origin=True, payload=None):
        headers = {}
        if origin:
            headers["Origin"] = f"http://127.0.0.1:{port}" if origin is True else "http://localhost:1"
        if instance:
            headers["X-STRRAG-Session"] = sess.instance if instance is True else "old"
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            # Как в окне программы, GET идёт без тела. Иначе на Windows непрочитанный
            # сервером JSON иногда обрывает передачу большой страницы при закрытии сокета.
            if payload is None and method == "POST":
                payload = json.dumps({"action": action})
            conn.request(method, url, payload, headers)
            response = conn.getresponse()
            body = response.read()
            return response.status, json.loads(body) if url != "/" else body.decode("utf8")
        finally:
            conn.close()

    try:
        yield ask
    finally:
        httpd.shutdown()
        thread.join()
        httpd.server_close()


@pytest.mark.parametrize(
    "instance,origin,expected",
    [
        (False, False, 403),
        ("old", True, 403),
        (True, False, 403),
        (True, "different", 403),
        (False, True, 403),
        (True, True, 200),
    ],
)
def test_http_form_only(endpoint, instance, origin, expected):
    code, body = endpoint(instance=instance, origin=origin)
    assert code == expected
    if code != 200:
        assert "profile" not in body


@pytest.mark.parametrize(
    "url",
    [
        "/api/meta",
        "/api/index_state?project=A",
        "/api/upload?project=A",
        "/api/project_new",
        "/api/answer_input",
        "/api/project_delete",
    ],
)
@pytest.mark.parametrize("instance", [False, "old"])
def test_stale_browser_does_not_write(endpoint, pair, url, instance):
    root, folder, sess = pair
    code, body = endpoint(instance=instance, url=url)
    assert code == 409 and "предыдущего запуска" in body["error"]
    assert not folder.exists() and (root / ANSWER).read_text() == "first"


@pytest.mark.parametrize("payload", ["[]", "{}", "no", "[] " * 6000, "", '{"action":"force"}'])
def test_malformed_requests(endpoint, payload):
    assert endpoint(payload=payload)[0] == 400


def test_current_window_after_receive(pair, endpoint):
    root, folder, sess = pair
    assert endpoint(method="GET")[0] == 405
    assert endpoint(action="finish")[0] == 409
    code, page = endpoint(method="GET", url="/", instance=False, origin=False)
    assert code == 200 and sess.instance in page and "__STRRAG_SESSION__" not in page
    assert endpoint(payload=json.dumps(dict(action="preview", folder=str(folder), direction="out")))[0] == 200
    assert not folder.exists()
    assert t.sync_out(str(folder))[0]
    (root / ANSWER).write_text("change")
    ready = dict(folder=str(folder), direction="in")
    code, pv = endpoint(payload=json.dumps(dict(action="preview", **ready)))
    assert code == 200
    code, decision = endpoint(
        payload=json.dumps(dict(action="apply", ticket=pv["ticket"], confirm=True, **ready))
    )
    assert code == 200 and decision["ok"] and decision["restart"]
    assert endpoint(url="/api/project_new")[0] == 409
    assert endpoint(method="GET", url="/api/meta")[0] == 409
    assert endpoint(action="status")[1]["result"] == decision
    assert endpoint(action="finish")[0] == 200


@pytest.mark.parametrize(
    "old,new,cloud,paid",
    [
        (0, 1, True, False),
        (1, 2, False, True),
        (0, 2, True, True),
        (2, 0, False, False),
        (2, 2, False, False),
    ],
)
@pytest.mark.parametrize("lock", [False, True])
def test_explicit_permission_for_mode_changes(pair, monkeypatch, old, new, cloud, paid, lock):
    root, folder, sess = pair
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1" if lock else "0")

    def write(n):
        (root / "config.yaml").write_text(json.dumps({"ai": {"local_only": n == 0, "allow_paid": n == 2}}))

    write(new)
    assert t.sync_out(str(folder))[0]
    write(old)
    view = call(sess, "preview", direction="in", folder=str(folder))
    assert view["policy"]["cloud"] == cloud and view["policy"]["paid"] == paid
    if cloud or paid:
        with pytest.raises(Busy):
            call(sess, "apply", **start(sess, folder, "in"))
        if cloud and paid:
            with pytest.raises(Busy):
                call(sess, "apply", **start(sess, folder, "in"), confirm_cloud=True)
        assert not t._backup_dir().exists()
    assert call(sess, "apply", **start(sess, folder, "in"), confirm_cloud=cloud, confirm_paid=paid)["ok"]


@pytest.mark.parametrize("change", ["added", "changed", "deleted"])
def test_modified_folder_not_overwritten(uploaded, change, monkeypatch):
    root, folder, sess = uploaded
    if change == "added":
        (folder / "personal.txt").write_text("mine")
    if change == "changed":
        (folder / ANSWER).write_text("other")
    if change == "deleted":
        (folder / ANSWER).unlink()
    before = snap.capture(folder)
    with pytest.raises(ValueError, match="пустую папку"):
        start(sess, folder)
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("До подтверждения"))
    assert t.main(["out", str(folder)]) == 1 and snap.capture(folder) == before


@pytest.mark.parametrize("name", ["A", "a"])
def test_registry_rejected_before_upload(pair, name):
    root, folder, sess = pair
    (root / "projects.json").write_text(json.dumps({"A": "A", "a": "a" if name == "A" else " "}))
    with pytest.raises(ValueError, match="projects.json"):
        start(sess, folder)
    assert not folder.exists()


def test_detached_inputs_are_preserved(uploaded):
    root, folder, sess = uploaded
    p = root / "_answer_input" / ("0" * 16 + "f" * 48) / "a.json"
    p.parent.mkdir(parents=True)
    p.write_text("{}")
    view = call(sess, "preview", direction="in", folder=str(folder))
    assert view["detached"] == 1
    with pytest.raises(Busy):
        call(sess, "apply", **start(sess, folder, "in"))
    assert call(sess, "apply", **start(sess, folder, "in"), confirm_detached=True)["ok"]
    assert p.read_text() == "{}"


def test_external_transfer_does_not_fetch_unrelated_settings(uploaded, monkeypatch):
    from pmoos.core.transfer_session import use_default_key_source, remember

    root, folder, sess = uploaded
    cloud = folder.parent / "Other"
    cloud.mkdir()
    monkeypatch.setenv("OneDrive", str(cloud))
    assert use_default_key_source()
    assert call(sess, "apply", **start(sess, folder, "in"))["ok"]
    assert not use_default_key_source()
    remember(root, Path(t.default_dest()), False)
    assert not use_default_key_source()
    remember(root, Path(t.default_dest()), True)
    assert use_default_key_source()


def test_preserve_local_settings_during_record_failure(uploaded, monkeypatch):
    from pmoos.core.transfer_session import use_default_key_source

    root, folder, sess = uploaded
    req = start(sess, folder, "in")
    original = snap.atomic_text

    def fail(path, data):
        if path.name == "folder.json" and "received" in data:
            raise OSError()
        original(path, data)

    monkeypatch.setattr(snap, "atomic_text", fail)
    out = call(sess, "apply", **req)
    assert out["ok"] and "запомнить" in out["message"] and not use_default_key_source()


def test_failure_before_replacement(uploaded, monkeypatch):
    root, folder, sess = uploaded
    req = start(sess, folder, "in")
    original = snap.atomic_text

    def fail(path, data):
        if path.name == "folder.json":
            raise OSError()
        original(path, data)

    monkeypatch.setattr(snap, "atomic_text", fail)
    out = call(sess, "apply", **req)
    assert not out["ok"] and not sess.sealed and (root / ANSWER).read_text() == "second"


def test_missing_registered_folder(pair):
    root, folder, sess = pair
    (root / "projects.json").write_text('{"A":"A","B":"B"}')
    with pytest.raises(Busy, match="папка объекта"):
        start(sess, folder)
    assert not (root / "projects/B").exists()
