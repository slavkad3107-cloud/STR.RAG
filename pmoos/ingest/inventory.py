"""МОДУЛЬ 1 (ядро): систематизация проектной документации по ПП-87.

Что делает:
  • сканирует загруженные файлы (во временной папке проекта);
  • по имени файла определяет раздел ПД (ТКР/ПОС/ИЭИ/ПМООС/…) и подсказку версии;
  • строит inventory.json — карту РАЗДЕЛОВ проекта (а не просто список файлов):
    какие разделы присутствуют, какие отсутствуют (по требованиям ПП-87 для
    площадного/линейного объекта), сколько файлов в каждом разделе;
  • хранит ТОЛЬКО метаданные (имя, размер, дата, предполагаемый раздел и версия) —
    содержимое файлов не сохраняется (требование пользователя #9);
  • контакты проектировщиков/экспертов (contacts.json).

Требования пользователя, учтённые здесь:
  #5/#8 — систематизация по РАЗДЕЛУ; авто-догадка раздела даётся как кандидаты,
          но пользователь может переопределить (set_file_section) — не навязываем;
  #6    — состав разделов берётся из полного перечня ПП-87 (ingest.sections);
  #9    — сохраняем только имена и метаданные, не сами файлы.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import project_paths
from .sections import (
    classify_filename, detect_version_hint, required_sections,
    section_name, guess_object_type, section_scheme, missing_sections,
)
from .loaders import SUPPORTED_EXT


def _iter_files(upload_dir: Path) -> list[Path]:
    if not upload_dir.exists():
        return []
    out = []
    for fp in sorted(upload_dir.rglob("*")):
        if fp.is_file() and fp.suffix.lower() in SUPPORTED_EXT:
            out.append(fp)
    return out


def prepare_registered(project):
    """Между регистрацией пустого объекта и первой записью каталога ещё нет."""
    from ..projects import _projects_lock, _read
    with _projects_lock():
        if project in _read(strict=True).values():
            project_paths(project)


def checked_inventory(project):
    """Не путать повреждённую карточку с отсутствующей при записи."""
    import hashlib
    import stat
    from ..paths import is_link_like
    from ..pipeline.input_recovery import scope
    path = project_paths(project)["inventory"]
    stamp = hashlib.sha256(scope(project).encode())
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}, stamp.hexdigest()
    if is_link_like(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("Проверьте расположение inventory.json.")
    raw = path.read_bytes()
    stamp.update(raw)
    try:
        inv = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(inv, dict) or inv.get("project") not in (project, None, ""):
            raise ValueError
    except (ValueError, RecursionError) as e:
        raise ValueError("Проверьте название объекта и содержимое inventory.json. Файл оставлен без изменений.") from e
    return inv, stamp.hexdigest()


def _commit(project, inv, revision):
    import os
    from uuid import uuid4
    from ..paths import existing_project_only
    from ..projects import _projects_lock
    with _projects_lock(), existing_project_only():
        path = project_paths(project)["inventory"]
        tmp = path.with_name(f".inventory-{uuid4().hex}.tmp")
        try:
            with tmp.open("x", encoding="utf-8") as f:
                json.dump(inv, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if checked_inventory(project)[1] != revision:
                raise ValueError("Данные объекта изменились. Обновите карточку и проверьте значения.")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def set_header(project, field, value, body):
    from ..paths import existing_project_only
    from ..projects import _projects_lock
    if "header_revision" not in body:
        prepare_registered(project)
    with _projects_lock(), existing_project_only():
        inv, revision = checked_inventory(project)
        if body.get("header_revision", revision) != revision:
            raise ValueError("Данные объекта изменились. Обновите карточку и проверьте значения.")
        if inv.get(field) != value:
            inv[field] = value
            _commit(project, inv, revision)
        return checked_inventory(project)[1]


def build_inventory(project: str, *, uploads_dir: str | Path | None = None,
                    object_type: str | None = None) -> dict[str, Any]:
    paths = project_paths(project)
    up = Path(uploads_dir) if uploads_dir else paths["uploads"]
    files = _iter_files(up)
    names = [f.name for f in files]

    # ранее заданные пользователем переопределения раздела/версии сохраняем
    prev, revision = checked_inventory(project)
    from ..index.indexer import read_state
    state = read_state(project)
    if not object_type:
        object_type = state.get("object_type") or prev.get("object_type") or guess_object_type(names)
    scheme = section_scheme(state, prev)
    overrides = prev.get("overrides", {})
    version_overrides = prev.get("version_overrides", {})

    file_items: list[dict] = []
    for f in files:
        rel = str(f.relative_to(up)) if up in f.parents or f.parent == up else f.name
        cands = classify_filename(f.name, object_type, top=3, scheme=scheme)
        # override учитываем ТОЛЬКО если это реальный раздел; «UNKNOWN»-override
        # (мог остаться от прежнего типа объекта) игнорируем и классифицируем заново
        _ov = overrides.get(rel)
        best = _ov if (_ov and _ov != "UNKNOWN") else (cands[0]["code"] if cands else "UNKNOWN")
        try:
            st = f.stat()
            size, mtime = st.st_size, datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
        except OSError:
            size, mtime = 0, ""
        vhint = detect_version_hint(f.name)
        item = {
            "name": f.name,
            "rel": rel,
            "section": best,
            "section_name": section_name(best, object_type, scheme=scheme) if best != "UNKNOWN" else "—",
            "candidates": cands,
            "object_type": object_type,          # тип объекта (для отображения в М1)
            "version_hint": vhint,               # авто-подсказка версии
            "size": size,
            "mtime": mtime,
        }
        if rel in version_overrides:             # версия, заданная пользователем
            item["version_override"] = version_overrides[rel]
        file_items.append(item)

    present = sorted({it["section"] for it in file_items if it["section"] and it["section"] != "UNKNOWN"})
    req = required_sections(object_type, scheme=scheme)
    req_codes = [s["code"] for s in missing_sections(req, set())]
    missing = [s["code"] for s in missing_sections(req, set(present))]

    inv = {
        **prev,
        "project": project,
        "object_type": object_type,
        "section_scheme": scheme,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "files": file_items,
        "overrides": overrides,
        "version_overrides": version_overrides,
        "sections_present": present,
        "sections_required": req_codes,
        "sections_conditional": {s["code"]: s["condition"] for s in req if s.get("condition")},
        "sections_missing": missing,
    }
    paths["inventory"].parent.mkdir(parents=True, exist_ok=True)
    _commit(project, inv, revision)
    return inv


def load_inventory(project: str) -> dict[str, Any] | None:
    p = project_paths(project)["inventory"]
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def set_file_section(project: str, file_rel: str, section_code: str) -> dict[str, Any]:
    """Переопределить раздел для файла (пользователь подтверждает/исправляет догадку)."""
    inv, revision = checked_inventory(project)
    scheme = section_scheme(inv)
    object_type = inv.get("object_type", "площадной")
    ov = inv.setdefault("overrides", {})
    # «UNKNOWN» как override бессмысленен и ВРЕДЕН: он навсегда перекрывал бы
    # авто-классификацию — в т.ч. после смены типа объекта (площадной→линейный),
    # когда файл начинает распознаваться. Выбор «UNKNOWN» = снять переопределение.
    if section_code == "UNKNOWN":
        ov.pop(file_rel, None)
    else:
        ov[file_rel] = section_code
    for it in inv.get("files", []):
        if it["rel"] == file_rel:
            it["section"] = section_code
            it["section_name"] = section_name(section_code, object_type, scheme=scheme) if section_code != "UNKNOWN" else "—"
    # пересчёт присутствующих/отсутствующих
    present = sorted({it["section"] for it in inv.get("files", []) if it["section"] not in ("", "UNKNOWN")})
    inv["sections_present"] = present
    catalog = required_sections(object_type, scheme=scheme)
    absent = {s["code"] for s in missing_sections(catalog, set(present))}
    inv["sections_missing"] = [c for c in inv.get("sections_required", []) if c in absent]
    _commit(project, inv, revision)
    return inv


def set_file_version(project: str, file_rel: str, version_label: str) -> dict[str, Any]:
    """Задать/исправить версию конкретного файла (пользователь меняет вручную).

    Реализует требование М1: после анализа показывать версию раздела и дать
    возможность пользователю её изменить. Хранится как version_override в файле
    инвентаря (исходная авто-подсказка version_hint сохраняется отдельно)."""
    inv, revision = checked_inventory(project)
    if not inv:
        return {}
    inv.setdefault("version_overrides", {})[file_rel] = version_label
    for it in inv.get("files", []):
        if it["rel"] == file_rel:
            it["version_override"] = version_label
    _commit(project, inv, revision)
    return inv


def section_overview(project: str, object_type: str | None = None) -> list[dict]:
    """Карта РАЗДЕЛОВ для таблицы/визуализации (а не список файлов).

    Для каждого требуемого ПП-87 раздела: есть/нет, сколько файлов, имена файлов,
    текущая версия (если есть данные версий).
    """
    inv = load_inventory(project)
    object_type = object_type or (inv.get("object_type") if inv else "площадной")
    files = inv.get("files", []) if inv else []

    by_sec: dict[str, list[dict]] = {}
    for it in files:
        by_sec.setdefault(it["section"], []).append(it)

    rows = []
    catalog = required_sections(object_type, scheme=section_scheme(inv))
    for r in catalog:
        code = r["code"]
        secfiles = list(by_sec.get(code, []))
        for sub in catalog:
            if sub.get("parent") == code:
                secfiles.extend(by_sec.get(sub["code"], []))
        rows.append({
            "code": code,
            "num": r.get("num", ""),
            "condition": r.get("condition", ""),
            "parent": r.get("parent", ""),
            "name": r["name"],
            "present": bool(secfiles),
            "n_files": len(secfiles),
            "files": [f["name"] for f in secfiles],
        })
    # разделы вне обязательного перечня (доп. материалы)
    extra_codes = [c for c in by_sec if c not in {r["code"] for r in catalog}]
    for code in sorted(extra_codes):
        if code == "UNKNOWN":
            continue
        secfiles = by_sec.get(code, [])
        rows.append({
            "code": code,
            "name": section_name(code),
            "present": True,
            "n_files": len(secfiles),
            "files": [f["name"] for f in secfiles],
            "extra": True,
        })
    return rows


# ─────────────────────────────── контакты ───────────────────────────────
def load_contacts(project: str) -> dict[str, Any]:
    p = project_paths(project)["contacts"]
    if not p.exists():
        return {"designers": [], "experts": []}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"designers": [], "experts": []}


def save_contacts(project: str, contacts: dict[str, Any]) -> Path:
    p = project_paths(project)["contacts"]
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "designers": contacts.get("designers", []),
        "experts": contacts.get("experts", []),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
