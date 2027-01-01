"""Номер содержательной таблицы берётся из текста, не из порядкового номера блока DOCX."""
from __future__ import annotations

import hashlib
import json
import re
from decimal import Decimal

from .pipeline.volnum import file_volume_token, volume_numbers

_NUM = r"((?:[А-ЯA-Z][ \t]*\.[ \t]*)?\d{1,5}(?:\.\d{1,5})*[А-ЯA-Z]?)(?!\w|\.\d)"
_TABLE = re.compile(r"(?<!\w)табл(?:иц(?:а|ы|е|у|ей|ах|ам|ами)?|\.|(?=\s|№))[^\S\n]*(?:№[^\S\n]*)?" + _NUM, re.I)
_DASH = "–—‑‐‒−-"
_MORE = re.compile(r"[^\S\n]*([,;/и" + _DASH + r"])[^\S\n]*(?:№[^\S\n]*)?" + _NUM, re.I)
_INTERNAL = re.compile(r"\bлист(?:е|а|у|ом)?\s+исходных\s+данных\b", re.I)


def table_labels(text, *, in_location=False):
    out = set()
    for m in _TABLE.finditer(text or ""):
        prev = re.sub(r"\s+", "", m.group(1)).upper()
        out.add(prev)
        plural = re.match(r"таблиц(?:ы|ах|ам|ами)?\b|табл(?!иц)", m.group(), re.I)
        end = m.end()
        while more := _MORE.match(text, end):
            # «Таблица 5.11; п. 5.5, Таблица 5.13» — номер пункта не продолжает перечень.
            if more.group(1) == ";" and re.match(r"п\.\s*\d", more.group(2)):
                break
            nxt = re.sub(r"\s+", "", more.group(2)).upper()
            # В «Где править» перечень бывает и после «Таблица». Это не
            # даёт права считать второе число в подписи ещё одним заголовком.
            if not plural and more.group(1) not in _DASH and not (in_location and "." in prev and "." in nxt):
                break
            if _unit(text[more.end():more.end()+35])[0]:
                break
            if more.group(1) in _DASH:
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
_SENTENCE = re.compile(r"[\n!?]+|;(?![^\S\n]*№?[^\S\n]*\d)|(?<=[а-яё])\.\s+(?=[А-ЯЁ])|"
                       r"\.\s+(?=После получения данных правка вносится в:)")
_BOUNDARY = re.compile(r"(?<=[\d)»\]]\.)\s+(?=[А-ЯЁ])")
_INPUT = re.compile(r"\b(?:по (?:данным|материалам|ведомост\w*)|на основании|согласно|с уч[её]том|"
                    r"в соответствии с|исходные данные для|данные (?:(?:взяты|получены) )?(?:из )?ПОС|"
                    r"(?:из|в) (?:раздел[ае] )?ПОС|для (?:выполнения|расч[её]та|корректировки|уточнения))\b", re.I)
_NOTE = re.compile(r"\([^()]*\)")
_INPUT_NOTE = re.compile(r"\(\s*(?:согласно данным|по данным|принят[оаы]?\b[^()]*?\bпо)\b", re.I)
_PUBLICATION = re.compile(r"(?:[«„\x22](?:методическ\w+\s+)?(?:рекомендаци\w+|методик\w+|пособи\w+)"
                          r"[^»“\x22\n]{1,360}[»“\x22][^()\n]{0,60}|"
                          r"\b(?:ГОСТ(?:\s+Р)?|СП|СНиП|СанПиН)\s+\d[\d.‑–-]{1,40}\s*)"
                          r"\(\s*(?=табл)", re.I)
_STANDARD = re.compile(r"\s+(?:из\s+)?(?:ГОСТ|СП|СНиП|СанПиН)\s+(?:Р\s+)?\d", re.I)
_DETAIL = re.compile(r"\b(?:лист[ае]?\s*№?|п\.|пункт[ае]?)\s*\d+(?:\.\d+)*(?!\w|\.\d)", re.I)
_ABSENT = re.compile(r"\b(?:отсутству\w*|нет\b|исключена|удалена|не\s+(?:приведена|представлена|"
                     r"найдена|существует|включена|предусмотрена|содержится))\b", re.I)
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
    yield a.get("user_answer") or a.get("answer"), "", False
    targets = a.get("target_volumes")
    target = str(targets[0]) if isinstance(targets, list) and len(targets) == 1 else ""
    edits = a.get("volume_edits")
    for k in ("correction", "edit_location", "edit_shall"):
        if (k.startswith("edit_") and not target and isinstance(edits, dict)
                and any(isinstance(v, dict) and v.get(k) == a.get(k) for v in edits.values())):
            # Сводное поле дублирует текст из конкретного тома. Ниже он
            # проверяется с адресом каждого тома, которому принадлежит.
            continue
        yield a.get(k), target if k.startswith("edit_") else "", k == "edit_location"
    if isinstance(edits, dict):
        for token, edit in edits.items():
            if isinstance(edit, dict):
                for k in ("edit_location", "edit_shall"):
                    yield edit.get(k), str(token), k == "edit_location"


