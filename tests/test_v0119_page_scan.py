"""Быстрый «лист» у поля «Было», источников и результатов поиска."""
import base64
import hashlib
import json
import pickle

import pytest

from app.gui import server
from pmoos.data import registry
from pmoos.ingest.chunking import deterministic_id
from pmoos.output import source_page
from pmoos.paths import project_paths
from pmoos.pipeline import block1_answers
from pmoos.projects import register_project


PROJECT = "Проверка листа"
FILE = "Том%20первый.pdf"
LOC = "стр. 2"
STUB = b"%PDF-original"


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8-sig")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def request(name=FILE, loc=LOC):
    card = server.api_answers({"project": PROJECT}, {})["answers"][0]
    return dict(project=PROJECT, number="39", file=name, loc=loc, revision=card["revision"])


def setup(name=FILE, loc=LOC, *, changes=None, field="edit_was_src", raw=STUB):
    register_project(PROJECT)
    paths = project_paths(PROJECT)
    path = paths["uploads"] / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    source = dict(file=name, loc=loc, snippet="Пояснение к таблице", **(changes or {}))
    answer = dict(number="39", remark="Сверить количество", answer="Сверено.", status="proposed",
                  edit_was="Ранее", edit_shall="Теперь", sources=[], unsupported_entities_shall=[])
    answer[field] = source if field == "edit_was_src" else [source]
    block1_answers._save(PROJECT, {"project": PROJECT, "answers": [answer]})
    write(paths["index_state"], dict(status="done", files={name: dict(status="done", raw_sha=sha(raw))}))
    return paths


def editions(paths, name=FILE, *, active=True):
    other = "Следующая редакция.pdf"
    group = dict(current_file=name if active else other, versions=[
        dict(file=name, is_current=active), dict(file=other, is_current=not active)])
    write(paths["versions"], dict(groups={"том": group}))


def scan(q):
    return server.api_page_scan(q, None)


@pytest.mark.parametrize("field", ["edit_was_src", "sources", "retrieved_sources"])
def test_real_sheet_and_disabled_edition_after_reopening(field):
    fitz = pytest.importorskip("fitz")
    with fitz.open() as pdf:
        pdf.new_page(width=100, height=100)
        pdf.new_page(width=130, height=120).insert_text((20, 40), "second")
        raw = pdf.tobytes()
    paths = setup(field=field, raw=raw)
    original = source_page.read_page(PROJECT, FILE, sha(raw), 2)
    expected = base64.b64decode(original["image"].split(",", 1)[1], validate=True)
    q = request()
    assert scan(q) == ("image/png", expected)
    editions(paths)
    old = request()
    assert scan(old) == ("image/png", expected)
    editions(paths, active=False)
    with pytest.raises(ValueError, match="изменил"):
        scan(old)
    with pytest.raises(ValueError, match="отключена"):
        scan(request())
    with pytest.raises(ValueError, match="отключена"):
        scan(dict(project=PROJECT, file=FILE, loc=LOC))


def test_nested_legacy_image_and_another_file_with_same_basename():
    name = "Папка/Фото.png"
    paths = setup(name, "", raw=b"nested")
    (paths["uploads"] / "Фото.png").write_bytes(b"other")
    assert scan(request(name, "")) == ("image/png", b"nested")
    editions(paths, "Фото.png")
    assert scan(request(name, "")) == ("image/png", b"nested")
    editions(paths, "Чужая/Фото.png")
    with pytest.raises(ValueError, match="реестр"):
        scan(request(name, ""))
    editions(paths, name, active=False)
    with pytest.raises(ValueError, match="отключена"):
        scan(request(name, ""))


@pytest.mark.parametrize("change", [
    {"raw_sha": "1" * 64}, {"sha256": "2" * 64}, {"version": "ред. 2"},
    {"doc_sha": "3" * 64}, {"page_number": 3}, {"source_conflict": True}, {"status": "deleted"},
])
def test_saved_source_must_still_match(change, monkeypatch):
    setup(changes=change)
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: pytest.fail("чужой лист"))
    with pytest.raises(ValueError, match="карточки"):
        scan(request())


