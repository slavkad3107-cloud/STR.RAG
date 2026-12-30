"""Быстрый просмотр исходного листа без выбора другой редакции или одноимённого файла."""
from __future__ import annotations

import hashlib
import json
import re

from . import issue_sources as sources, source_page as page


_STALE = "Источник карточки не совпадает с текущей редакцией. Сверьте документ и обновите ответ."
_CHANGED = "Файл, индекс или редакция изменились при открытии листа. Проверьте источник заново."
_NOT_INDEXED = "Содержимое файла изменилось после индексации. Обновите базу и переспросите замечание."


def _metadata(root, name, stamp):
    if not stamp or stamp[2] > page._MAX_INDEX_BYTES:
        raise ValueError(page._BAD_INDEX)
    try:
        value = json.loads(page._read(root, name, stamp).decode("utf-8-sig"), object_pairs_hook=page._unique)
    except (OSError, ValueError) as exc:
        raise ValueError(f"Не удалось проверить {name}. Проверьте индекс и редакции объекта.") from exc
    if not isinstance(value, dict):
        raise ValueError(page._BAD_INDEX)
    return value


def _active(root, name, files, stamp, project):
    if stamp is None:  # Первые версии программы не сохраняли versions.json.
        return
    versions = _metadata(root, "versions.json", stamp)
    try:
        # Штатный старый реестр записывал только имя. Восстановленный может
        # хранить весь путь. Не заменяем один полный путь другим по имени.
        names = [sources._relative(v["file"]).casefold() for g in versions["groups"].values()
                 for v in g["versions"]]
        key = name.casefold()
        base = key.rsplit("/", 1)[-1]
        if key not in names and base in names:
            if sum(f.replace("\\", "/").casefold().rsplit("/", 1)[-1] == base for f in files) != 1:
                raise ValueError("Одноимённые документы в разных папках.")
            key = base
        disabled = sources._editions(root, (), [key], exact=True, project=project)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("Не удалось подтвердить путь и редакцию в реестре. Проверьте версии документов.") from exc
    if key in disabled or base in disabled:
        raise ValueError("Эта редакция отключена. Проверьте текущий источник.")


def _references(answer, name, loc):
    if answer is None:  # Прежний запрос без номера замечания.
        return []
    refs = [answer.get("edit_was_src"), *(answer.get("sources") or []), *(answer.get("retrieved_sources") or [])]
    matches = [r for r in refs if isinstance(r, dict) and str(r.get("file") or "").replace("\\", "/") == name
               and (r.get("loc") or "") == loc]
    if not matches:
        raise ValueError("Этого листа нет в текущей карточке. Откройте замечание заново.")
    return matches


def _check_text_signature(project, root, index, info, name, refs, before):
    """Подпись извлечённого текста не равна подписи исходных байтов."""
    wanted = {sources._sha(r["doc_sha"]) for r in refs if r.get("doc_sha")}
    if not wanted:
        return
    if len(wanted) != 1 or "" in wanted:
        raise ValueError(_STALE)
    signed = {sources._sha(info["doc_sha"])} if info.get("doc_sha") else set()
    leaf = name.rsplit("/", 1)[-1]
    # content_sigs.json хранит только имя без папки. При совпадении имён
    # нужна подпись из точного пути в индексе либо из проверенного корпуса.
    if before["content_sigs.json"] and sum(
            k.replace("\\", "/").rsplit("/", 1)[-1].casefold() == leaf.casefold() for k in index["files"]) == 1:
        sig = _metadata(root, "content_sigs.json", before["content_sigs.json"]).get(leaf, {})
        if not isinstance(sig, dict):
            raise ValueError(_STALE)
        if sig.get("doc_sha"):
            signed.add(sources._sha(sig["doc_sha"]))
    if not signed and before["bm25_corpus.pkl"]:
        context = sources._index(project, index, ())
        signed.add(sources._document(project, name, context)[2])
    if wanted != signed:
        raise ValueError(_STALE)


def _pdf(root, rel, stamp, digest, number):
    page.check_size(stamp[2])
    with page._PDF_LOCK:
        try:
            data = page._read(root, rel, stamp)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(_NOT_INDEXED)
            if not data.startswith(b"%PDF-"):
                raise ValueError("В выбранном файле не найден заголовок PDF.")
            _, png = page._render(data, number, binary=True)
            page._unchanged(root, rel, stamp, digest)
        except OSError as exc:
            raise ValueError(_CHANGED) from exc
    return png


def render(project, name, loc, answer):
    from ..data import registry
    from ..index.indexer import _file_sha256
    from .source_review import _page

    name = sources._relative(name)
    refs = _references(answer, name, loc)
    root = sources._root(project)
    rel = "tmp_uploads/" + name
    watched = [rel, "index_state.json", "versions.json"]
    if any(r.get("doc_sha") for r in refs):
        watched.extend(("content_sigs.json", "bm25_corpus.pkl"))
    before = {p: page._inspect(root, p) for p in watched}
    if not before[rel]:
        raise FileNotFoundError("Исходный файл недоступен. Сверьте сохранённую выдержку с оригиналом.")
    index = _metadata(root, "index_state.json", before["index_state.json"])
    files = index.get("files")
    # В ранних индексах статус всего запуска не записывался.
    if index.get("status", "done") != "done" or index.get("error") or not isinstance(files, dict):
        raise ValueError(page._BAD_INDEX)
    matches = [(k.replace("\\", "/"), v) for k, v in files.items()
               if k.replace("\\", "/").casefold() == name.casefold()]
    if len(matches) != 1 or matches[0][0] != name:
        raise ValueError("В индексе не найден единственный файл по этому пути. Сверьте источник вручную.")
    info = matches[0][1]
    if not isinstance(info, dict) or info.get("status", "done") != "done" or info.get("error"):
        raise ValueError(page._BAD_INDEX)
    _active(root, name, files, before["versions.json"], project)
    digest = sources._sha(info.get("raw_sha"))
    if not digest:
        raise ValueError("В индексе нет контрольной суммы оригинала. Обновите индекс и сверьте лист.")
    pdf = name.lower().endswith(".pdf")
    number = _page(loc or "") if pdf else None
    for ref in refs:
        if (ref.get("source_conflict") or ref.get("error")
                or ref.get("status") in ("error", "deleted", "skipped", "empty")
                or any(ref.get(k) and sources._sha(ref[k]) != digest for k in ("raw_sha", "sha256"))
                or ref.get("version") and ref["version"] != info.get("version")
                or ref.get("section") and info.get("section") and ref["section"] != info["section"]
                or pdf and ref.get("page_number") is not None and str(number) != str(ref["page_number"])):
            raise ValueError(_STALE)
    _check_text_signature(project, root, index, info, name, refs, before)
    if pdf:
        # У старых источников перед «стр.» могло стоять название раздела.
        if not number and (found := re.search(r"\bстр\.\s*(\d{1,7})\b", loc or "")):
            number = int(found[1])
        png = _pdf(root, rel, before[rel], digest, number) if number else None
    else:
        if _file_sha256(root / rel) != digest:
            raise ValueError(_NOT_INDEXED)
        png = registry.render_source_page(project, name, loc)
    if any(page._inspect(root, p) != before[p] for p in watched):
        raise ValueError(_CHANGED)
    if not png:
        raise FileNotFoundError("Лист не найден. Проверьте номер страницы и формат исходника. "
                                "Карточка показывает выдержку из базы поиска.")
    return "image/png", png
