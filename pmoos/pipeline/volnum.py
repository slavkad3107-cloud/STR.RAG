# -*- coding: utf-8 -*-
"""v0.62 (аудит A, A-10): ОДИН разборщик номера тома на всю программу.

Раньше номер тома разбирали пять шаблонов в трёх модулях, и все требовали точку («6.1»): у объекта с одним томом ООС
«Раздел ПД №8_ООС_том 8.pdf» номер не определялся вовсе (том не попадал в список томов ООС), «Том 8, п. 3.1» в «где
править» не считался томом; перечни («Том 6.1, 6.2, 6.3», «тома 6.1–6.3», «в томах 6.1 и 6.2») разбирались по-разному.

volume_numbers(text) — номера томов в тексте:
  · слово «том» в любом падеже («том», «тома», «томе», «тому», «томом», «томов», «томах», «томам», «томами»), не внутри
    слова («потом 6.1», «автоматом 2» — не тома);
  · номер с точками («6.1», «5.1.1.1») или без точки («8») — без точки только сразу после слова «том» и не дробь/единица
    («том 8», но не «том 8,5 м»);
  · перечень после слова: «6.1, 6.2 и 6.3», «6.1; 6.2», диапазон «6.1–6.3» (раскрывается по последней цифре); в перечне —
    только номера с точками (иначе «Том 8, 5 мест» дал бы том 5).
file_volume_token(name) — номер тома из имени файла: «…том 6.1.pdf» → «6.1», «…_том 8.pdf» / «ООС_Том_8.pdf» → «8»,
«Том 5.1.1.1_717-…pdf» → «5.1.1.1»; без слова «том» — первое число с точкой («ООС 8.1 от 12.03.2025.pdf» → «8.1»).
Номер через дефис: в тексте «том 6-1» — не номер (не «6»: тома 6-1 и 6-2 склеивались в один), в имени файла
«…_том 6-1.pdf» → «6.1» (доработка по проверке R_A, R-A-05).
Все шаблоны — без вложенных повторов одного класса знаков (линейное время на длинном вводе): между пробелами — не
«[ \t]*№?[ \t]*», а «[ \t]*(?:№[ \t]*)?» (R-A-06: «том» + 20 тыс. пробелов обрабатывался 11 с)."""
from __future__ import annotations

import re
from pathlib import Path

_WORD = r"(?<![А-Яа-яЁёA-Za-z])том(?:ами|ах|ам|ов|ом|[аеуы])?"   # «…_том 3.1.3.pdf» — тоже том
_DOT = r"\d{1,3}(?:\.\d{1,3})+"
# первый номер: с точками или «голый» (1–2 цифры, дальше не цифра/точка-цифра/запятая-цифра/дефис-цифра)
_FIRST = r"(\d{1,3}(?:\.\d{1,3})+|\d{1,2}(?![\d]|[.,‑–—-]\d))"
_TEXT_RX = re.compile(_WORD + r"[ \t ]*(?:№[ \t ]*)?" + _FIRST, re.I)
_CHAIN_RX = re.compile(r"(?<![ \t ])[ \t ]*(,|;|и|[-‑–—])[ \t ]*(" + _DOT + r")")   # R-A-06: не с середины пробелов
_FILE_RX = re.compile(_WORD + r"[ \t _]*(?:№[ \t _]*)?" + _FIRST, re.I)
_FILE_HYPH_RX = re.compile(_WORD + r"[ \t _]*(?:№[ \t _]*)?(\d{1,2})[-‑–](\d{1,2})(?![\d]|[.,]\d)", re.I)
_FILE_DOT_RX = re.compile(r"(?<![\d.])(\d{1,2}\.\d+(?:\.\d+)*)(?![\d.])")


def _expand(prev: str, sep: str, num: str) -> list[str]:
    """«6.1» –«6.3» → 6.2, 6.3 (тот же префикс, до 20 шагов); иначе — сам номер."""
    if sep in "-‑–—" and "." in prev and "." in num:
        pa, pb = prev.rsplit(".", 1), num.rsplit(".", 1)
        if pa[0] == pb[0] and pa[1].isdigit() and pb[1].isdigit() and 0 < int(pb[1]) - int(pa[1]) <= 20:
            return [f"{pa[0]}.{k}" for k in range(int(pa[1]) + 1, int(pb[1]) + 1)]
    return [num]


