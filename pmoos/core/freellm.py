"""freellm — общий справочник бесплатных ИИ-API для STR.RAG и ЭКО.DOC.

Один файл, только стандартная библиотека, НИКАКОЙ сети при импорте. Здесь то,
что у двух программ должно быть ОДИНАКОВЫМ:
  • какие провайдеры и модели бесплатны и в каком порядке их пробовать;
  • как по ответу сервера понять ПРИЧИНУ отказа (diagnose);
  • новый провайдер OVHcloud (без ключа, 2 запроса в минуту на модель);
  • автозапуск Ollama, очистка JSON от ```-обёртки, окно лимита запросов.

Сетевая часть (HTTP, прокси, повторы) остаётся в программах — у ЭКО.DOC она
своя, с обходом мёртвого прокси.

ИСТОЧНИК ПРАВДЫ — этот файл в папке C:\\Users\\veter\\freellm. В программы он
копируется скриптом sync.py (ecodoc/ai/freellm.py и pmoos/core/freellm.py); тест
в каждой программе сверяет копию с оригиналом по хэшу. Правки — только здесь.

Данные сверены 15.11.2026 живыми запросами. Бесплатные тарифы меняются быстро:
при расхождении поправить здесь, прогнать тесты, запустить sync.py.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Iterable

VERSION = "1.1.0"

# ── провайдеры без ключа ─────────────────────────────────────────────────────
# ollama / lmstudio — локально; ollama_cloud — облако через локальную Ollama
# (в аккаунт входит сама Ollama); ovh — внешний сервис без регистрации.
KEYLESS = frozenset({"ollama", "lmstudio", "ollama_cloud", "ovh"})
# keyless, но данные уходят во внешнее облако (в отличие от локальных)
KEYLESS_CLOUD = frozenset({"ollama_cloud", "ovh"})

# ── OVHcloud AI Endpoints ────────────────────────────────────────────────────
# Анонимный режим: ни ключа, ни почты, ни карты. Официальный лимит: 2 запроса в
# минуту на IP и НА КАЖДУЮ МОДЕЛЬ (с ключом аккаунта — 400, но он платный).
# Данные (по заявлению OVH): хостинг в ЕС, не хранятся и не идут на обучение.
# Заголовок Authorization слать НЕЛЬЗЯ: даже фиктивный токен даёт 401/403.
OVH_BASE = "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1"
OVH_RPM = 2
OVH_WINDOW = 60.0
# замер 15.11.2026 (русский акт → JSON, 6 полей): gpt-oss-120b 6/6 за 1,9 с
# (документ 26,5 тыс. токенов — факт найден за 4,4 с); Qwen3.8-27B 6/6 за 12 с;
# Llama 3.3 70B и Mistral Small 3.2 отвечают за ~1 с, но JSON в ```-обёртке.
# Qwen3.5-397B рассуждает дольше 30 с и без большого max_tokens отдаёт пустоту —
# в список НЕ входит.
OVH_MODELS = ("gpt-oss-120b", "Qwen3.8-27B", "Meta-Llama-3_3-70B-Instruct",
              "Mistral-Small-3.2-24B-Instruct-2506", "gpt-oss-20b")
# рассуждающие модели: дать запас токенов, иначе ответ целиком уходит в «мысли»
OVH_MIN_MAX_TOKENS = 1500
# повтор после пустого ответа рассуждающей модели (0 знаков, finish_reason
# length): тот же запрос с этим запасом max_tokens (ЭКО.DOC, providers.OvhProvider)
OVH_RETRY_MAX_TOKENS = 16384
# у gpt-oss «размышления» можно урезать — иначе ответ 4 с вместо 2 с
OVH_EXTRA = {"gpt-oss-120b": {"reasoning_effort": "low"},
             "gpt-oss-20b": {"reasoning_effort": "low"}}

# модели, чей лимит считается НА МОДЕЛЬ, а не на весь ключ/IP
PER_MODEL_LIMIT = frozenset({"ovh"})

# ── Gemini ───────────────────────────────────────────────────────────────────
GEMINI_OPENAI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"

# ── рекомендуемые бесплатные модели по порядку (замер 15.11.2026) ────────────
# Первая — по умолчанию. Идентификаторы точные, как в API провайдера.
FREE_MODELS: dict[str, tuple[str, ...]] = {
    # gemini-flash-latest 15.11 зависает >30 с, gemini-2.5-flash — 404 («no
    # longer available to new users»), pro — платно; gemma-4 отвечает 500.
    # 3.5-flash-lite: JSON целиком за 2 с даже при max_tokens=300;
    # 3.5-flash «думает» внутри лимита и обрывает ответ (нужен запас токенов).
    "gemini": ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"),
    # :free у OpenRouter меняются каждую неделю; nemotron-3-super:free снят
    # (404 «unavailable for free»). Суточный лимит 50 запросов на все :free
    # (1000 после пополнения на $10) — список живых брать из /models.
    "openrouter": ("nvidia/nemotron-3-ultra-550b-a55b:free",
                   "nvidia/nemotron-3.5-super-vl:free",
                   "google/gemma-4-31b-it:free",
                   "inclusionai/ling-3.2-flash:free",
                   "nvidia/nemotron-3.5-lightning:free"),
    "ovh": OVH_MODELS,
    "groq": ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b"),
    # на бесплатном тарифе Mistral: ministral-14b/8b/3b и codestral
    "mistral": ("ministral-14b-latest", "ministral-8b-latest", "codestral-latest",
                "ministral-3b-latest"),
    "cohere": ("command-a-03-2025", "command-a-plus-05-2026"),
    "zai": ("glm-4.7-flash", "glm-4.5-flash"),
    "cloudflare": ("@cf/openai/gpt-oss-120b", "@cf/meta/llama-3.3-70b-instruct-fp8-fast"),
    "ollama_cloud": ("gpt-oss:120b-cloud", "gemma4:31b-cloud", "nemotron-3-super:cloud",
                     "nemotron-3-nano:30b-cloud"),
}

# модели, снятые с бесплатного доступа (проверено живым запросом) — не предлагать
DEAD_MODELS = frozenset({
    "nvidia/nemotron-3-super-120b-a12b:free",   # 404 «unavailable for free»
    "gemini-pro-latest", "gemini-2.5-pro",      # платные
})

# что НЕ брать в кандидаты у провайдера (регэксп по имени модели)
EXCLUDE: dict[str, str] = {
    "gemini": r"(-pro|pro-|tts|image|live|audio|robotics|customtools|embedding|"
              r"computer-use|deep-research|omni|aqa|veo|imagen|gemma|-latest$)",
    # large/medium/small — 0 запросов/мин на бесплатном тарифе (проверено 10.09)
    "mistral": r"(mistral-(large|medium|small)|magistral|pixtral|devstral|voxtral|"
               r"labs-|ocr|moderation)",
}

# НЕ чат-модели: эмбеддеры/реранкеры/картинки/аудио
NOT_CHAT = re.compile(
    r"(bge|embed|rerank|whisper|tts|audio|image|vision-only|dall|sora|veo|imagen|"
    r"moderation|guard|nomic|minilm|clip|stable-diffusion|orpheus|nvr-)", re.I)

LABELS = {
    "ovh": "OVHcloud (облако ЕС, бесплатно без ключа; 2 запроса/мин на модель)",
}


def rank(provider: str, models: Iterable[str], top: int = 4,
         patterns: Iterable[str] | None = None) -> list[str]:
    """Кандидаты по убыванию предпочтения (для проверки живой генерацией).

    Порядок: точный список FREE_MODELS → регэкспы программы (patterns) → остальное.
    Из выдачи убираются не-чат модели, снятые модели и EXCLUDE провайдера."""
    ex = re.compile(EXCLUDE[provider], re.I) if provider in EXCLUDE else None
    pool = [m for m in models or []
            if m and not NOT_CHAT.search(m) and m not in DEAD_MODELS
            and not (ex and ex.search(m))]
    low = {m.lower(): m for m in pool}
    out: list[str] = []

    def add(m: str) -> bool:
        if m not in out:
            out.append(m)
        return len(out) >= top

    for want in FREE_MODELS.get(provider, ()):
        if want.lower() in low and add(low[want.lower()]):
            return out
    for pat in patterns or ():
        rx = re.compile(pat, re.I)
        for m in sorted((x for x in pool if rx.search(x)), key=len):
            if add(m):
                return out
    for m in pool:
        if add(m):
            break
    return out


# ── причина отказа ───────────────────────────────────────────────────────────
_DAILY = re.compile(r"(free-models-per-day|daily free allocation|requestsperday|"
                    r"per ?day|daily limit|daily quota|code\"?:\s*4006)", re.I)
# модели с суточным лимитом: сброс в 00:00 UTC = 03:00 по Москве
_UTC_MIDNIGHT = {"openrouter", "cloudflare"}


def _hget(headers: Any, name: str) -> str:
    try:
        for k, v in (headers or {}).items():
            if str(k).lower() == name:
                return str(v)
    except Exception:  # noqa: BLE001
        pass
    return ""


def diagnose(code: int, text: str, headers: Any = None, provider: str = "") -> str:
    """Человеческая причина отказа по HTTP-коду, телу ответа и заголовкам.

    '' — ничего конкретного не распознано (тогда программа берёт свою фразу по
    коду). Порядок проверок важен: регион и подпись клиента проверяются ДО
    кодов — их легко спутать с «неверным ключом»."""
    err = text or ""
    low = err.lower()
    # прокси программы не отвечает, и напрямую сервер тоже (фразу собирает сеть ЭКО.DOC)
    m = re.search(r"((?:системный прокси|прокси из переменных окружения) \S+ не отвечает, "
                  r"напрямую сервер тоже недоступен: проверьте VPN)", err)
    if m:
        return m.group(1)
    if ("location is not supported" in low or "unsupported_country" in low
            or "security policy" in low or "error code: 1009" in low
            or (code == 403 and '"forbidden"' in low)):
        return "заблокировано по региону (нужен VPN)"
    # 1010 — Cloudflare отбил ПОДПИСЬ клиента (Python-urllib), а не страну
    if code == 403 and "1010" in err:
        return "Cloudflare отклонил запрос (1010, подпись клиента)"
    if "ollama signin" in low:
        return "Ollama не вошла в аккаунт ollama.com (ollama signin)"
    if "expired" in low:
        return "срок ключа истёк"
    if provider == "ollama_cloud" and (code == 402 or "usage credits" in low):
        # 15.11.2026: облако ollama.com просит кредиты или подписку
        return "Ollama Cloud: нужны кредиты или подписка (ollama.com/plans) — бесплатный объём закончился"
    if code == 402 or "payment required" in low:
        return "нужна оплата (бесплатный доступ закрыт)"
    # Cohere: пробный ключ — 1000 запросов В МЕСЯЦ; это не «подождите минуту»
    if "calls / month" in low or "per month" in low or "monthly" in low:
        return "месячный лимит исчерпан (пробный ключ — 1000 запросов в месяц)"
    # Mistral: модель не входит в бесплатный тариф — 429 с лимитом «0 запросов/мин»
    if ("лимит тарифа: 0" in low
            or (code == 429 and _hget(headers, "x-ratelimit-limit-req-minute") == "0")):
        return "модель не входит в бесплатный тариф (лимит 0 запросов/мин)"
    if "tier_not_allowed" in low or "not available in your subscription" in low:
        return "модель недоступна на вашем тарифе"
    # Cloudflare: токен действующий, но без прав на Workers AI
    if "authentication error" in low and "10000" in err:
        return "у токена нет прав Workers AI (Cloudflare)"
    # модель снята: «no longer available to new users», «unavailable for free»
    if (code in (400, 404) and ("no longer available" in low
                                or "unavailable for free" in low
                                or "is not found for api version" in low)):
        return "модель снята или недоступна этому ключу"
    if _DAILY.search(low) or (code == 429 and "daily" in low):
        when = ("до 03:00 по Москве (сброс в 00:00 UTC)" if provider in _UTC_MIDNIGHT
                else "сброс раз в сутки")
        return f"суточный лимит исчерпан — {when}"
    if "overloaded" in low or "temporarily overloaded" in low:
        return "сервис перегружен (бесплатный тариф) — позже заработает"
    if (code == 429 or "rate limit" in low or "quota" in low
            or "usage limit" in low or "too large" in low):
        return "лимит или квота исчерпана"
    if code in (401, 403):
        return "ключ не действует"
    if code == 400 and ("credit" in low or "balance" in low or "billing" in low
                        or "insufficient" in low):
        return "недостаточно средств"
    if code == 404:
        return "модель недоступна"
    if code == 400:
        return "запрос отклонён (ключ или модель)"
    return ""


# ── разное ───────────────────────────────────────────────────────────────────
def strip_json_fence(text: str) -> str:
    """Снять ```json … ``` с ответа модели (Llama, Mistral, Gemini любят оборачивать)."""
    t = (text or "").strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\s*\n?(.*?)\n?```\s*$", t, re.S)
    return m.group(1).strip() if m else t


def retry_after(headers: Any, default: float = 0.0, cap: float = 70.0) -> float:
    """Сколько секунд просит подождать сервер (заголовок retry-after), не больше cap."""
    v = _hget(headers, "retry-after")
    try:
        return max(0.0, min(cap, float(v)))
    except (TypeError, ValueError):
        return default


class RateGate:
    """Скользящее окно «не больше N запросов за T секунд» на ключ (модель).

    acquire() ждёт, пока в окне появится место (не дольше max_wait секунд) и
    возвращает True; если ждать пришлось бы дольше — False, запрос не занят."""

    def __init__(self, clock=time.monotonic, sleep=time.sleep):
        self._log: dict[str, list[float]] = {}
        self._lock = threading.Lock()
        self._clock, self._sleep = clock, sleep

    def acquire(self, key: str, limit: int, window: float = 60.0,
                max_wait: float = 75.0) -> bool:
        if limit <= 0:
            return True
        waited = 0.0
        while True:
            with self._lock:
                now = self._clock()
                log = [t for t in self._log.get(key, []) if t > now - window]
                if len(log) < limit:
                    log.append(now)
                    self._log[key] = log
                    return True
                self._log[key] = log
                need = log[0] + window - now + 0.05
            if waited + need > max_wait:
                return False
            self._sleep(need)
            waited += need


GATE = RateGate()


def ovh_gate(model: str, max_wait: float = 75.0) -> bool:
    """Занять место в окне OVH для модели (2 запроса в минуту на модель)."""
    return GATE.acquire(f"ovh/{model}", OVH_RPM, OVH_WINDOW, max_wait)


def ovh_payload_extra(model: str, max_tokens: int = 0) -> dict:
    """Доп. поля запроса к OVH: урезанные размышления и запас токенов."""
    extra = dict(OVH_EXTRA.get(model, {}))
    if max_tokens and max_tokens < OVH_MIN_MAX_TOKENS:
        extra["max_tokens"] = OVH_MIN_MAX_TOKENS
    return extra


# ── Ollama: поднять сервер, если он установлен, но не запущен ────────────────
_OLLAMA_TRIED = [0.0]


def _ollama_up(base: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(base.rstrip("/") + "/api/tags", timeout=timeout):
            return True
    except Exception:  # noqa: BLE001
        return False


def find_ollama_exe() -> str:
    p = shutil.which("ollama")
    if p:
        return p
    for env in ("LOCALAPPDATA", "ProgramFiles"):
        base = os.environ.get(env, "")
        for rel in ("Programs\\Ollama\\ollama.exe", "Ollama\\ollama.exe"):
            c = os.path.join(base, rel) if base else ""
            if c and os.path.isfile(c):
                return c
    return ""


def ensure_ollama(base: str = "http://localhost:11434", wait: float = 10.0) -> bool:
    """Ollama отвечает? Если нет, но она установлена и адрес локальный — запустить
    `ollama serve` без окна и подождать до `wait` секунд. Не чаще раза в 10 минут.

    Не запускает ничего под pytest и при FREELLM_NO_AUTOSTART=1."""
    if _ollama_up(base):
        return True
    if os.environ.get("FREELLM_NO_AUTOSTART") or "PYTEST_CURRENT_TEST" in os.environ:
        return False
    host = re.sub(r"^https?://", "", base).split("/")[0].split(":")[0].lower()
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False
    now = time.time()
    if now - _OLLAMA_TRIED[0] < 600:
        return False
    _OLLAMA_TRIED[0] = now
    exe = find_ollama_exe()
    if not exe:
        return False
    kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL}
    if sys.platform == "win32":
        kw["creationflags"] = 0x00000008 | 0x08000000   # DETACHED | NO_WINDOW
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen([exe, "serve"], **kw)
    except Exception:  # noqa: BLE001
        return False
    end = time.time() + wait
    while time.time() < end:
        if _ollama_up(base, 1.5):
            return True
        time.sleep(0.5)
    return False


def ollama_model_ok(base: str, model: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Можно ли использовать модель локальной Ollama: есть ли её файл весов.

    /api/show читает метаданные GGUF и НЕ грузит модель в память (в отличие от
    генерации, где холодная модель грузится десятки секунд). 15.11.2026: в
    папке .ollama/models/blobs осталось 738 КБ — веса удалили, а названия моделей
    остались в списке; проверка «Ollama отвечает, модель есть» врала, а
    генерация падала «model not found». Облачные ярлыки (…-cloud, …:cloud) весов
    не имеют — для них True без запроса. → (ок, причина)."""
    m = (model or "").lower()
    if m.endswith("-cloud") or m.endswith(":cloud"):
        return True, ""
    try:
        req = urllib.request.Request(
            base.rstrip("/") + "/api/show",
            data=json.dumps({"model": model}).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout):
            return True, ""
    except urllib.error.HTTPError as e:
        try:
            body = e.read()[:300].decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            body = ""
        low = body.lower()
        if "no such file" in low or "cannot find" in low or "gguf" in low or "not found" in low:
            return False, (f"модель «{model}» есть в списке Ollama, но файла весов нет "
                           f"(удалён?) — выполните: ollama pull {model}")
        return False, f"Ollama не отдала модель «{model}» (HTTP {e.code})"
    except Exception as e:  # noqa: BLE001
        return False, f"Ollama не отвечает ({type(e).__name__})"


def models_from(payload: Any) -> list[str]:
    """Список id моделей из ответа /models (OpenAI-стиль или Ollama)."""
    if isinstance(payload, dict):
        for key in ("data", "models"):
            items = payload.get(key)
            if isinstance(items, list):
                out = []
                for m in items:
                    out.append(str(m.get("id") or m.get("name") or "") if isinstance(m, dict)
                               else str(m))
                return [x for x in out if x]
    return []


if __name__ == "__main__":      # быстрый просмотр: python freellm.py
    print(f"freellm {VERSION}")
    for p, ms in FREE_MODELS.items():
        print(f"  {p:13} {', '.join(ms)}")
    print(json.dumps({"ovh": {"base": OVH_BASE, "rpm_per_model": OVH_RPM}}, ensure_ascii=False))
