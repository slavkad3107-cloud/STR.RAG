"""Различать библиографическую ссылку, требование эксперта и доказательство из документа."""
from __future__ import annotations

from dataclasses import dataclass
import re


_TITLE = re.compile(
    r'[«„"](?P<title>(?:методическ\w*|рекомендаци\w*|пособи\w*|методик\w*|руководств\w*|'
    r'указани\w*|инструкци\w*|справочник\w*|сборник\w*)\s+[^«»„“"\n|]{4,420})[»“"]'
    r'(?P<publisher>[\s,(.][^\d«»„“";|:\n]{0,88}?)(?P<year>(?:19|20)\d{2})(?![\d/–-]|\.\d)'
    r'(?:\s*(?:г\.|год(?:а|у)?\b))?', re.I)
_SHORT = re.compile(r'(?<!\w)(?:М\.|Москва|СПб\.?|Санкт-Петербург)\s*,\s*((?:19|20)\d{2})'
                    r'(?![\d/–-]|\.\d)(?:\s*(?:г\.|год(?:а|у)?\b))?(?=\s*[,.(]?\s*табл)', re.I)
_TABLE = re.compile(r'\bтабл(?:иц[аеыу])?\.?\s*№?\s*(\d+(?:\.\d+)*)\b', re.I)
_NOTE = re.compile(r'\b(?:примечани[еяию]|прим\.)\s*№?\s*(\d{1,3})(?!\w|[.,]\d)', re.I)
_VOLUME = re.compile(r'\bтом[аеу]?\s*№?\s*(\d+(?:\.\d+)*)\b', re.I)
_APP = re.compile(r'\bприложени[еяию]\s*№?\s*(\d+(?:\.\d+)*)\b', re.I)
_END = re.compile(r'[;|!?\n«»"]|\.\s+(?!том\b|табл|приложени|примечани)(?=[А-ЯЁ])', re.I)
_EVENT = re.compile(r'\b(?:от|за|на|в|по|письм\w*|справк\w*|изыскани\w*|провер\w*|работ\w*|выполн\w*)\b', re.I)
_CITY = re.compile(r'^(москва|м\.?|с(?:анкт|\.)?[- ]петербург|спб\.?)(?=,|\s|$)', re.I)


def _is_note(text, match):
    after = text[match.end():match.end()+24]
    return not after or bool(re.match(r'\s*(?:$|[.,;:)\]»!?]|к\s+табл|от\s+)', after, re.I))


def _notes(text):
    for m in _NOTE.finditer(text):
        if not _is_note(text, m):
            continue
        prefix = text[max(0, m.start()-96):m.start()]
        before = list(_TABLE.finditer(prefix))
        after = re.match(r'\s*к\s+(' + _TABLE.pattern + ')', text[m.end():m.end()+45], re.I)
        table = ""
        if after:
            table = after[2]
        elif before:
            rest = _NOTE.sub("", prefix[before[-1].end():])
            if not rest.strip(" .,\t()"):
                table = before[-1][1]
        yield table, m[1]


def mask_note_numbers(text: str) -> str:
    """Номер примечания не доказывает количество. Сохраняем позиции прочих чисел."""
    def mask(m):
        if not _is_note(text, m):
            return m[0]
        return m[0][:-len(m[1])] + ' ' * len(m[1])
    return _NOTE.sub(mask, text)


@dataclass(frozen=True)
class Reference:
    title: str
    year: str
    table: str
    note: str
    volume: str
    appendix: str
    city: str
    publisher: str

    def includes(self, claim: Reference) -> bool:
        return (self.title == claim.title and self.year == claim.year
                and (not claim.city or self.city == claim.city)
                and (not claim.publisher or self.publisher.casefold() == claim.publisher.casefold())
                and all(not requested or actual == requested for actual, requested in
                        ((self.table, claim.table), (self.note, claim.note),
                         (self.volume, claim.volume), (self.appendix, claim.appendix))))

    def label(self) -> str:
        parts = [f"издание {self.year} года"]
        parts.extend(x for x in (self.city, self.publisher) if x)
        for prefix, value in (("таблица", self.table), ("примечание", self.note),
                              ("том", self.volume), ("приложение", self.appendix)):
            if value:
                parts.append(f"{prefix} {value}")
        return ", ".join(parts)


