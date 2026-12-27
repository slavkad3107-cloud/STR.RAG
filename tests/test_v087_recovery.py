"""Назначение редакций на старом индексе без создания новых фрагментов."""
from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import pytest

from app.gui import server
from pmoos.ingest.chunking import build_chunks
from pmoos.output import issue_sources
from pmoos.paths import project_paths
from pmoos.projects import create_project
from pmoos.retrieval.hybrid import HybridRetriever, _Corpus
from pmoos.versioning import recovery, versions

FIRST = "Раздел ПД №5_ПОС1_том 5.1.1.1.pdf"
OTHER = "Том 5.1.1.1_А-ПОС1.pdf"
OOS = "ООС том 6.1.pdf"


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def snap(root):
    return {f.relative_to(root).as_posix(): sha(f.read_bytes()) for f in root.rglob("*") if f.is_file()}


def ask(c, **changes):
    return server.api_version_recovery({}, {**c.body, **changes})


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "home"))
    project = "Старый проект"
    create_project(project)
    paths = project_paths(project)
    root = paths["root"]
    files, signatures, raw, chunks = {}, {}, {}, []
    for i, name in enumerate((FIRST, OTHER, OOS)):
        section = "OOS" if name == OOS else "POS"
        text = f"Участок №{i+1}. Концентрации загрязняющих веществ ниже предельно допустимых."
        raw[name] = text.encode("utf-8")
        signatures[name] = dict(doc_sha=sha(raw[name]))
        part = build_chunks(project=project, file_rel=name, section_code=section,
                            doc_sha=sha(raw[name]), pages=[dict(loc="стр. 1", text=text)], min_chunk=1)
        files[name] = dict(status="done", chunks=len(part), section=section, raw_sha=sha(raw[name]))
        chunks.extend(part)
    corpus = _Corpus(ids=[c["id"] for c in chunks], texts=[c["text"] for c in chunks],
                     payloads=[dict(c["payload"], text=c["text"]) for c in chunks],
                     tokens=[c["text"].lower().split() for c in chunks])
    HybridRetriever._write_corpus(root/"bm25_corpus.pkl", corpus)
    write(root/"content_sigs.json", signatures)
    index = dict(files=files, status="done", total_chunks=len(chunks), object_type="линейный")
    write(paths["index_state"], index)
    write(paths["versions"], dict(groups={}, project=project))
    answers = [dict(number="7", sources=[dict(file=FIRST)], status="accepted"),
               dict(number="9", sources=[dict(file=OTHER)], status="edited")]
    write(paths["answers"], dict(answers=answers))
    c = SimpleNamespace(project=project, root=root, p=paths, index=index,
                        raw=raw, body=dict(project=project, action="inspect"))
    c.snap = snap(root)
    c.view = ask(c)
    assert c.view["available"] and c.view["verified"] == 3, c.view
    c.key = c.view["groups"][0]["key"]
    c.body.update(action="apply", stamp=c.view["stamp"], selections={c.key: OTHER},
                  note="Выбор по листу регистрации изменений.", confirm=True)
    return c


def test_recover_after_removal_of_uploads(case):
    c = case
    assert snap(c.root) == c.snap and c.view["originals"] == 0
    assert c.view["conflicts"] == 1
    conflict, single = c.view["groups"]
    assert conflict["multi"] and not single["multi"]
    assert {v["file"]: v["answers"] for v in conflict["versions"]} == {FIRST: ["7"], OTHER: ["9"]}
    assert not any(v.get("is_current") for v in conflict["versions"])
    result = ask(c)
    assert result["ok"] and result["inactive"] == [FIRST] and result["affected"] == ["7"]
    assert versions.inactive_files(c.project) == {FIRST}
    assert issue_sources._editions(c.root, {FIRST}, c.index["files"]) == {FIRST.casefold()}
    registry = json.loads(c.p["versions"].read_bytes())
    backup = c.root / result["backup"]
    assert sha((backup / "versions.before.json").read_bytes()) == c.snap["versions.json"]
    assert json.loads((backup/"versions.after.json").read_bytes()) == registry
    assert registry["recovery"]["note"] == c.body["note"]
    after = snap(c.root)
    assert [k for k in c.snap if c.snap[k] != after[k]] == ["versions.json"]
    view = ask(c, action="inspect")
    assert not view["available"] and view["registry"] == "filled"
    with pytest.raises(ValueError):
        ask(c)
    assert snap(c.root) == after
    assert server.api_versions({"project": c.project}, None)["inactive"] == [FIRST]
    revision = server.api_versions({"project": c.project}, None)["revision"]
    update = dict(project=c.project, group=c.key, file=FIRST, revision=revision)
    server.api_version_set({}, update)
    with pytest.raises(ValueError):
        server.api_version_set({}, dict(update, file=OTHER))
    assert versions.inactive_files(c.project) == {OTHER}
    assert json.loads((backup/"versions.after.json").read_bytes()) == registry