def _excerpts(a):
    # Выдержка из другого результата поиска не подтверждает ссылку ИИ.
    # У старых карточек мог быть только один список. Явно пустой выбор
    # в новой карточке не заменяем результатами поиска.
    sources = a.get("sources", a.get("retrieved_sources"))
    for r in sources if isinstance(sources, list) else ():
        if isinstance(r, dict):
            yield (str(r.get("file") or ""), str(r.get("loc") or ""),
                   str(r.get("snippet") or r.get("text") or ""))


def table_caption(line):
    line = line.strip(" \t|*#…")
    head = _CAP.match(line)
    m = _TABLE.match(line, head.end()) if head else None
    if not m or _ABSENT.search(line[m.end():m.end()+112]) or _MORE.match(line, m.end()):
        return ""
    return re.sub(r"\s+", "", m.group(1)).upper()


def _tables(snippet):
    current, rows = "", []
    for line in snippet.splitlines():
        label = table_caption(line)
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
                label = table_caption(title)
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
    # «В томе 1.2 см. табл. 4» не содержит длины в сантиметрах.
    clean = re.sub(r"\b(том\w{0,3}\s*№?\s*\d+(?:\.\d+)*)\s+см\.(?=\s*табл)", r"\1 ", clause, flags=re.I)
    # Разделитель перечня после удалённого номера не становится
    # частью единицы у предыдущего числа («том 8.2, табл. 1 / 2»).
    clean = _TABLE.sub(" | ", clean)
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


def _statements(sentence):
    """Отделяем самостоятельные адреса. У «Таблица 2. Высота 5 м» число остаётся при таблице."""
    parts = _BOUNDARY.split(sentence)
    if len(parts) == 1:
        yield sentence
        return
    current = []
    for part in parts:
        has_table = _TABLE.search(part)
        if (not has_table and _INPUT.search(part) and volume_numbers(part)
                and not any(_measurements(part))):
            # Отдельное предложение о происхождении данных. Оно не
            # задаёт ни номер тома, ни страницу соседней таблицы.
            continue
        if has_table and volume_numbers(part) and any(_TABLE.search(s) and volume_numbers(s) for s in current):
            yield " ".join(current)
            current = []
        current.append(part)
    if current:
        yield " ".join(current)


def _address(clause):
    """Скобки с основанием расчёта не задают адрес таблицы. Сам текст и величины не меняем."""
    def replace(m):
        note = m.group()
        if _TABLE.search(note) or not volume_numbers(note):
            return note
        before = clause[max(0, m.start()-220):m.start()]
        lead = _INPUT.search(before)
        if _INPUT_NOTE.match(note) or (lead and not _TABLE.search(before[lead.end():])):
            return " "
        return note
    address = _NOTE.sub(replace, clause)
    # Уточнение о происхождении числа бывает обособлено одной запятой.
    main, sep, tail = address.rpartition(", принято значение ")
    if sep and _TABLE.search(main) and not _TABLE.search(tail) and volume_numbers(tail) and re.search(r"\bпо\b", tail, re.I):
        return main
    return address


def _details(address, mentions):
    # В конце фразы может стоять пункт нормативного документа. Нельзя
    # переносить его к таблице проекта. Для показа оставляем ближайшие
    # реквизиты адреса, при сомнении всё равно требуется сверка.
    nearby = address[max(0, mentions[0].start()-90):mentions[-1].end()+90]
    details = {}
    for item in _DETAIL.findall(nearby):
        key = re.sub(r"^п\.\s*", "п. ", item.lower())
        details[key] = None
    if details:
        return ", ".join(details)
    return "пункт или лист" if _DETAIL.search(address) else ""


def _check(clause, fallback, in_location, tables):
    labels = sorted(table_labels(clause, in_location=in_location))
    address = _address(clause)
    volumes = volume_numbers(address) or ([fallback] if fallback else [])
    page = _PAGE.search(address)
    values = list(_measurements(clause))
    what = ("таблица " if len(labels) == 1 else "таблицы ") + ", ".join(labels)
    mentions = list(_TABLE.finditer(address))
    details = _details(address, mentions)
    if _PUBLICATION.search(clause) or any(_STANDARD.match(address, m.end()) for m in mentions):
        # Подпись с тем же номером в редактируемом томе не заменяет
        # сверку с процитированным изданием.
        yield what + " — сверить по указанному изданию, включая редакцию и примечания"
        return
    if address != clause and (not volumes or values):
        detail = "том таблицы отдельно от ссылки на исходные данные"
        if values:
            detail = "исходные данные отдельно от адреса таблицы: " + ", ".join(v[2] for v in values)
        yield what + " — сверить " + detail
        if not volumes:
            return
    if len(set(_PAGE.findall(address))) > 1:
        yield what + " — сверить привязку к страницам " + ", ".join(dict.fromkeys(_PAGE.findall(address)))
        return
    if len(volumes) > 1 and len(mentions) > 1 and volume_numbers(address[mentions[0].end():mentions[-1].start()]):
        yield what + " — сверить распределение по томам " + ", ".join(volumes)
        return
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
            elif details:
                # У подписи есть страница PDF. Номер листа в штампе и
                # принадлежность пункту из неё не следуют.
                yield name.split(", стр.")[0] + " — сверить по оригиналу " + details
            # Разные применения одного и того же числа нельзя доказывать
            # совпадением одной строки. Сложные перечисления сверяет эксперт.
            if address != clause:
                continue
            if values and (len(labels) > 1 or len(volumes) > 1 or len(values) > 1):
                yield name + " — сверить распределение значений по строкам и столбцам"
            elif values:
                val, family, raw = values[0]
                if not any(_cell_match(rows, clause, val, family) for rows in matches):
                    yield name + " — сверить по ячейке " + raw


