"""Различать срок стройки и её частей, максимум, рабочих и смену на листе ПОС."""
from __future__ import annotations

import re
from collections import defaultdict

from ..data.duration import entries

_NUMBER = r"(?<![\d.,])(\d{1,5}(?:[.,]\d+)?)(?![\d.,]\d)"
_MONTH = r"мес(?:яц(?:а|ев)?)?\b"
_STAFF = r"чел(?:овек[а-я]*)?\b"
_PEOPLE = r"(?:работник\w*|рабоч(?:их|ий|ие|его)|сотрудник\w*)"
_HIT = re.compile(_NUMBER + rf"\s*(?:(?P<month>{_MONTH})|(?P<people>{_STAFF}|{_PEOPLE}\b))", re.I)
_STAFF_LABELS = {
    "смена": r"(?:наиболее |самую |максимально )?(?:многочисленн\w* |загруженн\w* )?смен[аеуы]\b",
    "все работающие": r"(?:количеств\w*|численност\w*|число)\s+(?:всех )?(?:работающих|работников|персонала|строителей|сотрудников)",
    "рабочие": r"\bрабочие\b|(?:численност\w*|количеств\w*|всего|из них)\s+рабочих\b",
    "ИТР": r"\bитр\b",
    "служащие": r"\bслужащие\b",
    "МОП": r"\bмоп\b",
}
_TIME_LABELS = {
    "подготовительный период": r"подготовительн\w* (?:период\w*|этап\w*|работ\w*)",
    "весь срок": r"(?:продолжительност\w*|срок\w*|длительност\w*|общее время|период\w*) "
                  r"(?:всего )?(?:строительств\w*|реализации|(?:производства )?работ\b)|весь комплекс работ",
    "очистное сооружение": r"\bлос\b|очистн\w* сооружени\w*",
    "освещение": r"наружн\w* освещени\w*",
    "резервуар": r"резервуар\w*",
    "участок": r"\bучаст(?:о?к)\w* (?:длиной|протяж[её]нностью)\b",
}
_MONTH_LABEL = re.compile("|".join("("+v+")" for v in _TIME_LABELS.values()), re.I)
_PERSON_LABEL = re.compile("|".join("("+v+")" for v in _STAFF_LABELS.values()), re.I)
_OTHER_PART = re.compile(r"\b(?:улиц\w*|ул\.|пер\.|кабельн\w*|этап\w*|монтаж\w*|участо?к\w*|мост\w*|"
                         r"переустройств\w*|сооружени\w*|ремонт\w*|отдельн\w*|локальн\w*)\b", re.I)
_PC = re.compile(r"\b(?:ПК|пусков\w* комплекс\w*)\s*№?\s*(?:\d+|[IІV]+)\b", re.I)


def _number(raw):
    value = raw.replace(",", ".")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _role(prefix, unit, suffix=""):
    """Ближайшая подпись только в своей части перечисления."""
    time = bool(re.fullmatch(_MONTH, unit, re.I))
    labels, rx = (_TIME_LABELS, _MONTH_LABEL) if time else (_STAFF_LABELS, _PERSON_LABEL)
    before = " ".join(prefix[-250:].rsplit(";", 1)[-1].split())
    recent = before
    for previous in _HIT.finditer(before):
        recent = before[previous.end():]
    if time:
        if re.search(r"включая подготовительн\w* период\w*(?: продолжительностью)? \d+(?:[.,]\d+)? мес\w*\.?,"
                     r" (?:составит|составляет|равен)$", before, re.I):
            return "весь срок"
        if re.search(r"подготовительн\w* период\w* продолжительностью$", recent, re.I):
            return "подготовительный период"
        before = re.sub(r"(?:включая|с уч[её]том)\s+подготовительн\w* период\w*", "", before, flags=re.I)
        facilities = re.search(r"\b(\d+|одного|одной)(?:-?(?:х|ти))? лос\b", recent, re.I)
        if facilities:
            return "очистное сооружение" if facilities[1].lower() in ("1", "одного", "одной") else "несколько ЛОС"
        if re.search(r"всего по (?:ПК|пусков)", recent, re.I):
            return "весь срок"
        if re.search(r"\b(?:включая|в том числе) участок длиной", before, re.I):
            before = re.sub(r",? (?:включая|в том числе) участок длиной[^,;]+", "", before, flags=re.I)
        if re.match(r"\.?\s*(?:для|на)\s+участо?к\w* длиной", suffix, re.I):
            return "участок"
    else:
        if re.match(r"\.?\s*в (?:наиболее )?(?:многочисленную )?смену", suffix, re.I):
            return "смена"
        shift = re.search(r"\bв (?:наиболее )?(?:многочисленную )?смену\b", before, re.I)
        if shift and not _HIT.search(before[shift.end():]):
            return "смена"
        if re.search(r"всего на стройплощадке|всего на строительной площадке", recent, re.I):
            return "все работающие"
    matches = list(rx.finditer(before))
    if matches:
        last = matches[-1]
        role = list(labels)[last.lastindex - 1]
        tail = before[last.end():]
        if _HIT.search(tail):
            if _PC.search(tail) and role in ("все работающие", "весь срок"):
                return role
            return ""
        if role == "весь срок" and (_OTHER_PART.search(tail) or
                                    re.search(r"\b(?:нормативн\w*|для участка)\s*$", before[:last.start()], re.I)):
            return ""
        return role
    if not time and re.fullmatch(r"рабоч(?:их|ий|ие|его)", unit, re.I):
        return "рабочие"
    if not time and _PC.search(before) and re.search(r"мес", before, re.I):
        return "все работающие"
    if time and (_PC.search(before) or re.match(r"[.,]?\s*для\s+(?:ПК|пусков)", suffix, re.I)):
        return "весь срок"
    return ""


