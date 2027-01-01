"""Проверка кэша без Hugging Face и моделей, на маленьких файлах в tmp_path."""

import json
from pathlib import Path
import stat

import pytest

from pmoos.core import model_cache as cache


EMB, RANK = cache.EMBEDDING, cache.RERANKER
ACTIVE = "a" * 40


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, int):
        with path.open("wb") as stream:
            stream.truncate(data)
    else:
        path.write_text(data if isinstance(data, str) else json.dumps(data), "utf8")
    return path


def snapshot(profile, model, revision=ACTIVE, *, select=True, hub=None, weight=None, token="tokenizer.json"):
    repo = (hub or profile / "models/hub") / ("models--" + model.replace("/", "--"))
    if select:
        write(repo / "refs/main", revision)
    snap = repo / "snapshots" / revision
    write(snap / "config.json", {"model_type": "xlm-roberta"})
    write(snap / "tokenizer_config.json", {"tokenizer_class": "XLMRobertaTokenizer"})
    write(snap / token, 2048)
    if model == EMB:
        write(
            snap / "modules.json",
            [
                {"type": "s.Transformer", "path": ""},
                {"type": "s.Pooling", "path": "1_Pooling"},
                {"type": "s.Normalize", "path": "2_Normalize"},
            ],
        )
        write(snap / "1_Pooling/config.json", {"word_embedding_dimension": 1024})
    if weight is None:
        weight = "pytorch_model.bin" if model == EMB else "model.safetensors"
    if weight:
        write(snap / weight, 1024 * 1024)
    return snap


def check(profile, model=EMB, **kwargs):
    return cache.model_status(model, profile=profile, environ={}, **kwargs)


def test_checks_are_read_only_and_do_not_create_profile(tmp_path):
    profile = tmp_path / "Новый профиль"
    result = cache.search_status(profile=profile, environ={})
    assert not result["cached"] and not profile.exists()
    assert result["embedding"]["state"] == result["reranker"]["state"] == "missing"


@pytest.mark.parametrize("model", [EMB, RANK])
@pytest.mark.parametrize("weights", ["pytorch_model.bin", "model.safetensors"])
@pytest.mark.parametrize("token", ["tokenizer.json", "sentencepiece.bpe.model"])
def test_versions_without_unnecessary_files(tmp_path, model, weights, token):
    snap = snapshot(tmp_path, model, weight=weights, token=token)
    result = check(tmp_path, model)
    assert result["path"] == str(snap.parent.parent)
    assert result["cached"] and not result["checked"] and result["state"] == "present"
    assert result["revision"] == ACTIVE and not result["missing"]
    assert cache.is_model_cached(model, profile=tmp_path, environ={})
    assert not cache.search_status(profile=tmp_path, environ={})["cached"]


@pytest.mark.parametrize(
    "bad_ref", [None, "", "a" * 39, "a" * 41, ACTIVE + "\n", "z" * 40, "../outside", "b" * 40]
)
def test_previously_full_snapshot_not_accepted_for_missing_or_broken_main(tmp_path, bad_ref):
    snap = snapshot(tmp_path, EMB, select=False)
    if bad_ref is not None:
        write(snap.parent.parent / "refs/main", bad_ref)
    result = check(tmp_path)
    assert not result["cached"] and result["state"] == "partial" and result["missing"]


def test_recheck_changes_without_restart_or_merging_versions(tmp_path):
    old = snapshot(tmp_path, EMB)
    current = snapshot(tmp_path, EMB, "b" * 40, weight="pytorch_model.bin.incomplete")
    assert not check(tmp_path)["cached"]
    write(current / "pytorch_model.bin", 1024 * 1024)
    assert check(tmp_path)["revision"] == current.name and check(tmp_path)["cached"]
    write(current / "tokenizer.json", 0)
    assert not check(tmp_path)["cached"]
    write(old.parent.parent / "refs/main", old.name)
    assert check(tmp_path)["cached"]


@pytest.mark.parametrize(
    "filename,content",
    [
        ("config.json", ""),
        ("config.json", "[:bad"),
        ("config.json", []),
        ("tokenizer_config.json", {}),
        ("modules.json", "not-json"),
        ("modules.json", [{"type": "s.Transformer"}]),
        ("modules.json", [{"type": "s.Transformer"}, {"type": "s.Pooling", "path": "../bad"}]),
        ("1_Pooling/config.json", 0),
        ("model.safetensors", 0),
        ("pytorch_model.bin", 0),
        ("pytorch_model.bin", 125),
        ("tokenizer.json", 0),
    ],
)
def test_partial_or_malformed_files_never_report_success(tmp_path, filename, content):
    snap = snapshot(tmp_path, EMB)
    write(snap / filename, content)
    result = check(tmp_path)
    assert result["state"] == "partial" and not result["cached"] and result["missing"]


@pytest.mark.parametrize(
    "revision,model",
    [
        ("5617a9f61b028005a4858fdac845db406aefb181", EMB),
        ("953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e", RANK),
    ],
)
def test_known_revisions_detect_truncated_large_files(tmp_path, revision, model):
    snapshot(tmp_path, model, revision)
    result = check(tmp_path, model)
    assert not result["cached"] and "tokenizer.json" in result["missing"]
    assert ("pytorch_model.bin" if model == EMB else "model.safetensors") in result["missing"]


def test_empty_repository_and_wrong_extension(tmp_path):
    repo = tmp_path / "models/hub/models--BAAI--bge-m3"
    repo.mkdir(parents=True)
    assert check(tmp_path)["missing"] == ["refs/main"]
    snapshot(tmp_path, EMB, weight="other.bin")
    assert not check(tmp_path)["cached"]


