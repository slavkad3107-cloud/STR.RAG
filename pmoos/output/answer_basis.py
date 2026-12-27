"""Сверка прямо названного основания с выбранными выдержками, без поиска и без изменения ответа."""
from __future__ import annotations

import re
from typing import NamedTuple

from ..pipeline.volnum import file_volume_token
from .common import final_answer_text

_POS = re.compile(r"(?<![а-яёa-z0-9])(?:ПОС\d*(?:\.\d+)*|проект(?:[аеу]|ом)?\s+организации\s+"
                  r"строительства(?:\s*\(ПОС\))?)(?![а-яёa-z0-9])", re.I)
_TOME = re.compile(r"(?<![а-яa-z])том(?:а|е|у|ов|ах|ы)?\s*(?:№\s*)?(\d{1,3}(?:\.\d{1,3}){0,6})(?![\d/])", re.I)
_PAGE = re.compile(r"\b(?:стр(?:аниц[аеуы]?)?\.?|с\.)\s*(\d{1,6})\b", re.I)
_BOUND = re.compile(r"[!?\n]|\.(?=\s+[А-ЯЁA-Z])")
_REQUEST = re.compile(
    r"\b(?:необходим[ыао]?|нужн\w*|требу(?:ется|ются)|запроси\w*|предоставить|представить|"
    r"уточнить|сверить|проверить|добавить|получить|после получения|не хватает|отсутству\w*|"
    r"при наличии|если|будут|будет|следует|предстоит|не использ\w*|не принят\w*|"
    r"не поступ\w*|не получен\w*|не представлен\w*|не подтвержд\w*|не примен\w*|"
    r"для составления|для разработки|для подготовки)\b", re.I)
_ASSERT = re.compile(
    r"\b(?:согласно|на основании|использован\w*|основан\w*|указан\w*|даны|предусмотрен\w*|"
    r"учт[её]н\w*|принят\w*|взяты?|подтвержден\w*|подтвержд[её]н\w*|приведен\w*|привед[её]н\w*|"
    r"составля\w*|содерж\w*|определ[её]н\w*|рассчитан\w*|по данным|в соответствии с|с уч[её]том|"
    r"из раздела|расхождени\w*|по проекту)\b", re.I)
_DIRECT = re.compile(r"\b(?:по|из|согласно)\s+(?:данным\s+)?(?:раздел\w*\s+(?:пд\s*№?\s*\d+[_ ]*)?)?$", re.I)
_ADDRESS = re.compile(r'^[\s(\[_,:«»"№-]*(?:(?:из|в|раздел\w*)\s*)?(?:пд\s*№?\s*\d+[_ ]*)?$', re.I)
_PAGE_LINK = re.compile(r'^(?:\.pdf|\.docx?)?[\s,()\]»":_-]*(?:(?:п\.|пункт)\s*\d+(?:\.\d+)*[\s,]*)?$', re.I)
_BY_TOME = re.compile(r"\b(?:по(?: данным| паспорту проекта,)?|из|согласно)\s+"
                      r"(?:раздел\w*\s+пд\s*№?\s*\d+_[\w.№-]{1,60}_)?$", re.I)
_BOOK_CODE = re.compile(r"(?<![\dа-яa-z/-])(?:\d{1,8}[-/]){2,5}П[-/]\d{1,4}[-/]ПОС\d+(?:\.\d+)*"
                        r"(?![\dа-яa-z]|\.\d)", re.I)
_DONE = re.compile(r"\b(?:принят[аоы]?|учт[её]н[аоы]?|использован[аоы]?|определ[её]н[аоы]?|"
                   r"взят[аоы]?|выполнен[аоы]?|рассчитан[аоы]?)\b", re.I)


class Basis(NamedTuple):
    pos: bool
    tome: str = ""
    page: str = ""
    code: str = ""


def _codes(text):
    """Шифр из имени файла может отличаться от напечатанного заменой косых черт на дефисы."""
    for match in _BOOK_CODE.finditer(text.translate(str.maketrans("–‑‐—", "----"))):
        yield match[0].upper().replace("/", "-")


def _requests(text):
    """Проверяем часть фразы до адреса, сохраняя различие «нужны данные» и «согласно ПОС требуется»."""
    local = re.split(r";|,\s*(?:но|однако|а также|при этом)\b", text, flags=re.I)[-1]
    if "," in local and _DONE.search(local.rsplit(",", 1)[1]):
        local = local.rsplit(",", 1)[1]
    return bool(_REQUEST.search(local))


