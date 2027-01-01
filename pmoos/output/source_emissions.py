"""Строки УПРЗА с отдельной графой учёта. Общие границы чисел не меняем."""
from __future__ import annotations

import re
from collections import defaultdict

from .issue_sources import _plain

_TITLE = "параметры источников выбросов"
_COLUMNS = re.compile(
    r"уч[её]т при расч\. № ист\. наименование источника вар\. тип высота ист\. \(м\)"
    r" диаметр устья \(м\) объ[её]м гвс \(куб\.м/с\) скорость гвс \(м/с\)"
    r" плот(?:- )?ность гвс, \(кг/куб\.м\) темп\. гвс \(°с\) ширина источ\. \(м\)"
    r" отклонение выброса, град коэф ?\. рел\. координаты x1 \(м\) y1 \(м\) x2 \(м\) y2 \(м\)"
    r" угол направл\. № пл\.: \d+, № цеха: \d+(?= |$)")
_LEGEND = ('"%" - источник учитывается с исключением из фона; '
           '"+" - источник учитывается без исключения из фона; '
           '"-" - источник не учитывается и его вклад исключается из фона.')
# В текстовом слое каждая графа отдельной строкой. Пустые графы скорости
# и объёма ГВС не выбрасываем. Четыре координаты завершают запись.
_NL = r"[ \t]*\r?\n[ \t]*"
_VAL = r"\d{1,8}(?:[.,]\d{1,6})?"
_COORD = rf"[-−]?{_VAL}"
_ROW = re.compile(
    r"^[ \t]*(?P<row>" + _NL.join([
        r"[+%\-]", r"(?P<number>[0-9]{4})", r"(?P<name>[А-Яа-яЁёA-Za-z][^\r\n|]{0,88}?)",
        r"\d{1,2}", r"(?:[1-9]|1[0-2])", _VAL, _VAL, rf"(?:{_VAL})?", rf"(?:{_VAL})?",
        _VAL, _COORD, _VAL, "-", "-", _VAL, _COORD, _COORD, _COORD, _COORD,
    ]) + r")(?=[ \t]*(?:\r?\n[ \t]*Код в-ва[ \t]*(?:\r?\n|$)|\Z))", re.M | re.I)
_IDENT = re.compile(r"(?:№\s*)?[0-9]{4}(?!\w)")
_KIND = re.compile(r"\bВИД:\s*\d{1,3},\s*(?:эксплуатация\s+(?:19|20)\d{2}|строительство)(?=\s+ВР:)", re.I)
_ID_NAME = re.compile(r"[0-9]{4} [а-яёa-z][а-яёa-z -]*|[а-яёa-z][а-яёa-z -]* [0-9]{4}")
_NEXT_SOURCE = re.compile(r"(?m)^[ \t]*[+%\-][ \t]*\r?\n[ \t]*\d{4}[ \t]*\r?\n[ \t]*[а-яёa-z]", re.I)


def _page(pl):
    page = pl.get("page_number")
    if type(page) is int and page > 0 and pl.get("loc") == f"стр. {page}":
        return page
    return None


_BREAK = re.compile(r"(?im)^[ \t]*(?:таблица|приложение|параметры|"
                    r"уч[её]т|наименование источника|сведения|итоги|смета|допуск|длина|"
                    r"результаты расч[её]т[ао]в?)\b")
_PREVIOUS = re.compile(r"(?:№ пл\.: \d+, № цеха: \d+|(?:\d+,\d+ ){5}\d+,\d+)$")


def _header(text, *, complete=False):
    folded = _plain(text).lower()
    if not re.match(r"(?:\d+ )?" + _TITLE + r" уч[её]т: ", folded):
        return False
    columns = _COLUMNS.search(folded)
    return bool(columns and _LEGEND in folded[:columns.start()] and
                (not complete or columns.end() == len(folded)))


def _requested(query, match):
    number = match["number"]
    name = _plain(match["name"]).lower()
    label = number + " " + name
    signed = match["row"][0] + " " + label
    # В кавычках перестановка и добавление знака номера запрещены.
    if query[:1] + query[-1:] in ('""', '«»', '“”'):
        return query[1:-1].strip() in (label, number, name, signed)
    if query in (name, signed):
        return True
    return any(query in (token, token + " " + name, name + " " + token)
               for token in (number, "№" + number, "№ " + number))


