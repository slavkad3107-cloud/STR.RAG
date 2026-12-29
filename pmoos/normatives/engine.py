"""Движок контроля актуальности нормативных ссылок (требование ревью-ИИ).

Берёт реестр из data/normatives.yaml (+ опционально пользовательский YAML в
каталоге данных), находит в тексте ссылки на СП/ГОСТ/СанПиН/ГН/ОНД/приказы/ПП
и помечает отменённые/заменённые. Дополнительно пользователь может расширять
реестр под свою практику.
"""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..paths import data_root

_APP_YAML = Path(__file__).resolve().parents[2] / "data" / "normatives.yaml"

# Стандарты, акты и законы имеют разное строение номера. Дату перед номером
# не принимаем за сам номер. Границы исключают совпадения с частью шифра.
_DASH = r"[-‐‑–—]"
_DATE = r"(?:\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+[а-яё]{3,9}\s+\d{4})"
_DATE_PART = rf"\s+от\s+{_DATE}(?:\s+г(?:ода|\.)?)?"
_ACT_DATE = re.compile(_DATE_PART, re.I)
_NUM_PREFIX = r"(?:№|N(?:o|°)?)\s*"
_GOV = r"(?:правительства\s+(?:РФ|Российской\s+Федерации))"
_MINISTRY = r"(?:мин[а-яё]{2,30}|рос[а-яё]{2,30}|госкомэкологии|МЧС)"
_ACT = (rf"(?:приказ(?:а|ом|у|е)?\s+{_MINISTRY}(?:\s+(?:России|РФ))?|"
        rf"(?:постановлени|распоряжени)(?:е|я|ем|ю|и)\s+{_GOV}|ПП\s*РФ|закон(?:а|ом|у|е)?\s+РФ)")
_LAW_NUM = rf"\d+\s*{_DASH}\s*ФЗ"
_REF_RE = re.compile(
    r"(?<![\w-])(?:"
    r"(?:СП|СНиП|СН|ГОСТ(?:\s?Р)?|СанПиН|ГН|МУ|МР|РД|ВСН|ОНД|ОДМ|ОДН)"
    rf"\s*{_DASH}?\s*(?:{_NUM_PREFIX})?\d+(?:[./‐‑–—-]\d+)*(?:[/‐‑–—-][а-яёa-z][а-яёa-z0-9]*)?"
    rf"|{_ACT}(?:{_DATE_PART})?\s*(?:{_NUM_PREFIX})?\d+(?:[./‐‑–—-][а-яё0-9]+)*(?:{_DATE_PART})?"
    rf"|(?:водный|земельный|градостроительный|лесной)\s+кодекс\s+РФ\s*\({_LAW_NUM}\)"
    rf"|(?:(?:федеральн(?:ый|ого|ому|ым|ом)\s+закон(?:а|ом|у|е)?|ФЗ)(?:{_DATE_PART})?\s*)?"
    rf'(?:{_NUM_PREFIX})?{_LAW_NUM}(?:{_DATE_PART})?(?:\s*[«"]([^»"\n]{{2,300}})[»"])?'
    r")(?!\w|[./‐‑–—-]\d)", re.I)
_MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()


def _act_date(ref: str) -> str:
    m = _ACT_DATE.search(ref)
    if not m:
        return ""
    date = re.search(_DATE, m.group(), re.I).group().lower()
    day, month, year = re.split(r"[.\s]+", date)
    if month in _MONTHS:
        month = str(_MONTHS.index(month) + 1)
    return f"{day.zfill(2)}.{month.zfill(2)}.{year}"


@lru_cache(maxsize=1)
def _method_names() -> re.Pattern:
    """Названия методик без шифра берём из реестра, а не угадываем по одному году."""
    names = [str(it["id"]) for it in _registry().values()
             if re.match(r"(?:метод|расч[её]тн)", str(it.get("id") or ""), re.I)]
    variants = [r"\s+".join(map(re.escape, name.split())) for name in sorted(names, key=len, reverse=True)]
    return re.compile(r"(?<!\w)(?:" + "|".join(variants) + r")(?!\w)" if variants else r"(?!)", re.I)


def _user_yaml() -> Path:
    return data_root() / "normatives_user.yaml"


