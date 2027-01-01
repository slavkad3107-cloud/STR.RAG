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


_NUMBER = re.compile(r"(?<![\d.,])(?:[+−-][^\S\n]*)?(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)"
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


_ROLE = re.compile(r"\b(ноч(?:ь[ю]?|н\w*)|день|дн(?:[её]м|евн\w*)|высот\w*|длин\w*|ширин\w*|"
                   r"поливочн\w*|асфальтоукладчик\w*|фрез[аыоуе]|автогудронатор\w*|"
                   r"площад\w*|глубин\w*|количеств\w*)\b", re.I)


def _roles(text):
    """Сравниваем явно подписанные величины, если подпись стоит перед числом."""
    for clause in re.split(r"[;\n|]|\.(?![\d/])", text):
        begin = 0
        for match in _NUMBER.finditer(clause):
            names = list(_ROLE.finditer(clause, begin, match.start()))
            begin = match.end()
            if not names:
                continue
            measure = next(_measures(clause[match.start():]), None)
            if measure:
                name = names[-1].group().lower()
                yield "дн" if name.startswith("дн") or name == "день" else name[:3], name, measure


_UNIT = (r"(?:м[³3]/(?:с|ч|сут|год)|м[³3²2]|мг/м[³3]|[км]?г/с|[км]г|т/год|т|дба?|км|мм|м|га|"
         r"(?:ед|авт|шт)\.?/(?:ч(?:ас)?|сут)\.?|шт\.?|чел\.?|руб\.?|°[сc]|%)")
_BRACKETED = re.compile(r"(?<=\d)[^\S\n]*\[(" + _UNIT + r")\]", re.I)
_HEADING = re.compile(r"(?:(.*?)(?:,\s*|\s*\[)|\[?)(" + _UNIT + r")\]?", re.I)
_DASH_VALUE = re.compile(r"(?<=\d)[ \t]+[–—][ \t]+(?=[+−-]?\s*\d+(?:[,.]\d+)?\s*" + _UNIT + r"(?!\w))", re.I)


_STAFF_LINES = re.compile(
    r"(?im)^[ \t]*((?:рабочи[ех](?: в наиболее многочисленную смену)?|ИТР|служащие|МОП)"
    r"[ \t]+\d+(?:[.,]\d+)?[ \t]*%)[ \t]*\r?\n"
    r"(?:[ \t]*(\([а-яё -]{1,48}\d+(?:[.,]\d+)?%\))[ \t]*\r?\n)?"
    r"[ \t]*(\d+)[ \t]*\r?\n[ \t]*чел\.?[ \t]*\r?$")


def _staff_line(match):
    # Сохраняем номер строки следующей записи и границу между категориями.
    return f"{match[1]} {match[2] or ''} {match[3]} чел." + "\n" * match[0].count("\n")


def _quantity_rows(text):
    """Единица из соседней ячейки или из подписанного столбца той же ширины."""
    header = None
    labels = None
    pending = None
    for line in _STAFF_LINES.sub(_staff_line, text).split("\n"):
        cells = [cell.strip() for cell in line.split("|")]
        for i in range(len(cells)-1):
            if cells[i] in {"−", "+", "-"} and cells[i+1][:1].isdigit() and _NUMBER.fullmatch(cells[i+1]):
                cells[i+1] = cells[i] + cells[i+1]
                cells[i] = ""
        heads = [_HEADING.fullmatch(c) for c in cells]
        nums = [bool(_NUMBER.fullmatch(c)) for c in cells]
        # Из PDF показания могут прийти в виде двух строк «... La, дБА» и «42,7».
        if pending and len(cells) == 1 and nums[0]:
            yield f"{pending[1] or ''} {cells[0]} {pending[2]}"
            pending = None
            continue
        pending = heads[0] if len(cells) == 1 else None
        if len(cells) == 1:
            header = labels = None
            yield line
            continue
        if not any(nums):
            header = heads if any(heads) else None
            labels = [c if _ROLE.fullmatch(c) else "" for c in cells]
            yield line
            continue
        if (labels and len(labels) == len(cells) and sum(bool(c) for c in labels) >= 2
                and heads[0] and not any(heads[1:]) and all(not n or labels[i] for i, n in enumerate(nums))):
            for i, label in enumerate(labels):
                if nums[i]:
                    cells[i] = f"{label} {cells[i]} {heads[0][2]}"
            yield " | ".join(cells)
            continue
        if header and len(header) == len(cells) and not any(heads):
            for i, h in enumerate(header):
                if h and nums[i]:
                    cells[i] = f"{h[1] or ''} {cells[i]} {h[2]}"
            yield " | ".join(cells)
            continue
        header = labels = None
        # Не приписывать единицу обеим величинам в «42 | дБА | 47».
        for i, h in enumerate(heads):
            if not h:
                continue
            left = i > 0 and nums[i-1] and not h[1]
            right = i+1 < len(cells) and nums[i+1]
            if bool(left) == bool(right):
                continue
            j = i-1 if left else i+1
            if (j > 0 and heads[j-1]) and (j+1 < len(heads) and heads[j+1]):
                continue
            cells[i] = ""
            cells[j] = f"{h[1] or ''} {cells[j]} {h[2]}"
            first = min(i, j)
            if first and _ROLE.fullmatch(cells[first-1]):
                cells[j] = cells[first-1] + " " + cells[j]
                cells[first-1] = ""
        yield " | ".join(cells)


_SCI = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)?)[eEеЕ]([+−-]?\d{1,2})(?!\d)")


