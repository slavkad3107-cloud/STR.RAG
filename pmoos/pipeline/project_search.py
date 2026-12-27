"""Предварительная сверка для поиска по отдельным номерам в уже собранном проекте."""
from __future__ import annotations

from ..index import indexer
from ..ingest.supplements import supplement_number
from ..output import issue_sources as docs
from ..output.docx_writer import decode_garbled
from ..output.issue_package import _check_requirements, _remark_files
from ..paths import project_paths
from ..retrieval import hybrid
from . import source_context
from .input_recovery import scope, _digest
from .supplement_search import _matches_corpus

STALE = "Изменились объект, ведомость или документы. Откройте выбор замечаний заново."
BAD = "Не удалось сверить индекс и редакции. На вкладке «Загрузка» проверьте реестр редакций и индекс."


def _grid_matches(records, rec, chunk_indices, suffix):
    """Допустима только штатная подпись, заново полученная из страниц именно этой таблицы."""
    f, idx = rec["file"], rec["chunk_index"]
    cells = {(f, i): {"payload": pl, "text": pl["text"], "id": pl["id"]} for i, pl in records.items()}
    spans = hybrid._grid_table_spans(cells, f, idx, rec)
    if chunk_indices == [i for a, b in spans for i in range(a, b + 1)]:
        return not suffix
    own = next(k for k, (a, b) in enumerate(spans) if a <= idx <= b)
    start, stop = spans[own]
    if chunk_indices != list(range(start, stop + 1)):
        return False
    pages = [hybrid._page_of(records[a]) for a, _ in spans]
    note = hybrid._grid_part_note(pages, own)
    return bool(note) and suffix == "\n" + note


def _consistent(fields, rec):
    keys = ("project", "file", "file_name", "doc_sha", "raw_sha", "version", "section",
            "chunk_index", "page_number", "loc", "chunk_id", "id", "is_table", "table_src")
    for k in keys:
        expected = rec.get(k)
        if expected in (None, "") and k in ("raw_sha", "version"):
            expected = rec.get("index_" + k)
        if fields.get(k) not in (None, "") and fields[k] != expected:
            return False
    return fields.get("page") in (None, hybrid._page_of(rec))


def _matches(hit, records):
    if not _matches_corpus(hit, records):
        return False
    pl = hit["payload"]
    center = records.get(pl.get("chunk_index"))
    if not center or not _consistent(pl, center) or not _consistent(hit, center):
        return False
    text = hit["text"]
    parts = source_context._segments(hit, text)
    expected_ids = []
    indices = []
    end = 0
    for i, (start, stop, part, own) in enumerate(parts):
        record = records[source_context._address(hit, part, own)["chunk_index"]]
        if not _consistent(part, record):
            return False
        expected_ids.append(record["id"])
        indices.append(record["chunk_index"])
        gap = text[end:start]
        grid = hybrid._is_grid(record)
        if grid != hybrid._is_grid(center):
            return False
        separators = ("\n…\n", "\n", " ") if grid else ("\n…\n",)
        if (i == 0 and gap) or (i and gap not in separators):
            return False
        if i == 0:
            first = record["text"]
        allowed = {record["text"]}
        if i and grid:
            allowed.update((hybrid._grid_piece_body(record["text"], record),
                            hybrid._grid_next_page_body(record["text"], first)))
        if text[start:stop] not in allowed and text[start:stop] not in {s.strip() for s in allowed}:
            return False
        end = stop
    if "expanded_from" in hit and hit["expanded_from"] != expected_ids:
        return False
    if hybrid._is_grid(center):
        return _grid_matches(records, center, indices, text[end:])
    return end == len(text) and indices == sorted(set(indices))