def _pages(tail):
    """Последовательность страниц связана только с ближайшим адресом. Лист и страница PDF различаются."""
    first = _PAGE.search(tail[:66])
    if not first or not _PAGE_LINK.fullmatch(tail[:first.start()]):
        return ("",), tail
    pages = [first[1]]
    rest = tail[first.end():]
    while more := re.match(r"\s*([-–—,]|и)\s*(\d{1,6})\b(?!\.\d)", rest, re.I):
        # После адреса часто идёт сама величина «стр. 126, 82 человека» или «, 5,92 км».
        suffix = rest[more.end():]
        if (more[1] in (",", "и") and re.match(r"(?:[.,]\d+)?\s*(?:%|°|№|[a-zа-яёµ²³])", suffix, re.I)
                and not re.match(r"\s*(?:и\b|указан|привед[её]н|содерж|предусмотрен)", suffix, re.I)):
            break
        if more[1] in "-–—":
            lo, hi = int(pages[-1]), int(more[2])
            if not 0 < hi - lo <= 10:
                return ("",), rest
            pages.extend(str(n) for n in range(lo + 1, hi + 1))
        else:
            pages.append(more[2])
        rest = rest[more.end():]
    return pages, rest


def _linked_tomes(after, m, pos):
    while m:
        pages, after = _pages(after[m.end():])
        for page in pages:
            yield Basis(pos, m[1], page)
        m = re.match(r"\s*(?:,|и|;)\s*(?:том\w*\s+)?(\d{1,3}(?:\.\d{1,3})+)", after, re.I)


def _pos_address(text, anchor):
    """Том в скобках после ПОС или перед ним. Не наследовать том из соседней ссылки на другой раздел."""
    before, after = text[max(0, anchor.start()-64):anchor.start()], text[anchor.end():anchor.end()+240]
    earlier = list(_TOME.finditer(before))
    if earlier and re.fullmatch(r'[\s,()«":-]+', before[earlier[-1].end():]):
        for page in _pages(after)[0]:
            yield Basis(True, earlier[-1][1], page)
        return
    m = _TOME.search(after)
    if m and _ADDRESS.fullmatch(after[:m.start()]):
        yield from _linked_tomes(after, m, True)
    else:
        for page in _pages(after)[0]:
            yield Basis(True, "", page)


def _purpose(before, after):
    """Отрицание использования или задача о будущем действии не означают ссылки на источник."""
    if _requests(before):
        return False
    context = re.split(r"[,;]\s*(?:но|однако|а также|при этом)\b", after, maxsplit=1, flags=re.I)[0]
    intro = re.sub(r'^[\s,)"»]*(?:\([^)]{0,80}\)\s*)?', "", context)
    if re.match(r"(?:(?:пока|ещ[её])\s+)?(?:нет\b|отсутств|не\s+(?:использ|принят|учтен|учтён|примен|представ|получ|подтвержд))", intro, re.I):
        return False
    if not re.search(r"\b(?:согласно|по данным)\b", before, re.I) and re.match(
            r"необходим|нужн|буд[еу]т|следует|требу[ею]тся", intro, re.I):
        return False
    if _ASSERT.search(before) or _ASSERT.search(context):
        return True
    # Краткое описание уже внесённой правки без параметра или адреса.
    # В прежних карточках фактическая подстановка проверяется отдельно в «Стало».
    if (not context.strip(" .") and re.search(
            r"\b(?:уточн[её]н|исправлен|измен[её]н)[аоы]?\b[^\d]{0,90}\bпо\s*$", before, re.I)):
        return False
    return bool(_DIRECT.search(before))


