"""Быстрая проверка файлов активной редакции HF. Без импорта ИИ, сети и создания папок."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat

from ..paths import profile_location


EMBEDDING = "BAAI/bge-m3"
RERANKER = "BAAI/bge-reranker-v2-m3"
# Сверенные размеры именно этих редакций, без привязки загрузки к одному хешу.
_LENGTHS = {
    (EMBEDDING, "5617a9f61b028005a4858fdac845db406aefb181"): {
        "pytorch_model.bin": 2271145830,
        "tokenizer.json": 17098108,
        "sentencepiece.bpe.model": 5069051,
    },
    (RERANKER, "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"): {
        "model.safetensors": 2271071852,
        "tokenizer.json": 17098273,
        "sentencepiece.bpe.model": 5069051,
    },
}
# Transformers 4.49. При отсутствии этих переменных действует HF_HOME/hub.
_TRANSFORMERS = (
    "TRANSFORMERS_CACHE",
    "PYTORCH_TRANSFORMERS_CACHE",
    "PYTORCH_PRETRAINED_BERT_CACHE",
    "HF_HUB_CACHE",
    "HUGGINGFACE_HUB_CACHE",
)


def _role(model_id, role):
    if role is None:
        return "reranker" if model_id == RERANKER else "embedding"
    if role not in ("embedding", "reranker"):
        raise ValueError("Укажите роль embedding или reranker.")
    return role


def _location(model_id, role, profile, environ):
    env = os.environ if environ is None else environ
    # SentenceTransformer получает явный cache_folder, CrossEncoder — кэш transformers.
    if _role(model_id, role) == "embedding" and env.get("SENTENCE_TRANSFORMERS_HOME"):
        return Path(env["SENTENCE_TRANSFORMERS_HOME"]), "SENTENCE_TRANSFORMERS_HOME"
    for var in _TRANSFORMERS:
        if env.get(var):
            return Path(env[var]), var
    if env.get("HF_HOME"):
        return Path(env["HF_HOME"]).expanduser() / "hub", "HF_HOME"
    if profile is None:
        profile = env.get("PMOOS_DATA_DIR", "").strip()
    if not profile:
        home = env.get("USERPROFILE") or env.get("HOME")
        profile = Path(home) / ".pmoos-rag" if home else profile_location()
    return Path(profile).expanduser() / "models" / "hub", "profile"


def cache_dir(model_id: str, *, role=None, profile=None, environ=None) -> Path:
    """Каталог для snapshot_download(cache_dir=...). Название репозитория не добавляется."""
    return _location(model_id, role, profile, environ)[0]


def _cache_repo_dir(model_id: str, **kwargs) -> Path:
    return cache_dir(model_id, **kwargs) / ("models--" + model_id.replace("/", "--"))


def _local(path):
    info = path.lstat()
    # Windows. Не открывать содержимое, требующее подкачки с облачного диска.
    if getattr(info, "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000):
        raise OSError("Файл не хранится на этом компьютере.")
    return info


def _folder(path):
    try:
        info = _local(path)
        return stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400
    except (FileNotFoundError, NotADirectoryError):
        return False


def _file(path, repo, expected=None, *, read_limit=0):
    """Метаданные или ограниченное чтение только небольших служебных файлов."""
    try:
        info = _local(path)
        if stat.S_ISLNK(info.st_mode):
            # HF складывает общие файлы в blobs. В Windows часто это обычные копии.
            target = Path(os.path.abspath(path.parent / os.readlink(path)))
            if target.parent != Path(os.path.abspath(repo / "blobs")) or not _folder(repo / "blobs"):
                return None
            path = target
            info = _local(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            return None
        if expected is not None and info.st_size != expected:
            return None
        if not read_limit:
            return info.st_size
        if info.st_size > read_limit:
            return None
        with path.open("rb") as stream:
            data = stream.read(read_limit + 1)
        return data if len(data) == info.st_size else None
    except (FileNotFoundError, NotADirectoryError):
        return None


def _json(path, repo):
    try:
        return json.loads(_file(path, repo, read_limit=512 * 1024) or b"")
    except (ValueError, RecursionError):
        return None


def _missing(repo, snap, model, role):
    bad = []
    sizes = _LENGTHS.get((model, snap.name), {})
    baai = model in (EMBEDDING, RERANKER)

    def exists(name, minimum=1):
        size = _file(snap / name, repo, sizes.get(name))
        return size is not None and size >= minimum

    def present(name):
        try:
            _local(snap / name)
            return True
        except (FileNotFoundError, NotADirectoryError):
            return False

    def cfg(name):
        item = _json(snap / name, repo)
        if not isinstance(item, dict) or not item:
            bad.append(name)

    cfg("config.json")
    if baai:
        cfg("tokenizer_config.json")
    tokens = ("tokenizer.json", "sentencepiece.bpe.model")
    if not baai:
        tokens += ("tokenizer.model", "spiece.model", "vocab.txt", "vocab.json")
    # Повреждённый tokenizer.json при наличии имеет приоритет над словарём.
    if present(tokens[0]) and not exists(tokens[0], 1024 if baai else 1):
        bad.append(tokens[0])
    elif not any(exists(t, 1024 if baai else 1) for t in tokens):
        bad.append(" | ".join(tokens))

    if model == EMBEDDING and role == "embedding":
        modules = _json(snap / "modules.json", repo)
        pools = (
            [
                m.get("path")
                for m in modules
                if isinstance(m, dict) and str(m.get("type")).endswith(".Pooling")
            ]
            if isinstance(modules, list)
            else []
        )
        if not pools or not any(
            isinstance(m, dict) and str(m.get("type")).endswith(".Transformer") for m in modules
        ):
            bad.append("modules.json")
        for pool in pools:
            if not isinstance(pool, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", pool):
                bad.append("modules.json")
                break
            if _folder(snap / pool):
                cfg(pool + "/config.json")
            else:
                bad.append(pool + "/config.json")

    weights = ("model.safetensors", "pytorch_model.bin")
    for name in weights:
        if present(name):
            # Отсечь нулевые файлы и текстовые заглушки LFS у BAAI.
            if not exists(name, 1024 * 1024 if baai else 1):
                bad.append(name)
            break
        index = name + ".index.json"
        if present(index):
            spec = _json(snap / index, repo)
            parts = spec.get("weight_map") if isinstance(spec, dict) else None
            if (
                not isinstance(parts, dict)
                or not parts
                or not all(
                    isinstance(part, str) and re.fullmatch(r"[\w-]+\.(?:bin|safetensors)", part)
                    for part in parts.values()
                )
                or len(set(parts.values())) > 128
                or not all(exists(part) for part in set(parts.values()))
            ):
                bad.append(index)
            break
    else:
        bad.append(" | ".join(weights))
    return bad


def model_status(model_id: str, *, role=None, profile=None, environ=None) -> dict:
    """Признаки наличия файлов именно refs/main. Загрузка и вычисления не проверяются."""
    role = _role(model_id, role)
    out = dict(
        model=model_id,
        role=role,
        cached=False,
        checked=False,
        source="",
        path="",
        revision="",
        state="missing",
        missing=[],
    )
    if not isinstance(model_id, str) or not re.fullmatch(r"[\w-][\w.-]*(?:/[\w-][\w.-]*)?", model_id):
        return dict(out, state="unreadable", missing=["model_id"])
    try:
        hub, out["source"] = _location(model_id, role, profile, environ)
        repo = hub / ("models--" + model_id.replace("/", "--"))
        out["path"] = str(repo)
        if str(hub).startswith(("\\\\", "//")):
            return dict(out, state="unreadable", missing=["cache_dir"])
        if not _folder(repo):
            return dict(out, missing=["repository"])
        if not _folder(repo / "refs"):
            return dict(out, state="partial", missing=["refs/main"])
        ref = _file(repo / "refs/main", repo, read_limit=40)
        if not ref or not re.fullmatch(rb"[0-9a-f]{40}", ref):
            return dict(out, state="partial", missing=["refs/main"])
        out["revision"] = ref.decode("ascii")
        snap = repo / "snapshots" / out["revision"]
        if not _folder(snap.parent) or not _folder(snap):
            return dict(out, state="partial", missing=["snapshots/" + snap.name])
        missing = _missing(repo, snap, model_id, role)
        return dict(out, state="partial" if missing else "present", missing=missing, cached=not missing)
    except (OSError, ValueError, RuntimeError):
        return dict(out, state="unreadable", missing=["cache_dir"])


def is_model_cached(model_id: str, *, role=None, profile=None, environ=None) -> bool:
    return model_status(model_id, role=role, profile=profile, environ=environ)["cached"]


def search_status(*, profile=None, environ=None, embedding=EMBEDDING, reranker=RERANKER) -> dict:
    """Проверка двух ролей раздельно, в том числе если идентификаторы совпадают."""
    embed = model_status(embedding, role="embedding", profile=profile, environ=environ)
    rank = model_status(reranker, role="reranker", profile=profile, environ=environ)
    return dict(cached=embed["cached"] and rank["cached"], embedding=embed, reranker=rank)


def offline_required() -> bool:
    """Режим без загрузок. Выбор поставщика ответов не меняет этот флаг."""
    return any(
        os.environ.get(k, "").strip().upper() in {"1", "ON", "TRUE", "YES"}
        for k in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")
    )


def prepare_model(model_id: str, *, role=None) -> str:
    """Подготовить одну модель. Возврат пути из snapshot_download ещё не означает успех."""
    state = model_status(model_id, role=role)
    if state["cached"]:
        return "cached"
    if state["state"] == "unreadable":
        raise RuntimeError(f"Проверьте имя модели и доступ к папке поиска для {model_id}.")
    if offline_required():
        raise RuntimeError(f"Неполный комплект файлов {model_id}. Загрузка из сети отключена.")
    from huggingface_hub import snapshot_download

    snapshot_download(
        model_id,
        cache_dir=str(cache_dir(model_id, role=role)),
        ignore_patterns=["*.onnx", "*.onnx_data", "onnx/*", "openvino/*", "*.gguf", "*.tflite"],
    )
    if not is_model_cached(model_id, role=role):
        raise RuntimeError(f"Загрузка {model_id} не завершена. Проверьте файлы и повторите подготовку.")
    return "downloaded"


def model_source(model_id: str, *, role: str) -> tuple[str, bool]:
    """Путь активной редакции для локальной загрузки без подмены архитектуры."""
    state = model_status(model_id, role=role)
    if state["cached"]:
        # Загрузка по имени может повторно спросить метаданные даже при local_files_only.
        folder = Path(state["path"]) / "snapshots" / state["revision"]
        return str(folder.absolute()), True
    if model_id in (EMBEDDING, RERANKER) and (offline_required() or state["state"] != "missing"):
        # При утрате modules.json библиотека способна создать другую схему
        # усреднения под тем же именем и смешать в индексе разные векторы.
        raise RuntimeError(f"Не найден полный комплект файлов {model_id}. Проверьте папку моделей поиска.")
    return model_id, offline_required()
