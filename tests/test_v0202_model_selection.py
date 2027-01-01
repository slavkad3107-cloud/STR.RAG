"""Два открытых окна и отказ тестовой модели. Сеть не используется."""

import pytest

from app.gui import server
from pmoos.config import load_config
from pmoos.core import health, local_ai


@pytest.fixture(params=["local", "free"])
def profile(request, tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path / "test"))
    monkeypatch.delenv("STRRAG_LOCAL_ONLY", raising=False)
    monkeypatch.setattr(server, "_STARTUP", {})
    monkeypatch.setattr(server, "_JOBS", {})
    monkeypatch.setattr(health, "read_health", lambda: {})
    monkeypatch.setattr(local_ai, "probe", lambda cfg: {"ok": False, "models": []})
    local = request.param == "local"
    provider = "ollama" if local else "ovh"
    first, second = ("example:14b", "example:8b") if local else ("gpt-oss-20b", "gpt-oss-120b")
    server.api_ai_select({}, dict(mode="privacy", policy=request.param, confirm_cloud=not local))
    server.api_ai_select(
        {}, dict(mode="manual", provider=provider, model=first, auto_pick=False, single_model=True)
    )
    return provider, first, second


def view():
    options = server.api_ai_options({}, {})
    return dict(expected_mode=options["mode"], expected_selection=options["selection_revision"])


@pytest.mark.parametrize("action", ["manual", "auto_pick", "privacy", "auto", "probe"])
def test_other_window_changed_model(profile, action):
    provider, first, second = profile
    old = view()
    result = server.api_ai_select(
        {}, dict(**old, mode="manual", provider=provider, model=second, auto_pick=False)
    )
    assert result["selection_revision"] == view()["expected_selection"]
    assert old["expected_mode"] == view()["expected_mode"]
    assert old["expected_selection"] != view()["expected_selection"]
    with pytest.raises(ValueError, match="Выбор модели"):
        if action == "probe":
            server.api_ai_probe({}, dict(**old, apply_profile=True))
        else:
            server.api_ai_select(
                {},
                dict(
                    **old,
                    mode=action,
                    provider=provider,
                    model=first,
                    auto_pick=True,
                    policy="free",
                    confirm_cloud=True,
                ),
            )
    cfg = load_config()
    assert cfg.model_for(provider) == second and not local_ai.auto_pick(cfg)


@pytest.mark.parametrize("change", ["single_model", "auto_pick", "expand"])
def test_model_selection_includes_roles_and_pin(profile, change):
    provider, first, second = profile
    old = view()
    cfg = load_config()
    if change == "expand":
        cfg.set(f"ai.providers.{provider}.expand", second)
    else:
        cfg.set("ai." + change, change == "auto_pick")
    cfg.save()
    with pytest.raises(ValueError, match="Выбор модели"):
        server.api_ai_select({}, dict(**old, mode="manual", provider=provider, model=first))


def test_failed_auto_pick_keeps_previous_model(profile, monkeypatch):
    provider, first, second = profile
    old = view()
    monkeypatch.setattr(health, "probe_all", lambda cfg: {provider: {"ok": False, "error": "429"}})
    with pytest.raises(RuntimeError, match="рабочего провайдера"):
        server.api_ai_select({}, dict(**old, mode="auto"))
    assert view() == old
    pinned = server.startup_pick(
        load_config(), probe=lambda cfg: {provider: {"ok": True, "models": [second], "best_model": second}}
    )
    assert first in pinned["chosen"] and view() == old
    server.api_ai_select({}, dict(**old, mode="auto_pick", auto_pick=True))
    previous = view()
    result = server.startup_pick(
        load_config(), probe=lambda cfg: {provider: {"ok": True, "models": [second], "best_model": second}}
    )
    assert second in result["chosen"] and load_config().model_for(provider) == second
    with pytest.raises(ValueError, match="Выбор модели"):
        server.api_ai_select({}, dict(**previous, mode="manual", provider=provider, model=first))


def test_pin_after_probe_started_wins(profile):
    provider, first, second = profile
    server.api_ai_select({}, dict(**view(), mode="auto_pick", auto_pick=True))
    old = load_config()

    def probe(cfg):
        server.api_ai_select(
            {}, dict(**view(), mode="manual", provider=provider, model=first, auto_pick=False)
        )
        return {provider: {"ok": True, "models": [second], "best_model": second}}

    result = server.startup_pick(old, probe=probe)
    assert not result["chosen"] and result["note"]
    assert load_config().model_for(provider) == first and not local_ai.auto_pick(load_config())
