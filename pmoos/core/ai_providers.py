"""Единый интерфейс к разным провайдерам ИИ.

Поддержка: deepseek, openai (gpt), gemini, anthropic (claude), mistral, groq,
cerebras, openrouter, cohere, zai (GLM), cloudflare (Workers AI), ollama
(локально) и ollama_cloud (облачные модели ollama.com через локальную Ollama).
Тяжёлые SDK импортируются лениво (внутри функций) — чтобы приложение стартовало
быстро и не падало, если какой-то SDK не установлен.

Возможности:
  * единый chat(...) -> str;
  * chat_json(...) -> dict/list (с JSON-режимом там, где провайдер умеет, и
    устойчивым извлечением JSON в остальных случаях);
  * дисковый кэш ответов (sqlite) — экономит токены при повторных прогонах;
  * batch_chat(...) — параллельные запросы (для десятков замечаний разом).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable, Iterable

from ..config import Config, ENV_KEYS
from ..paths import data_root
from . import freellm
from .json_utils import extract_json

Message = dict[str, str]
_LOCK = threading.Lock()


# --- дисковый кэш ответов ---------------------------------------------------
# Одно переиспользуемое соединение на процесс (оптимизация): раньше каждый
# get/put открывал и закрывал sqlite — под batch_chat (десятки параллельных
# запросов) это лишние connect/close на каждый вызов. WAL + busy_timeout делают
# одно общее соединение безопасным; запись/чтение сериализуем общим _LOCK.
_CACHE_CON: sqlite3.Connection | None = None


def _cache_db() -> sqlite3.Connection:
    global _CACHE_CON
    if _CACHE_CON is None:
        p = data_root() / "llm_cache.sqlite"
        con = sqlite3.connect(str(p), check_same_thread=False)
        try:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA synchronous=NORMAL")
            con.execute("PRAGMA busy_timeout=5000")
        except Exception:  # noqa: BLE001
            pass
        con.execute("CREATE TABLE IF NOT EXISTS cache (k TEXT PRIMARY KEY, v TEXT)")
        _CACHE_CON = con
    return _CACHE_CON


def _cache_key(provider: str, model: str, messages: list[Message], **params) -> str:
    blob = json.dumps(
        {"p": provider, "m": model, "msgs": messages, "params": params},
        ensure_ascii=False, sort_keys=True,
    )
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> str | None:
    try:
        with _LOCK:
            row = _cache_db().execute("SELECT v FROM cache WHERE k=?", (key,)).fetchone()
        return row[0] if row else None
    except Exception:
        return None


def _cache_put(key: str, value: str) -> None:
    try:
        with _LOCK:
            con = _cache_db()
            con.execute("INSERT OR REPLACE INTO cache (k, v) VALUES (?, ?)", (key, value))
            con.commit()
    except Exception:
        pass


class LLMError(RuntimeError):
    pass


def _ovh(base_url: str, model: str, messages: list[Message], temperature: float,
         max_tokens: int) -> str:
    """OVHcloud AI Endpoints (v0.60): БЕЗ ключа и БЕЗ заголовка Authorization —
    даже фиктивный токен даёт 401/403, поэтому не через openai SDK. Лимит —
    2 запроса в минуту на модель (окно общее с проверкой: freellm.ovh_gate).
    Рассуждающим моделям нужен запас токенов, иначе ответ целиком уходит в
    «мысли» и приходит пустым."""
    import time
    import urllib.error
    import urllib.request
    from .health import USER_AGENT
    body = {"model": model, "messages": messages, "temperature": temperature,
            "max_tokens": max(int(max_tokens or 0), freellm.OVH_MIN_MAX_TOKENS),
            **freellm.ovh_payload_extra(model)}
    timeout = float(os.environ.get("PMOOS_LLM_TIMEOUT", "180"))
    data = None
    for attempt in (1, 2):
        if not freellm.ovh_gate(model, max_wait=timeout / 2):
            raise LLMError("OVH: лимит 2 запроса в минуту на модель — очередь слишком длинная")
        req = urllib.request.Request(
            base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
        # Режим мог измениться и во время ожидания свободного окна OVH.
        if getattr(_CALL_INFO, "ovh_guard", None):
            _CALL_INFO.ovh_guard()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            raw = e.read()[:400].decode("utf-8", "replace")
            if e.code == 429 and attempt == 1:
                # Длительная пауза блокирует весь пакет. Дать шанс другой модели.
                delay = max(freellm.retry_after(e.headers, 5.0), 1.0)
                if delay <= 8:
                    time.sleep(delay)
                    continue
            raise LLMError("OVH: " + (freellm.diagnose(e.code, raw, e.headers, "ovh")
                                      or f"HTTP {e.code}")) from e
        except Exception as e:  # noqa: BLE001
            raise LLMError(f"OVH: нет связи ({type(e).__name__})") from e
    text = ((data or {}).get("choices") or [{}])[0].get("message", {}).get("content") or ""
    if not text.strip():
        raise LLMError("OVH: пустой ответ (модель ушла в рассуждения — нужен больший max_tokens)")
    return text


# --- вызовы провайдеров -----------------------------------------------------
def _openai_like(base_url: str, api_key: str, model: str, messages: list[Message],
                 temperature: float, max_tokens: int, json_mode: bool,
                 extra_body: dict | None = None) -> str:
    """DeepSeek и OpenAI используют один и тот же протокол (openai SDK)."""
    try:
        from openai import OpenAI
    except Exception as e:  # pragma: no cover
        raise LLMError("Не установлен пакет openai (pip install openai)") from e
    # ТАЙМАУТ обязателен: без него зависший провайдер вешал генерацию ответов
    # на десятки минут без единого признака жизни (находка аудита)
    client = OpenAI(api_key=api_key, base_url=base_url or None,
                    timeout=float(os.environ.get("PMOOS_LLM_TIMEOUT", "180")),
                    max_retries=1)
    kwargs: dict[str, Any] = {
        "model": model, "messages": messages,
        "temperature": temperature, "max_tokens": max_tokens,
    }
    # ЗАМЕЧАНИЕ ПО GEMINI (замерено v0.34): через OpenAI-совместимый эндпоинт
    # модель «думает» внутри бюджета max_tokens и отдаёт обрывок (12 токенов из
    # 300), а параметры отключения размышлений эндпоинт не принимает (400).
    # Поэтому Gemini НЕ ставим основным (см. QUALITY в core/health.py), а бюджет
    # ему увеличиваем, чтобы хватило и на размышления, и на ответ.
    if "generativelanguage" in (base_url or ""):
        kwargs["max_tokens"] = max(max_tokens, 4096) * 2
    if json_mode:
        kwargs["response_format"] = {"type": "json_object"}
    if extra_body:
        kwargs["extra_body"] = extra_body
    resp = client.chat.completions.create(**kwargs)
    out = resp.choices[0].message.content or ""
    if not out.strip():
        # пустой ответ = модель истратила бюджет на размышления/фильтр
        raise LLMError(f"провайдер вернул пустой ответ (модель {model}); "
                       f"пробуем следующего")
    return out


def _gemini(api_key: str, model: str, messages: list[Message],
            temperature: float, max_tokens: int, json_mode: bool) -> str:
    try:
        import google.generativeai as genai
    except Exception as e:  # pragma: no cover
        raise LLMError("Не установлен google-generativeai") from e
    genai.configure(api_key=api_key)
    sys_txt = "\n".join(m["content"] for m in messages if m["role"] == "system")
    gen_cfg: dict[str, Any] = {"temperature": temperature, "max_output_tokens": max_tokens}
    if json_mode:
        gen_cfg["response_mime_type"] = "application/json"
    gm = genai.GenerativeModel(model, system_instruction=sys_txt or None,
                               generation_config=gen_cfg)
    history = []
    for m in messages:
        if m["role"] == "system":
            continue
        history.append({"role": "user" if m["role"] == "user" else "model",
                        "parts": [m["content"]]})
    resp = gm.generate_content(history)
    return getattr(resp, "text", "") or ""


def _anthropic(api_key: str, model: str, messages: list[Message],
               temperature: float, max_tokens: int, json_mode: bool) -> str:
    try:
        import anthropic
    except Exception as e:  # pragma: no cover
        raise LLMError("Не установлен пакет anthropic") from e
    client = anthropic.Anthropic(api_key=api_key)
    sys_txt = "\n".join(m["content"] for m in messages if m["role"] == "system")
    conv = [{"role": m["role"], "content": m["content"]}
            for m in messages if m["role"] in ("user", "assistant")]
    if json_mode:
        sys_txt = (sys_txt + "\nОтвечай СТРОГО валидным JSON без пояснений.").strip()
    resp = client.messages.create(model=model, system=sys_txt or None,
                                  messages=conv, temperature=temperature,
                                  max_tokens=max_tokens)
    return "".join(getattr(b, "text", "") for b in resp.content) or ""


def _ollama(base_url: str, model: str, messages: list[Message],
            temperature: float, max_tokens: int, json_mode: bool) -> str:
    import requests
    url = (base_url or "http://localhost:11434").rstrip("/") + "/api/chat"
    payload: dict[str, Any] = {
        "model": model, "messages": messages, "stream": False,
        "options": {"temperature": temperature, "num_predict": max_tokens,
                    "num_ctx": 8192},
    }
    if json_mode:
        payload["format"] = "json"
    r = requests.post(url, json=payload, timeout=600)
    r.raise_for_status()
    data = r.json()
    return (data.get("message") or {}).get("content", "") or ""


_SIGNIN = "Ollama на этом компьютере не вошла в аккаунт ollama.com — выполните «ollama signin»"


def _ollama_cloud(base_url: str, model: str, messages: list[Message],
                  temperature: float, max_tokens: int, json_mode: bool) -> str:
    """Облачная модель ollama.com через локальную Ollama (вход в аккаунт делает
    сама Ollama — `ollama signin`). Если ярлык модели ещё не скачан (404) —
    скачиваем его (килобайты) и повторяем."""
    import requests
    base = (base_url or "http://localhost:11434").rstrip("/")
    try:
        return _ollama(base, model, messages, temperature, max_tokens, json_mode)
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", 0)
        if code in (401, 403):
            raise LLMError(_SIGNIN) from e
        if code != 404:
            raise
    r = requests.post(base + "/api/pull", json={"model": model, "stream": False},
                      timeout=120)
    if r.status_code in (401, 403):
        raise LLMError(_SIGNIN)
    r.raise_for_status()
    return _ollama(base, model, messages, temperature, max_tokens, json_mode)


# DeepSeek переименовал модели (июль 2026): API принимает ТОЛЬКО
# deepseek-v4-pro / deepseek-v4-flash. Старые имена из конфига мапим тихо —
# иначе каждый запрос падал бы 400 invalid_request_error («поиск ответов
# висит»), а непрограммисту не понять почему.
_DEEPSEEK_RENAMES = {"deepseek-chat": "deepseek-v4-flash",
                     "deepseek-reasoner": "deepseek-v4-pro"}


# --- публичный API ----------------------------------------------------------
def _chat_once(cfg: Config, messages: list[Message], *, provider: str, role: str,
               model: str | None, temperature: float, max_tokens: int,
               json_mode: bool, use_cache: bool) -> str:
    """Одна попытка вызова конкретного провайдера (без fallback)."""
    model = model or cfg.model_for(provider, role)
    from .local_ai import local_only, local_name
    private = local_only(cfg)
    if private and (provider != "ollama" or not local_name(model)):
        raise LLMError("Разрешён только локальный ИИ. Выберите модель Ollama в Сервисе.")
    from .local_ai import provider_allowed
    if not provider_allowed(cfg, provider, model):
        raise LLMError("Модель исключена текущим режимом обработки. Выберите другую в Сервисе.")
    if provider == "deepseek" and model in _DEEPSEEK_RENAMES:
        new_model = _DEEPSEEK_RENAMES[model]
        print(f"[ai] DeepSeek переименовал модели: {model} → {new_model} "
              f"(обновите выбор в настройках ИИ)", flush=True)
        model = new_model
    want_json = json_mode       # просили JSON, даже если провайдер без json-режима
    json_mode = json_mode and cfg.supports_json_mode(provider)
    if not model:
        raise LLMError(f"Не задана модель для провайдера '{provider}' (роль '{role}')")
    if not cfg.has_key(provider):
        envs = ", ".join(ENV_KEYS.get(provider, ()))
        raise LLMError(
            f"Нет ключа API для провайдера '{provider}'. "
            f"Задайте переменную окружения ({envs}) в .env или в настройках ИИ."
        )

    key = _cache_key(provider, model, messages, t=temperature, mt=max_tokens, j=json_mode)
    _CALL_INFO.info = {"provider": provider, "model": model}   # v0.62, D-16: кто отвечает на самом деле
    if use_cache:
        cached = _cache_get(key)
        if cached is not None:
            return cached

    from .local_ai import check_current_policy
    try:
        check_current_policy(cfg, provider, model)
    except ValueError as exc:
        raise LLMError(str(exc)) from exc
    api_key = cfg.api_key(provider)
    base = cfg.base_url(provider)
    if provider == "gemini":
        # ВСЕГДА через OpenAI-совместимый эндпоинт Google: пакет
        # google-generativeai снят с поддержки и ломается на пустом ответе
        # («response.text quick accessor…»). base из СТАРОГО config.yaml мог
        # остаться пустым — не полагаемся на него (v0.34).
        if not base or "generativelanguage" not in base:
            base = "https://generativelanguage.googleapis.com/v1beta/openai"
    if provider == "cloudflare":
        from .health import cloudflare_base
        base, api_key = cloudflare_base(api_key)
        if not base:
            raise LLMError("Cloudflare: не задан ID аккаунта (CLOUDFLARE_ACCOUNT_ID "
                           "или ключ вида «ID_аккаунта:токен»)")
    if provider in ("deepseek", "openai", "kimi", "mistral", "gemini",
                    "groq", "cerebras", "openrouter", "cohere", "zai", "cloudflare"):
        # у GLM «размышления» включены по умолчанию — выключаем: 2,7 с вместо
        # 11,4 с при том же качестве (замер в ЭКО.DOC 10.09.2026)
        extra = {"thinking": {"type": "disabled"}} if provider == "zai" else None
        out = _openai_like(base, api_key, model, messages, temperature, max_tokens,
                           json_mode, extra_body=extra)
    elif provider == "gemini_sdk_legacy":  # прежний путь через SDK — не используется
        out = _gemini(api_key, model, messages, temperature, max_tokens, json_mode)
    elif provider == "anthropic":
        out = _anthropic(api_key, model, messages, temperature, max_tokens, json_mode)
    elif provider == "ollama" and private:
        from .local_ai import generate
        out = generate(cfg, model, messages, temperature, max_tokens, json_mode)
    elif provider == "ollama":
        out = _ollama(base, model, messages, temperature, max_tokens, json_mode)
    elif provider == "ollama_cloud":
        out = _ollama_cloud(base, model, messages, temperature, max_tokens, json_mode)
    elif provider == "ovh":
        _CALL_INFO.ovh_guard = lambda: check_current_policy(cfg, provider, model)
        try:
            out = _ovh(base or freellm.OVH_BASE, model, messages, temperature, max_tokens)
        finally:
            _CALL_INFO.ovh_guard = None
    else:
        raise LLMError(f"Неизвестный провайдер: {provider}")

    if want_json and out:
        # Llama/Mistral/Gemini любят оборачивать JSON в ```json … ``` — снимаем
        out = freellm.strip_json_fence(out)
    # v0.62, D-16: неразбираемый ответ на JSON-запрос в кэш не кладётся — повтор снова спросит ИИ, а не отдаст ту же заглушку
    if use_cache and out and not (want_json and not _json_parses(out)):
        _cache_put(key, out)
    return out


def chat(cfg: Config, messages: list[Message], *, module: str | None = None,
         role: str = "answer", provider: str | None = None, model: str | None = None,
         temperature: float | None = None, max_tokens: int | None = None,
         json_mode: bool = False, use_cache: bool | None = None) -> str:
    """Главная точка вызова ИИ. Провайдер/модель определяются автоматически
    под модуль (model_for/resolve_provider), если не заданы явно.

    Fallback-цепочка (v0.21): если основной провайдер упал (сеть/лимиты/API),
    ОДИН повтор через резервный из ai.fallback_provider (пусто = выключено).
    Модель резервного берётся его же настройкой той же роли. Явно заданный
    аргументом provider тоже страхуется (fallback — не для случая «нет ключа
    у самого fallback» и не когда fallback совпадает с основным)."""
    from .local_ai import local_only
    provider = provider or cfg.resolve_provider(module)
    if local_only(cfg) and provider != "ollama":
        raise LLMError("Облачные запросы отключены. Выберите Ollama в Сервисе.")
    # ДОП. ЗАДАНИЕ ПОЛЬЗОВАТЕЛЯ для этого модуля (ТЗ 27.07: «окно в каждом
    # разделе для доп. задания ИИ — переформатируй так-то, добавь то-то»).
    # Через module4 также идут поиск, проверка и генерация разделов.
    # Задание для ответов теперь добавляет блок 1 по конкретному объекту.
    if module and module != "module4":
        extra = str(cfg.get(f"ai.modules.{module}.instruction", "") or "").strip()
        if extra:
            messages = list(messages)
            sys_i = next((i for i, m in enumerate(messages)
                          if m.get("role") == "system"), None)
            add = f"\n\nДОПОЛНИТЕЛЬНОЕ УКАЗАНИЕ ПОЛЬЗОВАТЕЛЯ (соблюдай строго):\n{extra}"
            if sys_i is None:
                messages.insert(0, {"role": "system", "content": add.strip()})
            else:
                messages[sys_i] = {**messages[sys_i],
                                   "content": messages[sys_i].get("content", "") + add}
    temperature = cfg.get("ai.temperature", 0.1) if temperature is None else temperature
    max_tokens = cfg.get("ai.max_tokens", 4096) if max_tokens is None else max_tokens
    use_cache = cfg.get("ai.use_cache", True) if use_cache is None else use_cache

    _CALL_INFO.info = None
    try:
        return _chat_once(cfg, messages, provider=provider, role=role, model=model,
                          temperature=temperature, max_tokens=max_tokens,
                          json_mode=json_mode, use_cache=use_cache)
    except Exception as e:  # noqa: BLE001
        if local_only(cfg):
            raise LLMError(f"Локальный ИИ не ответил. Облачный повтор отключён. {str(e)[:160]}") from e
        # ЦЕПОЧКА ЗАПАСНЫХ (v0.34): раньше был ОДИН резервный из конфига — если
        # у основного кончился лимит/умер ключ, все 75 ответов падали (реальный
        # случай: 401 у DeepSeek → пустые ответы). Теперь идём по проверенным
        # провайдерам в порядке ранжирования: локальные → бесплатные → платные.
        chain: list[str] = []
        fb = str(cfg.get("ai.fallback_provider", "") or "").strip()
        from .local_ai import provider_allowed
        if fb and provider_allowed(cfg, fb):
            chain.append(fb)
        try:
            from .health import fallback_order
            chain += fallback_order(cfg)
        except Exception:  # noqa: BLE001
            pass
        seen = {provider}
        first_err = e          # причина падения ОСНОВНОГО провайдера — важнее
        last_err = e
        # ПРОВЕРЕННАЯ МОДЕЛЬ ИЗ HEALTH (06.09.2026): у запасного провайдера в
        # конфиге могла остаться устаревшая модель (openrouter: free-слаг снят →
        # 404), хотя проверка знает рабочую (minimax). Пробуем свою модель роли,
        # затем best_model из health — иначе вся цепочка «падала» впустую.
        try:
            from .health import read_health
            _health = read_health() or {}
        except Exception:  # noqa: BLE001
            _health = {}

        def _models_for(p: str) -> list[str | None]:
            out: list[str | None] = [None] if p != provider else []
            bm = str((_health.get(p) or {}).get("best_model") or "").strip()
            if bm and bm != cfg.model_for(p, role) and bm != (model or ""):
                out.append(bm)
            if p == "ovh" and "лимит" in str(first_err).lower():
                # Список получен с сервера при опросе. При квоте допустим один
                # другой кандидат того же сервиса до перехода к резерву.
                current = model or cfg.model_for(p, role)
                known = (_health.get(p) or {}).get("models") or []
                extra = next((name for name in known if name in freellm.OVH_MODELS
                              and name != current and name not in out), "")
                if extra and len(out) < 2:
                    out.append(extra)
            return out

        for fbp in dict.fromkeys([provider] + list(chain)):
            alts = _models_for(fbp)
            if not alts or (fbp != provider and (
                    fbp in seen or not (cfg.has_key(fbp) or fbp == "ollama"))):
                continue
            seen.add(fbp)
            for alt in alts:
                if not provider_allowed(cfg, fbp, alt or cfg.model_for(fbp, role)):
                    continue
                # v0.62, D-16: причина основного — его ошибка (раньше печаталась ошибка предыдущего запасного)
                print(f"[ai] провайдер '{provider}' недоступен ({first_err}) — "
                      f"повтор через '{fbp}'" + (f" ({alt})" if alt else "")
                      + (f"; предыдущий запасной: {last_err}" if last_err is not first_err else ""), flush=True)
                try:
                    # модель основного к резервному неприменима — берёт свою (role)
                    out = _chat_once(cfg, messages, provider=fbp, role=role, model=alt,
                                     temperature=temperature, max_tokens=max_tokens,
                                     json_mode=json_mode, use_cache=use_cache)
                except Exception as e2:  # noqa: BLE001
                    last_err = e2
                    continue
                if fbp == provider and alt and not model:
                    # проверенная модель сработала у ОСНОВНОГО провайдера —
                    # запоминаем в конфиге, чтобы не ловить 404 на каждом вызове
                    try:
                        _key = f"ai.providers.{provider}.{role}"
                        _old = cfg.get(_key)
                        cfg.set(_key, alt)
                        # v0.63, D-16: в файл — поверх СВЕЖЕГО config.yaml и только если эту модель не сменили в
                        # СЕРВИСЕ. Раньше фоновый процесс записывал всю свою копию настроек часовой давности и молча
                        # затирал то, что пользователь изменил за время работы (раздел, провайдер, модели)
                        from ..config import load_config as _load_config
                        _fresh = _load_config()
                        # круг 2 (R-D63-03): файл в этот миг не прочитался — в _fresh настройки по умолчанию; не
                        # записывать (save() сам откажет), находка останется в памяти этого процесса
                        if _fresh.unread:
                            print(f"[ai] модель роли {role} у '{provider}': {alt} — в config.yaml не записана "
                                  f"(файл сейчас не читается: {_fresh.unread})", flush=True)
                        elif _fresh.get(_key) == _old:
                            _fresh.set(_key, alt)
                            _fresh.save()
                            print(f"[ai] модель роли {role} у '{provider}' обновлена: {alt}",
                                  flush=True)
                    except Exception as _e:  # noqa: BLE001
                        print(f"[ai] модель роли {role} у '{provider}': {alt} — в config.yaml не записана ({_e})",
                              flush=True)
                # v0.62, D-16: ответил запасной — это видно в ответе (ai_model, ai_fallback)
                _CALL_INFO.info = dict(last_call_info(), fallback=True, primary=provider,
                                       reason=str(first_err)[:200])
                return out
        # в сообщении СНАЧАЛА причина основного провайдера (аудит: раньше
        # пользователь видел только ошибку последнего запасного)
        raise LLMError(f"{provider}: {first_err} | последний запасной: {last_err}")


def chat_json(cfg: Config, messages: list[Message], *, expect: str = "auto", **kw) -> Any:
    """Вызов ИИ с разбором JSON. Сначала пробуем JSON-режим, затем устойчивый
    парсер. Это и есть лечение «не удалось извлечь сбалансированный JSON».

    Если распарсить не удалось — ОДИН повтор с жёстким требованием «верни ТОЛЬКО
    JSON» (без кэша, чтобы не закрепить плохой ответ). Повтор включается
    ai.json_repair_retry (по умолчанию True)."""
    txt = chat(cfg, messages, json_mode=True, **kw)
    try:
        return extract_json(txt, expect=expect)
    except Exception:
        if not cfg.get("ai.json_repair_retry", True):
            raise
        schema_hint = {"object": "JSON-объект", "array": "JSON-массив"}.get(expect, "валидный JSON")
        retry_msgs = list(messages)
        # Эхо прошлого ответа добавляем ТОЛЬКО если последняя роль не assistant —
        # иначе у anthropic/gemini получилось бы два assistant подряд (ошибка
        # чередования ролей). Текущие вызывающие заканчиваются на user.
        last_role = next((m.get("role") for m in reversed(retry_msgs) if m.get("content")), None)
        if last_role != "assistant":
            retry_msgs.append({"role": "assistant", "content": (txt or "")[:2000]})
        retry_msgs.append({"role": "user", "content": (
            f"Твой предыдущий ответ не распарсился как {schema_hint}. "
            f"Верни ТОЛЬКО {schema_hint} по требуемой схеме — без markdown, "
            f"без ```-ограждений и без каких-либо пояснений.")})
        kw2 = dict(kw)
        kw2["use_cache"] = False  # не кэшируем повторный запрос
        txt2 = chat(cfg, retry_msgs, json_mode=True, **kw2)
        return extract_json(txt2, expect=expect)


def batch_chat(cfg: Config, jobs: Iterable[list[Message]], *, processor: Callable[[str], Any] | None = None,
               **kw) -> list[Any]:
    """Параллельные запросы к ИИ (для десятков замечаний). Возвращает список
    результатов В ТОМ ЖЕ ПОРЯДКЕ, что и входные задания."""
    jobs = list(jobs)
    workers = max(1, int(cfg.get("ai.concurrency", 4)))
    # бесплатный ollama.com пускает 1 запрос одновременно — облако по очереди
    # OVH — 2 запроса/мин на модель (очередь держит freellm.ovh_gate)
    if (kw.get("provider") or cfg.resolve_provider(kw.get("module"))) in ("ollama_cloud", "ovh"):
        workers = 1
    results: list[Any] = [None] * len(jobs)

    def _run(idx: int, msgs: list[Message]):
        try:
            txt = chat(cfg, msgs, **kw)
            return idx, (processor(txt) if processor else txt), None, last_call_info()
        except Exception as e:  # noqa: BLE001
            return idx, None, str(e), {}

    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_run, i, j) for i, j in enumerate(jobs)]
        for f in as_completed(futs):
            idx, val, err, info = f.result()
            results[idx] = {"ok": err is None, "result": val, "error": err}
            if info:
                results[idx]["ai"] = info           # v0.62, D-16: провайдер и модель, фактически ответившие
    return results


# ─────────── v0.62, D-16: кто фактически ответил; неразбираемый ответ — не в кэш ───────────
_CALL_INFO = threading.local()


def last_call_info() -> dict:
    """Провайдер и модель последнего удачного вызова chat() в ЭТОМ потоке: {provider, model[, fallback, primary,
    reason]} — fallback=True, если ответил запасной (основной недоступен: reason)."""
    return dict(getattr(_CALL_INFO, "info", None) or {})


def _json_parses(text: str) -> bool:
    try:
        extract_json(text, expect="auto")
        return True
    except Exception:  # noqa: BLE001
        return False
