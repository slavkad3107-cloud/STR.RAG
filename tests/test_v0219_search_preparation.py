"""Поиск, сканы и выбор модели для ответа должны оставаться независимыми."""

from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

import setup_models
from app.gui import server
from pmoos.config import Config
from pmoos.core import model_cache as cache
from pmoos.index import embeddings, indexer
from pmoos.retrieval import reranker


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    cfg = Config({"ai": {"default_provider": "ollama", "auto_pick": True}})
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    for key in (*cache._TRANSFORMERS, "HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "SENTENCE_TRANSFORMERS_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HF_HOME", str(tmp_path / "models"))
    monkeypatch.setattr(server, "_cfg", lambda: cfg)
    monkeypatch.setattr(server, "_STARTUP", {})
    monkeypatch.setattr(indexer, "load_config", lambda: cfg)
    monkeypatch.setattr(indexer, "read_state", lambda name: {})
    monkeypatch.setattr(indexer, "write_state", lambda *args: None)
    monkeypatch.setattr(setup_models, "_models_from_config", lambda: [cache.EMBEDDING, cache.RERANKER])
    monkeypatch.setitem(
        sys.modules,
        "huggingface_hub",
        SimpleNamespace(snapshot_download=lambda *a, **k: pytest.fail("Запрос в сеть")),
    )
    return cfg


@pytest.mark.parametrize("env", ["HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE"])
@pytest.mark.parametrize("value", ["True", "1", " YES ", "on"])
def test_failed_preparation_is_not_success(isolated, monkeypatch, env, value):
    monkeypatch.setenv(env, value)
    states = []
    monkeypatch.setattr(indexer, "write_state", lambda _, st: states.append(dict(st)))
    result = indexer.prefetch_models("demo")
    assert len(result) == 2 and all("отключена" in v for v in result.values())
    assert states[-1]["status"] == "error"
    assert all("скачив" not in s["message"].lower() for s in states)
    with pytest.raises(RuntimeError, match="отключена"):
        setup_models.download_all([cache.EMBEDDING])


@pytest.mark.parametrize("env", ["HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", None])
@pytest.mark.parametrize("role", ["embedding", "reranker"])
@pytest.mark.parametrize("problem", [OSError, TypeError])
def test_load_never_retries_online_in_offline_mode(isolated, monkeypatch, role, env, problem):
    if env:
        monkeypatch.setenv(env, "1")
    calls = []
    root = Path(__file__).parent
    monkeypatch.setattr(
        cache, "model_status", lambda *a, **k: dict(cached=True, path=str(root), revision="a" * 40)
    )

    def loader(name, **kwargs):
        assert Path(name) == root / "snapshots" / ("a" * 40)
        calls.append(kwargs)
        if not kwargs.get("local_files_only"):
            pytest.fail("Снято ограничение загрузки")
        raise problem("offline")

    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=loader, CrossEncoder=loader)
    )
    monkeypatch.setattr(embeddings, "_MODELS", {})
    monkeypatch.setattr(reranker, "_MODELS", {})
    monkeypatch.setattr(embeddings, "pick_device", lambda *args: "cpu")
    monkeypatch.setattr(reranker, "resolve_device", lambda *args: "cpu")
    model = embeddings.Embedder(isolated) if role == "embedding" else reranker.Reranker(isolated)
    with pytest.raises(problem, match="offline"):
        model._load()
    assert calls and all(c["local_files_only"] for c in calls)


@pytest.mark.parametrize("use_setup", [True, False])
@pytest.mark.parametrize("partial", [True, False])
def test_preparation_uses_role_and_verifies_after_download(
    isolated, monkeypatch, tmp_path, use_setup, partial
):
    calls = []
    embed = tmp_path / "emb"
    rank = tmp_path / "rank"
    monkeypatch.setenv("SENTENCE_TRANSFORMERS_HOME", str(embed))
    monkeypatch.setenv("HF_HUB_CACHE", str(rank))

    def download(name, cache_dir, ignore_patterns):
        calls.append((name, Path(cache_dir)))
        assert "onnx/*" in ignore_patterns
        return str(Path(cache_dir) / "snapshots")

    monkeypatch.setattr(sys.modules["huggingface_hub"], "snapshot_download", download)
    if not partial:
        monkeypatch.setattr(cache, "is_model_cached", lambda *a, **k: True)
    names = [cache.EMBEDDING, cache.RERANKER]
    if use_setup:
        if partial:
            with pytest.raises(RuntimeError, match="не завершена"):
                setup_models.download_all(names)
            assert calls == [(names[0], embed)]
            return
        setup_models.download_all(names)
    else:
        results = indexer.prefetch_models("demo")
        assert list(results) == names
        assert all(("не завершена" in val if partial else val == "downloaded") for val in results.values())
    assert calls == [(names[0], embed), (names[1], rank)]


def test_setup_does_not_download_twice(isolated, monkeypatch):
    monkeypatch.setattr(cache, "model_status", lambda *a, **k: dict(cached=True))
    setup_models.download_all([cache.EMBEDDING, cache.RERANKER])
    assert set(indexer.prefetch_models("demo").values()) == {"cached"}


def test_preparation_failure_survives_second_role(isolated, monkeypatch):
    isolated.set("reranker.model", cache.EMBEDDING)
    calls = []

    def prepare(name, role):
        calls.append(role)
        if role == "embedding":
            raise RuntimeError("first")
        return "cached"

    monkeypatch.setattr(cache, "prepare_model", prepare)
    result = indexer.prefetch_models("demo")
    assert "first" in result[cache.EMBEDDING] and calls == ["embedding", "reranker"]