def _key(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False).encode("utf-8")).hexdigest()


def _claims(a, text, vol_token):
    parts = [(text, vol_token, False)] if text is not None else _parts(a)
    for part, token, location in parts:
        if part and _TABLE.search(str(part)):
            previous = ""
            for sentence in _SENTENCE.split(str(part)):
                if _TABLE.search(sentence):
                    if (re.match(r"^\s*см\.?\s+табл", sentence, re.I) and not _TABLE.search(previous)) or (
                        re.fullmatch(r"\s*(?:в\s+)?том(?:е|а)?\s*№?\s*\d+(?:\.\d+)*\s*", previous, re.I)
                        and not volume_numbers(sentence)
                    ):
                        sentence = previous + " " + sentence
                    for clause in _statements(sentence.strip()):
                        if _TABLE.search(clause):
                            yield clause, "" if volume_numbers(_address(clause)) else token, location
                previous = sentence


def _claim_key(sentence, token, location):
    # Прежний результат мог учитывать чужую страницу или пропускать часть
    # перечня. До повторной сверки по сетке он не подтверждает адрес.
    return _key(["address-v2", sentence, token, location])


def refresh_table_checks(a, corpus):
    """Запоминаем результат сверки с сеткой из индекса без копирования страниц в answers.json."""
    cache = {}
    if (corpus.get("grid_tables") or corpus.get("pages")) and ("sources" in a or "retrieved_sources" in a):
        claims = set(_claims(a, None, ""))
        if claims:
            excerpts = list(_excerpts(a))
            tables = list(_candidates(excerpts, corpus))
            cache = {"sources": _key(excerpts), "results": {
                _claim_key(*claim): list(_check(*claim, tables))
                for claim in sorted(claims)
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
    internal = _INTERNAL.search(text if text is not None else "\n".join(str(v) for v, _, _ in _parts(a) if v))
    if not claims and not internal:
        return []
    excerpts = list(_excerpts(a))
    cache = a.get("table_checks")
    saved = {}
    if isinstance(cache, dict) and cache.get("sources") == _key(excerpts) and not a.get("flags_stale"):
        saved = cache.get("results") or {}
    tables = None
    out = []
    for sentence, token, location in claims:
        result = saved.get(_claim_key(sentence, token, location)) if isinstance(saved, dict) else None
        if isinstance(result, list) and all(isinstance(s, str) for s in result):
            out.extend(result)
        else:
            if a.get("flags_stale") or cache:
                out.extend("таблица " + n + " — сверить по актуальной редакции тома"
                           for n in sorted(table_labels(sentence, in_location=location)))
            else:
                if tables is None:
                    tables = list(_candidates(excerpts))
                out.extend(_check(sentence, token, location, tables))
    if internal and not any(_INTERNAL.search(snippet) for _, _, snippet in excerpts):
        out.append("служебный лист исходных данных")
    return list(dict.fromkeys(out))


def local_table_reference(text):
    """Местная подпись не доказывает номер листа или пункта из текста правки."""
    return not _DETAIL.search(text)


def format_missing(issues):
    """Объединяем только одинаковые адреса для чтения. Автоправка проверяет каждый отдельно."""
    groups = {}
    for item in issues:
        match = re.fullmatch(r"таблица (\S+) \(том ([\d.]+)\)(, стр\. \d+)?", item)
        if match:
            label, volume, page = match.groups()
            groups.setdefault((volume, page or ""), []).append(label)
        else:
            groups.setdefault((item, ""), [])
    # Ссылка на тот же номер без страницы уточняется рядом со ссылкой
    # со страницей. Оставляем все разные страницы из текста ответа.
    paged = {(v, label) for (v, page), labels in groups.items() if page for label in labels}
    entries = []
    for (volume, page), labels in groups.items():
        if labels and not page:
            labels = [n for n in labels if (volume, n) not in paged]
            if not labels:
                continue
        if page:
            page = page.replace(", стр.", ", в тексте указана стр.")
        if len(labels) > 1:
            entries.append(f"том {volume}{page} — таблицы " + ", ".join(labels))
        elif labels:
            entries.append(f"таблица {labels[0]} (том {volume}){page}")
        else:
            entries.append(volume)
    return "; ".join(entries)


def unconfirmed_tables(a, *, text=None):
    """Проверка самих ссылок. Проверка содержания ячейки идёт отдельным предупреждением."""
    return [s for s in table_warnings(a, text=text) if " — сверить" not in s]
