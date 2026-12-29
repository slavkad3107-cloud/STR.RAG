"""Проверочная копия и обычный профиль должны оставаться независимыми."""
import hashlib
import json
from pathlib import Path
import zipfile

import pytest

from scripts import start_checked as sc
from pmoos.core.review_profile import read_object, review_check


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), "utf8")


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def profile(tmp_path):
    p = tmp_path / "Сверка СтройРАГ"
    folder = p / "projects" / "Тест"
    folder.mkdir(parents=True)
    (p / "Профиль.txt").write_text("copy", "utf8")
    write(p / "projects.json", {"Тест": "Тест"})
    for n in ("inventory", "versions", "registry"):
        write(folder / (n+".json"), {"project": "Тест"})
    write(folder / "answers.json", {"review_copy_id":"a"*32, "project": "Тест", "answers": [{"number": "1", "remark":"А"}, {"number": 2, "remark":"Б"}]})
    doc = folder / "tmp_uploads" / "Том 6.2.pdf"
    doc.parent.mkdir()
    doc.write_bytes(b"test")
    corpus = folder / "bm25_corpus.pkl"
    corpus.write_bytes(b"corpus")
    write(folder / "index_state.json", {"files": {doc.name: {"raw_sha": sha(doc)}}})
    manifest = p / "Сверка.json"
    write(manifest, {"review_copy_id":"a"*32, "project": "Тест", "numbers": ["1","2"],
                     "remarks": {str(n):hashlib.sha256(t.encode()).hexdigest() for n,t in enumerate("АБ",1)},
                     "files": {"versions.json":sha(folder/"versions.json"), "tmp_uploads/"+doc.name: sha(doc), corpus.name: sha(corpus)}})
    return p, folder, {"project": "Тест", "profile": "copy", "manifest": sha(manifest)}


def test_manually_edited_answer_can_reopen(tmp_path):
    p, folder, spec = profile(tmp_path)
    assert review_check(p, spec) == "Тест"
    answers = folder / "answers.json"
    write(answers, {"review_copy_id":"a"*32, "project": "Тест", "answers": [{"number": 2, "remark":"Б"}, {"number": 1, "remark":"А", "answer": "Сохранено"}]})
    before = {f: sha(f) for f in p.rglob("*") if f.is_file()}
    assert review_check(p, spec) == "Тест"
    assert before == {f: sha(f) for f in p.rglob("*") if f.is_file()}


@pytest.mark.parametrize("name", ["projects.json", "Сверка.json", "inventory.json", "registry.json", "versions.json",
                                  "answers.json", "index_state.json", "tmp_uploads/Том 6.2.pdf", "bm25_corpus.pkl"])
def test_missing_or_changed_file(tmp_path, name):
    p, folder, spec = profile(tmp_path)
    f = (p if name in ("projects.json","Сверка.json") else folder) / name
    f.write_bytes(b"{}")
    with pytest.raises(ValueError):
        review_check(p, spec)
    assert f.read_bytes() == b"{}"


@pytest.mark.parametrize("bad", [
    {"project": "Иной", "answers": [{"number": "1"}, {"number": 2}]},
    {"project": "Тест", "answers": [{}]},
    {"project": "Тест", "answers": [{"number": "2 "}, {"number": 2}]},
    {"project": "Тест", "answers": [{"number": "3"}, {"number": 2}]},
    {"project": "Тест", "answers": [{"number": "1"}, {"number": "2"}], "partial": True},
    {"project": "Тест", "answers": [1,2]},
])
def test_bad_identity_or_missing_cards(tmp_path, bad):
    p, folder, spec = profile(tmp_path)
    write(folder / "answers.json", dict(bad, review_copy_id="a"*32))
    with pytest.raises(ValueError):
        review_check(p, spec)


@pytest.mark.parametrize("other", ["..", "A/B", r"Тест\другой", "C:", ".", "", "А" * 121])
def test_project_not_a_safe_component(tmp_path, other):
    p, _, spec = profile(tmp_path)
    with pytest.raises(ValueError):
        review_check(p, dict(spec, project=other))


def test_unlisted_project_and_duplicate_keys(tmp_path):
    p, _, spec = profile(tmp_path)
    (p / "projects" / "Чужой").mkdir()
    with pytest.raises(ValueError):
        review_check(p, spec)
    with pytest.raises(ValueError):
        read_object(b'{"x":1,"x":1}', "registry")