def selection(project, data):
    """Объект, порядок и текст вопросов, фактическое содержимое корпуса, а не только счётчики."""
    paths = project_paths(project)
    root = paths["root"]
    files = _remark_files(paths)
    names = ("index_state.json", "content_sigs.json", "versions.json", "pk_scheme.json",
             "inventory.json", docs._CACHE)
    return _digest([scope(project), [(str(a.get("number")), a.get("remark")) for a in data.get("answers", [])],
                    data.get("remarks_file"), data.get("reset_at"), data.get("object_type"),
                    [(p.name, docs._hash(p)) for p in files[:1]], [docs._hash(root / n) for n in names]])


def _stamp(path):
    if not docs._ordinary(path):
        return None
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


class Corpus:
    """Сверить весь состав один раз на запуск, затем проверять также отобранные фрагменты."""

    def __init__(self, project, data, expected):
        self.project = project
        self.expected = expected
        paths = project_paths(project)
        if not _remark_files(paths):
            raise ValueError("Нет исходной ведомости. Выберите файл замечаний и сверьте список без ИИ.")
        _check_requirements(paths, data, for_decision=True)
        if selection(project, data) != expected:
            raise ValueError(STALE)
        try:
            self._read(indexer.read_state(project))
        except docs._Unconfirmed as exc:
            raise ValueError(f"{exc} {BAD}") from exc
        except (KeyError, AttributeError, TypeError, OSError) as exc:
            raise ValueError(BAD) from exc
        self.check(data)

    def _read(self, state):
        ctx = docs._index(self.project, state, set())
        root, files, corpus, disabled, _ = ctx
        extra = sorted(set(corpus) - set(files))
        if extra:
            raise ValueError(f"В поиске остались файлы вне индекса, в том числе «{extra[0]}». {BAD}")
        self.records = {}
        self.titles = {}
        self.originals = {}
        problems = []
        groups = docs._read_json(root / "versions.json").get("groups", {})
        for group in groups.values():
            rows = group.get("versions", [])
            current = [v["file"] for v in rows if v.get("is_current") is True]
            if rows and (len(current) != 1 or group.get("current_file") not in (None, "", current[0])):
                raise ValueError(f"Выберите одну актуальную редакцию для «{rows[0]['file']}». {BAD}")
        for name, info in files.items():
            if name.casefold() in disabled or name.split("/")[-1].casefold() in disabled:
                continue
            if info.get("status") == "skipped" and name not in corpus:
                continue
            path = docs._upload(root, name)
            self.originals[path] = _stamp(path)
            try:
                docs._document(self.project, name, ctx)
            except docs._Unconfirmed as exc:
                count = len(corpus.get(name, []))
                problems.append(f"«{name}» ({info.get('chunks')} в индексе, {count} в поиске). {exc}")
                continue
            self.records[name] = {pl["chunk_index"]: dict(pl, id=cid, chunk_id=cid, text=text)
                                  for cid, text, pl in corpus[name]}
            for record in self.records[name].values():
                pg = hybrid._page_of(record)
                if isinstance(pg, int) and pg <= 3 and record.get("table_src") != "grid":
                    self.titles.setdefault((record["file"], pg), []).append(decode_garbled(record["text"]))
                record["index_raw_sha"] = info.get("raw_sha")
                record["index_version"] = info.get("version")
        if problems:
            raise ValueError(" ".join(problems[:4]) + " " + BAD)
        if not self.records:
            raise ValueError("Нет доступных документов для поиска. " + BAD)

    def check(self, data):
        if (selection(self.project, data) != self.expected or
                any(_stamp(p) != stamp for p, stamp in self.originals.items())):
            raise ValueError(STALE)

    def evidence(self, hits, number):
        if not hits:
            raise ValueError("В проекте не найдено фрагментов по этому замечанию. Проверьте состав документов.")
        for hit in hits:
            name = str((hit.get("payload") or {}).get("file") or "").replace("\\", "/")
            owner = supplement_number(name)
            if (owner and owner != number or not hit.get("text") or
                    not _matches(hit, self.records.get(name, {}))):
                raise ValueError(f"Фрагмент «{name}» не подтверждён для №{number}. Проверьте редакцию и индекс.")
