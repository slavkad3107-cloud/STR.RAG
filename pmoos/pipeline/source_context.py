"""Связь между показанным фрагментом, дословной цитатой и одной записью индекса."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..output.issue_sources import _numeric_break, _plain


def source_number(value):
    """JSON true, дробь, диапазон и текст с точкой не являются номером источника."""
    if type(value) is int:
        return value if 0 < value <= 999999 else None
    if isinstance(value, str) and re.fullmatch(r"(?:[1-9]\d{0,5}|\[[1-9]\d{0,5}\])", value.strip(), re.ASCII):
        return int(value.strip().strip("[]"))
    return None


def normalize_numbers(values):
    if not isinstance(values, list):
        return [], values is not None
    valid = dict.fromkeys(source_number(v) for v in values)
    return [n for n in valid if n is not None], None in valid


def bounds(text, width, anchor="", pos=None, own=None):
    """Повтор того же слова в предыдущей части не должен сдвигать окно."""
    width = max(1, width)
    if len(text) <= width:
        return 0, len(text)
    left, right = own or (0, len(text))
    at = text.find(anchor, left, right) if anchor else -1
    if at == -1:
        at = pos if type(pos) is int and left <= pos < right else left
    start = max(0, min(at - width // 3, len(text) - width))
    if anchor and text.startswith(anchor, at) and len(anchor) <= width:
        start = max(start, at + len(anchor) - width)
    return start, start + width


def clip(text, start, end):
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def _cut(text, pos):
    return (0 < pos < len(text) and
            (_numeric_break(text, pos) or (text[pos - 1].isalnum() and text[pos].isalnum())))


def complete_match(text, start, end):
    """Границы служебной подсказки могут пройти через знак, дробь или единицу измерения."""
    while start and _cut(text, start):
        start -= 1
    while end < len(text) and _cut(text, end):
        end += 1
    return text[start:end].strip()


def _complete_tokens(text, start, end):
    # Нормализация совместима с повторной проверкой карточки по индексу.
    # Проверяем именно границы видимого вхождения, даже если ниже есть целое число.
    left, shown, right = text[:start], text[start:end], text[end:]
    if not shown.strip():
        return ""
    full = _plain(text)
    a = len(_plain(left)) + int(bool(left.strip()) and (left[-1].isspace() or shown[0].isspace()))
    b = a + len(_plain(shown))
    while a < b and _cut(full, a):
        a += 1
    while b > a and _cut(full, b):
        b -= 1
    return full[a:b].strip()


@dataclass
class Piece:
    address: dict
    text: str
    own: bool
    original: str = ""

    def contains(self, quote):
        if self.original:
            # В сетке заголовок и следующая строка могли стать соседними
            # после удаления повторной шапки. Проверяем границы по оригиналу.
            return quote in self.text and _verbatim(self.original, quote)
        return _verbatim(self.text, quote)


@dataclass
class Window:
    prompt: str
    parts: list[Piece]
    central: dict
    ambiguous: bool = False


def _address(hit, part, own):
    pl = hit.get("payload") or {}
    fields = ("file", "loc", "section", "chunk_index", "page_number", "doc_sha", "raw_sha", "version")
    addr = {k: pl[k] for k in fields if pl.get(k) is not None and
            (own or k in ("file", "doc_sha", "raw_sha", "version"))}
    for key in fields:
        if part.get(key) not in (None, ""):
            addr[key] = part[key]
    cid = part.get("id") or hit.get("id") or pl.get("chunk_id")
    if cid:
        addr["chunk_id"] = cid
    if not addr.get("loc") and type(part.get("page")) is int:
        addr["loc"] = f'стр. {part["page"]}'
    return addr


def _segments(hit, text):
    if hit.get("source_conflict"):
        return []
    parts = hit.get("parts")
    if not parts:
        if len(hit.get("expanded_from") or []) > 1:
            return []
        return [(0, len(text), {}, True)]
    if not isinstance(parts, list):
        return []
    pl = hit.get("payload") or {}
    seen, segments = set(), []
    for part in parts:
        if not isinstance(part, dict):
            return []
        a, b, cid = part.get("start"), part.get("end"), str(part.get("id") or "")
        if not (type(a) is int and type(b) is int and 0 <= a < b <= len(text)
                and cid and cid not in seen and (not segments or a >= segments[-1][1])):
            return []
        seen.add(cid)
        own = cid == str(hit.get("id") or "")
        for key in ("file", "doc_sha", "raw_sha", "version") + (("chunk_index", "page_number", "loc") if own else ()):
            if (part.get(key) not in (None, "") and pl.get(key) not in (None, "")
                    and str(part[key]) != str(pl[key])):
                return []
        segments.append((a, b, part, own))
    return segments if str(hit.get("id") or "") in seen else []


def window(hit, width):
    text = hit.get("text") or ""
    anchor = (hit.get("payload") or {}).get("match") or ""
    parts = _segments(hit, text)
    own = next(((a, b) for a, b, _, center in parts if center), None)
    a, b = bounds(text, width, anchor, hit.get("hit_offset"), own)
    result = Window(clip(text, a, b), [], _address(hit, {}, True), not parts)
    for start, end, part, central in parts:
        if start >= b or end <= a:
            continue
        address = _address(hit, part, central)
        if central:
            result.central = address
        visible = _complete_tokens(text[start:end], max(0, a-start), min(b, end)-start)
        if visible:
            result.parts.append(Piece(address, visible, central, _plain(part.get("original_text"))))
    return result


def _verbatim(text, quote):
    i = text.find(quote)
    while i != -1:
        if not _cut(text, i) and not _cut(text, i + len(quote)):
            return True
        i = text.find(quote, i + 1)
    return False


def resolve_sources(data, cards, windows):
    """Только подтверждённые в показанном окне выдержки. Не записываем ответ модели как источник."""
    used = data.get("used_sources") or []
    errors = []
    if data.get("_bad_sources"):
        errors.append("Некорректный номер источника в ответе ИИ.")
    quotes = {}
    if "source_quotes" in data:
        raw = data["source_quotes"]
        if not isinstance(raw, list):
            return [], ["ИИ не передал список цитат в ожидаемом формате."]
        for row in raw:
            n = source_number(row.get("n")) if isinstance(row, dict) else None
            if n not in used:
                errors.append("Цитата без соответствующего номера в списке источников.")
                continue
            quotes.setdefault(n, []).append(_plain(row.get("quote")))
    sources = []
    for n in used:
        if not 1 <= n <= len(windows):
            errors.append(f"[{n}] Этого фрагмента не было в запросе.")
            continue
        card, win = cards[n-1], windows[n-1]
        if win.ambiguous or not win.parts:
            errors.append(f"[{n}] Не удалось установить границы исходного текста.")
            continue
        if "source_quotes" not in data:
            # Ответ старого формата. Один короткий фрагмент целиком виден в карточке.
            if (len(win.parts) == 1 and win.parts[0].own and card["snippet"] and card["file"] and card["loc"]
                    and win.parts[0].text == card["snippet"] and win.parts[0].contains(card["snippet"])):
                sources.append(dict(card, attribution="fragment"))
            else:
                errors.append(f"[{n}] ИИ указал номер без точной цитаты. Нужно уточнить место.")
            continue
        for quote in dict.fromkeys(quotes.get(n) or [""]):
            if not (8 <= len(quote) <= 300 and (any(c.isalpha() for c in quote)
                                               or re.search(r"\d\s*\|\s*[-+−]?\d", quote))):
                errors.append(f"[{n}] Нужна дословная цитата от 8 до 300 знаков с пояснением величины.")
                continue
            found = [part for part in win.parts if part.contains(quote)]
            if len(found) != 1:
                reason = "Цитата встречается в разных местах." if found else "Цитаты нет целиком в показанном фрагменте."
                errors.append(f"[{n}] {reason}")
                continue
            item = {key: card[key] for key in ("n", "tag", "score")}
            item.update(found[0].address, snippet=quote, attribution="quote")
            if not item.get("file") or not item.get("loc"):
                errors.append(f"[{n}] Не установлен адрес цитаты.")
                continue
            sources.append(item)
    return sources, list(dict.fromkeys(errors))


_NUMBER = re.compile(r"(?<![\d.,])(?:[+−-]\s*)?(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)"
                     r"(?:[.,]\d+)?(?:[ЕеEe][+−-]?\d+)?(?!\d|[.,]\d)")


_TABLE_ID = r"\d+(?:\.\d+)*(?:[а-яё](?!\w))?"
_TABLE = re.compile(r"\bтабл(?:иц(?:[аеуы]|ах|ам|ами|ей)?)?\.?\s*№?\s*(" + _TABLE_ID + r")", re.I)
_NEXT_ID = re.compile(r"\s*([,;–—-]|и\b|по\b)\s*№?\s*(" + _TABLE_ID + r")", re.I)


def _tables(text):
    for m in _TABLE.finditer(text.casefold()):
        previous, end = m[1], m.end()
        yield previous
        while more := _NEXT_ID.match(m.string, end):
            number, end = more[2], more.end()
            if more[1] in ("-", "–", "—", "по"):
                left, sep, a = previous.rpartition(".")
                right, _, b = number.rpartition(".")
                if left == right and a.isdigit() and b.isdigit() and max(len(a), len(b)) < 6:
                    if 1 < int(b) - int(a) <= 100:
                        for k in range(int(a)+1, int(b)):
                            yield f"{left}{sep}{k}"
                    elif int(b) <= int(a) or int(b)-int(a) > 100:
                        yield previous + "–" + number
            yield number
            previous = number


_ROLE = re.compile(r"\b(ноч(?:ью|н\w*)|дн(?:[её]м|евн\w*)|высот\w*|длин\w*|ширин\w*|"
                   r"площад\w*|глубин\w*|количеств\w*)\b", re.I)


def _roles(text):
    """Сравниваем явно подписанные величины, если подпись стоит перед числом."""
    for clause in re.split(r"(?<!\d)[.;\n|]|[.;,](?!\d)", text):
        begin = 0
        for match in _NUMBER.finditer(clause):
            names = list(_ROLE.finditer(clause, begin, match.start()))
            begin = match.end()
            if not names:
                continue
            measure = next(_measures(clause[match.start():]), None)
            if measure:
                name = names[-1].group().lower()
                yield name[:3] if not name.startswith("дн") else "дн", name, measure
_UNIT = r"(?:м[³3]/(?:с|ч|сут|год)|м[³3²2]|г/с|т/год|дба?|км|мм|м|га|кг|шт\.?|чел\.?|%)"
_VALUE = r"([+−-]?\s*\d+(?:[,.]\d+)?(?:[ЕеEe][+−-]?\d+)?)"
_BRACKETED = re.compile(_VALUE + r"\s*\[(" + _UNIT + r")\]", re.I)
_COLUMN = re.compile(r"(?:[,|\[]\s*)(" + _UNIT + r")\]?\s*\|\s*" + _VALUE + r"(?=\s*(?:\||$))", re.I)


_SCI = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)[eEеЕ]([+−-]?\d{1,2})(?!\d)")


def _decimal(m):
    from decimal import Decimal
    value = Decimal(m[1].replace(",", ".") + "e" + m[2].replace("−", "-"))
    return format(value, "f")


def read_quantity(text):
    """Привести к одной записи только явную соседнюю пару в ячейках одной строки."""
    text = _BRACKETED.sub(r"\1 \2", text)
    text = _COLUMN.sub(r"| \2 \1", text)
    return _SCI.sub(_decimal, text)


def comparable(text):
    """Эквивалентные записи для сравнения величин. Исходная цитата не меняется."""
    from .volumes import _UNIT_AFTER_RX
    text = read_quantity(text)
    def convert(m):
        if not _UNIT_AFTER_RX.match(text[m.end():m.end()+32]):
            return m[0]
        token = "".join(m[0].split()).replace(",", ".")
        return (token.rstrip("0").rstrip(".") if "." in token else token) + " "
    return _NUMBER.sub(convert, text).replace("м3/", "м³/").replace("дБA", "дБА")


def _measures(text):
    """Сверяем величины без округления. Знак и показатель степени входят в число."""
    from .volumes import _UNIT_AFTER_RX
    from decimal import Decimal, InvalidOperation
    for m in _NUMBER.finditer(text):
        units = _UNIT_AFTER_RX.match(text[m.end():m.end()+32])
        token = re.sub(r"\s+", "", m.group()).lower().replace(",", ".").replace("−", "-").replace("е", "e")
        try:
            value = Decimal(token)
        except InvalidOperation:
            continue
        family = units.lastgroup if units else ""
        if family == "db" and "а" in units.group().lower():
            family = "dba"
        yield (value, family), m.group() + (units.group() if units else "")


def check_values(sources, answer, correction, shall, volume_edits, target_files=(), remark=""):
    """Точное совпадение цитаты не гарантирует, что в ответ перенесено её число."""
    from .volumes import unsupported_numbers, _mask_not_values
    snippets = []
    for s in sources:
        tag = str(s.get("tag") or "")
        if tag.startswith("ТОМ-АДРЕСАТ") or (s.get("file") in target_files and not tag.startswith("ПРИЛОЖЕНИЕ")):
            continue
        snippets.append(read_quantity(s.get("snippet") or s.get("text") or ""))
    evidence = "\n|\n".join(snippets)
    measures = {key for text in snippets for key, _ in _measures(_mask_not_values(text))}
    numbers = {v for v, _ in measures}
    role_values = {}
    for snippet in snippets:
        for role, _, (key, _) in _roles(_mask_not_values(snippet)):
            role_values.setdefault(role, set()).add(key)
    tables = set(_tables(remark + "\n" + "\n".join(s.get("snippet", "") for s in sources)))
    fields = [("Ответ", answer), ("Суть правки", correction), ("Стало", shall)]
    fields.extend((f"Том {key}", e.get("edit_shall", "")) for key, e in volume_edits.items())
    issues = []
    seen = set()
    for label, text in fields:
        if not text or text in seen:
            continue
        seen.add(text)
        value_text = read_quantity(text)
        missing = dict.fromkeys(unsupported_numbers(value_text, evidence))
        for key, raw in _measures(_mask_not_values(value_text)):
            value, unit = key
            if unit and key not in measures:
                missing[raw] = None
            if not unit and value not in numbers and not re.fullmatch(r"(?:19|20)\d{2}", raw):
                missing[raw] = None
        for role, name, (key, raw) in _roles(_mask_not_values(value_text)):
            if role in role_values and key not in role_values[role]:
                missing[f"{name} {raw}"] = None
        for title in _tables(text):
            if title not in tables:
                missing["таблица " + title] = None
        # Простые явные инверсии одного и того же высказывания.
        statement = _plain(text).casefold().rstrip(".")
        statements = {_plain(s).casefold().rstrip(".") for s in snippets}
        for before, after in (("отсутствуют", "присутствуют"), ("отсутствует", "присутствует"),
                              ("не превышает", "превышает"), ("не превышают", "превышают")):
            opposite = statement.replace(before, after) if before in statement else statement.replace(after, before)
            if opposite != statement and opposite in statements and statement not in statements:
                issues.append(f"{label}. Утверждение противоположно цитате. Проверьте отрицание.")
                break
        if missing:
            issues.append(f"{label}. По выбранным цитатам не подтверждены значения "
                          + ", ".join(list(missing)[:6]) + ".")
    return issues


def refresh(answer):
    """Пересчитать проверяемые значения после ручной правки. Ошибки выбора источника не снимаем."""
    if "source_selection_issues" not in answer:
        return
    issues = list(answer["source_selection_issues"])
    sources = answer.get("sources") or []
    if sources:
        issues.extend(check_values(sources, answer.get("user_answer") or answer.get("answer"),
                                   answer.get("correction"), answer.get("edit_shall"),
                                   answer.get("volume_edits") or {}, answer.get("source_target_files") or (),
                                   answer.get("remark") or ""))
    elif not issues:
        issues.append("Нет проверяемых источников ответа.")
    answer.update(source_issues=issues, sources_unverified=bool(issues), low_support=bool(issues))
    if issues:
        answer["confidence"] = "low"
