"""Проверка редакции книги для выбора показателя и подготовки документа."""

from __future__ import annotations

import hashlib
import json
import re
import stat
from functools import lru_cache
from pathlib import Path

from ..file_revision import file_revision
from ..ingest import workbook
from ..ingest.chunking import deterministic_id
from ..paths import check_directory, is_link_like, project_paths, valid_component

_RETRY = "Проверьте редакцию и соберите показатели из базы заново."
_REINDEX = "В загрузках другая редакция книги. Проверьте комплект исходников перед переиндексацией."
_UNAVAILABLE = "Не удалось сверить книгу с индексом. Проверьте файлы проекта."
_NO_PROOF = "У показателя нет подтверждения текущей редакции Excel."


def is_book(source: dict) -> bool:
    return str(source.get("file") or "").lower().endswith(workbook.EXTENSIONS) or "excel_rule" in source


def _signature(key, value, unit, source):
    # Привязка проверяется и после переноса проекта. В неё не входят пути на диске.
    fields = (
        "file",
        "section",
        "loc",
        "excel_rule",
        "raw_sha",
        "doc_sha",
        "chunk_index",
        "chunk_id",
        "quote",
        "excel_text",
    )
    data = [key, value, unit] + [source.get(k) for k in fields]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode("utf-8")).hexdigest()


def proof(key, candidate, source):
    if "excel_rule" in candidate:
        for name in ("excel_rule", "raw_sha", "doc_sha", "chunk_index", "chunk_id", "excel_text"):
            source[name] = candidate[name]
        source["excel_proof"] = _signature(key, candidate["value"], candidate["unit"], source)


def _identity(source):
    index = source.get("chunk_index")
    return (
        type(index) is int
        and index >= 0
        and isinstance(source.get("excel_text"), str)
        and bool(source["excel_text"].strip())
        and isinstance(source.get("loc"), str)
        and bool(source["loc"])
        and deterministic_id(source["file"], source["loc"], str(index), source["excel_text"])
        == source.get("chunk_id")
    )


def point(payload, point_id):
    detail = dict(
        excel_rule=workbook.RULE,
        raw_sha=payload.get("raw_sha"),
        doc_sha=payload.get("doc_sha"),
        chunk_index=payload.get("chunk_index"),
        excel_text=payload.get("text"),
        chunk_id=str(point_id),
    )
    if not _identity(dict(file=payload["file"], loc=payload.get("loc"), **detail)):
        raise ValueError("Не удалось подтвердить адрес фрагмента Excel. Проверьте индекс.")
    return detail