@pytest.mark.parametrize("review", [True, False])
def test_dedicated_profile_and_runtime(tmp_path, monkeypatch, review):
    p, _, spec = profile(tmp_path)
    other = tmp_path / "Данные СтройРАГ"
    other.mkdir()
    (other / "Профиль.txt").write_text("normal", "utf8")
    kit = tmp_path / "Запуск"
    kit.mkdir()
    top = "STR.RAG-v0.154.0"
    archive = kit / (top + ".zip")
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(top + "/RELEASE.json", '{"version": "0.154.0"}')
    meta = dict(version="0.154.0", profile="normal", wheels="test", review=spec, archive=sha(archive))
    write(kit / "Поставка.json", meta)
    monkeypatch.setattr(sc, "runtime", lambda *args: Path("python.exe"))
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT", "чужой")
    monkeypatch.delenv("STRRAG_LOCAL_ONLY", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sc.sys, "path", sc.sys.path[:])
    _, _, env = sc.prepare(kit, tmp_path / "out", "0.154.0", review=review)
    assert env["PMOOS_DATA_DIR"] == str(p if review else other)
    assert env.get("STRRAG_REVIEW_PROJECT") == ("Тест" if review else None)
    assert env.get("STRRAG_LOCAL_ONLY") == ("1" if review else None)


@pytest.mark.parametrize("route", ["project_delete","project_import","project_new","project_export",
                                   "fetch_url","corr_delete","corr_upload","upload","index",
                                   "answers_ctl","version_set","ai_select","remarks_upload"])
def test_forbidden_only_in_review(monkeypatch, route):
    from app.gui import server
    monkeypatch.delenv("STRRAG_REVIEW_PROJECT", raising=False)
    server._review_request(route, {})
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT", "Тест")
    with pytest.raises(ValueError):
        server._review_request(route, {"project": "Тест"})


def test_review_does_not_mix_projects(monkeypatch):
    from app.gui import server
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT","Тест")
    for route in ("answers", "answer_edit", "decide", "source_page", "corr_preview", "export"):
        server._review_request(route, {"project":"Тест","numbers":[1]})
        with pytest.raises(ValueError):
            server._review_request(route, {"project":"Иной"})
    with pytest.raises(ValueError):
        server._review_request("decide", {"project":"Тест","numbers":[1,2]})

def test_live_read_and_write_stop_on_substitution(tmp_path, monkeypatch):
    from app.gui import server
    from pmoos.pipeline import block1_answers as b
    from pmoos.paths import existing_project_only

    p, root, spec = profile(tmp_path)
    monkeypatch.setenv("PMOOS_DATA_DIR", str(p))
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT", "Тест")
    monkeypatch.setenv("STRRAG_REVIEW_MANIFEST", spec["manifest"])
    path = root / "answers.json"
    server._review_folder()
    with existing_project_only():
        data = b.load_answers("Тест")
        assert data["project"] == "Тест"
        for bad in (dict(data, project="Иной"), dict(data, review_copy_id="b"*32),
                    {k:v for k,v in data.items() if k != "review_copy_id"},
                    dict(data, answers=[dict(data["answers"][0], remark="подмена"), data["answers"][1]])):
            write(path, bad)
            before = path.read_bytes()
            with pytest.raises(ValueError):
                b.load_answers("Тест")
            with pytest.raises(ValueError):
                b._save_locked("Тест", data)
            assert path.read_bytes() == before
    root.rename(p / "временно")
    with pytest.raises(ValueError):
        server._review_folder()
    assert not root.exists()


def test_extra_file_blocks_review(tmp_path):
    p, folder, spec = profile(tmp_path)
    (folder / "tmp_uploads" / "Том 6.2-ПК.pdf").write_bytes(b"other")
    with pytest.raises(ValueError, match="описью"):
        review_check(p, spec)

def test_recovery_requires_this_copy(tmp_path, monkeypatch):
    from pmoos.pipeline import block1_answers as b
    p, root, spec = profile(tmp_path)
    monkeypatch.setenv("PMOOS_DATA_DIR", str(p))
    monkeypatch.setenv("STRRAG_REVIEW_PROJECT", "Тест")
    monkeypatch.setenv("STRRAG_REVIEW_MANIFEST", spec["manifest"])
    path = root/"answers.json"
    backup = root/"answers.json.bak"
    original = json.loads(path.read_bytes())
    path.write_bytes(b"{")
    for foreign in (dict(original, project="Иной"), dict(original, review_copy_id="f"*32)):
        write(backup, foreign)
        assert not b.answers_backup_info("Тест")["restorable"]
        with pytest.raises(ValueError):
            b.restore_answers_backup("Тест")
        assert path.read_bytes() == b"{"
    write(backup, original)
    assert b.answers_backup_info("Тест")["restorable"]
    b.restore_answers_backup("Тест")
    assert b.load_answers("Тест") == original
