"""Гибридный поиск: плотные векторы (Qdrant) + BM25 + RRF, затем реранк.

Зачем гибрид: канцелярский язык замечаний плохо ловится только семантикой,
а точные термины/номера ГОСТ/обозначения веществ лучше находит лексический
BM25. Объединяем результаты через Reciprocal Rank Fusion и финально уточняем
кросс-энкодером.

BM25 строится по чанкам коллекции проекта. Чтобы не гонять весь индекс на
каждый запрос, корпус кэшируется в памяти на время сессии пайплайна.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..config import Config
from ..index.embeddings import Embedder
from ..index.vectorstore import VectorStore, collection_name
from ..normatives.engine import find_references
from .query_expansion import expand_query, expand_query_batch
from .reranker import Reranker

_WORD = re.compile(r"[\w\-]+", re.UNICODE)
_WS = re.compile(r"\s+")


def _norm_code(ref: str) -> str:
    """Единый токен нормативного обозначения: нижний регистр, без пробелов и №.

    Срезаем и завершающие '-'/'/' — регэксп нормативов жадно их захватывает
    («СП 47.13330-» на границе чанка), и без среза токен документа не совпал бы
    с токеном запроса («СП 47.13330»)."""
    return _WS.sub("", (ref or "").lower()).replace("№", "").rstrip("-/")


def _tok(text: str) -> list[str]:
    """Токенизация для BM25.

    Обычный паттерн [\\w\\-]+ рвёт нормативные коды по '/', '.' и пробелам
    («СанПиН 2.2.1/2.1.1.1200-03» → 'санпин','2','2','1',…), и точное совпадение
    кода между замечанием и документом теряется. Поэтому ДОПОЛНИТЕЛЬНО к обычным
    словам добавляем целые нормативные обозначения одним токеном (через тот же
    реестр-регэксп, что и движок нормативов) — так BM25 ловит точные короды.
    """
    text = text or ""
    # sys.intern: одинаковые словоформы («выбросы» в тысячах чанков) делят ОДИН
    # str-объект — на 20-50k чанков это сотни МБ RAM (t.lower() иначе создаёт
    # новый объект на каждое вхождение). Значения строк не меняются → BM25
    # бит-в-бит идентичен.
    import sys as _sys
    toks = [_sys.intern(t.lower()) for t in _WORD.findall(text)]
    # find_references — чистый regex; цифр нет → нормативного кода точно нет,
    # пропускаем дорогой проход (заметно дешевле на сборке BM25-корпуса).
    if any(c.isdigit() for c in text):
        try:
            for ref in find_references(text):
                code = _norm_code(ref)
                if code:
                    toks.append(_sys.intern(code))
        except Exception:  # noqa: BLE001
            pass
    return toks


GRID_POOL = 8          # сколько таблиц сетки оценивается вместе с текстовыми кандидатами (v0.63)
GRID_FETCH_MAX = 1000  # запас запроса к векторной базе: таблицы сетки мест кандидатов не занимают (v0.63)


_BAD_SETTINGS: set = set()


def _num_setting(cfg, key: str, default, cast=float):
    """Числовая настройка поиска из config. Проверка R_C (круг 3): скрытые настройки таблиц сетки читались через
    int() / float() как есть — «0,1» с запятой, пустое значение или слово роняли КАЖДЫЙ поиск (grid_tables_extra
    читается в начале search, в том числе на базах без таблиц сетки). Теперь запятая читается как точка, а при
    нечисловом значении берётся значение по умолчанию и в журнал пишется одна строка."""
    v = cfg.get(key, default)
    try:
        if isinstance(v, str):
            v = v.strip().replace(",", ".")
        r = float(v)
        if r != r or r in (float("inf"), float("-inf")):   # итоговая проверка v0.63: «.inf», «1e400», «nan» — не число
            raise ValueError("не конечное число")
        return int(r) if cast is int else r
    except (TypeError, ValueError, OverflowError):
        if key not in _BAD_SETTINGS:
            _BAD_SETTINGS.add(key)
            print(f"[retrieval] настройка {key} = {v!r} — не число; взято значение по умолчанию {default}", flush=True)
        return default


def _is_grid(pl) -> bool:
    """Кусок таблицы по линиям сетки (loaders._PdfGridTables): повторяет текст своей страницы."""
    return isinstance(pl, dict) and pl.get("table_src") == "grid"


def _cell_pl(index: dict, f, i: int) -> dict:
    cell = index.get((f, i)) or {}
    pl = cell.get("payload")
    return pl if isinstance(pl, dict) else {}


class _Bm25NoGridStats:
    """Словарный поиск (BM25) в базе с таблицами по линиям сетки: статистика слов — вес слова и средняя длина куска —
    считается по кускам БЕЗ таблиц сетки, а оценки самих таблиц сетки — по той же статистике. Таблица сетки повторяет
    текст своей страницы; учтённая в статистике, она сдвигает словарные оценки ВСЕХ кусков базы, в том числе других
    разделов. Проверка R_C (круг 2) на примере: 512 кусков сетки трёх томов ООС сдвинули кусок смежного раздела с 58-го
    места словарного списка на 61-е (в список идут 60), и общий поиск по замечаниям №30 и №53 потерял находку с оценкой 0,78.
    Оценки не-сеточных кусков здесь — в точности те, что в базе без таблиц сетки."""

    def __init__(self, tokens: list, grid_pos: list[int]):
        import numpy as np
        from rank_bm25 import BM25Okapi
        grid = set(grid_pos)
        self._n = len(tokens)
        self._text_pos = np.array([k for k in range(self._n) if k not in grid], dtype=np.int64)
        self._grid_pos = np.array(sorted(grid), dtype=np.int64)
        self._main = BM25Okapi([tokens[k] for k in self._text_pos])
        self._g_freq: list[dict] = []
        for k in self._grid_pos:
            fr: dict = {}
            for t in tokens[k]:
                fr[t] = fr.get(t, 0) + 1
            self._g_freq.append(fr)
        self._g_len = np.array([len(tokens[k]) for k in self._grid_pos], dtype=float)

    def get_scores(self, query):
        import numpy as np
        m = self._main
        out = np.zeros(self._n)
        out[self._text_pos] = m.get_scores(query)
        if len(self._grid_pos):
            sc = np.zeros(len(self._grid_pos))
            for q in query:                      # та же формула, что в BM25Okapi.get_scores, со статистикой основной части
                idf = m.idf.get(q) or 0
                if not idf:
                    continue
                f = np.array([(d.get(q) or 0) for d in self._g_freq], dtype=float)
                sc += idf * (f * (m.k1 + 1) / (f + m.k1 * (1 - m.b + m.b * self._g_len / m.avgdl)))
            out[self._grid_pos] = sc
        return out


_GRID_NAME_RX = re.compile(r"\s*(?:Таблица|Продолжение таблицы|Окончание таблицы|Над таблицей)", re.I)
_GRID_CONT_MARK = "(продолжение таблицы)"


def _grid_cont(pl, text: str = "") -> bool:
    """Кусок таблицы сетки ПРОДОЛЖАЕТ предыдущий кусок той же таблицы: следующий кусок таблицы, разрезанной по строкам
    (нарезка приклеила ему шапку — table_head), либо продолжение строки длиннее куска (row_cont). У первого куска
    таблицы нет ни того, ни другого — по нему и видна граница между таблицами одной страницы. Круг 3: шапку приклеить
    не удалось (длиннее предела приклейки) — продолжение узнаётся по тексту: кусок разрезанной таблицы начинается не
    с её названия (у таблицы сетки первая строка — всегда название: подпись или «Над таблицей: …»)."""
    if not _is_grid(pl):
        return False
    if pl.get("table_head") or pl.get("row_cont"):
        return True
    if not (pl.get("table_cut") and text):
        return False
    # проверка R_C (круг 3): название — строка без граф; строка таблицы «Таблица 3 | …» (перечень таблиц) — не название:
    # иначе таблица с шапкой длиннее предела приклейки рвалась на каждом таком куске (1 кусок из 7)
    first = text.split("\n", 1)[0]
    return not (_GRID_NAME_RX.match(first) and " | " not in first)


def _grid_piece_body(text: str, pl) -> str:
    """Кусок-продолжение без приклеенной нарезкой шапки («шапка ⏎ (продолжение таблицы) ⏎ строки» → строки)."""
    head = str((pl or {}).get("table_head") or "")
    if head and text.startswith(head):
        text = text[len(head):].lstrip("\n")
        if text.startswith(_GRID_CONT_MARK):
            text = text[len(_GRID_CONT_MARK):].lstrip("\n")
    return text


GRID_TIE = 0.005       # оценки таблиц сетки «равны»: одноимённые таблицы разных расчётов (v0.63, круг 3)


def _grid_near_text(extra: list[dict], text_hits: list[dict], prefer=None) -> list[dict]:
    """Таблицы сетки, прошедшие в выдачу, по убыванию оценки; среди РАВНЫХ лучшей (в пределах GRID_TIE) первой идёт
    ближайшая по страницам к лучшей текстовой находке того же файла. В приложениях тома три расчёта рассеивания, и в
    каждом своя таблица «Параметры источников выбросов» с той же шапкой — оценки равны до третьего знака (0,993), и
    место «сверх мест» получала первая в пуле, не обязательно из того расчёта, который нашёл текстовый поиск.

    prefer — [(файл, первая стр., последняя стр.)]: страницы, названные вызывающим (приложение из адреса замечания).
    Проверка R_C (круг 3): среди равных сначала идёт таблица с этих страниц. Лучшая текстовая находка поиска темы сама
    бывает из соседнего расчёта (три страницы с одной шапкой поиск различает на 0,0001–0,002), и по соседству с ней
    таблица бралась не из того приложения, что названо в замечании: на примере у №12, 36, 59 (у №59 — хуже, чем без
    правила). С названными страницами — 8 из 8."""
    if len(extra) < 2 or extra[0].get("rerank_score") is None:
        return extra
    best = extra[0]["rerank_score"]
    tie = [r for r in extra if r.get("rerank_score") is not None and best - r["rerank_score"] <= GRID_TIE]
    if len(tie) < 2:
        return extra

    def page(h):
        return _page_of(h.get("payload") or {})

    def named(r) -> bool:
        p, f = page(r), (r.get("payload") or {}).get("file")
        return p is not None and any(f == pf and lo <= p <= hi for pf, lo, hi in (prefer or ()))

    f0 = (tie[0].get("payload") or {}).get("file")
    anchor = next((page(t) for t in text_hits
                   if page(t) is not None and (t.get("payload") or {}).get("file") == f0), None)
    has_named = any(named(r) for r in tie)
    if anchor is None and not has_named:
        return extra

    def far(r) -> int:
        if anchor is None or page(r) is None or (r.get("payload") or {}).get("file") != f0:
            return 10 ** 9
        return abs(page(r) - anchor)

    near = sorted(tie, key=lambda r: (not named(r), far(r)) if has_named else (False, far(r)))
    return near + extra[len(tie):]


def _grid_same_table(pl, of) -> bool:
    """Кусок pl — кусок разрезанной таблицы сетки с того же места тома, что и кусок of."""
    return _is_grid(pl) and bool(pl.get("table_cut")) and pl.get("loc") == of.get("loc")


def _grid_span(index: dict, f, idx: int, pl) -> tuple[int, int]:
    """Номера первого и последнего куска таблицы сетки, в которую входит кусок idx файла f: первый кусок таблицы и
    её продолжения подряд (_grid_cont) с того же места тома."""
    def _txt(i: int) -> str:
        return str((index.get((f, i)) or {}).get("text") or "")

    lo = idx
    while _grid_cont(_cell_pl(index, f, lo), _txt(lo)) and _grid_same_table(_cell_pl(index, f, lo - 1), pl):
        lo -= 1
    hi = idx
    while _grid_cont(_cell_pl(index, f, hi + 1), _txt(hi + 1)) \
            and _grid_same_table(_cell_pl(index, f, hi + 1), pl):
        hi += 1
    return lo, hi


_GRID_PREV_RX = re.compile(r"Продолжение таблицы \(начало на стр\. (\d+)\)")


def _grid_table_spans(index: dict, f, idx: int, pl) -> list[tuple[int, int]]:
    """Части ОДНОЙ таблицы сетки по страницам, по порядку: [(первый кусок, последний кусок), …]. Проверка R_C (круг 3):
    единица-таблица — часть таблицы на одной странице; её продолжение на следующей — отдельная единица с названием
    «Продолжение таблицы (начало на стр. N): …» (так её подписывает загрузчик, _PdfGridTables). В томах примера так
    устроены 63 таблицы из 299 (82 продолжения): находка приносила одну страницу таблицы, и у первой страницы не было
    никакого признака, что строки идут дальше. Часть следующей страницы — та же таблица, если она стоит сразу за этой,
    названа продолжением с той же страницы начала, у неё то же название и та же первая строка шапки."""
    def _txt(i: int) -> str:
        return str((index.get((f, i)) or {}).get("text") or "")

    def _unit(i: int):
        """(первый кусок, последний кусок, страница, страница начала таблицы, первая строка шапки) части с куском i."""
        p = _cell_pl(index, f, i)
        if not _is_grid(p):
            return None
        a, b = _grid_span(index, f, i, p)
        page = _page_of(_cell_pl(index, f, a))
        ls = _txt(a).split("\n", 2)
        m = _GRID_PREV_RX.match(ls[0])
        # название таблицы: у продолжения — после «…(начало на стр. N): », у начала — первая строка без «Над таблицей: »
        name = ls[0][m.end():].lstrip(": ").strip() if m else re.sub(r"^\s*Над таблицей:\s*", "", ls[0]).strip()
        return a, b, page, (int(m.group(1)) if m else page), (ls[1].strip() if len(ls) > 1 else ""), name

    own = _unit(idx)
    if own is None or own[2] is None or not own[4]:
        return [_grid_span(index, f, idx, pl)]
    spans = [(own[0], own[1])]
    start, head = own[3], own[4]

    def _same(name: str) -> bool:               # то же название (у продолжения без названия сверять нечем)
        return not name or not own[5] or name == own[5]

    cur = own
    while start < cur[2]:                       # назад: до страницы, где таблица началась
        prev = _unit(cur[0] - 1)
        if prev is None or prev[2] != cur[2] - 1 or prev[3] != start or prev[4] != head or not _same(prev[5]):
            break
        spans.insert(0, (prev[0], prev[1]))
        cur = prev
    cur = own
    while True:                                 # вперёд: пока следующая часть названа продолжением этой таблицы
        nxt = _unit(cur[1] + 1)
        if nxt is None or nxt[2] != cur[2] + 1 or nxt[3] != start or nxt[2] == nxt[3] or nxt[4] != head \
                or not _same(nxt[5]):
            break
        spans.append((nxt[0], nxt[1]))
        cur = nxt
    return spans


def _grid_part_note(pages: list, k: int) -> str:
    """Признак НЕПОЛНОЙ таблицы (круг 4): таблица идёт на нескольких страницах и целиком в окно таблицы не помещается —
    в выдачу идёт часть найденной страницы (pages[k]), и об этом сказано прямо: где начало и где продолжение. Иначе
    ни ИИ, ни эксперт не видят, что строк больше, чем показано (Пример, №42: одна страница таблицы 5.11 из четырёх)."""
    def _rng(ps: list) -> str:
        ps = [p for p in ps if p is not None]
        return "" if not ps else f"стр. {ps[0]}" if ps[0] == ps[-1] else f"стр. {ps[0]}–{ps[-1]}"

    here, before, after = _rng(pages[k:k + 1]), _rng(pages[:k]), _rng(pages[k + 1:])
    bits = ([f"начало таблицы — на {before}"] if before else []) + ([f"таблица продолжается на {after}"] if after else [])
    if not bits:
        return ""
    return "(таблица приведена не целиком" + (f", здесь только часть со {here}" if here else "") + ": " + "; ".join(bits) + ")"


def _grid_next_page_body(text: str, first_text: str) -> str:
    """Первый кусок части таблицы со следующей страницы без повтора шапки: название («Продолжение таблицы (начало на
    стр. N): …») остаётся — по нему видна граница страниц, строки шапки, те же, что у начала таблицы, убираются."""
    ls, fl = text.split("\n"), first_text.split("\n")
    k = 1
    while k < len(ls) - 1 and k < len(fl) and k <= 6 and ls[k].strip() == fl[k].strip():
        k += 1
    return "\n".join(ls[:1] + ls[k:])


def _grid_distinct(extra: list[dict], index: dict, n: int) -> list[dict]:
    """Первые n таблиц сетки из extra — РАЗНЫХ: куски одной разрезанной таблицы занимают одно место (первый по
    порядку extra). Круг 3: при retrieval.grid_tables_extra = 3 у №42 примера таблица 5.11 пришла дважды — целиком
    по первому куску (оценка 0,451) и ещё раз вторым куском (0,411)."""
    out, seen = [], set()
    for r in extra:
        pl = r.get("payload") or {}
        f, idx = pl.get("file"), pl.get("chunk_index")
        if index and f is not None and idx is not None and (f, idx) in index:
            key = (f, _grid_span(index, f, idx, pl)[0])
        else:
            key = ("", r.get("id"))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
        if len(out) >= n:
            break
    return out


def _part_address(f, i, cell, pl):
    """Адрес конкретной части, без подстановки метаданных соседней находки."""
    address = dict(id=cell["id"], chunk_id=cell["id"], file=f, chunk_index=i,
                   loc=str(pl.get("loc") or ""), page=_page_of(pl))
    for key in ("doc_sha", "section", "page_number", "table_src", "is_table", "version", "raw_sha"):
        if pl.get(key) is not None:
            address[key] = pl[key]
    return address


def _pdf_table_marked(pl):
    # У таблиц из PDF загрузчик указывает адрес «стр. N (таблица)». Старые
    # наборы без адреса и без метаданных документа могут состоять из одних строк.
    loc = str(pl.get("loc") or "")
    return bool(pl.get("doc_sha") or pl.get("table_cut") or type(pl.get("page_number")) is int
                or (pl.get("page_number") is None and _page_of(pl) is not None)
                or ("(таблица)" in loc and _page_of({"loc": loc}) == _page_of(pl)))


def _pdf_adjacent(left, right):
    """Проверить переход вперёд. В индексе таблицы записаны ПОСЛЕ всех текстовых страниц."""
    a, b = left.get("payload") or {}, right.get("payload") or {}
    p, q = _page_of(a), _page_of(b)
    if (p is None) != (q is None):
        return False
    if p is not None and q is not None and q not in (p, p + 1):
        return False
    first, second = bool(left.get("is_table")), bool(right.get("is_table"))
    if not first and not second:
        return True
    if not (_pdf_table_marked(a) or _pdf_table_marked(b)):
        return True
    if first != second or p is None or q != p:
        return False
    # Граница двух разных таблиц бывает и внутри одного листа. У разрезанной
    # строки есть row_cont, у продолжения — копия шапки и служебная строка.
    if b.get("row_cont"):
        return True
    header = str(b.get("table_head") or "")
    if not header:
        header, marker, _ = right["text"].partition("\n" + _GRID_CONT_MARK + "\n")
        if not marker:
            return False
    # В старой нарезке пробелы в шапке продолжения иногда удвоены.
    # Сравниваем целые строки, а не вхождение номера одной таблицы в номер другой.
    words = header.split()
    return bool(words and (a.get("table_head") == header or
                           any(line.split() == words for line in left["text"].splitlines())))


def _neighbors(index, f, idx, neighbors, merge_tables, centers, used, *, by_page=False):
    """Двигаться от попадания в обе стороны до разрыва, без прыжка через чужой фрагмент."""
    own = index[f, idx]
    old = own.get("payload") or {}
    check_pages = by_page or str(f).lower().endswith(".pdf")
    excel = str(f).lower().endswith((".xlsx", ".xlsm"))
    want = {idx}
    for step in (-1, 1):
        extend_table = merge_tables and own.get("is_table")
        i, prev = idx, own
        while True:
            i += step
            cell = index.get((f, i))
            if (not cell or not cell.get("text") or cell.get("id") is None or (f, i) in centers or cell["id"] in used
                    or _is_grid(cell.get("payload"))):
                break
            extend_table = extend_table and cell.get("is_table")
            if abs(i - idx) > neighbors and not extend_table:
                break
            pl = cell.get("payload") or {}
            if pl.get("chunk_index", i) != i or pl.get("file", f) != f:
                break
            if excel and (not old.get("loc") or pl.get("loc") != old["loc"]):
                break
            if any(pl.get(k) and old.get(k) and pl[k] != old[k]
                   for k in ("doc_sha", "file", "section", "version", "raw_sha")):
                break
            if check_pages and not (_pdf_adjacent(prev, cell) if step == 1 else _pdf_adjacent(cell, prev)):
                break
            want.add(i)
            prev = cell
    return want


def expand_hits(hits: list[dict], index: dict, *, neighbors: int = 1,
                merge_tables: bool = True, table_chars: int = 6000) -> list[dict]:
    """Расширить найденные чанки контекстом (пункт 3B).

    Для каждого попадания добавляет соседние чанки того же файла (±neighbors по
    chunk_index). Для PDF отдельно проверяет адрес страницы и продолжение таблицы.
    Текст попадания заменяется на склейку в порядке chunk_index. Дедупликация по
    id, чтобы один и тот же блок не уходил в ИИ много раз.

    index: dict[(file, chunk_index)] -> {"id", "text", "is_table"}.
    """
    if not index:
        return hits
    # Заранее отвести каждому обычному попаданию его собственный фрагмент.
    # Иначе второе окно могло состоять из одной чужой страницы под своей подписью.
    centers = {(pl.get("file"), pl.get("chunk_index")) for h in hits
               if not _is_grid(pl := h.get("payload") or {})}
    used: set[str] = set()
    out: list[dict] = []
    for h in hits:
        pl = h.get("payload", {}) or {}
        f = pl.get("file")
        idx = pl.get("chunk_index")
        if f is None or idx is None or (f, idx) not in index:
            out.append(dict(h, source_conflict=True) if f is not None and idx is not None else h)
            continue
        own = index[f, idx]
        payload = own.get("payload") or {}
        if (own.get("id") is None or not own.get("text") or own["id"] != h.get("id")
                or payload.get("chunk_index", idx) != idx
                or (pl.get("page_number") and payload.get("page_number") and _page_of(pl) != _page_of(payload))
                or any(pl.get(k) and payload.get(k) and pl[k] != payload[k]
                       for k in ("file", "loc", "section", "doc_sha", "version", "raw_sha"))):
            out.append(dict(h, source_conflict=True))  # По этому адресу в индексе другая запись.
            continue
        if own["id"] in used:
            continue  # Дубль той же находки или другой кусок уже показанной таблицы сетки.
        g_heads: set = set()      # первые куски частей таблицы сетки (по страницам): идут со своим названием
        g_first = None            # первый кусок всей таблицы
        g_note = ""               # признак неполной таблицы (части других страниц в окно не поместились)
        if _is_grid(pl):
            # v0.63: таблица по линиям сетки самодостаточна (название, шапка) и повторяет текст страницы; соседние
            # по номеру куски — другие таблицы тома. Берём только куски этой же таблицы: таблица, разрезанная по
            # строкам (table_cut), — её первый кусок и все продолжения (table_head / row_cont), по порядку.
            # Проверка R_C (круг 2): признак row_cont стоит только у продолжения ОДНОЙ длинной строки — в томах примера
            # его нет ни у одного из 512 кусков сетки, и находка была одним куском из 2–5 (таблица платы 7.5 — половина)
            def _txt(i: int) -> str:
                return str((index.get((f, i)) or {}).get("text") or "")

            lo, hi = _grid_span(index, f, idx, pl)
            want = set(range(lo, hi + 1))
            g_heads, g_first = {lo}, lo
            # проверка R_C (круг 3): таблица на нескольких страницах — все её части подряд, если вместе помещаются в
            # окно таблицы; не помещаются — как раньше, часть своей страницы
            _spans = _grid_table_spans(index, f, idx, pl)
            if len(_spans) > 1:
                _all = [i for a, b in _spans for i in range(a, b + 1)]
                _st = {a for a, _b in _spans}
                _first = _txt(_spans[0][0])
                _tot = len(_all) - 1 + sum(
                    len(_txt(i)) if i == _spans[0][0] else
                    len(_grid_next_page_body(_txt(i), _first)) if i in _st else
                    len(_grid_piece_body(_txt(i), _cell_pl(index, f, i))) for i in _all)
                if _tot <= int(table_chars):
                    want, g_heads, g_first = set(_all), _st, _spans[0][0]
                else:
                    # круг 4 (Р3-02): в окно таблица не помещается — идёт часть своей страницы, с явным признаком
                    g_note = _grid_part_note([_page_of(_cell_pl(index, f, a)) for a, _b in _spans],
                                             next((k for k, (a, b) in enumerate(_spans) if a <= idx <= b), 0))
        else:
            want = _neighbors(index, f, idx, neighbors, merge_tables, centers, used)
        parts, merged = [], []
        # v0.58: где в склейке сама находка и сколько в ней табличных чанков — окно фрагмента в контексте
        # ответа строится вокруг находки, а таблица показывается до конца (block1._format_context; Т11 №62:
        # «Итого стволов: 106» стояло в третьем чанке склеенной ведомости и в окно 3000 знаков от начала не входило)
        hit_off, off, n_tab = -1, 0, 0
        # v0.62 (A-01): части склейки со своими страницами — метаданные (сам текст и подпись находки не меняются):
        # по ним страница цитаты «было» берётся у той части, где цитата стоит, а не у найденного чанка
        meta: list[dict] = []
        sep = "\n…\n"
        one_head = False
        if _is_grid(pl) and len(want) > 1:
            # круг 3 (Р2-01): таблица сетки целиком с ОДНОЙ шапкой — если помещается в окно таблицы; длиннее окна —
            # куски остаются с приклеенными шапками (окно вокруг найденной строки должно нести шапку)
            _ws = sorted(want)
            _f0 = _txt(g_first) if g_first is not None else ""
            _len = len(_ws) - 1 + sum(
                len(_txt(i)) if i == g_first else
                len(_grid_next_page_body(_txt(i), _f0)) if i in g_heads else
                len(_grid_piece_body(_txt(i), _cell_pl(index, f, i))) for i in _ws)
            one_head = _len <= int(table_chars)
            if one_head:
                sep = "\n"
        seps: list[str] = []
        for i in sorted(want):
            cell = index.get((f, i))
            if not cell or cell["id"] in used:
                continue
            if cell.get("text"):
                _cpl = cell.get("payload") if isinstance(cell.get("payload"), dict) else {}
                if i == idx:
                    _cpl = {**pl, **_cpl}
                _piece, _sep = cell["text"], sep
                if one_head and parts:
                    if i in g_heads:           # часть таблицы со следующей страницы: название — да, шапка — нет
                        _piece = _grid_next_page_body(cell["text"], _txt(g_first))
                    else:
                        _piece = _grid_piece_body(cell["text"], _cpl)
                        if (_cpl or {}).get("row_cont"):
                            _sep = " "         # продолжение ОДНОЙ строки: части строки соединяет пробел (chunk_table_rows)
                _sep = _sep if parts else ""
                off += len(_sep)
                if i == idx:
                    hit_off = off
                seps.append(_sep)
                parts.append(_piece)
                merged.append(cell["id"])
                meta.append(dict(_part_address(f, i, cell, _cpl), start=off, end=off + len(_piece)))
                off += len(_piece)
                n_tab += 1 if cell.get("is_table") else 0
        if not parts:
            if _is_grid(pl) and index[(f, idx)].get("id") in used:
                continue        # круг 3: эта таблица сетки уже отдана целиком — находкой другого её куска
            out.append(h)
            continue
        used.update(merged)
        new = dict(h)
        joined = "".join(s + p for s, p in zip(seps, parts))
        if g_note:
            joined = joined.rstrip() + "\n" + g_note
        lead = len(joined) - len(joined.lstrip())
        new["text"] = joined.strip()
        new["expanded_from"] = merged
        _n = len(new["text"])
        new["parts"] = [dict(p, start=min(_n, max(0, p["start"] - lead)), end=min(_n, max(0, p["end"] - lead)))
                        for p in meta]
        # Удаление повторной шапки может сблизить строки, разделённые в источнике.
        # Для проверки дословной цитаты нужен исходный чанк, в окно он не добавляется.
        for part in new["parts"]:
            original = index[f, part["chunk_index"]]["text"]
            if original != new["text"][part["start"]:part["end"]]:
                part["original_text"] = original
        new["hit_offset"] = max(0, hit_off - lead) if hit_off >= 0 else 0
        new["table_chunks"] = n_tab
        new["hit_text"] = h.get("text") or ""       # сам найденный чанк (проверки «это содержание?» — по нему)
        out.append(new)
    return out


def _page_of(pl: dict) -> int | None:
    """Номер страницы PDF чанка: payload.page_number или «стр. N» из loc (v0.58)."""
    v = str((pl or {}).get("page_number") or "").strip()
    if not v.isdigit():
        m = re.search(r"стр\.\s*(\d+)", str((pl or {}).get("loc") or ""))
        v = m.group(1) if m else ""
    return int(v) if v.isdigit() else None


@dataclass
class _Corpus:
    ids: list[str] = field(default_factory=list)
    texts: list[str] = field(default_factory=list)
    payloads: list[dict] = field(default_factory=list)
    bm25: Any = None
    by_index: dict = field(default_factory=dict)  # (file, chunk_index) -> {id,text,is_table}
    tokens: Any = None  # предвычисленные токены для BM25 (персистятся на диск)
    has_grid: bool = False  # v0.63: в корпусе есть куски таблиц по линиям сетки (table_src = «grid»)
    n_grid: int = 0         # … и сколько их


def _preload_ml() -> None:
    """Импортировать тяжёлые библиотеки ДО открытия embedded-Qdrant (16.09.2026:
    генерация раздела падала access violation при ленивом импорте pandas/sklearn
    из transformers уже после открытия хранилища; с предзагрузкой — стабильно)."""
    for mod in ("numpy", "pandas", "sklearn", "torch", "sentence_transformers"):
        try:
            __import__(mod)
        except Exception:  # noqa: BLE001 — отсутствие модуля не критично здесь
            pass


class HybridRetriever:
    def __init__(self, cfg: Config, *, embedder: Embedder | None = None,
                 store: VectorStore | None = None, reranker: Reranker | None = None):
        _preload_ml()
        self.cfg = cfg
        self.embedder = embedder or Embedder(cfg)
        # dim — ЛЕНИВО (callable): self.embedder.dim грузит модель ~2.3 ГБ, а в
        # поисковом пути dim не нужен (коллекция уже существует). Модель загрузится
        # при первом реальном embed, а не при создании ретривера.
        self.store = store or VectorStore(cfg, dim=lambda: self.embedder.dim)
        self.reranker = reranker or Reranker(cfg)
        self._corpus_cache: dict[str, _Corpus] = {}
        self._corpus_stamps: dict[str, tuple | None] = {}
        self._corpus_editions: dict[str, tuple] = {}

    # ---- BM25 corpus -----------------------------------------------------
    def close(self) -> None:
        """Освободить embedded-Qdrant (однопроцессный) сразу после поиска."""
        try:
            self.store.close()
        except Exception:  # noqa: BLE001
            pass

    def _corpus_file(self, project: str):
        from ..paths import project_paths
        return project_paths(project)["root"] / "bm25_corpus.pkl"

    def _scroll_corpus(self, project: str) -> _Corpus:
        """Полное чтение коллекции из Qdrant (дорого — только при изменении индекса)."""
        return self._corpus_from_store(self.store, project)

    @staticmethod
    def _corpus_from_store(store, project: str) -> _Corpus:
        corp = _Corpus()
        try:
            client = store.client()
            name = collection_name(project)
            offset = None
            while True:
                points, offset = client.scroll(
                    collection_name=name, with_payload=True, with_vectors=False,
                    limit=512, offset=offset,
                )
                import sys as _sys
                for p in points:
                    pl = p.payload or {}
                    # intern повторяющихся значений: 'file'/'section' одинаковы у
                    # всех чанков одного файла, но scroll даёт отдельные str-копии
                    for _k in ("file", "section"):
                        _v = pl.get(_k)
                        if isinstance(_v, str):
                            pl[_k] = _sys.intern(_v)
                    corp.ids.append(str(p.id))
                    corp.texts.append(pl.get("text", ""))
                    corp.payloads.append(pl)
                if offset is None:
                    break
        except Exception:  # noqa: BLE001
            pass
        # contextual retrieval: если чанк несёт префикс раздела (payload.ctx),
        # BM25 токенизирует его вместе с текстом — «немой» обрывок таблицы
        # становится находимым по словам раздела/файла
        corp.tokens = [
            _tok((pl.get("ctx") + " " + t) if pl.get("ctx") else t)
            for t, pl in zip(corp.texts, corp.payloads)
        ]
        return corp

    @staticmethod
    def _build_by_index(corp: _Corpus) -> None:
        bx: dict = {}
        for pos, (cid, txt, pl) in enumerate(zip(corp.ids, corp.texts, corp.payloads)):
            f = (pl or {}).get("file")
            ci = (pl or {}).get("chunk_index")
            if f is not None and ci is not None:
                # payload — ссылка (не копия), pos — место в корпусе BM25: нужны поиску внутри набора чанков
                # (v0.58, search(chunks=…))
                bx[(f, ci)] = {"id": cid, "text": txt, "is_table": bool(pl.get("is_table")), "payload": pl,
                               "pos": pos}
        corp.by_index = bx
        corp.n_grid = sum(1 for pl in corp.payloads if _is_grid(pl))    # v0.63: сколько в базе кусков таблиц сетки
        corp.has_grid = corp.n_grid > 0

    def file_chunks(self, project: str, file: str) -> list[dict]:
        """Чанки одного файла по порядку (v0.58): [{chunk_index, page, is_table, text}] — для поиска внутри
        приложения тома («Приложение 3.1» — от его заголовка до следующего) и листа смежного тома по штампу
        («…/ТКР.НО.ВР1»). Страница — из payload.page_number (номер страницы PDF, как в «стр. N»)."""
        corp = self._load_corpus(project)
        out: list[dict] = []
        for (f, ci), cell in corp.by_index.items():
            if f != file:
                continue
            pl = cell.get("payload") or {}
            if pl.get("file", f) != f or pl.get("chunk_index", ci) != ci:
                continue
            continuation = {k: pl[k] for k in ("table_cut", "row_cont", "table_head") if pl.get(k)}
            out.append(dict(_part_address(f, ci, cell, pl), **continuation,
                            is_table=bool(cell.get("is_table")), text=cell.get("text") or ""))
        out.sort(key=lambda c: c["chunk_index"])
        return out

    def _restricted_lists(self, project: str, query: str, queries: list[str], chunks, *,
                          candidates: int) -> tuple[list[list[dict]], list[float], list[str]]:
        """Поиск ВНУТРИ заданного набора чанков (v0.58): приложение тома-адресата, лист смежного тома. Плотная
        часть — по векторам самих чанков из кэша эмбеддингов (при индексации они уже посчитаны; Qdrant фильтра по
        номеру чанка в этом слое нет), BM25 — по всему корпусу с отбором набора; чанки без единого общего слова
        с запросом остаются в конце списка (набор узкий — по теме по определению)."""
        corp = self._load_corpus(project)
        from ..versioning.selection import Excluded
        inactive = Excluded(self._inactive(project))
        keys = [k for k in sorted(chunks, key=lambda k: (str(k[0]), k[1]))
                if k in corp.by_index and k[0] not in inactive]
        lists: list[list[dict]] = []
        weights: list[float] = []
        groups: list[str] = []
        if not keys:
            return lists, weights, groups
        cells = [corp.by_index[k] for k in keys]

        def _item(c: dict, score: float) -> dict:
            return {"id": c["id"], "score": float(score), "text": c.get("text") or "", "payload": c.get("payload") or {}}

        grid_on = bool(getattr(self, "_grid_on", False))

        def _cut(order, cs: list[dict]) -> list:
            """Первые candidates кусков набора по порядку. v0.63 (проверка R_C, круг 2): таблицы сетки мест кандидатов
            не занимают и здесь — как в _dense и _bm25 (до GRID_POOL таких таблиц идут следом, сверх предела). Раньше
            список обрезался вместе с ними: на примере в 39 поисках из 77 таблицы сетки заняли 166 мест текстовых
            кандидатов (в одном списке — до 7 из 16). В базе без таблиц сетки — прежний срез."""
            if not grid_on:
                return list(order[:candidates])
            text, grid = [], []
            for i in order:
                if _is_grid(cs[i].get("payload")):
                    if len(grid) < GRID_POOL:
                        grid.append(i)
                elif len(text) < candidates:
                    text.append(i)
                if len(text) >= candidates and len(grid) >= GRID_POOL:
                    break
            return text + grid

        normalize = bool(self.cfg.get("retrieval.rrf_normalize_dense", True))
        dv, cells_d = None, cells
        try:
            import numpy as _np
            if len(cells) <= int(self.cfg.get("retrieval.restricted_dense_max", 400)):
                dv = _np.asarray(self.embedder.embed_documents([c.get("text") or "" for c in cells]), dtype=_np.float32)
            else:
                # большой набор (все приложения тома) — только векторы из кэша (при индексации они там), без
                # пересчёта на CPU; чанки без вектора остаются только в BM25
                dv, cells_d = self._cached_vectors(cells)
        except Exception as e:  # noqa: BLE001
            print(f"[retrieval] векторы набора чанков: {e}", flush=True)
            dv = None
        if dv is not None and len(dv):
            try:
                import numpy as _np
                for q in queries:
                    qv = _np.asarray(self.embedder.embed_queries([q])[0], dtype=_np.float32)
                    sc = dv @ qv
                    order = _cut(_np.argsort(-sc, kind="stable"), cells_d)
                    lists.append([_item(cells_d[i], sc[i]) for i in order])
                    weights.append(float(self.cfg.get("retrieval.dense_weight", 1.0)))
                    groups.append("dense" if normalize else "flat")
            except Exception as e:  # noqa: BLE001 — без плотной части остаётся BM25
                print(f"[retrieval] плотный поиск в наборе чанков: {e}", flush=True)
        if self.cfg.get("retrieval.use_bm25", True) and corp.bm25:
            scores = corp.bm25.get_scores(_tok(query))
            ranked = sorted(range(len(cells)), key=lambda i: -float(scores[cells[i]["pos"]]) if "pos" in cells[i] else 0.0)
            lists.append([_item(cells[i], scores[cells[i]["pos"]] if "pos" in cells[i] else 0.0)
                          for i in _cut(ranked, cells)])
            weights.append(float(self.cfg.get("retrieval.bm25_weight", 1.0)))
            groups.append("bm25")
        return lists, weights, groups

    def _cached_vectors(self, cells: list[dict]):
        """Векторы чанков ТОЛЬКО из дискового кэша эмбеддингов (без модели) → (матрица, чанки с вектором) или
        (None, []); у заглушек эмбеддера без кэша — (None, [])."""
        import numpy as _np
        cobj = getattr(self.embedder, "_cache_obj", None)
        mid_fn = getattr(self.embedder, "_cache_model_id", None)
        if not callable(cobj) or not callable(mid_fn):
            return None, []
        cache = cobj()
        mid = mid_fn()
        keys = [cache.key(mid, c.get("text") or "") for c in cells]
        have = cache.get_many(list(dict.fromkeys(keys)))
        got = [(c, have[k]) for c, k in zip(cells, keys) if k in have]
        if not got:
            return None, []
        return _np.vstack([v for _c, v in got]).astype(_np.float32), [c for c, _v in got]

    def _build_bm25(self, corp: _Corpus) -> None:
        if corp.tokens is None:
            corp.tokens = [
                _tok((pl.get("ctx") + " " + t) if pl.get("ctx") else t)
                for t, pl in zip(corp.texts, corp.payloads)
            ]
        if corp.texts and self.cfg.get("retrieval.use_bm25", True):
            try:
                from rank_bm25 import BM25Okapi
                # v0.63 (проверка R_C, круг 2): статистика слов — без таблиц сетки (см. _Bm25NoGridStats)
                grid = [k for k, pl in enumerate(corp.payloads) if _is_grid(pl)]
                if 0 < len(grid) < len(corp.tokens) and _num_setting(self.cfg, "retrieval.grid_tables_extra", 1, int) >= 0:
                    corp.bm25 = _Bm25NoGridStats(corp.tokens, grid)
                else:
                    corp.bm25 = BM25Okapi(corp.tokens)
            except Exception:  # noqa: BLE001
                corp.bm25 = None

    @staticmethod
    def _corpus_stamp(fp):
        from ..file_revision import file_revision
        try:
            return file_revision(fp)
        except OSError:
            return None

    @staticmethod
    def _write_corpus(fp, corp: _Corpus) -> None:
        """Единый формат и для поиска, и для полной переиндексации."""
        import pickle
        with fp.open("wb") as stream:
            pickle.dump({"count": len(corp.ids), "ids": corp.ids, "texts": corp.texts,
                         "payloads": corp.payloads, "tokens": corp.tokens}, stream)

    def _load_corpus(self, project: str) -> _Corpus:
        """BM25-корпус с ПЕРСИСТЕНТНЫМ кэшем (оптимизация М4).

        Раньше при каждом запуске пайплайна корпус собирался scroll'ом ВСЕЙ
        коллекции Qdrant + полной токенизацией. Теперь ids/texts/payloads/tokens
        кэшируются на диск (root/bm25_corpus.pkl); инвалидация — по числу точек
        в коллекции (store.count): индекс не менялся → читаем с диска без scroll.
        """
        from ..index.registry_sync import check_search, edition_key, matching_points
        state = check_search(project)
        editions = edition_key(state)
        fp = self._corpus_file(project)
        if project in self._corpus_cache:
            # Новый индекс может иметь то же число точек. Повторное открытие поиска
            # должно увидеть новую редакцию, даже если объект ретривера остался в памяти.
            stamps = self._corpus_stamps
            # Непосредственно переданный корпус в памяти не имеет файловой метки.
            # Эта ветка допустима только пока у объекта нет реестра на диске.
            if project not in stamps and not state:
                return self._corpus_cache[project]
            if (self._corpus_editions.get(project) == editions
                    and stamps.get(project) and stamps[project] == self._corpus_stamp(fp)):
                return self._corpus_cache[project]
            self._corpus_cache.pop(project, None)
            getattr(self, "_inactive_cache", {}).pop(project, None)
        try:
            count = int(self.store.count(project))
        except Exception:  # noqa: BLE001
            count = -1

        corp: _Corpus | None = None
        stamp = self._corpus_stamp(fp)
        if count > 0 and stamp is not None:
            try:
                import pickle
                import sys as _sys
                # потоковый pickle.load: read_bytes() держал бы весь блоб
                # (~60-180 МБ на 40-50k чанков) поверх построенных объектов
                with fp.open("rb") as f:
                    data = pickle.load(f)
                if (data.get("count") == count and isinstance(data.get("ids"), list)
                        and len(data["ids"]) == len(data["texts"]) == len(data["payloads"]) == count
                        and (not data.get("tokens") or len(data["tokens"]) == count)
                        and matching_points(state, data["payloads"], complete=True)):
                    toks = data.get("tokens")
                    if toks:  # ре-интернируем токены из старого pkl (см. _tok)
                        toks = [[_sys.intern(t) for t in row] for row in toks]
                    corp = _Corpus(ids=data["ids"], texts=data["texts"],
                                   payloads=data["payloads"], tokens=toks)
            except Exception:  # noqa: BLE001
                corp = None

        if corp is None:  # промах кэша / индекс изменился → читаем Qdrant и сохраняем
            corp = self._scroll_corpus(project)
            if not matching_points(state, corp.payloads):
                raise ValueError("В поиске другая редакция документов. Сверьте резервные копии проекта и базы.")
            if corp.ids and len(corp.ids) == count:
                try:
                    fp.parent.mkdir(parents=True, exist_ok=True)
                    tmp = fp.with_suffix(".pkl.tmp")
                    self._write_corpus(tmp, corp)
                    tmp.replace(fp)
                    stamp = self._corpus_stamp(fp)
                except Exception:  # noqa: BLE001
                    pass

        self._build_by_index(corp)
        self._build_bm25(corp)
        # токены после сборки BM25 больше нигде не нужны (запрос токенизируется
        # заново) — освобождаем десятки-сотни МБ на большой базе. pkl уже записан.
        corp.tokens = None
        self._corpus_stamps[project] = stamp
        self._corpus_editions[project] = editions
        self._corpus_cache[project] = corp
        return corp

    # ---- single components ----------------------------------------------
    def _inactive(self, project: str) -> set[str]:
        """Файлы неактуальных версий документов (выбор пользователя во вкладке
        ЗАГРУЗКА → «Версии документов»): из поиска исключаются, чтобы ответы не
        опирались на старую редакцию тома. Выбор действует со следующего запроса."""
        from ..versioning.selection import read
        return set(read(project, check_index=True, search=True).disabled)

    def _dense(self, project: str, query: str, *, candidates: int,
               sections, exclude_sections) -> list[dict]:
        qv = self.embedder.embed_queries([query])[0]
        ff = getattr(self, "_files_filter", None)
        grid_on = bool(getattr(self, "_grid_on", False))
        base = candidates * (4 if ff else 1)
        # v0.63: в базе с таблицами сетки запрашиваем с запасом на все такие таблицы (их может оказаться впереди
        # сколько угодно, в том числе из других томов) — мест текстовых кандидатов они не занимают
        hits = self.store.search(project, qv,
                                 top=base + (min(int(getattr(self, "_grid_n", 0)), GRID_FETCH_MAX) if grid_on else 0),
                                 sections=sections, exclude_sections=exclude_sections)
        from ..index.registry_sync import check_search, matching_points
        if hits and not matching_points(check_search(project), (h.get("payload") or {} for h in hits)):
            raise ValueError("В поиске другая редакция документов. Сверьте резервные копии проекта и базы.")
        grid: list[dict] = []
        if grid_on:
            grid = [h for h in hits if _is_grid(h.get("payload"))]
            hits = [h for h in hits if not _is_grid(h.get("payload"))][:base]     # как запрос top=base без таблиц сетки
        inactive = self._inactive(project)
        if inactive:
            from ..versioning.selection import Excluded
            inactive = Excluded(inactive)
            hits = [h for h in hits if (h.get("payload") or {}).get("file") not in inactive]
            grid = [h for h in grid if (h.get("payload") or {}).get("file") not in inactive]
        if ff:
            hits = [h for h in hits if (h.get("payload") or {}).get("file") in ff][:candidates]
            grid = [h for h in grid if (h.get("payload") or {}).get("file") in ff]
        return hits + grid[:GRID_POOL]

    def _bm25(self, project: str, query: str, *, candidates: int,
              sections, exclude_sections) -> list[dict]:
        corp = self._load_corpus(project)
        if not corp.bm25:
            return []
        scores = corp.bm25.get_scores(_tok(query))
        # argsort C-уровня вместо Python-сортировки всего корпуса на каждый запрос;
        # kind="stable" + минус сохраняет прежний порядок при равных баллах.
        import numpy as _np
        order = _np.argsort(-_np.asarray(scores), kind="stable")
        out: list[dict] = []
        sset = set(sections) if sections else None
        xset = set(exclude_sections) if exclude_sections else None
        from ..versioning.selection import Excluded
        inactive = Excluded(self._inactive(project))
        grid_on = bool(getattr(self, "_grid_on", False))
        n_grid = 0
        for i in order:
            if float(scores[i]) <= 0.0:
                break  # порядок убывающий: дальше только нерелевантные (нулевые)
            pl = corp.payloads[i]
            sec = pl.get("section")
            if sset and sec not in sset:
                continue
            if xset and sec in xset:
                continue
            if pl.get("file") in inactive:
                continue
            ff = getattr(self, "_files_filter", None)
            if ff and pl.get("file") not in ff:
                continue
            if grid_on and _is_grid(pl):                 # v0.63: таблица сетки места кандидата не занимает
                if n_grid < GRID_POOL:
                    out.append({"id": corp.ids[i], "score": float(scores[i]), "text": corp.texts[i], "payload": pl})
                    n_grid += 1
                continue
            out.append({"id": corp.ids[i], "score": float(scores[i]),
                        "text": corp.texts[i], "payload": pl})
            if len(out) - n_grid >= candidates:
                break
        return out

    @staticmethod
    def _rrf(result_lists: list[list[dict]], *, k: int = 60,
             weights: list[float] | None = None,
             groups: list[str] | None = None) -> list[dict]:
        """Reciprocal Rank Fusion по id чанка с ПОСПИСОЧНЫМИ весами.

        weights (параллельно result_lists) позволяет не дать одному BM25-списку
        утонуть среди нескольких dense-списков расширения запроса.

        groups (опционально, параллельно result_lists): списки с меткой "dense"
        нормируются ПОДОКУМЕНТНО — вклад документа делится на число dense-списков,
        где он встретился (средний reciprocal-rank), а не на общее число списков.
        Иначе (деление веса на N списков) одиночная чисто-семантическая находка
        получала бы 1/N веса и тонула ниже ХУДШЕГО элемента полного BM25-списка.
        """
        agg: dict[str, dict] = {}
        for li, lst in enumerate(result_lists):
            w = 1.0 if weights is None else float(weights[li])
            grp = groups[li] if groups else None
            for rank, item in enumerate(lst):
                cid = item["id"]
                node = agg.setdefault(cid, {"item": item, "rrf": 0.0,
                                            "d_sum": 0.0, "d_cnt": 0})
                rr = w * (1.0 / (k + rank + 1))
                if grp == "dense":
                    node["d_sum"] += rr
                    node["d_cnt"] += 1
                else:
                    node["rrf"] += rr
        for node in agg.values():
            if node["d_cnt"]:
                node["rrf"] += node["d_sum"] / node["d_cnt"]  # средний RR по dense
        fused = sorted(agg.values(), key=lambda x: x["rrf"], reverse=True)
        out = []
        for n in fused:
            it = dict(n["item"])
            it["rrf_score"] = n["rrf"]
            out.append(it)
        return out

    @staticmethod
    def _dedup_near(pool: list[dict], *, threshold: float = 0.9) -> list[dict]:
        """Убрать near-дубликаты в пуле (разные версии одного тома: v1/корр/финал),
        чтобы они не вытесняли разнообразие фактов из top-k. Jaccard по шинглам.

        Из группы дублей выживает АКТУАЛЬНАЯ редакция (по маркерам версии в имени
        файла: корр/изм/v3 > исходная), а не просто первая по RRF — иначе в ответ
        могла попасть устаревшая формулировка."""
        try:
            from ..ingest.dedup import shingles
            from ..versioning.versions import _version_rank
        except Exception:  # noqa: BLE001
            return pool

        _rank_cache: dict[str, int] = {}

        def _rank(it: dict) -> int:
            f = ((it.get("payload") or {}).get("file") or "")
            if f not in _rank_cache:
                try:
                    _rank_cache[f] = int(_version_rank(f)[0])
                except Exception:  # noqa: BLE001
                    _rank_cache[f] = 0
            return _rank_cache[f]

        kept: list[dict] = []
        sigs: list[set] = []
        for it in pool:
            sh = shingles(it.get("text", "") or "")
            dup_at = -1
            for j, prev in enumerate(sigs):
                if sh and prev:
                    inter = len(sh & prev)
                    uni = len(sh | prev)
                    if uni and inter / uni >= threshold:
                        dup_at = j
                        break
            if dup_at < 0:
                kept.append(it)
                sigs.append(sh)
            elif _rank(it) > _rank(kept[dup_at]):
                # новее по версии — заменяем выжившего НА ТОЙ ЖЕ позиции пула
                # (позиция = сила RRF-сигнала группы; реранкер дальше рескорит)
                kept[dup_at] = it
                sigs[dup_at] = sh
        return kept

    def _grid_pick(self, project: str, extra: list[dict], n: int) -> list[dict]:
        """Не больше n таблиц сетки сверх мест, и это разные таблицы (_grid_distinct). Одна таблица — прежний срез."""
        if n <= 1 or len(extra) <= 1:
            return extra[:n]
        try:
            index = self._load_corpus(project).by_index
        except Exception:  # noqa: BLE001
            index = None
        return _grid_distinct(extra, index or {}, n)

    # ---- public API ------------------------------------------------------
    def search(self, project: str, query: str, *, top: int | None = None,
               candidates: int | None = None, sections: list[str] | None = None,
               exclude_sections: list[str] | None = None,
               use_expansion: bool | None = None,
               expansions: list[str] | None = None,
               files: list[str] | None = None,
               chunks=None, grid_pages=None) -> list[dict]:
        """files — ограничить поиск конкретными файлами (payload.file): так
        берутся фрагменты ТОМА-АДРЕСАТА для контракта «было» (v0.55).
        chunks — набор (file, chunk_index): искать только среди них (v0.58: приложение тома, лист по штампу).
        grid_pages — [(файл, первая стр., последняя стр.)]: страницы приложения, названного в замечании; среди равных
        по оценке таблиц сетки первой идёт таблица с этих страниц (_grid_near_text). На текстовые находки не влияет."""
        from ..index.registry_sync import check_search
        check_search(project)
        top = top or int(self.cfg.get("retrieval.top_k", 8))
        self._files_filter = set(files) if files else None
        # v0.63: таблицы по линиям сетки повторяют текст своих страниц — мест текстовых находок не занимают.
        # retrieval.grid_tables_extra: сколько таких таблиц добавить СВЕРХ мест (0 — не добавлять; −1 — прежнее
        # поведение: таблицы сетки наравне с текстом). В базе без таблиц сетки поиск идёт прежним путём.
        grid_extra = _num_setting(self.cfg, "retrieval.grid_tables_extra", 1, int)
        self._grid_on, self._grid_n = False, 0
        if grid_extra >= 0:
            try:
                self._grid_n = int(getattr(self._load_corpus(project), "n_grid", 0) or 0)
                self._grid_on = self._grid_n > 0
            except Exception:  # noqa: BLE001
                self._grid_on, self._grid_n = False, 0
        grid_on = self._grid_on
        candidates = candidates or int(self.cfg.get("retrieval.candidates", 60))
        use_expansion = self.cfg.get("retrieval.use_query_expansion", True) if use_expansion is None else use_expansion

        # expansions можно передать готовыми (батчевый путь из batch_search —
        # расширения посчитаны параллельно). Иначе считаем здесь по одному.
        if expansions is not None:
            queries = expansions or [query]
        elif use_expansion:
            queries = expand_query(query, self.cfg, n=int(self.cfg.get("retrieval.expansions", 3)))
        else:
            queries = [query]

        # прогрев кэша эмбеддингов одним батчем (иначе каждая перефраза — свой
        # отдельный прогон энкодера; batch_search это уже делает, тут — одиночный путь)
        if len(queries) > 1:
            try:
                self.embedder.embed_queries(queries)
            except Exception:  # noqa: BLE001
                pass
        if chunks is not None:
            lists, weights, groups = self._restricted_lists(project, query, queries, chunks, candidates=candidates)
        else:
            lists = []
            for q in queries:
                lists.append(self._dense(project, q, candidates=candidates,
                                         sections=sections, exclude_sections=exclude_sections))
            # Нормировка dense — ПОДОКУМЕНТНАЯ (средний reciprocal-rank по dense-спискам,
            # где документ встретился): семантика не топит единственный BM25-список,
            # но и одиночная чисто-семантическая находка не теряет вес (раньше деление
            # веса на N списков опускало её ниже худшего элемента BM25).
            dense_w = float(self.cfg.get("retrieval.dense_weight", 1.0))
            normalize = bool(self.cfg.get("retrieval.rrf_normalize_dense", True))
            weights = [dense_w] * len(lists)
            groups = ["dense" if normalize else "flat"] * len(lists)
            # BM25 по исходному замечанию (точные термины важнее перефраза)
            if self.cfg.get("retrieval.use_bm25", True):
                lists.append(self._bm25(project, query, candidates=candidates,
                                        sections=sections, exclude_sections=exclude_sections))
                weights.append(float(self.cfg.get("retrieval.bm25_weight", 1.0)))
                groups.append("bm25")

        g_fused: list[dict] = []
        if grid_on:
            g_lists = [[it for it in lst if _is_grid(it.get("payload"))] for lst in lists]
            lists = [[it for it in lst if not _is_grid(it.get("payload"))] for lst in lists]
            if grid_extra > 0 and any(g_lists):
                g_fused = self._rrf(g_lists, k=int(self.cfg.get("retrieval.rrf_k", 60)),
                                    weights=weights, groups=groups)[:GRID_POOL]
        fused = self._rrf(lists, k=int(self.cfg.get("retrieval.rrf_k", 60)),
                          weights=weights, groups=groups)
        # опциональный near-dup фильтр (версии одного тома) — до реранка
        if self.cfg.get("retrieval.dedup_near", False):
            fused = self._dedup_near(
                fused, threshold=float(self.cfg.get("retrieval.dedup_near_threshold", 0.9)))
        pool = fused[: max(candidates, top)]

        if self.cfg.get("retrieval.use_rerank", True) and pool:
            if g_fused:
                # одна оценка на всех: порядок текстовых находок от присутствия таблиц не зависит (оценка — по паре)
                ranked = self.reranker.rerank(query, pool + g_fused, top=len(pool) + len(g_fused))
                results = [r for r in ranked if not _is_grid(r.get("payload"))][:top]
                floor = results[-1].get("rerank_score") if len(results) >= top else None
                # проверка R_C (круг 2): таблица сверх мест — только если она сама по теме запроса. Порог «не хуже
                # последней текстовой находки» этого не даёт, когда текстовые находки случайные (том-адресат всегда
                # отдаёт три лучших, хотя бы с оценкой 0,002): на примере 9 из 29 добавленных таблиц имели оценку
                # ниже 0,04 (треть знаков всех таблиц сетки в контексте). retrieval.grid_tables_min_score, 0 — без порога
                g_min = _num_setting(self.cfg, "retrieval.grid_tables_min_score", 0.1)
                extra = [r for r in ranked if _is_grid(r.get("payload"))
                         and (floor is None or r.get("rerank_score") is None
                              or r["rerank_score"] >= floor)
                         and (r.get("rerank_score") is None or r["rerank_score"] >= g_min)]
                results += self._grid_pick(project, _grid_near_text(extra, results, grid_pages), grid_extra)
            else:
                results = self.reranker.rerank(query, pool, top=top)
        else:
            results = pool[:top]
            if g_fused:
                floor = results[-1].get("rrf_score", 0.0) if len(results) >= top else None
                results += self._grid_pick(project, [g for g in g_fused if floor is None
                                                     or g.get("rrf_score", 0.0) >= floor], grid_extra)

        # расширение контекста соседями + склейка таблиц (пункт 3B)
        if self.cfg.get("retrieval.expand_context", True) and results:
            corp = self._load_corpus(project)
            results = expand_hits(
                results, corp.by_index,
                neighbors=int(self.cfg.get("retrieval.context_neighbors", 1)),
                merge_tables=bool(self.cfg.get("retrieval.merge_tables", True)),
                # окно фрагмента-таблицы в контексте ответа (block1._format_context): целая таблица сетки с одной шапкой
                table_chars=(_num_setting(self.cfg, "retrieval.table_snippet_chars", 0, int)
                             or 2 * _num_setting(self.cfg, "retrieval.snippet_chars", 3000, int)),
            )
        return results

    def batch_search(self, project: str, queries: list[str], **kw) -> list[list[dict]]:
        """Подготавливает корпус один раз и ищет по списку замечаний.

        Корпус BM25 и модель эмбеддингов загружаются единожды. Дополнительно
        (оптимизация М4):
          * расширение запросов считается ПАРАЛЛЕЛЬНО для всех замечаний разом
            (expand_query_batch) вместо N последовательных вызовов LLM;
          * все уникальные запросы предварительно эмбеддятся одним батчем —
            прогрев дискового кэша, чтобы per-query поиск шёл из кэша.
        """
        self._load_corpus(project)

        use_expansion = kw.pop("use_expansion", None)
        if use_expansion is None:
            use_expansion = self.cfg.get("retrieval.use_query_expansion", True)

        # 1) параллельное расширение (или просто исходные запросы)
        if use_expansion:
            all_expansions = expand_query_batch(
                queries, self.cfg, n=int(self.cfg.get("retrieval.expansions", 3)))
        else:
            all_expansions = [[q] for q in queries]

        # 2) прогрев кэша эмбеддингов одним батчем по всем уникальным запросам
        try:
            uniq = list(dict.fromkeys(q for exp in all_expansions for q in exp))
            if uniq:
                self.embedder.embed_queries(uniq)
        except Exception:  # noqa: BLE001
            pass

        return [self.search(project, q, expansions=exp, **kw)
                for q, exp in zip(queries, all_expansions)]