def test_both_roles_in_one_directory_with_no_reads_of_weights_or_tokens(tmp_path, monkeypatch):
    snapshot(tmp_path, EMB)
    snapshot(tmp_path, RANK)
    original = Path.open

    def protected(path, mode="r", *args, **kwargs):
        assert mode == "rb" and (path.name == "main" or path.suffix == ".json")
        assert path.name != "tokenizer.json"
        return original(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", protected)
    result = cache.search_status(profile=tmp_path, environ={})
    assert result["cached"] and all(not result[k]["checked"] for k in ("embedding", "reranker"))


def test_explicit_split_roots_and_isolated_profiles(tmp_path):
    a, b = tmp_path / "Работа", tmp_path / "Сверка"
    common = tmp_path / "Общий хаб"
    snapshot(a, EMB)
    snapshot(a, RANK, hub=common)
    settings = {"SENTENCE_TRANSFORMERS_HOME": str(a / "models/hub"), "HF_HUB_CACHE": str(common)}
    assert cache.search_status(profile=b, environ=settings)["cached"]
    assert not cache.search_status(profile=b, environ={})["cached"] and not b.exists()
    assert not cache.search_status(profile=a, environ={})["cached"]
    assert cache.cache_dir(RANK, environ=settings) == common
    assert cache.cache_dir(EMB, environ=settings) == a / "models/hub"


def test_explicit_custom_model_role_and_prefetch_root(tmp_path):
    custom = "example/alternative"
    st, tf = tmp_path / "st", tmp_path / "tf"
    settings = dict(SENTENCE_TRANSFORMERS_HOME=str(st), TRANSFORMERS_CACHE=str(tf))
    snapshot(tmp_path, custom, hub=tf, token="vocab.txt")
    assert cache.cache_dir(custom, role="reranker", environ=settings) == tf
    assert cache.cache_dir(custom, role="embedding", environ=settings) == st
    assert cache.is_model_cached(custom, role="reranker", environ=settings)
    assert not cache.is_model_cached(custom, role="embedding", environ=settings)
    assert not cache.search_status(embedding=custom, reranker=custom, environ=settings)["cached"]
    with pytest.raises(ValueError):
        cache.cache_dir(custom, role="bad", environ=settings)


def test_hub_precedence_and_no_double_hub(tmp_path):
    keys = (
        "TRANSFORMERS_CACHE",
        "PYTORCH_TRANSFORMERS_CACHE",
        "PYTORCH_PRETRAINED_BERT_CACHE",
        "HF_HUB_CACHE",
        "HUGGINGFACE_HUB_CACHE",
        "HF_HOME",
        "PMOOS_DATA_DIR",
    )
    env = {key: str(tmp_path / key) for key in keys}
    for key in keys:
        expected = Path(env[key])
        if key == "HF_HOME":
            expected = expected / "hub"
        elif key == "PMOOS_DATA_DIR":
            expected = expected / "models/hub"
        assert cache.cache_dir(RANK, environ=env) == expected
        del env[key]
    assert cache.cache_dir(EMB, environ={"USERPROFILE": str(tmp_path)}) == tmp_path / ".pmoos-rag/models/hub"


@pytest.mark.parametrize("invalid", ["../outside", r"a\b", "a/b/c", "bad:device", "/src", ""])
def test_untrusted_names_do_not_escape(tmp_path, invalid):
    assert check(tmp_path, invalid)["state"] == "unreadable"


def test_denied_and_remote_do_not_start_download(tmp_path, monkeypatch):
    def denied(path):
        raise PermissionError("locked")

    monkeypatch.setattr(cache, "_local", denied)
    assert check(tmp_path)["state"] == "unreadable"
    result = cache.model_status(EMB, environ={"SENTENCE_TRANSFORMERS_HOME": r"\\server\share"})
    assert result["state"] == "unreadable" and not result["cached"]


def test_hf_blob_link_and_rejected_external_target(tmp_path, monkeypatch):
    snap = snapshot(tmp_path, EMB, weight="")
    weight = snap / "pytorch_model.bin"
    blob = write(snap.parent.parent / "blobs/abc", 1024 * 1024)
    old = cache._local

    def link(path):
        if path == weight:
            return type("Metadata", (), {"st_mode": stat.S_IFLNK})()
        return old(path)

    monkeypatch.setattr(cache, "_local", link)
    monkeypatch.setattr(cache.os, "readlink", lambda _: "../../blobs/abc")
    assert check(tmp_path)["cached"]
    monkeypatch.setattr(cache.os, "readlink", lambda _: "../../blobs/missing")
    assert not check(tmp_path)["cached"]
    monkeypatch.setattr(cache.os, "readlink", lambda _: str(blob.parent.parent / "other.bin"))
    assert not check(tmp_path)["cached"]


def test_shards_must_all_be_local(tmp_path):
    snap = snapshot(tmp_path, RANK, weight="")
    index = snap / "model.safetensors.index.json"
    write(index, {"weight_map": {"a": "model-1.safetensors", "b": "model-2.safetensors"}})
    write(snap / "model-1.safetensors", 1024)
    assert not check(tmp_path, RANK)["cached"]
    write(snap / "model-2.safetensors", 1024)
    assert check(tmp_path, RANK)["cached"]
    write(index, {"weight_map": {"a": "../outside.safetensors"}})
    assert not check(tmp_path, RANK)["cached"]
