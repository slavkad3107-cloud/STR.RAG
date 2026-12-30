"""Различаем старую привязку «Было», совпадение текста и выбор места правки."""
from __future__ import annotations

import re
import unicodedata

from ..quote_values import difference, _parts

_PAGE = re.compile(r"(?:стр(?:аница)?\.?|с\.|page|p\.)\s*([1-9]\d{0,6})", re.I)
_JOIN = re.compile(r"(?<=[а-яё])[-\u00ad]\s+(?=[а-яё])", re.I)


def _fold(text):
    # Дефис в коде, знак минуса и разделитель числа сохраняем.
    return " ".join(_JOIN.sub("", unicodedata.normalize("NFC", text)).split())


def _page(src):
    match = _PAGE.fullmatch(str(src.get("loc") or "").strip())
    return int(match[1]) if match else None


def _numbers(text):
    bounds = list(_parts(text, positions=True))
    result, last = [], 0
    for start, stop in bounds:
        if start < last:
            return "", []
        result.extend((text[last:start], "\x00"))
        last = stop
    return "".join(result) + text[last:], bounds


def discrepancy(quote, fragment, *, alternatives=False):
    """Только явный конфликт. Короткая или обрезанная выдержка ничего не доказывает."""
    from ..pipeline.volumes import _was_break, _exact_was
    if not quote or not fragment or "\x00" in quote or "\x00" in fragment:
        return ""
    if len(quote) > 40000 or (not alternatives and len(fragment) > 80000):
        return ""
    q, text = _fold(quote), fragment if alternatives else _fold(fragment)
    if len(q) < 12 or not any(c.isdigit() for c in q) or (not alternatives and _exact_was(q, text)):
        return ""
    pattern, nums = _numbers(q)
    if not nums or sum(c.isalpha() for c in pattern) < 6:
        return ""
    line, actual = _numbers(text)
    # Регистр обычных слов несущественен. Единицы МВт и мВт различны.
    hit = re.compile(re.escape(pattern), re.I)
    cursor = ix = 0
    for m in hit.finditer(line):
        pos = m.start()
        if not alternatives and hit.search(line, pos+1):
            return ""
        ix += line.count("\x00", cursor, pos)
        cursor = pos
        start = actual[ix][0] - nums[0][0]
        end = actual[ix+len(nums)-1][1] + len(q) - nums[-1][1]
        if _was_break(text, start) or _was_break(text, end):
            continue
        if msg := difference(q, text[start:end]):
            return msg
    return ""


def _address(a):
    """Один явно заданный адрес. Не сравниваем номер в штампе с физической страницей."""
    location = str(a.get("edit_location") or "")
    if not location or not a.get("edit_was"):
        return None
    # Программа дописывает ссылку на цитату после введённого адреса.
    # Её совпадение со ссылкой источника не устраняет противоречие в адресе.
    main = re.sub(r"\(\s*«?было»?\s*:[^()]*\)", "", location, flags=re.I).strip()
    if re.search(r"\b(?:лист\w*|л\.|штамп\w*|печатн\w*|по\s+нумерации)\s*", main, re.I):
        return None
    from ..pipeline.volnum import volume_numbers
    if len(set(volume_numbers(main))) > 1:
        return None
    refs = list(re.finditer(r"\bстр(?:аница)?\.?\s*([1-9]\d{0,6})\b", main, re.I))
    if len(refs) != 1:
        return None
    tail = main[refs[0].end():]
    if re.match(r"\s*(?:[-‐−–—…/,;.]|по\b|и\b)\s*\d", tail, re.I):
        return None
    return int(refs[0][1])


def _address_problem(a, page):
    given = _address(a) if page else None
    if not given or given == page:
        return ""
    return (f"сверить номера страниц. В поле «Где править» указана стр. {given}, "
            f"а в ссылке для «Было» — стр. {page}. Проверьте раздел, таблицу и нумерацию листов.")


def conflict(a):
    """Проверяется пара «Было» и его сохранённая выдержка, а не случайная ссылка."""
    src = a.get("edit_was_src")
    if not isinstance(src, dict) or a.get("no_change"):
        return ""
    msg = discrepancy(str(a.get("edit_was") or ""), str(src.get("snippet") or ""))
    page = _page(src)
    if not msg:
        return _address_problem(a, page)
    where = f" (стр. {page})" if page else ""
    return f"сверить «Было» с сохранённой выдержкой{where}. {msg}"


