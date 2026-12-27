"""Предложение для ручного задания Word по явной ссылке эксперта на таблицы.

Сопоставление опирается на текст задания и рабочую редакцию тома. Менять
числа в самих таблицах или подтверждать расчёт это правило не может.
"""
from __future__ import annotations

import re

from ..pipeline.volnum import file_volume_token, standalone_numbers, volume_numbers

_NUM = r"[1-9]\d{0,3}(?:\.[1-9]\d{0,3}){1,4}"
_SEP = r"[-‐‑‒–—−\u00ad]"
_REF = re.compile(rf"(?<!\w)в\s+таблиц(?:е|ах)\s+({_NUM})\s*{_SEP}\s*({_NUM})(?=\s*\.?\s*$)", re.I)
_TAG = re.compile(rf"\b(?:табл\.|таблиц(?:а|ы|ах|е)?)\s*№?\s*({_NUM})(?!\w|\.\d)", re.I)
_CAP = re.compile(rf"^таблица\s+№?\s*({_NUM})(?!\w|\.\d)\.?(?:\s+(.+))?$", re.I)
_OTHER = re.compile(r"\b(?:СП|СанПиН|ГОСТ|СНиП|ПНД|РД|МУК|МУ|СТО|ISO|приложени[еяию])\b", re.I)
_SUBJECT = re.compile(r"\bодновременн\w*\s+работ\w*\s+(?:строительн\w*\s+)?техник\w*", re.I)
_TITLE = re.compile(r"^результаты расч[её]тов уровня шума одновременной работы при выполнении (.+)", re.I)
_POINT = re.compile(rf"\b(?:п\.|пункт[ае]?)\s*({_NUM})(?!\w|\.\d)", re.I)
_SHEET = re.compile(r"\b(?:лист[ае]?|л\.)\s*№?\s*(\d{1,5})(?!\w)", re.I)
_HEADING = re.compile(r"^(?:(?:глава|раздел)\s+)?(\d+(?:\.\d+)*)\.?\s+[а-яё]", re.I)
_FOREIGN = re.compile(r"\b(?:том(?:[аеу]|ов|ы)?\s*№?\s*\d+|друг\w+\s+объект\w*|внешн\w+\s+издани\w*|"
                      r"(?:глава|раздел)\s+\d|цитат\w*|выдержк\w*)\b", re.I)
_LIMIT = re.compile(
    r"\b(?:не\s+(?:прав\w*|внос\w*|меня\w*|измен\w*|исправ\w*|уточн\w*|треб\w*|"
    r"коррект\w*|замен\w*|трог\w*|нужн\w*)|кроме|исключ\w*|запрещ\w*|остав\w*|"
    r"нумерац\w+\s+таблиц\w*\s+(?:верн\w*|правильн\w*)|"
    r"без\s+(?:изменений|правок)|ПК|пусков\w*)\b", re.I)


