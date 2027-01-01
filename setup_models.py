"""Скачивание и САМОПРОВЕРКА локальных моделей STR.RAG.

Запускается установщиком (install.bat / install.sh, шаг [5/5]) и вручную:
    python setup_models.py

Делает две вещи:
  1) скачивает в кэш HuggingFace все локальные модели — эмбеддер BAAI/bge-m3 и
     reranker BAAI/bge-reranker-v2-m3 (имена берутся из config, докачка
     возобновляется при обрыве сети);
  2) проверяет, что модели реально РАБОТАЮТ: загружает их ТЕМ ЖЕ кодом, что и
     приложение (включая автопереход safetensors → .bin для bge-m3), считает
     эмбеддинг тестовой фразы и прогоняет реранкер на двух кандидатах.

Коды возврата: 0 — скачано и проверено; 1 — ошибка (в тексте — что делать).
Распознавание сканов PyMuPDF: --ocr-only (только языки) или --with-ocr (вместе с моделями).
Для проверки без сети добавьте --skip-download.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
import tempfile
import traceback
import urllib.request
from pathlib import Path

DEFAULT_MODELS = ["BAAI/bge-m3", "BAAI/bge-reranker-v2-m3"]
OCR_BASE = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/"
OCR_HASHES = {
    "rus": "e16e5e036cce1d9ec2b00063cf8b54472625b9e14d893a169e2b0dedeb4df225",
    "eng": "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
}


def _file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def setup_ocr(*, download: bool = True) -> Path:
    """Сначала проверить весь комплект. При сбое замены вернуть прежние файлы."""
    from pmoos.paths import data_root
    directory = data_root() / "models" / "tessdata"
    needed = {}
    for language, checksum in OCR_HASHES.items():
        file = directory / f"{language}.traineddata"
        if not file.is_file() or _file_hash(file) != checksum:
            needed[file] = checksum
    if not needed:
        print(f"[OCR] Языки rus и eng проверены: {directory}", flush=True)
        return directory
    if not download:
        raise RuntimeError("отсутствуют или повреждены файлы OCR: " + ", ".join(p.name for p in needed))
    directory.mkdir(parents=True, exist_ok=True)
    from pmoos.core.filelock import file_lock
    with tempfile.TemporaryDirectory(prefix="_ocr-", dir=directory) as work:
        stage = Path(work)
        for file, checksum in needed.items():
            tmp = stage / file.name
            print(f"[OCR] Загрузка {file.name}…", flush=True)
            with urllib.request.urlopen(OCR_BASE + file.name, timeout=60) as response, tmp.open("xb") as dst:
                for block in iter(lambda: response.read(1024 * 1024), b""):
                    dst.write(block)
                    if dst.tell() > 32 * 1024 * 1024:
                        raise RuntimeError(f"слишком большой файл OCR {file.name}")
            if _file_hash(tmp) != checksum:
                raise RuntimeError(f"проверка SHA-256 не пройдена для {file.name}, прежние файлы сохранены")
        with file_lock(directory / "languages.lock", what="языки OCR"):
            backup = None
            old = {}
            try:
                for file, checksum in needed.items():
                    if file.exists():
                        if _file_hash(file) == checksum:
                            continue
                        if backup is None:
                            backup = Path(tempfile.mkdtemp(prefix="_ocr_backup-", dir=directory.parent))
                            print(f"[OCR] Прежние языковые файлы сохранены в {backup}", flush=True)
                        os.replace(file, backup / file.name)
                        old[file] = backup / file.name
                    else:
                        old[file] = None
                    os.replace(stage / file.name, file)
            except OSError:
                for file, saved in reversed(old.items()):
                    if saved is not None:
                        os.replace(saved, file)
                    else:
                        file.unlink(missing_ok=True)
                raise
    print(f"[OCR] Языки rus и eng проверены и установлены: {directory}", flush=True)
    return directory


def _models_from_config() -> list[str]:
    try:
        from pmoos.config import load_config
        c = load_config()
        emb = str(c.get("embedding.model", c.get("embeddings.model", DEFAULT_MODELS[0])))
        rer = str(c.get("reranker.model", DEFAULT_MODELS[1]))
        return [emb, rer] if c.get('reranker.enabled', True) else [emb]
    except Exception:  # noqa: BLE001
        return list(DEFAULT_MODELS)


def download_all(models: list[str]) -> None:
    """Не скачивать заново комплектные файлы и не принимать неполный снимок."""
    from pmoos.core.model_cache import prepare_model
    configured = _models_from_config()
    embedding = configured[0]
    reranker = configured[1] if len(configured) > 1 else DEFAULT_MODELS[1]
    for i, m in enumerate(models, 1):
        role = "reranker" if m == reranker and (m != embedding or i > 1) else "embedding"
        print(f"[models] ({i}/{len(models)}) подготовка {m} ...", flush=True)
        status = prepare_model(m, role=role)
        note = "уже на диске" if status == "cached" else "файлы загружены"
        print(f"[models] ({i}/{len(models)}) {m}: {note}", flush=True)


def verify_models() -> None:
    """Функциональная проверка тем же кодом, что использует приложение."""
    import numpy as np
    from pmoos.config import load_config
    cfg = load_config()

    print("[check] эмбеддер: загрузка модели и тестовое кодирование ...", flush=True)
    from pmoos.index.embeddings import Embedder
    emb = Embedder(cfg)
    vec = emb.embed(
        ["Расчёт выбросов загрязняющих веществ в период строительства."],
        use_cache=False,
    )
    if vec.shape != (1, emb.dim) or emb.dim < 256:
        raise ValueError(f"Неожиданная размерность эмбеддинга {vec.shape}, ожидалось (1, {emb.dim}).")
    if not np.isfinite(vec).all():
        raise ValueError("Эмбеддинг содержит NaN/Inf.")
    print(f"[check] эмбеддер OK: модель={emb.model_name}, dim={emb.dim}, "
          f"устройство={emb.device}", flush=True)

    # освобождаем память (важно для 8 ГБ VRAM) перед загрузкой reranker.
    # ВАЖНО: с v0.17 модели кэшируются в процессном реестре _MODELS (синглтон),
    # поэтому обнуления emb._model недостаточно — нужно убрать сильную ссылку и
    # из реестра, иначе gc/empty_cache не освободят VRAM.
    try:
        from pmoos.index.embeddings import _MODELS as _EMB_MODELS
        _EMB_MODELS.pop(emb._model_key(), None)
        emb._model = None
        import gc
        gc.collect()
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass

    if not cfg.get("reranker.enabled", True):
        print("[check] Дополнительная сортировка отключена в настройках.", flush=True)
        return
    print("[check] reranker: загрузка модели и тестовое ранжирование ...", flush=True)
    from pmoos.retrieval.reranker import Reranker
    rr = Reranker(cfg)
    rr._load()  # ЯВНАЯ загрузка: rerank() глотает ошибки, а проверке нужна честность
    cands = [
        {"id": "a", "text": "Перечень строительной техники приведён в ПОС, таблица 4.1."},
        {"id": "b", "text": "Сети хозяйственно-бытовой канализации, колодцы."},
    ]
    out = rr.rerank("строительная техника по проекту организации строительства",
                    cands, top=2)
    if (not out or len(out) != 2 or {row.get("id") for row in out} != {"a", "b"}
            or any(not isinstance(row.get("rerank_score"), (float, int, np.number))
                   or isinstance(row.get("rerank_score"), bool)
                   or not np.isfinite(row["rerank_score"]) for row in out)):
        raise ValueError("Модель сортировки не вернула две корректные числовые оценки.")
    print(f"[check] reranker OK: модель={rr.model_name}; "
          f"лучший кандидат: «{out[0]['text'][:42]}…»", flush=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Скачивание и самопроверка моделей STR.RAG")
    ap.add_argument("--models", help="список моделей через запятую (по умолчанию — из config)")
    ap.add_argument("--skip-download", action="store_true", help="только проверка")
    ap.add_argument("--skip-verify", action="store_true", help="только скачивание")
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--with-ocr", action="store_true", help="также установить русский и английский для OCR")
    group.add_argument("--ocr-only", action="store_true", help="только языки OCR, без BAAI")
    a = ap.parse_args(argv)
    if a.skip_download and a.skip_verify and not a.ocr_only:
        ap.error("нельзя одновременно отключить скачивание и проверку моделей")
    if a.skip_download:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
    ocr_failed = False
    if a.ocr_only or a.with_ocr:
        try:
            setup_ocr(download=not a.skip_download)
        except Exception as e:
            print(f"[OCR] Не удалось подготовить языки: {e}. Повторите запуск setup_models.py --ocr-only.", flush=True)
            ocr_failed = True
        if a.ocr_only:
            return int(ocr_failed)
    models = ([m.strip() for m in a.models.split(",") if m.strip()]
              if a.models else _models_from_config())
    print(f"[models] модели: {', '.join(models)}", flush=True)
    try:
        if not a.skip_download:
            download_all(models)
        if not a.skip_verify:
            verify_models()
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        print(f"\n[models] ОШИБКА: {e}\n"
              f"Что делать: 1) проверьте интернет и повторите запуск — докачка "
              f"продолжится с места обрыва; 2) если не хватает пакетов — запустите "
              f"install.bat ещё раз. Для проверки без сети используйте setup_models.py --skip-download.", flush=True)
        return 1
    if a.skip_verify:
        print("\n[models] Функциональная проверка пропущена.", flush=True)
    else:
        print("\n[models] Локальные модели проверены.", flush=True)
    return int(ocr_failed)


if __name__ == "__main__":
    sys.exit(main())
