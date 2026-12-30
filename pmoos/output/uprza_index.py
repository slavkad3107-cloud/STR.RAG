"""Чтение одного комплекта исходных данных для справочной выгрузки УПРЗА."""
from __future__ import annotations

import re
from collections import Counter

from . import issue_sources as docs
from ..pipeline.volumes import volume_token


class ExportSourceError(ValueError):
    """Сообщение для специалиста. Подробности внутренней ошибки остаются в причине."""


def _check(ok, message):
    if not ok:
        raise ExportSourceError(message)


def _select(files, disabled, target, requested):
    """Полные пути, одна действующая редакция на том. Не подмешивать соседние разделы."""
    available = {}
    for raw, info in files.items():
        name = docs._relative(raw)
        base = name.split("/")[-1]
        if name.casefold() in disabled or base.casefold() in disabled:
            continue
        if requested:
            if name not in requested and base not in requested:
                continue
        elif info.get("section") != target and not (target == "OOS" and info.get("section") in (None, "", "UNKNOWN")
                                                     and re.search(r"оос|пмоос|мооос", base, re.I)):
            continue
        token = volume_token(base) or name
        _check(token not in available, "Один номер тома есть у нескольких документов. Выберите актуальную редакцию.")
        _check(info.get("status", "done") == "done" and not info.get("error"),
               "Не все выбранные тома проиндексированы. Проверьте раздел «Данные».")
        available[token] = name
    names = [available[key] for key in sorted(available)]
    if requested:
        by_request = [[n for n in names if n == f or n.split("/")[-1] == f] for f in requested]
        _check(all(len(g) == 1 for g in by_request), "Уточните путь к выбранной редакции тома.")
        names = list(dict.fromkeys(g[0] for g in by_request))
    return names


def _stamp(root):
    return tuple(docs._hash(root / file) for file in (
        "index_state.json", "versions.json", docs._SIGS, docs._CACHE))


def _vectors(project, cfg, files, index):
    """Ранее созданные векторные базы без текстового индекса."""
    from ..ingest import workbook
    from ..index.vectorstore import VectorStore, collection_name
    store = VectorStore(cfg, dim=1024)
    chunks = []
    positions = set()
    try:
        client = store.client()
        coll = collection_name(project)
        if hasattr(client, "collection_exists") and not client.collection_exists(coll):
            return []
        offset = None
        while True:
            pts, offset = client.scroll(collection_name=coll, with_payload=True,
                                        with_vectors=False, limit=512, offset=offset)
            for point in pts:
                data = point.payload or {}
                name = data.get("file")
                if files and name not in files:
                    continue
                _check(not data.get("project") or data["project"] == project,
                       "Индекс относится к другому объекту. Сверьте документы и обновите индекс.")
                info = index.get(name) or {}
                if workbook.outdated(name, info) or workbook.outdated(name, data):
                    raise ExportSourceError(workbook.update_notice([name]))
                for key in ("doc_sha", "raw_sha", "version"):
                    _check(not data.get(key) or not info.get(key) or data[key] == info[key],
                           "Редакция в векторной базе не совпадает с проектом. Обновите индекс.")
                _check(name and isinstance(data.get("text"), str) and not data.get("error"),
                       "В индексе не удалось прочитать фрагмент документа. Повторите индексацию.")
                idx, loc = data.get("chunk_index"), data.get("loc")
                if info and info.get("chunks"):
                    _check(type(idx) is int and 0 <= idx < info["chunks"] and (name, idx) not in positions
                           and isinstance(loc, str) and loc and data.get("project") == project
                           and str(point.id) == docs.deterministic_id(name, loc, str(idx), data["text"]),
                           "Векторные фрагменты не совпадают с томом. Обновите индекс.")
                    positions.add((name, idx))
                    page = re.search(r"\d+", loc)
                    if page and data.get("page_number") is not None:
                        _check(str(data["page_number"]) == str(int(page[0])),
                               "Номер страницы в индексе не совпадает с адресом фрагмента.")
                chunks.append(data)
            if offset is None:
                break
    finally:
        store.close()
    counts = Counter(c["file"] for c in chunks)
    for name in files:
        expected = (index.get(name) or {}).get("chunks")
        _check(counts[name] and (expected is None or counts[name] == expected),
               "В векторном индексе не хватает фрагментов выбранного тома. Повторите индексацию.")
    return chunks


