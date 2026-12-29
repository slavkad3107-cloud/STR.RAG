"""Транспорт проверяется без внешних запросов и ключей."""
import pytest

from app.gui import server
from pmoos.config import Config, load_config
from pmoos.core import ai_providers as ai, health, local_ai


def profile(**kw):
    return Config({"ai": dict(default_provider="ollama", auto_pick=False,
                              providers={"ollama":{"answer":"test:12b"}}, **kw)})


@pytest.mark.parametrize("url", ["http://10.1.1.1:11434", "https://127.0.0.1:11434",
                                 "http://localhost:11434/v1", "http://other@localhost:11434"])
def test_local_endpoint(url):
    c = profile()
    c.set("ai.providers.ollama.base_url", url)
    with pytest.raises(ValueError):
        local_ai.endpoint(c)


def test_locked_startup_no_key_import(monkeypatch):
    from pmoos.core import keysync
    monkeypatch.setenv("STRRAG_LOCAL_ONLY", "1")
    monkeypatch.setattr(keysync, "sync_keys_from_transfer", lambda: pytest.fail("ключи"))
    monkeypatch.setattr(server, "startup_pick", lambda cfg: None)
    server.startup_background()
    assert server.api_meta({}, {})["model"].startswith("ollama")
    assert [r["name"] for r in server.api_ai_options({}, {})["providers"]] == ["ollama"]
    with pytest.raises(ValueError):
        server.api_ai_select({}, {"mode":"privacy","policy":"free","confirm_cloud":True})


def test_local_refusal_before_remote_chat(monkeypatch):
    calls=[]
    def mock(c, path, *args, **kw):
        calls.append(path)
        return {"remote_host":"cloud"}
    monkeypatch.setattr(local_ai, "request", mock)
    c=profile()
    c.set("ai.fallback_provider", "ovh")
    with pytest.raises(ai.LLMError):
        ai.chat(c,[{"role":"user","content":"test"}],use_cache=False)
    assert calls == ["show"]
    assert health.fallback_order(c,{"ovh":{"ok":True,"best_model":"cloud"}})==[]


def test_local_no_other_probe(monkeypatch):
    monkeypatch.setattr(health,"probe_provider",lambda *a:pytest.fail("remote"))
    monkeypatch.setattr(local_ai,"probe",lambda cfg:{"ok":True,"best_model":"A"})
    assert list(health.probe_all(profile())) == ["ollama"]


def test_switch_requires_consent_and_no_paid_fallback(monkeypatch):
    monkeypatch.setattr(server,"_STARTUP",{})
    monkeypatch.setattr(server,"_JOBS",{})
    with pytest.raises(ValueError):
        server.api_ai_select({}, {"mode":"privacy","policy":"free"})
    with pytest.raises(ValueError):
        server.api_ai_select({}, {"mode":"privacy","policy":"all","confirm_cloud":True})
    server.api_ai_select({}, {"mode":"privacy","policy":"free","confirm_cloud":True})
    c=load_config()
    assert not local_ai.provider_allowed(c,"deepseek")
    assert not local_ai.provider_allowed(c,"openrouter","model:paid")
    assert local_ai.provider_allowed(c,"openrouter","model:free")
    h={p:dict(ok=True,best_model="gpt-oss-120b") for p in ["ollama","ovh","deepseek"]}
    assert health.fallback_order(c,h) == ["ovh","ollama"]
    assert health.auto_select(c,h,force=True)==("ovh","gpt-oss-120b")
    with pytest.raises(ValueError):
        server.api_ai_select({}, {"mode":"manual","provider":"deepseek"})


def test_old_worker_obeys_new_mode(monkeypatch):
    c=load_config()
    c.set("ai.local_only",False)
    c.save()
    old=load_config()
    c.set("ai.local_only",True)
    c.save()
    monkeypatch.setattr(ai,"_ovh",lambda *a:pytest.fail("external request"))
    with pytest.raises(ai.LLMError,match="режим"):
        ai._chat_once(old,[],provider="ovh",role="answer",model="gpt-oss-120b",
                      temperature=0,max_tokens=5,json_mode=False,use_cache=False)


def test_retry_another_model_after_quota(monkeypatch):
    c=Config({"ai":{"default_provider":"ovh","allow_paid":False,"providers":{"ovh":{"answer":"gpt-oss-120b"}}}})
    other = "Mistral-Small-3.2-24B-Instruct-2506"
    monkeypatch.setattr(health,"read_health",lambda:{"ovh":{"ok":True,"best_model":"gpt-oss-120b","models":[other]}})
    calls=[]
    def fake(*args,**kw):
        calls.append((kw["provider"],kw.get("model")))
        if len(calls)==1:
            raise ai.LLMError("OVH: лимит или квота исчерпана")
        return "25"
    monkeypatch.setattr(ai,"_chat_once",fake)
    assert ai.chat(c,[],use_cache=False)=="25"
    assert calls==[("ovh",None),("ovh",other)]


def test_pin_toggle_cannot_enable_cloud():
    c=load_config()
    c.set("ai.default_provider","ollama")
    c.set("ai.auto_pick",False)
    c.save()
    server.api_ai_select({}, {"mode":"auto_pick","auto_pick":True})
    assert local_ai.local_only(load_config())


def test_instruction_survives_provider_change():
    c=load_config()
    c.set("ai.modules.module4", {"provider":"unused","instruction":"Нужна таблица"})
    health.auto_select(c, {"ovh":dict(ok=True,best_model="gpt-oss-120b")}, force=True)
    assert load_config().get("ai.modules.module4") == {"instruction":"Нужна таблица"}


def test_gate_rechecks_policy(monkeypatch):
    cfg=load_config()
    cfg.set("ai.local_only",False)
    cfg.save()
    c=load_config()
    def change(*a, **kw):
        cfg.set("ai.local_only",True)
        cfg.save()
        return True
    monkeypatch.setattr(ai.freellm,"ovh_gate",change)
    monkeypatch.setattr("pmoos.core.local_ai.open_request",lambda *a,**kw:pytest.fail("remote"))
    with pytest.raises(ValueError,match="режим"):
        ai._chat_once(c,[],provider="ovh",role="answer",model="gpt-oss-120b",
                      temperature=0,max_tokens=5,json_mode=False,use_cache=False)


def test_embedding_only_is_not_a_chat_model(monkeypatch):
    monkeypatch.setattr(local_ai,"request",lambda *a,**kw:
      {"models":[{"name":"mxbai-embed-large:latest"}],"capabilities":["embedding"]})
    assert not local_ai.probe(profile())["ok"]