def _digest(root: Path, name: str):
    path = root
    for part in name.replace("\\", "/").split("/"):
        if not valid_component(part):
            raise ValueError(_UNAVAILABLE)
        check_directory(path)
        path = path / part
    try:
        info = path.lstat()
    except FileNotFoundError:
        # После успешной индексации настройки допускают очистку временных загрузок.
        return None
    if is_link_like(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError(_UNAVAILABLE)
    before = file_revision(path)
    result = _read_book(path, before)
    if before != file_revision(path):
        raise ValueError(_UNAVAILABLE)
    return result


@lru_cache(maxsize=64)
def _read_book(path, revision):
    # При нескольких поисках за главу заново читаем содержимое только при
    # смене файла. Метка включает время изменения NTFS, даже при возврате mtime.
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        result = digest.hexdigest()
    if revision != file_revision(path):
        raise ValueError(_UNAVAILABLE)
    return result


def check_uploads(project, state):
    """Поиск и новый раздел могут получить Excel и вне реестра показателей."""
    for name, info in (state.get("files") or {}).items():
        if not name.lower().endswith(workbook.EXTENSIONS) or info.get("status") != "done":
            continue
        try:
            actual = _digest(project_paths(project)["uploads"], name)
        except (ValueError, OSError) as exc:
            raise ValueError(f"{_UNAVAILABLE} {name}") from exc
        if actual and actual != info.get("raw_sha"):
            raise ValueError(f"{_REINDEX} {name}")


class Editions:
    """Один снимок реестра и одно чтение каждой нужной книги за сверку."""

    def __init__(self, project):
        from ..index.reindex_guard import GuardError, read_state_strict
        from ..index.registry_sync import pending
        from ..versioning.versions import inactive_files
        from ..versioning.selection import EditionError

        self.files = {}
        self.digests = {}
        try:
            state = read_state_strict(project)
            if state.get("edition_conflict") or pending(state) or not isinstance(state.get("files"), dict):
                return
            self.root = project_paths(project)["uploads"]
            self.inactive = {str(f).replace("\\", "/").casefold() for f in inactive_files(project)}
            self.files = state["files"]
        except (OSError, ValueError, TypeError, GuardError, EditionError):
            return

    def reason(self, source, key, value, unit):
        if not is_book(source):
            return ""
        name = source.get("file")
        if not isinstance(name, str) or not name.lower().endswith(workbook.EXTENSIONS):
            return _NO_PROOF
        if workbook.outdated(name, source):
            return "В старой книге могли быть скрытые значения. Проверьте индекс Excel."
        if not source.get("excel_proof") or source["excel_proof"] != _signature(key, value, unit, source):
            return _NO_PROOF
        info = self.files.get(name)
        if not isinstance(info, dict) or info.get("status") != "done" or info.get("error"):
            return _UNAVAILABLE
        if (
            workbook.outdated(name, info)
            or not _identity(source)
            or type(info.get("chunks")) is not int
            or source["chunk_index"] >= info["chunks"]
            or info.get("section") != source.get("section")
        ):
            return _NO_PROOF
        for field in ("raw_sha", "doc_sha"):
            if not re.fullmatch("[0-9a-f]{64}", str(info.get(field))) or source.get(field) != info[field]:
                return "Изменилась редакция книги Excel."
        rel = name.replace("\\", "/").casefold()
        if rel in self.inactive or rel.rsplit("/", 1)[-1] in self.inactive:
            return "Для проекта выбрана другая редакция книги."
        if name not in self.digests:
            try:
                self.digests[name] = _digest(self.root, name)
            except (ValueError, OSError):
                self.digests[name] = ""
        actual = self.digests[name]
        if actual == "":
            return _UNAVAILABLE
        if actual and actual != info["raw_sha"]:
            return _REINDEX
        return ""


def _other_complexes(project, prior, variants):
    """По титулам листов оставляем подтверждения только независимых ПК."""
    from ..pipeline.volumes import pk_of, volume_token

    old_pk = pk_of(volume_token(prior.get("file")), project)
    if not old_pk:
        return []
    kept = []
    for v in variants:
        sources = [
            s
            for s in v.get("sources", [])
            if pk_of(volume_token(s.get("file")), project) not in (None, old_pk)
        ]
        if sources:
            kept.append(dict(v, sources=sources, count=len(sources)))
    return kept


def review(project, reg):
    """Только представление. Не переписывать файл, не менять решение специалиста."""
    editions = None
    for key, rec in (reg.get("indicators") or {}).items():
        if not isinstance(rec, dict):
            continue
        prov = rec.get("provenance") or {}
        variants = rec.get("variants") or []
        if not is_book(prov) and not any(is_book(s) for v in variants for s in (v.get("sources") or [])):
            continue
        if editions is None:
            editions = Editions(project)
        unit = rec.get("unit", "")
        reason = editions.reason(prov, key, rec.get("value"), unit)
        changed = ""
        valid = []
        for variant in variants:
            sources = variant.get("sources") or []
            current = []
            for src in sources:
                issue = editions.reason(src, key, variant.get("value"), variant.get("unit") or unit)
                if issue:
                    changed = changed or issue
                else:
                    current.append(src)
            if len(current) == len(sources):
                valid.append(variant)
            elif current:
                item = dict(variant, sources=current, count=len(current))
                if current[0] != sources[0]:
                    item.pop("scan", None)
                valid.append(item)
        rec["variants"] = valid
        if (
            not reason
            and is_book(prov)
            and not any(v.get("value") == rec.get("value") and prov in v.get("sources", []) for v in valid)
        ):
            reason = "Сбор не подтвердил это значение на прежнем листе."
        if not (reason or changed):
            continue
        message = reason or changed
        if reason and rec.get("source") != "manual":
            rec["excel_blocked"] = True
            if valid:
                from ..pipeline.volumes import temporary_pk_scheme

                with temporary_pk_scheme():
                    rec["other_complexes"] = _other_complexes(project, prov, valid)
            rec.pop("scan", None)
            if rec.get("source") != "chosen":
                rec["previous_value"] = rec.get("value", "")
                rec.update(value="", source=None, provenance={})
            message += " До подтверждения значение не передаётся в новый документ."
        if valid and reason:
            message += " Сверьте его с новыми вариантами и подтвердите выбор."
        elif _REINDEX not in message:
            message += " " + _RETRY
        if rec.get("source") == "manual":
            message = "Введённое вручную значение сохранено. Проверка касается вариантов из Excel. " + message
        rec["excel_review"] = message
        if rec.get("source") not in ("manual", "chosen"):
            rec["conflict"] = len(valid) > 1


def for_documents(indicators):
    """Не передавать устаревшие показатели из карточки в генерацию."""
    result = indicators.copy()
    for key, row in indicators.items():
        if not isinstance(row, dict):
            continue
        prov = row.get("provenance") or {}
        if row.get("source") != "manual" and (
            row.get("excel_blocked") or is_book(prov) and not prov.get("excel_proof")
        ):
            # При спорном выборе не подставлять в паспорт ПК другой вариант за специалиста.
            result[key] = dict(
                row, value="", provenance={}, source=None, variants=row.get("other_complexes", [])
            )
            # Паспорт повторно применяет фильтр после проверки активных томов.
            # Не восстанавливать уже исключённые этим отбором варианты.
            result[key].pop("other_complexes", None)
            result[key].pop("excel_blocked", None)
            result[key].pop("previous_value", None)
    return result