def _decimal(m):
    from decimal import Decimal
    value = Decimal(m[1].replace(",", ".") + "e" + m[2].replace("−", "-"))
    return format(value, "f")


def read_quantity(text):
    """Нормализация для проверки, без изменения сохранённого фрагмента."""
    # Короткое тире вплотную к числу в начале ячейки или после пробела
    # может быть знаком минус. Не смешиваем его с разделителем «5 – 10».
    text = re.sub(r"(?<!\S)–(?=\d)", "−", text)
    text = re.sub(r"дбa\b", "дБА", text, flags=re.I)
    text = re.sub(r"(?<=\d),[ \u00a0\u202f]+(?=\d+[ \t]*" + _UNIT + r"(?!\w))", ",", text, flags=re.I)
    text = re.sub(r"(?<=\d),[ \u00a0\u202f]+(?=\d+[ \t]*(?:\||$))", ",", text, flags=re.M)
    text = re.sub(r"([−+-])[ \t]*\r?\n[ \t]*(?=\d)", r"\1", text)
    text = _BRACKETED.sub(r" \1", text)
    if "|" in text or "\n" in text:
        text = "\n".join(_quantity_rows(text))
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
        if m.start() and text[m.start()-1] in "мМ" and m[0] in ("2", "3"):
            continue  # показатель степени в м2, м3/с
        tail = text[m.end():m.end()+40].partition("\n")[0]
        units = _UNIT_AFTER_RX.match(tail)
        token = re.sub(r"\s+", "", m.group()).lower().replace(",", ".").replace("−", "-").replace("е", "e")
        try:
            value = Decimal(token)
        except InvalidOperation:
            continue
        family = units.lastgroup if units else ""
        if family == "db" and "а" in units.group().lower():
            family = "dba"
        suffix = units.group() if units else ""
        # Не укорачивать неизвестную составную единицу до её числителя.
        if compound := re.match(r"\s*(?:[а-яёa-z]+\s*\.?\s*/\s*[а-яёa-z0-9³²]+)", tail, re.I):
            if not units or compound.end() > units.end():
                suffix = compound.group()
                family = re.sub(r"[\s.]", "", suffix.casefold())
        if fraction := re.match(r"[ \t]*/[ \t]*(\d+)", tail):
            family = "дробь/" + fraction[1]
        elif numerator := re.search(r"(\d+)[ \t]*/[ \t]*$", text[max(0, m.start()-32):m.start()]):
            family = "дробь/" + numerator[1] + "/" + family
        yield (value, family), m.group() + suffix


_PAGE = re.compile(r"\bстр(?:аниц[аеуы])?\.?\s*(\d+)\b", re.I)
_STAMP = re.compile(r"(?im)^[ \t]*Дата[ \t]*\r?\n\s*\d{1,4}[ \t]*\r?$")


def _value_text(text):
    """Маскируем шифры и номера из основной проверки и повтор номера листа в штампе."""
    from .volumes import _mask_not_values, _UNIT_AFTER_RX
    from .source_routes import mask_ids
    from .source_publications import mask_reference_numbers
    text = mask_reference_numbers(text)
    text = mask_ids(text)
    # «Высота источника 27,8 м» — величина. «Источник №27» и «Источник 6001» — номера.
    for m in reversed(list(re.finditer(r"\b(?:источник\w*|ИЗА)\s+(?=[+−-]?\d)", text, re.I))):
        number = _NUMBER.match(text, m.end())
        count = re.search(r"\b(?:количеств[оа]|числ[оа])\s+$", text[max(0, m.start()-36):m.start()], re.I)
        if number and (count or _UNIT_AFTER_RX.match(text[number.end():number.end()+32])):
            text = text[:m.end()] + ": " + text[m.end():]
    return _mask_not_values(_STAMP.sub("\n", _DASH_VALUE.sub(": ", text)))