@lru_cache(maxsize=1)
def _registry() -> dict[str, dict]:
    import yaml
    reg: dict[str, dict] = {}
    for path in (_APP_YAML, _user_yaml()):
        if path and path.exists():
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except Exception:
                continue
            for item in data.get("normatives", []):
                key = _key(item.get("id", ""))
                if key:
                    reg[key] = item
    return reg


def _key(s: str) -> str:
    return re.sub(r"\s+", "", (s or "").lower()).replace("№", "")


_DOC_ALIASES = (
    (r"^(?:постановлени\w*правительств\w*(?:рф|российскойфедерации)?|ппрф|пп)$", "пп"),
    (r"^(?:распоряжени\w*правительств\w*(?:рф|российскойфедерации)?|рпрф)$", "распоряжение"),
    # приказы — с ведомством: «приказ Минприроды № 74» и «приказ Минсельхоза № 74» — разные документы
    (r"^закон(?:а|ом|у|е)?рф$", "законрф"),
    (r"^(?:федеральн(?:ый|ого|ому|ым|ом)закон(?:а|ом|у|е)?|фз)$", "фз"),
)
# обозначения, у которых хвост «-85», «.2020» — год редакции, а не часть номера
_EDITION_DOCS = ("сп", "гост", "гостр", "санпин", "гн", "снип", "сн", "рд", "всн", "онд", "му", "мр", "одм", "одн")


def _canon(ref: str) -> tuple[str, str, str]:
    """(тип, номер без редакции, редакция): «СП 131.13330.2020» → ('сп', '131.13330', '2020');
    «ГОСТ 17.4.3.04-85» → ('гост', '17.4.3.04', '85'); «ПП РФ № 87» и «Постановление Правительства
    РФ № 87» → ('пп', '87', ''); «№ 2409-р» → тип по слову перед номером."""
    clean = re.sub(r"(?<!\w)N(?:o|°)?\s*(?=\d)", "", _ACT_DATE.sub("", ref or ""), flags=re.I)
    k = re.sub(r"[\s№«»\"]+", "", clean.lower().replace("ё", "е")).rstrip("*.,;:)")
    m = re.match(r"^(\D*?)(\d.*)$", k)
    if not m:
        return k, "", ""
    doc, num = m.group(1).strip("-–."), m.group(2)
    for rx, name in _DOC_ALIASES:
        if re.match(rx, doc):
            doc = name
            break
    agency = re.fullmatch(r"приказ(?:а|ом|у|е)?(" + _MINISTRY + r")", re.sub(r"(?:россии|рф)$", "", doc))
    if agency:
        doc = "приказ " + agency.group(1)
    num = re.sub(_DASH, "-", num)
    if not doc and num.endswith("-фз"):
        doc = "фз"
    year = ""
    if doc in _EDITION_DOCS:
        m2 = re.match(r"^(.*\d)[\-.](\d{2}|\d{4})$", num)
        if m2:
            num, year = m2.group(1), m2.group(2)
    return doc, num, year


@lru_cache(maxsize=1)
def _canon_index() -> dict[tuple[str, str, str], dict]:
    return {_canon(str(it.get("id") or "")): it for it in _registry().values() if it.get("id")}


def find_references(text: str) -> list[str]:
    """Возвращает уникальные обозначения нормативов, найденные в тексте."""
    refs = []
    seen = set()
    text = text or ""
    matches = list(_REF_RE.finditer(text))
    if re.search(r"\b(?:метод|расч[её]тн)", text, re.I):
        matches.extend(_method_names().finditer(text))
        matches.sort(key=lambda m: m.start())
    for m in matches:
        ref = re.sub(r"\s+", " ", m.group(0)).strip()
        k = _key(ref)
        if k not in seen:
            seen.add(k)
            refs.append(ref)
    return refs


