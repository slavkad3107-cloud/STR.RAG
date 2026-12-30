"""Единая граница локального режима для выбора, опроса и вызовов модели."""
import os
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_request(request, timeout):
    """Перенаправление не должно повторно передавать текст или заголовок доступа."""
    opener = build_opener(_NoRedirect())
    before_send()
    return opener.open(request, timeout=timeout)


def local_only(cfg):
    locked = os.getenv("STRRAG_LOCAL_ONLY") == "1"
    if locked or getattr(cfg, "unread", ""):
        return True
    return configured_local_only(cfg)


def configured_local_only(cfg):
    """Постоянное правило в файле. Для реальных запросов действует также запрет запуска."""
    # Явное разрешение облака требуется также для уже существующей
    # конфигурации с закреплённой Ollama.
    mode = cfg.get("ai.local_only", None)
    if mode is not None:
        return mode is not False
    return cfg.get("ai.default_provider") == "ollama" and not auto_pick(cfg)


def auto_pick(cfg):
    return cfg.get("ai.auto_pick", True) is True


def paid_allowed(cfg):
    return not local_only(cfg) and cfg.get("ai.allow_paid") is True


def canonical_model(provider, model):
    # Старые имена в config.yaml и новые имена из опроса обозначают одну попытку.
    if provider == "deepseek" and isinstance(model, str):
        return {"deepseek-chat": "deepseek-v4-flash",
                "deepseek-reasoner": "deepseek-v4-pro"}.get(model, model)
    return model


def free_model(provider, model):
    """Локальный перечень программы. Он не подтверждает тариф аккаунта."""
    from .freellm import FREE_MODELS, DEAD_MODELS
    if not isinstance(model, str) or not model or model in DEAD_MODELS:
        return False
    if provider == "openrouter":
        return len(model) > 5 and model.endswith(":free") and not any(c.isspace() for c in model)
    return model in FREE_MODELS.get(provider, ())


def provider_allowed(cfg, provider, model=""):
    """Режим без платного резерва пользуется таблицей классов программы.
    У конкретной учётной записи провайдера может быть собственный тариф."""
    from .health import TIERS
    if not isinstance(provider, str) or provider not in TIERS or not isinstance(model, str):
        return False
    if provider == "ollama":
        return not model or local_name(model)
    if local_only(cfg):
        return False
    return paid_allowed(cfg) or (TIERS[provider] == 0 and (not model or free_model(provider, model)))


# У опроса и генерации есть собственные ожидания и повторы. Настройки
# проверяем и при входе, и непосредственно перед каждым новым запросом.
_active = ContextVar("ai_access", default=None)


@contextmanager
def model_access(cfg, provider, model=""):
    check_current_policy(cfg, provider, model)
    token = _active.set((cfg, provider, model))
    try:
        yield
    finally:
        _active.reset(token)


def before_send():
    active = _active.get()
    if active:
        check_current_policy(*active)


def check_current_policy(cfg, provider, model):
    """Фоновый процесс мог получить настройки до отключения облака в интерфейсе."""
    if not provider_allowed(cfg, provider, model):
        raise ValueError("Модель исключена текущим режимом обработки.")
    path = getattr(cfg, "policy_path", None)
    if path is not None:
        from ..config import load_config, config_path
        if path != config_path():
            raise ValueError("Изменился каталог настроек. Возобновите задачу.")
        # При неизменных байтах нет необходимости разбирать весь YAML снова
        # для каждого фрагмента. Не удалось прочитать файл — облако закрыто.
        from hashlib import sha256
        signature = getattr(cfg, "policy_signature", None)
        if signature is not None:
            try:
                raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            except OSError as exc:
                raise ValueError("Не удалось проверить режим обработки. Повторите после проверки настроек.") from exc
            if sha256(raw).digest() == signature:
                return
        current = load_config()
        if (not provider_allowed(current, provider, model)
                or (local_only(current) and not local_only(cfg))):
            raise ValueError("Изменился режим обработки. Возобновите задачу с новыми настройками.")


def endpoint(cfg):
    url = urlsplit(cfg.base_url("ollama") or "http://127.0.0.1:11434")
    if (url.scheme != "http" or url.hostname not in ("localhost", "127.0.0.1", "::1")
            or url.username is not None or url.path.strip("/") or url.query or url.fragment):
        raise ValueError("Для локального ИИ нужен адрес Ollama на этом компьютере.")
    host = "[::1]" if url.hostname == "::1" else "127.0.0.1"
    return f"http://{host}:{url.port or 11434}"


def local_name(name):
    return isinstance(name, str) and bool(name) and "cloud" not in name.lower() and "/" not in name and not any(c.isspace() for c in name)


def request(cfg, path, payload=None, timeout=6):
    import requests
    with requests.Session() as session:
        session.trust_env = False
        r = session.request("GET" if payload is None else "POST", endpoint(cfg) + "/api/" + path,
                            json=payload, timeout=timeout, allow_redirects=False)
        if r.status_code != 200:
            raise RuntimeError(f"Ollama на этом компьютере недоступна (код {r.status_code}). Проверьте модель в Сервисе.")
        return r.json()


def probe(cfg):
    from .health import rank_models
    from datetime import datetime
    result = {"checked_at": datetime.now().isoformat(timespec="seconds"), "ok": False}
    try:
        models = [m["name"] for m in request(cfg, "tags").get("models", [])
                  if local_name(m.get("name", "")) and not m.get("remote_host") and not m.get("remote_model")]
        available = []
        for model in rank_models("ollama", models, top=12):
            try:
                meta = request(cfg, "show", {"model": model})
                if (meta and not meta.get("remote_host") and not meta.get("remote_model") and
                        ("capabilities" not in meta or "completion" in meta["capabilities"])):
                    available.append(model)
            except Exception:
                continue
        result.update(host=endpoint(cfg), models=available, ok=bool(available),
                      best_model=(available or [""])[0])
        if not available:
            result["error"] = "В Ollama нет доступной локальной модели для ответов."
    except Exception as exc:
        result["error"] = "Проверьте запуск Ollama на этом компьютере. " + str(exc)[:160]
    return result


def generate(cfg, model, messages, temperature, max_tokens, json_mode):
    if not local_name(model):
        raise ValueError("В локальном режиме выберите установленную модель Ollama без облачного ярлыка.")
    meta = request(cfg, "show", {"model": model})
    if not meta or meta.get("remote_host") or meta.get("remote_model"):
        raise ValueError("Локальная модель не подтверждена. Передача текста запрещена.")
    data = {"model": model, "messages": messages, "stream": False, "think": False,
            "options": {"temperature": temperature, "num_predict": max_tokens, "num_ctx": 8192}}
    if cfg.get("ai.providers.ollama.cpu_only", False):
        data["options"]["num_gpu"] = 0
        data["keep_alive"] = 0
    if json_mode:
        data["format"] = "json"
    out = request(cfg, "chat", data, timeout=600)
    return (out.get("message") or {}).get("content", "") or ""