def find(rows, query):
    """Только строки из одного фрагмента, без восстановления по соседним ячейкам."""
    key = _plain(query).lower()
    ident = _IDENT.search(key)
    if not (ident or re.fullmatch(r"[а-яёa-z][а-яёa-z -]{1,86}", key)):
        return
    needle = ident[0][-4:] if ident else key.split()[0]
    if not any(_TITLE in t.lower() for _, t, _ in rows if isinstance(t, str)):
        return
    if not any(needle in t.lower() for _, t, _ in rows if isinstance(t, str)):
        return
    pages = defaultdict(list)
    for cid, text, pl in rows:
        if (isinstance(text, str) and isinstance(cid, str) and type(pl.get("chunk_index")) is int
                and (page := _page(pl))):
            pages[page].append((cid, text, pl))
    last = None
    for page in sorted(pages):
        chunks = sorted(pages[page], key=lambda part: part[2]["chunk_index"])
        heads = [(cid, text, pl) for cid, text, pl in chunks if _TITLE in text.lower()]
        if heads:
            last = None
            if len(heads) != 1:
                continue
            first = _ROW.search(heads[0][1])
            if not first or not _header(heads[0][1][:first.start()], complete=True):
                continue
        elif last != page - 1 or not re.match(r"\s*(?:№ пл\.:|Код в-ва\b|\d)", chunks[0][1]):
            continue
        for cid, text, pl in chunks:
            if heads and pl["chunk_index"] < heads[0][2]["chunk_index"]:
                continue
            # Строка нового раздела не продолжает таблицу со старой шапкой.
            after = first.start() if heads and cid == heads[0][0] else 0
            stop = _BREAK.search(text, after)
            for match in _ROW.finditer(text, after):
                if stop and match.start() >= stop.start():
                    break
                if not _PREVIOUS.search(_plain(text[max(0, match.start()-160):match.start()])):
                    continue
                last = page
                if _requested(key, match) and _plain(text).count(_plain(match["row"])) == 1:
                    yield (-1, False, 0, 0, page), cid, match["row"], pl
            if stop:
                last = None
                break


def overlaps(text, quote, row):
    """Два окна одной записи. На одном листе бывают несколько источников с общим именем."""
    # Дублирующий фрагмент может закончиться до последней координаты.
    # Сравниваем и обрыв, но только когда он дословно повторяет первую
    # часть ряда и в нём сохранились все поля до координат.
    prefix = "".join(row.splitlines(keepends=True)[:-4])
    at = text.find(prefix)
    start = text.find(quote)
    if at < 0 or start < 0 or text.count(prefix) != 1 or text.count(quote) != 1:
        return False
    if not text.startswith(row, at) and not row.startswith(text[at:]):
        return False
    label = row.splitlines(keepends=True)[:3]
    return start <= at and start + len(quote) >= at + len("".join(label).rstrip())


def crosses_rows(phrase, part, start, end):
    """Между номером и названием оказался знак учёта и другой номер."""
    return bool(_ID_NAME.fullmatch(phrase) and _NEXT_SOURCE.search(part, start, end))


def note(rows, source, answer, query):
    """Соседняя страница — отдельная подсказка для просмотра, вне цитаты и карточки."""
    phrase = source["snippet"]
    row = _ROW.fullmatch(phrase)
    if not row and _TITLE not in phrase.lower():
        # Поиск слов допускает раздельные вхождения. Например, номер мог
        # относиться к предыдущим работам в перечислении.
        folded = _plain(query).lower()
        if _ID_NAME.fullmatch(folded) and folded not in _plain(phrase).lower():
            # Четыре цифры и единица длины тоже похожи на номер и название.
            from .source_lengths import parse
            measure = parse(folded)
            if measure and measure.explicit and any(measure.spans(phrase)):
                return ""
            return "Слова и номер найдены раздельно. Проверьте, относятся ли они к одной записи."
        return ""
    page = _page(source)
    if not page:
        return ""
    from ..pipeline.source_scope import file_volume_token, volumes
    hints = []
    token = file_volume_token(source["file"])
    targets = volumes(answer)
    if token and token not in targets and any(
            "." in v and v.split(".")[0] == token.split(".")[0] for v in targets):
        hints.append(f"Другой том {token}. Место правки — {', '.join(sorted(targets))}.")
    if row:
        hints.append(f"Графа учёта «{phrase[0]}». Источник №{row['number']} — {_plain(row['name'])}.")
    current = [t for _, t, pl in rows if _page(pl) == page and _TITLE in t.lower() and phrase in t]
    if len(current) == 1 and _header(current[0]):
        before = [_plain(t) for _, t, pl in rows if _page(pl) == page - 1]
        if len(before) == 1 and "УПРЗА" in before[0] and before[0].upper().count("ВИД:") == 1:
            kind = _KIND.search(before[0])
            if kind:
                hints.append(f"На предыдущей странице PDF {page-1} — «{kind[0]}».")
    if hints:
        hints.append("Сверьте том и период расчёта.")
    return " ".join(hints)
