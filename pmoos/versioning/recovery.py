"""Проверка состава базы и явное восстановление пустого реестра редакций."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import uuid

from ..output import issue_sources as docs
from ..paths import check_directory
from ..pipeline.volnum import file_volume_token, volume_numbers
from . import versions

STALE = "Состав базы или редакции изменились. Закройте окно и проверьте реестр заново."
BUSY = "Дождитесь завершения индексации, сбора данных и подготовки ответов."
_BAD = "Нужен завершённый индекс объекта. Проверьте состояние на вкладке «База»."
_KEEP = "Реестр уже содержит редакции. Восстановление поверх него отключено."
_BROKEN = "Реестр повреждён или относится к другому объекту. Сверьте резервную копию проекта."
_CORE = ("versions.json", "index_state.json", "inventory.json", "content_sigs.json", "bm25_corpus.pkl", "answers.json")


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Повторяющийся ключ в данных проекта. Проверьте резервную копию.")
        result[key] = value
    return result


def _json(path, default=None):
    if not docs._ordinary(path):
        return default
    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_pairs)
    if not isinstance(value, dict):
        raise ValueError("Нарушена структура данных. Проверьте резервную копию.")
    return value


def _read_registry(root, project):
    try:
        data = _json(root / "versions.json")
    except (OSError, ValueError) as exc:
        raise ValueError(_BROKEN) from exc
    if data is not None and (not isinstance(data.get("groups"), dict)
                             or data.get("project") not in (project, "", None)):
        raise ValueError(_BROKEN)
    return data


def _original(root, file):
    path = root / "corr_sources" / "_orig"
    check_directory(path.parent)
    for part in file.split("/"):
        check_directory(path)
        path /= part
    return path


def _snapshot(root, project, names, *, audit=False):
    # Состав подтверждается по байтам. Дата, размер или совпадение имён недостаточны.
    keys = {k: docs._hash(root / k) for k in _CORE}
    # Диагностика с готовым кэшем проверяет коллекцию отдельно.
    # При восстановлении фиксируем обе редакции до окончательной записи.
    missing = not keys["bm25_corpus.pkl"]
    if missing or not audit:
        from ..index.index_audit import local_snapshot
        if local := local_snapshot(root, project, required=missing):
            keys["local"] = local
    originals = {name: (docs._hash(docs._upload(root, name)), docs._hash(_original(root, name)))
                 for name in names}
    return _digest([project, keys, originals]), keys, originals


def _present(value):
    return isinstance(value, str) and bool(value.strip())


def _references(root):
    refs = defaultdict(list)
    for row in _json(root / "answers.json", {}).get("answers") or []:
        number = str(row.get("number") or "").strip()
        for src in row.get("sources") or ():
            name = Path(str(src.get("file") or "").replace("\\", "/")).name.casefold()
            if number and number not in refs[name]:
                refs[name].append(number)
    return refs


def _names(files):
    seen = set()
    for name in files:
        base = docs._relative(name).rsplit("/", 1)[-1].casefold()
        if base in seen:
            raise ValueError("Два файла имеют одинаковое имя в разных папках или регистре. Сверьте оригиналы.")
        seen.add(base)
    return sorted(files, key=str.casefold)


def _token(name):
    stem = Path(name).stem.replace("_", " ")
    stem = re.sub(r"(?<!\d)\d{1,2}\.\d{1,2}\.\d{4}(?!\d)", " ", stem)
    numbers = set(volume_numbers(stem))
    token = file_volume_token(name)
    if len(numbers) > 1 or (numbers and token not in numbers):
        raise ValueError("В имени указаны разные номера томов. Сверьте название с титулом.")
    # Дата или номер договора в имени не являются номером тома.
    explicit = re.search(r"(?<![а-яa-z])том(?:а)?\s*№?\s*\d", stem, re.I)
    if not explicit and token:
        # Допускаем «ООС_6.1_изм» и «6.1.pdf», но не даты и шифры договора.
        return token if re.match(r"^(?:(?:[А-ЯЁA-Z]{2,8})\s+)?" + re.escape(token) + r"(?:\s|$)", stem) else ""
    return token


def _scope(name):
    from ..ingest.supplements import supplement_number
    stem = Path(name).stem.replace("_", " ")
    parts = re.findall(r"(?i)(?<!\w)(приложение|прил\.|участок|часть|ПК|пусковой комплекс)"
                       r"\s*№?\s*([0-9]+(?:\.[0-9]+)*|[А-ЯЁA-Z])\b", stem)
    return (supplement_number(name), tuple((k.casefold(), v.casefold()) for k, v in parts))


def _groups(rows):
    """Связываем варианты одного имени или явно названного тома в пределах раздела."""
    aliases = {}
    parent = list(range(len(rows)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, row in enumerate(rows):
        section = row["section"]
        for kind in ("base", "volume", "sha"):
            value = row[kind]
            if value:
                other = aliases.setdefault((section, _scope(row["file"]), kind, value.casefold()), i)
                parent[find(i)] = find(other)
    result = defaultdict(list)
    for i, row in enumerate(rows):
        result[find(i)].append(row)
    groups = []
    for group in result.values():
        first = group[0]
        tokens = {r["volume"] for r in group if r["volume"]}
        multi = len(group) > 1
        base = ("Том " + next(iter(tokens))) if len(tokens) == 1 else first["base"]
        key = first["section"] + "::" + first["base"]
        if any(g["key"] == key for g in groups):
            key += "::" + _digest(first["file"])[:12]
        groups.append(dict(section=first["section"], key=key, base=base, versions=group, multi=multi))
    return sorted(groups, key=lambda g: (not g["multi"], g["section"], g["base"]))


def _registry_issues(groups, valid):
    by_name = {v["file"].replace("\\", "/"): v for v in valid}
    seen = set()
    errors = []
    for group in groups.values():
        rows = group.get("versions") or []
        current = [v["file"] for v in rows if v.get("is_current") is True]
        if (len(rows) > 1 and len(current) != 1) or (current and group.get("current_file", current[0]) != current[0]):
            errors.append("Проверьте выбор действующей редакции в группе «" + str(group.get("base", "")) + "».")
        for row in rows:
            file = row["file"].replace("\\", "/")
            if file in seen:
                errors.append(f"{file} · повтор в реестре редакций.")
            seen.add(file)
            info = by_name.get(file)
            if info and ((row.get("raw_sha") and row["raw_sha"] != info["sha"])
                         or (row.get("doc_sha") and row["doc_sha"] != info["text_sha"])):
                errors.append(f"{file} · индекс и сохранённая редакция различаются.")
    return errors


def _cover(chunks):
    """Дословная выдержка, а не датировка редакции по случайному году на странице."""
    first = sorted((pl["chunk_index"], pl["loc"], text) for _, text, pl in chunks
                   if pl.get("page_number") in (1, "1") or re.fullmatch(r"стр\.?\s*1", pl["loc"], re.I))
    if not first:
        return ""
    text = "\n".join(" ".join(t.split()) for _, _, t in first)
    if len(text) > 1600:
        text = text[:770] + " […] " + text[-770:]
    return text


def _assess(project, root):
    data = _read_registry(root, project)
    index = _json(root / "index_state.json", {})
    files = index.get("files")
    if (index.get("status") != "done" or index.get("error") or index.get("edition_conflict")
            or index.get("registry_lost") or index.get("state_broken") or index.get("imported_without_base")
            or isinstance(index.get("zip_registry"), dict)
            or not isinstance(files, dict) or not files or index.get("project") not in (None, "", project)):
        raise ValueError(_BAD)
    mismatch = index.get("registry_mismatch") or {}
    if not isinstance(mismatch, dict) or any(mismatch.get(k) for k in ("missing", "extra", "changed")):
        raise ValueError("Список документов расходится с базой. Откройте «База» и проверьте состав индекса.")
    names = _names(files)
    stamp, keys, originals = _snapshot(root, project, names)
    if _json(root / "index_state.json") != index or _read_registry(root, project) != data:
        raise ValueError(STALE)
    signatures = _json(root / "content_sigs.json", {})
    inventory = _json(root / "inventory.json", {})
    if inventory.get("project") not in (project, None, ""):
        raise ValueError("Состав документов относится к другому объекту.")
    object_type = index.get("object_type") or inventory.get("object_type") or (data or {}).get("object_type") or ""
    valid, errors, notices = [], [], []
    if keys["bm25_corpus.pkl"]:
        try:
            corpus = docs._corpus(root / "bm25_corpus.pkl", keys["bm25_corpus.pkl"], check_tokens=True)
        except Exception as exc:
            raise ValueError("Корпус поиска повреждён. Сверьте резервную копию индекса.") from exc
        if keys.get("local"):
            from ..index.index_audit import _vectors, _safe_message
            try:
                status = _vectors(root, project, corpus)
            except Exception as exc:
                raise ValueError(_safe_message(exc)) from exc
            if status["status"] != "match":
                raise ValueError("Состав локальной базы не подтверждён. Сверьте комплект проекта.")
    else:
        from ..index.index_audit import local_documents
        corpus, result = local_documents(root, project, files)
        notices.append(result["note"])
    refs = _references(root)
    registered = (data or {}).get("groups") or {}
    if registered:
        try:
            docs._editions(root, set(), files)
        except (ValueError, KeyError, TypeError, AttributeError):
            errors.append("Состав реестра и индекса расходится. Сохраните действующие решения и сверьте копию.")
    normalized = {docs._relative(name): info for name, info in files.items()}
    context = root, normalized, corpus, set(), signatures
    if set(corpus) - set(normalized):
        errors.append("В корпусе поиска есть дополнительные документы. Проверьте редакцию индекса.")
    counts = sum(len(c) for c in corpus.values())
    for name in names:
        try:
            info = files[name]
            if not isinstance(info, dict) or not _present(info.get("section")) or not docs._sha(info.get("raw_sha")):
                raise ValueError("Нет проверяемого раздела или отпечатка исходного файла.")
            rel = docs._relative(name)
            base = rel.rsplit("/", 1)[-1]
            sha = docs._sha(info["raw_sha"])
            signature = signatures.get(base, {})
            if not isinstance(signature, dict) or (signature.get("raw_sha") and
                                                   docs._sha(signature["raw_sha"]) != sha):
                raise ValueError("Отпечаток исходника в content_sigs.json отличается от реестра.")
            if any(value and value != sha for value in originals[name]):
                raise ValueError("Сохранённый оригинал изменился после индексации.")
            _, _, text_sha, _ = docs._document(project, rel, context)
            number = _token(base)
            valid.append(dict(file=name, section=info["section"], base=versions._base_name(base),
                              answers=refs[base.casefold()],
                              volume=number, sha=sha, text_sha=text_sha, chunks=info["chunks"],
                              saved=any(originals[name]), date=versions._date_from_name(base),
                              label=versions._version_rank(base)[1], version_hint=info.get("version") or ""))
        except (KeyError, ValueError, TypeError, AttributeError, OSError) as exc:
            detail = str(exc) if isinstance(exc, ValueError) else "Проверьте поля и состояние файла."
            errors.append(f"{name} · {detail}")
    for key, count, label in (("total_chunks", counts, "фрагменты"), ("total_files", len(names), "файлы")):
        if key in index and (type(index[key]) is not int or index[key] != count):
            errors.append(f"Не совпадает состав базы ({label}). В индексе {index[key]}, при проверке {count}.")
    for key, count in (("done_chunks", counts), ("done_files", len(names))):
        if key in index and index[key] != count:
            notices.append(f"Счётчик прогресса {key} отличается от состава базы ({index[key]} и {count}).")
    if _snapshot(root, project, names)[0] != stamp:
        raise ValueError(STALE)
    if registered:
        try:
            errors.extend(_registry_issues(registered, valid))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError(_BROKEN) from exc
    groups = _groups(valid)
    for group in groups:
        if group["multi"]:
            for row in group["versions"]:
                row["cover"] = _cover(corpus[docs._relative(row["file"])])
    confirmed = sum(bool(any(originals[f])) and isinstance(files[f], dict)
                    and all(not h or h == docs._sha(files[f].get("raw_sha")) for h in originals[f]) for f in names)
    missing = sum(not any(pair) for pair in originals.values())
    if missing:
        notices.append(f"Без сохранённых оригиналов {missing}. Для них доступны только индекс и извлечённый текст. "
                       "Доступность и содержание подлинников нужно сверить отдельно.")
    reason = _KEEP if registered else ("Есть расхождения. Сверьте подлинники и резервную копию индекса." if errors else "")
    return dict(available=not reason, reason=reason, errors=errors, notices=notices, project=project,
                registry="filled" if registered else ("missing" if data is None else "empty"),
                stamp=stamp, files=len(names), verified=len(valid), originals=confirmed, chunks=counts,
                conflicts=sum(1 for g in groups if g["multi"]), groups=groups, object_type=object_type)


def _prepare(view, body):
    note, choices = body.get("note"), body.get("selections")
    if body.get("confirm") is not True:
        raise ValueError("Подтвердите проверку состава и выбор редакций.")
    if not isinstance(note, str) or not note.strip() or len(note) > 2000 or "\0" in note:
        raise ValueError("Запишите основание решения, до 2000 знаков.")
    required = {g["key"] for g in view["groups"] if g["multi"]}
    if not isinstance(choices, dict) or set(choices) != required:
        raise ValueError("Выберите действующую редакцию в каждой спорной группе.")
    groups, disabled, affected = {}, [], set()
    for group in view["groups"]:
        first = group["versions"][0]["file"]
        key = group["key"]
        current = choices.get(key, first)
        separate = current == {"separate": True} and isinstance(current.get("separate"), bool)
        if not separate and current not in [v["file"] for v in group["versions"]]:
            raise ValueError("Выбранного файла нет в этой группе. Сверьте название.")
        rows = []
        for version in group["versions"]:
            file = version["file"]
            active = separate or current == file
            if not active:
                disabled.append(file)
                affected.update(version["answers"])
            rows.append(dict(file=file, raw_sha=version["sha"], doc_sha=version["text_sha"],
                             rank=versions._version_rank(file)[0], label=version["label"],
                             version_hint=version["version_hint"], date=version["date"], is_current=active))
        if separate:
            for row in rows:
                file = row["file"]
                groups["separate::" + _digest(file)] = dict(section=group["section"], base=Path(file).stem,
                                                           versions=[row], current_file=file)
        else:
            groups[key] = dict(section=group["section"], base=group["base"], versions=rows, current_file=current)
    return groups, disabled, sorted(affected, key=lambda x: (len(x), x))


def _save(root, project, view, body, busy):
    """Резервная копия до атомарной замены. История не зависит от дальнейшего выбора версии."""
    groups, inactive, affected = _prepare(view, body)
    now = datetime.now().astimezone()
    snapshot = now.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:12]
    name = "versions_history/" + snapshot
    names = [v["file"] for g in view["groups"] for v in g["versions"]]
    record = dict(at=now.isoformat(timespec="seconds"), note=body["note"].strip(), previous=view["registry"],
                  stamp=view["stamp"], backup=name, inactive=inactive, affected=affected)
    data = dict(project=project, object_type=view["object_type"], generated_at=record["at"],
                groups=groups, content_warnings=[], recovery=record)
    path, backup = root / "versions.json", root / name
    check_directory(backup.parent)
    backup.parent.mkdir(exist_ok=True)
    backup.mkdir()
    if view["registry"] == "empty":
        if not docs._ordinary(path):
            raise ValueError(STALE)
        (backup / "versions.before.json").write_bytes(path.read_bytes())
    # При отсутствии прежнего файла зафиксировано именно отсутствие, без вымышленного содержимого.
    (backup / "versions.after.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    (backup / "review.json").write_text(json.dumps(view, ensure_ascii=False, indent=2), "utf-8")

    def verify(temp):
        check, fingerprints, _ = _snapshot(root, project, names)
        if busy() or docs._root(project) != root:
            raise ValueError(BUSY)
        if (check != view["stamp"] or docs._hash(backup / "versions.before.json") != fingerprints["versions.json"]
                or _json(backup / "versions.after.json") != data or _json(backup / "review.json") != view
                or _json(temp) != data or docs._hash(path) != fingerprints["versions.json"]):
            raise ValueError(STALE)

    versions._save_versions(path, data, before_replace=verify)
    return dict(ok=True, files=view["files"], groups=len(groups), inactive=inactive, affected=affected, backup=name)


def recover(body, busy):
    from ..paths import existing_project_only
    with existing_project_only():
        return _recover(body, busy)


def _recover(body, busy):
    project, action = body.get("project"), body.get("action")
    if not _present(project) or action not in ("inspect", "apply"):
        raise ValueError("Выберите объект и действие с реестром.")
    root = docs._root(project)
    if busy():
        raise ValueError(BUSY)
    view = _assess(project, root)
    if busy() or docs._root(project) != root:
        raise ValueError(BUSY)
    if action == "inspect":
        return view
    if not view["available"]:
        raise ValueError(view["reason"])
    if body.get("stamp") != view["stamp"]:
        raise ValueError(STALE)
    from ..index.indexer import _WRITE_LOCK
    from ..index.safe_reindex import switch_lock
    from ..pipeline.block1_answers import _ANSWERS_LOCK
    with _ANSWERS_LOCK, versions._versions_lock, _WRITE_LOCK, switch_lock():
        if docs._root(project) != root or busy():
            raise ValueError(BUSY)
        names = [v["file"] for g in view["groups"] for v in g["versions"]]
        if _snapshot(root, project, names)[0] != view["stamp"]:
            raise ValueError(STALE)
        return _save(root, project, view, body, busy)