def requested(remark: str, volume: str) -> list[str]:
    """Только явно перечисленные подряд в замечании номера одного тома."""
    if not (isinstance(remark, str) and _SUBJECT.search(remark) and re.search(r"\bнумерац\w*\s+таблиц", remark, re.I)):
        return []
    token = file_volume_token(volume)
    if (not token or volume_numbers(remark) != [token] or standalone_numbers(remark) != [token]
            or _OTHER.search(remark) or _LIMIT.search(remark)):
        return []
    tag = re.compile(r"\bтом\s*№?\s*" + re.escape(token) + r"(?=\s|[,;:()]|\.($|\s)|$)", re.I)
    if not tag.search(remark) or _FOREIGN.search(tag.sub("", remark)) or re.search(re.escape(token) + r"\s*/", remark):
        return []
    name = re.sub(r"[_-]", " ", volume.rsplit(".", 1)[0])
    if (len(re.findall(r"\bтом\w*\s*№?\s*\d", name, re.I)) != 1 or not tag.search(name)
            or re.findall(_NUM, name) != [token] or re.search(r"\b(?:ПК|пусков\w*)\b", name, re.I)):
        return []
    labels = list(_TAG.finditer(remark))
    if not 2 <= len(labels) <= 12:
        return []
    if any(not re.fullmatch(r"\s*(?:[,;]|и)\s*", remark[a.end():b.start()], re.I)
           for a, b in zip(labels, labels[1:])):
        return []
    if re.match(rf"\s*(?:{_SEP}|[,;]\s*\d|\bи\s+\d)", remark[labels[-1].end():]):
        return []
    prefix, _, start = labels[0][1].rpartition(".")
    numbers = [m[1] for m in labels]
    if numbers != [f"{prefix}.{int(start)+i}" for i in range(len(numbers))]:
        return []
    points = _POINT.findall(remark)
    if len(points) > 1 or (points and points[0].split(".")[0] != prefix.split(".")[0]):
        return []
    if (re.search(r"\b(?:лист\w*|л\.)\s*№?\s*\d+\s*(?:[-–—/]|[,;]\s*\d|и\s+\d)", remark, re.I)
            or re.search(r"\b(?:лист\w*|л\.)\s*\d", remark, re.I) and not _SHEET.search(remark)):
        return []
    # Не потерять уточнения вроде «3.10, 3.11 и табл. 3.12».
    if re.findall(rf"(?<!\d){_NUM}(?!\d|\.\d)", remark) != [token, *points, *numbers]:
        return []
    return numbers


def _join(*parts):
    # Склеиваем только перенос внутри слова, сохраняя знак между номерами.
    return " ".join(re.sub(r"(?<=[а-яё])-\s+(?=[а-яё])", "", " ".join(parts), flags=re.I).split())


def _caption(blocks, index, m):
    title = m[2] or ""
    if not title and index + 1 < len(blocks):
        index += 1
        title = blocks[index].text.strip()
    if title.endswith("-") and index + 1 < len(blocks):
        title = _join(title, blocks[index + 1].text)
    return _join(title)


def _address(blocks, index, pages, remark):
    """Лист из штампа и номер страницы в преобразованной копии — разные адреса."""
    location = {}
    if pages and [n for _, n in pages] != list(range(1, len(pages)+1)):
        return None
    points = _POINT.findall(remark)
    if points:
        for j in range(index - 1, -1, -1):
            m = _HEADING.match(blocks[j].text.strip())
            if m and m[1].count(".") > points[0].count(".") and not m[1].startswith(points[0]+"."):
                return None
            if m and m[1].count(".") <= points[0].count("."):
                if m[1] != points[0] or blocks[j].unsafe or "..." in blocks[j].text:
                    return None
                location["point"] = m[1]
                break
        else:
            return None
    sheets = _SHEET.findall(remark)
    if sheets:
        start = next((k for k, _ in reversed(pages) if k < index), None)
        if start is None or len(sheets) != 1:
            return None
        stamp = blocks[start:min(start+10, index)]
        if any(b.unsafe for b in stamp):
            return None
        found = [b.text.strip() for a, b in zip(stamp, stamp[1:]) if a.text.strip().casefold() == "лист"]
        if found != sheets:
            return None
        location["sheet"] = int(sheets[0])
    return location


