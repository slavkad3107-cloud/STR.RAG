"""Допуск к ИИ, ручной выбор и смена режима. Только подменённый транспорт."""
import json
import socket
from types import SimpleNamespace

import pytest

from app.gui import server
from pmoos.config import load_config, config_path
from pmoos.core import ai_providers as ai, health, local_ai as policy
from pmoos.pipeline.section_gen import _alt_providers


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.delenv("STRRAG_LOCAL_ONLY", raising=False)
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(server, "_STARTUP", {})
    monkeypatch.setattr(server, "_JOBS", {})
    monkeypatch.setattr(socket.socket, "connect", lambda *a: pytest.fail("внешнее соединение"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: pytest.fail("запрос сети"))


def working(m):
    return {"ok": True, "models": [m], "best_model": m, "tier": -10}


def ask(cfg, **kw):
    return ai.chat(cfg, [{"role": "user", "content": "Проверка"}], use_cache=False, **kw)


def test_same_first_launch(monkeypatch):
    cfg = load_config()
    assert not config_path().exists()
    assert cfg.default_provider() == "ovh" and not policy.paid_allowed(cfg)
    monkeypatch.setattr(ai, "_ovh", lambda *a: "Облако")
    assert ask(cfg) == "Облако"
    server._initialize_profile()
    assert load_config().data["ai"]["allow_paid"] is False
    assert server.api_ai_options({}, {})["current"] == "ovh"


@pytest.mark.parametrize("flag", [None, "false", "true", 1, 0, False, [], {}])
def test_invalid_permission_never_enables_payment(flag, monkeypatch):
    config_path().write_text(json.dumps({"ai": {"default_provider": "deepseek", "allow_paid": flag}}))
    cfg = load_config()
    assert not policy.paid_allowed(cfg) and not server._ai_mode(cfg)["allow_paid"]
    monkeypatch.setattr(ai, "_openai_like", lambda *a, **kw: pytest.fail("платный запрос"))
    monkeypatch.setattr(ai, "_ovh", lambda *a: "Разрешено")
    assert ask(cfg) == "Разрешено"
    assert ai.last_call_info()["provider"] == "ovh"


def test_legacy_pin_does_not_change_cloud(monkeypatch):
    config_path().write_text("ai:\n  default_provider: deepseek\n  auto_pick: false\n")
    cfg = load_config()
    monkeypatch.setattr(ai, "_chat_once", lambda *a, **kw: pytest.fail("чужой провайдер"))
    with pytest.raises(ai.LLMError, match="Сервис"):
        ask(cfg)
    options = server.api_ai_options({}, {})
    assert options["blocked"] and not options["current_model"]
    assert "Сервис" in server.api_meta({}, {})["model"]
    assert not server.startup_pick(cfg, probe=lambda c: {"deepseek": working("x")})["chosen"]
    assert load_config().default_provider() == "deepseek"


@pytest.mark.parametrize("p,m", [
    ("gemini", "gemini-2.5-pro"), ("gemini", "gemini-pro-latest"),
    ("mistral", "mistral-large-latest"), ("groq", "unlisted"),
    ("openrouter", "removed:paid"), ("openrouter", "nvidia/nemotron-3-super-120b-a12b:free"),
    ("cerebras", "gpt-oss-120b"), ("unknown", "model"), ("ollama", "qwen:cloud"),
])
def test_rejected_model_never_reappears_from_cache_or_form(p, m, monkeypatch):
    c = load_config()
    c.set("ai.providers." + p + ".answer", m)
    c.save()
    monkeypatch.setattr(health, "read_health", lambda: {p: working(m)})
    opts = server.api_ai_options({}, {})
    assert not opts["ranked"] and server.api_health({}, {})["providers"] == []
    assert all(not x["current_model"] and m not in x["models"] for x in opts["providers"] if x["name"] == p)
    assert not policy.provider_allowed(c, p, m)
    assert not health.fallback_order(c)
    assert health.auto_select(c, {p: working(m)}) == ("", "")
    with pytest.raises(ValueError):
        server.api_ai_select({}, {"mode": "manual", "provider": p, "model": m})


def test_consent_survives_restart_and_old_window_cannot_change_mode():
    before = server.api_ai_options({}, {})["mode"]
    body = dict(mode="privacy", policy="all", confirm_cloud=True, expected_mode=before)
    with pytest.raises(ValueError):
        server.api_ai_select({}, dict(body, confirm_paid="true"))
    assert not policy.paid_allowed(load_config())
    paid = server.api_ai_select({}, dict(body, confirm_paid=True))
    assert paid["allow_paid"] and policy.paid_allowed(load_config())
    with pytest.raises(ValueError, match="окне"):
        server.api_ai_select({}, dict(mode="manual", provider="ovh", expected_mode=before))
    server.api_ai_select({}, dict(mode="manual", provider="deepseek", auto_pick=False, expected_mode=paid))
    assert load_config().default_provider() == "deepseek"
    server.api_ai_select({}, dict(mode="privacy", policy="free", confirm_cloud=True, expected_mode=paid))
    assert load_config().default_provider() == "deepseek"
    assert not policy.paid_allowed(load_config()) and server.api_ai_options({}, {})["blocked"]


@pytest.mark.parametrize("role", ["answer", "review", "extract", "expand"])
@pytest.mark.parametrize("pinned", [True, False])
def test_reserve_keeps_pin_and_reports_actual_model(monkeypatch, role, pinned):
    cfg = load_config()
    cfg.set("ai.auto_pick", not pinned)
    cfg.save()
    name = "ai.providers.ovh." + role
    original = cfg.get(name)
    other = "gpt-oss-20b"
    monkeypatch.setattr(health, "read_health", lambda: {"ovh": working(other)})

    def send(base, model, *args):
        if model == original:
            raise ai.LLMError("429")
        return "Ответ"
    monkeypatch.setattr(ai, "_ovh", send)
    assert ask(cfg, role=role) == "Ответ"
    assert ai.last_call_info()["model"] == other and ai.last_call_info()["fallback"]
    assert cfg.get(name) == load_config().get(name) == (original if pinned else other)


def test_manual_model_not_verified_by_another():
    c = load_config()
    c.set("ai.auto_pick", False)
    out = server.startup_pick(c, probe=lambda c: {"ovh": working("gpt-oss-20b")})
    assert "не проверена" in out["note"]
    out = server.startup_pick(c, probe=lambda c: {"ovh": working(c.model_for("ovh"))})
    assert "Проверена выбранная" in out["note"]


@pytest.mark.parametrize("allow", [True, False])
def test_priority_including_configured_backup_and_section(monkeypatch, allow):
    c = load_config()
    c.set("ai.allow_paid", allow)
    c.set("ai.fallback_provider", "deepseek")
    monkeypatch.setattr(c, "has_key", lambda p: True)
    h = {"deepseek": working("deepseek-v4-pro"), "ollama": working("qwen:32b"),
         "mistral": working("ministral-14b-latest")}
    h["mistral"]["tier"] = 9
    monkeypatch.setattr(health, "read_health", lambda: h)
    assert health.auto_select(c, {}) == ("", "")
    assert health.fallback_order(c, {}) == []
    expected = ["mistral", "ollama"] + (["deepseek"] if allow else [])
    assert _alt_providers(c, "ovh") == expected
    seen = []

    def fail(*args, **kw):
        seen.append(kw["provider"])
        raise ai.LLMError("отказ")
    monkeypatch.setattr(ai, "_chat_once", fail)
    with pytest.raises(ai.LLMError):
        ask(c)
    assert list(dict.fromkeys(seen)) == ["ovh"] + expected


def test_stale_local_pin_has_priority_over_module(monkeypatch):
    c = load_config()
    c.set("ai.auto_pick", "false")
    c.set("ai.allow_paid", True)
    c.set("ai.default_provider", "ollama")
    c.set("ai.single_model", False)
    c.set("ai.modules.module4.provider", "deepseek")
    assert policy.local_only(c) and not policy.paid_allowed(c)
    monkeypatch.setattr(policy, "generate", lambda *args: "Здесь")
    assert ask(c, module="module4") == "Здесь"
    assert not _alt_providers(c, "ollama")


@pytest.mark.parametrize("when", ["before", "list", "gate"])
def test_probe_stops_on_policy_change(monkeypatch, when):
    cfg = load_config()
    cfg.save()
    old = load_config()
    seen = []

    def close():
        cfg.set("ai.local_only", True)
        cfg.save()

    def listed(*a):
        seen.append("list")
        if when == "list":
            close()
        return working("gpt-oss-120b")

    def gate(*a, **kw):
        seen.append("gate")
        close()
        return True

    if when == "before":
        close()
    monkeypatch.setattr(health, "probe_provider", listed)
    monkeypatch.setattr(health.freellm, "ovh_gate", gate)
    monkeypatch.setattr(health.local_ai, "open_request", lambda *a, **kw: pytest.fail("передача"))
    assert not health.probe_all(old, ["ovh"])["ovh"]["ok"]
    assert seen == {"before": [], "list": ["list"], "gate": ["list", "gate"]}[when]


def test_cloud_pull_stops_after_404(monkeypatch):
    import requests
    c = load_config()
    c.set("ai.default_provider", "ollama_cloud")
    c.save()
    old = load_config()
    sent = []

    def post(url, **kw):
        sent.append(url.rsplit("/", 1)[1])
        c.set("ai.local_only", True)
        c.save()
        raise requests.HTTPError(response=SimpleNamespace(status_code=404))

    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(ai.LLMError, match="режим"):
        ask(old)
    assert sent == ["chat"]


def test_cache_separates_endpoints_local_mode_and_profiles(monkeypatch, tmp_path):
    c = load_config()
    c.set("ai.default_provider", "ollama")
    c.set("ai.local_only", False)
    monkeypatch.setattr(ai, "_ollama", lambda base, *a: base)
    monkeypatch.setattr(policy, "generate", lambda *a: "здесь")
    for addr in ["http://synthetic.invalid", "http://localhost:11434"]:
        c.set("ai.providers.ollama.base_url", addr)
        assert ai.chat(c, [], use_cache=True) == addr
    c.set("ai.local_only", True)
    assert ai.chat(c, [], use_cache=True) == "здесь"
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "second"))
    other = load_config()
    other.set("ai.local_only", True)
    monkeypatch.setattr(policy, "generate", lambda *a: "второй")
    assert ai.chat(other, [], use_cache=True) == "второй"