@pytest.mark.parametrize("changes", [dict(selections={}), dict(selections=[]), dict(selections=None),
                                   dict(confirm=False), dict(confirm="yes"), dict(note=" \t "),
                                   dict(note="x"*2001), dict(action="replace"), dict(stamp=""),
                                   dict(action=None), dict(stamp="other"), dict(confirm=1)])
def test_bad_request_keeps_registry(case, changes):
    with pytest.raises(ValueError):
        ask(case, **changes)
    assert snap(case.root) == case.snap


@pytest.mark.parametrize("selection", [OOS, "другой.pdf", True, None, [OTHER], 2])
def test_one_exact_selection_per_conflict(case, selection):
    with pytest.raises(ValueError):
        ask(case, selections={case.key: selection})
    assert snap(case.root) == case.snap


@pytest.mark.parametrize("item", ["versions", "answers", "index_state", "inventory", "content_sigs",
                                 "bm25_corpus", "uploaded", "orig", "changed_registry"])
def test_snapshot_must_still_match(case, item):
    c = case
    if item in ("uploaded", "orig"):
        p = c.root / ("tmp_uploads" if item == "uploaded" else "corr_sources/_orig")
        p.mkdir(parents=True, exist_ok=True)
        (p/OTHER).write_bytes(c.raw[OTHER])
    elif item == "bm25_corpus":
        (c.root/"bm25_corpus.pkl").write_bytes(b"bad")
    elif item == "changed_registry":
        write(c.p["versions"], {"groups":{"changed":dict(versions=[])}})
    else:
        f = c.root/(item+".json")
        f.write_bytes((f.read_bytes() if f.exists() else b"{}")+b" ")
    before = snap(c.root)
    with pytest.raises(ValueError):
        ask(c)
    assert snap(c.root) == before


def test_missing_registry_and_valid_originals(case):
    c = case
    c.p["versions"].unlink()
    c.p["uploads"].mkdir(exist_ok=True)
    for name in c.raw:
        (c.p["uploads"]/name).write_bytes(c.raw[name])
    view = ask(c, action="inspect")
    assert view["registry"] == "missing" and view["originals"] == 3
    result = ask(c, stamp=view["stamp"])
    assert not (c.root / result["backup"] / "versions.before.json").exists()
    assert versions.analyze_versions(c.project)["recovery"]["previous"] == "missing"
    assert versions.inactive_files(c.project) == {FIRST}


@pytest.mark.parametrize("failure", ["wrong_section", "wrong_hash", "bad_chunk_count", "signature",
                                    "orig", "uploaded", "partial", "extra", "missing_hash", "total"])
def test_corrupt_data_never_produces_a_partial_registry(case, failure):
    c = case
    files = c.index["files"]
    if failure == "wrong_section":
        files[OTHER]["section"] = "OOS"
    elif failure == "wrong_hash":
        files[OTHER]["raw_sha"] = "n/a"
    elif failure == "bad_chunk_count":
        files[OTHER]["chunks"] += 1
    elif failure == "signature":
        write(c.root/"content_sigs.json", {})
    elif failure in ("orig", "uploaded"):
        folder = c.root / ("tmp_uploads" if failure == "uploaded" else "corr_sources/_orig")
        folder.mkdir(parents=True, exist_ok=True)
        (folder/OTHER).write_bytes(c.raw[FIRST])
    elif failure == "partial":
        del files[OTHER]
    elif failure == "extra":
        files["Неизвестный.pdf"] = deepcopy(files[FIRST])
    elif failure == "missing_hash":
        del files[OOS]["raw_sha"]
    else:
        c.index["total_chunks"] += 1
    write(c.p["index_state"], c.index)
    before = snap(c.root)
    check = ask(c, action="inspect")
    assert check["errors"] and not check["available"]
    with pytest.raises(ValueError):
        ask(c, stamp=check["stamp"])
    assert snap(c.root) == before