def _values(text):
    """Извлекаем число только рядом с подписью строки, включая порядок «мес. | 23,0»."""
    found = defaultdict(set)
    line = " ".join(text.lower().replace("|", " ").split())
    for number, _ in entries(line):
        found["весь срок"].add(_number(number))
    for role, name in {**_STAFF_LABELS, **_TIME_LABELS}.items():
        if role == "весь срок":
            continue
        token = _STAFF if role in _STAFF_LABELS else _MONTH
        for match in re.finditer(name, line):
            after = line[match.end():match.end()+115]
            # В таблицах ПОС бывает процент перед количеством и примечание в скобках.
            after = re.sub(r"\([^()]{0,40}\)", " ", after)
            after = re.sub(r"\d+(?:[.,]\d+)?\s*%", " ", after)
            value = re.match(rf"\s*[:=—–-]?\s*(?:(?:составит|составляет|работают)\s*)?"
                             rf"(?:{token}\.?\s*{_NUMBER}|{_NUMBER}\s*{token})", after)
            if value:
                key = role
                if role in ("все работающие", "рабочие"):
                    prior = line[max(0, match.start()-68):match.start()]
                    shift_after = re.match(r"\.?\s*в (?:наиболее )?(?:многочисленную )?смену\b", after[value.end():])
                    if (re.search(r"\bв (?:наиболее )?(?:многочисленную )?смену\s*$", prior)
                            or (shift_after and not re.match(r"\s*[:—–-]?\s*(?:\d|численност|количество|работа)",
                                                             after[value.end()+shift_after.end():]))):
                        key = "смена"
                found[key].add(_number(value[1] or value[2]))
            if role == "участок":
                final = re.search(rf"≈\s*{_NUMBER}\s*{_MONTH}", after.split("продолжительность")[0])
                if final:
                    found[role].add(_number(final[1]))
    # Итог формулы, а не слагаемые. У календарного плана срок в месяцах
    # может быть дан в скобках при переводе в годы.
    for pattern in (rf"общая продолжительность (?:производства )?работ\s*\([^…]{{0,510}}?"
                    rf"(?:≈|итого)\s*{_NUMBER}\s*{_MONTH}",
                    rf"согласно календарному плану\s*\(\s*{_NUMBER}\s*{_MONTH}"):
        for match in re.finditer(pattern, line):
            found["весь срок"].add(_number(match[1]))
    for m in re.finditer(rf"\d+[- ]?(?:х|ти)? лос\b[^…]{{0,130}}?=\s*{_NUMBER}\s*{_MONTH}", line):
        found["несколько ЛОС"].add(_number(m[1]))
    return found