def in_volume(a, token):
    """Та же пара текста и адреса, что у правки в docx_writer._volume_answers."""
    from .docx_writer import uses_common_text
    own = (a.get("volume_edits") or {}).get(token)
    if not isinstance(own, dict) or not (own.get("edit_shall") or "").strip():
        return a
    chosen = dict(a, edit_location=own.get("edit_location") or a.get("edit_location"))
    manual = f"volume_edits.{token}.edit_was" in (a.get("expert_fields") or ())
    if own.get("edit_was") or manual or not uses_common_text(a, token):
        chosen.update(edit_was=own.get("edit_was"), edit_was_src=own.get("edit_was_src"))
    return chosen


def reason(a, *, review=None):
    """Для согласования учитываем отдельные правки по активным томам."""
    from ..pipeline.volumes import cleared_shall, shall_parts
    if a.get("no_change"):
        return ""
    edits = a.get("volume_edits") or {}
    if not edits:
        direct = conflict(a)
        if direct or review is None:
            return direct
    tokens = a.get("target_volumes") or [t for t, _, _ in shall_parts(a)] or [""]
    for token in tokens:
        if token and cleared_shall(a, token):
            continue
        edit = in_volume(a, token) if token else a
        if issue := conflict(edit) or (review and token and review(edit, token)):
            return issue + (f" Том {token}." if token else "")
    return ""


def reviewer(project, texts=None):
    """Читаем DOCX лишь при необходимости, не более одного раза на пакет решений."""
    from ..pipeline.volumes import volume_texts
    joined = {}

    def paragraphs(token):
        nonlocal texts
        if texts is None:
            texts = volume_texts(project)
        if token not in joined:
            joined[token] = _fold(texts.get(token, ""))
        return joined[token]

    def review(edit, token):
        return ambiguous(edit, lambda: paragraphs(token), project)
    return review


def joined_text(index):
    # PDF, преобразованный в Word, часто даёт по абзацу на каждую строку.
    if not hasattr(index, "_quote_text"):
        index._quote_text = _fold(" ".join(index.text))
    return index._quote_text


def _contexts(text, word, size):
    """Объединяем соседние окна вокруг опорного слова, не режем саму цитату."""
    lo = hi = 0
    for hit in re.finditer(re.escape(word), text, re.I):
        start = max(hit.start()-size, 0)
        if hi and (start > hi or hi-lo > 80000):
            yield text[lo:hi]
            hi = 0
        if not hi:
            lo = start
        hi = min(hit.end()+size, len(text))
    if hi:
        yield text[lo:hi]


def ambiguous(a, paragraphs, project=""):
    """Номер в адресе и два варианта абзаца. Разрывы DOCX не задают страницы PDF."""
    from ..pipeline.volumes import _exact_was
    if a.get("_place_accepted") or a.get("no_change") or not (given := _address(a)):
        return ""
    was = str(a.get("edit_was") or "")
    if not 12 <= len(was) <= 40000 or not re.search(r"\d", was):
        return ""
    src = a.get("edit_was_src")
    key = _fold(was)
    if isinstance(src, dict) and given == _page(src) and _exact_was(key, _fold(str(src.get("snippet") or ""))):
        return ""
    # Предварительный отбор без разбора всех чисел в большом томе.
    word = max(re.findall(r"[а-яёa-z]{4,}", key.lower()), key=len, default="")
    if not word:
        return ""
    text = paragraphs() if callable(paragraphs) else _fold(" ".join(paragraphs))
    if not any(discrepancy(was, p, alternatives=True) for p in _contexts(text, word, len(key)*2+80)):
        return ""
    if project and isinstance(src, dict) and src.get("file"):
        try:
            result = inspect(dict(project=project, number=a.get("number"), revision="",
                                  action="quote_location"), a)
        except (OSError, ValueError):
            pass
        else:
            if result["pages"] == [given] and result["count"] == 1 and result["target"]:
                return ""
    return (f"сверить «Было» на стр. {given}. В томе есть похожий фрагмент с другим числом, "
            "знаком или единицей. Полная цитата по этому адресу не подтверждена. "
            "Уточните раздел, таблицу и выберите точный фрагмент в оригинале.")