def test_busy_job_cannot_race_recovery(case, monkeypatch):
    monkeypatch.setitem(server._JOBS, case.project, dict(running=True))
    with pytest.raises(ValueError, match="Дождитесь"):
        ask(case)
    assert snap(case.root) == case.snap


def test_previous_explicitly_disabled_single_file_excluded(case):
    write(case.p["versions"], dict(groups={"key": dict(versions=[dict(file=FIRST,is_current=False)])}))
    assert versions.inactive_files(case.project) == {FIRST}


def test_mixed_keys_and_section_numbers_are_not_linked():
    rows = [dict(file=f"{i}.pdf",sha=str(i),volume=v,section=s,base=f"имя {i}")
            for i,(s,v) in enumerate([("POS","6.1"),("OOS","6.1"),("OOS","6.2")])]
    assert all(not g["multi"] for g in recovery._groups(rows))


@pytest.mark.parametrize("names", [
    ("ООС том 6.1.pdf", "ЗАМ№1_ООС том 6.1.pdf", "ЗАМ№2_ООС том 6.1.pdf"),
    ("Том 6.2 Приложение А.pdf", "Том 6.2 Приложение Б.pdf", "Том 6.2 текст.pdf"),
    ("ООС_том 6.1_ПК1.pdf", "ООС_том 6.1_ПК2.pdf")])
def test_supplements_and_different_parts_remain_independent(names):
    groups = recovery._groups([dict(file=f, sha=str(i), volume=recovery._token(f),
                                    section="OOS", base=versions._base_name(f)) for i, f in enumerate(names)])
    assert len(groups) == len(names) == len({g["key"] for g in groups})
    assert all(not g["multi"] for g in groups)


def test_dots_in_dates_and_alternate_book_names():
    assert recovery._token("Том 6.2-01.02.2025.pdf") == "6.2"
    assert recovery._token("ООС_6.1_изм.pdf") == "6.1"
    assert not recovery._token("20.09.2025_договор.pdf")
    with pytest.raises(ValueError):
        recovery._token("Том 6.1 и 6.3.pdf")


def test_deliberately_separate_documents_preserve_both(case):
    out = ask(case, selections={case.key: {"separate": True}})
    assert out["groups"] == 3 and not out["inactive"] and not out["affected"]
    assert not versions.inactive_files(case.project)
    assert not ask(case, action="inspect")["errors"]


@pytest.mark.parametrize("field", ["raw_sha", "doc_sha", "is_current"])
def test_digest_or_selection_corruption_blocks_second_decision(case, field):
    ask(case)
    path = case.p["versions"]
    registry = json.loads(path.read_bytes())
    version = next(v for v in registry["groups"][case.key]["versions"] if not v["is_current"])
    version[field] = True if field == "is_current" else "0"*64
    write(path, registry)
    before = snap(case.root)
    assert ask(case, action="inspect")["errors"]
    with pytest.raises(ValueError):
        versions.set_current_version(case.project, case.key, FIRST)
    assert snap(case.root) == before


def test_recovered_hidden_aliases_do_not_seep_into_search_or_volume_catalogue(case, monkeypatch):
    from pmoos.pipeline import volumes
    c = case
    root = c.root
    old = "Архив/ООС том 6.1 изм2.pdf"
    current = "Основной/ООС том 6.1.pdf"
    data = {"recovery": {"at":"test"}, "groups":{"OOS::6.1":{
        "versions":[dict(file=old, is_current=False),dict(file=current,is_current=True)],
        "current_file":current}}}
    write(root/"versions.json", data)
    inactive = versions.inactive_files(c.project)
    assert {old,old.replace("/","\\"),"ООС том 6.1 изм2.pdf"} <= inactive
    assert versions.inactive_sources(dict(sources=[dict(file="ООС том 6.1 изм2.pdf")]),inactive)
    monkeypatch.setattr(volumes,"_state_files",lambda _: {current:{"section":"OOS"},old:{"section":"OOS"}})
    assert volumes.oos_volumes(c.project) == {"6.1":"ООС том 6.1.pdf"}


def test_backup_failure_preserves_working_file(case, monkeypatch):
    from pathlib import Path
    native = Path.write_bytes

    def fail(path, raw):
        if path.name == "versions.before.json":
            raise OSError("copy failed")
        return native(path, raw)
    monkeypatch.setattr(Path, "write_bytes", fail)
    with pytest.raises(OSError):
        ask(case)
    assert snap(case.root) == case.snap
