"""Разбор страницы по запросу. Не передаём пути к файлам и не записываем PDF на диск."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys

_LIMIT = 25
_MAX_RESULT = 2 * 1024**2
_MARKER = b"\nSTRRAG-DIAGNOSTIC/1 "
_UNREADABLE = ("Не удалось разобрать таблицы шума. Сверьте строки вручную по оригиналу "
               "и проверьте установку модуля PyMuPDF.")


def _worker(page: int) -> None:
    from .noise_sum import assess
    from .noise_tables import extract
    raw = sys.stdin.buffer.read()
    count, tables = extract(raw, page)
    data = dict(pages=count, tables=[assess(t) for t in tables])
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > _MAX_RESULT:
        raise ValueError("Слишком много данных для сверки.")
    # Библиотека PDF может вывести собственные предупреждения до результата.
    sys.stdout.flush()
    sys.stdout.buffer.write(_MARKER + payload)


def analyze(raw: bytes, page: int) -> dict:
    """Работаем с теми же байтами, что в окне просмотра, после проверки индекса и SHA."""
    if type(page) is not int or page < 1:
        raise ValueError("Для сверки откройте нужную страницу PDF.")
    # Отдельный процесс изолирует состояние PyMuPDF от других потоков сервера.
    # Контролируем время даже при остановке внутри нативной функции.
    env = {k: v for k, v in os.environ.items()
           if not any(t in k.upper() for t in ("TOKEN", "PASSWORD", "SECRET", "API_KEY", "APIKEY"))}
    env.update(PYTHONPATH="", STRRAG_LOCAL_ONLY="1", HF_HUB_OFFLINE="1")
    try:
        job = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "pmoos.output.noise_review", str(page)],
            cwd=Path(__file__).resolve().parents[2], env=env, input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=_LIMIT, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _, marker, payload = job.stdout.rpartition(_MARKER)
        if not marker or len(payload) > _MAX_RESULT:
            raise ValueError(_UNREADABLE)
        result = json.loads(payload.decode("utf-8"))
        if (not isinstance(result, dict) or set(result) != {"pages", "tables"}
                or type(result["pages"]) is not int or result["pages"] < page
                or not isinstance(result["tables"], list)
                or not all(isinstance(t, dict) and t.get("start") == page for t in result["tables"])):
            raise ValueError(_UNREADABLE)
        return result
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Превышено время разбора таблицы. Сверьте страницу вручную.") from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(_UNREADABLE) from exc


if __name__ == "__main__":
    _worker(int(sys.argv[1]))