@pytest.mark.parametrize("old,new", [("deepseek-chat", "deepseek-v4-flash"),
                                     ("deepseek-reasoner", "deepseek-v4-pro")])
@pytest.mark.parametrize("primary", ["ovh", "deepseek"])
def test_deepseek_rename_is_not_an_extra_charge(monkeypatch, old, new, primary):
    cfg = load_config()
    cfg.set("ai.allow_paid", True)
    cfg.set("ai.default_provider", primary)
    cfg.set("ai.providers.deepseek.answer", old)
    cfg.save()
    monkeypatch.setattr(cfg, "has_key", lambda p: True)
    monkeypatch.setattr(health, "read_health", lambda: {"deepseek": working(new)})
    calls = []

    def fail(base, key, model, *args, **kw):
        calls.append(model)
        raise ai.LLMError("отказ")

    monkeypatch.setattr(ai, "_openai_like", fail)
    monkeypatch.setattr(ai, "_ovh", lambda *a: fail("", "", "ovh"))
    with pytest.raises(ai.LLMError):
        ask(cfg)
    assert calls == (["ovh"] if primary == "ovh" else []) + [new]


def test_stale_probe_refused_and_mode_does_not_unpin(monkeypatch):
    cfg = load_config()
    cfg.set("ai.auto_pick", False)
    cfg.set("ai.single_model", False)
    cfg.save()
    old = server._ai_mode(cfg)
    server.api_ai_select({}, dict(mode="privacy", policy="all", confirm_cloud=True, confirm_paid=True))
    assert not policy.auto_pick(load_config()) and not load_config().get("ai.single_model")
    with pytest.raises(ValueError, match="окне"):
        server.api_ai_probe({}, dict(expected_mode=old))
    assert not server._JOBS
    server.api_ai_select({}, dict(mode="privacy", policy="free", confirm_cloud=True))
    assert not policy.auto_pick(load_config()) and not load_config().get("ai.single_model")


