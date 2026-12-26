"""Доставка документов по замечанию. Индекс, найденный фрагмент и окно ИИ — разные проверки."""

from __future__ import annotations

from pathlib import PureWindowsPath

from . import source_context


def _tag(number):
    return f"ДОЗАГРУЖЕНО для №{number}"


def _matches_corpus(hit, addresses):
    """Для склейки проверяем и соседей. Самих координат центральной части недостаточно."""
    text = hit["text"]
    segments = source_context._segments(hit, text)
    if not segments:
        return False
    for start, end, part, central in segments:
        address = source_context._address(hit, part, central)
        ci = address.get("chunk_index")
        record = addresses.get(ci) if type(ci) is int else None
        if not record or str(record.get("chunk_id") or record.get("id") or "") != str(address.get("chunk_id") or ""):
            return False
        if any(record.get(k) and record[k] != address.get(k)
               for k in ("doc_sha", "loc", "page_number", "section", "version")):
            return False
        original = record.get("text") or ""
        shown = text[start:end]
        if part.get("original_text") is not None:
            # В сетке разрешено убрать повтор шапки. Добавить посторонние строки нельзя.
            if part["original_text"] != original or any(line not in original for line in shown.splitlines()):
                return False
        elif shown != original:
            return False
    return True


def _file_hits(retriever, project, query, rel, raw_sha, doc_sha, number, chunk_count):
    """По одному документу, чтобы несколько сильных совпадений не вытеснили соседний файл."""
    opts = dict(files=[rel], top=3, candidates=24, use_expansion=False)
    addresses = {}
    get_chunks = getattr(retriever, "file_chunks", None)
    if get_chunks:
        # files= ограничивает уже полученный общий ответ поиска. Нужный фрагмент
        # может находиться ниже его границы даже при единственном файле в фильтре.
        for chunk in get_chunks(project, rel):
            ci = chunk.get("chunk_index")
            if (chunk.get("file", rel) != rel or type(ci) is not int or ci < 0 or ci in addresses
                    or (chunk.get("raw_sha") and chunk["raw_sha"] != raw_sha)
                    or (doc_sha and chunk.get("doc_sha") != doc_sha)):
                raise ValueError("адрес или редакция фрагмента не совпадают с документом")
            addresses[ci] = chunk
        if not addresses:
            raise ValueError("в корпусе поиска нет фрагментов этой редакции")
        if len(addresses) != chunk_count:
            raise ValueError("различается число фрагментов в индексе и корпусе поиска")
        opts["chunks"] = {(rel, ci) for ci in addresses}
    batches = retriever.batch_search(project, [query], **opts)
    found = []
    for hit in batches[0] if batches else []:
        pl = hit.get("payload") or {}
        cid = str(hit.get("id") or "")
        if (not cid or pl.get("file") != rel or pl.get("project", project) != project
                or not (hit.get("text") or "").strip()
                or hit.get("source_conflict") or (pl.get("raw_sha") and pl["raw_sha"] != raw_sha)
                or (doc_sha and pl.get("doc_sha") != doc_sha)):
            continue
        if addresses and not _matches_corpus(hit, addresses):
            continue
        # Поиск может вернуть тот же словарь и в другом замечании. Не меняем чужой payload.
        found.append(dict(hit, payload=dict(pl, _tag=_tag(number))))
    if not found:
        raise ValueError("нет пригодных фрагментов из указанного файла и редакции")
    return found