def _overlap(left, right):
    # У соседних фрагментов одной страницы бывает длинное перекрытие.
    # Склеивать по общему слову, заголовку или короткому числу нельзя.
    limit = min(len(left), len(right), 500)
    if limit < 60:
        return 0
    at = left.find(right[:60], len(left) - limit)
    if at < 0 or left.find(right[:60], at + 1) >= 0 or not right.startswith(left[at:]):
        return 0
    return len(left) - at


def _windows(rows):
    prev, prior = "", None
    for _, text, part in sorted(rows, key=lambda row: row[2]["chunk_index"]):
        current = _fold(text)
        i = part["chunk_index"]
        yield current
        if prev and not part.get("is_table") and prior == i-1:
            same = _overlap(prev, current)
            if same:
                yield prev + current[same:]
            elif len(prev) > 1 and prev[-1] == "-" and prev[-2].isalpha():
                # Последний знак первого окна — перенос внутри слова.
                same = _overlap(prev[:-1], current)
                if same and current[same:same+1].isalpha():
                    yield prev[:-1] + current[same:]
        prev, prior = ("" if part.get("is_table") else current), i


def matches(quote, locations):
    """Страницы с непрерывным текстом в пределах одного листа. Для просмотра, без записи."""
    from ..pipeline.volumes import _exact_was
    key = _fold(quote)
    if len(key) < 12 or len(key) > 40000 or not any(c.isalnum() for c in key):
        raise ValueError("Для сверки выберите в томе полную строку от 12 до 40 000 знаков.")
    pages = set()
    for loc, rows in locations.items():
        page = _page({"loc": loc})
        if not page or any(row[2].get("page_number") != page for row in rows):
            continue
        if any(_exact_was(key, text) for text in _windows(rows)):
            pages.add(page)
    return sorted(pages)


def inspect(body, answer):
    """Путь и цитату берём только из проверенной карточки. Обращаемся к одной редакции."""
    from . import source_books as books, issue_sources as corpus
    if set(body) - {"volume"} != {"project", "number", "revision", "action"}:
        raise ValueError("Откройте «Было» из текущей карточки.")
    if "volume" in body:
        token = body["volume"]
        if not isinstance(token, str) or not token or token not in (answer.get("volume_edits") or {}):
            raise ValueError("Выберите том текущей карточки.")
        answer = in_volume(answer, token)
    src, quote = answer.get("edit_was_src"), answer.get("edit_was")
    if not isinstance(src, dict) or not isinstance(quote, str) or not quote.strip():
        raise ValueError("В карточке нет текста «Было» с привязкой к источнику.")
    name = str(src.get("file") or "").replace("\\", "/")
    catalog, root, index, state = books._snapshot(body, answer)
    candidates = [b for b in catalog if b["file"] == name]
    if not name or len(candidates) != 1:
        raise ValueError("В списке нет этого PDF. Проверьте имя и действующую редакцию тома.")
    book, = candidates
    project = body["project"]
    context = corpus._index(project, index, set())
    rows, _, fingerprint, present = corpus._document(project, name, context)
    info = next(v for k, v in index["files"].items() if k.replace("\\", "/") == name)
    signatures = dict(raw_sha=book["sha256"], sha256=book["sha256"], doc_sha=fingerprint)
    if (any(src.get(k) and corpus._sha(src[k]) != expected for k, expected in signatures.items())
            or src.get("version") and src["version"] != info.get("version")
            or src.get("source_conflict") or src.get("error")):
        raise ValueError("Редакция документа изменилась. Сверьте цитату и источник заново.")
    found = matches(quote, rows)
    again, _, _, current = books._snapshot(body, answer)
    if current != state or book not in again:
        raise ValueError(books._CHANGED)
    return dict(file=name, sha256=book["sha256"], saved=_page(src), pages=found[:50],
                count=len(found), local=present, target=book["target"], problem=conflict(answer))
