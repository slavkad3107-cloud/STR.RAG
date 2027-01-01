"""Конфигурация системы + ключи ИИ + маршрутизация моделей.

Здесь исправлены два замечания пользователя:
  1. «опять не видит ключ апи» / «перепроверь, в старом приложении не брался
      ключ из .env» — теперь .env ГАРАНТИРОВАННО загружается (load_dotenv),
      а ключ берётся в порядке: явный аргумент -> config.yaml(если непустой)
      -> переменная окружения (.env). Пустые строки трактуются как «нет ключа».
  2. «при выборе провайдера должна меняться автоматически модель в разных
      модулях» — функция model_for(provider, role) и resolve(module) дают
      готовую пару (провайдер, модель) для каждого модуля.
"""
from __future__ import annotations

import os
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from typing import Any

import yaml

from .paths import APP_ROOT, data_root, models_dir
from .core.model_cache import cache_dir

# --- загрузка .env (ключевой фикс) -----------------------------------------
try:
    from dotenv import load_dotenv, set_key, find_dotenv
except Exception:  # pragma: no cover
    load_dotenv = set_key = find_dotenv = None  # type: ignore


def _load_env() -> None:
    """Грузим .env из нескольких мест. data_dir/.env имеет приоритет над
    app/.env (override=True), чтобы пользовательские ключи всегда побеждали."""
    if load_dotenv is None:
        return
    # Адрес профиля и ограничения запуска задаёт текущая установка.
    # Файл доступа из другой копии не должен переключать эти параметры.
    protected = ("PMOOS_DATA_DIR","STRRAG_REVIEW_PROJECT","STRRAG_REVIEW_MANIFEST","STRRAG_LOCAL_ONLY",
                 "USERPROFILE","HOME","HOMEDRIVE","HOMEPATH","OneDrive","OneDriveConsumer","OneDriveCommercial",
                 "COMPUTERNAME","HF_HUB_OFFLINE","TRANSFORMERS_OFFLINE","STRRAG_RELEASES_DIR")
    profile=data_root()
    before={k:os.environ.get(k) for k in protected}
    try:
        for p in (APP_ROOT / ".env", Path.cwd() / ".env"):
            if p.exists():
                load_dotenv(p, override=False)
        user_env = profile / ".env"
        if user_env.exists():
            load_dotenv(user_env, override=True)
    finally:
        for k,value in before.items():
            if value is None:
                os.environ.pop(k,None)
            else:
                os.environ[k]=value


_load_env()

# Кэш моделей HuggingFace кладём в каталог данных, а не в профиль пользователя,
# чтобы «проверять скачанные модели прежде чем скачивать» (замечание пользователя)
# и чтобы кэш переживал переустановку приложения.
os.environ.setdefault("HF_HOME", str(models_dir()))
# ВАЖНО: путь ОБЯЗАН совпадать с hub-кэшем (<HF_HOME>/hub). До v0.30.2 здесь
# стоял models_dir() без /hub, и sentence-transformers (cache_folder →
# snapshot_download(cache_dir=...)) вёл ВТОРУЮ полную копию модели в
# <данные>/models/models--..., игнорируя уже скачанное в <данные>/models/hub.
# Из-за расхождения загрузка «с диска» уходила в сеть за 2.3 ГБ и висла на прокси.
# Учитываем явно заданную общую папку. Отдельная папка эмбеддера имеет приоритет.
os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", str(cache_dir("", role="reranker")))
# Сетевые походы HF не должны висеть вечно (запрос через мёртвый локальный
# прокси может не отвечать без таймаута): метаданные 15 с, скачивание 60 с
# на чтение порции. При полном локальном кэше сеть вообще не нужна —
# см. local_files_only в embeddings/reranker.
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "15")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
# Снимаем шумное предупреждение HF про неавторизованные запросы, если токена нет.
if os.environ.get("HF_TOKEN"):
    os.environ.setdefault("HUGGINGFACE_HUB_TOKEN", os.environ["HF_TOKEN"])

