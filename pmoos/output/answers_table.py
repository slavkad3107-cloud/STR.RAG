"""МОДУЛЬ 5 (часть 2): таблица ответов на ВСЕ замечания.

Требование пользователя: на основе файла замечаний сформировать таблицу со
столбцами «ОТВЕТ» и «ИСТОЧНИК» (раздел/файл/страница) по каждому замечанию.
Делаем в двух форматах: .docx (для сдачи) и .xlsx (для работы).

Берём ВСЕ замечания из answers.json (по одному пункту на замечание — ничего не
теряем). Если пользователь принял/поправил ответ — выводим его, иначе выводим
предложение ИИ с пометкой статуса.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Pt, Inches
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT

from ..paths import project_paths
from .common import (
    final_answer_text, source_ref, source_ref_lines, set_default_font,
    add_title, shade_cell, set_repeat_header, set_col_widths, cell_text,
)

_STATUS_RU = {
    "accepted": "принято",
    "edited": "отредактировано",
    "rejected": "отклонено",
    "proposed": "предложено ИИ",
}

_HEADERS = ["№", "ТИП", "ТОМ ООС", "ЗАМЕЧАНИЕ", "ОТВЕТ", "ИСТОЧНИК", "СТАТУС"]
_WIDTHS_IN = [0.45, 1.0, 1.15, 2.9, 3.55, 1.95, 0.8]  # сумма ≈ 11.8" (альбомная Letter, поля 1")
_HEAD_FILL = "1F3B5B"


# ─────────────── ПОМЕТКИ СДАТОЧНЫХ ДОКУМЕНТОВ (Т8, критерии Б5/Б6) ───────────────
# Одни и те же помощники для таблицы ответов, ТАБЛИЦЫ изменений, ВЕДОМОСТИ и интерфейса (бейджи, «Принять все»):
# пометки считаются от ФЛАГОВ проверки ответа, а не от статуса «принято».
MARK_ENT = "[⚠ нет в источниках]"
MARK_NUM = "[⚠ число не подтверждено]"
MARK_CALC = "[⚠ расчётное — до расчёта]"
_CALC_SUFFIX = "(расчётное значение без расчёта)"
# поля для заполнения в «стало» (как в block1_answers: «<объём ГВС>», «____», «ХХ»)
_PLACEHOLDER_RX = re.compile(r"<[^<>\n]{2,80}>|_{3,}|\bХХ+\b|\bXX+\b")
# коды разделов ПД латиницей (служебное поле section; ИИ пишет «раздел OOS» в «где») → по-русски, как в интерфейсе
# (Т8, приёмка: «OOS» в поле «где» у №10, 30, 35, 36). Только коды из 3+ букв целым словом: «AR», «KR», «PB»
# бывают частью марок и обозначений
_SEC_RU = {"PMOOS": "ПМООС", "OOS": "ООС", "POS": "ПОС", "TKR": "ТКР", "PPO": "ППО", "PZU": "ПЗУ", "IOS": "ИОС",
           "IEI": "ИЭИ", "IGI": "ИГИ", "IGMI": "ИГМИ", "IGDI": "ИГДИ", "ODI": "ОДИ", "GOCHS": "ГОЧС", "IRD": "ИРД"}
_SEC_LAT_RX = re.compile(r"(?<![0-9A-Za-z_\-])(" + "|".join(sorted(_SEC_RU, key=len, reverse=True))
                         + r")(?![0-9A-Za-z_\-])")


def ru_sections(t: str) -> str:
    """«Том 6.1, раздел OOS, п. 3.5.1» → «Том 6.1, раздел ООС, п. 3.5.1» — для печати «где» (Т8, приёмка)."""
    return _SEC_LAT_RX.sub(lambda m: _SEC_RU[m.group(1)], str(t or ""))


# колонка ИСТОЧНИК: «раздел: OOS; файл: …» (common.source_ref_lines пишет код раздела как есть) — после «раздел:»
# код однозначен, поэтому по-русски и двухбуквенные; имя файла не трогается
_SEC_RU_ALL = {**_SEC_RU, "PZ": "ПЗ", "AR": "АР", "KR": "КР", "PB": "ПБ", "SM": "СМ", "OTHER": "прочее"}
_SRC_SEC_RX = re.compile(r"(раздел:?\s+)([A-Z]{2,6})(?=[;,\s)]|$)")


def _sources_ru(a: dict) -> str:
    return "\n".join(_SRC_SEC_RX.sub(lambda m: m.group(1) + _SEC_RU_ALL.get(m.group(2), m.group(2)), x)
                     for x in source_ref_lines(a))
# узкий/неразрывный пробел и неразрывный дефис → обычные: ИИ пишет «№ 0456/23-01» то с узким пробелом, то с обычным,
# и сущность из «стало» не находилась в «не хватает данных» (Т8, №10). Замена знак в знак — длина не меняется
_ODD_CHARS = str.maketrans({"\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u2007": " ", "\u2011": "-"})
_W = "0-9A-Za-zА-Яа-яЁё"
# короткие формы сущности в других полях ответа: «№ 0456/23-01 от 15.06.2023» → «№ 0456/23-01»,
# «ООО «ЭкоТех»» → «ЭкоТех»» в кавычках; Т8 (перекрёстная проверка): реквизит с названием документа —
# «Протокол № 12 от 01.02.2023» → «№ 12 от 01.02.2023» и «Протокол № 12» (в тексте «протоколу № 12 от …»)
_REQ_DATE_RX = re.compile(r"^((?:[А-ЯЁA-Zа-яёa-z]+\.?\s+){1,4})?((?:№|N)\s*[^\s,;]*\d[^\s,;]*)\s+от\s+\S")
_REQ_NUM_RX = re.compile(r"^(?:[А-ЯЁA-Zа-яёa-z]+\.?\s+){1,4}((?:№|N)\s*[^\s,;]*\d[^\s,;]*)$")
_ORG_FORM_RX = re.compile(r"^(?:ООО|ОАО|ЗАО|ПАО|АО|ФГБУ|ФГАУ|ФГБНУ|ФБУ|ФБУЗ|ФГУП|ГУП|МУП|ГБУ|ГКУ|ИП)\s*"
                          r"([«\"][^»\"\n]{2,80}[»\"])$")
# составное обозначение: «ФЗ № 7‑ФЗ», «№ 2409‑р» — буквенный хвост после дефиса часть обозначения: пометка
# ставится после него, а не внутрь (перекрёстная проверка Т8: «ФЗ № 7 [⚠ …]-ФЗ»)
_SUFFIX_RX = re.compile(rf"[\-–][A-Za-zА-Яа-яЁё]+(?![{_W}])")
# за датой закона — «г.» и номер закона: пометка после «… от 10.01.2002 № 7‑ФЗ», а не между датой и номером
_LAW_TAIL_RX = re.compile(r"(?:\s*г(?:ода|\.|(?![А-Яа-яЁё])))?(?:\s*(?:№|N)\s*\d[\w/\-–]*)?")
_PDK_AFTER_RX = re.compile(r"\s*(?:доли|долей)?\s*ПДК", re.I)
_UNIT_TAIL_RX = re.compile(r"/[A-Za-zА-Яа-яЁё³²]+")          # «2,5 %/год» — пометка после всей единицы
_DIM = "хxХX×*"                                               # «445х435 м» — размеры через «х»
# номер источника выбросов — идентификатор, а не значение (Т8, реальные ответы: «источники выбросов 6001» в
# задании расчётчику помечалось, хотя ИЗА 6001 «Автодорога» есть во всех трёх томах)
_ID_BEFORE_RX = re.compile(r"(?:\bИЗА|\bисточник\w*(?:\s+выброс\w*)?|\bист\.)\s*(?:№\s*)?"
                           r"(?:\d+\s*(?:,|и|\+|-|–)\s*)*$", re.I)


def _nz(s: str) -> str:
    return (s or "").translate(_ODD_CHARS)


def _put_mark(t: str, end: int, mark: str) -> str:
    """Пометка после позиции end (через пробел); повторно не ставится."""
    if t[end:end + 3] == " [⚠" or t[end:end + 2] == "[⚠":
        return t
    return t[:end] + " " + mark + t[end:]


def _entities(a: dict) -> list[str]:
    """Сущности без источника из всех списков ответа: «стало»/ответ/задание расчётчику, «что приложить»,
    реквизиты первичной проверки. Длинные — раньше вложенных («ООО «ЭкоТех»» раньше «ЭкоТех»»)."""
    out: list[str] = []
    for k in ("unsupported_entities", "unsupported_entities_att", "unsupported_requisites"):
        for x in a.get(k) or []:
            e = _nz(str(x)).strip()
            if e and e not in out:
                out.append(e)
    return sorted(out, key=len, reverse=True)


def _variants(e: str) -> list[str]:
    """Сущность и её короткие формы: «№ … от …» → «№ …» (от 3 цифр), «Протокол № 12 от …» → «№ 12 от …» и
    «Протокол № 12», «Протокол № 0456/23-01» → «№ 0456/23-01», «ООО «ЭкоТех»» → «ЭкоТех»»."""
    out = [e]
    m = _REQ_DATE_RX.match(e)
    if m:
        if m.group(1):
            out += [e[m.start(2):], e[:m.end(2)]]
        if len(re.sub(r"\D", "", m.group(2))) >= 3:
            out.append(m.group(2))
    else:
        m = _REQ_NUM_RX.match(e)
        if m and len(re.sub(r"\D", "", m.group(1))) >= 3:
            out.append(m.group(1))
    m = _ORG_FORM_RX.match(e)
    if m:
        out.append(m.group(1))
    return list(dict.fromkeys(out))


def _ent_spans(t: str, e: str) -> list[tuple[int, int, int, str]]:
    """ВСЕ места сущности в тексте ПО ГРАНИЦАМ слов: «Том 1» — не часть «Том 1.2», «№ 12» — не часть
    «№ 1234» (ревью Т8: замена по подстроке портила соседние номера). Т8, перекрёстная проверка: каждое
    вхождение, а не первое («СанПиН … первый. И ещё СанПиН …» — второе оставалось без пометки), без учёта
    регистра («протокол № 12 от …» при «Протокол № 12 от …»).
    → [(начало, конец, место пометки, вид)]; вид: «plain» — обычное, «compound» — составное обозначение
    («ФЗ № 7-ФЗ»: пометка после хвоста), «label» — служебная метка детектора: «название документа «…»» ищется
    по названию (пометка после закрывающей кавычки), «дата закона ДД.ММ.ГГГГ» — по дате (пометка после неё)."""
    m = re.match(r"название документа «(.+?)»?$", e)
    if m:
        out = []
        for mm in re.finditer(re.escape(m.group(1)), t, re.I):
            j = t.find("»", mm.end())
            out.append((mm.start(), mm.end(), j + 1 if 0 <= j - mm.end() <= 100 else mm.end(), "label"))
        return out
    kind = "plain"
    if e.startswith("дата закона "):
        e, kind = e[len("дата закона "):].strip(), "label"
    if not e:
        return []
    left = rf"(?<![{_W}])" if e[0].isalnum() else ""
    right = rf"(?![{_W}])(?![.,/\-–]\d)" if e[-1].isalnum() else ""
    out = []
    for mm in re.finditer(left + re.escape(e) + right, t, re.I):
        if kind == "label":                     # дата закона: пометка после «г.» и номера закона
            out.append((mm.start(), mm.end(), _LAW_TAIL_RX.match(t, mm.end()).end(), kind))
            continue
        sm = _SUFFIX_RX.match(t, mm.end()) if right else None
        out.append((mm.start(), mm.end(), sm.end() if sm else mm.end(), "compound" if sm else kind))
    return out


def _occurrences(t: str, ents: list[str]) -> list[tuple[int, int, int, str]]:
    """Все места сущностей и их коротких форм без перекрытий: длинная форма раньше вложенной («ООО «ЭкоТех»»
    раньше «ЭкоТех»», «Протокол № 12 от …» раньше «№ 12 от …»). → [(начало, конец, место пометки, вид)]."""
    occ: list[tuple[int, int, int, str]] = []
    for v in sorted({v for e in ents for v in _variants(e)}, key=len, reverse=True):
        for s, e, p, kind in _ent_spans(t, v):
            if not any(s < oe and os_ < e for os_, oe, _p, _k in occ):
                occ.append((s, e, p, kind))
    return sorted(occ)


def _defuse(t: str, occ: list[tuple[int, int, int, str]]) -> str:
    """Реквизиты и организации без источника → «____ (уточнить)» тем же docx_writer._defuse_requisites, что
    и в томе (нормативы она оставляет — их пометит вызывающий). Ей передаются сами найденные строки текста
    (регистр как в тексте). Составные обозначения на время замены прячутся: по границе дефиса она режет
    «ФЗ № 7-ФЗ» в «____ (уточнить)-ФЗ» — они остаются в тексте с пометкой. Метки детектора не заменяются."""
    plain = sorted({t[s:e] for s, e, _p, k in occ if k == "plain"}, key=len, reverse=True)
    if not plain:
        return t
    hidden: dict[str, str] = {}
    # метка-заместитель — символ личного пользования (не буква, не цифра, не пробел), которого нет в тексте
    free = (chr(c) for c in range(0xE000, 0xF900) if chr(c) not in t)
    for s, _e, p, _k in sorted((o for o in occ if o[3] == "compound"), reverse=True):
        ch = next(free)
        hidden[ch] = t[s:p]
        t = t[:s] + ch + t[p:]
    try:
        from .docx_writer import _defuse_requisites
        t = _defuse_requisites(t, plain)[0]
    except Exception:  # noqa: BLE001 — без обезвреживания: все найденные — пометкой
        pass
    for ch, orig in hidden.items():
        t = t.replace(ch, orig)
    return t


def _mark_unconfirmed(body: str, a: dict) -> str:
    """Выдумки — не в сдаточную таблицу (приёмка Т7, №41/42/65 и интерфейс: «ООО «Эко‑Тех»»,
    «лицензия № 12345‑2023», «Полигон‑IV» печатались в колонке «СТАЛО/ПРИЛОЖИТЬ» как есть).
    Реквизиты и организации, которых нет в источниках, → «____ (уточнить)»; нормативы и статьи
    без источника остаются, но с пометкой «[⚠ нет в источниках]».
    Т8, C1: пометки — НЕЗАВИСИМО ОТ СТАТУСА (было: при «edited» не помечалось ничего, и правка одного поля
    «где» снимала все пометки выдумок). Помечается то, что ещё есть в тексте (по границам слов, с короткими
    формами «№ … от …» → «№ …»); сущность, которую эксперт убрал из текста, пометки не даёт. В тексте,
    отредактированном экспертом, сущность не стирается заглушкой — рядом ставится «[⚠ нет в источниках]».
    Т8, перекрёстная проверка: помечается КАЖДОЕ вхождение (было — только первое), составное обозначение
    «ФЗ № 7-ФЗ» — после хвоста «-ФЗ», а не внутри."""
    if not body:
        return body
    ents = _entities(a)
    if not ents:
        return body
    t = _nz(body)
    occ = _occurrences(t, ents)
    if not occ:
        return body
    if a.get("status") != "edited":
        t = _defuse(t, occ)
        occ = _occurrences(t, ents)             # что осталось после замены: нормативы, составные, метки
    for _s, _e, p, _k in sorted(occ, key=lambda o: o[2], reverse=True):
        t = _put_mark(t, p, MARK_ENT)           # с конца: места пометок впереди не сдвигаются
    return t


def _canon_num(raw: str) -> str:
    t = re.sub(r"\s", "", raw).replace(",", ".")
    return t.rstrip("0").rstrip(".") if "." in t else t


def _number_labels(a: dict) -> tuple[set, set]:
    """Метки детектора чисел → (неподтверждённые {(число, семейство единицы)}, расчётные {число}).
    Неподтверждённые — unsupported_numbers («0,2 м», «0,667») и unsupported_numbers_side (задание расчётчику,
    описание правки); расчётные — calc_numbers («2.5») и метки «… (расчётное значение без расчёта)»."""
    try:
        from ..pipeline.volumes import _NUM_TOK_RX, _UNIT_AFTER_RX
    except Exception:  # noqa: BLE001
        return set(), set()

    def parse(label) -> tuple[str, str] | None:
        s = _nz(str(label)).strip()
        m = _NUM_TOK_RX.match(s)
        if not m:
            return None
        um = _UNIT_AFTER_RX.match(s[m.end():])
        return _canon_num(m.group(0)), ((um.lastgroup or "") if um else "")
    unconf: set = set()
    calc: set = set()
    for lab in a.get("unsupported_numbers") or []:
        s = str(lab).strip()
        if s.endswith(_CALC_SUFFIX):
            p = parse(s[:-len(_CALC_SUFFIX)])
            if p:
                calc.add(p[0])
        else:
            p = parse(s)
            if p:
                unconf.add(p)
    side = a.get("unsupported_numbers_side") or {}
    for lst in (side.values() if isinstance(side, dict) else []):
        for lab in lst or []:
            p = parse(lab)
            if p:
                unconf.add(p)
    for c in a.get("calc_numbers") or []:
        p = parse(c)
        if p:
            calc.add(p[0])
    return unconf, calc


def _fam_base(fam: str) -> str:
    """Основа семейства единицы — как сравнивает детектор (volumes.unsupported_numbers): «t_year» (т/год) и
    «t» (т) — одна величина, «ms» (м/с) и «m» (м) — разные. Т8, перекрёстная проверка: при метке «2,5 т»
    «2,5 т/год» в тексте оставалось без пометки, хотя детектор такое число тоже не подтвердил бы."""
    return fam.split("_")[0]


# число в конце предложения («значение 0,5.»): точка конца предложения — не часть числа (Т8, перекрёстная
# проверка: такое вхождение оставалось без пометки); номер пункта в начале строки («1. Общие») — не значение
_END_DOT_RX = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[    ]\d{3})+|\d+)(?:[.,]\d+)?(\.)(?=\s|$)")


def _blank_end_dots(masked: str) -> str:
    """Точку конца предложения после числа — в «\\x00» (длина та же): число находится, а единица и «ПДК»
    за точкой (в следующем предложении) к нему не цепляются."""
    def rep(m: "re.Match") -> str:
        ls = masked.rfind("\n", 0, m.start()) + 1
        if not masked[ls:m.start()].strip():
            return m.group(0)
        return m.group(0)[:-1] + "\x00"
    return _END_DOT_RX.sub(rep, masked)


def _sentence_end(t: str, i: int) -> bool:
    """Точка t[i] заканчивает предложение: дальше конец текста, перенос строки или пробел и ЗАГЛАВНАЯ буква.
    Тогда пометка ставится перед точкой («500 м [⚠ …]. Удалённость»); при «41 чел., из них», «41 чел. в
    смену», «54 чел. (мужчины …)» точка — сокращения и остаётся при единице (Т8, перекрёстная проверка:
    «500 м. [⚠ …] Удаленность» читалось как пометка следующего предложения; реальные №19/34/64)."""
    rest = t[i + 1:]
    if not rest.strip():
        return True
    if not rest[:1].isspace():
        return False
    body = rest.lstrip()
    return "\n" in rest[:len(rest) - len(body)] or body[:1].isupper()


def _glued(t: str, s: int, e: int, unit_after: bool) -> bool:
    """Число — часть кода или марки, а не значение: «H00023» (сертификат), «KDE45SS3», «CG04», «LED-100»,
    «МРР-2017», «ПК1». Размеры «445х435 м» — пометка у последнего размера, перед единицей."""
    b = t[s - 1] if s > 0 else ""
    nxt = t[e] if e < len(t) else ""
    if nxt and nxt in _DIM and t[e + 1:e + 2].isdigit():
        return True
    if b and b in _DIM and s >= 2 and t[s - 2].isdigit():
        return False
    if b.isalpha():
        return True
    if b in ("-", "–") and s >= 2 and t[s - 2].isalpha():
        return True
    return nxt.isalpha() and not unit_after


def _mark_numbers(text: str, a: dict) -> str:
    """Т8, C2: неподтверждённые числа в сдаточных документах печатались без пометки. После числа (вместе с его
    единицей) ставится «[⚠ число не подтверждено]», у расчётного — «[⚠ расчётное — до расчёта]». Число ищется
    так же, как его нашёл детектор (volumes: число + основа семейства единицы): «0,2 м» не помечает «0,2 т»,
    а «2,5 т» помечает и «2,5 т/год» (пометка — после всей единицы). Число в конце предложения («0,5.») —
    тоже; пометка встаёт перед точкой конца предложения. Даты,
    коды ФККО, номера документов, обозначения нормативов, пункты/таблицы/тома замаскированы (как в детекторе),
    коды и марки («H00023», «LED-100») пропускаются. Расчётное число, которое стоит и в цитате «было» (текст
    тома, например «высоте 2 м»), догадкой ИИ не является — не помечается."""
    if not text:
        return text
    unconf, calc = _number_labels(a)
    if not (unconf or calc):
        return text
    try:
        from ..pipeline.volumes import _NUM_TOK_RX, _UNIT_AFTER_RX, _mask_not_values, _num_unit_pairs
    except Exception:  # noqa: BLE001
        return text
    t = _nz(text)
    masked = _blank_end_dots(_mask_not_values(t))
    was = " \n ".join([str(a.get("edit_was") or "")] + [str(ed.get("edit_was") or "") for ed in
                                                         (a.get("volume_edits") or {}).values() if isinstance(ed, dict)])
    _, was_pairs = _num_unit_pairs(_nz(was))
    was_b = {(c, _fam_base(f)) for c, f in was_pairs}
    unconf_b = {(c, _fam_base(f)) for c, f in unconf}
    ins: list[tuple[int, str]] = []
    for m in _NUM_TOK_RX.finditer(masked):
        s, e = m.span()
        um = _UNIT_AFTER_RX.match(masked[e:e + 14])
        if _glued(t, s, e, bool(um)) or (not um and _ID_BEFORE_RX.search(t[max(0, s - 60):s])):
            continue
        canon = _canon_num(m.group(0))
        fam = (um.lastgroup or "") if um else ""
        end = e + (um.end() if um else 0)
        pm = None if fam else _PDK_AFTER_RX.match(masked, e)
        kind = ""
        if canon in calc and (fam or pm) and (canon, _fam_base(fam)) not in was_b:
            kind = MARK_CALC
            if pm:
                end = pm.end()
        elif (canon, _fam_base(fam)) in unconf_b:
            kind = MARK_NUM
        if not kind:
            continue
        if fam:
            tail = _UNIT_TAIL_RX.match(t, end)
            if tail:
                end = tail.end()
            elif (t[end:end + 1] == "." and t[end - 1:end].isalpha() and not t[end + 1:end + 2].isdigit()
                  and not _sentence_end(t, end)):
                end += 1                   # «41 чел., из них», «56 шт. в смену» — точка сокращения при единице
        ins.append((end, kind))
    if not ins:
        return text
    for pos, kind in sorted(set(ins), reverse=True):
        t = _put_mark(t, pos, kind)
    return t


def mark_text(text: str, a: dict, *, numbers: bool = True) -> str:
    """Пометки сдаточного текста: выдумки (C1) и неподтверждённые/расчётные числа (C2)."""
    t = _mark_unconfirmed(text, a)
    return _mark_numbers(t, a) if numbers else t


def _answer_texts(a: dict) -> str:
    """Все тексты ответа одной строкой (для пометок в колонке «Статус» и бейджей интерфейса)."""
    parts = [final_answer_text(a), a.get("correction"), a.get("edit_location"), a.get("edit_shall"),
             a.get("calc_task"), a.get("missing_data")] + [str(x) for x in a.get("attachments") or []]
    for ed in (a.get("volume_edits") or {}).values():
        if isinstance(ed, dict):
            parts += [ed.get("edit_shall"), ed.get("edit_location")]
    return _nz("\n".join(str(p) for p in parts if p))


def edit_incomplete(a: dict, *, any_status: bool = False) -> bool:
    """Правка не завершена (Т8, C3: раньше — только при answer_overclaims): ИИ заявил «внесено», а правка не
    сделана; в «стало» числа без источника при «Требуется…» или расчётные числа до расчёта (shall_unverified —
    в том правка автоматически не вносится); в «стало»/описании правки остались поля для заполнения.
    any_status — и у отклонённого ответа (см. review_flags).
    Расчётное замечание (calc_task) — правка не завершена, пока «стало» не внёс эксперт: программа расчёт не
    выполняет, «стало» ИИ — описание без результатов (Т8, приёмка: у №2, 13, 21, 58 бейдж был без
    «не завершена», хотя в «стало» — «результаты расчёта представлены…»/«дополнительно учтены»). То же
    правило — block1_answers.not_ready_reason («выполнить расчёт по „Заданию расчётчику“»)."""
    if a.get("status") == "rejected" and not any_status:
        return False
    if a.get("answer_overclaims"):
        return True
    if str(a.get("calc_task") or "").strip():
        from ..pipeline.volumes import _expert_field
        if not _expert_field(a, "edit_shall"):
            return True
    edit =" ".join([str(a.get("edit_shall") or ""), str(a.get("correction") or "")] +
                    [str(ed.get("edit_shall") or "") for ed in (a.get("volume_edits") or {}).values()
                     if isinstance(ed, dict)]).strip()
    if not edit:
        return False
    return bool(a.get("shall_unverified") or _PLACEHOLDER_RX.search(edit))


def review_flags(a: dict, *, any_status: bool = False) -> list[str]:
    """Пометки ответа для сдаточных документов, бейджей интерфейса и «Принять все» (Т8, C3): считаются ОТ
    ФЛАГОВ проверки, а не от статуса — «принято» их не снимает (после «Принять все» из таблицы пропадал
    «⚠НЕ ПРОВЕРЕН», хотя выдумки и незавершённые правки оставались). Ссылки и числа — только те, что ещё
    есть в текстах ответа (эксперт убрал — пометки нет): «числа без источника» / «расчётные числа» — ровно
    когда в текстах ставится пометка числа (те же правила, что у пометок в документах).
    Отклонённому ответу пометки в документах не нужны; any_status=True — пометки и у отклонённого: сервер
    решает по ним пакетное принятие, интерфейс спрашивает подтверждение при принятии отклонённого ответа
    (перекрёстная проверка Т8: отклонённый ответ с флагами проходил «Принять все» как «без пометок»)."""
    if a.get("status") == "rejected" and not any_status:
        return []
    out: list[str] = []
    if edit_incomplete(a, any_status=True):
        out.append("правка не завершена")
    if a.get("no_change"):
        out.append("«стало» совпадает с «было»")
    if a.get("foreign_pk_values"):
        out.append("показатель другого ПК")
    if a.get("location_mismatch"):
        out.append("место правки не в томе-адресате")
    texts = _answer_texts(a)
    if _occurrences(texts, _entities(a)):
        out.append("ссылки/реквизиты без источника")
    marked = _mark_numbers(texts, a)
    if marked.count(MARK_NUM) > texts.count(MARK_NUM):
        out.append("числа без источника")
    if marked.count(MARK_CALC) > texts.count(MARK_CALC):
        out.append("расчётные числа до расчёта")
    if str(a.get("calc_task") or "").strip():
        out.append("нужен расчёт")
    return out


def _edit_block(a: dict) -> str:
    """Блок «что на что менять» для колонки ОТВЕТ (v0.36).

    Жалоба пользователя: из текста ответа не видно, ЧТО НА ЧТО заменить в томе.
    Теперь в документ идут адрес правки, текущая формулировка, новая
    формулировка и перечень документов к приложению.
    Т8: пометки — в каждом поле отдельно; цитата «было» — текст тома, печатается дословно."""
    parts = []
    if a.get("edit_location"):
        parts.append(f"ГДЕ ПРАВИТЬ: {_mark_unconfirmed(ru_sections(a['edit_location']), a)}")
    if a.get("edit_was"):
        parts.append(f"БЫЛО: «{a['edit_was']}»")
    if a.get("edit_shall"):
        parts.append(f"СТАЛО: «{mark_text(str(a['edit_shall']), a)}»")
    if a.get("attachments"):
        parts.append("ПРИЛОЖИТЬ: " + "; ".join(mark_text(str(x), a) for x in a["attachments"]))
    if a.get("missing_data"):
        parts.append(f"НЕ ХВАТАЕТ ДАННЫХ: {mark_text(str(a['missing_data']), a)}")
    return ("\n\n" + "\n".join(parts)) if parts else ""


def _corr_label(a: dict) -> str:
    """«Правка в ПМООС» — с пометкой, если правка не завершена (Т7, Б5: заявление «добавлено/уточнено»
    печаталось со статусом «принято» без пометки; Т8: не только при answer_overclaims — см. edit_incomplete)."""
    return "Правка в ПМООС (НЕ ЗАВЕРШЕНА — см. ответ)" if edit_incomplete(a) else "Правка в ПМООС"


def _status_ru(a: dict) -> str:
    """Статус + пометки от флагов (Т8, C3): «принято · правка не завершена · числа без источника»."""
    st = _STATUS_RU.get(a.get("status", ""), a.get("status", ""))
    return " · ".join([st] + review_flags(a))


def _number_mark(a: dict) -> str:
    """Пометка у номера замечания: непроверенные/отклонённые (аудит) и ответы с пометками проверки — даже
    принятые (Т8, C3: «Принять все» снимало «⚠НЕ ПРОВЕРЕН» вместе с выдумками)."""
    st = str(a.get("status") or "proposed")
    mark = ""
    if st == "proposed":
        mark = " ⚠НЕ ПРОВЕРЕН"
    elif st == "rejected":
        mark = " ✗ОТКЛОНЁН"
    elif review_flags(a):
        mark = " ⚠ПРОВЕРИТЬ"
    if a.get("low_support") or a.get("unsupported_refs"):
        mark += " ⚠БЕЗ ОПОРЫ"
    return mark


def _answer_body(a: dict) -> str:
    """Колонка «ОТВЕТ»: текст ответа, описание правки, ГДЕ/БЫЛО/СТАЛО/ПРИЛОЖИТЬ — с пометками (Т8)."""
    ans = final_answer_text(a)
    corr = (a.get("correction") or "").strip()
    body = mark_text(ans, a) if ans else ""
    if corr and corr not in ans:
        lab = _corr_label(a)
        c = mark_text(corr, a)
        body = f"{body}\n\n{lab}: {c}" if body else f"{lab}: {c}"
    return (body or "—") + _edit_block(a)


LEGEND = ("Пометки: «⚠НЕ ПРОВЕРЕН» — ответ не принят экспертом; «⚠ПРОВЕРИТЬ» — принят, но у ответа есть пометки "
          "проверки (см. «Статус»); «____ (уточнить)» — реквизит или организация, которых нет в источниках; "
          f"«{MARK_ENT}» — норматив/ссылка без источника; «{MARK_NUM}» — числа нет в источниках; "
          f"«{MARK_CALC}» — значение до выполнения расчёта. Перед сдачей пометки снять, данные уточнить.")


def _answers(project: str) -> dict[str, Any]:
    from ..pipeline.block1_answers import load_answers
    return load_answers(project)


# ─────────────────────────────── DOCX ───────────────────────────────
def unreviewed_stats(project: str) -> dict[str, int]:
    """Сколько ответов уходит в сдаточный файл БЕЗ проверки человеком.

    Находка аудита: в документ для экспертизы попадали и «предложен» (ИИ
    написал, человек не читал), и «отклонён», причём без единой пометки —
    формально можно отправить в госорган, не прочитав ни одного ответа."""
    rows = _answers(project).get("answers", [])
    st = [str(a.get("status") or "proposed") for a in rows]
    flags = sum(1 for a in rows if a.get("low_support") or a.get("unsupported_refs")
                or a.get("sources_unverified"))
    return {"всего": len(rows),
            "не проверено (предложен)": st.count("proposed"),
            "отклонено": st.count("rejected"),
            "с предупреждениями": flags,
            # Т8, C3: принятые, но с пометками проверки (незавершённая правка, выдумки, числа без источника)
            "с пометками проверки": sum(1 for a in rows if review_flags(a))}


def _out(project: str, out_path: str | Path | None, name: str) -> Path:
    """Куда писать: out_path или папка out проекта (создаётся только та папка, куда пишем)."""
    out = Path(out_path) if out_path else project_paths(project)["out"] / name
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def build_answers_table_docx(project: str, *, out_path: str | Path | None = None) -> Path:
    data = _answers(project)
    rows = data.get("answers", [])

    doc = Document()
    set_default_font(doc, "Arial", 10)
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, m, Inches(0.7))

    add_title(doc, "ОТВЕТЫ НА ЗАМЕЧАНИЯ ГОСЭКСПЕРТИЗЫ К РАЗДЕЛУ ПМООС")
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    n_flag = sum(1 for a in rows if review_flags(a))
    rm = meta.add_run(
        f"Проект: «{project}». Всего замечаний: {len(rows)}. "
        + (f"С пометками проверки: {n_flag}. " if n_flag else "")
        + f"Сформировано: {datetime.now().strftime('%d.%m.%Y')}."
    )
    rm.font.size = Pt(9)
    leg = doc.add_paragraph().add_run(LEGEND)
    leg.font.size = Pt(8)

    table = doc.add_table(rows=1, cols=len(_HEADERS))
    table.style = "Table Grid"
    table.alignment = WD_ALIGN_PARAGRAPH.CENTER
    hdr = table.rows[0]
    set_repeat_header(hdr)
    for i, h in enumerate(_HEADERS):
        shade_cell(hdr.cells[i], _HEAD_FILL)
        cell_text(hdr.cells[i], h, bold=True, size=10, color=(255, 255, 255))

    for a in rows:
        cells = table.add_row().cells
        # ПОМЕТКИ ДЛЯ ЧЕЛОВЕКА (аудит): непроверенные/отклонённые и ответы со
        # слабой опорой на источники должны быть видны в самом документе; Т8 — и принятые с пометками проверки
        cell_text(cells[0], str(a.get("number", "")) + _number_mark(a), size=10)
        cell_text(cells[1], a.get("category", "") or "—", size=8)
        cell_text(cells[2], a.get("oos_volume", "") or "—", size=8)
        cell_text(cells[3], a.get("remark", "") or "—", size=9)
        cell_text(cells[4], _answer_body(a), size=9)   # ответ / правка / ГДЕ / БЫЛО / СТАЛО / ПРИЛОЖИТЬ
        cell_text(cells[5], _sources_ru(a), size=8, color=(0x44, 0x44, 0x44))
        cell_text(cells[6], _status_ru(a), size=9)

    set_col_widths(table, _WIDTHS_IN)

    out = _out(project, out_path, f"Ответы_на_замечания_{project}.docx")
    doc.save(str(out))
    return out


# ─────────────────────────────── XLSX ───────────────────────────────
def build_answers_table_xlsx(project: str, *, out_path: str | Path | None = None) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    data = _answers(project)
    rows = data.get("answers", [])

    wb = Workbook()
    ws = wb.active
    ws.title = "Ответы на замечания"

    head_font = Font(name="Arial", bold=True, color="FFFFFF", size=11)
    head_fill = PatternFill("solid", fgColor=_HEAD_FILL)
    wrap = Alignment(wrap_text=True, vertical="top")
    thin = Side(style="thin", color="BBBBBB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    for c, h in enumerate(_HEADERS, 1):
        cell = ws.cell(row=1, column=c, value=h)
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    warn_fill = PatternFill("solid", fgColor="FDE3D6")           # не проверен / есть пометки проверки
    r = 2
    for a in rows:
        values = [
            str(a.get("number", "")),
            a.get("category", "") or "",
            a.get("oos_volume", "") or "",
            a.get("remark", "") or "",
            _answer_body(a),                 # ответ / правка / ГДЕ / БЫЛО / СТАЛО / ПРИЛОЖИТЬ — с пометками (Т8)
            _sources_ru(a),
            _status_ru(a),
        ]
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c, value=v)
            cell.alignment = wrap
            cell.border = border
        if str(a.get("status") or "proposed") == "proposed" or review_flags(a):
            ws.cell(row=r, column=len(values)).fill = warn_fill
        r += 1

    widths = [6, 15, 20, 46, 56, 32, 22]
    from openpyxl.utils import get_column_letter
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    leg = wb.create_sheet("Пометки")
    leg.column_dimensions["A"].width = 120
    for line in LEGEND.split("; "):
        leg.append([line])
        leg.cell(row=leg.max_row, column=1).alignment = wrap

    out = _out(project, out_path, f"Ответы_на_замечания_{project}.xlsx")
    wb.save(str(out))
    return out


def build_all(project: str) -> dict[str, Path]:
    """Сформировать обе таблицы. Возвращает {'docx':…, 'xlsx':…}."""
    return {
        "docx": build_answers_table_docx(project),
        "xlsx": build_answers_table_xlsx(project),
    }


def build_deliverables(project: str, out_dir: str | Path | None = None) -> dict[str, Path]:
    """Все сдаточные документы по ответам одной командой (Т8, C8: после правок их нужно перевыпустить):
    «Ответы_на_замечания_<проект>.docx/.xlsx», «ТАБЛИЦА_изменений.xlsx», «ВЕДОМОСТЬ_недостающих_данных.xlsx».
    out_dir — папка (по умолчанию out проекта). Ответы только читаются — answers.json не меняется."""
    from .changes_table import build_changes_xlsx
    from .gaps import build_gaps_xlsx
    d = Path(out_dir) if out_dir else None

    def _p(name: str) -> Path | None:
        return d / name if d else None
    return {
        "answers_docx": build_answers_table_docx(project, out_path=_p(f"Ответы_на_замечания_{project}.docx")),
        "answers_xlsx": build_answers_table_xlsx(project, out_path=_p(f"Ответы_на_замечания_{project}.xlsx")),
        "changes": build_changes_xlsx(project, out_path=_p("ТАБЛИЦА_изменений.xlsx")),
        "gaps": build_gaps_xlsx(project, out_path=_p("ВЕДОМОСТЬ_недостающих_данных.xlsx")),
    }


if __name__ == "__main__":
    # перевыпуск сдаточных документов: python -m pmoos.output.answers_table "<проект>" [папка]
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass
    if len(sys.argv) < 2:
        print("использование: python -m pmoos.output.answers_table <проект> [папка]")
        raise SystemExit(2)
    for _k, _v in build_deliverables(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None).items():
        print(f"{_k}: {_v}")
