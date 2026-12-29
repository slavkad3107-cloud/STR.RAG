"""v0.60: общий с ЭКО.DOC модуль freellm — OVH без ключа, Gemini без зависающего
алиаса, Mistral не «исчерпывает лимит» от двух запросов подряд, суточные квоты
называются суточными, Ollama поднимается сама, JSON без ```-обёртки."""
import hashlib
import io
import json
import time
import urllib.error
from pathlib import Path

import pytest


class _Resp:
    def __init__(self, body=b"{}", status=200):
        self._b, self.status = body, status

    def read(self, *a):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code, body="", headers=None):
    return urllib.error.HTTPError("http://x", code, "err", headers or {}, io.BytesIO(body.encode()))


def test_freellm_copy_matches_source_of_truth():
    """Копия в программе должна совпадать с оригиналом (%USERPROFILE%\\freellm).
    На компьютере без оригинала проверка пропускается."""
    from pmoos.core import freellm
    src = Path.home() / "freellm" / "freellm.py"
    if not src.exists():
        pytest.skip("оригинал freellm не найден на этом компьютере")
    norm = lambda b: hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()
    assert norm(Path(freellm.__file__).read_bytes()) == norm(src.read_bytes()), \
        "копия разошлась с оригиналом — запустите %USERPROFILE%\\freellm\\sync.py"


def test_ovh_registered_keyless_and_in_ranking():
    from pmoos.config import ENV_KEYS, load_config
    from pmoos.core.health import PREFERRED, QUALITY, TIERS
    assert TIERS["ovh"] == 0 and "ovh" in PREFERRED and "ovh" in QUALITY
    assert "ovh" in ENV_KEYS
    cfg = load_config()
    assert cfg.has_key("ovh")                       # ключ не нужен
    assert cfg.model_for("ovh") == "gpt-oss-120b"


def test_default_models_are_alive_on_15_11_2026():
    from pmoos.config import load_config
    cfg = load_config()
    assert cfg.model_for("gemini") == "gemini-3.5-flash-lite"        # latest-алиас висит
    assert cfg.model_for("openrouter").startswith("nvidia/nemotron-3-ultra")   # super снят


def test_gemini_candidates_skip_hanging_alias_and_paid_pro():
    from pmoos.core.health import rank_models
    live = ["gemini-flash-latest", "gemini-pro-latest", "gemini-2.5-flash",
            "gemini-3.5-flash-lite", "gemma-4-31b-it", "gemini-3.5-flash"]
    assert rank_models("gemini", live, top=3)[0] == "gemini-3.5-flash-lite"
    assert "gemini-pro-latest" not in rank_models("gemini", live, top=6)


def test_ovh_probe_is_anonymous_and_lists_models(monkeypatch):
    from pmoos.core import health
    seen = {}

    def fake_get(url, headers, timeout=12.0):
        seen["url"], seen["headers"] = url, dict(headers)
        return {"data": [{"id": "gpt-oss-120b"}, {"id": "Qwen3.8-27B"}, {"id": "bge-m3"}]}

    monkeypatch.setattr(health, "_get_json", fake_get)
    res = health.probe_provider("ovh", "")
    assert res["ok"] and res["models"] == ["gpt-oss-120b", "Qwen3.8-27B"]
    assert "Authorization" not in seen["headers"]      # даже фиктивный токен = 401/403