# Соответствие провайдер -> имя переменной окружения с ключом.
ENV_KEYS: dict[str, tuple[str, ...]] = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "kimi": ("MOONSHOT_API_KEY", "KIMI_API_KEY"),
    "mistral": ("MISTRAL_API_KEY",),
    # бесплатные/быстрые (v0.34): принимаем и короткие имена переменных —
    # пользователь мог записать ключ так, как они названы в ТЗ
    "cerebras": ("CEREBRAS_API_KEY", "CEREBRAS", "CELEBR"),
    "groq": ("GROQ_API_KEY", "GROQ"),
    "openrouter": ("OPENROUTER_API_KEY", "OPENROUTER"),
    "cohere": ("COHERE_API_KEY", "COHERE"),
    # v0.54: Z.ai GLM (бесплатные glm-4.7-flash / glm-4.5-flash)
    "zai": ("ZAI_API_KEY", "ZAI"),
    # Cloudflare Workers AI: токен; ID аккаунта — CLOUDFLARE_ACCOUNT_ID (или
    # ключ вида «ID_аккаунта:токен»)
    "cloudflare": ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE"),
    "ollama": (),  # локально, ключ не нужен
    # облако ollama.com через локальную Ollama: в аккаунт входит сама Ollama
    "ollama_cloud": (),
    "ovh": (),          # v0.60: OVHcloud — без ключа
}