def volume_numbers(text: str) -> list[str]:
    """Номера томов, названные в тексте, — по порядку, без повторов (см. описание модуля)."""
    t = (text or "").replace("ё", "е").replace("Ё", "Е")
    out: list[str] = []
    for m in _TEXT_RX.finditer(t):
        nums = [m.group(1)]
        pos = m.end()
        if "." in m.group(1):
            while True:
                cm = _CHAIN_RX.match(t, pos)
                if not cm:
                    break
                nums += _expand(nums[-1], cm.group(1), cm.group(2))
                pos = cm.end()
        for x in nums:
            if x not in out:
                out.append(x)
    return out


def standalone_numbers(text: str, *, location=False) -> list[str]:
    """Адреса отдельной строкой или фразой. Ссылки «см. том», «по данным тома» не адреса."""
    text = "\n".join(" ".join(line.split()) for line in (text or "").splitlines())
    refs = list(_TEXT_RX.finditer(text))
    result = []
    previous = None
    for i, match in enumerate(refs):
        lead = text[max(0, match.start()-150):match.start()].rstrip(" \t\u00a0")
        parenthetical = lead.endswith("(")
        if parenthetical:
            lead = lead[:-1].rstrip()
        chain = previous is not None and re.fullmatch(r"\s*(?:,|и|, и)\s*", text[previous:match.start()], re.I)
        previous = None
        if re.search(r"\b(?:см\.?(?:\s+также)?|ср\.|напр\.|согл\.|согласно|по данным|по материалам|"
                     r"основани[ея]|источник|ссылк[аи] на|сравнить с|сверить с|кроме|а не)"
                     r"(?:\s+в)?\s*[:—–-]?$", lead.rstrip(), re.I):
            continue
        if re.match(r"\s*[,—-]?\s*не\s+(?:править|исправлять|трогать|изменять|менять|корректировать)\b",
                    text[match.end():match.end()+64], re.I):
            continue
        directive = re.search(r"(?:^|[.!?;:\n]\s*)(?:в|во)$|\b(?:исправить|скорректировать|"
                              r"дополнить|уточнить|изменить|внести)"
                              r"(?:\s+(?:сведения|данные|изменения|правки|корректировк[уи]))?"
                              r"(?:\s+в)?\s*:?$", lead, re.I)
        if lead and not (location or directive or chain or parenthetical or lead.endswith((".", "!", "?", ";", "\n", "|"))
                         or re.search(r"\bраздел\s+№?\s*\d+[,:]$", lead, re.I)):
            continue
        end = refs[i+1].start() if i+1 < len(refs) else len(text)
        fragment = text[match.start():end]
        if not (location or directive or chain or re.match(r"том(?:а|ы)?\b", fragment, re.I)):
            continue
        # «Тома 6.1/6.2» — разделитель адресов, не дробь в расчётной части.
        fragment = re.sub(r"(?<=\d) */ *(?=\d{1,3}\.\d)", ", ", fragment)
        result.extend(volume_numbers(fragment))
        previous = match.end()
        while more := _CHAIN_RX.match(text, previous, end):
            previous = more.end()
    return list(dict.fromkeys(result))


def file_volume_token(name: str) -> str:
    """Номер тома из имени файла (см. описание модуля); нет — «»."""
    stem = Path(str(name or "")).stem
    m = _FILE_RX.search(stem.replace("ё", "е"))
    if m:
        return m.group(1)
    m = _FILE_HYPH_RX.search(stem.replace("ё", "е"))     # «…_том 6-1.pdf» → «6.1» (R-A-05)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    if re.search(r"(?i)(?<![а-яa-z])(?:ред(?:акция|акции)?|версия|изм|rev|v)\.?\s*\d+\.\d+", stem):
        return ""
    m = _FILE_DOT_RX.search(stem)
    return m.group(1) if m else ""
