"""Что именно выдано для УПРЗА. Сохранённая опись не является результатом расчёта."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from ..paths import check_directory, project_paths
from . import issue_sources as docs

_FILE = re.compile(r"(?:uprza_(?:istochniki|vybrosy(?:_том-[\w.\-]+)?)(?: \(\d+\))?\.csv"
                   r"|ЗАДАНИЕ_УПРЗА(?: \(\d+\))?\.txt)")
_CHANGED = ("Состав прошлой выгрузки изменился или недоступен. Сохраните ручные правки "
            "и сформируйте новую выгрузку.")


def describe(info, groups, names):
    from .uprza_emissions import KIND_LIST, KIND_TOTAL, KIND_SHEET
    rows = info.get("rows") or []
    sources = info.get("iza") or []
    sheets = sum(r.get("kind") == KIND_SHEET for r in rows)
    checks = sum((r.get("status") or "").startswith("проверить") for r in rows)
    listed = sum(r.get("kind") in (KIND_LIST, KIND_TOTAL) for r in rows)
    known = sum(bool(r.get("in_params")) for r in sources)
    warning = ""
    if not rows:
        title = "Только номера источников" if sources else "Шаблон для заполнения"
        warning = ("Таблиц с выбросами нет. " + (f"По ответам найдены только названия ({names}). " if names else "")
                   + "Проверьте наличие томов ООС и их таблиц в разделе «Данные».")
    elif not listed:
        title = "Отдельные строки для сверки"
        warning = "Перечень по этапам и годам не распознан. Не используйте отдельные строки как итог по тому."
    else:
        title = "Таблицы для сверки"
        if not sources:
            warning = "Номера источников не найдены. Проверьте приложение с параметрами."
    summary = [
        f"Строк в перечнях с итогами — {listed}. Отдельно в расчётных листах — {sheets}.",
        f"Записей ИЗА по томам — {len(sources)}. У {known} есть указание на таблицу параметров в индексе.",
    ]
    if sheets or listed:
        summary.append("Строк с проверкой кода и чисел по странице PDF — "
                       f"{info.get('confirmed_pdf', 0)} из {len(rows)}.")
    if checks:
        summary.append(f"Сверьте с итогами блоков строки с пометкой «проверить» — {checks}.")
    if len(sources) > known:
        summary.append(f"ИЗА без отдельной строки параметров в индексе — {len(sources)-known}. Уточните их по тому.")
    participation = info.get("participation", [])
    if participation:
        count = sum(r["status"] == "read" for r in participation)
        summary.append(f"Строк с проверкой графы учёта по легенде — {count}. См. «Участие источников в расчёте».")
        swaps = sum(bool(r.get("counterpart")) for r in participation)
        if swaps:
            summary.append(f"У {swaps} строк названия в описании и параметрах переставлены попарно. Проверьте номера по оригиналам.")
    if warning:
        summary.append(warning)
    if rows or sources:
        summary.append("Сверьте названия, периоды, номера ИЗА и отметки учёта по оригиналу.")
    summary.append("Рассеивание не рассчитывалось. Не складывайте этапы, итоги и расчётные листы.")
    return dict(title=title, lines=summary, origin=info.get("origin", ""), rows=len(rows), listed=listed,
                sheet_rows=sheets, sources=len(sources), parameters=known, confirmed_pdf=info.get("confirmed_pdf", 0),
                codes=names if rows else 0, checks=checks, warning=warning, participation=participation,
                groups=[dict(label=k, rows=len(v), sheets=sum(r.get("kind") == KIND_SHEET for r in v))
                        for k, v in groups.items()])


def _paths(project):
    paths = project_paths(project)
    out = paths["out"]
    check_directory(out)
    return paths["root"] / "uprza_export.json", out


def _input(root):
    # Не перечитываем большую базу при каждом открытии вкладки.
    return [docs._hash(root/n) for n in ("index_state.json", "versions.json", docs._SIGS, "answers.json")]


def _traffic_digest(groups):
    """Локальная проверка целостности, в том числе после восстановления из копии."""
    data = json.dumps(groups, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf8")).hexdigest()


def _check_traffic(record):
    groups = record["traffic"]
    if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
        raise ValueError(_CHANGED)
    if "traffic_digest" in record:
        if record["traffic_digest"] != _traffic_digest(groups):
            raise ValueError(_CHANGED)
    elif any("links" in g or "sha" in g for g in groups):
        # У прежних выгрузок без контрольной суммы нет кнопок просмотра расчёта.
        raise ValueError(_CHANGED)


def save(project, result, *, expected=None):
    from uuid import uuid4
    from .docx_writer import _atomic_save
    path, out = _paths(project)
    entries = []
    for key, p in result.items():
        if isinstance(p, Path):
            if p.parent != out or not _FILE.fullmatch(p.name):
                raise ValueError(_CHANGED)
            entries.append(dict(key=key, name=p.name, sha=docs._hash(p)))
    # Повторный запуск в ту же секунду также создаёт отдельное задание.
    current = _input(path.parent)
    if expected is not None and current != expected:
        raise ValueError("За время записи изменились исходные данные. Сформируйте задание заново.")
    view = dict(project=project, issue_id=uuid4().hex, at=datetime.now().astimezone().isoformat(timespec="seconds"),
                report=result["report"], entries=entries, original=current,
                messages={k:result[k] for k in ("left","busy","transfer","reconciliation","traffic")},
                issues=result["reconciliation_issues"], traffic=result["traffic_rows"])
    view["traffic_digest"] = _traffic_digest(view["traffic"])
    raw = json.dumps(view, ensure_ascii=False, allow_nan=False)
    _atomic_save(path, lambda p:p.write_text(raw, "utf8"))
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def previous(project):
    """Только локальные файлы последней выгрузки, по именам и полному содержимому."""
    try:
        path, out = _paths(project)
        if not docs._ordinary(path):
            return None
        if path.stat().st_size > 16 * 1024**2:
            raise ValueError
        raw = path.read_bytes()
        record = json.loads(raw)
        _check_traffic(record)
        if record["project"] != project or record["original"] != _input(path.parent):
            raise ValueError
        paths = {k:v for k,v in record["messages"].items()
                 if k in ("left","busy","transfer","reconciliation","traffic") and isinstance(v,list)}
        for entry in record["entries"]:
            key, name = entry["key"], entry["name"]
            if not _FILE.fullmatch(name) or key in paths or not re.fullmatch(r"istochniki|zadanie|vybrosy(?:_[\w.\-]+)?", key):
                raise ValueError
            file = out/name
            if not entry["sha"] or docs._hash(file) != entry["sha"]:
                raise ValueError
            paths[key] = str(file)
        if not all(k in paths for k in ("istochniki", "vybrosy", "zadanie")):
            raise ValueError
        return dict(report=record["report"], paths=paths, at=record["at"],
                    revision=hashlib.sha256(raw).hexdigest(),
                    reconciliation_issues=record["issues"], traffic_rows=record["traffic"])
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return dict(unavailable=_CHANGED)


def check_open(project, path, revision):
    data = previous(project)
    if not data or not revision or data.get("revision") != revision or str(path) not in data["paths"].values():
        raise ValueError(_CHANGED)