# ВАЖНО: имена моделей — это значения по умолчанию, их можно (нужно) править
# в config.yaml под актуальные на момент использования. Роли:
#   answer/review — максимальное качество (главное требование пользователя),
#   extract/expand — дешёвые/быстрые операции (парсинг, классификация, перефраз).
DEFAULT_AI: dict[str, Any] = {
    "default_provider": "ovh",
    "allow_paid": False,
    "providers": {
        "deepseek": {
            "base_url": "https://api.deepseek.com",
            "answer": "deepseek-reasoner",
            "review": "deepseek-reasoner",
            "extract": "deepseek-chat",
            "expand": "deepseek-chat",
            "supports_json_mode": True,
        },
        "openai": {
            "base_url": "https://api.openai.com/v1",
            "answer": "gpt-4o",
            "review": "gpt-4o",
            "extract": "gpt-4o-mini",
            "expand": "gpt-4o-mini",
            "supports_json_mode": True,
        },
        "gemini": {
            # OpenAI-совместимый эндпоинт Google (SDK google-generativeai снят
            # с поддержки). 15.11.2026: gemini-2.5-flash — 404 новым ключам,
            # gemini-flash-latest зависает >30 с; быстрая и стабильная —
            # gemini-3.5-flash-lite (JSON целиком за 2 с)
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "answer": "gemini-3.5-flash-lite",
            "review": "gemini-3.5-flash-lite",
            "extract": "gemini-3.5-flash-lite",
            "expand": "gemini-3.5-flash-lite",
            "supports_json_mode": True,
        },
        "anthropic": {
            "base_url": "https://api.anthropic.com",
            "answer": "claude-3-5-sonnet-latest",
            "review": "claude-3-5-sonnet-latest",
            "extract": "claude-3-5-haiku-latest",
            "expand": "claude-3-5-haiku-latest",
            "supports_json_mode": False,
        },
        "kimi": {
            # Kimi / Moonshot AI — OpenAI-совместимый API.
            # Для РФ/СНГ может подойти .ai; в Китае — https://api.moonshot.cn/v1
            "base_url": "https://api.moonshot.ai/v1",
            "answer": "moonshot-v1-32k",
            "review": "moonshot-v1-32k",
            "extract": "moonshot-v1-8k",
            "expand": "moonshot-v1-8k",
            "supports_json_mode": True,
        },
        "mistral": {
            "base_url": "https://api.mistral.ai/v1",
            # 10.09.2026: в бесплатный тариф Mistral входят только ministral-
            # 14b/8b/3b и codestral; large/medium/small — 0 запросов/мин
            "answer": "ministral-14b-latest",
            "review": "ministral-14b-latest",
            "extract": "ministral-8b-latest",
            "expand": "ministral-8b-latest",
            "supports_json_mode": True,
        },
        # ── бесплатные / быстрые (v0.34) — все OpenAI-совместимые ──
        "cerebras": {
            # очень быстрый инференс, щедрый free tier
            "base_url": "https://api.cerebras.ai/v1",
            # 10.09.2026: остались gpt-oss-120b, qwen-3.8-27b, gemma-4-31b;
            # без оплаты в кабинете Cerebras отвечает 402
            "answer": "gpt-oss-120b",
            "review": "gpt-oss-120b",
            "extract": "gpt-oss-120b",
            "expand": "gpt-oss-120b",
            "supports_json_mode": True,
        },
        "groq": {
            "base_url": "https://api.groq.com/openai/v1",
            # 10.09.2026: kimi-k2 и llama-3.3-70b у Groq сняты (404); лимит
            # бесплатного — 1000 запросов/сутки, 8000 токенов/мин
            "answer": "openai/gpt-oss-120b",
            "review": "openai/gpt-oss-120b",
            "extract": "openai/gpt-oss-20b",
            "expand": "openai/gpt-oss-20b",
            "supports_json_mode": True,
        },
        "openrouter": {
            # витрина десятков моделей, есть бесплатные (суффикс «:free»)
            "base_url": "https://openrouter.ai/api/v1",
            # бесплатные модели меняются каждую неделю: nemotron-3-super:free снят
            # (15.11.2026 — 404), сейчас живёт nemotron-3-ultra; автовыбор берёт
            # живой список из /models. Лимит: 50 запросов/сутки на все :free
            "answer": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "review": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "extract": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "expand": "nvidia/nemotron-3-ultra-550b-a55b:free",
            "supports_json_mode": True,
        },
        "cohere": {
            # OpenAI-совместимый режим Cohere
            "base_url": "https://api.cohere.ai/compatibility/v1",
            "answer": "command-a-03-2025",
            "review": "command-a-03-2025",
            "extract": "command-a-03-2025",
            "expand": "command-a-03-2025",
            "supports_json_mode": True,
        },
        # ── v0.54: ещё бесплатные облачные ──
        "zai": {
            # Z.ai (Zhipu) GLM: из РФ без VPN; бесплатный тариф часто 429 «перегружен»
            "base_url": "https://api.z.ai/api/paas/v4",
            "answer": "glm-4.7-flash", "review": "glm-4.7-flash",
            "extract": "glm-4.5-flash", "expand": "glm-4.5-flash",
            "supports_json_mode": True,
        },
        "cloudflare": {
            # Workers AI: адрес собирается из ID аккаунта (CLOUDFLARE_ACCOUNT_ID);
            # 10 000 «нейронов» в сутки бесплатно ≈ 60 запросов к gpt-oss-120b
            "base_url": "",
            "answer": "@cf/openai/gpt-oss-120b", "review": "@cf/openai/gpt-oss-120b",
            "extract": "@cf/openai/gpt-oss-120b", "expand": "@cf/openai/gpt-oss-120b",
            "supports_json_mode": False,
        },
        "ollama_cloud": {
            # облачные модели ollama.com через ЛОКАЛЬНУЮ Ollama (ollama signin);
            # бесплатный объём раз в неделю, 1 запрос одновременно
            "base_url": "http://localhost:11434",
            "answer": "gpt-oss:120b-cloud", "review": "gpt-oss:120b-cloud",
            "extract": "gemma4:31b-cloud", "expand": "gemma4:31b-cloud",
            "supports_json_mode": True,
        },
        "ovh": {
            # OVHcloud AI Endpoints: БЕЗ ключа, облако ЕС; 2 запроса в минуту на
            # модель. JSON-режим не включаем — JSON просим в промпте, обёртку ```
            # снимает strip_json_fence
            "base_url": "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
            "answer": "gpt-oss-120b", "review": "gpt-oss-120b",
            "extract": "gpt-oss-120b", "expand": "gpt-oss-120b",
            "supports_json_mode": False,
        },
        "ollama": {
            "base_url": "http://localhost:11434",
            # по умолчанию компактные 7–8B модели (идут и на CPU/скромной GPU);
            # список реальных моделей подтягивается из `ollama list` (core/ollama_utils.py)
            "answer": "qwen2.5:7b-instruct",
            "review": "qwen2.5:7b-instruct",
            "extract": "qwen2.5:7b-instruct",
            "expand": "qwen2.5:7b-instruct",
            "supports_json_mode": True,
        },
    },
    # По умолчанию все модули используют default_provider. Можно переопределить:
    #   modules: { module4: { provider: gemini } }
    "modules": {},
    "concurrency": 4,          # параллельные запросы к API (asyncio)
    "temperature": 0.1,
    "max_tokens": 4096,
    "use_cache": True,         # кэш ответов ИИ на диск
    "json_repair_retry": True, # один повтор «верни ТОЛЬКО JSON» при сбое парсинга
    # Резервный провайдер при сбое основного (сеть/лимиты/API): например "ollama"
    # (локально, без ключа) или "openai". Пусто = выключено.
    "fallback_provider": "",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "object_type": "площадной",  # площадной | линейный — влияет на состав ПД (ПП-87)
    "ai": DEFAULT_AI,
    "embedding": {
        "model": "BAAI/bge-m3",
        "device": "auto",        # auto -> cuda при наличии, иначе cpu
        "batch_size": 16,
        "use_safetensors": True, # фикс CVE-2025-32434 (torch.load)
        "max_length": 1024,
        # half-точность эмбеддера на GPU: ~2× скорость, вдвое меньше VRAM.
        # OPT-IN (по умолчанию False): слегка меняет векторы; при включении
        # рекомендуется переиндексация (ключ кэша учитывает fp16). Приоритет —
        # стабильность выдачи.
        "fp16": False,
    },
    "reranker": {
        "enabled": True,
        "model": "BAAI/bge-reranker-v2-m3",
        # half-точность кросс-энкодера на GPU: безопасно (логиты считаются заново
        # каждый раз, нет рассинхрона с индексом), даёт выигрыш VRAM/скорости.
        "fp16": True,
        # окно кросс-энкодера в токенах. Было захардкожено 512 → реранкер судил
        # только по началу чанка (хвост с цифрой ПДВ/ссылкой на СП молча усекался).
        # bge-reranker-v2-m3 поддерживает до 1024+; выравниваем с embedding.max_length.
        "max_length": 1024,
    },
    "retrieval": {
        "top_k": 8,
        "candidates": 60,  # глубже пул перед реранком (было 40): лучше recall, fp16-реранкер компенсирует стоимость
        "use_bm25": True,
        "use_rerank": True,
        "use_query_expansion": True,
        "expansions": 3,
        "expand_context": True,    # возвращать соседние чанки для полноты контекста
        "context_neighbors": 1,    # сколько соседей с каждой стороны
        "merge_tables": True,      # склеивать подряд идущие табличные чанки в таблицу
        # взвешенный RRF: BM25 (1 список) не должен тонуть среди N dense-списков
        # расширения. normalize_dense=True делит вклад dense на число dense-списков,
        # чтобы вес семантики не рос линейно с числом перефраз (иначе точные коды
        # ГОСТ/СП/СанПиН, которые ловит только BM25, переголашиваются ~4:1).
        "rrf_k": 60,
        "bm25_weight": 1.0,
        "dense_weight": 1.0,
        "rrf_normalize_dense": True,
        # near-dup фильтр в пуле кандидатов (версии одного тома вытесняют разнообразие).
        # opt-in: по умолчанию выкл — включать при смешивании версий в одном проекте.
        "dedup_near": False,
        "dedup_near_threshold": 0.9,
    },
    "chunking": {
        "size": 1200, "overlap": 200, "min_chunk": 80,
        # режим нарезки: "char" (по умолчанию, как было) | "semantic" (по пунктам
        # НПА, ~target_tokens токенов bge-m3). Переключение требует ПЕРЕИНДЕКСАЦИИ
        # (кнопка «Переиндексировать заново» в М2). A/B: scripts/eval_golden.py run до/после.
        "mode": "char",
        "target_tokens": 512,
        "chars_per_token": 3.2,
        # contextual retrieval (opt-in): префикс «[раздел · файл]» участвует в
        # эмбеддинге и BM25 (показ-текст чистый). Требует ПЕРЕИНДЕКСАЦИИ;
        # включать после A/B на golden-set (вкладка М7).
        "contextual": False,
    },
    "qdrant": {"mode": "embedded", "url": "http://localhost:6333"},
    "memory": {
        "enabled": True,
        "k": 2,
        "semantic": True,   # поиск похожих замечаний эмбеддингами bge-m3 (иначе Jaccard)
        "min_sim": 0.45,    # порог косинусной близости для few-shot примеров
    },
    "ocr": {"enabled": True, "min_text_chars": 200, "lang": "rus+eng",
            # предел страниц на один PDF при OCR: защита от «зависания» на гигантских
            # сканах (сотни страниц). 0 = без лимита. Пропущенные страницы логируются.
            "max_pages": 0},
}