def _records(text: str):
    for m in _TITLE.finditer(text):
        publisher = m["publisher"].strip(" ,().")
        if publisher and (_EVENT.search(publisher) or not re.search(r'[,(]', m["publisher"])):
            continue
        city = ""
        if place := _CITY.match(publisher):
            city = "Москва" if place[0].casefold().startswith("м") else "Санкт-Петербург"
            publisher = publisher[place.end():].strip(" ,.")
        publisher = " ".join(publisher.split())
        if m.end() == m.end("year") and not re.match(r'\s*(?:$|[.,;:)\]»])', text[m.end():m.end()+24]):
            continue
        title = " ".join(m["title"].casefold().replace("ё", "е").split())
        title = re.sub(r'^рекомендаци(?:и|й|ями|ям|ях)\b', 'рекомендации', title)
        title = re.sub(r'^методическ(?:ое|ого|ому|им|ом) пособи(?:е|я|ю|ем|и)\b', 'методическое пособие', title)
        tail = _END.split(text[m.end():m.end()+160], maxsplit=1)[0].lstrip(" ,().\t")
        if not any(rx.match(tail) for rx in (_TABLE, _NOTE, _VOLUME, _APP)):
            tail = ""
        def field(rx):
            match = rx.search(tail)
            return match[1] if match else ""
        yield m.span("year"), Reference(title, m["year"], field(_TABLE), field(_NOTE),
                                       field(_VOLUME), field(_APP), city, publisher)


def publication_text(text: str) -> str:
    """Убрать только год издания из проверки событий, сохранив позицию других дат."""
    spans = [span for span, _ in _records(text)]
    spans.extend(m.span(1) for m in _SHORT.finditer(text))
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end-start)
    return "".join(chars)


def mask_reference_numbers(text: str) -> str:
    """Использовать в паре с проверкой реквизитов, не как общее исключение числа."""
    return mask_note_numbers(publication_text(text))


def check_publications(snippets: list[str], text: str, remark: str) -> list[str]:
    """Реквизиты одной ссылки должны находиться вместе, без склейки разных книг или карточек."""
    records = list(_records(text))
    issues = []
    for short in _SHORT.finditer(text):
        if not any(span == short.span(1) for span, _ in records):
            issues.append(f"Уточните название издания {short[1]} г. для сверки таблицы.")
    notes = set(_notes(text))
    if not records and not notes:
        return issues
    requested = [ref for _, ref in _records(remark or "")]
    evidence = [ref for snippet in snippets for _, ref in _records(snippet)]
    # Короткая ссылка без названия или второе примечание в одной фразе.
    notes.difference_update((ref.table, ref.note) for _, ref in records)
    if notes:
        given = set(_notes(remark or ""))
        confirmed = set()
        for snippet in snippets:
            books = [ref for _, ref in _records(snippet)]
            for item in _notes(snippet):
                targets = [ref for ref in requested if (ref.table, ref.note) == item]
                if targets and books and not any(b.includes(t) for t in targets for b in books):
                    continue
                confirmed.add(item)
        for table, note in sorted(notes):
            address = f"примечание {note}" + (f" к таблице {table}" if table else "")
            if not table:
                issues.append(f"Уточните, к какой таблице относится {address}.")
            elif (table, note) not in confirmed or (any(t == table for t, _ in given)
                                                    and (table, note) not in given):
                issues.append(f"Сверьте {address} с замечанием и выберите выдержку с этим примечанием.")
    for _, ref in records:
        label = ref.label()
        related = [source for source in requested if source.title == ref.title]
        in_question = any(source.includes(ref) for source in related)
        if related and not in_question:
            issues.append(f"Сверьте ссылку с замечанием. В тексте — {label}. В замечании — {related[0].label()}.")
            continue
        supported = any(source.includes(ref) for source in evidence)
        if in_question:
            if not supported:
                issues.append(f"В замечании указано {label}. Для проверки содержания выберите выдержку из самого издания.")
            continue
        if not related:
            # Похожее начало пригодно только для пояснения, подтверждать по нему нельзя.
            close = {source for source in requested if source.year == ref.year
                     and source.title.split()[:4] == ref.title.split()[:4] and len(ref.title.split()) >= 5}
            addressed = {r for r in close if r.volume or r.appendix}
            if len(addressed or close) == 1:
                other = next(iter(addressed or close))
                issues.append(f"Название отличается от замечания. В тексте — «{ref.title}», {label}. "
                              f"В замечании — «{other.title}», {other.label()}. Сверьте с изданием.")
            elif not supported:
                issues.append(f"Сверьте название и реквизиты. Ссылка не подтверждена в выбранных выдержках ({label}).")
    return issues
