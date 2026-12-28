"""Менеджер версий разделов ПД (МОДУЛЬ 1, требование «таблица + граф изменений с датами»).

Один и тот же раздел приходит много раз: исходный, по замечаниям, финальный.
Группируем версии по «базовому имени» (без маркеров корр/изм/v2/финал и дат) и
по сходству содержимого. Для каждой версии храним дату (из имени файла, иначе
mtime) и метку (исходная/откорректированная/актуальная).

Результат пишем в project/versions.json и отдаём данные для визуального графа
изменений во времени.
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from ..paths import project_paths
from ..ingest.sections import classify_filename, detect_version_hint, section_scheme
from ..ingest.dedup import simhash_similarity, minhash_similarity


def _content_sim(a: dict, b: dict) -> float:
    """Сходство содержимого двух подписей: sha256→1.0; иначе MinHash; иначе SimHash."""
    if a.get("sha256") and a.get("sha256") == b.get("sha256"):
        return 1.0
    if a.get("minhash") and b.get("minhash"):
        return minhash_similarity(a["minhash"], b["minhash"])
    if a.get("simhash") is not None and b.get("simhash") is not None:
        return simhash_similarity(a["simhash"], b["simhash"])
    return 0.0


# ───────── контентные подписи (пункт 4: различать версии по содержимому) ─────────
def _content_sigs_path(project: str) -> Path:
    return project_paths(project)["root"] / "content_sigs.json"


def load_content_sigs(project: str) -> dict[str, dict]:
    p = _content_sigs_path(project)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def save_content_sig(project: str, file_name: str, sig: dict) -> None:
    """Сохранить подпись содержимого файла (вызывается индексатором). Файлы не
    хранятся — только подпись {sha256, simhash, n_chars}."""
    p = _content_sigs_path(project)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = load_content_sigs(project)
    data[file_name] = sig
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _apply_content_analysis(project: str, groups: dict[str, dict]) -> list[str]:
    """Сверить версии по содержимому. Возвращает предупреждения и аннотирует группы.

    • в группе (один раздел/имя) версии с НИЗКИМ сходством содержимого помечаются
      «похожее имя, но разное содержимое»;
    • файлы из РАЗНЫХ групп с почти одинаковым содержимым → «дубликат под другим
      именем» (sha256 совпал или SimHash-сходство высокое)."""
    sigs = load_content_sigs(project)
    if not sigs:
        return []
    warnings: list[str] = []
    DUP, DIFF = 0.85, 0.40  # пороги сходства (MinHash≈Жаккар)

    # внутри групп: расхождение содержимого у «версий»
    for g in groups.values():
        files = [v["file"] for v in g["versions"] if v["file"] in sigs]
        for i in range(len(files)):
            for j in range(i + 1, len(files)):
                sim = _content_sim(sigs[files[i]], sigs[files[j]])
                if sim < DIFF:
                    note = (f"⚠ «{files[i]}» и «{files[j]}» похожи по имени, "
                            f"но содержимое разное (сходство {sim:.0%}) — возможно, это разные документы")
                    g.setdefault("content_notes", []).append(note)
                    warnings.append(note)

    # между группами: одинаковое содержимое под разными именами
    flat = [(g["versions"], gk) for gk, g in groups.items()]
    all_files = [(v["file"], sigs[v["file"]]) for vers, _ in flat for v in vers if v["file"] in sigs]
    for i in range(len(all_files)):
        for j in range(i + 1, len(all_files)):
            (fa, sa), (fb, sb) = all_files[i], all_files[j]
            if fa == fb:
                continue
            sim = _content_sim(sa, sb)
            if sim >= DUP:
                warnings.append(f"ℹ «{fa}» и «{fb}» — почти идентичное содержимое "
                                f"({sim:.0%}); вероятно дубликат под другим именем")
    return warnings


# Слова-маркеры версий и их «вес» (чем больше — тем новее).
_RANK_WORDS: list[tuple[tuple[str, ...], int, str]] = [
    (("исходн", "первичн", "orig", "original"), 0, "исходная"),
    (("черновик", "draft"), 1, "черновик"),
    (("корр", "корректир", "изм", "испр", "revised", "rev", "правк", "ред", "редакц"), 2, "откорректированная"),
    (("финал", "итог", "final", "актуальн", "действ"), 3, "актуальная"),
]
_VNUM_JOIN = re.compile(r"^(?:[vв]|изм|ред|версия|вер)\.?(\d{1,2})$", re.I)
_VMARK_TOK = {"v", "в", "изм", "ред", "версия", "вер"}


def _version_rank(filename: str) -> tuple[int, str]:
    stem = Path(filename).stem
    tokens = [t.lower() for t in re.split(r"[\s_\-.]+", stem) if t]
    rank, label = 0, "исходная"
    for t in tokens:
        for prefixes, r, lbl in _RANK_WORDS:
            if any(t.startswith(p) for p in prefixes) and r >= rank:
                rank, label = r, lbl
    # явная нумерация версий (v2, изм2, ред.3, либо «v» «2» раздельно)
    explicit = 0
    for i, t in enumerate(tokens):
        m = _VNUM_JOIN.match(t)
        if m:
            explicit = max(explicit, int(m.group(1)))
        elif t in _VMARK_TOK and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            explicit = max(explicit, int(tokens[i + 1]))
    if explicit:
        rank = max(rank, 2) + explicit
    return rank, label


_DATE_PATTS = [
    (re.compile(r"(20\d{2})[._-](\d{2})[._-](\d{2})"), "%Y-%m-%d"),
    (re.compile(r"(\d{2})[._-](\d{2})[._-](20\d{2})"), "%d-%m-%Y"),
    (re.compile(r"(\d{2})\.(\d{2})\.(20\d{2})"), "%d-%m-%Y"),
]

# Полные даты и одиночный год — удаляются из базового имени.
_DATE_FULL_A = re.compile(r"20\d{2}[._\-]\d{1,2}[._\-]\d{1,2}")
_DATE_FULL_B = re.compile(r"\d{1,2}[._\-]\d{1,2}[._\-]20\d{2}")
_YEAR = re.compile(r"20\d{2}")
# Токен — слово-маркер версии (исходн/корр/финал/изм/…), без цифр.
_MARK_WORD_TOK = re.compile(
    r"^(?:исходн|первичн|orig|original|корр|корректир|изм|испр|revised|rev|правк|"
    r"финал|итог|final|актуальн|действ|draft|черновик|редакц|ред|версия|вер)[а-яёa-z]*$",
    re.I,
)
# Токен «маркер+номер» слитно: v2, в3, изм2, ред3.
_MARK_NUM_TOK = re.compile(r"^(?:[vв]|изм|ред|rev|версия|вер)\d{1,2}$", re.I)
_PURE_NUM = re.compile(r"^\d{1,2}$")


def _base_name(filename: str) -> str:
    """Базовое имя раздела без маркеров версий и дат.

    НЕ удаляем номера томов («том 6.1» vs «том 6.2» — разные тома, разные
    группы), но удаляем «изм.2», «v3», «корр», «финал», даты — это версии
    ОДНОГО документа. Работаем по токенам, т.к. подчёркивание ломает \\b.
    """
    stem = Path(filename).stem
    stem = _DATE_FULL_A.sub(" ", stem)
    stem = _DATE_FULL_B.sub(" ", stem)
    stem = _YEAR.sub(" ", stem)
    tokens = re.split(r"[\s_\-.]+", stem)
    out: list[str] = []
    skip_num = False
    for t in tokens:
        if not t:
            continue
        tl = t.lower()
        if _MARK_WORD_TOK.match(tl):
            skip_num = True            # съесть номер версии, если идёт следом
            continue
        if _MARK_NUM_TOK.match(tl):
            skip_num = False
            continue
        if skip_num and _PURE_NUM.match(tl):
            skip_num = False           # это был номер версии (изм 2)
            continue
        skip_num = False
        out.append(tl)
    return " ".join(out) or stem.lower()


def _date_from_name(filename: str) -> str | None:
    for patt, fmt in _DATE_PATTS:
        m = patt.search(filename)
        if m:
            try:
                if fmt == "%Y-%m-%d":
                    dt = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                else:
                    dt = datetime(int(m.group(3)), int(m.group(2)), int(m.group(1)))
                return dt.date().isoformat()
            except Exception:
                continue
    return None


_versions_lock = threading.RLock()


def registry_revision(path):
    """Запись и чтение признака смены редакции не должны мешать друг другу на Windows."""
    from ..file_revision import file_revision
    with _versions_lock:
        return file_revision(path)


def _read_versions(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ValueError("Не удалось прочитать реестр редакций. Проверьте копию объекта.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("groups"), dict):
        raise ValueError("Нарушена структура реестра редакций. Проверьте копию объекта.")
    return data


def _save_versions(path, data):
    from tempfile import NamedTemporaryFile
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                            delete=False, prefix=".versions-") as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        # Пока другой процесс завершает чтение, Windows может отказать
        # в замене. При изменении самого реестра чужой выбор не затираем.
        import time
        try:
            original = path.read_bytes()
        except FileNotFoundError:
            original = None
        for attempt in range(5):
            try:
                temp.replace(path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.05)
                try:
                    current = path.read_bytes()
                except FileNotFoundError:
                    current = None
                if current != original:
                    raise ValueError("Редакции изменились. Обновите список версий.") from None
    finally:
        temp.unlink(missing_ok=True)


def analyze_versions(project: str, *, object_type: str = "площадной", preview=False) -> dict[str, Any]:
    """Не пересоздавать реестр индекса по временному каталогу при просмотре."""
    from ..index.indexer import read_state
    with _versions_lock:
        paths = project_paths(project)
        old = _read_versions(paths["versions"])
        state = read_state(project)
        if state.get("state_broken"):
            if old is not None:
                return old
            raise ValueError("Индекс недоступен. Проверьте копию проекта перед определением редакций.")
        indexed = {Path(name).name for name in state.get("files") or {}}
        registered = {v["file"].replace("\\", "/").rsplit("/", 1)[-1]
                      for g in (old or {}).get("groups", {}).values() for v in g["versions"]}
        if preview and indexed:
            if old and registered and indexed.issubset(registered):
                return old
            if not registered and (old is not None or len(indexed) > 1):
                return dict(project=project, groups={}, object_type=object_type,
                            content_warnings=["Индекс есть, но реестр редакций отсутствует или пуст. "
                                              "Нажмите «Проверить реестр редакций» или восстановите versions.json из копии проекта."])
        data = _analyze_uploads(project, object_type=object_type)
        def files(group):
            return sorted(v["file"] for v in group["versions"])
        present = {name for group in data["groups"].values() for name in files(group)}
        known = indexed | registered
        # Восстановленные группы могут связывать разные имена по номеру
        # тома. Повторный анализ тех же файлов не должен разъединять выбор.
        if old and old.get("recovery") and present == registered == indexed:
            return old
        if not known.issubset(present) or (preview and indexed and present - known):
            if old is not None:
                if preview and indexed - registered:
                    return dict(old, content_warnings=[*(old.get("content_warnings") or []),
                                "Индекс и реестр редакций расходятся. Сохранены прежние группы. "
                                "Сверьте состав проекта и восстановите недостающие документы."])
                return old
            # Восстановленный объект без реестра. Не объявляем неполный набор актуальным.
            return dict(project=project, groups={}, object_type=object_type,
                        content_warnings=["Не все файлы индекса есть в загрузках. "
                                          "Для выбора редакций восстановите реестр из копии проекта."])
        if old is not None:
            for key, group in data["groups"].items():
                previous = old["groups"].get(key)
                if not previous or files(previous) != files(group):
                    continue
                chosen = previous.get("current_file")
                if chosen in files(group):
                    group["current_file"] = chosen
                    for v in group["versions"]:
                        v["is_current"] = v["file"] == chosen
            if {k: v for k, v in old.items() if k != "generated_at"} == {
                    k: v for k, v in data.items() if k != "generated_at"}:
                return old
        if _read_versions(paths["versions"]) != old:
            raise ValueError("Список редакций изменился. Откройте его заново.")
        if present:
            _save_versions(paths["versions"], data)
        return data


def register_supplements(project: str, state: dict, files: list[Path]) -> None:
    """Дополнить только полные группы адресных догрузок после индексации.

    Обычные тома могли быть удалены ещё в прошлом сеансе. Пересоздавать
    весь реестр по оставшимся файлам нельзя даже при успешной индексации.
    """
    from ..ingest.supplements import supplement_number

    additions = [fp for fp in files if supplement_number(fp.name)]
    if not additions:
        return
    paths = project_paths(project)
    indexed = {}
    expected = {}
    for rel, info in state["files"].items():
        number = supplement_number(rel)
        if number:
            path = rel.replace("\\", "/")
            indexed[path] = info
            name = path.rsplit("/", 1)[-1]
            expected.setdefault((number, _base_name(name)), []).append(name)
    ready = set()
    for fp in additions:
        info = indexed.get(fp.relative_to(paths["uploads"]).as_posix())
        if (isinstance(info, dict) and info.get("status") == "done"
                and type(info.get("chunks")) is int and info["chunks"] > 0
                and re.fullmatch(r"[a-fA-F0-9]{64}", str(info.get("raw_sha") or ""))):
            ready.add(fp.name)
    if not ready:
        return
    current = _analyze_uploads(project, object_type=state.get("object_type") or "площадной",
                               files=additions)
    with _versions_lock:
        path = paths["versions"]
        old = _read_versions(path)
        groups = dict((old or {}).get("groups", {}))
        owners = {v["file"]: key for key, g in groups.items() for v in g["versions"]}
        changed = False
        for key, group in current["groups"].items():
            rows = group["versions"]
            names = {v["file"] for v in rows}
            number = supplement_number(rows[0]["file"])
            # В индексе могла остаться прежняя редакция после очистки. Частичный
            # список не превращаем в новую группу даже при отсутствии versions.json.
            if (not names.issubset(ready) or len(names) != len(rows)
                    or sorted(names) != sorted(expected.get((number, group["base"]), []))
                    or any(name in owners and owners[name] != key for name in names)):
                continue
            previous = groups.get(key)
            if previous:
                # Ни пропажа исходника, ни повторный запуск не меняют известный выбор.
                known = {v["file"] for v in previous["versions"]}
                if not known < names:
                    continue
                if len(known) > 1:
                    active = [v["file"] for v in previous["versions"] if v.get("is_current")]
                    if len(active) != 1 or previous.get("current_file", active[0]) != active[0]:
                        continue
                    chosen = active[0]
                    group["current_file"] = chosen
                    for row in rows:
                        row["is_current"] = row["file"] == chosen
            groups[key] = group
            changed = True
        if not changed:
            return
        warnings = list((old or {}).get("content_warnings") or [])
        warnings.extend(note for note in current["content_warnings"] if note not in warnings)
        data = dict(old or current, groups=groups, content_warnings=warnings,
                    generated_at=current["generated_at"])
        if _read_versions(path) != old:
            raise ValueError("Список редакций изменился. Повторите индексацию.")
        _save_versions(path, data)


def _analyze_uploads(project: str, *, object_type: str, files=None) -> dict[str, Any]:
    """Группирует файлы из tmp_uploads по разделам и версиям.

    Файлы не сохраняются (требование пользователя): читаем только имена и mtime.
    """
    paths = project_paths(project)
    up = paths["uploads"]
    from ..ingest.inventory import load_inventory
    from ..index.indexer import read_state
    inv = load_inventory(project) or {}
    scheme = section_scheme(read_state(project), inv)
    overrides = inv.get("overrides") or {}
    groups: dict[str, dict[str, Any]] = {}
    if up.exists():
        for fp in sorted(up.rglob("*") if files is None else files):
            if not fp.is_file():
                continue
            name = fp.name
            cls = classify_filename(name, object_type, top=1, scheme=scheme)
            section = overrides.get(str(fp.relative_to(up)))
            if not section or section == "UNKNOWN":
                section = cls[0]["code"] if cls else "UNKNOWN"
            base = _base_name(name)
            gkey = f"{section}::{base}"
            rank, label = _version_rank(name)
            date = _date_from_name(name)
            if not date:
                try:
                    date = datetime.fromtimestamp(fp.stat().st_mtime).date().isoformat()
                except Exception:
                    date = None
            g = groups.setdefault(gkey, {"section": section, "base": base, "versions": []})
            g["versions"].append({
                "file": name, "rank": rank, "label": label,
                "date": date, "version_hint": detect_version_hint(name) or "",
            })

    # пометить актуальную версию в каждой группе
    for g in groups.values():
        vers = sorted(g["versions"], key=lambda v: (v["rank"], v.get("date") or ""))
        for v in vers:
            v["is_current"] = False
        if vers:
            vers[-1]["is_current"] = True
            vers[-1]["label"] = vers[-1]["label"] if vers[-1]["label"] != "исходная" else "актуальная"
        g["versions"] = vers
        g["current_file"] = vers[-1]["file"] if vers else None

    # сверка версий по содержимому (если есть подписи после индексации)
    content_warnings = _apply_content_analysis(project, groups)

    result = {"project": project, "object_type": object_type, "groups": groups,
              "content_warnings": content_warnings,
              "generated_at": datetime.now().isoformat(timespec="seconds")}
    return result


def set_current_version(project: str, group_key: str, filename: str) -> dict:
    with _versions_lock:
        return _choose_version(project, group_key, filename)


def _choose_version(project: str, group_key: str, filename: str) -> dict:
    """Пользователь вручную выбирает актуальную версию (требование: дать выбрать)."""
    paths = project_paths(project)
    data = json.loads(paths["versions"].read_text(encoding="utf-8-sig"))
    if data.get("recovery"):
        from .recovery import _assess, STALE
        view = _assess(project, paths["root"])
        if view["errors"] or _read_versions(paths["versions"]) != data:
            raise ValueError(STALE)
    g = data["groups"].get(group_key)
    if not g or not any(v["file"] == filename for v in g["versions"]):
        raise ValueError("Такой редакции в группе документов больше нет. Обновите список версий.")
    for v in g["versions"]:
        v["is_current"] = (v["file"] == filename)
    g["current_file"] = filename
    _save_versions(paths["versions"], data)
    return data


def inactive_sources(a: dict, excluded) -> list[str]:
    """Источники уже готового ответа, отключённые при выборе другой редакции."""
    excluded = {str(f).replace("\\", "/").casefold() for f in excluded}
    return sorted({s["file"] for s in a.get("sources") or [] if isinstance(s, dict)
                   and s.get("file") and (str(s["file"]).replace("\\", "/").casefold() in excluded
                       or str(s["file"]).replace("\\", "/").rsplit("/", 1)[-1].casefold() in excluded)})


def inactive_files(project: str) -> set[str]:
    """Файлы НЕАКТУАЛЬНЫХ версий (в группах, где версий ≥ 2, все кроме
    выбранной «актуальной»). Поиск и ответы их не используют (v0.48, ТЗ:
    «если 2 версии — старая и откорректированная — это должно быть видно и
    выбрано, что использовать»)."""
    paths = project_paths(project)
    p = paths["versions"]
    if not p.exists():
        return set()
    try:
        with _versions_lock:
            data = json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:  # noqa: BLE001
        return set()
    out: set[str] = set()
    for g in (data.get("groups") or {}).values():
        vers = g.get("versions") or []
        for v in vers:
            if (v.get("is_current") is False
                    or (g.get("current_file") and g["current_file"] != v["file"])
                    or (len(vers) > 1 and v.get("is_current") is not True)):
                out.add(v["file"])
                if data.get("recovery"):
                    # Имена при восстановлении уникальны и без пути. Поиск хранит путь,
                    # карточки прежнего формата и таблицы могут хранить только имя.
                    rel = v["file"].replace("\\", "/")
                    out.update((rel, rel.replace("/", "\\"), rel.rsplit("/", 1)[-1]))
    return out


def change_timeline(project: str) -> list[dict]:
    """Плоский список событий версий для графа изменений во времени."""
    paths = project_paths(project)
    if not paths["versions"].exists():
        return []
    data = json.loads(paths["versions"].read_text(encoding="utf-8-sig"))
    events = []
    for gkey, g in data.get("groups", {}).items():
        for v in g["versions"]:
            events.append({
                "group": gkey, "section": g["section"], "file": v["file"],
                "date": v.get("date"), "label": v["label"],
                "is_current": v.get("is_current", False),
            })
    events.sort(key=lambda e: (e.get("date") or "", e["section"]))
    return events