@pytest.mark.parametrize("allow", [True, False])
def test_free_model_in_health_before_old_paid_role(monkeypatch, allow):
    from pmoos.pipeline.section_gen import _alt_model
    cfg = load_config()
    cfg.set("ai.allow_paid", allow)
    cfg.set("ai.fallback_provider", "deepseek")
    cfg.set("ai.providers.mistral.answer", "mistral-large-latest")
    h = {"mistral": working("ministral-8b-latest"), "ollama": working("qwen:32b"),
         "deepseek": working("deepseek-v4-pro")}
    monkeypatch.setattr(cfg, "has_key", lambda p: True)
    monkeypatch.setattr(health, "read_health", lambda: h)
    assert _alt_providers(cfg, "ovh")[0] == "mistral"
    assert _alt_model(cfg, "mistral") == "ministral-8b-latest"
    monkeypatch.setattr(ai, "_ovh", lambda *a: (_ for _ in ()).throw(ai.LLMError("ошибка")))
    monkeypatch.setattr(ai, "_openai_like", lambda base, key, model, *a, **kw: model)
    assert ask(cfg) == "ministral-8b-latest"
    if not allow:
        cfg.set("ai.default_provider", "mistral")
        assert ask(cfg) == "ministral-8b-latest"
        assert ai.last_call_info()["fallback"]


