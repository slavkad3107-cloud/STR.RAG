"""Что именно удостоверяет заголовок исходной таблицы платы в извлечённом тексте."""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict

from . import fee_review

# Сохраняются исходные годы, без выбора новой ставки или коэффициента.
_LAYOUT = re.compile(
    r"(?:N|№)(?:\s*п\.?\s*/?\s*п\.?)?\s+Наименование\s+отходов\s+"
    r"Класс\s+опасности\s+(?:Количество|Масса)"
    r"(?:\s+образующихся отходов(?: по классам опасности)?)?\s*[,.:]?\s*"
    r"т\s*/\s*период\.?(?:\s*\(М[iі]отх\.\))?\s+"
    r"(?P<label>ставка|размер) платы\s*[,.:]?\s*руб\.?\s*/\s*т"
    r"(?:\s+(?:на\s+)?(?P<rate>[12]\d{3})\s*(?:гг?|года?)\.?)?"
    r"(?:\s*\(Н[iі]бл отх\.\))?\s+(?:(?:доп\.?|дополнительный)\s+)?коэффициент"
    r"(?:\s+(?:на\s+)?(?P<factor>[12]\d{3})\s*(?:гг?|года?)\.?)?\s+"
    r"(?:платежи|плата)(?: за размещение(?: отходов(?: в пределах установленных нормативов)?)?)?"
    r"\s*[,.:]?\s*руб\.?\s*/\s*период\.?", re.I)
_KEY = re.compile(r"(?:N|№)(?:\s*п\.?\s*/?\s*п\.?)?(?=$|\s*Наименовани)", re.I)
_COMPLEX = r"(?:пусков\w*\s+комплекс\w*|ПК)"
_ORDINALS = {"перв": 1, "втор": 2, "трет": 3, "четв[её]рт": 4, "пят": 5, "шест": 6,
             "седьм": 7, "восьм": 8, "девят": 9, "десят": 10}
_NUMBER = rf"(?:[IVX]+|\d{{1,3}}|(?:{'|'.join(_ORDINALS)})\w*)"
_ORDINAL = rf"{_NUMBER}(?:[-‑–‐]?(?:й|го|ый|ий|ого))?"
_SERIES = rf"{_ORDINAL}(?:\s*(?:[,;/–—-]|\bи\b|\bили\b|\bлибо\b)\s*(?:No\s*)?{_ORDINAL})*"
_PK = re.compile(
    rf"(?<![\w+])(?:({_SERIES})\s+{_COMPLEX}\b"
    rf"|{_COMPLEX}\s*(?:[-‑–—]|No)?\s*({_SERIES})(?!\w|\s*\+))", re.I)
_CHAINAGE = re.compile(r"\bПК\s*\d+\s*\+\s*\d+(?:[,.]\d+)?", re.I)
_OTHER = re.compile(r"за исключением|кроме|не (?:относящ|являющ)", re.I)


def begins(line):
    return bool(_KEY.match(line))


def describe(header, caption):
    header = " ".join(header.split())
    m = _LAYOUT.fullmatch(header)
    return dict(caption=caption, header=header, rate_year=m["rate"] if m else None,
                factor_year=m["factor"] if m else None, units_read=bool(m),
                label=m["label"].casefold() if m else None)


def same_header(meta, repeated):
    """Пробелы и переносы могут отличаться. Графы, единицы и оба года обязательны к сверке."""
    other = describe(repeated, "")
    return other["units_read"] and all(other[key] == meta[key] for key in ("rate_year", "factor_year", "label"))


def _pk(value):
    if value.isdigit():
        return str(int(value))
    for stem, number in _ORDINALS.items():
        if re.match(stem, value, re.I):
            return str(number)
    digits = {"I": 1, "V": 5, "X": 10}
    values = [digits.get(i, 0) for i in value.upper()]
    return str(sum(-v if v < following else v for v, following in zip(values, values[1:] + [0])))


def _caption_title(caption):
    """Пикеты ПК 10+00 не являются номерами комплексов."""
    text = unicodedata.normalize("NFKC", caption).translate(str.maketrans("Іі", "Ii"))
    text = re.sub(r"(?<!\w)п\s*\.\s*к\.?(?![а-яё])", "ПК ", text, flags=re.I)
    text = re.sub(r"\bпуск\.\s*компл\.", "пусковой комплекс", text, flags=re.I)
    return _CHAINAGE.sub("…", text)


def caption_complexes(caption):
    title = _caption_title(caption)
    return {_pk(n) for a, b in _PK.findall(title) for n in re.findall(_NUMBER, a or b, re.I)}