def check_text(text: str) -> dict[str, Any]:
    """Сверяет ссылки в тексте с реестром.

    Возвращает:
      found: все найденные ссылки,
      problems: список проблем (отменён/заменён) с рекомендацией,
      unknown: ссылки, которых нет в реестре (нужно проверить вручную).
    """
    reg = _registry()
    idx = _canon_index()
    found = find_references(text)
    problems, unknown, matched = [], [], {}
    for ref in found:
        k = _key(ref)
        # точное совпадение (с учётом формы записи: «ПП РФ № 87» = «Постановление Правительства РФ № 87»);
        # иначе — тот же тип и ТОТ ЖЕ номер, другая редакция (год). Совпадение «по началу номера» убрано
        # (проверка справочника 06.11: «ПП РФ № 878» срабатывало на каждое «ПП РФ № 87», ГОСТ 2.104 — на 2.105)
        name = re.search(r'[«"]([^»"]+)[»"]$', ref)
        doc, base, year = _canon(ref[:name.start()] if name else ref)
        item = reg.get(k) or idx.get((doc, base, year))
        date = _act_date(ref)
        if doc == "фз":
            # У законов от 24.04.1995 и 30.03.1999 один номер. В т.ч. для
            # пользовательского реестра проверяем все совпадения, а не первое.
            variants = [v for (d, b, _), v in idx.items()
                        if (d == doc or d.endswith("кодексрф(")) and b.partition("-фз")[0] + "-фз" == base]
            if date:
                variants = [v for v in variants if str(v.get("date")) == date]
            if name:
                title = _key(name.group(1)).replace("ё", "е")
                variants = [v for v in variants if _key(v.get("title", "")).replace("ё", "е") == title]
            if not variants:
                unknown.append(ref)
                continue
            if len(variants) > 1:
                dates = ", ".join(str(v.get("date") or v["id"]) for v in variants)
                problems.append({"ref": ref, "status": "ambiguous", "replaced_by": "",
                                 "recommendation": f"Уточните дату или название закона «{ref}». Варианты в реестре — {dates}."})
                continue
            item = variants[0]
        if date and item and str(item.get("date") or "") != date:
            unknown.append(ref)
            continue
        edition_mismatch = ""
        if item is None and base:
            same = [rv for (d_, b_, y_), rv in idx.items() if d_ == doc and b_ == base]
            if same:
                item = same[0]
                # СОВПАЛ ТОЛЬКО НОМЕР, а редакция другая: раньше это молча
                # подменялось реестровой записью и Блок 2 рапортовал «всё в
                # порядке» на несуществующую редакцию (находка аудита) —
                # ровно то замечание, которое экспертиза снимает первым.
                edition_mismatch = str(item.get("id") or "")
        if item is not None and edition_mismatch:
            problems.append({
                "ref": ref,
                "status": "edition_mismatch",
                "replaced_by": "",
                "recommendation": (
                    f"Проверьте редакцию: в реестре значится «{edition_mismatch}», "
                    f"а в тексте указано «{ref}». Такой редакции может не "
                    f"существовать — сверьте по официальному источнику."),
            })
            continue
        if item is None:
            unknown.append(ref)
            continue
        matched[ref] = item["id"]
        status = (item.get("status") or "actual").lower()
        if status in ("cancelled", "replaced"):
            problems.append({
                "ref": ref,
                "status": status,
                "replaced_by": item.get("replaced_by", ""),
                "title": item.get("title", ""),
                "note": item.get("note", ""),
                "recommendation": (
                    f"Документ '{item.get('id', ref)}' {('ОТМЕНЁН' if status=='cancelled' else 'ЗАМЕНЁН')}. "
                    + (f"Использовать: {item.get('replaced_by')}." if item.get("replaced_by") else "Уточнить действующую редакцию.")
                ),
            })
    return {"found": found, "matched": matched, "problems": problems, "unknown": unknown,
            "ok": not problems and not unknown}


def registry_size() -> int:
    return len(_registry())


def answer_text(answer: dict) -> str:
    """Ответ и предлагаемые тексты по томам. Цитату «было» не проверяем как новую редакцию."""
    from ..answer_fields import answer_value
    parts = [answer_value(answer),
             answer.get("correction"), answer.get("edit_shall")]
    edits = answer.get("volume_edits")
    if isinstance(edits, dict):
        parts.extend(edit.get("edit_shall") for edit in edits.values() if isinstance(edit, dict))
    # Разделитель исключает склейку неполных ссылок соседних полей.
    return "\n—\n".join(str(p) for p in parts if p)
