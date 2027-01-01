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


def emit(data: dict) -> None:
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > _MAX_RESULT:
        raise ValueError("Слишком много данных для сверки.")
    # Библиотека PDF может вывести собственные предупреждения до результата.
    sys.stdout.flush()
    sys.stdout.buffer.write(_MARKER + payload)


def run(raw: bytes, page: int, kind: str, message: str) -> dict:
    """Работаем с теми же байтами, что в окне просмотра, после проверки индекса и SHA."""
    if type(page) is not int or page < 1:
        raise ValueError("Для сверки откройте нужную страницу PDF.")
    if kind not in ("noise", "waste", "mass", "mass_ledger", "tkr", "staff", "staff_pos", "staff_waste",
                    "diesel", "fee", "wash", "wash_link", "wash_pos", "cost", "duration"):
        raise ValueError("Неизвестный вид проверки страницы.")
    # Отдельный процесс изолирует состояние PyMuPDF от других потоков сервера.
    # Контролируем время даже при остановке внутри нативной функции.
    env = {k: v for k, v in os.environ.items()
           if not any(t in k.upper() for t in ("TOKEN", "PASSWORD", "SECRET", "API_KEY", "APIKEY"))}
    env.update(PYTHONPATH="", STRRAG_LOCAL_ONLY="1", HF_HUB_OFFLINE="1")
    try:
        job = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", f"pmoos.output.{kind}_review", str(page)],
            cwd=Path(__file__).resolve().parents[2], env=env, input=raw,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=_LIMIT, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        _, marker, payload = job.stdout.rpartition(_MARKER)
        if not marker or len(payload) > _MAX_RESULT:
            raise ValueError(message)
        result = json.loads(payload.decode("utf-8"))
        if kind == "mass_ledger":
            from .mass_ledger_review import validate
            return validate(result, raw)
        if kind == "duration":
            from .duration_review import validate
            return validate(result, raw, page)
        if kind == "cost":
            from .cost_review import validate
            return validate(result, raw)
        if kind == "wash_link":
            from .wash_link_review import validate
            return validate(result, raw)
        if kind == "wash_pos":
            from .wash_pos_page import validate
            return validate(result, raw)
        if kind == "wash":
            from .wash_review import validate
            return validate(result, raw)
        if kind == "fee":
            from .fee_review import validate
            return validate(result, raw)
        if kind == "diesel":
            from .diesel_review import validate
            return validate(result, raw)
        if kind == "staff_waste":
            from .staff_waste_review import validate
            return validate(result, raw, page)
        if kind == "staff_pos":
            from .staff_pos_review import validate
            return validate(result, raw)
        if kind == "staff":
            from .staff_review import validate
            return validate(result, raw)

        def starts_here(t):
            if not isinstance(t, dict) or type(t.get("start")) is not int:
                return False
            if t["start"] == page:
                return True
            if kind != "noise" or page <= 1 or t["start"] != page - 1 or t.get("end") != page:
                return False
            sizes = t.get("page_sizes")
            return (isinstance(sizes, dict) and str(page - 1) in sizes and str(page) in sizes
                    and t.get("issues") == [] and isinstance(t.get("rows"), list) and bool(t["rows"])
                    and (t.get("total_page") == page or any(
                        isinstance(r, dict) and r.get("page") == page for key in ("rows", "after_total")
                        for r in (t.get(key) if isinstance(t.get(key), list) else []))))

        if (not isinstance(result, dict) or set(result) != {"pages", "tables"}
                or type(result["pages"]) is not int or result["pages"] < page
                or not isinstance(result["tables"], list)
                or not all(starts_here(t) for t in result["tables"])):
            raise ValueError(message)
        if kind == "noise":
            from .noise_individual import consistent
            for table in result["tables"]:
                if "individual" in table and not consistent(table):
                    del table["individual"]
                    table["individual_error"] = "Данные индивидуальных расчётов противоречивы. Сверьте строки вручную."
        return result
    except subprocess.TimeoutExpired as exc:
        if kind == "duration":
            raise ValueError("Разбор сроков занял слишком много времени. Проверьте формулу вручную.") from exc
        if kind == "staff":
            raise ValueError("Поиск численности занял слишком много времени. Проверьте разделы ООС вручную.") from exc
        raise ValueError("Превышено время разбора таблицы. Сверьте страницу вручную.") from exc
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise ValueError(message) from exc