def test_label_matches_the_selected_model(monkeypatch):
    cfg = load_config()
    cfg.set("ai.allow_paid", True)
    cfg.set("ai.default_provider", "gemini")
    cfg.set("ai.providers.gemini.answer", "gemini-2.5-pro")
    cfg.save()
    monkeypatch.setattr(health, "read_health", lambda: {"gemini": working("gemini-3.5-flash")})
    data = server.api_ai_options({}, {})
    assert "оплата" in data["current_tier"]
    assert "бесплатного" in next(p["tier"] for p in data["providers"] if p["name"] == "gemini")


@pytest.mark.parametrize("data,ok", [({}, False), ({"error": "quota"}, False),
                                     ({"choices": [{"message": {"content": " "}}]}, False),
                                     ({"choices": [{"message": {"content": "ответ"}}]}, True)])
def test_probe_needs_actual_answer(monkeypatch, data, ok):
    from io import BytesIO
    monkeypatch.setattr(policy, "open_request", lambda *a, **k: BytesIO(json.dumps(data).encode()))
    success, error = health._try_generate("groq", "https://synthetic.invalid", "", "openai/gpt-oss-120b")
    assert success is ok and bool(error) != ok


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_no_automatic_redirect(monkeypatch, status):
    import urllib.error
    import urllib.request
    import urllib.response
    from io import BytesIO
    from email.message import Message
    calls = []

    def respond(self, req):
        calls.append(req.full_url)
        headers = Message()
        headers["Location"] = "https://synthetic.invalid/next"
        resp = urllib.response.addinfourl(BytesIO(), headers, req.full_url, status)
        resp.msg = "Redirect"
        return resp

    monkeypatch.setattr(urllib.request.HTTPSHandler, "https_open", respond)
    with pytest.raises(urllib.error.HTTPError):
        health._get_json("https://synthetic.invalid/list", {})
    assert calls == ["https://synthetic.invalid/list"]