def read(project, cfg, target, requested, parse):
    """Отсутствие коллекции не мешает чтению проверенного локального корпуса.

    После повреждения корпуса подбирать данные из другого индекса нельзя.
    Сверяем состояние до разбора и после него, до начала записи CSV.
    """
    try:
        root = docs._root(project)
        stamp = _stamp(root)
        state = docs._read_json(root / "index_state.json")
        index = state.get("files") or {}
        if stamp[0]:
            _check(state.get("status") == "done" and not state.get("error") and isinstance(index, dict),
                   "Индекс не готов. Дождитесь окончания обработки и сверьте список документов.")
            if state.get("total_chunks") and index and all(type(i.get("chunks")) is int for i in index.values()):
                # В старых проектах done_chunks включает повторные проходы.
                _check(sum(i["chunks"] for i in index.values()) == state["total_chunks"],
                       "Объём индекса не соответствует перечню документов. Завершите индексацию.")
        originals = {}
        if stamp[-1]:
            context = docs._index(project, state, ())
            disabled = context[3]
            if stamp[1]:
                disabled = disabled | docs._editions(root, (), index, exact=True, project=project)
            names = _select(context[1], disabled, target, requested)
            _check(names, "Не найдены действующие тома ООС. Проверьте раздел и выбор редакций в «Данных».")
            chunks = []
            for name in names:
                _, info, _, exists = docs._document(project, name, context)
                _check(exists, "Для проверки таблиц нужен исходный документ. Верните исходники томов в проект.")
                originals[name] = info["raw_sha"].lower()
                # В _document текст нормализован для сопоставления цитат. Для таблиц
                # существенны переносы строк из проверенного исходного фрагмента.
                for _, text, payload in context[2][name]:
                    chunks.append(dict(payload, text=text))
            origin = "text"
        else:
            from ..config import load_config
            cfg = cfg or load_config()
            disabled = docs._editions(root, (), index, exact=True, project=project) if stamp[1] else set()
            names = _select(index, disabled, target, requested) if index else list(requested or [])
            _check(not index or names, "Нет выбранных томов ООС. Проверьте раздел и редакции документов.")
            for name in names:
                sha = (index.get(name) or {}).get("raw_sha")
                if sha:
                    _check(docs._hash(docs._upload(root, name)) == sha.lower(), docs._BAD_UPLOAD)
                    originals[name] = sha.lower()
            chunks = _vectors(project, cfg, names, index) if names else []
            _check(chunks or not (names or index), "Нет фрагментов томов ООС. Обновите индекс и повторите выгрузку.")
            origin = "vector" if chunks else "empty"
        rows, details = parse(chunks, names)
        if any(r.get("unit_conflict") for r in details.get("rows", ())):
            raise ExportSourceError("Проверьте единицы и порядок столбцов в таблице выбросов. "
                                    "Ожидаются г/с, затем т/год. Прежняя выгрузка сохранена.")
        details["confirmed_pdf"] = _verify_pdf(root, details.get("rows", ()), originals)
        from .uprza_participation import participation
        details["participation"] = participation(root, originals, details.get("iza", ()))
        from . import uprza_road_pages
        uprza_road_pages.bind(root, originals, details.get("traffic"))
        _check(docs._root(project) == root and stamp == _stamp(root) and all(
            docs._hash(docs._upload(root, name)) == sha for name, sha in originals.items()),
            "Документы изменились во время чтения. Сверьте редакции и повторите выгрузку.")
        details.update(origin=origin, documents=names or sorted({c["file"] for c in chunks}))
        return rows, details
    except ExportSourceError:
        raise
    except docs._Unconfirmed as exc:
        raise ExportSourceError("Проверьте исходные данные для УПРЗА. " + str(exc)) from exc
    except Exception as exc:
        raise ExportSourceError("Не удалось прочитать таблицы УПРЗА. Проверьте готовность индекса "
                                "и доступность документов в разделе «Данные».") from exc