def _sections(text, pattern):
    """Явный номер таблицы или страницы действует только до следующего номера."""
    matches = list(pattern.finditer(text))
    for i, match in enumerate(matches):
        end = matches[i+1].start() if i+1 < len(matches) else len(text)
        section = text[match.start():end]
        if pattern is _TABLE and len(set(_tables(section))) != 1:
            continue  # перечень таблиц не задаёт распределение по ним
        yield match[1].casefold(), section


def _observations(text):
    masked = _value_text(text)
    keys = {key for key, _ in _measures(masked)}
    roles = {(role, key) for role, _, (key, _) in _roles(masked)}
    return keys, roles


def _conflict(roles, role, key):
    if (role, key) in roles:
        return False
    return any(r == role or ({r, role} == {"дн", "ноч"} and k == key) for r, k in roles)


def _equipment_claim(text, evidence):
    """Состав и режим работы машин нельзя подтвердить посторонней выдержкой."""
    phrases = [part for part in re.split(r"[.;!?\n]", text)
               if re.search(r"\b(?:совместн|одновременн)\w*", part, re.I)
               and re.search(r"\bработ", part, re.I)]
    if not phrases:
        return False
    from ..entities import equipment_pattern
    machines = equipment_pattern()
    if not any(len({m[0] for m in machines.finditer(p.casefold())}) >= 2 for p in phrases):
        return False
    return not (machines.search(evidence.casefold()) or re.search(
        r"\b(?:техник[аиуеой]|машин(?:[аыуе]|ами|ах)?|механизм\w*|оборудовани\w*|"
        r"(?:режим|график)\w* (?:работы|эксплуатации) (?:строител\w+ |дорожн\w+ )?(?:техник|машин)\w*)\b", evidence, re.I))


def _polarity(text):
    """Сравним простые фразы даже при переносе сказуемого в конец предложения."""
    for phrase in re.split(r"(?<=[.!?;])\s+|\n", text.casefold().replace("ё", "е")):
        words = re.findall(r"\w+", phrase)
        if not 2 <= len(words) <= 16 or words.count("не") > 1:
            continue
        verbs = [i for i, w in enumerate(words) if re.fullmatch(
            r"предусмотрен[аоы]?|предусматрива(?:ется|ются)|допуска(?:ется|ются)|превыша(?:ет|ют)", w)]
        if len(verbs) != 1:
            continue
        at = verbs[0]
        negative = at > 0 and words[at-1] == "не"
        if ("не" in words and not negative) or len(words) < 2 + int(negative):
            continue
        key = (words[at], tuple(words[:at-int(negative)] + words[at+1:]))
        yield key, negative


def _statements(text):
    plain = _plain(text).casefold().rstrip(".")
    yield plain
    for sub in re.split(r"(?<=[.!?;])\s+|\n+", text):
        phrase = _plain(sub).casefold().rstrip(".;")
        if phrase and phrase != plain:
            yield phrase


def _opposites(text, snippets, individual):
    def clauses(value):
        return _statements(value) if individual else [_plain(value).casefold().rstrip(".")]
    statements = {s for snippet in snippets for s in clauses(snippet)}
    for statement in clauses(text):
        if statement in statements:
            continue
        for before, after in (("отсутствуют", "присутствуют"), ("отсутствует", "присутствует"),
                              ("не согласованы", "согласованы"), ("не согласовано", "согласовано"),
                              ("не согласована", "согласована"), ("не согласован", "согласован"),
                              ("не превышает", "превышает"), ("не превышают", "превышают")):
            opposite = statement.replace(before, after) if before in statement else statement.replace(after, before)
            if opposite != statement and opposite in statements:
                yield statement
                break


