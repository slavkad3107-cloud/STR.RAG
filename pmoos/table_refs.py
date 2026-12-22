"""Номер содержательной таблицы берётся из текста, не из порядкового номера блока DOCX."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal

from .pipeline.volnum import file_volume_token, volume_numbers

_NUM = r"((?:[А-ЯA-Z][ \t]*\.[ \t]*)?\d{1,5}(?:\.\d{1,5})*[А-ЯA-Z]?)(?!\w|\.\d)"
_TABLE = re.compile(r"(?<!\w)табл(?:иц(?:а|ы|е|у|ей|ах|ам|ами)?|\.)[^\S\n]*(?:№[^\S\n]*)?" + _NUM, re.I)
_MORE = re.compile(r"[ \t]*(,|и|[–—‑-])[ \t]*(?:№[ \t]*)?" + _NUM, re.I)
_INTERNAL = re.compile(r"\bлист(?:е|а|у|ом)?\s+исходных\s+данных\b", re.I)


def table_labels(text):
    out = set()
    for m in _TABLE.finditer(text or ""):
        prev = re.sub(r"\s+", "", m.group(1)).upper()
        out.add(prev)
        if not re.match(r"таблиц(?:ы|ах|ам|ами)\b|табл\.", m.group(), re.I):
            continue
        end = m.end()
        while more := _MORE.match(text, end):
            nxt = re.sub(r"\s+", "", more.group(2)).upper()
            if _unit(text[more.end():more.end()+35])[0]:
                break
            if more.group(1) in "–—‑-":
                head, dot, left = prev.rpartition(".")
                right_head, _, right = nxt.rpartition(".")
                if head == right_head and left.isdecimal() and right.isdecimal() and 0 < int(right)-int(left) <= 25:
                    out.update(f"{head}{dot}{n}" for n in range(int(left)+1, int(right)))
                else:
                    out.add(f"{prev}–{nxt}")
            out.add(nxt)
            prev, end = nxt, more.end()
    return out


_PAGE = re.compile(r"\b(?:стр(?:аниц[еаыу]?)?\.?|с\.)\s*(\d{1,5})\b", re.I)
_SENTENCE = re.compile(r"[\n;!?]+|(?<=[а-яё])\.\s+(?=[А-ЯЁ])")
_ID = re.compile(r"\b(?:иза(?:в)?|источник[а-яё]*|строка|строке|строки)\s*(?:№\s*)?(\d{1,8})\b", re.I)
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
_TERM = re.compile(r"\b(высот|диаметр|длин|ширин|глубин|площад|масс|объ[её]м|расход|скорост|температур|"
                   r"оксид|диоксид|азот|углерод|сер[аыуе]|саж|пыл[ьи]|аммиак|метан|бензол|формальдегид|"
                   r"строительств|эксплуатац|дневн|ночн|грунт|отход|песок|песк|щебен|щебн|вод[аыоуе])\w*", re.I)
_CAP = re.compile(r"^(?:(?:над таблицей|продолжение таблицы \(начало на стр\. \d+\)):\s*)*"
                  r"(?:продолжение\s+(?=таблицы\b)|(?=таблица\b|табл\.))", re.I)
_SEP = re.compile(r"(?<!\w)[−-]?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?(?![\d]|[.,]\d)")
_EXTRA_UNITS = re.compile(r"(см|дм|мкм|нм|º[сc])\b", re.I)
_SCALE = re.compile(r"\b(?:тыс(?:яч\w*)?|млн|миллион\w*|млрд)\b", re.I)
_ID_COLUMN = re.compile(r"\b(?:иза(?:в)?|источник\w*|номер)\b|№", re.I)


def _parts(a):
    yield a.get("user_answer") or a.get("answer"), ""
    targets = a.get("target_volumes")
    target = str(targets[0]) if isinstance(targets, list) and len(targets) == 1 else ""
    for k in ("correction", "edit_location", "edit_shall"):
        yield a.get(k), target if k.startswith("edit_") else ""
    edits = a.get("volume_edits")
    if isinstance(edits, dict):
        for token, edit in edits.items():
            if isinstance(edit, dict):
                for k in ("edit_location", "edit_shall"):
                    yield edit.get(k), str(token)


def _excerpts(a):
    # Выдержка из другого результата поиска не подтверждает ссылку ИИ.
    for r in a.get("sources") or a.get("retrieved_sources") or []:
        if isinstance(r, dict):
            yield (str(r.get("file") or ""), str(r.get("loc") or ""),
                   str(r.get("snippet") or r.get("text") or ""))


def _caption(line):
    line = line.strip(" \t|*#…")
    head = _CAP.match(line)
    m = _TABLE.match(line, head.end()) if head else None
    return re.sub(r"\s+", "", m.group(1)).upper() if m else ""


def _tables(snippet):
    current, rows = "", []
    for line in snippet.splitlines():
        label = _caption(line)
        if label:
            if current:
                yield current, rows
            current, rows = label, []
        elif current and ("|" in line or "\t" in line):
            rows.append(line)
        elif rows and line.strip():
            yield current, rows
            current, rows = "", []
    if current:
        yield current, rows


def _candidates(excerpts, corpus=None):
    grid = (corpus or {}).get("grid_tables", {})
    for file, loc, snippet in excerpts:
        vol = file_volume_token(file)
        page = _PAGE.search(loc)
        pg = int(page.group(1)) if page else None
        # Привязываем к файлу и листу поиска. Продолжение имеет тот же
        # корень и заголовок. Чужие таблицы с соседних листов не включаем.
        if pg:
            for (root, title), by_page in grid.get(file, {}).items():
                label = _caption(title)
                if label and (root == pg or pg in by_page):
                    header = ""
                    for p, chunks in sorted(by_page.items()):
                        for chunk in chunks:
                            lines = chunk.splitlines()
                            if lines and _is_header(_fields(lines[0])):
                                header = lines[0]
                            elif header:
                                lines.insert(0, header)
                            yield label, vol, p, lines
        if corpus is not None:
            # В актуальном индексе номер, страница или файл могли измениться.
            # Старая выдержка сама по себе больше не является подтверждением.
            if file in grid or not pg:
                continue
            current = (corpus.get("pages") or {}).get((file, pg), [])
            if not any(snippet.strip("… ").strip() in s for s in current):
                continue
        for label, rows in _tables(snippet):
            yield label, vol, pg, rows


def _terms(text):
    words = {m.group(1).lower().replace("ё", "е") for m in _TERM.finditer(text)}
    return {w[:3] if w[:3] in {"вод", "щеб", "пес", "сер", "пыл"} else w for w in words}


def _fields(text):
    return [s.strip(" *") for s in text.strip().strip("|").replace("\t", "|").split("|")]


def _unit(text):
    from .pipeline.volumes import _unit_fam_at
    text = text.lstrip()
    m = _EXTRA_UNITS.match(text)
    if m:
        return ("deg" if text.startswith("º") else m.group().lower()), m.group()
    family, unit = _unit_fam_at(text, 0)
    if text[len(unit):].lstrip().startswith("/") or (_SCALE.match(text) and not _SCALE.match(unit)):
        return "unknown", text[:20].strip()
    return family, unit


def _header_unit(text):
    for word in re.finditer(r"(?<!\w)(?=[а-яА-Я%°])", text):
        family, unit = _unit(text[word.start():])
        if family and not text[word.start()+len(unit):].lstrip().startswith("/"):
            return family
    return ""


def _decimal(value):
    return Decimal(re.sub(r"\s+", "", value).replace(",", ".").replace("−", "-"))


def _measurements(clause):
    from .pipeline.volumes import _NUM_TOK_RX
    # Номера тома, таблицы и страницы не являются измерениями.
    clean = _TABLE.sub(" ", clause)
    for m in _NUM_TOK_RX.finditer(clean):
        family, unit = _unit(clean[m.end():])
        if family:
            sign = "-" if m.start() and clean[m.start()-1] in "-−" else ""
            val = sign + re.sub(r"\s+", "", m.group())
            yield _decimal(val), family, f"{val} {unit}"


def _is_header(cells):
    return not any(_SEP.match(c) and not _YEAR.match(c) for c in cells) and any(
        re.search(r"[а-яё]", c, re.I) for c in cells)


def _cell_match(rows, clause, value, family):
    """Проверка одной ячейки. Единица может быть в самой ячейке или в её шапке."""
    if family == "unknown":
        return False
    ids = _ID.findall(clause)
    years = set(_YEAR.findall(clause))
    terms = _terms(clause)
    header = []
    for line in rows:
        if "|" not in line and "\t" not in line:
            continue
        cells = _fields(line)
        if _is_header(cells):
            header = cells
            continue
        if any(not any(c.strip("№ ") == n and j < len(header) and _ID_COLUMN.search(header[j])
                       for j, c in enumerate(cells)) for n in ids):
            continue
        for i, cell in enumerate(cells):
            number = _SEP.match(cell)
            if not number or _decimal(number.group()) != value:
                continue
            title = header[i] if len(header) == len(cells) else ""
            tail = cell[number.end():].strip()
            fam, unit = _unit(tail)
            if tail and (not fam or tail[len(unit):].strip(" .") or fam != family):
                continue
            column_unit = _header_unit(title)
            if (not tail or column_unit) and column_unit != family:
                continue
            row_label = " ".join(c for j, c in enumerate(cells) if j != i and not _SEP.match(c))
            context = title + " " + row_label
            if years - set(_YEAR.findall(title + " " + " ".join(c for c in cells if _YEAR.fullmatch(c)))):
                continue
            if terms <= _terms(context):
                return True
    return False


def _check(clause, fallback, tables):
    labels = sorted(table_labels(clause))
    volumes = volume_numbers(clause) or ([fallback] if fallback else [])
    page = _PAGE.search(clause)
    values = list(_measurements(clause))
    for label in labels:
        for token in volumes or [""]:
            name = "таблица " + label
            if token:
                name += f" (том {token})"
            if page:
                name += f", стр. {page.group(1)}"
            matches = [rows for number, vol, pg, rows in tables if number == label
                       and (not token or token == vol) and (not page or int(page.group(1)) == pg)]
            if not matches:
                yield name
            # Разные применения одного и того же числа нельзя доказывать
            # совпадением одной строки. Сложные перечисления сверяет эксперт.
            if values and (len(labels) > 1 or len(volumes) > 1 or len(values) > 1):
                yield name + " — сверить распределение значений по строкам и столбцам"
            elif values:
                val, family, raw = values[0]
                if not any(_cell_match(rows, clause, val, family) for rows in matches):
                    yield name + " — сверить по ячейке " + raw


def _key(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode("utf-8")).hexdigest()


def _claims(a, text, vol_token):
    parts = [(text, vol_token)] if text is not None else _parts(a)
    for part, token in parts:
        if part and _TABLE.search(str(part)):
            previous = ""
            for sentence in _SENTENCE.split(str(part)):
                if _TABLE.search(sentence):
                    if re.match(r"^\s*см\.?\s+табл", sentence, re.I) and not _TABLE.search(previous):
                        sentence = previous + " " + sentence
                    yield sentence.strip(), "" if volume_numbers(sentence) else token
                previous = sentence


def refresh_table_checks(a, corpus):
    """Запоминаем результат сверки с сеткой из индекса без копирования страниц в answers.json."""
    cache = {}
    if (corpus.get("grid_tables") or corpus.get("pages")) and ("sources" in a or "retrieved_sources" in a):
        claims = set(_claims(a, None, ""))
        if claims:
            excerpts = list(_excerpts(a))
            tables = list(_candidates(excerpts, corpus))
            cache = {"sources": _key(excerpts), "results": {
                _key([sentence, token]): list(_check(sentence, token, tables))
                for sentence, token in sorted(claims)
            }}
    if cache == (a.get("table_checks") or {}):
        return 0
    if cache:
        a["table_checks"] = cache
    else:
        a.pop("table_checks", None)
    return 1


def table_warnings(a, *, text=None, vol_token=""):
    """Неясная ссылка уходит на ручную сверку. «Было» и сам текст замечания её не доказывают."""
    if "retrieved_sources" not in a and "sources" not in a:
        return []
    claims = list(dict.fromkeys(_claims(a, text, vol_token)))
    internal = _INTERNAL.search(text if text is not None else "\n".join(str(v) for v, _ in _parts(a) if v))
    if not claims and not internal:
        return []
    excerpts = list(_excerpts(a))
    cache = a.get("table_checks")
    saved = {}
    if isinstance(cache, dict) and cache.get("sources") == _key(excerpts) and not a.get("flags_stale"):
        saved = cache.get("results") or {}
    tables = None
    out = []
    for sentence, token in claims:
        result = saved.get(_key([sentence, token])) if isinstance(saved, dict) else None
        if isinstance(result, list) and all(isinstance(s, str) for s in result):
            out.extend(result)
        else:
            if a.get("flags_stale") or cache:
                out.extend("таблица " + n + " — сверить по актуальной редакции тома"
                           for n in sorted(table_labels(sentence)))
            else:
                if tables is None:
                    tables = list(_candidates(excerpts))
                out.extend(_check(sentence, token, tables))
    if internal and not any(_INTERNAL.search(snippet) for _, _, snippet in excerpts):
        out.append("служебный лист исходных данных")
    return list(dict.fromkeys(out))


def unconfirmed_tables(a, *, text=None):
    """Проверка самих ссылок. Проверка содержания ячейки идёт отдельным предупреждением."""
    return [s for s in table_warnings(a, text=text) if " — сверить" not in s]