def test_strict_metadata_and_old_clients(monkeypatch):
    paths = setup(changes={"doc_sha": "3" * 64, "sha256": sha(STUB), "page_number": 2})
    stamps = paths["root"] / "content_sigs.json"
    write(stamps, {FILE: {"doc_sha": "3" * 64}})
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: (2, b"png"))
    q = request()
    assert scan(q) == ("image/png", b"png")
    assert scan({k: v for k, v in q.items() if k != "revision"}) == ("image/png", b"png")
    with pytest.raises(ValueError, match="лист"):
        scan(dict(q, loc="стр. 3"))
    write(stamps, {FILE: {"doc_sha": "0" * 64}})
    with pytest.raises(ValueError, match="карточки"):
        scan(request())


def test_legacy_signed_source_without_separate_signature(monkeypatch):
    text = "Пояснение к таблице"
    digest = sha(text.encode())
    paths = setup(changes={"doc_sha": digest.upper()})
    raw_sha = sha(STUB)
    write(paths["index_state"], dict(status="done", files={FILE: dict(status="done", raw_sha=raw_sha, chunks=1)}))
    payload = dict(file=FILE, project=PROJECT, raw_sha=raw_sha, doc_sha=digest, loc=LOC, chunk_index=0)
    sample = dict(count=1, texts=[text], ids=[deterministic_id(FILE, LOC, "0", text)], payloads=[payload])
    cache = paths["root"] / "bm25_corpus.pkl"
    cache.write_bytes(pickle.dumps(sample))
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: (2, b"png"))
    assert scan(request()) == ("image/png", b"png")
    payload["doc_sha"] = "0" * 64
    cache.write_bytes(pickle.dumps(sample))
    with pytest.raises(ValueError, match="карточки"):
        scan(request())


def test_no_ambiguous_signature_or_cross_section(monkeypatch):
    name = "Том/Фото.png"
    digest = sha(b"text")
    paths = setup(name, "", changes={"doc_sha": digest, "section": "OOS"}, raw=b"original")
    write(paths["root"] / "content_sigs.json", {"Фото.png": {"doc_sha": digest.upper()}})
    first = dict(status="done", raw_sha=sha(b"original"), section="OOS")
    index = dict(status="done", files={name: first, "ПОС/Фото.png": dict(status="done")})
    write(paths["index_state"], index)
    monkeypatch.setattr(registry, "render_source_page", lambda *a: b"png")
    with pytest.raises(ValueError, match="карточки"):
        scan(request(name, ""))
    first["doc_sha"] = digest
    write(paths["index_state"], index)
    assert scan(request(name, "")) == ("image/png", b"png")
    first["section"] = "POS"
    write(paths["index_state"], index)
    with pytest.raises(ValueError, match="карточки"):
        scan(request(name, ""))


@pytest.mark.parametrize("problem", ["disabled", "corrupt", "missing", "ambiguous", "error", "in_progress"])
def test_invalid_index_or_registry_does_not_render(problem, monkeypatch):
    paths = setup()
    monkeypatch.setattr(source_page, "_render", lambda *a, **k: pytest.fail("нельзя открывать"))
    if problem == "disabled":
        editions(paths, active=False)
    elif problem == "corrupt":
        paths["versions"].write_text("{", encoding="utf8")
    else:
        state = json.loads(paths["index_state"].read_text("utf-8-sig"))
        if problem == "missing":
            state["files"].clear()
        if problem == "ambiguous":
            state["files"][FILE.lower()] = state["files"][FILE]
        if problem == "error":
            state["files"][FILE]["status"] = "error"
        if problem == "in_progress":
            state["status"] = "running"
        write(paths["index_state"], state)
    with pytest.raises(ValueError):
        scan(dict(project=PROJECT, file=FILE, loc=LOC))


@pytest.mark.parametrize("changed", ["versions", "index", "file", "answer"])
def test_recheck_before_returning_image(changed, monkeypatch):
    paths = setup()
    q = request()

    def render(*_, **kwargs):
        if changed == "versions":
            editions(paths, active=False)
        elif changed == "index":
            write(paths["index_state"], {"files": {}})
        elif changed == "file":
            (paths["uploads"] / FILE).write_bytes(b"second edition")
        else:
            data = block1_answers.load_answers(PROJECT)
            data["answers"][0]["answer"] = "Другая запись."
            block1_answers._save(PROJECT, data)
        return 2, b"png"

    monkeypatch.setattr(source_page, "_render", render)
    with pytest.raises(ValueError, match="изменил"):
        scan(q)