def check_values(sources, answer, correction, shall, volume_edits, target_files=(), remark="", *,
                 individual=False, paragraphs=""):
    """Точное совпадение цитаты не гарантирует, что в ответ перенесено её число."""
    from .volumes import unsupported_numbers
    from .source_dates import check_dates
    from .source_publications import mask_reference_numbers
    from .source_letters import check_pairs
    from .source_roles import diagnose
    from .source_routes import check_routes
    from .source_designations import check_designations
    from ..output.normative_links import qualified_issues
    from ..versioning.selection import unusable
    sources = [s for s in sources if not unusable(s)]
    snippets = []
    route_sources = []
    target_keys = set()
    scoped = {_TABLE: {}, _PAGE: {}}
    pairs = []
    measures, roles = set(), set()
    for s in sources:
        tag = str(s.get("tag") or "")
        snippet = read_quantity(s.get("snippet") or s.get("text") or "")
        keys, observations = _observations(snippet)
        if tag.startswith("ТОМ-АДРЕСАТ") or (s.get("file") in target_files and not tag.startswith("ПРИЛОЖЕНИЕ")):
            target_keys.update(keys)
            continue
        snippets.append(snippet)
        route_sources.append((snippet, str(s.get("loc") or "")))
        measures.update(keys)
        roles.update(observations)
        if page := _PAGE.search(str(s.get("loc") or "")):
            scoped[_PAGE].setdefault(page[1], []).append((keys, observations))
        sections = list(_sections(_DASH_VALUE.sub(": ", snippet), _TABLE))
        for title, fragment in sections or [(None, snippet)]:
            group = _observations(fragment) if title else (keys, observations)
            if title:
                scoped[_TABLE].setdefault(title, []).append(group)
            if {"дн", "ноч"} <= {r for r, _ in group[1]}:
                pairs.append(group[1])
    evidence = "\n|\n".join(snippets)
    quantity_evidence = mask_reference_numbers(evidence)
    polarity = {fact for s in snippets for fact in _polarity(s)}
    numbers = {v for v, unit in measures if not unit.startswith("дробь/")}
    tables = set(_tables(remark))
    for s in sources:
        tables.update(_tables(_DASH_VALUE.sub(": ", s.get("snippet") or s.get("text") or "")))
    fields = [("Ответ", answer), ("Суть правки", correction), ("Стало", shall)]
    fields.extend((f"Том {key}", e.get("edit_shall", "")) for key, e in volume_edits.items())
    issues = []
    seen = set()
    for label, text in fields:
        if not text or text in seen:
            continue
        seen.add(text)
        if _equipment_claim(text, evidence):
            issues.append(f"{label}. Покажите выдержку с составом техники или режимом её совместной работы.")
        if any((key, not negative) in polarity for key, negative in _polarity(text)):
            issues.append(f"{label}. В одной из цитат противоположное утверждение. Проверьте отрицание.")
        issues.extend(f"{label}. {reason}" for reason in check_pairs(sources, text, target_files))
        issues.extend(f"{label}. {reason}" for reason in check_designations(snippets, text, remark))
        # У «Стало» отдельная сверка при записи с учётом исходного абзаца
        # и ручных решений. В ответе необходима опора именно в выбранных цитатах.
        if label in ("Ответ", "Суть правки"):
            issues.extend(f"{label}. {reason}" for reason in qualified_issues(text, snippets))
        issues.extend(f"{label}. {reason}" for reason in check_dates(snippets, text, remark=remark))
        value_text = _DASH_VALUE.sub(": ", read_quantity(text))
        value_text, route_issues = check_routes(route_sources, value_text, remark)
        issues.extend(f"{label}. {reason}" for reason in route_issues)
        missing = dict.fromkeys(unsupported_numbers(mask_reference_numbers(value_text), quantity_evidence))
        only_target = []
        masked = _value_text(value_text)
        for key, raw in _measures(masked):
            value, unit = key
            if unit and key not in measures:
                missing[raw] = None
            if not unit and value not in numbers and not re.fullmatch(r"(?:19|20)\d{2}", raw):
                missing[raw] = None
            if raw in missing and (key in target_keys or not unit and any(v == value for v, _ in target_keys)):
                only_target.append(raw)
        named = list(_roles(masked))
        for role, name, (key, raw) in named:
            if _conflict(roles, role, key):
                missing[f"{name} {raw}"] = None
        # Не склеивать разные пары из двух расчётов. Отдельно названные
        # таблицы и страницы сравниваем независимо друг от друга.
        if pairs:
            for block in re.split(r"(?=\bтабл|\bстр\.)", value_text, flags=re.I):
                times = {(r, k) for r, _, (k, _) in _roles(_value_text(block)) if r in {"дн", "ноч"}}
                if (len(times) == 2 and len({r for r, _ in times}) == 2
                        and not any(times <= pair for pair in pairs)):
                    missing["дневное и ночное значения в одной паре"] = None
        for title in _tables(value_text):
            if title not in tables:
                missing["таблица " + title] = None
        for pattern, groups in scoped.items():
            for title, fragment in _sections(value_text, pattern):
                if title not in groups:
                    continue
                local_keys = set().union(*(k for k, _ in groups[title]))
                local_roles = set().union(*(r for _, r in groups[title]))
                local = _value_text(fragment)
                prefix = ("таблица " if pattern is _TABLE else "стр. ") + title
                for key, raw in _measures(local):
                    if key[1] and key not in local_keys:
                        missing[f"{prefix} — {raw}"] = None
                for role, name, (key, raw) in _roles(local):
                    if _conflict(local_roles, role, key):
                        missing[f"{prefix} — {name} {raw}"] = None
        if only_target:
            values = list(dict.fromkeys(only_target))
            for value in (values if individual else [", ".join(values)]):
                issues.append(f"{label}. Только в исправляемом томе найдены значения "
                              + value + ". Нужен независимый источник.")
        # Простые явные инверсии одного и того же высказывания.
        marked = paragraphs if paragraphs and label == "Стало" else text
        for statement in _opposites(marked, snippets, individual):
            detail = f" «{statement[:160]}»" if individual else ""
            issues.append(f"{label}. Утверждение противоположно цитате. Проверьте отрицание.{detail}")
            if not individual:
                break
        if missing:
            # В окне достаточно первых примеров. Для разницы двух редакций
            # нужны отдельные значения, в том числе за границей видимого списка.
            for value in (missing if individual else [", ".join(list(missing)[:6])]):
                issues.append(f"{label}. По выбранным цитатам не подтверждены значения " + value + ".")
    issues.extend(diagnose(sources, answer, correction, shall, volume_edits, target_files, remark))
    return list(dict.fromkeys(issues))