def single_complex(caption, expected):
    """Связь двух таблиц допускается только при полностью разобранном обозначении ПК."""
    title = _caption_title(caption).strip().rstrip(".").strip()
    tail = re.search(r"\(([^()]*)\)$", title)
    if tail:
        # Не отбрасываем ещё одно обозначение в основной части заголовка.
        if re.search(r"\b(?:пуск\w*|ПК)(?![а-яё])", title[:tail.start()], re.I):
            return False
        title = tail[1].strip()
    title = re.sub(r"\s*[–—-]\s*…\s*[–—-]\s*…$", "", title)
    match = _PK.fullmatch(title)
    if not match:
        return False
    values = re.findall(_NUMBER, match[1] or match[2], re.I)
    if len(values) != 1:
        return False
    value = values[0]
    if re.fullmatch(r"[IVX]+", value, re.I) and not re.fullmatch(r"X{0,3}(?:IX|IV|V?I{0,3})", value, re.I):
        return False
    return _pk(value) == expected


def problem(t, periods):
    """Только для распознанной исходной таблицы. Отдельная арифметика не удостоверяет графы."""
    meta = t["fee_source"]
    if not meta["units_read"]:
        return "в шапке не подтверждены порядок граф или единицы массы, ставки и платы"
    if meta.get("conflict"):
        return meta["conflict"]
    cap = meta["caption"]
    complexes = caption_complexes(cap)
    if str(t.get("pk", "")).isdigit() and complexes - {str(t["pk"])}:
        return "пусковой комплекс в названии таблицы отличается от выбранного"
    if re.search(r"строительств|реконструкц", cap, re.I) and not re.search(r"эксплуатац", cap, re.I):
        if any(p != periods[0] for p in (i["period"] for i in t["items"] if i["type"] == "row")):
            return "период строк не совпадает с периодом строительства в названии"
    elif re.search(r"эксплуатац", cap, re.I) and not re.search(r"строительств|реконструкц", cap, re.I):
        if any(p != periods[1] for p in (i["period"] for i in t["items"] if i["type"] == "row")):
            return "период строк не совпадает с эксплуатацией в названии"
    groups = defaultdict(list)
    for it in t["items"]:
        groups[it.get("period")].append(it)
    for period, items in groups.items():
        if period not in periods:
            return "не подтверждён период строк или итога"
        if reason := _group_problem(items):
            return reason
    return ""


def _group_problem(items):
    section = None
    closed = False
    subtotal = False
    whole = False
    rows = 0
    for it in items:
        kind = it["type"]
        if whole:
            return "после итога за период есть ещё строки или повторный итог"
        if kind == "section":
            if section is not None and not rows:
                return "между заголовками групп нет строк"
            section = it["text"]
            closed = False
            rows = 0
        elif kind == "row":
            if it.get("class") not in {"1", "2", "3", "4", "5"}:
                return f"в строке № {it['no']} не подтверждён класс опасности"
            if closed:
                return f"перед строкой № {it['no']} нет заголовка следующей группы"
            rows += 1
        elif kind == "total":
            label = it["label"]
            if fee_review._PERIOD.search(label):
                whole = True
                continue
            if closed or not rows:
                return "повторный промежуточный итог без строк"
            if section and fee_review._TKO.search(label) and fee_review._tko(label) != fee_review._tko(section):
                return "подпись промежуточного итога не соответствует группе отходов"
            if section and _OTHER.search(label) and not _OTHER.search(section):
                return "у группы за исключением ТКО нет соответствующей подписи"
            closed = subtotal = True
    if subtotal and not whole:
        return "найден промежуточный итог, но не подтверждён итог за период"
    if section and not rows:
        return "не найдены строки последней группы"
    return ""


def annotations(t):
    """Различающиеся множители — повод проверить строки по листу, но не менять числа."""
    groups = defaultdict(dict)
    for item in t["items"]:
        if item["type"] != "row" or len(item["vals"]) != 4:
            continue
        rate, factor = map(fee_review._value, item["vals"][1:3])
        if rate is None or factor is None:
            continue
        for field, value in (("ставки", rate), ("коэффициенты", factor)):
            k = item.get("period"), item["class"] if field == "ставки" else "", field
            groups[k].setdefault(value, item)
    for (period, klass, field), values in groups.items():
        if len(values) > 1:
            items = list(values.values())
            numbers = ", ".join(str(it["no"]) for it in items)
            group = f"для класса {klass}" if klass else "в пределах одного периода"
            yield dict(kind="variation", page=items[1].get("page"), row=str(items[1]["no"]), period=period,
                       message=f"{group} различаются {field} (строки {numbers})")
    meta = t["fee_source"]
    for key in ("rate_year", "factor_year"):
        if meta.get(key) and not meta[key].startswith(("19", "20")):
            yield dict(kind="year", page=t.get("page"), row="", period=t.get("period_key"),
                       message=f"сверьте необычный год в шапке ({meta[key]}) с оригиналом")


def description(t):
    meta = t.get("fee_source")
    if not meta or not meta["units_read"]:
        return ""

    def year(key):
        return f"{meta[key]} год" if meta.get(key) else "год не указан"

    return (f"По шапке таблицы {t.get('table_no') or 'тома'} · ставка — {year('rate_year')} "
            f"· коэффициент — {year('factor_year')}. Применимость к расчётному периоду требует проверки.")
