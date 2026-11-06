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

# Регэксп для извлечения нормативных обозначений из текста.
# Между обозначением и номером допускаем пробел/дефис/тире (ОНД-86, СП 47…).
_REF_RE = re.compile(
    r"(?P<doc>СП|СНиП|ГОСТ(?:\s?Р)?|СанПиН|ГН|МУ|МР|РД|ВСН|ОНД|"
    r"приказ\w*\s+минприроды\w*\s+росси\w*|постановлени\w*\s+правительства\w*\s+рф|ПП\s*РФ)"
    r"[\s\-–]*(?P<num>№?\s?\d[\d\.\-/А-Яа-я]*)",
    re.IGNORECASE,
)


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
    (r"^приказ\w*минприроды\w*", "приказ минприроды"),
)
# обозначения, у которых хвост «-85», «.2020» — год редакции, а не часть номера
_EDITION_DOCS = ("сп", "гост", "гостр", "санпин", "гн", "снип", "сн", "рд", "всн", "онд", "му", "мр", "одм")


def _canon(ref: str) -> tuple[str, str, str]:
    """(тип, номер без редакции, редакция): «СП 131.13330.2020» → ('сп', '131.13330', '2020');
    «ГОСТ 17.4.3.04-85» → ('гост', '17.4.3.04', '85'); «ПП РФ № 87» и «Постановление Правительства
    РФ № 87» → ('пп', '87', ''); «№ 2409-р» → тип по слову перед номером."""
    k = re.sub(r"[\s№«»\"]+", "", (ref or "").lower().replace("ё", "е")).rstrip("*.,;:)")
    m = re.match(r"^(\D*?)(\d.*)$", k)
    if not m:
        return k, "", ""
    doc, num = m.group(1).strip("-–."), m.group(2)
    for rx, name in _DOC_ALIASES:
        if re.match(rx, doc):
            doc = name
            break
    num = re.sub(r"[–—‑]", "-", num)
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
    for m in _REF_RE.finditer(text or ""):
        ref = re.sub(r"\s+", " ", m.group(0)).strip().rstrip(".,;:)")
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
    problems, unknown = [], []
    for ref in found:
        k = _key(ref)
        # точное совпадение (с учётом формы записи: «ПП РФ № 87» = «Постановление Правительства РФ № 87»);
        # иначе — тот же тип и ТОТ ЖЕ номер, другая редакция (год). Совпадение «по началу номера» убрано
        # (проверка справочника 06.11: «ПП РФ № 878» срабатывало на каждое «ПП РФ № 87», ГОСТ 2.104 — на 2.105)
        doc, base, year = _canon(ref)
        item = reg.get(k) or idx.get((doc, base, year))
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
    return {"found": found, "problems": problems, "unknown": unknown,
            "ok": not problems}


def registry_size() -> int:
    return len(_registry())