def _bases(text):
    text = re.sub(r"\bПОС\.\s+(?=Том\s+\d)", "ПОС, ", text)
    for line in _BOUND.split(text):
        for anchor in _POS.finditer(line):
            before = line[max(0, anchor.start()-265):anchor.start()]
            after = line[anchor.end():anchor.end()+115]
            # В шифре «…/ПОС1» номер книги не равнозначен шифру.
            if (anchor[0].lower() == "пос" and not anchor[0].isupper() and after.startswith(".")
                    or before.endswith("/")):
                continue
            if _purpose(before, after):
                yield from _pos_address(line, anchor)
                for code in _codes(after):
                    yield Basis(True, code=code)
        # Явные «в томе … указано» и «расчёты основаны на … (том …, стр. …)».
        # Обычный адрес своей правки сам по себе не является заявлением об источнике.
        for m in _TOME.finditer(line):
            before, after = line[max(0, m.start()-220):m.start()], line[m.end():m.end()+115]
            if _requests(before) or _POS.search(before[-40:]) or re.match(r"[\s,()]*ПОС", after, re.I):
                continue
            pages, rest = _pages(after)
            if re.match(r"[\s),]*(?:указан|привед[её]н)\w*\s+(?:исправлен|уточн[её]н|нов(?:ая|ое|ый|ые)|измен[её]н)", rest, re.I):
                continue
            # В конструкции «в томе … и томе … указаны» сказуемое общее,
            # но страницы запрашиваются отдельно для каждой книги.
            following = rest
            while more := re.match(r"\s*\)?\s*(?:и|,)\s*том[ае]?\s+\d+(?:\.\d+)*", following, re.I):
                _, following = _pages(following[more.end():])
            addressed = re.match(r"[\s,)]*(?:указан|привед[её]н|предусмотрен|содержится|отмечен)", following, re.I)
            if ((pages[0] and (_BY_TOME.search(before) or addressed))
                    or addressed and re.search(r"\bв\s*(?:проектной документации\s*\()?$", before, re.I)):
                for page in pages:
                    yield Basis(False, m[1], page)
            elif (re.search(r"\bведомост\w*|проектной документации", before, re.I)
                  and re.search(r"\b(?:основан\w*|указан\w*|даны ссылки|по данным|согласно)\b", before, re.I)):
                yield from _linked_tomes(line[:m.end()+200], m, False)
            elif (re.search(r"\bна основе данных.{0,110}из раздела\s+\d+,\s*$", before, re.I)
                  and re.search(r"\b(?:выполнен|произвед[её]н|провед[её]н)\w*\b", before, re.I)):
                yield Basis(False, m[1])


def _addresses(rows):
    for source in rows if isinstance(rows, (list, tuple)) else ():
        if not isinstance(source, dict):
            continue
        file = str(source.get("file") or "").replace("\\", "/").rsplit("/", 1)[-1]
        loc = str(source.get("loc") or "").strip()
        quote = str(source.get("snippet") or source.get("text") or "").strip()
        if not file or not loc or not quote:
            continue
        code = str(source.get("section") or "").upper()
        pos = (code in ("POS", "ПОС") or (code in ("", "UNKNOWN") and bool(_POS.search(file))))
        if re.search(r"(?<![а-яёa-z])(?:ПМ?ООС|ООС|ИЭИ|ТКР|ППО)(?![а-яёa-z])", file, re.I) and not _POS.search(file):
            pos = False
        found = _PAGE.match(loc)
        pg = found[1] if found else ""
        if source.get("page_number") and str(source["page_number"]) != pg:
            pg = ""
        yield Basis(pos, file_volume_token(file), pg)
        if pos:
            for code in _codes(file + "\n" + quote):
                yield Basis(True, code=code)


def _matches(claim, addresses):
    return any((not claim.pos or ref.pos) and (not claim.tome or ref.tome == claim.tome)
               and (not claim.page or ref.page == claim.page)
               and (not claim.code or ref.code == claim.code) for ref in addresses)


def warnings(answer: dict) -> list[str]:
    """Только адрес в действующем ответе. Отсутствие пометки не подтверждает содержание цитаты."""
    from ..pipeline.block1_answers import _draft_answer
    text = _draft_answer(final_answer_text(answer))
    if not re.search(r"ПОС|проект|том", text, re.I):
        return []
    selected = list(_addresses(answer.get("sources")))
    absent = [c for c in dict.fromkeys(_bases(text)) if not _matches(c, selected)]
    missing = {}
    books = {c.pos for c in absent if c.tome or c.code}
    detailed = {(c.pos, c.tome) for c in absent if c.page}
    retrieved = list(_addresses(answer.get("retrieved_sources"))) if absent else []
    for claim in absent:
        if not claim.page and not claim.code and (
                (claim.pos, claim.tome) in detailed or not claim.tome and claim.pos in books):
            continue
        label = "ПОС" if claim.pos else ""
        if claim.code:
            label = "шифр " + claim.code
        if claim.tome:
            label += (" · " if label else "") + "том " + claim.tome
        pages = missing.setdefault((label, _matches(claim, retrieved)), [])
        if claim.page and claim.page not in pages:
            pages.append(claim.page)
    if not missing:
        return []
    labels = []
    for (label, found), pages in missing.items():
        if pages:
            label += ", стр. " + ", ".join(sorted(pages, key=int))
        if found:
            label += " (есть в результатах поиска)"
        labels.append(label)
    return ["В ответе есть ссылка на " + label +
            ". Среди выбранных источников нет соответствующей выдержки. "
            "Проверьте документ, добавьте нужную цитату или уточните ответ." for label in labels]