def _deep_merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class ConfigUnreadable(RuntimeError):
    """config.yaml есть, но не прочитан — сохранять поверх него нельзя (пропали бы остальные настройки)."""


class ConfigSaveError(RuntimeError):
    """config.yaml не удалось заменить (файл занят другой программой)."""


class Config:
    """Лёгкая обёртка над dict с точечным доступом get('ai.providers')."""

    def __init__(self, data: dict[str, Any]):
        self.data = data
        # v0.63 (круг 2, R-D63-03): причина, по которой config.yaml НЕ прочитан (тогда в data — настройки по
        # умолчанию). Пусто — файл прочитан или его нет. С непустой причиной save() в файл настроек отказывает.
        self.unread = ""

    # точечный доступ: cfg.get("retrieval.top_k", 8)
    def get(self, dotted: str, default: Any = None) -> Any:
        cur: Any = self.data
        for part in dotted.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur

    def set(self, dotted: str, value: Any) -> None:
        """Установить вложенное значение по точечному пути (создавая словари)."""
        parts = dotted.split(".")
        cur = self.data
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = value

    # --- ИИ: маршрутизация провайдер/модель --------------------------------
    def default_provider(self) -> str:
        from .core.local_ai import local_only
        return "ollama" if local_only(self) else self.get("ai.default_provider", "ovh")

    def resolve_provider(self, module: str | None = None) -> str:
        from .core.local_ai import local_only
        if local_only(self):
            return "ollama"
        # ТЗ 31.07: «использовать 1 модель во всех местах, а то путаница и
        # зависалово» — по умолчанию модульные переопределения игнорируются.
        # Отключить единый режим: ai.single_model: false в config.yaml.
        if module and not bool(self.get("ai.single_model", True)):
            p = self.get(f"ai.modules.{module}.provider")
            if p:
                return p
        return self.default_provider()

    def model_for(self, provider: str, role: str = "answer") -> str:
        prov = self.get(f"ai.providers.{provider}", {}) or {}
        return prov.get(role) or prov.get("answer") or ""

    def base_url(self, provider: str) -> str:
        return self.get(f"ai.providers.{provider}.base_url", "") or ""

    def supports_json_mode(self, provider: str) -> bool:
        return bool(self.get(f"ai.providers.{provider}.supports_json_mode", False))

    def api_key(self, provider: str) -> str:
        """Ключ ИИ: config.yaml (если непустой) -> .env/окружение. Пустые -> ''."""
        # 1) явно прописанный в config.yaml ключ (необязательно)
        explicit = (self.get(f"ai.providers.{provider}.api_key") or "").strip()
        if explicit:
            return explicit
        # 2) переменные окружения (.env уже загружен)
        for var in ENV_KEYS.get(provider, ()):  # type: ignore[arg-type]
            val = (os.environ.get(var) or "").strip()
            if val:
                return val
        return ""

    def has_key(self, provider: str) -> bool:
        return provider in ("ollama", "ollama_cloud", "ovh") or bool(self.api_key(provider))

    def save(self, path: Path | None = None) -> None:
        default = config_path()
        if path is not None and path.resolve() != default.resolve():
            return self._write(path)
        if getattr(self, "unread", ""):
            # v0.63 (круг 2, R-D63-03): файл не прочитан — в памяти настройки по умолчанию; записать их значило бы
            # молча стереть всё, что настроил пользователь (раздел, хранение исходников, модели)
            raise ConfigUnreadable(
                f"настройки не сохранены: файл config.yaml не прочитан ({self.unread}), и запись поверх него стёрла бы "
                f"остальные настройки. Повторите через несколько секунд. Если ошибка повторяется, сохраните "
                f"резервную копию и проверьте файл {data_root() / 'config.yaml'}.")
        # У служебных проб моделей и у разных окон свои снимки. Атомарное
        # переименование само по себе не защищает от записи старого режима.
        from .core.filelock import LockBusy, file_lock
        try:
            with file_lock(default.with_suffix(".yaml.lock"), timeout=4, what="Настройки"):
                self.verify_current()
                self._write(default)
        except LockBusy as e:
            raise ConfigSaveError("Настройки сейчас сохраняются. Повторите через несколько секунд.") from e

    def verify_current(self) -> None:
        """Проверка перед записью и перед подтверждением неизменённого значения."""
        default = config_path()
        if getattr(self, "policy_path", default) != default:
            raise ConfigSaveError("Изменился профиль. Откройте настройки заново.")
        if hasattr(self, "_save_signature"):
            try:
                current = sha256(default.read_text(encoding="utf-8").encode("utf-8")).digest()
            except FileNotFoundError:
                current = None
            except (OSError, UnicodeError) as e:
                raise ConfigSaveError("Не удалось сверить настройки. Повторите после проверки файла.") from e
            if current != self._save_signature:
                raise ConfigSaveError("Настройки изменились в другом окне или во время проверки моделей. "
                                      "Обновите данные и повторите изменение.")

    def _write(self, path: Path) -> None:
        # ключи в config.yaml не сохраняем (они в .env) — чистим перед записью
        clean = deepcopy(self.data)
        for prov in clean.get("ai", {}).get("providers", {}).values():
            prov.pop("api_key", None)
        # v0.63: через временный файл — обрыв записи не оставит config.yaml обрезанным (обрезанный файл load_config
        # молча заменял настройками по умолчанию: «пропадали» выбранный раздел, провайдер и модели)
        import os
        import threading
        tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        try:
            text = yaml.safe_dump(clean, allow_unicode=True, sort_keys=False)
            tmp.write_text(text, encoding="utf-8")
            # круг 2 (R-D63-06): config.yaml в этот миг читает другой поток или процесс — Windows не даёт заменить
            # открытый файл; повторы, как у registry.json и answers.json, и понятный отказ вместо «[WinError 5]»
            import time as _time
            for _i in range(10):
                try:
                    os.replace(tmp, path)
                    if path == config_path():
                        self._save_signature = sha256(text.encode("utf-8")).digest()
                    break
                except PermissionError as e:
                    if _i == 9:
                        raise ConfigSaveError(
                            "настройки не сохранены: файл config.yaml занят другой программой (открыт в редакторе "
                            "или проверяется антивирусом) — закройте его и повторите") from e
                    _time.sleep(0.15)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass


def config_path() -> Path:
    return data_root() / "config.yaml"


def load_config() -> Config:
    """Грузим config.yaml из каталога данных, мёржим с дефолтами."""
    path = config_path()
    user: dict[str, Any] = {}
    unread = ""
    if path.exists():
        # v0.63 (круг 2, R-D63-03): раньше любая ошибка чтения молча давала настройки по умолчанию — и они же потом
        # сохранялись поверх файла. В миг замены файла Windows отвечает читателю отказом, а прежние версии программы
        # писали файл не через временный (читатель мог застать его пустым или обрезанным) — поэтому чтение с повторами.
        import time
        last: Exception | None = None
        try:
            _sig = (path.stat().st_mtime_ns, path.stat().st_size)
        except OSError:
            _sig = None
        # тот же (не менявшийся) нечитаемый файл — без повторов: иначе каждый запрос страницы ждал бы их заново
        tries = 1 if _sig is not None and _UNREAD_SIG.get(str(path)) == _sig else 6
        for attempt in range(tries):
            try:
                content = path.read_text(encoding="utf-8")
                raw = yaml.safe_load(content)
                if raw is None:
                    if attempt < 3:             # пустой файл: возможно, его как раз переписывают — перечитать
                        time.sleep(0.1)
                        continue
                    raw = {}                    # действительно пустой — как раньше: настройки по умолчанию
                if not isinstance(raw, dict):
                    raise ValueError("в файле не словарь настроек")
                user, last = raw, None
                break
            except Exception as e:  # noqa: BLE001 — занят, обрезан или испорчен
                last = e
                time.sleep(0.1)
        if last is not None:
            # Текст исключения YAML может содержать целую строку конфигурации.
            mark = getattr(last, "problem_mark", None)
            unread = type(last).__name__
            if mark is not None:
                unread += f" (строка {mark.line + 1}, столбец {mark.column + 1})"
            _warn_unread(path, unread)
            if _sig is not None:
                _UNREAD_SIG[str(path)] = _sig
        else:
            _UNREAD_SIG.pop(str(path), None)
    cfg = Config(_deep_merge(DEFAULT_CONFIG, user))
    cfg.unread = unread
    cfg.policy_path = path  # фоновые задачи сверяют смену режима перед отправкой
    if not unread and "content" in locals():
        cfg.policy_signature = sha256(content.encode("utf-8")).digest()
    # Не менять policy_signature при записи. Она относится к исходному
    # решению о доступе в сеть, которое фоновая задача проверяет отдельно.
    cfg._save_signature = getattr(cfg, "policy_signature", None)
    return cfg