def collect(project, remarks, state, hits_per, gaps, create_retriever):
    """Для каждого замечания возвращаем допустимые адреса именно целевой выдачи."""
    from ..ingest.supplements import supplement_number
    from ..versioning.versions import inactive_files, load_content_sigs
    from .supplement_index import inventory, verified_files

    by_number = {}
    for rel in state:
        if number := supplement_number(rel):
            by_number.setdefault(number, set()).add(rel)
    # Новые вложения могут ещё не иметь строки индекса. В таком случае
    # verified_files объяснит, что сначала нужна индексация.
    try:
        uploaded = inventory(project)
    except (OSError, ValueError):
        # У адресов из индекса причину недоступности покажет verified_files.
        # Обычный поиск не зависит от доступности временных загрузок.
        uploaded = {}
    for number, paths in uploaded.items():
        by_number.setdefault(number, set()).update(paths)
    selected = {i: str(r.number) for i, r in enumerate(remarks) if str(r.number) in by_number}
    if not selected:
        return {}
    proof = {}
    for i, number in selected.items():
        # Не передавать старую редакцию из общего поиска вместо проверенной.
        hits_per[i] = [h for h in hits_per[i] if (h.get("payload") or {}).get("file") not in by_number[number]]
    try:
        inactive = inactive_files(project)
        signatures = load_content_sigs(project)
        retriever = create_retriever()
    except Exception as exc:
        for i in selected:
            gaps.setdefault(i, []).append(f"поиск по догруженным документам не выполнен ({str(exc)[:160]})")
        return {}
    try:
        for i, number in selected.items():
            groups = []
            try:
                files = verified_files(project, number)
                if not files:
                    raise ValueError("нет подтверждённых актуальных документов")
            except Exception as exc:
                gaps.setdefault(i, []).append(f"догруженные документы для №{number} не проверены ({exc})")
                continue
            for rel, raw_sha in files.items():
                try:
                    name = PureWindowsPath(rel).name
                    if rel not in state or rel not in by_number[number] or rel in inactive or name in inactive:
                        raise ValueError("документ не относится к номеру или эта редакция отключена")
                    signature = (signatures.get(name) or {}).get("doc_sha")
                    indexed = state[rel].get("doc_sha")
                    if indexed and signature and indexed != signature:
                        raise ValueError("индекс и подпись документа относятся к разным редакциям")
                    group = _file_hits(retriever, project, remarks[i].text, rel, raw_sha, signature or indexed,
                                       number, state[rel].get("chunks"))
                except Exception as exc:
                    gaps.setdefault(i, []).append(f"поиск по догруженному документу «{rel}» не выполнен ({str(exc)[:160]})")
                    continue
                groups.append(group)
                proof.setdefault(i, {})[rel] = {str(h["id"]) for h in group}
            # Минимум одно место каждому, затем остальные до прежних трёх.
            # При повторе id в общем поиске обязательно выигрывает экземпляр с меткой.
            placed = [group[0] for group in groups]
            remaining = [h for group in groups for h in group[1:]]
            placed += remaining[:max(0, 3-len(placed))]
            ids = {str(h["id"]) for h in placed}
            hits_per[i] = placed + [h for h in hits_per[i] if str(h.get("id")) not in ids]
    finally:
        retriever.close()
    return proof


def _shown_together(card, window, prompt):
    """Метка, имя и выдержка идут подряд. Такой же текст общего источника не подходит."""
    prefix = f"[{card['n']}] {{{card['tag']}}} "
    start = prompt.find(prefix)
    while start >= 0:
        end = prompt.find("\n", start)
        if end == -1:
            break
        if (f"; файл: {card['file']}; место: " in prompt[start:end]
                and prompt.startswith(window.prompt, end + 1)):
            return True
        start = prompt.find(prefix, end + 1)
    return False


def delivered(number, expected, sources, windows, prompt, *, required=None):
    """Поиск мог найти файл, но в промпт не попало ни одного целого слова его фрагмента."""
    present, gaps = [], []
    for rel, ids in expected.items():
        for card, window in zip(sources, windows):
            if (card.get("file") != rel or card.get("tag") != _tag(number)
                    or str(card.get("chunk_id") or "") not in ids or window.ambiguous
                    or not card.get("snippet") or not window.prompt.strip()
                    or not _shown_together(card, window, prompt)):
                continue
            if any(piece.own and piece.address.get("file") == rel and piece.text.strip()
                   and str(piece.address.get("chunk_id") or "") in ids for piece in window.parts):
                present.append(rel)
                break
        else:
            gaps.append(f"догруженный документ «{rel}» не вошёл в запрос ИИ с проверяемым адресом")
    if required is not None:
        missing = required.difference(present)
        if missing:
            raise ValueError("В запрос не попали фрагменты документов " + ", ".join(sorted(missing)) +
                             ". Проверьте индекс и наличие текста.")
        if set(present) != required:
            raise ValueError("Состав догруженных документов изменился. Обновите список и повторите запрос.")
    return present, gaps