def _column_values(text, values):
    """Только явные строки с тем же числом граф, что в шапке."""
    header = []
    for line in text.splitlines():
        if "|" not in line:
            header = []
            continue
        cells = [v.strip() for v in line.strip().strip("|").split("|")]
        if not any(re.search(r"\d", v) for v in cells) and any(re.search(r"\b(?:чел|мес)\b", v, re.I) for v in cells):
            header = cells
        elif len(header) == len(cells):
            for i, cell in enumerate(cells):
                if re.fullmatch(_NUMBER, cell):
                    for _, _, _, number, role in claims(cell, label=cells[0], column=header[i]):
                        values[role].add(number)


def _page(src, file, page):
    cache = src.__dict__.setdefault("_construction_values", {})
    if (file, page) not in cache:
        values = _values(src.page_text(file, page))
        for raw in src.pages.get((file, str(page))) or []:
            if "|" in (raw or ""):
                _column_values(raw, values)
        cache[file, page] = values
    return cache[file, page]


def on_page(src, file, page, number, role):
    return number in _page(src, file, page).get(role, ())


def labelled_value(src, file, page, number, family):
    """Для сверки наличия числа с единицей. Принадлежность строке проверяется отдельно."""
    if family not in ("mes", "chel"):
        return False
    return any(number in values for key, values in _page(src, file, page).items()
               if (key in _STAFF_LABELS) == (family == "chel"))


def claims(line, *, label="", column=""):
    if not re.search(r"мес|чел|рабоч|работник|сотрудник", line + column + label, re.I):
        return
    for hit in _HIT.finditer(line):
        prefix = label + " " + column + " " + line[max(0, hit.start()-250):hit.start()]
        unit = hit["month"] or hit["people"]
        role = _role(prefix, unit, line[hit.end():hit.end()+60])
        if role:
            yield hit.start(), hit.end(), hit[0], _number(hit[1]), role
    if (column or label) and re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", line):
        unit = re.search(rf"\b(?:{_MONTH}|{_STAFF})", column+" "+label, re.I)
        role = _role(label+" "+column, unit[0]) if unit else ""
        if role:
            yield 0, len(line), line.strip(), _number(line.strip()), role


def problem(src, refs, number, role, phrase):
    """Сверка с названным листом. Похожее число на соседнем листе не служит основанием."""
    cited = [(src.resolve(f), p) for f, pgs in refs for p in pgs]
    locations = cited if refs else [(f, p) for f, p, _ in src.frags if p]
    notes, linked = [], []
    for f, p in dict.fromkeys(locations):
        if not f or not src.page_text(f, p):
            continue
        values = _page(src, f, p)
        if number in values.get(role, ()):
            if (role == "все работающие" and re.search(r"(?:в|при|период) эксплуатации", phrase, re.I)
                    and re.search(r"(?:пос|организаци\w* строительств)", f, re.I)
                    and not re.search(r"эксплуатаци\w*", src.page_text(f, p), re.I)):
                notes.append(f"стр. {p} относится к строительству, подтвердите численность при эксплуатации")
                continue
            if (role == "весь срок" and src.pk_on and len(src.valid or ()) > 1 and src.pk(f)
                    and re.search(r"(?:всего объекта|объекта в целом|по объекту в целом)", phrase, re.I)):
                notes.append(f"стр. {p} относится к ПК {src.pk(f)}, проверьте срок всего объекта")
                continue
            return ""
        actual = [r for r, nums in values.items() if number in nums and
                  (r in _STAFF_LABELS) == (role in _STAFF_LABELS)]
        if actual:
            linked.append(f"на стр. {p} это «{actual[0]}», проверьте показатель «{role}»")
        elif role in values:
            notes.append(f"на стр. {p} у показателя «{role}» другое значение")
        elif refs and role == "весь срок" and (
                re.search(r"участк\w* длиной|строительства (?:ул\.|улиц|одного)",src.page_text(f,p),re.I)
                or re.search(r"(?:месяц\w*|мес\.?)\s*для ПК", phrase, re.I)):
            notes.append(f"стр. {p} не подтверждает срок строительства, сверьте итог по ПОС")
        elif refs and not values and re.search(r"пос|организаци\w* строительств", f, re.I):
            notes.append(f"на стр. {p} не подтверждён показатель «{role}», сверьте ссылку")
        elif refs and role in _STAFF_LABELS and not any(k in _STAFF_LABELS for k in values):
            notes.append(f"на стр. {p} не найдена строка «{role}», сверьте численность")
    return (linked or notes or [""])[0]