_UNREAD_WARNED: set = set()
_UNREAD_SIG: dict = {}             # путь → (время изменения, размер) файла, который не удалось прочитать


def _warn_unread(path: Path, why: str) -> None:
    """Один раз на процесс и причину: настройки не прочитаны — работа идёт с настройками по умолчанию."""
    key = (str(path), why)
    if key in _UNREAD_WARNED:
        return
    _UNREAD_WARNED.add(key)
    try:
        print(f"[config] файл настроек {path} не прочитан ({why}) — использую настройки по умолчанию; сохранение "
              f"настроек отключено, пока файл не будет исправлен или удалён", flush=True)
    except Exception:  # noqa: BLE001 — нет консоли
        pass


def write_env_key(provider_or_var: str, value: str) -> Path:
    """Безопасная запись ключа в data_dir/.env.

    Старая ручная реализация теряла префиксы и могла портить файл — поэтому
    используем dotenv.set_key (корректно экранирует). Принимает либо имя
    провайдера (deepseek/openai/...), либо прямое имя переменной.
    """
    var = provider_or_var
    if provider_or_var in ENV_KEYS:
        keys = ENV_KEYS[provider_or_var]
        var = keys[0] if keys else provider_or_var.upper() + "_API_KEY"
    # ЗАЩИТА ОТ МУСОРА (реальный случай: в поле ключа вставился SSH-ключ из
    # буфера — рабочий ключ DeepSeek оказался затёрт, все ответы падали 401).
    # Ключи API не содержат пробелов/переводов строк/знака «=» и не бывают
    # километровыми.
    v = (value or "").strip()
    if (not v or len(v) > 300 or any(ch in v for ch in " \t\n\r=")
            or v.upper().startswith(var.upper())):
        raise ValueError(
            "Это не похоже на ключ API (пробелы/перенос строки/«=» или слишком "
            "длинно). Скопируйте ключ целиком с сайта провайдера и вставьте "
            "заново — прежний ключ НЕ изменён.")
    value = v
    env_path = data_root() / ".env"
    env_path.touch(exist_ok=True)
    if set_key is not None:
        set_key(str(env_path), var, value.strip(), quote_mode="never")
    else:  # запасной путь без python-dotenv
        lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
        out, found = [], False
        for ln in lines:
            if ln.strip().startswith(f"{var}="):
                out.append(f"{var}={value.strip()}")
                found = True
            else:
                out.append(ln)
        if not found:
            out.append(f"{var}={value.strip()}")
        env_path.write_text("\n".join(out) + "\n", encoding="utf-8")
    # сразу подхватываем в текущий процесс
    os.environ[var] = value.strip()
    return env_path