def _page_text(raw, *, shifted=False):
    # PDFium для части чертёжных шрифтов отдаёт цифры 0x13–0x1C.
    # До split() нельзя терять 0x1C (цифру 9). Сдвиг общий для всего листа.
    if shifted:
        raw = "".join(chr(ord(c)+29) if 2 <= ord(c) <= 97 and c not in "\r\n " else c for c in raw)
    from ..ingest.loaders import decode_garbled_text
    text = decode_garbled_text(raw).lower().replace("−", "-").replace("\xad", "-").replace(",", ".")
    return re.sub(r"(?<=\d)[еe]\s*([-+])\s*(?=\d)", r"e\1", text)


def _values(row):
    return [str(row[k]).lower().replace("е", "e").replace(",", ".") for k in ("g_s_text", "t_year_text")
            if row.get(k) not in ("", None)]


_RATE = re.compile(r"(?<![\d.,+\-])\d+\.\d+(?:e[+\-]?\d+)?(?![\d.,eе])")
_END = re.compile(r"\b(?:всего|итого|в\s+том\s+числе|таблица|сумма)\b|(?<![\d.])\d{4}(?![\d.])")


def _matches_page(text, rows):
    """Каждый напечатанный код и пара чисел в порядке строк. Повторно ту же строку не берём."""
    from .uprza_emissions import _unit_conflict
    start = 0
    for row in rows:
        wanted = _values(row)
        if not wanted:
            return False
        for match in re.compile(r"(?<![\d.])"+re.escape(row["code"])+r"(?![\d.])").finditer(text, start):
            area = _END.split(text[match.end():match.end()+440], maxsplit=1)[0]
            tokens = list(_RATE.finditer(area))
            found = False
            for i, t in enumerate(tokens):
                if t.group() != wanted[0]:
                    continue
                section = tokens[i:i+len(wanted)]
                if [v.group() for v in section] != wanted:
                    continue
                if row.get("criterion_value_text") and i == 0:
                    continue
                if len(section) == 2 and area[t.end():section[1].start()].strip(" \r\n\t\xa0|"):
                    continue
                if len(section) == 2 and re.search(r"[+\-–—]\s*$", area[:t.start()]):
                    continue
                if len(section) == 1:
                    # Отдельные строки итога в PDF оставляют графу г/с пустой без прочерка.
                    if not re.search(r"[-–—]\s+$", area[:t.start()]):
                        if not row.get("class") or not i or len(tokens) != i+1:
                            continue
                        if area[tokens[i-1].end():t.start()].strip() != str(row["class"]):
                            continue
                before = text[max(start, match.start()-1600):match.start()].splitlines()[-48:]
                caption = next((ix for ix in range(len(before)-1, -1, -1)
                                if re.search(r"\b(?:таблица|код|наименование)\b", before[ix])), 0)
                lines = [(1, ln) for ln in before[caption:]] + [(1, "")]
                if _unit_conflict(lines, 0, len(lines)-1):
                    return False
                start = match.end()+section[-1].end()
                found = True
                break
            if found:
                break
        else:
            return False
    return True


def _verify_pdf(root, records, originals):
    from collections import defaultdict
    from contextlib import closing
    from .source_page import _PDF_LOCK
    pages = defaultdict(lambda: defaultdict(list))
    for row in records:
        name = row["file"]
        if name in originals and name.lower().endswith(".pdf"):
            pages[name][row["page"]].append(row)
    if not pages:
        return 0
    import pypdfium2 as pdfium
    with _PDF_LOCK:
        for name, items in pages.items():
            with closing(pdfium.PdfDocument(str(docs._upload(root, name)))) as doc:
                for number, rows in items.items():
                    _check(type(number) is int and 1 <= number <= len(doc),
                           "Не определена страница таблицы выбросов в PDF. Обновите индекс.")
                    with closing(doc[number-1]) as page, closing(page.get_textpage()) as txt:
                        raw = txt.get_text_bounded()
                    if _matches_page(_page_text(raw), rows):
                        continue
                    if re.search(r"[\x13-\x1c]", raw) and _matches_page(_page_text(raw, shifted=True), rows):
                        continue
                    raise ExportSourceError(f"Не удалось подтвердить коды и значения выбросов в PDF «{name}», "
                                            f"стр. {number}. Сверьте таблицу, распознавание и индекс.")
    return sum(len(group) for items in pages.values() for group in items.values())