def current_issues(answer: dict) -> list[str]:
    """Повторная сверка без записи в проект. У старых карточек нет source_selection_issues."""
    from ..output.answer_basis import warnings
    issues = _source_issues(answer)
    if not isinstance(answer.get("sources") or [], list):
        return issues
    # Проверяем адреса заново. Не переносим вывод в журнал ошибок выбора,
    # иначе исправленный текст продолжит ссылаться на старое замечание.
    return list(dict.fromkeys([*warnings(answer), *issues]))


def _source_issues(answer: dict) -> list[str]:
    from ..output.common import final_answer_text
    from ..output.source_ledger import read
    issues = []
    try:
        if "source_history" in answer or "source_journal" in answer or answer.get("sources"):
            read(answer)
    except (TypeError, ValueError) as exc:
        return [str(exc)]
    for key in ("source_selection_issues", "source_issues"):
        stored = answer.get(key) or []
        if not isinstance(stored, list) or not all(isinstance(s, str) and s.strip() for s in stored):
            return ["Повреждён список проверок источников. Выберите выдержки заново."]
        issues.extend(stored)
    sources = answer.get("sources") or []
    if sources:
        try:
            from .source_scope import reason, targets
            for source in sources:
                if issue := reason(answer, source, preliminary=True,
                                   legacy=source.get("attribution") != "specialist"):
                    issues.append(issue)
            # В прежних карточках ссылки показывают и исходное положение
            # в томе. Уточнение адреса такой ссылки не меняет её назначения.
            destinations = targets(answer, [s.get("file") for s in sources])
            issues.extend(check_values(sources, final_answer_text(answer), answer.get("correction"),
                                       answer.get("edit_shall"), answer.get("volume_edits") or {},
                                       destinations, answer.get("remark") or ""))
        except (AttributeError, TypeError, ValueError, KeyError, ArithmeticError):
            issues.append("Не удалось сверить поля ответа с выдержками. Проверьте текст и выберите источники заново.")
    elif "source_selection_issues" in answer and not issues:
        issues.append("Нет проверяемых источников ответа.")
    return list(dict.fromkeys(issues))


def refresh(answer):
    """Пересчитать проверяемые значения после ручной правки. Ошибки выбора источника не снимаем."""
    if "source_selection_issues" not in answer:
        return
    if "source_history" in answer or "source_journal" in answer or answer.get("destination_choice"):
        issues = _source_issues(dict(answer, source_issues=[]))
    else:
        # На этапе подбора фрагментов до формирования карточки журнал
        # ещё не создан. Здесь только проверка значений по тексту.
        from ..output.common import final_answer_text
        issues = list(answer["source_selection_issues"])
        sources = answer.get("sources") or []
        if sources:
            issues.extend(check_values(sources, final_answer_text(answer), answer.get("correction"),
                                       answer.get("edit_shall"), answer.get("volume_edits") or {},
                                       answer.get("source_target_files") or (), answer.get("remark") or ""))
        elif not issues:
            issues.append("Нет проверяемых источников ответа.")
    answer.update(source_issues=issues, sources_unverified=bool(issues), low_support=bool(issues))
    if issues:
        answer["confidence"] = "low"
