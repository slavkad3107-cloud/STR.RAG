"""Проверка использованных цитат по локальному корпусу выдачи. Без запуска поиска и записи в базу."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from struct import unpack_from

from ..ingest.chunking import deterministic_id
from ..paths import check_directory, is_link_like, project_slug, valid_component
from .docx_compare import _cuts_token

_CACHE = "bm25_corpus.pkl"
_SIGS = "content_sigs.json"
_BAD_INDEX = "Индекс не готов или повреждён. Завершите индексацию и проверьте документы."
_BAD_CACHE = "Локальный корпус поиска отсутствует или повреждён. Обновите индекс и повторите проверку."
_BAD_EDITION = "В локальном индексе не подтверждена текущая редакция документа."
_BAD_FILE = "Проверьте имя и путь документа в объекте."
_BAD_UPLOAD = "Исходник в загрузках пуст, изменился или не соответствует контрольной сумме индекса."
_SHA = re.compile(r"[0-9a-fA-F]{64}")


class _Unconfirmed(ValueError):
    """Только подготовленное сообщение можно показывать в комплекте."""


def _check(ok, message=_BAD_CACHE):
    if not ok:
        raise _Unconfirmed(message)


def _records(data: bytes):
    """Только примитивы формата HybridRetriever._write_corpus, протоколы 4 и 5.

    Не вызываем pickle.load, импорт классов или конструкторы из архива. Разрешены
    лишь списки, словари со строковыми ключами, числа, строки, bool и None.
    Новые команды не исполняются. Ссылок на контейнеры и циклов в этих данных нет.
    """
    _check(data[:2] in (b"\x80\x04", b"\x80\x05"))
    values, memo, marks = [], [], []
    i, end, size = 2, 0, len(data)
    while i < size:
        op = data[i:i+1]
        i += 1
        if op == b"j":  # LONG_BINGET
            values.append(memo[unpack_from("<I", data, i)[0]])
            i += 4
            _check(not isinstance(values[-1], (list, dict)))
        elif op == b"h":
            values.append(memo[data[i]])
            i += 1
            _check(not isinstance(values[-1], (list, dict)))
        elif op == b"\x94":  # MEMOIZE
            memo.append(values[-1])
        elif op in (b"\x8c", b"X", b"\x8d"):  # SHORT_BINUNICODE, BINUNICODE, BINUNICODE8
            width = 1 if op == b"\x8c" else 4 if op == b"X" else 8
            n = int.from_bytes(data[i:i+width], "little")
            i += width
            _check(i + n <= size)
            values.append(data[i:i+n].decode("utf-8"))
            i += n
        elif op == b"(":
            marks.append(len(values))
        elif op == b"]":
            values.append([])
        elif op == b"}":
            values.append({})
        elif op in (b"e", b"a"):  # APPENDS / APPEND
            start = marks.pop() if op == b"e" else len(values) - 1
            _check(start > 0 and isinstance(values[start-1], list))
            values[start-1].extend(values[start:])
            del values[start:]
        elif op in (b"u", b"s"):  # SETITEMS / SETITEM
            start = marks.pop() if op == b"u" else len(values) - 2
            _check(start > 0 and isinstance(values[start-1], dict) and (len(values)-start) % 2 == 0)
            target = values[start-1]
            for j in range(start, len(values), 2):
                k = values[j]
                _check(isinstance(k, str) and k not in target)
                target[k] = values[j+1]
            del values[start:]
        elif op in (b"K", b"M", b"J", b"G"):
            fmt = {b"K": "<B", b"M": "<H", b"J": "<i", b"G": ">d"}[op]
            values.append(unpack_from(fmt, data, i)[0])
            i += {b"K": 1, b"M": 2, b"J": 4, b"G": 8}[op]
        elif op in (b"\x88", b"\x89", b"N"):
            values.append(None if op == b"N" else op == b"\x88")
        elif op == b"\x95":  # FRAME
            _check(not end)
            end = i + 8 + unpack_from("<Q", data, i)[0]
            _check(end <= size)
            i += 8
        elif op == b".":
            _check(i == size and len(values) == 1 and not marks and isinstance(values[0], dict))
            return values[0]
        else:
            raise _Unconfirmed(_BAD_CACHE)
        if end:
            _check(i <= end)
            if i == end:
                end = 0
    raise _Unconfirmed(_BAD_CACHE)


def _root(project):
    # project_paths может создавать папки и восстанавливать незаконченный
    # переезд индекса. Проверка только читает и при таком переходе отказывает.
    from ..projects import check_project_owner
    env = os.environ.get("PMOOS_DATA_DIR", "").strip()
    base = Path(env).expanduser() if env else Path.home() / ".pmoos-rag"
    slug = project_slug(project)
    folder = base / "projects" / slug
    check_directory(folder.parent)
    check_directory(folder)
    _check(folder.is_dir(), _BAD_INDEX)
    check_project_owner(project, slug)
    check_directory(base / "qdrant")
    _check(not _ordinary(base / "qdrant" / ".reindex-pending.json"), _BAD_INDEX)
    return folder


def _ordinary(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    _check(stat.S_ISREG(info.st_mode) and not is_link_like(info), _BAD_FILE)
    return True


def _hash(path):
    if not _ordinary(path):
        return ""
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def _read_json(path):
    if not _ordinary(path):
        return {}
    obj = json.loads(path.read_text(encoding="utf-8-sig"))
    _check(isinstance(obj, dict), _BAD_INDEX)
    return obj


def _relative(name):
    _check(isinstance(name, str) and name.strip(), _BAD_FILE)
    path = name.replace("\\", "/")
    _check(all(valid_component(part) for part in path.split("/")), _BAD_FILE)
    return path


def _upload(root, name):
    path = root / "tmp_uploads"
    for part in _relative(name).split("/"):
        check_directory(path)
        path /= part
    return path


def _sources(answer):
    if not isinstance(answer, dict):
        return []
    sources = answer.get("sources") or []
    return sources if isinstance(sources, list) else [None]


def input_stamp(project: str, answers: list[dict]) -> str:
    """Отпечаток корпуса, подписей содержимого и самих исходников, включая исчезновение или появление."""
    try:
        folder = _root(project)
        entries = [(name, _hash(folder / name)) for name in (_CACHE, _SIGS)]
    except Exception:
        entries = [("индекс", "недоступен")]
    else:
        files = {s["file"] for a in answers for s in _sources(a)
                 if isinstance(s, dict) and isinstance(s.get("file"), str)}
        for name in sorted(files):
            try:
                digest = _hash(_upload(folder, name))
            except Exception:
                digest = "недоступен"
            entries.append((name, digest))
    return hashlib.sha256(json.dumps([project, entries], sort_keys=True).encode()).hexdigest()


def _plain(text):
    return " ".join(text.split()) if isinstance(text, str) else ""


@lru_cache(maxsize=1)
def _corpus(path: Path, sha: str, *, check_tokens=False):
    """Ключ включает полное содержимое. После чтения не храним поисковые токены."""
    _check(sha and path.stat().st_size <= 512 * 1024**2)
    raw = path.read_bytes()
    _check(hashlib.sha256(raw).hexdigest() == sha)
    data = _records(raw)
    count = data.get("count")
    _check(type(count) is int and count > 0 and all(
        isinstance(data.get(k), list) and len(data[k]) == count for k in ("texts", "ids", "payloads")))
    _check(not data.get("tokens") or isinstance(data["tokens"], list) and len(data["tokens"]) == count)
    if check_tokens and data.get("tokens") is not None:
        tokens = data["tokens"]
        _check(isinstance(tokens, list) and len(tokens) == count and
               all(isinstance(row, list) and all(type(t) is str for t in row) for row in tokens))
    groups = defaultdict(list)
    for cid, text, pl in zip(data["ids"], data["texts"], data["payloads"]):
        _check(isinstance(pl, dict))
        groups[_relative(pl.get("file"))].append((cid, text, pl))
    return dict(groups)


def _editions(folder, excluded, indexed=(), *, exact=False, project=None):
    disabled = {_relative(name).casefold() for name in excluded}
    from ..versioning.selection import load, EditionError, DuplicateFile
    try:
        version_data, selected = load(folder / "versions.json", project)
        if isinstance(indexed, dict):
            selected.check(indexed)
    except EditionError as exc:
        if exact and isinstance(exc, DuplicateFile):
            # Просмотр по конкретному пути ожидает признак отключения.
            # Ни одна из запрошенных страниц не подтверждается этим реестром.
            return disabled | {_relative(name).casefold() for name in indexed}
        raise _Unconfirmed(str(exc)) from exc
    disabled.update(_relative(name).casefold() for name in selected.disabled)
    groups = (version_data or {}).get("groups", {})
    if not groups and (exact or len(indexed) > 1 or selected.present):
        raise _Unconfirmed("Реестр редакций отсутствует или пуст. Восстановите versions.json "
                           "из копии этой редакции проекта и проверьте выбор документов.")
    registered = set()
    full_names = set()
    for group in groups.values():
        versions = group.get("versions", [])
        _check(isinstance(versions, list), _BAD_EDITION)
        if not versions:
            continue
        choices = [_relative(v["file"]).casefold() for v in versions if v.get("is_current") is True]
        current = group.get("current_file")
        if current:
            current = _relative(current).casefold()
        for v in versions:
            name = _relative(v["file"]).casefold()
            registered.add(name.split("/")[-1])
            if exact:
                # Для перехода к конкретному оригиналу совпадения имени
                # в двух разных подкаталогах недостаточно.
                if name in full_names or not (current == name or choices == [name]):
                    disabled.add(name)
                full_names.add(name)
            if ((current and name != current) or v.get("is_current") is False
                    or len(versions) > 1 and choices != [name]):
                disabled.add(name)
    if exact:
        _check(all(_relative(f).casefold() in full_names for f in indexed),
               "В реестре не найден этот путь к оригиналу. Проверьте папку и редакцию.")
    elif groups:
        _check(all(_relative(f).split("/")[-1].casefold() in registered for f in indexed),
               "Индекс и список редакций различаются. Сверьте состав и актуальные версии документов.")
    return disabled


def _index(project, index, excluded):
    root = _root(project)
    _check(isinstance(index, dict) and index.get("status") == "done" and not index.get("error")
           and isinstance(index.get("files"), dict) and index["files"], _BAD_INDEX)
    state = root / "index_state.json"
    _check(_ordinary(state), _BAD_INDEX)
    stored = _read_json(state)
    _check(all(stored.get(k) == index.get(k) for k in ("files", "status", "index_generation"))
           and not stored.get("error"), _BAD_INDEX)
    disabled = _editions(root, excluded, index["files"], project=project)
    files = {}
    seen = set()
    for name, info in index["files"].items():
        name = _relative(name)
        _check(name.casefold() not in seen and isinstance(info, dict), _BAD_INDEX)
        seen.add(name.casefold())
        files[name] = info
    try:
        corpus = _corpus(root / _CACHE, _hash(root / _CACHE))
    except Exception as exc:
        raise _Unconfirmed(_BAD_CACHE) from exc
    return root, files, corpus, disabled, _read_json(root / _SIGS)


def _sha(value):
    return value.lower() if isinstance(value, str) and _SHA.fullmatch(value) else ""


def _document(project, name, context):
    from ..ingest import workbook
    root, files, corpus, disabled, sigs = context
    _check(name.casefold() not in disabled and name.split("/")[-1].casefold() not in disabled,
           "Эта редакция документа отключена. Найдите источник в текущей редакции.")
    info = files.get(name)
    _check(info and info.get("status") == "done" and not info.get("error")
           and type(info.get("chunks")) is int and info["chunks"] > 0,
           "Документ не найден среди успешно проиндексированных файлов.")
    expected = _sha(info.get("raw_sha"))
    _check(not info.get("raw_sha") or expected, _BAD_EDITION)
    try:
        upload = _upload(root, name)
        exists = _ordinary(upload)
        if exists:
            _check(expected and upload.stat().st_size and _hash(upload) == expected, _BAD_UPLOAD)
    except Exception as exc:
        raise _Unconfirmed(_BAD_UPLOAD) from exc

    chunks = corpus.get(name, [])
    if workbook.outdated(name, info) or any(workbook.outdated(name, pl) for _, _, pl in chunks):
        raise _Unconfirmed(workbook.update_notice([name]))
    _check(chunks, "Документ отсутствует в локальном корпусе поиска.")
    _check(len(chunks) == info["chunks"], "Число фрагментов документа в корпусе и индексе не совпадает.")
    basename = name.split("/")[-1]
    sig = sigs.get(basename, {})
    _check(isinstance(sig, dict), _BAD_EDITION)
    # Подпись сохраняется по имени файла без папки. При двух одноимённых
    # файлах она не даёт однозначной связи с полной редакцией.
    if sum(f.split("/")[-1].casefold() == basename.casefold() for f in files) > 1:
        sig = {}
    wanted = {v for v in (sig.get("doc_sha"), info.get("doc_sha")) if v}
    _check(len(wanted) <= 1 and all(_sha(v) for v in wanted), _BAD_EDITION)
    fingerprint = _sha(next(iter(wanted), ""))
    positions, locations = set(), defaultdict(list)
    for cid, text, pl in chunks:
        idx, loc = pl.get("chunk_index"), pl.get("loc")
        _check(type(idx) is int and 0 <= idx < len(chunks) and idx not in positions
               and isinstance(text, str) and text.strip() and pl.get("text", text) == text
               and isinstance(loc, str) and loc.strip() and not pl.get("error")
               and pl.get("project") == project and pl.get("file_name", basename) == basename
               and cid == deterministic_id(pl["file"], loc, str(idx), text), _BAD_EDITION)
        positions.add(idx)
        if pl.get("raw_sha"):
            _check(expected and _sha(pl["raw_sha"]) == expected, _BAD_EDITION)
        # raw_sha — отпечаток исходных байтов. doc_sha — отпечаток извлечённого
        # текста. Они не взаимозаменяемы даже при одинаковом имени файла.
        doc_sha = _sha(pl.get("doc_sha"))
        _check(doc_sha and (doc_sha == fingerprint if wanted else bool(pl.get("raw_sha"))), _BAD_EDITION)
        if not fingerprint:
            fingerprint = doc_sha
        _check(doc_sha == fingerprint and (not info.get("section") or pl.get("section") == info["section"])
               and (not pl.get("version") or pl["version"] == info.get("version")), _BAD_EDITION)
        page = re.search(r"\d+", loc)
        if page and pl.get("page_number") is not None:
            _check(str(pl["page_number"]) == str(int(page[0])), _BAD_EDITION)
        locations[loc.strip()].append((cid, _plain(text), pl))
    return locations, info, fingerprint, exists


def _numeric_break(text, i):
    """Граница рядом с цифрой или внутри разделителя числа, например «42,|7»."""
    if not 0 < i < len(text):
        return False
    a, b = text[i-1], text[i]
    # Пробел после знака при извлечении из PDF не меняет знак числа.
    if b.isdigit() and a.isspace() and re.search(r"[+−-]\s+$", text[max(0, i-10):i]):
        return True
    if a.isdigit() and re.match(r"[eEеЕ][+−-]?\d+", text[i:i+12]):
        return True
    if a in "eEеЕ" and i > 1 and text[i-2].isdigit() and re.match(r"[+−-]?\d+", text[i:i+12]):
        return True
    if (a.isdigit() and re.match(r",\s+\d", text[i:i+6])
            or b.isdigit() and re.search(r"\d,\s+$", text[max(0, i-6):i])):
        return True
    if ((b == "/" and a.isalpha()) or (a == "/" and b.isalpha())) and re.search(
            r"\d\s*(?:[а-яa-z]{1,4}[²³23]?)\s*/", text[max(0, i-12):i+1], re.I):
        return True
    if a.isalnum() and b.isalnum() and (a.isdigit() or b.isdigit()):
        return True
    if a in "+-−" and b.isdigit():
        return True
    if a.isspace() or b.isspace():
        # OCR часто оставляет соседние десятичные значения без границы ячейки.
        j = i if b.isspace() else i-1
        # После свёртки переводов строк показатель степени у плотности
        # соседствует с номером следующей позиции. Исключение только для
        # начала позиции с текстом, не для разрядов или обрыва самой единицы.
        if (a.isspace() and re.search(r"(?<![\w/])(?:т|кг)/м3$", text[max(0, j-20):j], re.I)
                and re.match(r"[1-9]\d{0,3}(?:\.\d{1,4}){1,5} (?:\| *)*[А-ЯЁ]", text[i:i+48])):
            return False
        if re.search(r"\d[,.]\d+$", text[max(0, j-20):j]) and re.match(r"\d+[.,]\d", text[j+1:j+21]):
            return False
    separators = ".,/ \u00a0\u202f"
    return ((a in separators and i > 1 and text[i-2].isdigit() and b.isdigit())
            or (b in separators and i+1 < len(text) and text[i+1].isdigit() and a.isdigit()))


def _match_offsets(text, snippet):
    # _center_snippet обрезает окно слева и справа, затем интерфейс оставляет
    # первые 300 знаков. Многоточие внутри цитаты никогда не означает пропуск.
    quoted = _plain(snippet.strip().removeprefix("…").removesuffix("…"))
    if not quoted or not any(c.isalnum() for c in quoted):
        return
    start = text.find(quoted)
    while start >= 0:
        end = start + len(quoted)
        if _numeric_break(text, start):
            yield start, text[max(0, start-28):start+28]
        elif _numeric_break(text, end):
            yield start, text[max(0, end-28):end+28]
        elif not ((start and text[start-1].isalnum() and quoted[0].isalnum())
                  or (end < len(text) and text[end].isalnum() and quoted[-1].isalnum())):
            yield start, ""
            return
        elif len(snippet) == 300 and (snippet.startswith("…") or not _cuts_token(text[:end], start, end)):
            # У старых карточек окно могло обрываться посреди слова.
            yield start, ""
            return
        start = text.find(quoted, start + 1)


def _matches(text, snippet):
    for _, context in _match_offsets(text, snippet):
        yield context


def _contains(text, snippet):
    return "" in _matches(text, snippet)


def _location_hint(places, snippet, loc):
    """Помочь найти исходную цитату. Результат поиска не участвует в подтверждении."""
    quote = _plain(snippet.strip().removeprefix("…").removesuffix("…"))
    if not quote or not any(c.isalnum() for c in quote):
        return ""
    # Полное совпадение внутри одного фрагмента, без склейки на границе страниц.
    # Обход ограничен одним уже проверенным документом, результаты — адресами.
    hits = []
    if loc in places and any(_contains(text, snippet) for _, text, _ in places[loc]):
        return ("Текст есть по этому адресу, но реквизиты фрагмента расходятся. "
                "Сверьте страницу, раздел и номер фрагмента.")
    for place, chunks in places.items():
        if place == loc or not any(_contains(text, snippet) for _, text, _ in chunks):
            continue
        hits.append(place)
        if len(hits) == 4:
            break
    if hits:
        where = " · ".join(place[:150] for place in hits[:3])
        if len(hits) == 4:
            where += " · есть и другие места"
        return ("Фрагмент текста найден в этом документе по другому адресу. "
                f"Проверьте в оригинале — {where}. Ссылка оставлена без изменений.")
    if "…" in quote:
        return ("Внутри выдержки есть многоточие. Цельная цитата не найдена. "
                "Сверьте части отдельно и укажите для каждой свой адрес.")
    return ("Текст не найден целиком в одном фрагменте. "
            "Проверьте редакцию и разбиение текста или таблицы в оригинале.")


def _verify(source, item, document):
    places, info, fingerprint, exists = document
    from ..versioning.selection import unusable
    _check(not unusable(source),
           "В источнике уже отмечена ошибка. Проверьте его заново.")
    for field in ("raw_sha", "sha256"):
        if source.get(field):
            _check(item["sha256"] and _sha(source[field]) == item["sha256"], _BAD_EDITION)
    if source.get("doc_sha"):
        _check(_sha(source["doc_sha"]) == fingerprint, _BAD_EDITION)
    if source.get("version"):
        _check(source["version"] == info.get("version"), _BAD_EDITION)
    loc = item["loc"].strip()
    _check(item["text"].strip(), "Нет выдержки, которую можно сверить с документом.")
    _check(loc, "Не указано место в документе.")
    clipped = ""
    for cid, text, pl in places.get(loc, ()):
        if (source.get("section") and source["section"] != pl.get("section")
                or source.get("chunk_id") and source["chunk_id"] != cid
                or source.get("chunk_index") is not None and source["chunk_index"] != pl["chunk_index"]
                or source.get("page_number") is not None and str(source["page_number"]) != str(pl.get("page_number"))):
            continue
        for context in _matches(text, item["text"]):
            if context:
                clipped = context
                continue
            item.update(verified=True, proof=(
                "Совпали редакция, место и текст в локальном индексе. "
                + ("Контрольная сумма исходного файла проверена." if exists else
                   "Исходный файл в загрузках не хранится.")))
            return
    if clipped:
        item["hint"] = f"Окружение в индексе — «{clipped}». Сверьте число или обозначение целиком по оригиналу."
        raise _Unconfirmed("Выдержка обрывается внутри числа или обозначения.")
    item["hint"] = _location_hint(places, item["text"], loc)
    _check(loc in places, "Указанное место не найдено в этом документе локального индекса.")
    raise _Unconfirmed("Выдержка не подтверждена в указанном месте этой редакции документа.")


def citation_paths(index):
    """Только однозначные сокращённые имена старых книг. Явные папки не заменяем."""
    files = index.get("files") if isinstance(index, dict) else None
    by_name = defaultdict(list)
    if isinstance(files, dict):
        for path in files:
            if isinstance(path, str):
                path = path.replace("\\", "/")
                by_name[path.rsplit("/", 1)[-1].casefold()].append(path)
    return {v[0].rsplit("/", 1)[-1]: v[0] for v in by_name.values() if len(v) == 1 and "/" in v[0]}


def _stamp(path):
    from ..file_revision import file_revision
    return file_revision(path) if _ordinary(path) else None


def _basis(project):
    root = _root(project)
    return (root, _stamp(root.parent.parent / "projects.json"),
            *(_stamp(root / name) for name in (
                "index_state.json", "inventory.json", "versions.json", _CACHE, _SIGS)))


def _upload_stamp(root, name):
    return _stamp(_upload(root, name))


def inspect_sources(project: str, answers: list[dict], index: dict, excluded: set[str]) -> dict[str, list[dict]]:
    """По одному результату на использованный источник. Обычная выдача поиска сюда не входит."""
    result = {str(a.get("number", "")): [] for a in answers}
    if not any(_sources(a) for a in answers):
        return result
    unavailable = ""
    before = None
    try:
        before = _basis(project)
        context = _index(project, index, excluded)
    except _Unconfirmed as exc:
        unavailable = str(exc)
    except Exception:
        unavailable = _BAD_INDEX
    files = index.get("files") if isinstance(index, dict) else {}
    names = {f.replace("\\", "/"): v for f, v in files.items()
             if isinstance(f, str) and isinstance(v, dict)} if isinstance(files, dict) else {}
    aliases = citation_paths(index)
    documents, uploads = {}, {}
    confirmed = []
    # Проверка по адресам требуется только при наличии одинаковых файлов.
    hashes = [_sha(m.get("raw_sha")) for m in names.values() if _sha(m.get("raw_sha"))]
    duplicates = len(hashes) != len(set(hashes))
    for answer in answers:
        copies = None
        for value in _sources(answer):
            source = value if isinstance(value, dict) else {}
            snippet = source.get("snippet") or source.get("text")
            name = source.get("file") if isinstance(source.get("file"), str) else ""
            loc = source.get("loc") if isinstance(source.get("loc"), str) else ""
            path = name.replace("\\", "/")
            path = aliases.get(path, path)
            info = names.get(path, {})
            item = dict(file=name, loc=loc, text=snippet if isinstance(snippet, str) else "",
                        verified=False, reason=unavailable, sha256=_sha(info.get("raw_sha")), proof="")
            result[str(answer.get("number", ""))].append(item)
            if unavailable:
                continue
            try:
                rel = _relative(path)
                if rel not in documents:
                    try:
                        uploads[rel] = _upload_stamp(before[0], rel)
                        documents[rel] = _document(project, rel, context)
                    except _Unconfirmed as exc:
                        documents[rel] = str(exc)
                    except Exception:
                        documents[rel] = _BAD_EDITION
                document = documents[rel]
                if isinstance(document, str):
                    raise _Unconfirmed(document)
                _verify(source, item, document)
                from ..pipeline.source_scope import scope_required, with_context, destination_hashes, target_copies
                if duplicates and copies is None:
                    copies = target_copies(answer, names)
                if copies and rel in copies:
                    item.update(verified=False, proof="", reason="Это исправляемый том или его копия. Выберите независимый источник.")
                    continue
                if item["sha256"] and item["sha256"] in destination_hashes(answer):
                    item.update(verified=False, proof="", reason="Это исправляемый том. Выберите независимый источник.")
                    continue
                if source.get("attribution") == "specialist" or scope_required(answer):
                    if issue := with_context(answer, source, document):
                        item.update(verified=False, proof="", reason=issue)
                if item["verified"]:
                    confirmed.append((rel, item))
            except _Unconfirmed as exc:
                item["reason"] = str(exc)
            except Exception:
                item.update(verified=False, proof="", reason="Не удалось сверить источник. Проверьте его данные.")
    if confirmed:
        # Согласование может идти одновременно с индексацией или заменой тома.
        # При изменении одной книги остальные проверенные книги сохраняют свой результат.
        changed = set()
        for rel, stamp in uploads.items():
            try:
                if stamp != _upload_stamp(before[0], rel):
                    changed.add(rel)
            except (OSError, ValueError, RuntimeError):
                changed.add(rel)
        try:
            stable = before == _basis(project)
        except (OSError, ValueError, RuntimeError):
            stable = False
        for rel, item in confirmed:
            if not stable or rel in changed:
                item.update(verified=False, proof="", reason=(
                    "База или исходный документ изменились во время сверки. Повторите проверку."))
    return result