def test_ovh_generation_sends_no_authorization_header(monkeypatch):
    from pmoos.core import ai_providers, freellm
    got = {}

    def fake_urlopen(req, timeout=None):
        got["headers"] = {k.lower(): v for k, v in req.header_items()}
        got["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp(json.dumps({"choices": [{"message": {"content": '{"a": 1}'}}]}).encode())

    monkeypatch.setattr("pmoos.core.local_ai.open_request", fake_urlopen)
    monkeypatch.setattr(freellm, "ovh_gate", lambda *a, **k: True)
    out = ai_providers._ovh(freellm.OVH_BASE, "gpt-oss-120b",
                            [{"role": "user", "content": "x"}], 0, 300)
    assert out == '{"a": 1}'
    assert "authorization" not in got["headers"]
    assert got["body"]["max_tokens"] >= freellm.OVH_MIN_MAX_TOKENS     # запас на «мысли»
    assert got["body"]["reasoning_effort"] == "low"


def test_ovh_empty_reasoning_only_answer_raises_so_fallback_runs(monkeypatch):
    from pmoos.core import ai_providers, freellm
    monkeypatch.setattr(freellm, "ovh_gate", lambda *a, **k: True)
    monkeypatch.setattr("pmoos.core.local_ai.open_request", lambda req, timeout=None: _Resp(
        json.dumps({"choices": [{"message": {"content": None}}]}).encode()))
    with pytest.raises(ai_providers.LLMError, match="пустой ответ"):
        ai_providers._ovh(freellm.OVH_BASE, "Qwen3.8-27B", [{"role": "user", "content": "x"}], 0, 100)


def test_ovh_429_waits_retry_after_and_retries_once(monkeypatch):
    from pmoos.core import ai_providers, freellm
    calls, slept = [], []
    monkeypatch.setattr(freellm, "ovh_gate", lambda *a, **k: True)
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))

    def fake(req, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise _http_error(429, '{"message":"API rate limit exceeded"}', {"retry-after": "4"})
        return _Resp(json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode())

    monkeypatch.setattr("pmoos.core.local_ai.open_request", fake)
    assert ai_providers._ovh(freellm.OVH_BASE, "gpt-oss-120b",
                             [{"role": "user", "content": "x"}], 0, 2000) == "ok"
    assert len(calls) == 2 and slept == [4.0]


def test_chat_routes_ovh_and_strips_json_fence(monkeypatch):
    from pmoos.config import load_config
    from pmoos.core import ai_providers
    monkeypatch.setattr(ai_providers, "_ovh",
                        lambda base, model, msgs, t, mt: '```json\n{"a": 1}\n```')
    out = ai_providers._chat_once(load_config(), [{"role": "user", "content": "x"}],
                                  provider="ovh", role="extract", model=None, temperature=0,
                                  max_tokens=50, json_mode=True, use_cache=False)
    assert out == '{"a": 1}'


def test_batch_chat_runs_ovh_one_at_a_time(monkeypatch):
    import threading
    from pmoos.config import load_config
    from pmoos.core import ai_providers
    lock, now = threading.Lock(), {"cur": 0, "max": 0}

    def fake_chat(cfg, msgs, **kw):
        with lock:
            now["cur"] += 1
            now["max"] = max(now["max"], now["cur"])
        time.sleep(0.02)
        with lock:
            now["cur"] -= 1
        return "ok"

    monkeypatch.setattr(ai_providers, "chat", fake_chat)
    ai_providers.batch_chat(load_config(), [[{"role": "user", "content": str(i)}] for i in range(4)],
                            provider="ovh")
    assert now["max"] == 1


def test_mistral_short_429_is_a_pause_not_a_dead_provider(monkeypatch):
    """15.11.2026: два запроса подряд — второй 429 «лимит», хотя Mistral рабочий."""
    from pmoos.core import health
    calls, slept = [], []
    monkeypatch.setattr(health.time, "sleep", lambda s: slept.append(s))

    def fake(req, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise _http_error(429, '{"message":"Rate limit exceeded"}', {})
        return _Resp(b'{"choices":[{"message":{"content":"OK"}}]}')

    monkeypatch.setattr(health.local_ai, "open_request", fake)
    ok, why = health._try_generate("mistral", "https://api.mistral.ai/v1", "k", "ministral-14b-latest")
    assert ok and len(calls) == 2 and slept and slept[0] <= 2


def test_zero_limit_429_is_not_retried(monkeypatch):
    from pmoos.core import health
    calls = []
    monkeypatch.setattr(health.time, "sleep", lambda s: calls.append(("sleep", s)))

    def fake(req, timeout=None):
        calls.append("req")
        raise _http_error(429, "", {"x-ratelimit-limit-req-minute": "0"})

    monkeypatch.setattr(health.local_ai, "open_request", fake)
    ok, why = health._try_generate("mistral", "https://api.mistral.ai/v1", "k", "mistral-small-latest")
    assert not ok and "не входит в бесплатный" in why and calls == ["req"]


def test_daily_quota_is_named_daily_with_reset_time():
    from pmoos.core.health import explain_http
    body = '{"error":{"message":"Rate limit exceeded: free-models-per-day"}}'
    why = explain_http(429, body, {"x-ratelimit-remaining": "0"}, "openrouter")
    assert "суточный" in why and "03:00" in why
    cf = '{"errors":[{"message":"you have used up your daily free allocation","code":4006}]}'
    assert "суточный" in explain_http(429, cf, {}, "cloudflare")


def test_withdrawn_model_is_not_called_no_funds():
    from pmoos.core.health import explain_http
    body = '{"error":{"message":"This model is no longer available to new users."}}'
    assert "снята" in explain_http(404, body, {}, "gemini")


def test_probe_ollama_starts_server_when_installed_but_down(monkeypatch):
    from pmoos.core import freellm, health
    state = {"up": False}
    started = []
    monkeypatch.setattr(health, "_get_json", lambda url, headers, timeout=12.0: (
        {"models": [{"name": "qwen2.5:7b"}]} if state["up"] else (_ for _ in ()).throw(OSError("down"))))
    monkeypatch.setattr(freellm, "ensure_ollama", lambda host, **k: (started.append(host), state.update(up=True))[1] or True)
    res = health.probe_ollama(["http://localhost:11434"])
    assert started == ["http://localhost:11434"] and res["ok"] and res["models"] == ["qwen2.5:7b"]


def test_probe_ollama_does_not_autostart_under_pytest():
    """Тесты не должны запускать настоящую Ollama (защита внутри freellm)."""
    from pmoos.core import freellm
    assert freellm.ensure_ollama("http://localhost:59999", wait=0.1) is False


def test_ollama_with_deleted_weights_is_not_reported_working(monkeypatch):
    """15.11.2026: веса удалены, названия в списке остались — «Ollama OK» врало."""
    from pmoos.config import load_config
    from pmoos.core import freellm, health
    monkeypatch.setattr(health, "probe_provider", lambda p, k, b="", h=None: (
        {"ok": True, "models": ["deepseek-r1:7b", "qwen2.5:7b"], "host": "http://localhost:11434"}
        if p == "ollama" else {"ok": False, "error": "нет ключа"}))
    monkeypatch.setattr(freellm, "ollama_model_ok",
                        lambda host, m, **k: (False, f"модель «{m}» есть в списке Ollama, но файла весов нет"))
    out = health.probe_all(load_config(), ["ollama"])
    assert not out["ollama"]["ok"] and "файла весов нет" in out["ollama"]["error"]
    # одна из моделей цела — берём её
    monkeypatch.setattr(freellm, "ollama_model_ok", lambda host, m, **k: (m == "qwen2.5:7b", "битая"))
    out = health.probe_all(load_config(), ["ollama"])
    assert out["ollama"]["ok"] and out["ollama"]["best_model"] == "qwen2.5:7b"