def test_nonstandard_models_and_disabled_reranker(isolated, monkeypatch):
    checked = []

    def model(name, **kw):
        checked.append((name, kw["role"]))
        ok = kw["role"] == "embedding"
        return dict(cached=ok, state="present" if ok else "missing")

    monkeypatch.setattr(cache, "model_status", model)
    isolated.set("embedding.model", "local/demo")
    isolated.set("reranker.model", "local/rank")
    assert not server._readiness(isolated)["search"]
    assert checked == [("local/demo", "embedding"), ("local/rank", "reranker")]
    isolated.set("reranker.enabled", False)
    isolated.set("ocr.enabled", False)
    status = server._readiness(isolated)
    assert status["search"] and not status["ocr"] and status["ocr_state"] == "disabled"
    assert list(indexer.prefetch_models("demo")) == ["local/demo"]


@pytest.mark.parametrize("local,choice", [(True, False), (False, False), (False, True)])
def test_startup_message_distinguishes_local_mode(isolated, monkeypatch, local, choice):
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1" if local else "0")
    isolated.set("ai.local_only", local)
    value = ("ovh", "demo") if choice else ("", "")
    server.startup_pick(isolated, probe=lambda cfg: {}, select=lambda *a, **k: value)
    note = server._STARTUP["note"]
    if local:
        assert "Ollama" in note and "ключ" not in note
    elif choice:
        assert "для ответов" in note and "во всех" not in note
    else:
        assert "ключ" in note


def test_service_rechecks_state(isolated, monkeypatch):
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1")
    from pmoos.core import health

    monkeypatch.setattr(health, "read_health", lambda: {})
    changes = iter([False, True, False])
    monkeypatch.setattr(server, "_readiness", lambda cfg: dict(search=next(changes)))
    opts = [server.api_ai_options({}, {}) for _ in range(3)]
    assert [o["ready"]["search"] for o in opts] == [False, True, False]
    assert len({o["selection_revision"] for o in opts}) == 1


@pytest.mark.parametrize("offline", [True, False])
@pytest.mark.parametrize("state", ["partial", "unreadable"])
@pytest.mark.parametrize("name,role", [(cache.EMBEDDING, "embedding"), (cache.RERANKER, "reranker")])
def test_bad_cache_is_not_loaded_or_silently_substituted(isolated, monkeypatch, offline, state, name, role):
    monkeypatch.setenv("HF_HUB_OFFLINE", str(int(offline)))
    monkeypatch.setattr(cache, "model_status", lambda *a, **k: dict(cached=False, state=state))
    with pytest.raises(RuntimeError, match="полный комплект"):
        cache.model_source(name, role=role)


def test_empty_cache_and_custom_folder(isolated, monkeypatch, tmp_path):
    assert cache.model_source(cache.EMBEDDING, role="embedding") == (cache.EMBEDDING, False)
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    with pytest.raises(RuntimeError, match="полный комплект"):
        cache.model_source(cache.EMBEDDING, role="embedding")
    assert cache.model_source(str(tmp_path), role="embedding") == (str(tmp_path), True)


@pytest.mark.parametrize(
    "disabled,scores,valid",
    [
        (True, None, True),
        (False, [1.5, -0.5], True),
        (False, [1.5], False),
        (False, [float("nan"), 1.0], False),
        (False, [float("inf"), 1.0], False),
        (False, [1.0, None], False),
        (False, [True, False], False),
    ],
)
def test_setup_checks_only_enabled_models(monkeypatch, disabled, scores, valid):
    import numpy as np
    from pmoos import config

    cfg = Config({"reranker": {"enabled": not disabled}})
    monkeypatch.setattr(config, "load_config", lambda: cfg)
    names = setup_models._models_from_config()
    assert names == ([cache.EMBEDDING] if disabled else [cache.EMBEDDING, cache.RERANKER])
    roles = []

    def prepare(name, role):
        roles.append(role)
        return "cached"

    monkeypatch.setattr(cache, "prepare_model", prepare)
    setup_models.download_all(names)
    assert roles == (["embedding"] if disabled else ["embedding", "reranker"])

    class Embed:
        dim = 256
        device = "cpu"
        model_name = "test"

        def embed(self, *a, **kw):
            return np.ones((1, 256))

    class Rank:
        model_name = "test"

        def _load(self):
            if disabled:
                pytest.fail("Модель отключена")

        def rerank(self, question, candidates, top):
            return [dict(row, rerank_score=value) for row, value in zip(candidates, scores)]

    monkeypatch.setattr(embeddings, "Embedder", lambda cfg: Embed())
    monkeypatch.setattr(reranker, "Reranker", lambda cfg: Rank())
    if valid:
        setup_models.verify_models()
    else:
        with pytest.raises(ValueError, match="оценки"):
            setup_models.verify_models()


@pytest.mark.parametrize("offline", [True, False])
def test_failed_initial_download_cannot_start_second_attempt(monkeypatch, tmp_path, offline):
    from pmoos.paths import project_paths

    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HF_HUB_OFFLINE", str(int(offline)))
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "0")
    monkeypatch.setattr(cache, "model_status", lambda *a, **k: dict(cached=False, state="missing"))
    attempts = []

    def download(*a, **k):
        attempts.append(a[0])
        raise OSError("проверочный обрыв")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=download))
    monkeypatch.setattr(embeddings, "Embedder", lambda *a: pytest.fail("повторная загрузка"))
    folder = project_paths("Подготовка")["uploads"]
    folder.mkdir(exist_ok=True, parents=True)
    file = folder / "Текст.txt"
    file.write_text("Рабочий документ. " * 70, "utf8")
    state = indexer.run_indexing("Подготовка", Config({}))
    assert attempts == ([] if offline else [cache.EMBEDDING])
    assert state["status"] == "error" and state["pid"] == 0 and file.exists()
    assert ("отключена" if offline else "проверочный обрыв") in state["message"]