def suggest(blocks, numbers: list[str], remark="") -> dict | None:
    if not numbers:
        return None
    prefix, _, first = numbers[0].rpartition(".")
    following = f"{prefix}.{int(first)+len(numbers)}"
    captions = []
    matches = []
    page = 0
    pages = []
    competing = re.compile(rf"\bтабл(?:\.|иц\w*)\s*№?\s*{re.escape(numbers[0])}\s*{_SEP}\s*{_NUM}", re.I)
    similar = re.compile(r"^таблица\s+№?\s*(?:" + "|".join(map(re.escape, numbers)) + r")(?!\d)", re.I)
    count = 0
    for i, block in enumerate(blocks):
        text = block.text.strip()
        if m := re.fullmatch(r"стр\.\s+([1-9]\d{0,4})", text, re.I):
            page = int(m[1])
            pages.append((i, page))
        count += len(competing.findall(text))
        if m := _CAP.fullmatch(text):
            captions.append((i, m, page))
        elif similar.match(text):
            return None
        if m := _REF.search(block.text):
            if m[1] == numbers[0]:
                matches.append((i, m, page))
    if len(matches) != 1 or count != 1:
        return None
    i, ref, page = matches[0]
    location = _address(blocks, i, pages, remark)
    if location is None:
        return None
    chapter, _, last = ref[2].rpartition(".")
    # В прежних ручных правках меняли только цифры. Если диапазон уже
    # правильный, проверяем число существительного и не трогаем верную форму.
    singular = ref[2] == numbers[-1] and re.match(r"в\s+таблице\s", ref[0], re.I)
    if prefix != chapter or (int(last) >= int(first) and not singular):
        return None
    before = blocks[i].text
    line = before[:ref.start()]
    start = i if _SUBJECT.search(line) else i-1
    if start < 0:
        return None
    intro = _join(blocks[start].text if start < i else "", line)
    previous = next((b.text.strip() for b in reversed(blocks[max(0, start-8):start]) if b.text.strip()), "")
    if (len(before) > 32000 or any(ord(c) < 32 for c in before)
            or _OTHER.search(previous) or _FOREIGN.search(previous)
            or previous.endswith(":") or re.match(r"^(?:\d+[.]?\s+[А-ЯЁ]|Таблица\b)", previous, re.I)
            or not re.fullmatch(r"(?:\d+[).]\s*)?" + _SUBJECT.pattern +
                                r"\.\s+результаты (?:вычислений|расч[её]тов) представлены", intro, re.I)):
        return None
    wanted = [*numbers, following]
    group = [(k, m, p) for k, m, p in captions if m[1] in wanted]
    if [m[1] for _, m, _ in group] != wanted or group[0][0] != i + 1:
        return None
    end = group[-1][0]
    if end - i > 200 * len(numbers) or [c for c in captions if i < c[0] <= end] != group:
        return None
    if any(b.unsafe for b in blocks[start:end+3]) or not re.fullmatch(r"Абзац \d+", blocks[i].place):
        return None
    for k in range(i+1, end):
        text = blocks[k].text.strip()
        if _HEADING.match(text) or _FOREIGN.search(text) or (
                re.match(r"^таблица\b", text, re.I) and not _CAP.fullmatch(text)):
            return None
    if any(not re.fullmatch(r"Абзац \d+", blocks[k].place) for k, _, _ in group):
        return None
    # За последней таблицей нужен явный переход к другой теме.
    evidence = []
    for k, m, p in group:
        title = _caption(blocks, k, m)
        if (len(title) > 280 or _OTHER.search(title) or _FOREIGN.search(title) or re.search(r"[?�]|\.\.\.", title)
                or not re.search(r"[а-яё]{3,}\s+[а-яё]{3,}", title, re.I)):
            return None
        if k != end:
            match = _TITLE.fullmatch(title)
            if not match or not re.fullmatch(r"[а-яё][а-яё -]{2,}[а-яё]\.?", match[1], re.I):
                return None
        else:
            edge = _join(*(b.text for b in blocks[max(group[-2][0]+1, end-4):end]))
            if (re.search(r"одновременн\w*\s+работ|^результаты расч[её]тов уровня шума", title, re.I)
                    or _OTHER.search(blocks[end-1].text.split(title)[0])
                    or title.casefold() not in edge.casefold()
                    or not re.search(r"\bпредставлены в таблице\s+" + re.escape(following) + r"\.?$", edge, re.I)):
                return None
        evidence.append(dict(number=m[1], title=title, place=blocks[k].place, page=p))
    if len({c["title"].casefold() for c in evidence[:-1]}) != len(numbers):
        return None
    replacement = f"в таблицах {numbers[0]}–{numbers[-1]}"
    return dict(index=i, place=blocks[i].place, page=page, text=before, **location,
                phrase=ref[0], replacement=replacement,
                after=before[:ref.start()] + replacement + before[ref.end():],
                captions=evidence[:-1], following=evidence[-1])
