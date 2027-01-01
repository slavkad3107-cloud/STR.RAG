"""МОДУЛЬ 5 (часть 2): таблица ответов на ВСЕ замечания.

Требование пользователя: на основе файла замечаний сформировать таблицу со
столбцами «ОТВЕТ» и «ИСТОЧНИК» (раздел/файл/страница) по каждому замечанию.
Делаем в двух форматах: .docx (для сдачи) и .xlsx (для работы).

Берём ВСЕ замечания из answers.json (по одному пункту на замечание — ничего не
теряем). Если пользователь принял/поправил ответ — выводим его, иначе выводим
предложение ИИ с пометкой статуса.
"""
from __future__ import annotations

import bisect
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from docx import Document
from docx.shared import Pt, Mm
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.section import WD_ORIENT

from ..paths import project_paths
from ..answer_fields import request_view, attachment_list, unanswered
from ..pipeline.calc_text import display as calc_display
from ..pipeline import table_location
from .answer_pending import data_reason, missing_text, pending_reason, response_reason
from .common import (
    final_answer_text, source_ref, source_ref_lines, set_default_font,
    add_title, shade_cell, set_repeat_header, cell_text,
)

_STATUS_RU = {
    "accepted": "принято",
    "draft": "черновик",
    "edited": "отредактировано",
    "rejected": "отклонено",
    "proposed": "предложено ИИ",
}

_HEADERS = ["№", "ТИП", "ТОМ ООС", "ЗАМЕЧАНИЕ", "ОТВЕТ", "ИСТОЧНИК", "СТАТУС"]
_WIDTHS_MM = (24, 21, 20, 47, 82, 42, 37)  # 273 мм на альбомном A4 с полями по 12 мм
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


# выделение markdown («**а также …**», `код`) — в «стало» правок по томам его никто не снимал (Т9–Т11: «**» у 6.2
# №35): block1_answers чистит только верхние поля. «__жирный__» — разметка, а «____» (3+) — поле для значения.
# v0.58, доработка (проверка ui): снимается только ПАРНАЯ разметка вокруг текста — «**…**», «__…__» (снаружи — не
# буква и не цифра, внутри — без того же знака и пустой строки, по краям не пробел) и «`…`» (в одной строке); знаки
# внутри слов и записей остаются: «__init__.py», «my_var__x», «x**2 + y**3», одиночная «**». Та же запись — в
# интерфейсе (index.html, veOrig). docx_writer._clean_shall (то, что пишется в том) снимает знаки по-прежнему все —
# на реальных ответах разницы нет: разметка в них только парная (6.2 №35)
_MD_W = "0-9A-Za-zА-Яа-яЁё"
_MD_RX = re.compile(r"(?<![" + _MD_W + r"_*])(\*\*|__)(?=[^\s*_])((?:(?!\1|\n[ \t]*\n)[\s\S])*?[^\s*_])\1"
                    r"(?![" + _MD_W + r"_*]|\.[" + _MD_W + r"])|`([^`\n]+)`")


def plain_md(t: str) -> str:
    """Текст для печати без значков выделения markdown (v0.58): «**а также …**» → «а также …»; вложенное
    («**жирный `код`**») — за несколько проходов."""
    s = str(t or "")
    for _ in range(3):
        n = _MD_RX.sub(lambda m: m.group(2) if m.group(1) else m.group(3), s)
        if n == s:
            break
        s = n
    return s


def volume_parts(a: dict) -> list[dict]:
    """Правки, которые УХОДЯТ В ТОМА (то же правило, что при записи томов: volumes.shall_parts — как
    docx_writer._volume_answers): [{"volume": «6.1» или «» (верхнее «стало»), "volumes": тома верхней правки,
    "location", "was", "shall"}]. Своя правка по тому — со своими «где»/«было» («где» — верхнее, если своего нет;
    «было» — только своё). v0.58 (Т9–Т11: таблица ответов печатала верхнее «стало», когда в тома шли только правки по
    томам — у 15 из 75 ответов примера)."""
    try:
        from ..pipeline.volumes import shall_parts
        parts = shall_parts(a)
    except Exception:  # noqa: BLE001 — без модуля томов: как раньше, одно верхнее поле
        top = (a.get("edit_shall") or "").strip()
        parts = [("", top, "edit_shall")] if top else []
    ve = a.get("volume_edits") or {}
    own = [str(t) for t, _s, _f in parts if t]
    out: list[dict] = []
    for tok, s, _f in parts:
        if tok:
            e = ve.get(tok) if isinstance(ve.get(tok), dict) else {}
            out.append({"volume": str(tok), "volumes": [str(tok)], "shall": s,
                        "location": (e.get("edit_location") or a.get("edit_location") or "").strip(),
                        "was": (e.get("edit_was") or "").strip()})
        else:
            from ..pipeline.legacy_destination import effective
            tvs = effective(a)
            from ..pipeline.volumes import cleared_shall
            out.append({"volume": "", "volumes": [t for t in tvs if t not in own and not cleared_shall(a, t)], "shall": s,
                        "location": (a.get("edit_location") or "").strip(), "was": (a.get("edit_was") or "").strip()})
    return out


# колонка ИСТОЧНИК: «раздел: OOS; файл: …» (common.source_ref_lines пишет код раздела как есть) — после «раздел:»
# код однозначен, поэтому по-русски и двухбуквенные; имя файла не трогается
_SEC_RU_ALL = {**_SEC_RU, "PZ": "ПЗ", "AR": "АР", "KR": "КР", "PB": "ПБ", "SM": "СМ", "OTHER": "прочее"}
_SRC_SEC_RX = re.compile(r"(раздел:?\s+)([A-Z]{2,6})(?=[;,\s)]|$)")


def _sources_ru(a: dict) -> str:
    issue = _issue(a)
    if issue and issue.sources:
        return "\n".join(s.line for s in issue.sources) + "\nПервоисточники в комплект не входят."
    lines = source_ref_lines(a)
    if issue is not None:
        # В обычном экспорте три ссылки, в комплекте сохраняем все источники.
        sources = a.get("sources") or []
        for source in sources[3:]:
            lines.extend(source_ref_lines({"sources": [source]}))
    return "\n".join(_SRC_SEC_RX.sub(lambda m: m.group(1) + _SEC_RU_ALL.get(m.group(2), m.group(2)), x)
                     for x in lines)
# узкий/неразрывный пробел и неразрывный дефис → обычные: ИИ пишет «№ 0456/23-01» то с узким пробелом, то с обычным,
# и сущность из «стало» не находилась в «не хватает данных» (Т8, №10). Замена знак в знак — длина не меняется
_ODD_CHARS = str.maketrans({"\u00a0": " ", "\u202f": " ", "\u2009": " ", "\u2007": " ", "\u2011": "-"})
_W = "0-9A-Za-zА-Яа-яЁё"
# короткие формы сущности в других полях ответа: «№ 0456/23-01 от 15.06.2023» → «№ 0456/23-01»,
# «ООО «ЭкоТех»» → «ЭкоТех»» в кавычках; Т8 (перекрёстная проверка): реквизит с названием документа —
# «Протокол № 12 от 01.02.2023» → «№ 12 от 01.02.2023» и «Протокол № 12» (в тексте «протоколу № 12 от …»)
_REQ_DATE_RX = re.compile(r"^((?:[А-ЯЁA-Zа-яёa-z]+\.?\s+){1,4})?((?:№|N)\s*[^\s,;]*\d[^\s,;]*)\s+от\s+\S")
_REQ_NUM_RX = re.compile(r"^(?:[А-ЯЁA-Zа-яёa-z]+\.?\s+){1,4}((?:№|N)\s*[^\s,;]*\d[^\s,;]*)$")
# v0.63, круг 5: организация в кавычках “…”, „…“, ‟…”, ‘…’, ‚…‘ — та же короткая форма (название в тех же кавычках)
_ORG_FORM_RX = re.compile(r"^(?:ООО|ОАО|ЗАО|ПАО|АО|ФГБУ|ФГАУ|ФГБНУ|ФБУ|ФБУЗ|ФГУП|ГУП|МУП|ГБУ|ГКУ|ИП)\s*"
                          r"([«»\"“„‟‘‚‛‹][^«»\"“”„‟‹›\n]{2,80}[»«\"”“’‘›])$")
# составное обозначение: «ФЗ № 7‑ФЗ», «№ 2409‑р» — буквенный хвост после дефиса часть обозначения: пометка
# ставится после него, а не внутрь (перекрёстная проверка Т8: «ФЗ № 7 [⚠ …]-ФЗ»)
_SUFFIX_RX = re.compile(rf"[\-–][A-Za-zА-Яа-яЁё]+(?![{_W}])")
# за датой закона — «г.» и номер закона: пометка после «… от 10.01.2002 № 7‑ФЗ», а не между датой и номером
_LAW_TAIL_RX = re.compile(r"(?:\s*г(?:ода|\.|(?![А-Яа-яЁё])))?(?:\s*(?:№|N)\s*\d[\w/\-–]*)?")
# линейно (Т9, ревизия кода): два «\s*» подряд давали квадратичный откат на длинном пробельном хвосте
_PDK_AFTER_RX = re.compile(r"\s*(?:(?:доли|долей)\s*)?ПДК", re.I)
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


_QFOLD_LAST: list = [None, None]


def _qfold(t: str) -> str:
    """v0.63, круг 5: копия текста, где парные “…”, „…“, ‘…’ записаны как «…» (docx_writer.quote_fold; места знаков те
    же) — по ней ищется закрывающая кавычка названия. Последний текст — из памяти (одно поле — много пометок)."""
    if _QFOLD_LAST[0] is t:
        return _QFOLD_LAST[1]
    from .docx_writer import quote_fold         # круг 6 (R4-07): без «except» — сбой свёртки не прячется
    f = quote_fold(t)
    _QFOLD_LAST[0], _QFOLD_LAST[1] = t, f
    return f


def _variants(e: str) -> list[str]:
    """Сущность и её короткие формы: «№ … от …» → «№ …» (от 3 цифр), «Протокол № 12 от …» → «№ 12 от …» и
    «Протокол № 12», «Протокол № 0456/23-01» → «№ 0456/23-01», «ООО «ЭкоТех»» → «ЭкоТех»»."""
    out = [e]
    if _b_label(e):
        return out                              # v0.62, аудит B: метка «<запись> (дата не подтверждена)» — без коротких форм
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
    bl = _b_label(e)
    if bl:
        # v0.62, аудит B: «№ 7794 от 04.12.2025 (дата не подтверждена)» — ищется сама запись, пометка — после неё
        rec = re.escape(bl[0])
        # R-F-04 (итоговая проверка): шифр, за которым сразу идёт расширение файла («001-20С-ИЭИ.pdf»), — имя файла, а не
        # шифр в тексте (так считает и сторож, docx_writer._b_shifr): пометка имя файла не разрывает
        ext = r"(?!\.[A-Za-z]{2,4}\b)" if bl[1].startswith("шифр") else ""
        # v0.63 (B, п. 1а): метка номера без даты («№ пр-05-6132 (… у другого органа …)») — не у того же номера в записи
        # с датой («… № пр-05-6132 от 08.12.2025»): та запись проверена отдельно
        if bl[1].startswith("номер есть в источниках") and " от " not in bl[0]:
            ext = r"(?!,?\s*от\s*\d)"
        rx = re.compile((rf"(?<![{_W}])" if bl[0][:1].isalnum() else "") + rec + (rf"(?![{_W}])" if bl[0][-1:].isalnum() else "")
                        + ext)
        return [(mm.start(), mm.end(), mm.end(), "b:" + bl[1]) for mm in rx.finditer(t)]
    m = re.match(r"название документа «(.+?)»?$", e)
    if m:
        out = []
        tq = _qfold(t)                          # круг 5: закрывающая кавычка названия — и ”, и “ (в „…“), и ’
        for mm in re.finditer(re.escape(m.group(1)), t, re.I):
            j = tq.find("»", mm.end())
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
    # v0.63, круг 4 (R3-03): принятые места не пересекаются, поэтому новое место может пересечься только с соседями по
    # началу — они ищутся делением пополам. Раньше каждое место сверялось со ВСЕМИ принятыми: одна пометка с тысячами
    # вхождений в сбойном тексте (название методики, повторённое в каждой фразе) давала квадратичное время сдаточных
    starts: list[int] = []
    ends: list[int] = []
    for v in sorted({v for e in ents for v in _variants(e)}, key=len, reverse=True):
        for s, e, p, kind in _ent_spans(t, v):
            i = bisect.bisect_right(starts, s)
            if (i > 0 and ends[i - 1] > s) or (i < len(starts) and starts[i] < e):
                continue
            starts.insert(i, s)
            ends.insert(i, e)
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
    # v0.63, круг 3 (решение по R63-05): запись, которую эксперт подтвердил («реквизит верен»), заглушкой не заменяется —
    # остаётся в тексте с пометкой «… — реквизит подтверждён экспертом» (предупреждение во всех документах). Реквизит,
    # который эксперт вписал в «стало» САМ (в тексте ИИ его не было), тоже не стирается — и когда статус ответа уже не
    # «edited» (после правки эксперт принял место: accept_placement ставит «accepted»); пометка у него прежняя
    conf = _confirmed_spans(t, ents, a)
    own = _expert_spans(t, ents, a)
    # третья допроверка (R4-06): каждое место сверялось со ВСЕМИ местами подтверждённых и вписанных экспертом записей
    # (_span_in) — подтверждённая запись, повторённая в сбойном тексте тысячи раз, давала «места × места» (240 тыс.
    # знаков — 38 с на одну разметку). Теперь места записей — карта знаков текста (_span_mask), сверка — по ней
    if a.get("status") != "edited":
        keep = _span_mask(conf + own, len(t))
        t = _defuse(t, [o for o in occ if not _in_mask(o, keep)])
        occ = _occurrences(t, ents)             # что осталось после замены: нормативы, составные, метки
        conf = _confirmed_spans(t, ents, a)
        own = _expert_spans(t, ents, a)
    m_conf, m_own = _span_mask(conf, len(t)), _span_mask(own, len(t))
    # v0.63, круг 4 (R3-03): пометки ставятся с конца, и каждая вставка копировала ВЕСЬ текст — тысячи вхождений одной
    # пометки в сбойном тексте давали время «вхождения × длина». Теперь работа идёт в окне: full[:cut] — ещё не тронутое
    # начало текста (не копируется), t — рабочее окно от позиции cut (места в нём — относительно cut), tail — готовые
    # куски правее окна. Окну хватает _MARK_LEFT знаков левее записи (обычная сущность, накрывающая запись с меткой,
    # — _plain_end) и _MARK_LOOK знаков правее (пометка у того же места, уже стоящая пометка длиной до 600 знаков)
    from .normative_links import disputed_labels
    disputed = disputed_labels(t, a)
    full, cut, tail = t, len(t), []
    t = ""
    for _s, _e, p, _k in sorted(occ, key=lambda o: o[2], reverse=True):
        ok = MARK_CONF_TAIL if _in_mask((_s, _e), m_conf) else ""
        mine = _in_mask((_s, _e), m_own)
        lo = max(0, min(_s, p) - _MARK_LEFT)
        if lo < cut:
            t = full[lo:cut] + t
            cut = lo
        if len(t) > 2 * _MARK_LOOK:
            tail.append(t[_MARK_LOOK:])
            t = t[:_MARK_LOOK]
        _s, _e, p = _s - cut, _e - cut, p - cut
        if _k.startswith("b:"):
            # v0.62, аудит B: дата документа/акта не подтверждена — заглушка только на дате (не в тексте эксперта) и пометка
            # «[⚠ дата не подтверждена]»; шифр документа — пометка с обоими шифрами, запись остаётся
            note = _k[2:]
            if ok:
                t = _put_mark(t, p, f"[⚠ {note}{ok}]")
                continue
            if a.get("status") != "edited" and note.startswith("дата") and t[p:p + 3] != " [⚠" and not mine:
                try:
                    from .docx_writer import b_defuse_record
                    new = b_defuse_record(t[_s:_e], note)
                    t = t[:_s] + new + t[_e:]
                    p = _s + len(new)
                except Exception as e:  # noqa: BLE001 — без заглушки: только пометка
                    print(f"[сдаточные] заглушка на неподтверждённой дате не поставлена (осталась пометка): "
                          f"{str(e)[:200]}", flush=True)
            if note.startswith("название акта не совпадает"):
                # v0.63 (B, п. 1б): тот же акт назван сторожем и целиком («Приказ … от Д № N» — нет в источниках, Пример
                # №75): метка названия занимает его место (она длиннее), и «нет в источниках» терялось — одна пометка с
                # обеими причинами, после всей ссылки
                pe = _plain_end(t, ents, _s, _e)
                if pe is not None and pe > p:    # «приказ … № N от Д»: пометка — после даты, а не между номером и датой
                    mm = re.match(r" ?\[⚠ ([^\[\]]*)\]", t[pe: pe + 600])
                    if mm is not None:           # пометка там уже стоит (повторная разметка) — причина дописывается один раз
                        if note not in mm.group(1):
                            j = pe + mm.end() - 1
                            t = t[:j] + "; " + note + t[j:]
                        continue
                    p = pe
                if pe is not None:
                    note = "нет в источниках; " + note
            t = _put_mark(t, p, f"[⚠ {note}]")
            continue
        mark = "[⚠ проверьте применимость по источнику]" if t[_s:_e] in disputed else MARK_ENT
        t = _put_mark(t, p, mark[:-1] + ok + "]" if ok else mark)
    return full[:cut] + t + "".join(reversed(tail))


MARK_CONF_TAIL = " — реквизит подтверждён экспертом"
_MARK_LEFT, _MARK_LOOK = 1024, 8192


def _confirmed_spans(t: str, ents: list[str], a: dict) -> list[tuple[int, int]]:
    """Места записей, которые эксперт подтвердил («реквизит верен», answers.json: confirmed_requisites) — в этом тексте."""
    if not a.get("confirmed_requisites"):
        return []
    try:
        from .docx_writer import req_confirmed
    except Exception:  # noqa: BLE001
        return []
    out: list[tuple[int, int]] = []
    for e in ents:
        try:
            if not req_confirmed(a, t, e):
                continue
        except Exception as ex:  # noqa: BLE001 — сбой сверки: запись остаётся неподтверждённой (строже)
            print(f"[сдаточные] №{a.get('number')}: подтверждение реквизита не проверено: {str(ex)[:160]}", flush=True)
            continue
        for v in _variants(e):
            out += [(s, e_) for s, e_, _p, _k in _ent_spans(t, v)]
    return out


def _expert_spans(t: str, ents: list[str], a: dict) -> list[tuple[int, int]]:
    """Места реквизитов, которые эксперт вписал в «стало» сам (answers.json: ai_shall — текст ИИ поля при первой правке; в
    нём записи не было), — в этом тексте. Ответ без ai_shall (не правлен или правлен до v0.63) — []: всё «от ИИ»."""
    if not a.get("ai_shall"):
        return []
    try:
        from .docx_writer import requisite_checks
        mine = {_nz(str(c.get("ent") or "")).strip() for c in requisite_checks(a) if c.get("state") == "expert"}
    except Exception as ex:  # noqa: BLE001 — сбой сверки: запись остаётся «от ИИ» (строже)
        print(f"[сдаточные] №{a.get('number')}: реквизиты, вписанные экспертом, не определены: {str(ex)[:160]}", flush=True)
        return []
    out: list[tuple[int, int]] = []
    for e in ents:
        if e in mine:
            for v in _variants(e):
                out += [(s, e_) for s, e_, _p, _k in _ent_spans(t, v)]
    return out


def _span_in(o, spans: list[tuple[int, int]]) -> bool:
    return any(o[0] < e and s < o[1] for s, e in spans)


def _span_mask(spans: list[tuple[int, int]], n: int) -> "bytearray | None":
    """Карта знаков текста длиной n, занятых местами spans (None — мест нет): сверка места с тысячами мест без перебора."""
    if not spans:
        return None
    m = bytearray(n + 1)
    for s, e in spans:
        s, e = max(0, s), min(n, e)
        if s < e:
            m[s:e] = b"\x01" * (e - s)
    return m


def _in_mask(o, mask: "bytearray | None") -> bool:
    """Место o = (начало, конец, …) пересекается с одним из мест карты — то же, что _span_in по списку мест."""
    return mask is not None and mask.find(1, max(0, o[0]), max(0, o[1])) >= 0


def _plain_end(t: str, ents: list[str], s: int, e: int) -> int | None:
    """Место пометки обычной сущности (ссылка, реквизит — не метка детектора), которая накрывает кусок [s, e) текста."""
    for x in ents:
        if _b_label(x) or x.startswith(("название документа", "дата закона")):
            continue
        for v in _variants(x):
            for s2, e2, p2, _k in _ent_spans(t, v):
                if s2 < e and s < e2:
                    return p2
    return None


def _b_label(e: str):
    """Метка аудита B (docx_writer.b_label_split) → (запись, пометка) или None."""
    try:
        from .docx_writer import b_label_split
        return b_label_split(e)
    except Exception:  # noqa: BLE001
        return None


def _canon_num(raw: str) -> str:
    t = re.sub(r"\s", "", raw).replace(",", ".")
    return t.rstrip("0").rstrip(".") if "." in t else t


# ЧИСЛО С ПОДПИСЬЮ И ПИКЕТ (Т9-А, ревизия кода): метки детектора «2 (служащих — 2)» (однозначное число с подписью,
# volumes.unsupported_numbers) и «120 (пикетаж км 41+120)». Пометка искалась по одному числу: «[⚠ число не
# подтверждено]» вставало у постороннего «2» («в 2 смены», «по ПК 2», «табл. 2»), а у самого «служащих — 2,» (запятая
# после числа) не ставилось; у пикета — у любого «120». Теперь место ищется по подписи (то же слово, первые 4 буквы,
# число вплотную — как volumes._labelled_hits) и по всему пикету «км 41+120»
_CAPTION_LABEL_RX = re.compile(r"^(\d+(?:[.,]\d+)?)\s*\(([А-Яа-яЁёA-Za-z][А-Яа-яЁёA-Za-z\-]{2,40})\s+[—–-]\s+\1\)$")
_PICKET_LABEL_RX = re.compile(r"^[\d.,]+\s*\(пикетаж\s+(?:(?:км|ПК)\s+)?(\d{1,4})\+([\d.,]+)\)$", re.I)


def _bound_label(lab) -> tuple[str, str, str] | None:
    """Метка «N (подпись — N)» → ("cap", N, подпись); «M (пикетаж км K+M)» → ("pk", K, M); иначе None."""
    s = _nz(str(lab or "")).strip()
    m = _CAPTION_LABEL_RX.match(s)
    if m:
        return "cap", m.group(1), m.group(2)
    m = _PICKET_LABEL_RX.match(s)
    if m:
        return "pk", m.group(1), m.group(2)
    return None


def _bound_spots(t: str, masked: str, a: dict) -> list[int]:
    """Концы чисел с подписью и пикетов из меток детектора — места пометки «[⚠ число не подтверждено]»."""
    labs, side = _labels_wo_filled(a)                 # v0.59b, Т14а, п.2: без чисел, подставленных программой
    for lst in side.values():
        labs += list(lst or [])
    out: list[int] = []
    low = t.lower().replace("ё", "е")
    for b in dict.fromkeys(filter(None, (_bound_label(x) for x in labs))):
        kind, x, y = b
        if kind == "pk":
            prx = re.compile(r"(?<![\d.,+])" + re.escape(x) + r"\s*\+\s*" + re.escape(y) + r"(?![\d+]|[.,]\d)")
            out += [m.end() for m in prx.finditer(t)]
            continue
        nrx = re.compile(r"(?<![\d.,])" + re.escape(x) + r"(?!\d|[.,]\d)")
        stem = y.lower().replace("ё", "е")[:4]
        for sm in re.finditer(r"(?<![а-яa-z])" + re.escape(stem) + r"[а-яa-z]*", low):
            # у каждой подписи — ОДНО число, по силе связи (Т9fix, проверка Y2: в «Из 2 служащих 2 в смену» пометка
            # вставала у «2 в смену» — бралось первое число ПОСЛЕ подписи, даже без знака между ними):
            # 1) после подписи через «—», «:», «=», «|» — форма самого детектора (volumes._num_label);
            # 2) вплотную перед подписью, через пробел — «2 служащих»;
            # 3) вплотную после подписи, через пробел — «служащих 2».
            # Через запятую/точку число не привязывается: в «МОП — 2, служащих» двойка — МОП
            nxt = next((m for m in nrx.finditer(t, sm.end(), min(len(t), sm.end() + 16))), None)
            gap_after = t[sm.end():nxt.start()] if nxt else ""
            prv = None
            for m in nrx.finditer(t, max(0, sm.start() - 12), sm.start()):
                prv = m                                                # ближайшее к подписи
            if nxt and _CAP_SEP_RX.fullmatch(gap_after):               # «служащих — 2», «МОП: 2», «| МОП | 2 |»
                hit = nxt
            elif prv and _CAP_WS_RX.fullmatch(t[prv.end():sm.start()]):  # «2 служащих»
                hit = prv
            elif nxt and _CAP_WS_RX.fullmatch(gap_after):              # «служащих 2»
                hit = nxt
            else:
                hit = None
            if hit is not None and masked[hit.start():hit.end()] == t[hit.start():hit.end()]:
                out.append(_unit_end(t, masked, hit.end()))
    return out


# промежуток между подписью и её числом (_bound_spots): только пробелы — или один знак «—», «–», «-», «:», «=», «|»
# (после закрывающей кавычки/скобки подписи)
_CAP_WS = "[ \t    ]"
_CAP_WS_RX = re.compile(rf"{_CAP_WS}+")
_CAP_SEP_RX = re.compile(rf"[»\"”)]?{_CAP_WS}*[—–\-:=|]{_CAP_WS}*")


def _unit_end(t: str, masked: str, e: int) -> int:
    """Конец числа вместе с единицей («2 чел.» в «служащие — 2 чел., МОП»): пометка после единицы, как у прочих."""
    try:
        from ..pipeline.volumes import _UNIT_AFTER_RX
    except Exception:  # noqa: BLE001
        return e
    um = _UNIT_AFTER_RX.match(masked[e:e + 14])
    if not um:
        return e
    end = e + um.end()
    tail = _UNIT_TAIL_RX.match(t, end)
    if tail:
        return tail.end()
    if (t[end:end + 1] == "." and t[end - 1:end].isalpha() and not t[end + 1:end + 2].isdigit()
            and not _sentence_end(t, end)):
        end += 1
    return end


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
    uns, side = _labels_wo_filled(a)                  # v0.59b, Т14а, п.2: без чисел, подставленных программой (№12)
    for lab in uns:
        s = str(lab).strip()
        if s.endswith(_CALC_SUFFIX):
            p = parse(s[:-len(_CALC_SUFFIX)])
            if p:
                calc.add(p[0])
        elif _bound_label(s):
            continue                      # число с подписью / пикет — ищется по подписи (_bound_spots)
        else:
            p = parse(s)
            if p:
                unconf.add(p)
    for lst in side.values():
        for lab in lst or []:
            if _bound_label(lab):
                continue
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
    # v0.58, Т13в, п.4: число внутри формулы («8,72*0,000001*bэ», «(1,31/(1+Тог/273))») и шифра/имени файла
    # («001-20С-ИЭИ.pdf») — не значение: пометка разрывала бы шифр и формулу. Число с единицей — значение (размер
    # «445×435 м» — как раньше)
    if not unit_after and _in_formula(t, s, e):
        return True
    if nxt and nxt in _DIM and t[e + 1:e + 2].isdigit():
        return True
    if b and b in _DIM and s >= 2 and t[s - 2].isdigit():
        return False
    if b.isalpha():
        return True
    if b in ("-", "–") and s >= 2 and t[s - 2].isalpha():
        return True
    if _in_code(t, s, e):
        return True
    return nxt.isalpha() and not unit_after


# v0.58, Т13в, п.4: шифр документа и имя файла — слитная цепочка «букв/цифр» через «-», «/», «.», «_» с буквами в ней
# («001-20С-ИЭИ.pdf», «002-20/С-ИЭИ», «У05-7460», «Тог/273»): число внутри — часть шифра, а не значение. Диапазон
# «10-20 м» (одни цифры) — значения
_CODE_TOKEN_RX = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+(?:[-–/._][0-9A-Za-zА-Яа-яЁё]+)+")
# знак формулы вплотную к числу: «Qог=8,72*0,000001*bэ*Рэ/(1,31/(1+Тог/273))» (не «т/год» — единица отдельно);
# скобка — только вместе со знаком действия с другой стороны («(1,31/», «(1+Тог»): «(0,8)» — значение в скобках
_FORMULA_OPS = "*/×^"


def _in_code(t: str, s: int, e: int) -> bool:
    """Число t[s:e] — внутри шифра/имени файла (см. _CODE_TOKEN_RX): в цепочке есть буквы, и число соединено с ней
    знаком «-», «/», «.», «_» без пробела."""
    if not ((s > 0 and t[s - 1] in "-–/._" and s >= 2 and t[s - 2].isalnum())
            or (e < len(t) and t[e] in "-–/._" and t[e + 1:e + 2].isalnum())):
        return False
    lo = max(0, s - 60)
    for m in _CODE_TOKEN_RX.finditer(t, lo, min(len(t), e + 60)):
        if m.start() <= s and e <= m.end():
            tok = m.group(0)
            # «1,31» — запятая дробной части в цепочку не входит: само число — вплотную к цепочке
            return bool(re.search(r"[A-Za-zА-Яа-яЁё]", tok)) and not re.fullmatch(r"[\d.,]+", tok)
    return False


def _in_formula(t: str, s: int, e: int) -> bool:
    """Число t[s:e] стоит в формуле: вплотную к нему знак действия или скобка формулы («*0,000001*», «(1,31/(»,
    «/273)»); «+» — только между числом и буквой/скобкой («1+Тог»), не пикет «73+00»."""
    b = t[s - 1] if s > 0 else ""
    n = t[e] if e < len(t) else ""
    if (b and b in _FORMULA_OPS) or (n and n in _FORMULA_OPS):
        return True
    plus_r = n == "+" and bool(t[e + 1:e + 2]) and (t[e + 1].isalpha() or t[e + 1] == "(")
    plus_l = b == "+" and s >= 2 and (t[s - 2].isalpha() or t[s - 2] in ")(")
    if plus_r or plus_l:
        return True
    return b == "(" and n == "+"                   # «(1+2)…»; «(0,8)», «(10-20 м)» — значения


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
    uns_, side = _labels_wo_filled(a)                 # v0.59b, Т14а, п.2: без чисел, подставленных программой
    bound = any(_bound_label(x) for x in uns_ + [y for lst in side.values() for y in (lst or [])])
    if not (unconf or calc or bound):
        return text
    try:
        from ..pipeline.volumes import _NUM_TOK_RX, _UNIT_AFTER_RX, _mask_not_values, _num_unit_pairs
    except Exception:  # noqa: BLE001
        return text
    t = _nz(text)
    masked = _blank_end_dots(_mask_not_values(t))
    # v0.63, круг 2 (R3-10): пометка страницы «[⚠ значение 63,08 т на стр. … не найдено — сверить]» сама называет число —
    # это не значение текста: внутри неё числа не помечаются (иначе пометка вставала бы внутрь пометки)
    if "[⚠ значени" in t and len(masked) == len(t):
        for mm in _PREF_MARK_RX.finditer(t):
            masked = masked[:mm.start()] + " " * (mm.end() - mm.start()) + masked[mm.end():]
    # число с подписью и пикет — у самого значения, по подписи (Т9-А): «служащих — 2 [⚠ …],», не «в 2 [⚠ …] смены»
    spots = _bound_spots(t, masked, a) if bound else []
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
    ins += [(p, MARK_NUM) for p in spots]
    if not ins:
        return text
    for pos, kind in sorted(set(ins), reverse=True):
        t = _put_mark(t, pos, kind)
    return t


def mark_text(text: str, a: dict, *, numbers: bool = True) -> str:
    """Пометки сдаточного текста: выдумки (C1) и неподтверждённые/расчётные числа (C2). Т9: код ФККО после
    «№» — не номер документа (fkko_not_number). v0.58b (Т13): реквизит тома, заменённый неподтверждённым, и значение
    параметра ИЗА, которого нет в строке ИЗА тома, — своими пометками (_mark_t13)."""
    # v0.63, круг 2 (R3-10): уже стоящая пометка страницы (повторный вызов) называет число — на время пометок, которые
    # ищут в тексте значения и реквизиты, она заменяется знаком-заглушкой, чтобы пометка не встала внутрь пометки
    held: list[str] = []

    def _hold(mm) -> str:
        held.append(mm.group(0))
        return "\x00" + chr(0xE000 + len(held) - 1) + "\x00"
    if text and "[⚠ значени" in text and text.count("[⚠ значени") < 6000:
        text = _PREF_MARK_RX.sub(_hold, text)
    t = _mark_filled(_mark_t13(_mark_unconfirmed(fkko_not_number(text), a), a), a)
    if held:
        t = re.sub("\x00([-])\x00", lambda mm: held[min(ord(mm.group(1)) - 0xE000, len(held) - 1)], t)
    t = _mark_pref(t, a)                         # v0.63 (A-13): ссылка «том X, стр. N» не подтверждена страницей —
    #                                              до пометки тома: та встаёт внутрь ссылки («том 6.2 [⚠ …] (стр. 81)»)
    t = _mark_fvol(t, a)                         # v0.62 (A-03): ссылка на другой том ООС
    t = _mark_foreign(t)                        # v0.62, аудит B-12: посторонние письменности в тексте ИИ
    t = _mark_stale(t)                          # v0.62, R_B (R-03): норматив заменён/отменён по справочнику программы
    return _mark_numbers(t, a) if numbers else t


MARK_FVOL = "[⚠ другой том ООС]"
MARK_FVOL_SOFT = "[? другой том — проверить ссылку]"     # R-A-07: ПК томов по титулам не известен
_FVOL_NUM = r"\d+(?:\.\d+)+"
_FVOL_CHAIN_RX = re.compile(r"(?<![А-Яа-яЁё])[Тт]ом(?:ах|ами|ам|ов|[аеу])?\s*(?:№\s*)?(" + _FVOL_NUM +
                            r"(?:\s*(?:,|;|и|[-–—])\s*" + _FVOL_NUM + r")*)")


_STANDING_MARK_RX = re.compile(r"\[[◈⚠?][^\[\]\n]{0,400}\]")       # пометка программы, уже стоящая в тексте


def _mark_fvol(t: str, a: dict) -> str:
    """v0.62 (A-03): «Том 6.2 [⚠ другой том ООС], приложение 4.2» — после номера тома ООС из foreign_volume_refs
    ответа (не том-адресат и не том замечания). Поля нет (ответ прежней версии) — текст как есть.
    Доработка R-A-07: том с неизвестным ПК (foreign_volume_soft) — мягкая пометка MARK_FVOL_SOFT."""
    refs = {str(x) for x in (a.get("foreign_volume_refs") or [])}
    soft = {str(x) for x in (a.get("foreign_volume_soft") or [])} - refs
    if not t or not (refs or soft):
        return t
    ins: dict[int, str] = {}
    # R-F-03 (итоговая проверка): внутри уже стоящих пометок «[◈ подставлено из …: том 6.3, стр. 22 — проверить]»,
    # «[⚠ …]», «[? …]» том не помечается — иначе пометка вставала внутрь пометки
    marks = [(mm.start(), mm.end()) for mm in _STANDING_MARK_RX.finditer(t)]
    for m in _FVOL_CHAIN_RX.finditer(t):
        base = m.start(1)
        for nm in re.finditer(r"(?<![\d.])" + _FVOL_NUM + r"(?![\d])", m.group(1)):
            if any(s <= base + nm.start() < e for s, e in marks):
                continue
            if nm.group(0) in refs or nm.group(0) in soft:
                ins[base + nm.end()] = MARK_FVOL if nm.group(0) in refs else MARK_FVOL_SOFT
    for pos in sorted(ins, reverse=True):
        if not t[pos:].startswith(" " + ins[pos]):
            t = t[:pos] + " " + ins[pos] + t[pos:]
    return t


MARK_PREF_SAMPLE = "[⚠ значение … на стр. N тома X не найдено — сверить]"   # круг 2 (R3-10): пометка называет значение
_PREF_MARK_RX = re.compile(r"\[⚠ значени[ея] [^\[\]\n]{0,400}\]")


def _pref_label(r: dict) -> str:
    try:
        from ..pipeline.volumes import page_ref_brief
        return page_ref_brief(r)                 # круг 2 (R3-10): и в строке состояния названо, что не найдено
    except Exception:  # noqa: BLE001
        return f"том {r.get('vol')}, стр. {', '.join(str(p) for p in (r.get('pages') or []))}"


def _mark_pref(t: str, a: dict) -> str:
    """v0.63 (A-13, п. 3): «В том 6.2 (стр. 81-82) [⚠ значение 63,08 т на стр. 81–82 тома 6.2 не найдено — сверить] …» —
    после ссылки ИИ на страницу, которую страница не подтверждает (перепроверка: volumes.page_refs_unconfirmed → поле ответа
    page_refs_unconfirmed). Поля нет — текст как есть; внутри уже стоящих пометок не ставится; повторно не ставится."""
    recs = [r for r in (a.get("page_refs_unconfirmed") or []) if isinstance(r, dict) and r.get("ref")]
    if not t or not recs:
        return t
    try:
        from ..pipeline.volumes import page_ref_mark
    except Exception:  # noqa: BLE001
        return t
    ins: dict[int, str] = {}
    marks = [(mm.start(), mm.end()) for mm in _STANDING_MARK_RX.finditer(t)]
    for r in recs:
        ref, after = str(r["ref"]), str(r.get("after") or "")
        hits, pos = [], t.find(ref)
        while pos >= 0 and len(hits) < 20:
            if not any(s <= pos < e for s, e in marks):
                hits.append(pos)
            pos = t.find(ref, pos + len(ref))
        # место — по тексту ЗА ссылкой (без пометок, которые уже встали рядом); та же ссылка в другом предложении, где
        # она не проверялась, не помечается; текст за ссылкой изменён — помечается, если ссылка в тексте одна
        want = re.sub(r"\s+", " ", after).strip()[:15]
        exact = [p for p in hits if want and re.sub(r"\s+", " ", _STANDING_MARK_RX.sub(
            "", t[p + len(ref): p + len(ref) + 300])).strip().startswith(want)]
        for p in exact or (hits if not want or len(hits) == 1 else []):
            ins[p + len(ref)] = page_ref_mark(r)
    for pos in sorted(ins, reverse=True):
        if not t[pos:].startswith(" " + ins[pos]):
            t = t[:pos] + " " + ins[pos] + t[pos:]
    return t


# ─────────────── v0.59 (fill): значение, подставленное программой вместо заглушки ИИ ───────────────
MARK_FILL = "[◈ подставлено из {src} — проверить]"


def fill_source_text(r: dict) -> str:
    """v0.59b, Т14а, п.3: ОДИН формат источника подставленного значения во всех сдаточных («Ответы», ТАБЛИЦА, перечень,
    «_РУЧНЫЕ_ПРАВКИ», выноски PDF, карточка): «из «было»: том 6.1, стр. 101» / «из источника ответа: ПОС1_том 5.1.3,
    стр. 100»; без страницы — без «, стр.»; без имени источника — только вид («из «было»»). Раньше docx_writer писал
    «из том 6.1, стр. 101» (без вида, с ошибкой падежа), answers_table — «из «было»: том 6.1, стр. 101»."""
    how = "«было»" if "было" in str(r.get("how") or "") else "источника ответа"
    src = re.sub(r"\s+", " ", str(r.get("source") or "")).strip()[:90]
    pg = str(r.get("page") or "").strip()
    return how + (f": {src}" if src else "") + (f", стр. {pg}" if pg else "")


def fill_mark_text(r: dict) -> str:
    """«[◈ подставлено из «было»: том 6.1, стр. 101 — проверить]» — пометка у подставленного значения (общая)."""
    return MARK_FILL.format(src=fill_source_text(r))


def _fill_mark(r: dict) -> str:
    return fill_mark_text(r)


_FILL_SRC_LEGACY_RX = re.compile(r"\(из («было»|источника ответа), ")


def fill_source_legacy(text: str) -> str:
    """Ревью v0.59b (F13): тексты, СОХРАНЁННЫЕ в answers.json перепроверкой v0.59.0 (приставка «ПРАВКА НЕ ЗАВЕРШЕНА —
    требуется: …» в ответе, overclaim_reason), писали источник через запятую — «(из «было», том 6.1, стр. 101)»; на
    выходе (Ответы, ТАБЛИЦА, карточка) приводятся к общему виду «(из «было»: том 6.1, стр. 101)». Новые тексты
    программа пишет сразу в общем виде (filled_records_text)."""
    return _FILL_SRC_LEGACY_RX.sub(lambda m: "(из " + m.group(1) + ": ", text) if text else text


def filled_records_text(recs: list, n: int = 3) -> str:
    """Ревью v0.59b (F13, п.3): ««<номер сертификата>» → «РОСС RU.CG04.H00023» (из «было»: том 6.1, стр. 29); …» —
    записи подстановки для причины «правка не завершена», «Что сделать» ТАБЛИЦЫ и строки «◈ ПОДСТАВЛЕНО ПРОГРАММОЙ»
    в «Ответах» — источник в том же виде (fill_source_text), что у пометки «[◈ …]», статуса «в томе», перечня и PDF
    (docx_writer.filled_note). Раньше здесь был volumes.filled_text — «(из «было», том 6.1, стр. 29)» через запятую,
    и в одной строке ТАБЛИЦЫ стояли оба написания."""
    parts = []
    for r in recs[:n]:
        if not isinstance(r, dict):
            continue
        src = fill_source_text(r)
        parts.append(f"«{str(r.get('placeholder') or '')[:40]}» → «{str(r.get('value') or '')[:60]}»" +
                     (f" (из {src})" if src else ""))
    return "; ".join(parts) + (f" и ещё {len(recs) - n}" if len(recs) > n else "")


def filled_numbers(a: dict) -> set[str]:
    """v0.59b, Т14а, п.2 (6.1 №12): канонические числа значений, которые программа подставила вместо заглушек ИИ
    (filled_values / filled_values_volume). Они стоят в томе или в источнике на указанной странице — «не
    подтверждёнными» быть не могут; метки детектора на них (у №12 «0,213467 м3/с» осталось в unsupported_numbers_side
    задания расчётчику — перепроверка снимает их только у списка «стало») при пометках и флагах не учитываются.
    Иначе рядом стояли «[◈ подставлено из … — проверить]» и «[⚠ число не подтверждено]» у одного числа."""
    try:
        from ..pipeline.volumes import _NUM_TOK_RX, filled_records
    except Exception:  # noqa: BLE001
        return set()
    out: set[str] = set()
    for r in filled_records(a):
        m = _NUM_TOK_RX.match(_nz(str(r.get("value") or "")).strip())
        if m:
            out.add(_canon_num(m.group(0)))
    return out


def _labels_wo_filled(a: dict) -> tuple[list, dict]:
    """Метки детектора чисел ответа (unsupported_numbers, unsupported_numbers_side) без чисел, подставленных программой
    (filled_numbers) — для пометок «[⚠ число не подтверждено]» и флага «числа без источника»."""
    uns = list(a.get("unsupported_numbers") or [])
    side_raw = a.get("unsupported_numbers_side") or {}
    side = {str(k): list(v or []) for k, v in side_raw.items()} if isinstance(side_raw, dict) else {}
    fn = filled_numbers(a)
    if not fn:
        return uns, side
    try:
        from ..pipeline.volumes import _NUM_TOK_RX
    except Exception:  # noqa: BLE001
        return uns, side

    def keep(lab) -> bool:
        m = _NUM_TOK_RX.match(_nz(str(lab)).strip())
        return not (m and _canon_num(m.group(0)) in fn)
    return [x for x in uns if keep(x)], {k: [x for x in v if keep(x)] for k, v in side.items()}


def filled_positions(ai: str, filled: str) -> list[tuple[int, int, str]]:
    """Где в заполненном «стало» стоят значения, подставленные вместо заглушек исходного «стало» ИИ: [(начало, конец,
    заглушка)]. Тексты совпадают всюду, кроме мест заглушек (fill_placeholders меняет только их); разошлись — []."""
    from ..pipeline.volumes import _ph_rx
    rx = _ph_rx()
    ms = list(rx.finditer(ai or ""))
    out: list[tuple[int, int, str]] = []
    pa = pf = 0
    for n, m in enumerate(ms):
        seg = ai[pa: m.start()]
        if filled[pf: pf + len(seg)] != seg:
            return []
        pf += len(seg)
        pa = m.end()
        if filled.startswith(m.group(0), pf):
            pf += len(m.group(0))                         # заглушка осталась
            continue
        nxt = ai[m.end(): ms[n + 1].start()] if n + 1 < len(ms) else ai[m.end():]
        idx = filled.find(nxt, pf) if nxt else len(filled)
        if idx < 0:
            return []
        out.append((pf, idx, m.group(0)))
        pf = idx
    return out


_WORD_RX = re.compile(r"[А-Яа-яЁёA-Za-z0-9]+")
_JOIN = r"[^А-Яа-яЁёA-Za-z0-9]*"


def _mark_filled(t: str, a: dict) -> str:
    """Пометка «[◈ подставлено из … — проверить]» после значения, которое программа подставила вместо заглушки ИИ
    (volumes.fill_placeholders; записи filled_values / filled_values_volume, исходное «стало» — edit_shall_ai). Место —
    по трём словам перед значением в заполненном «стало» (значение «2» встречается в тексте много раз; слова берутся из
    заполненного текста — перед «№ 206» стоит уже «28.02.2019», а не «<дата>»); не нашлось — первое вхождение характерного
    значения (с буквами или от 4 цифр), но только в тексте, который и есть это «стало» (начало совпадает): доработка
    после проверки — mark_text зовут и для задания расчётчику / приложений, а там «0,213467» — число самого ИИ (№12).
    В сам «стало» пометка не пишется — только в печать."""
    if not t:
        return t
    from ..pipeline.volumes import filled_records
    recs = filled_records(a)
    if not recs:
        return t

    def _same_text(filled: str) -> bool:
        """t — тот же текст, что заполненное «стало» (первые слова совпадают), а не другое поле ответа."""
        head = _WORD_RX.findall(filled)[:6]
        if len(head) < 3:
            return True
        return re.search(_JOIN.join(re.escape(x) for x in head), t, re.I) is not None
    pairs = [(str(a.get("edit_shall_ai") or ""), str(a.get("edit_shall") or ""))] + \
        [(str(e.get("edit_shall_ai") or ""), str(e.get("edit_shall") or ""))
         for e in (a.get("volume_edits") or {}).values() if isinstance(e, dict)]
    by_key = {(str(r.get("placeholder") or ""), re.sub(r"\s+", " ", str(r.get("value") or "")).strip()): r for r in recs}
    ins: list[tuple[int, str]] = []
    done: set = set()
    for ai, filled in pairs:
        if not ai or not filled or ai == filled:
            continue
        for s, e, ph in filled_positions(ai, filled):
            val = re.sub(r"\s+", " ", filled[s:e]).strip()
            r = by_key.get((ph, val))
            if r is None or not val:
                continue
            v_rx = r"\s*".join(re.escape(x) for x in val.split(" ")).replace(r"\,", "[.,]").replace(r"\.", "[.,]")
            found: list[int] = []
            pre = _WORD_RX.findall(filled[max(0, s - 80): s])
            for k in (3, 2, 1):
                if len(pre) < k:
                    continue
                rx = re.compile(_JOIN.join(re.escape(x) for x in pre[-k:]) + _JOIN + "(" + v_rx + ")(?![\\w])", re.I)
                found = [mm.end(1) for mm in rx.finditer(t)]
                if found:
                    break
            if not found and (re.search(r"[А-Яа-яЁёA-Za-z]", val) or len(re.sub(r"\D", "", val)) >= 4) and \
                    _same_text(filled):
                mm = re.search(r"(?<![\w.,])(" + v_rx + r")(?![\w])", t)
                if mm:
                    found = [mm.end(1)]
            key = (ph, val)
            ins += [(p, _fill_mark(r)) for p in found if (p, key) not in done]
            done.update((p, key) for p in found)
    for pos, mark in sorted(set(ins), reverse=True):
        if t[pos: pos + 3] != " [◈":
            t = t[:pos] + " " + mark + t[pos:]
    return t


# ─────────────── v0.58b (приёмка Т13): заглушки, данные в источниках, реквизиты, параметры ИЗА ───────────────
MARK_SWAP = "[⚠ реквизит тома заменён — нет в источниках]"
MARK_IZA = "[⚠ в строке ИЗА тома такого значения нет]"
_SWAP_NEW_RX = re.compile(r"→\s*от\s+(\d{1,2}\.\d{1,2}\.\d{4})\s*№\s*(\S+?)\s*$")
_IZA_CONFLICT_RX = re.compile(r"ИЗА\s+(\d{4}):\s+\S+\s+(\d+(?:[.,]\d+)?)\s+(\S+)\s+—")


def _mark_t13(t: str, a: dict) -> str:
    """№46: новый реквизит замены («от 18.02.2022 № 109») — MARK_SWAP; №36: значение ИЗА («0,2 м» во фразе с
    «№6001»), которого нет в строке этого ИЗА тома, — MARK_IZA. Каждое вхождение, пометка — после реквизита/единицы."""
    if not t:
        return t
    ins: list[tuple[int, str]] = []
    for sw in a.get("requisite_swaps") or []:
        m = _SWAP_NEW_RX.search(str(sw))
        if not m:
            continue
        d, n = re.escape(m.group(1)), re.escape(m.group(2))
        rx = re.compile(rf"от{_SP}+{d}{_SP}*(?:г\.?{_SP}*)?(?:№|N){_SP}*{n}(?![\w])|(?:№|N){_SP}*{n}[^\n]{{0,40}}?{d}", re.I)
        ins += [(mm.end(), MARK_SWAP) for mm in rx.finditer(t)]
    for c in a.get("iza_param_conflicts") or []:
        m = _IZA_CONFLICT_RX.match(str(c))
        if not m:
            continue
        num, val, unit = m.group(1), m.group(2), m.group(3)
        rx = re.compile(r"(?<![\d.,])" + re.escape(val).replace(r"\,", "[.,]").replace(r"\.", "[.,]") +
                        rf"{_SP}*" + re.escape(unit) + r"(?![А-Яа-яЁёA-Za-z])")
        for mm in rx.finditer(t):
            st = max(t.rfind(".", 0, mm.start() - 1), t.rfind("\n", 0, mm.start()))
            en = t.find("\n", mm.end())
            if num in t[st + 1: en if en >= 0 else len(t)]:   # фраза — про этот ИЗА
                ins.append((mm.end(), MARK_IZA))
    for pos, mark in sorted(set(ins), reverse=True):
        t = _put_mark(t, pos, mark)
    return t


def t13_notes(a: dict) -> list[str]:
    """Строки «что проверить» для колонки ОТВЕТ (под «стало»): заглушка вместо значения тома (п. 2), данные для
    заглушки в источниках ответа (п. 3), реквизит тома заменён неподтверждённым, значение ИЗА против строки тома,
    вывод без источника (п. 1, 4). Поля считает перепроверка (volumes._reflag_t13)."""
    out = []
    w = [str(x) for x in (a.get("shall_placeholder_wipes") or [])]
    if w:
        out.append("⚠ ЗАГЛУШКА ВМЕСТО ЗНАЧЕНИЯ ИЗ ТОМА: " + "; ".join(w[:4]) +
                   (f" и ещё {len(w) - 4}" if len(w) > 4 else "") + " — «стало» как есть не принимать")
    d = [str(x) for x in (a.get("shall_data_in_sources") or [])]
    if d:
        # v0.58, Т13в, п.5: при нескольких заглушках — к какой из них подсказка (№51)
        from ..pipeline.volumes import data_hints_text
        out.append("⚠ ДАННЫЕ ЕСТЬ В ИСТОЧНИКАХ ОТВЕТА: " + data_hints_text(a, d, 3) + " — подставить вместо заглушки")
    sw = [str(x) for x in (a.get("requisite_swaps") or [])]
    if sw:
        out.append("⚠ РЕКВИЗИТ ТОМА ЗАМЕНЁН НЕПОДТВЕРЖДЁННЫМ: " + "; ".join(sw[:2]))
    iz = [str(x) for x in (a.get("iza_param_conflicts") or [])]
    if iz:
        out.append("⚠ ЗНАЧЕНИЕ ИЗА В ОТВЕТЕ РАСХОДИТСЯ С ТОМОМ: " + "; ".join(iz[:2]))
    cc = [str(x) for x in (a.get("shall_unsourced_conclusions") or [])]
    if cc:
        out.append("⚠ ВЫВОД БЕЗ ИСТОЧНИКА: " + "; ".join(f"«{x}»" for x in cc[:2]))
    # v0.59 (fill): что программа подставила вместо заглушек ИИ и откуда; «— проверить», пока эксперт «стало» не правил
    try:
        from ..pipeline.volumes import filled_records, filled_unreviewed
        fr = filled_records(a)
        if fr:
            out.append("◈ ПОДСТАВЛЕНО ПРОГРАММОЙ ВМЕСТО ЗАГЛУШЕК ИИ: " + filled_records_text(fr, 6) +
                       (" — проверить (исходное «стало» ИИ сохранено)" if filled_unreviewed(a) else
                        " (проверено экспертом)"))
    except Exception:  # noqa: BLE001 — строка вторична
        pass
    return out


# ─────────────── КОД ФККО — НЕ РЕКВИЗИТ (Т9-А, сдаточные, №66) ───────────────
# ИИ пишет код отхода как номер документа: «Справка о классификации отходов (ФККО) – документ № 4 82 415 01 52 4».
# Код ФККО — 11 цифр (группы 1-2-3-2-2-1 через пробелы или слитно) — классификатор, а не номер справки: в
# ВЕДОМОСТИ и приложениях он выглядел реквизитом документа. «№»/«документ №» перед ним → «код ФККО»; слитные 11
# цифр — только если рядом (до 80 знаков перед) сказано «ФККО»: иначе это может быть номер документа
_SP = "[ \u00a0\u202f\u2009\u2007]"
_FKKO_GROUPED = rf"\d{_SP}\d{{2}}{_SP}\d{{3}}{_SP}\d{{2}}{_SP}\d{{2}}{_SP}\d"
_FKKO_NUM_RX = re.compile(rf"(?:(?<![А-Яа-яЁёA-Za-z])документ\w*{_SP}+)?(?:№|N(?![A-Za-z])){_SP}*"
                          rf"(?=(?P<code>{_FKKO_GROUPED}|\d{{11}})(?![\d]|[.,/\-–\u2011]\d))")


# Т9fix (проверка Y2): группы 1-2-3-2-2-1 — ещё не код ФККО. «приказ № 8 12 345 67 89 1 от …» превращалось в
# «приказ код ФККО …» — портился настоящий номер документа. Код без слова «ФККО» рядом признаётся только при слове
# «отход…» перед ним и без признаков реквизита: «№ … от <дата>» после кода или вид документа (приказ, договор,
# протокол…) в той же части фразы перед «№» (до точки, «;» или новой строки)
_FKKO_DATE_AFTER_RX = re.compile(rf"{_SP}*от(?:{_SP}+(?:[«\"]|\d)|{_SP}*\Z)", re.I)
_FKKO_DOC_RX = re.compile(
    r"\b(?:приказ\w*|постановлени\w*|распоряжени\w*|письм(?:о|а|ом|е|у)?|решени\w*|указ(?:а|ом|е|у|ы)?|"
    r"закон(?:а|у|ом|е|ы)?|договор\w*|контракт\w*|соглашени\w*|лицензи\w*|протокол\w*|заключени\w*|"
    r"свидетельств\w*|аттестат\w*|сертификат\w*|разрешени\w*|акт(?:а|ом|у|ы|е|ов)?|сч[её]т(?:а|у|ом|е)?|"
    r"накладн\w*)\b", re.I)


def fkko_not_number(text: str) -> str:
    """«документ № 4 82 415 01 52 4» → «код ФККО 4 82 415 01 52 4» (Т9-А, №66); перед кодом уже сказано «ФККО»
    («(ФККО) – документ № …») — «код 4 82 …». Номера документов («№ 1043», «№ 0456/23-01») не трогаются;
    «№ … от <дата>» — номер документа, даже если цифры похожи на код (Т9fix, проверка Y2)."""
    if not text or "№" not in text and "N" not in text:
        return text

    def rep(m: "re.Match") -> str:
        code_end = m.end() + len(m.group("code"))
        if _FKKO_DATE_AFTER_RX.match(text, code_end):
            return m.group(0)                      # «№ … от 01.02.2020» — реквизит документа
        before = text[max(0, m.start() - 80):m.start()]
        near = "ФККО" in before.upper() or "ФККО" in text[code_end:code_end + 30].upper()
        if near:
            return "код "
        if not re.fullmatch(_FKKO_GROUPED, m.group("code")):
            return m.group(0)                      # слитные 11 цифр без слова «ФККО» рядом — возможно, номер
        if "отход" not in before.lower() or _FKKO_DOC_RX.search(re.split(r"[.;\n]", before)[-1]):
            return m.group(0)                      # не про отходы или «приказ № …» — номер документа
        return "код ФККО "
    return _FKKO_NUM_RX.sub(rep, text)


def _split_prefix(ans: str) -> tuple[str, str]:
    """Ответ с приставкой программы «ПРАВКА НЕ ЗАВЕРШЕНА — требуется: <причина>…\\nЧерновик ответа: <ответ>» →
    (приставка с причиной, черновик); без приставки — («», ответ)."""
    s = ans or ""
    if has_prefix(s) and _DRAFT_MARK in s:
        i = s.index(_DRAFT_MARK) + len(_DRAFT_MARK)
        return s[:i], s[i:]
    return "", s


def _mark_answer(ans: str, a: dict) -> str:
    """Текст ответа с пометками. Причина в приставке программы — её же перечень «что проверить» («подтвердить
    числа в «стало» по источникам: 120 (пикетаж км 41+120)»): числа в ней не помечаются (Т9-А, №27: «120 [⚠ число
    не подтверждено] (пикетаж км 41+120 [⚠ …])» — обломок пикетажа с пометкой), выдумки — как везде."""
    head, draft = _split_prefix(ans)
    if not head:
        return mark_text(ans, a)
    # ревью v0.59b (F13): источник подставленного значения в сохранённой приставке — в общем виде
    prefix = _mark_unconfirmed(fkko_not_number(fill_source_legacy(head)), a)
    return prefix.rstrip() + head[len(head.rstrip()):] + mark_text(draft, a)


def _answer_texts(a: dict) -> str:
    """Все тексты ответа одной строкой (для пометок в колонке «Статус» и бейджей интерфейса). Из ответа — без
    причины в приставке программы (там пометок нет — см. _mark_answer)."""
    a = request_view(a)
    parts = [_split_prefix(final_answer_text(a))[1], a.get("correction"), a.get("edit_location"), a.get("edit_shall"),
             calc_display(a.get("calc_task") or ""), a.get("missing_data")] + [str(x) for x in a.get("attachments") or []]
    for ed in (a.get("volume_edits") or {}).values():
        if isinstance(ed, dict):
            parts += [ed.get("edit_shall"), ed.get("edit_location")]
    return _nz("\n".join(str(p) for p in parts if p))


# ─────────────── ОДНО ПРАВИЛО «ПРАВКА НЕ ЗАВЕРШЕНА» (Т9, п. 2) ───────────────
# Т9-А (ревизия кода): расчётность и «правка не завершена» считались в трёх местах по-разному: docx_writer
# отсекал «Нет расчётных задач…», а таблицы ответов, ТАБЛИЦА изменений и интерфейс брали любое непустое
# calc_task (№66: «нужен расчёт»); подпись «Правка в ПМООС (НЕ ЗАВЕРШЕНА — см. ответ)» стояла у 11 ответов, в
# которых приставки «ПРАВКА НЕ ЗАВЕРШЕНА» нет. Теперь таблицы, сервер и карточка берут ОДНО правило конвейера:
# block1_answers.ready_state(a) и docx_writer.calc_task_real; пока их нет — запасной расчёт ниже (прежний)
_PREFIX = "ПРАВКА НЕ ЗАВЕРШЕНА"           # приставка программы в ответе (как block1_answers._PREFIX)
_DRAFT_MARK = "Черновик ответа: "          # её вторая часть (block1_answers._DRAFT_MARK)


def _calc_fn():
    """Правило расчётности: docx_writer.calc_task_real → block1_answers.calc_task_real → docx_writer._calc_real
    (ищется при каждом вызове: модули уже загружены, getattr дёшев)."""
    _dw = None
    try:
        from . import docx_writer as _dw
        f = getattr(_dw, "calc_task_real", None)
    except Exception:  # noqa: BLE001
        f = None
    if f is None:
        try:
            from ..pipeline import block1_answers as _b1
            f = getattr(_b1, "calc_task_real", None)
        except Exception:  # noqa: BLE001
            f = None
    if f is None and _dw is not None:
        f = getattr(_dw, "_calc_real", None)
    return f


def calc_real(a: dict) -> bool:
    """Задание расчётчику по существу: «Нет расчётных задач; требуется лишь уточнение…» (№66), «Расчёт не
    требуется» — не задание (Т9, п. 2). Функции правила передаётся текст задания (как docx_writer._calc_real);
    принимает она ответ целиком — передаётся ответ."""
    ct = str(a.get("calc_task") or "").strip()
    if not ct:
        return False
    f = _calc_fn()
    if f is None:
        return True
    try:
        return bool(f(ct))
    except (AttributeError, TypeError, KeyError):
        try:
            return bool(f(a))
        except Exception:  # noqa: BLE001
            return True


def _norm_ready(r) -> tuple[bool, str] | None:
    """Результат block1_answers.ready_state → (правка не завершена, причина); непонятный — None (запасной расчёт).
    Понимает словарь ({"ready": …, "reason": …} / {"incomplete": …} / {"state": "ready"|…}), пару (готово?, причина)
    и строку-причину («» — готово)."""
    if isinstance(r, dict):
        why = str(r.get("reason") or r.get("why") or "").strip()
        for k, inverse in (("incomplete", False), ("not_ready", False), ("ready", True), ("ok", True)):
            if k in r and isinstance(r[k], bool):
                return (not r[k]) if inverse else r[k], why
        st = str(r.get("state") or "").strip().lower()
        if st:
            return st not in ("ready", "готово", "ok", "done"), why
        return bool(why), why
    if isinstance(r, (tuple, list)) and len(r) == 2 and isinstance(r[0], bool):
        return (not r[0]), str(r[1] or "").strip()
    if isinstance(r, str):
        return bool(r.strip()), r.strip()
    return None


def _all_shall(a: dict) -> str:
    return " ".join([str(a.get("edit_shall") or "")] + [str(ed.get("edit_shall") or "") for ed in
                                                       (a.get("volume_edits") or {}).values()
                                                       if isinstance(ed, dict)]).strip()


def _ready_fallback(a: dict) -> tuple[bool, str]:
    """Запасной расчёт (пока в block1_answers нет ready_state): прежнее правило Т8 + расчётность по calc_real."""
    def why_b1() -> str:
        try:
            from ..pipeline.block1_answers import not_ready_reason
            return not_ready_reason(a)
        except Exception:  # noqa: BLE001
            return ""
    if a.get("answer_overclaims"):
        return True, str(a.get("overclaim_reason") or "").strip() or why_b1()
    if calc_real(a):
        from ..pipeline.volumes import reviewed_field
        if not reviewed_field(a, "edit_shall"):
            return True, ("выполнить расчёт по «Заданию расчётчику» — программа расчёт не выполняет, "
                          "«стало» составлено до расчёта")
    edit = (_all_shall(a) + " " + str(a.get("correction") or "")).strip()
    if edit and (a.get("shall_unverified") or _PLACEHOLDER_RX.search(edit)):
        why = why_b1()
        if not why:
            ph = _PLACEHOLDER_RX.search(edit)
            why = f"заполнить поля в «стало» («{ph.group(0)[:40]}»)" if ph else "подтвердить числа в «стало» по источникам"
        return True, why
    return False, ""


# Т9-А, сдаточные (№3): «Требуется: санэпидзаключение…», «НЕ ХВАТАЕТ ДАННЫХ: …», «стало» пустое — а статус просто
# «принято» и «Правка в ПМООС» без пометки. Нет текста правки, а данных для неё не хватает — правка не завершена
# (только «не хватает / недостаточно данных»: «отсутствуют сведения…» — обычно пересказ самого замечания)
def needs_data(a: dict) -> str:
    """Правки нет («стало» пустое — и общее, и по томам), а данных для неё не хватает: «не хватает данных» заполнено
    или ответ сам это говорит → причина «получить недостающие данные: …»; иначе «»."""
    if _all_shall(a):
        return ""
    return data_reason(a)


def ready_info(a: dict) -> tuple[bool, str]:
    """(правка не завершена?, причина «что сделать») по ОДНОМУ правилу — block1_answers.ready_state (Т9, п. 2);
    без него — запасной расчёт. Статус не учитывается (отклонённые отсекает edit_incomplete). Сверху — правило
    «нужны данные» (Т9-А, №3), если правило конвейера правку готовой посчитало."""
    st = None
    try:
        from ..pipeline import block1_answers as _b1
        rs = getattr(_b1, "ready_state", None)
        if rs is not None:
            st = _norm_ready(rs(a))
    except Exception:  # noqa: BLE001 — правило конвейера сломалось: запасной расчёт, документ всё равно выйдет
        st = None
    inc, why = st if st is not None else _ready_fallback(a)
    if not inc:
        nd = pending_reason(a)
        if nd:
            return True, nd
    return bool(inc), why


def has_prefix(text: str) -> bool:
    """В тексте ответа стоит приставка программы «ПРАВКА НЕ ЗАВЕРШЕНА»."""
    return str(text or "").lstrip().startswith(_PREFIX)


def edit_incomplete(a: dict, *, any_status: bool = False) -> bool:
    """Правка не завершена (Т8, C3: раньше — только при answer_overclaims): ИИ заявил «внесено», а правка не
    сделана; в «стало» числа без источника при «Требуется…» или расчётные числа до расчёта (shall_unverified —
    в том правка автоматически не вносится); в «стало»/описании правки остались поля для заполнения;
    расчётное замечание, пока «стало» не внёс эксперт (Т8, приёмка: №2, 13, 21, 58).
    Т9, п. 2: правило — одно на всю программу (ready_info → block1_answers.ready_state), расчётность — по
    calc_real («Нет расчётных задач…» — не задание). any_status — и у отклонённого ответа (см. review_flags)."""
    if a.get("status") == "rejected" and not any_status:
        return False
    return ready_info(a)[0]


@dataclass(frozen=True)
class CardReview:
    incomplete: bool
    reason: str
    issues: list[str]
    warning: bool
    flags: list[str]


def card_review(a: dict) -> CardReview:
    """Одна карточка на экране. Не запоминаем результат для следующего чтения или выдачи."""
    from ..pipeline.source_context import current_issues
    issues = current_issues(a)
    warning = _source_warning(a, issues)
    incomplete, why = ready_info(a)
    flags = _review_flags(a, incomplete=incomplete, warning=warning)
    return CardReview(incomplete, why, issues, warning, flags)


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
    return _review_flags(a, incomplete=edit_incomplete(a, any_status=True), warning=source_warning(a))


def _review_flags(a: dict, *, incomplete: bool, warning: bool) -> list[str]:
    out: list[str] = []
    if unanswered(a):
        out.append("ответ не подготовлен")
    from ..pipeline.legacy_destination import conflict
    if route := conflict(a):
        out.append(route)
    from ..table_refs import format_missing, table_warnings
    issues = table_warnings(a)
    unverified = [s for s in issues if " — сверить" not in s]
    if unverified:
        out.append("нет подтверждения в выдержках: " + format_missing(unverified))
    out.extend(s for s in issues if " — сверить" in s)
    _cf = _checks_failed(a)
    if _cf:
        # v0.63, круг 7: защитная проверка не выполнена из-за сбоя программы — ответ не «чистый»: бейдж в списке, строка
        # в сдаточных, «Принять все» его не принимает
        out.append("проверка не выполнена (сбой программы): " + ", ".join(_cf))
    if incomplete:
        out.append("правка не завершена")
        if data_reason(a):
            out.append("нужны данные")
        elif response_reason(a):
            out.append("нет окончательного ответа")
    if a.get("no_change"):
        out.append("«стало» совпадает с «было»")
    if a.get("foreign_pk_values"):
        out.append("показатель другого ПК")
    if a.get("location_mismatch"):
        out.append("место правки не в томе-адресате")
    elif a.get("location_item_mismatch"):
        out.append("место правки не совпадает с адресом замечания")   # v0.58: пункт/таблица вне адреса
    else:
        from .book_tables import table_difference
        if difference := table_difference(a):
            out.append(difference)
    if isinstance(a.get("location_struct"), dict) and a["location_struct"]:
        out.append("адрес правки не сходится с томом")   # v0.62 (A-04): пункта/таблицы нет, таблица/«было» вне пункта
    if a.get("foreign_volume_refs"):
        out.append("ссылка на другой том ООС: " + ", ".join(f"том {x}" for x in a["foreign_volume_refs"]))   # A-03
    if a.get("page_refs_unconfirmed"):           # v0.63 (A-13): ссылка ИИ «том X, стр. N» страницей не подтверждена
        out.append("ссылка на страницу не подтверждена: " + "; ".join(dict.fromkeys(
            _pref_label(r) for r in a["page_refs_unconfirmed"] if isinstance(r, dict))))
    # R-A-07: ссылка на том с неизвестным ПК (foreign_volume_soft) — подсказка у ссылки в тексте («[? другой том —
    # проверить ссылку]») и в карточке, а НЕ пометка проверки: правка вносится обычным порядком, «Принять все» ответ
    # принимает (перепроверка R_A)
    miss = missing_volumes(a)
    if miss:                                     # v0.62 (A-07): «где править» называет не все тома замечания
        out.append("в «где править» нет " + ("тома " if len(miss) == 1 else "томов ") + ", ".join(miss))
    texts = _answer_texts(a)
    if _occurrences(texts, _entities(a)):
        out.append("ссылки/реквизиты без источника")
    marked = _mark_numbers(texts, a)
    if marked.count(MARK_NUM) > texts.count(MARK_NUM):
        out.append("числа без источника")
    if marked.count(MARK_CALC) > texts.count(MARK_CALC):
        out.append("расчётные числа до расчёта")
    if calc_real(a):                           # Т9, п. 2: «Нет расчётных задач…» (№66) — не задание
        out.append("нужен расчёт")
    # v0.58b (приёмка Т13): флаги перепроверки (volumes._reflag_t13) — и у «принятого» ответа
    for k, lab in (("shall_placeholder_wipes", "заглушка вместо значения тома"),
                   ("shall_data_in_sources", "данные есть в источниках ответа"),
                   ("missing_data_contradicts", "«не хватает данных» против источников"),
                   ("requisite_swaps", "реквизит тома заменён без источника"),
                   ("iza_param_conflicts", "значение ИЗА расходится с томом"),
                   ("shall_unsourced_conclusions", "вывод без источника")):
        if a.get(k) and lab not in out:
            out.append(lab)
    # v0.59 (fill): значения подставлены программой вместо заглушек — пока эксперт их не проверил
    try:
        from ..pipeline.volumes import filled_unreviewed
        if filled_unreviewed(a) and "значения подставлены программой" not in out:
            out.append("значения подставлены программой")
    except Exception:  # noqa: BLE001
        pass
    # v0.62, D-16: часть прицельного поиска источников не выполнилась — ответ мог не учесть документы
    if a.get("context_gaps") and "поиск выполнен не полностью" not in out:
        out.append("поиск выполнен не полностью")
    # v0.62, D-02: правка эксперта без перепроверки пометок (томов не было или сбой) — пометки ниже могут быть неполными
    if a.get("flags_stale") and "пометки не перепроверены" not in out:
        out.append("пометки не перепроверены")
    # Найденные поиском выдержки сами по себе не доказывают, что на них
    # основан ответ. Старые ручные записи без полей поиска читаем как прежде.
    from .normative_links import field_gaps
    if gap := field_gaps(a):
        out.append(gap)
    if warning:
        out.append("источники ответа не подтверждены")
    if a.get("unsupported_refs"):
        out.append("есть ссылки, не прошедшие сверку")
    if a.get("_edition_error"):
        out.append(a["_edition_error"])
    if a.get("inactive_sources"):
        out.append("использована отключённая редакция: " + ", ".join(a["inactive_sources"]))
    issue = _issue(a)
    if issue is not None:
        if issue.complete:
            out = ["исходное предложение требовало уточнения" if x == "правка не завершена" else x for x in out]
        else:
            out.insert(0, issue.summary)
    elif a.get("_corr_unapplied"):
        out.append("⚠ внесение правки в тома не подтверждено")
    # v0.58, Т13в, п.2: связи с другими правками тома из перечня корректировки (только в сдаточных — _with_corr)
    for x in a.get("_corr_notes") or []:
        lab = f"⚠ {x}"
        if lab not in out:
            out.append(lab)
    return out


def source_warning(a: dict) -> bool:
    from ..pipeline.source_context import current_issues
    if a.get("low_support") or a.get("sources_unverified"):
        return True
    return _source_warning(a, current_issues(a))


def _source_warning(a: dict, issues: list[str]) -> bool:
    if a.get("low_support") or a.get("sources_unverified") or issues:
        return True
    if "sources" not in a and "retrieved_sources" not in a:
        return False
    return not any(isinstance(s, dict) and str(s.get("file") or "").strip()
                   and str(s.get("snippet") or s.get("text") or "").strip()
                   for s in a.get("sources") or [])


def _corr_statuses(project: str, *, answers: list[dict] | None = None) -> dict:
    """v0.58, Т13в, п.2: статусы перечня корректировки по томам (docx_writer.volume_statuses — если перечень есть и
    относится к текущим ответам); нет — {}."""
    return _delivery_statuses(project, answers)[1]


def _delivery_statuses(project: str, answers: list[dict] | None) -> tuple[dict, dict, dict]:
    """Один снимок перечня для таблиц. Устаревший статус не подтверждает текущую редакцию."""
    try:
        from .docx_writer import volume_statuses, volume_statuses_meta
        meta = volume_statuses_meta(project, answers=answers)
        vst = volume_statuses(project, answers=answers, meta=meta)
    except Exception as exc:  # noqa: BLE001 — ответ оставляем, ошибку сверки обозначаем
        print(f"[сдаточные] Не удалось проверить перечень корректировки: {str(exc)[:160]}", flush=True)
        vst, meta = {}, {"broken": True, "note": "Не удалось сверить перечень с записанными томами."}
    from ..versioning.selection import read, EditionError
    try:
        selected = read(project, check_index=True)
        warnings = {str(a.get("number", "")): note for a in answers or () if (note := selected.warning(a))}
        meta = dict(meta, inactive_files=sorted(selected.disabled), edition_warnings=warnings)
    except EditionError as exc:
        meta = dict(meta, edition_error=str(exc))
    return vst, _fresh_statuses(vst, meta), meta


@dataclass(frozen=True)
class _Delivery:
    rows: list[dict]
    states: dict
    meta: dict

    @property
    def warning(self) -> str:
        return str(self.meta.get("note") or "") if self.meta.get("broken") else ""


def _working_rows(project: str, rows=None) -> _Delivery:
    """Общие тексты, пометки адресов и состояние записи томов для всех рабочих документов."""
    if rows is None:
        rows = _answers(project).get("answers", [])
    states, fresh, meta = _delivery_statuses(project, rows)
    prepared = [table_location.report_copy(project, _with_corr(a, fresh, meta=meta)) for a in rows]
    return _Delivery(prepared, states, meta)


def _delivery_rows(project: str, *, rows=None) -> tuple[list[dict], str]:
    view = _working_rows(project, rows)
    return view.rows, view.warning


def _fresh_statuses(vst: dict, meta: dict) -> dict:
    """Статусы, по которым можно судить о внесении текущего текста ответа."""
    # v0.59b, Т14а, п.6: строки перечня, устаревшие после правки ответа (d["stale"]), в «Ответы» не идут — как раньше,
    # когда весь перечень считался устаревшим; ТАБЛИЦА изменений показывает их с пометкой
    out: dict = {}
    for num, per in (vst or {}).items():
        fresh = {t: d for t, d in (per or {}).items() if not d.get("stale")}
        if fresh:
            out[num] = fresh
    if not meta.get("stale"):
        # Ответ принят, но для него не оказалось ни одной строки, например
        # если нужный том не загрузили или Word не дал его записать.
        for num in (meta.get("report") or {}).get("accepted_keys") or {}:
            out.setdefault(str(num), {})
    return out


def _with_corr(a: dict, vst: dict, *, meta: dict | None = None) -> dict:
    """v0.58, Т13в, п.2 (№1, №7, №29: в корректировке «противоречит правке №N того же тома», в «Ответах» — «принято» без
    ⚠): ответ для сдаточных — с «_corr_notes» (связи его правок с другими правками тома из перечня): они идут в
    «Статус», пометку у номера и строку «⚠ КОРРЕКТИРОВКА ТОМОВ» колонки «Ответ». Файл ответов не меняется."""
    try:
        from .docx_writer import corr_notes
        notes = corr_notes((vst or {}).get(str(a.get("number", ""))))
    except Exception:  # noqa: BLE001
        notes = []
    a = request_view(a)
    result = dict(a, _corr_notes=notes) if notes else a
    warning = (meta or {}).get("edition_error") or (meta or {}).get("edition_warnings", {}).get(str(a.get("number", "")))
    if warning and (a.get("sources") or a.get("inactive_sources")):
        result = dict(result, _edition_error=warning)
    elif meta is not None and "inactive_files" in meta:
        from ..versioning.versions import inactive_sources
        disabled = inactive_sources(a, meta["inactive_files"])
        if disabled or a.get("inactive_sources"):
            result = dict(result, inactive_sources=disabled)
    states = (vst or {}).get(str(a.get("number", "")))
    if a.get("status") not in ("accepted", "edited") or (states is None and meta is None):
        return result
    scope = []
    for token, state in (states or {}).items():
        if state.get("stale"):
            continue
        if state.get("from_pdf"):
            scope.append(f"Том {token} — рабочая копия Word из PDF. Исходный PDF не исправлен.")
        if state.get("returned_place"):
            scope.append(f"Том {token} — ручная правка принята в возвращённом Word. "
                         f"{state['returned_place']}. Фактический текст смотрите в отдельном комплекте.")
        if state.get("origin_warning"):
            scope.append(state["origin_warning"])
    if scope:
        result = dict(result, _corr_scope=" ".join(dict.fromkeys(scope)))
    from ..pipeline.block1_answers import _EDIT_MADE_RX, _has_claim
    _, draft = _split_prefix(final_answer_text(a))
    if not _has_claim(draft + "\n" + str(a.get("correction") or ""), _EDIT_MADE_RX, _ACTIVE_EDIT_RX):
        return result
    reason = _unapplied_reason(a, states or {}, meta)
    if reason and scope:
        result["_corr_scope"] = " ".join(dict.fromkeys(x for x in scope if x not in reason))
    return dict(result, _corr_unapplied=reason) if reason else result


def _unapplied_reason(a: dict, states: dict, meta: dict | None) -> str:
    """Проверяем факт внесения, не меняя решение специалиста и сам текст ответа."""
    if not states and meta is not None:
        if meta.get("broken"):
            return "Перечень корректировки не удалось проверить."
        if meta.get("stale"):
            return "Перечень корректировки устарел для этой редакции."
        if not meta.get("report"):
            return "Нет перечня корректировки томов."
    # Внесение в один том не доказывает внесение в остальные. Команда
    # «внести по решению эксперта» учитывается только после успешной записи.
    reasons = list(dict.fromkeys(d["origin_warning"] for d in states.values() if d.get("origin_warning")))
    if any(d.get("from_pdf") for d in states.values()):
        reasons.append("Изменение исходного PDF не подтверждено.")
    confirmed = {str(t) for t, d in states.items()
                 if d.get("mode") in ("replace", "insert") and not d.get("stale") and d.get("verified") is True
                 and str(d.get("status") or "").startswith(
                     ("✓ заменено", "✓ вставлено", "⚠ заменено", "⚠ вставлено",
                      "⚠ внесено по решению эксперта"))}
    confirmed.update(str(t) for t, d in states.items()
                     if d.get("returned_place") and d.get("mode") == "manual" and not d.get("stale"))
    if confirmed or reasons:
        required = {str(t) for t in (a.get("target_volumes") or []) if t}
        required.update(p["volume"] for p in volume_parts(a) if p["volume"])
        if meta is not None:
            required.update(str(t) for t in states if t)
        missing = sorted(required - confirmed)
        if missing:
            reasons.append("Нет подтверждения для следующих томов — " + ", ".join(missing) + ".")
        return " ".join(reasons)
    if any(d.get("mode") == "manual" for d in states.values()):
        return "Текст оставлен для ручного размещения."
    return "В перечне нет подтверждения внесения правки."


_ACTIVE_EDIT_RX = re.compile(
    r"\b(?:уточнили|скорректировали|откорректировали|исправили|внесли|заменили|"
    r"дополнили|добавили|обновили|(?:исправления|изменения|правки)\s+выполнены|"
    r"правка\s+выполнена|замечани[ея]\s+устранен[оы])\b", re.I)


def _edit_block(a: dict) -> str:
    """Блок «что на что менять» для колонки ОТВЕТ (v0.36).

    Жалоба пользователя: из текста ответа не видно, ЧТО НА ЧТО заменить в томе.
    Теперь в документ идут адрес правки, текущая формулировка, новая
    формулировка и перечень документов к приложению.
    Т8: пометки — в каждом поле отдельно; цитата «было» — текст тома, печатается дословно.
    v0.58: в тома идут правки по томам (volume_parts) — печатаются они, по тому «где / было / стало»; верхнее «стало»
    — только если оно само идёт в тома (в тома без своей правки)."""
    parts = []
    vp = volume_parts(a)
    issue = _issue(a)
    proposed = "Предложено" if issue is not None else "СТАЛО"
    where = "Место в предложении" if issue is not None else "ГДЕ ПРАВИТЬ"
    if any(p["volume"] for p in vp):
        for p in vp:
            vols = p["volumes"]
            if p["volume"]:
                parts.append(f"ПРАВКА В ТОМ {p['volume']}:")
            else:
                parts.append(f"ПРАВКА В {'ТОМА' if len(vols) > 1 else 'ТОМ'} {', '.join(vols)} (общая):" if vols
                             else "ПРАВКА (общая):")
            targets = [p["volume"]] if p["volume"] else list(vols)
            note = table_location.report_note(a, targets)
            if p["location"] or note:
                loc = _mark_unconfirmed(ru_sections(p["location"] or ""), a)
                parts.append(f"{where}: {table_location.describe(loc, note)}")
                parts += _struct_lines(a, targets)
            if p["was"]:
                parts.append(f"БЫЛО: «{p['was']}»")
            parts.append(f"{proposed}: «{mark_text(plain_md(p['shall']), a)}»")
    else:
        if a.get("edit_location"):
            from ..pipeline.legacy_destination import display_location
            loc = display_location(a, ru_sections(a["edit_location"]))
            loc = table_location.describe(_mark_unconfirmed(loc, a), table_location.report_note(a))
            parts.append(f"{where}: {loc}")
            parts += _struct_lines(a, [])
        if a.get("edit_was"):
            parts.append(f"БЫЛО: «{a['edit_was']}»")
        if a.get("edit_shall"):
            parts.append(f"{proposed}: «{mark_text(plain_md(str(a['edit_shall'])), a)}»")
    a = request_view(a)
    if a.get("attachments") and not (issue and issue.attachments):
        parts.append("ПРИЛОЖИТЬ: " + "; ".join(mark_text(str(x), a) for x in a["attachments"]))
    if missing_text(a):
        # v0.58b (Т13, п. 3): «данных нет», а в источниках ответа они есть (№12, 44) — пометка прямо здесь
        contra = " [⚠ противоречит источникам ответа — см. ниже]" if a.get("missing_data_contradicts") else ""
        parts.append(f"НЕ ХВАТАЕТ ДАННЫХ: {mark_text(str(a['missing_data']), a)}{contra}")
    parts += t13_notes(a)
    parts += stale_notes(a)                     # v0.62, аудит B-09: норматив по справочнику программы заменён/отменён
    parts += foreign_notes(a)                   # v0.62, аудит B-12: посторонние символы в любом поле ответа
    parts += unchecked_notes(a)                 # v0.62, R_B (R-07): реквизиты проверены не полностью
    parts += check_fail_notes(a)                # v0.63, круг 7: проверка не выполнена из-за сбоя программы
    cn = [str(x) for x in (a.get("_corr_notes") or [])]
    if cn and a.get("status") != "rejected":
        # v0.58, Т13в, п.2: то же, что в перечне корректировки и ТАБЛИЦЕ изменений
        hint = "" if issue and issue.complete else " — согласуйте формулировки этих правок перед внесением в том"
        parts.append("⚠ КОРРЕКТИРОВКА ТОМОВ: " + "; ".join(cn) + hint)
    return ("\n\n" + "\n".join(parts)) if parts else ""


def oos_volume_label(a: dict) -> str:
    """v0.62 (A-07): столбец «Том ООС»: у замечания к нескольким томам — все тома («тома 6.1, 6.2, 6.3»); раньше — файл
    первой находки поиска (у №70 «Раздел 6, Том 6.1, Том 6.2, Том 6.3» стоял «…том 6.3.pdf»)."""
    from ..pipeline.legacy_destination import label
    return label(a)


def missing_volumes(a: dict) -> list[str]:
    """v0.62 (A-07): тома-адресаты, которых нет в «где править» (ответ назвал часть томов, своих правок по ним нет) —
    №5 на примере: «Том 6.1, п. 6.6, п. 6.7» при замечании ко всем трём томам. «Где править» без томов — общий адрес."""
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    if len(tv) < 2:
        return []
    try:
        from ..pipeline.volnum import volume_numbers
        named = set(volume_numbers(str(a.get("edit_location") or "")))
    except Exception:  # noqa: BLE001
        return []
    if not named & set(tv):
        return []
    ve = a.get("volume_edits") if isinstance(a.get("volume_edits"), dict) else {}
    return [t for t in tv if t not in named and not isinstance(ve.get(t), dict)]


def _struct_lines(a: dict, vols: list) -> list[str]:
    """v0.62 (A-04): строка «⚠ АДРЕС: …» под «ГДЕ ПРАВИТЬ» — адрес правки не сходится с томом (по томам vols; пусто —
    все тома ответа). Причины одинаковые для нескольких томов — один раз."""
    st = (table_location.other_struct(a) if table_location.report_note(a) else a).get("location_struct")
    if not isinstance(st, dict) or not st:
        return []
    keys = [str(v) for v in vols if str(v) in st] if vols else sorted(st)
    out: list[str] = []
    for k in keys:
        line = f"⚠ АДРЕС: {st[k]}"
        if line not in out:
            out.append(line)
    return out


def _short(s: str, n: int = 220) -> str:
    s = re.sub(r"\s+", " ", str(s or "")).strip().rstrip(".;")
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"


def _reason(a: dict) -> str:
    """Причина незавершённой правки для печати (коротко); «см. ответ» (у правила нет своей причины) — пусто."""
    why = _short(ready_info(a)[1])
    return "" if why.lower() in ("см. ответ", "см. ответ.") else why


def _corr_label(a: dict) -> str:
    """«Правка в ПМООС» — с пометкой, если правка не завершена (Т7, Б5: заявление «добавлено/уточнено»
    печаталось со статусом «принято» без пометки; Т8: не только при answer_overclaims — см. edit_incomplete).
    Т9, п. 2: «см. ответ» — только если в самом ответе есть приставка «ПРАВКА НЕ ЗАВЕРШЕНА» (у 11 ответов её не
    было — подпись отсылала в никуда); иначе причина — в самой подписи (выдумки в ней — как везде)."""
    if not edit_incomplete(a):
        return "Правка в ПМООС"
    if has_prefix(final_answer_text(a)):
        return "Правка в ПМООС (НЕ ЗАВЕРШЕНА — см. ответ)"
    why = _reason(a)
    return (f"Правка в ПМООС (НЕ ЗАВЕРШЕНА — требуется: {_mark_unconfirmed(fkko_not_number(why), a)})" if why
            else "Правка в ПМООС (НЕ ЗАВЕРШЕНА)")


def _incomplete_note(a: dict) -> str:
    """Строка «ПРАВКА НЕ ЗАВЕРШЕНА — требуется: …» для ответа, в тексте которого приставки нет и подписи
    «Правка в ПМООС (…)» тоже нет (нет описания правки) — чтобы причина была видна в колонке ОТВЕТ (Т9, п. 2)."""
    if not edit_incomplete(a) or has_prefix(final_answer_text(a)):
        return ""
    why = _reason(a)
    return f"{_PREFIX} — требуется: {_mark_unconfirmed(fkko_not_number(why), a)}" if why else _PREFIX


def _status_ru(a: dict) -> str:
    """Статус + пометки от флагов (Т8, C3): «принято · правка не завершена · числа без источника»."""
    from .answer_basis import warnings
    st = _STATUS_RU.get(a.get("status", ""), a.get("status", ""))
    flags = review_flags(a)
    if a.get("status") != "rejected" and (addresses := warnings(a)):
        flags = [f for f in flags if f != "источники ответа не подтверждены"] + addresses
    issue = _issue(a)
    if issue is not None:
        if pending_reason(a):
            return " · ".join([issue.summary, "Ответ не готов к выдаче"] +
                              [f for f in flags if f != issue.summary])
        return " · ".join([issue.summary, "Ответ — " + st] + [f for f in flags if f != issue.summary])
    if a.get("_corr_scope"):
        flags = [*flags, a["_corr_scope"]]
    return " · ".join([st] + flags)


def _number_mark(a: dict) -> str:
    """Пометка у номера замечания: непроверенные/отклонённые (аудит) и ответы с пометками проверки — даже
    принятые (Т8, C3: «Принять все» снимало «⚠НЕ ПРОВЕРЕН» вместе с выдумками)."""
    st = str(a.get("status") or "proposed")
    mark = ""
    if st not in ("accepted", "edited", "rejected"):
        mark = " ⚠НЕ ПРОВЕРЕН"
    elif st == "rejected":
        mark = " ✗ОТКЛОНЁН"
    elif review_flags(a):
        mark = " ⚠ПРОВЕРИТЬ"
    if source_warning(a) or a.get("unsupported_refs"):
        mark += " ⚠БЕЗ ОПОРЫ"
    return mark


def _answer_body(a: dict) -> str:
    """Колонка «ОТВЕТ»: текст ответа, описание правки, ГДЕ/БЫЛО/СТАЛО/ПРИЛОЖИТЬ — с пометками (Т8)."""
    from .answer_topic import noise_conflicts
    conflicts = noise_conflicts(a)
    if not conflicts:
        return _answer_column(a)
    # Меняем только представление спорных предложений в колонке ответа.
    # Исходный текст, цитаты «Было» и сведения о фактической выдаче остаются.
    view = dict(a)
    for hit in conflicts:
        field, token = hit["field"], hit["volume"]
        if token:
            edits = dict(view["volume_edits"])
            edits[token] = dict(edits[token], edit_shall="[Сверьте предложение в карточке]")
            view["volume_edits"] = edits
        else:
            view[field] = ""
    labels = ", ".join("«" + h["label"] + "»" for h in conflicts)
    return ("Ответ не готов к выдаче. Проверьте в карточке поля " + labels
            + ". Значения скрыты в этой колонке из-за расхождения с темой ответа.\n\n" + _answer_column(view))


def _answer_column(a: dict) -> str:
    issue = _issue(a)
    if issue is not None:
        return _issue_body(a, issue)
    ans = final_answer_text(a)
    corr = (a.get("correction") or "").strip()
    body = _mark_answer(ans, a) if ans else ""
    if unanswered(a):
        body = "Ответ не подготовлен. Требуется проверка специалистом."
    if corr and corr not in ans:
        lab = _corr_label(a)
        c = mark_text(corr, a)
        body = f"{body}\n\n{lab}: {c}" if body else f"{lab}: {c}"
    else:
        note = _incomplete_note(a)           # Т9, п. 2: причина видна и без подписи «Правка в ПМООС (…)»
        if note:
            body = f"{body}\n\n{note}" if body else note
    if a.get("_corr_unapplied"):
        body = ("⚠ ВНЕСЕНИЕ ПРАВКИ НЕ ПОДТВЕРЖДЕНО. " + a["_corr_unapplied"]
                + " До отправки сверьте ответ с фактическим текстом тома.\n\nЧерновик ответа:\n" + body)
    if a.get("_corr_scope"):
        body = a["_corr_scope"] + "\n\n" + body
    return (body or "—") + _edit_block(a)


# Т9-А: пометки у номера (в docx и xlsx) — все, что ставит _number_mark («⚠БЕЗ ОПОРЫ», «✗ОТКЛОНЁН» не описывались)
LEGEND = ("Пометки: «⚠НЕ ПРОВЕРЕН» — ответ не принят экспертом; «⚠ПРОВЕРИТЬ» — принят, но у ответа есть пометки "
          "проверки (см. «Статус»); «✗ОТКЛОНЁН» — ответ отклонён экспертом; «⚠БЕЗ ОПОРЫ» — поиск не нашёл опоры "
          "в проектной документации; «ПРАВКА НЕ ЗАВЕРШЕНА — требуется: …» — что сделать, чтобы правку можно было "
          "внести в том; «____ (уточнить)» — реквизит или организация, которых нет в источниках; "
          f"«{MARK_ENT}» — норматив/ссылка без источника; «{MARK_NUM}» — числа нет в источниках; "
          f"«{MARK_CALC}» — значение до выполнения расчёта; «{MARK_SWAP}» — реквизит тома заменён другим, "
          f"которого нет в источниках; «{MARK_IZA}» — значение параметра источника выбросов расходится с томом; "
          f"«{MARK_FVOL}» — ссылка на том ООС, к которому замечание не относится (проверить); "
          f"«{MARK_FVOL_SOFT}» — ссылка на другой том ООС, пусковой комплекс томов по титулам не определён; "
          f"«{MARK_PREF_SAMPLE}» — значения, названного в ответе при ссылке на страницу тома, на этой странице "
          "(и соседних) нет; "
          "«стр. N» — номер страницы PDF-файла по порядку, а не номер листа в штампе (они могут отличаться); "
          "«⚠ ЗАГЛУШКА ВМЕСТО ЗНАЧЕНИЯ ИЗ ТОМА» / «⚠ ДАННЫЕ ЕСТЬ В ИСТОЧНИКАХ ОТВЕТА» — «стало» затирает значение тома / "
          "значение для заглушки найдено; «[◈ подставлено из … — проверить]» / «◈ ПОДСТАВЛЕНО ПРОГРАММОЙ» — значение "
          "вместо заглушки ИИ подставила программа (из «было» тома или страницы-источника) — сверить; "
          "«⚠ том N: противоречит правке №M» / «⚠ том N: та же тема в правке №M» — по "
          "перечню корректировки томов правки одного тома говорят об одном по-разному (или правят один абзац) — "
          "согласовать; «пометки не перепроверены» — ответ правили, а сверка его ссылок и чисел с томами не выполнена "
          "(тома не загружены или сбой) — загрузите тома и нажмите «Проверить размещение правок»; «поиск выполнен не "
          "полностью» — часть поиска источников по замечанию не выполнена (сбой), ответ мог не учесть документы — "
          "переспросить. Перед сдачей пометки снять, данные уточнить.")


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
    flags = sum(1 for a in rows if source_warning(a) or a.get("unsupported_refs"))
    return {"всего": len(rows),
            "не проверено (предложен)": st.count("proposed"),
            "черновиков": st.count("draft"),
            "не проверено всего": sum(s not in ("accepted", "edited", "rejected") for s in st),
            "отклонено": st.count("rejected"),
            "с предупреждениями": flags,
            # Т8, C3: принятые, но с пометками проверки (незавершённая правка, выдумки, числа без источника)
            "с пометками проверки": sum(1 for a in rows if review_flags(a))}


# ─────────────── XLSX ДЛЯ EXCEL 2003 (пакет совместимости): строки — в sharedStrings ───────────────
# Т9-А, сдаточные: openpyxl 3.1 пишет КАЖДУЮ строку ячейкой t="inlineStr", файла xl/sharedStrings.xml нет.
# Пользователь открывает xlsx в Excel 2003 через пакет совместимости (excelcnv); обычные inlineStr конвертер
# принимает, но форматированные — нет («сбой конвертера», 29.10.2026), а Excel сам всегда пишет общую таблицу
# строк. После сохранения строки переносятся в xl/sharedStrings.xml — без новых зависимостей (zipfile + re):
# содержимое <is> переносится в <si> как есть (разметка у них одна и та же — CT_Rst), одинаковые — одной записью
_INLINE_CELL_RX = re.compile(r'<c\b([^>]*?)\st="inlineStr"([^>]*?)(?:/>|>(?:<is>(.*?)</is>)?</c>)', re.S)
_SST_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_SST_CT = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
_SST_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"


def shared_strings(path: str | Path) -> Path:
    """xlsx: ячейки inlineStr → общая таблица строк (t="s" + xl/sharedStrings.xml). Файл переписывается на месте
    (через временный файл); файл уже с sharedStrings или без строк — не меняется."""
    import os
    import zipfile
    p = Path(path)
    with zipfile.ZipFile(p) as z:
        items = [(i, z.read(i.filename)) for i in z.infolist()]
    names = [i.filename for i, _ in items]
    if "xl/sharedStrings.xml" in names:
        return p
    table: dict[str, int] = {}
    order: list[str] = []
    count = 0

    def rep(m: "re.Match") -> str:
        nonlocal count
        inner = m.group(3)
        if not inner:                              # пустая строка: ячейка без значения (стиль остаётся)
            return f"<c{m.group(1)}{m.group(2)}/>"
        if inner not in table:
            table[inner] = len(order)
            order.append(inner)
        count += 1
        return f'<c{m.group(1)} t="s"{m.group(2)}><v>{table[inner]}</v></c>'

    out: list[tuple] = []
    for info, data in items:
        if info.filename.startswith("xl/worksheets/") and info.filename.endswith(".xml"):
            data = _INLINE_CELL_RX.sub(rep, data.decode("utf-8")).encode("utf-8")
        out.append((info, data))
    if not order:
        return p
    sst = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<sst xmlns="{_SST_NS}" count="{count}" '
           f'uniqueCount="{len(order)}">' + "".join(f"<si>{x}</si>" for x in order) + "</sst>").encode("utf-8")
    fixed: list[tuple] = []
    for info, data in out:
        if info.filename == "[Content_Types].xml":
            s = data.decode("utf-8")
            if "/xl/sharedStrings.xml" not in s:
                s = s.replace("</Types>", f'<Override PartName="/xl/sharedStrings.xml" ContentType="{_SST_CT}"/>'
                                          "</Types>")
            data = s.encode("utf-8")
        elif info.filename == "xl/_rels/workbook.xml.rels":
            s = data.decode("utf-8")
            ids = {int(x) for x in re.findall(r'Id="rId(\d+)"', s)}
            s = s.replace("</Relationships>", f'<Relationship Type="{_SST_REL}" Target="sharedStrings.xml" '
                                              f'Id="rId{max(ids, default=0) + 1}"/></Relationships>')
            data = s.encode("utf-8")
        fixed.append((info, data))
    tmp = p.with_name(p.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for info, data in fixed:
                z.writestr(info.filename, data)
                if info.filename == "xl/workbook.xml":
                    z.writestr("xl/sharedStrings.xml", sst)
            if "xl/workbook.xml" not in names:
                z.writestr("xl/sharedStrings.xml", sst)
        os.replace(tmp, p)
    finally:
        if tmp.exists():
            tmp.unlink()
    return p


def save_xlsx(wb, out: Path) -> Path:
    """Сохранить книгу openpyxl для Excel 2003: строки — в sharedStrings (см. shared_strings). Не вышло перевести
    — остаётся файл openpyxl (его конвертер тоже открывает, если нет форматированных строк)."""
    from .print_layout import prepare_book
    prepare_book(wb)
    xl_strings_not_formulas(wb)               # v0.62 (аудит, C-07): текст «=…» — строкой, не формулой
    wb.save(str(out))
    try:
        shared_strings(out)
    except Exception:  # noqa: BLE001
        pass
    return out


def _out(project: str, out_path: str | Path | None, name: str) -> Path:
    """Куда писать: out_path или папка out проекта (создаётся только та папка, куда пишем)."""
    out = Path(out_path) if out_path else project_paths(project)["out"] / name
    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def build_answers_table_docx(project: str, *, out_path: str | Path | None = None) -> Path:
    return _write_answers_docx(project, out_path, *_delivery_rows(project))


def _write_answers_docx(project, out_path, rows, _bn):
    doc = Document()
    set_default_font(doc, "Arial", 10)
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Mm(297), Mm(210)
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, m, Mm(12))
    doc.styles["Normal"].paragraph_format.space_after = Pt(3)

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
    if _bn:
        doc.add_paragraph().add_run("⚠ " + _bn).bold = True

    table = doc.add_table(rows=1, cols=len(_HEADERS))
    table.style = "Table Grid"
    table.alignment = WD_ALIGN_PARAGRAPH.CENTER
    table.autofit = False
    for column, width in zip(table.columns, _WIDTHS_MM):
        column.width = Mm(width)
    hdr = table.rows[0]
    set_repeat_header(hdr)
    for i, h in enumerate(_HEADERS):
        hdr.cells[i].width = Mm(_WIDTHS_MM[i])
        shade_cell(hdr.cells[i], _HEAD_FILL)
        cell_text(hdr.cells[i], h, bold=True, size=9, color=(255, 255, 255))

    for a in rows:
        cells = table.add_row().cells
        # ПОМЕТКИ ДЛЯ ЧЕЛОВЕКА (аудит): непроверенные/отклонённые и ответы со
        # слабой опорой на источники должны быть видны в самом документе; Т8 — и принятые с пометками проверки
        cell_text(cells[0], str(a.get("number", "")) + _number_mark(a), size=8)
        cell_text(cells[1], a.get("category", "") or "—", size=8)
        cell_text(cells[2], oos_volume_label(a) or "—", size=8)          # v0.62 (A-07)
        cell_text(cells[3], a.get("remark", "") or "—", size=9)
        cell_text(cells[4], _answer_body(a), size=9)   # ответ / правка / ГДЕ / БЫЛО / СТАЛО / ПРИЛОЖИТЬ
        # Удерживаем номер тома вместе с коротким предупреждением при печати.
        # Вся строка таблицы с многостраничным ответом по-прежнему может делиться.
        for paragraph in cells[4].paragraphs:
            line = paragraph.text
            if len(line) <= 500 and "Исходный PDF не исправлен" in line:
                paragraph.paragraph_format.keep_together = True
        cell_text(cells[5], _sources_ru(a), size=8, color=(0x44, 0x44, 0x44))
        cell_text(cells[6], _status_ru(a), size=9)

    out = _out(project, out_path, f"Ответы_на_замечания_{project}.docx")
    doc.save(str(out))
    return out


# ─────────────────────────────── XLSX ───────────────────────────────
def build_answers_table_xlsx(project: str, *, out_path: str | Path | None = None) -> Path:
    return _write_answers_xlsx(project, out_path, *_delivery_rows(project))


def _write_answers_xlsx(project, out_path, rows, _bn):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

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
    if _bn:
        ws.cell(row=r, column=1, value="⚠")
        ws.cell(row=r, column=5, value="⚠ " + _bn).fill = warn_fill
        r += 1
    for a in rows:
        values = [
            # пометка у номера — как в docx (Т9-А: лист «Пометки» описывал «⚠ПРОВЕРИТЬ», а в строках его не было)
            str(a.get("number", "")) + _number_mark(a),
            a.get("category", "") or "",
            oos_volume_label(a),             # v0.62 (A-07): замечание к нескольким томам — все тома
            a.get("remark", "") or "",
            _answer_body(a),                 # ответ / правка / ГДЕ / БЫЛО / СТАЛО / ПРИЛОЖИТЬ — с пометками (Т8)
            _sources_ru(a),
            _status_ru(a),
        ]
        for c, v in enumerate(values, 1):
            cell = ws.cell(row=r, column=c, value=xl_text(v))      # v0.62, C-07
            cell.alignment = wrap
            cell.border = border
        if a.get("status") not in ("accepted", "edited") or review_flags(a):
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
    return save_xlsx(wb, out)                  # строки — в sharedStrings (Excel 2003, Т9-А)


def build_all(project: str) -> dict[str, Path]:
    """Сформировать обе таблицы. Возвращает {'docx':…, 'xlsx':…}."""
    return {
        "docx": build_answers_table_docx(project),
        "xlsx": build_answers_table_xlsx(project),
    }


@dataclass(frozen=True)
class _Material:
    title: str
    verified: bool
    status: str

    @property
    def line(self) -> str:
        return f"{self.title} — {self.status}"


@dataclass(frozen=True)
class _Issue:
    """Результат сверки для печати. Не сохраняется в ответах и не читается из JSON."""
    complete: bool
    summary: str
    reason: str
    parts: tuple[dict, ...]
    attachments: tuple[_Material, ...] = ()
    sources: tuple[_Material, ...] = ()


def _issue(a: dict) -> _Issue | None:
    result = a.get("_issue")
    return result if isinstance(result, _Issue) else None


# Внесение может быть заявлено даже при пустом «стало». Только для исключения
# «разъяснение без правки». У открытых замечаний предупреждение безусловно.
_ISSUE_CLAIM = re.compile(
    r"\b(?:внес(?:л[аио]?|енн(?:ая|ые|ый|ое))?|(?:отражен|включен|учтен|доработан|пересмотрен|устранен)[оаы]?|"
    r"(?:устрани|исправи|измени|обнови|добави|дополни|доработа|пересмотре|переработа|актуализирова|"
    r"(?:от|с)?корректирова|уточни|замени|пересчита)л[аио]?|"
    r"(?:выполнен[аоы]?|выполнил[аи]?|произвел[аи]?)\s+(?:корректировк|правк|исправлен|изменен)\w*|"
    r"(?:корректировк|исправлен|изменен|правк)\w*\s+(?:выполнен|произведен)[оаы]?)\b", re.I)


# _has_claim считает «будет» перед глаголом признаком ещё не сделанной
# правки. Здесь и обещание не должно превращаться в разъяснение без правки.
_ISSUE_PROMISE = re.compile(
    r"\b(?:внес(?:у|ем|ете?|ешь|ут)|(?:исправ|добав|обнов)(?:лю|им|ите?|ишь|ят)|"
    r"(?:устран|измен|уточн|дополн|замен|отраз)(?:ю|им|ите?|ишь|ят)|"
    r"(?:доработа|пересчита|переработа|(?:от|с)?корректиру)(?:ю|ем|ете?|ешь|ют)|"
    r"буд(?:ет|ут)\s+(?:[а-я]+\s+){0,3}(?:исправлен|устранен|изменен|обновлен|доработан|переработан)[аоы]?|"
    r"(?:обязу|планиру|гарантиру)(?:ю|ем|ет|ют)(?:сь|ся)?\s+(?:[а-я]+\s+){0,3}"
    r"(?:внести|исправить|устранить|доработать|изменить|уточнить|дополнить|добавить|скорректировать))\b", re.I)


def _title_key(title: str) -> str:
    return " ".join(title.split())


def issue_attachment_titles(a: dict, rows: list[dict]) -> list[str]:
    """Требования одного замечания из ответа и всех его томов, в исходном порядке.

    В перечне неподтверждённый реквизит уже заменён заглушкой. Воспроизводим
    эту замену только для сравнения. Разные реквизиты под одной заглушкой
    не дают права отождествить два документа.
    """
    from .common import clean_ctrl
    from .docx_writer import _defuse_requisites

    titles = {}
    aliases = {}
    entities = [str(x) for x in a.get("unsupported_entities_att") or [] if str(x).strip()]
    for raw in attachment_list(a.get("attachments")):
        title = str(raw).strip()
        key = _title_key(title)
        if not key or key in titles:
            continue
        titles[key] = title
        rendered = clean_ctrl(title)
        if entities:
            rendered = _defuse_requisites(rendered, entities)[0]
        alias = _title_key(mark_text(rendered, a, numbers=False))
        aliases.setdefault(alias, set()).add(key)
    for row in rows:
        for raw in row.get("attachments") or []:
            title = str(raw).strip()
            key = _title_key(title)
            if key and key not in titles and len(aliases.get(key, ())) != 1:
                titles[key] = title
    return list(titles.values())


def _included(item: dict) -> bool:
    """Разрешён только проверенный файл текущего комплекта с относительным путём."""
    if not isinstance(item, dict) or item.get("verified") is not True or item.get("available") is not True:
        return False
    if type(item.get("size")) is not int or item["size"] <= 0:
        return False
    if not all(isinstance(item.get(k), str) and item[k].strip()
               for k in ("slot", "title", "name", "filename", "sha256", "comment")):
        return False
    return bool(re.fullmatch(r'Приложения/[^\\/:*?"<>|\x00-\x1f]+(?<![ .])', item["filename"])
                and re.fullmatch(r"[a-fA-F0-9]{64}", item["sha256"]))


def _all_included(a: dict, attachments: list[dict]) -> bool:
    if not attachments or not all(_included(item) for item in attachments):
        return False
    titles = {_title_key(item["title"]) for item in attachments}
    slots = {item["slot"] for item in attachments}
    return (len(titles) == len(slots) == len(attachments)
            and all(_title_key(str(x)) in titles for x in attachment_list(a.get("attachments"))))


def issue_needs_data(a: dict, attachments: list[dict]) -> bool:
    """Выпуск не снимает независимый запрос исходных данных после добавления файла."""
    text = final_answer_text(a)
    if data_reason(a) or text.lstrip().casefold().startswith("требуется"):
        return True
    if a.get("attachments") or attachments:
        return not _all_included(a, attachments)
    if str(a.get("missing_data") or "").strip() and not missing_text(a):
        # Старые версии выставляли requires_docs из любой непустой строки,
        # в том числе из «Нет.». Реальные заявки и приложения проверены выше.
        return False
    return bool(a.get("requires_docs"))


def _explanation(a: dict, *, attachments: list[dict] | None = None) -> bool:
    from ..pipeline.block1_answers import _EDIT_MADE_RX, _FUTURE_RX, _has_claim
    text = final_answer_text(a)
    return bool(text and not issue_needs_data(a, attachments or []) and not any(a.get(k) for k in (
        "edit_shall", "edit_was", "edit_location", "correction", "volume_edits", "target_volumes",
        "no_change", "answer_overclaims", "error",
        "placements", "force_apply"))
        and not calc_real(a) and not review_flags(a, any_status=True)
        and not _ISSUE_PROMISE.search(text.casefold().replace("ё", "е"))
        and not _has_claim(text, _EDIT_MADE_RX, _ACTIVE_EDIT_RX, _ISSUE_CLAIM, _FUTURE_RX))


def _attachment_statuses(a: dict, rows: list[dict], attachments: list[dict]) -> tuple[_Material, ...]:
    """Даже при неполном решении печатаем каждое требование из сырого перечня."""
    titles = {_title_key(t): t for t in issue_attachment_titles(a, rows)}
    by_title = {}
    counts = Counter()
    for item in attachments:
        title = item.get("title") if isinstance(item, dict) else None
        if not isinstance(title, str) or not title.strip():
            continue
        key = _title_key(title)
        titles.setdefault(key, title)
        by_title.setdefault(key, []).append(item)
        counts[str(item.get("slot"))] += 1
    result = []
    for key, title in titles.items():
        matches = by_title.get(key, [])
        item = matches[0] if len(matches) == 1 else {}
        ok = _included(item) and counts[item["slot"]] == 1
        if ok:
            status = "Включено в комплект — " + item["filename"]
        else:
            why = str(item.get("reason") or "").strip() if item.get("verified") is not True else ""
            status = "⚠ Приложение не включено. " + (why or "Нет подтверждённого файла этого выпуска.")
        result.append(_Material(mark_text(title, a), ok, status))
    return tuple(result)


def _source_statuses(a: dict, sources: list[dict]) -> tuple[_Material, ...]:
    """Статус привязан ко всей ссылке, включая выдержку, а не только к имени."""
    original = a.get("sources") or []
    if not original:
        return (_Material("Первоисточник", False, "⚠ Не указан. Нужны файл, место и выдержка."),)
    result = []
    for idx, raw in enumerate(original):
        src = raw if isinstance(raw, dict) else {}
        key = (src.get("file"), src.get("loc"), src.get("snippet") or src.get("text"))
        ref = source_ref_lines({"sources": [src]})[0]
        ref = _SRC_SEC_RX.sub(lambda m: m.group(1) + _SEC_RU_ALL.get(m.group(2), m.group(2)), ref)
        item = sources[idx] if idx < len(sources) and isinstance(sources[idx], dict) else {}
        same = (all(isinstance(v, str) and v.strip() for v in key)
                and key == tuple(item.get(k) for k in ("file", "loc", "text")))
        ok = (same and item.get("verified") is True
              and all(isinstance(item.get(k), str) for k in ("proof", "reason", "sha256"))
              and (not item["sha256"] or bool(re.fullmatch(r"[a-fA-F0-9]{64}", item["sha256"]))))
        if ok:
            status = "Первоисточник проверен"
        else:
            reason = str(item.get("reason") or "").strip() if same and item.get("verified") is not True else ""
            status = "⚠ Первоисточник не проверен. " + (reason or "Сверьте файл, место и выдержку.")
        result.append(_Material(ref, ok, status))
    if len(sources) > len(original):
        result.append(_Material("Первоисточники", False, "⚠ Список сверки не совпадает с ответом."))
    return tuple(result)


def _issue_decision(a: dict, decision, states: dict, meta: dict, *,
                    rows: list[dict], check_materials: bool) -> _Issue:
    """Подтверждённый фрагмент и решение по замечанию — независимые условия."""
    from .changes_table import _filled_src_note, _loc_for_volume
    from .docx_writer import _addressed_tokens

    d = decision if isinstance(decision, dict) else {}
    volumes = d.get("volumes")
    reason = d.get("reason") if isinstance(d.get("reason"), str) else ""
    reason = reason.strip()
    approved = (d.get("complete") is True and a.get("status") in ("accepted", "edited") and not pending_reason(a)
                and not a.get("no_change") and not meta.get("broken") and not meta.get("stale"))
    attachments = d.get("attachments") if isinstance(d.get("attachments"), list) else []
    sources = d.get("sources") if isinstance(d.get("sources"), list) else []
    files = _attachment_statuses(a, rows, attachments)
    refs = _source_statuses(a, sources) if check_materials or files else ()
    if refs:
        if (issue_needs_data(a, attachments) or not all(item.verified for item in (*files, *refs))
                or a.get("needs_ai") or source_warning(a) or a.get("inactive_sources") or a.get("_edition_error")):
            approved = False
    if (d.get("no_change") is True and volumes == {} and not states
            and _explanation(a, attachments=attachments)):
        summary = ("Разъяснение проверено специалистом. Правка томов не требуется." if approved
                   else "⚠ Разъяснение пока не подтверждено специалистом.")
        return _Issue(approved, summary, reason, (), files, refs)

    if not isinstance(volumes, dict):
        volumes = {}
    # Подтверждённое размещение фрагмента не решает противоречия адреса.
    # Сведения о фактически внесённом в старую копию фрагменте сохраняем.
    if note := table_location.report_note(a):
        approved = False
        if note not in reason:
            reason = "\n".join(filter(None, [reason, note]))
    specific = {}
    common = {}
    for part in volume_parts(a):
        if part["volume"]:
            specific[part["volume"]] = part
        else:
            common = part
    tokens = list(dict.fromkeys(str(t) for t in (
        *_addressed_tokens(a, set(volumes) | set(states)), *specific, *states, *volumes) if t))
    if any(not isinstance(t, str) or not t.strip() or t != t.strip() for t in volumes):
        approved = False
    parts = []
    missing = []
    for token in tokens or [""]:
        data = volumes.get(token)
        data = data if isinstance(data, dict) else {}
        state = states.get(token) or {}
        evidence = {k: data.get(k) if isinstance(data.get(k), str) else ""
                    for k in ("place", "filename", "before", "after", "reason")}
        from_pdf = bool(data.get("from_pdf") or state.get("from_pdf")
                        or evidence["filename"].upper().endswith("_РАБОЧАЯ_КОПИЯ_ИЗ_PDF.DOCX"))
        if from_pdf or state.get("origin_warning"):
            approved = False
        before, after = evidence["before"], evidence["after"]
        kind = data.get("kind")
        confirmed = bool(token and kind in ("manual", "auto") and not state.get("stale")
                         and not state.get("origin_warning")
                         and not meta.get("broken") and not meta.get("stale")
                         and all(evidence[k].strip() for k in ("place", "filename", "after"))
                         and (kind == "auto" or before.strip()) and before.strip() != after.strip())
        if not confirmed:
            missing.append(token)
        part = specific.get(token, common)
        loc = part.get("location") or a.get("edit_location") or ""
        if token and not specific.get(token):
            loc = state.get("location") or _loc_for_volume(str(loc), token) or loc
        proposal = data.get("proposed") if isinstance(data.get("proposed"), str) else ""
        planned = part.get("shall") or proposal or a.get("edit_shall") or a.get("correction") or ""
        old = part.get("was", a.get("edit_was")) or ""
        old_note = str(state.get("note") or "").strip()
        if confirmed:
            # Статус изменился, но основание прежнего решения и ссылки остаются.
            old_note = re.sub(r"^(?:в разделе ручного размещения|текст оставлен для ручного размещения)[.;]?\s*",
                              "", old_note, flags=re.I)
            old_note = re.sub(r"\s*(?:[—:,]\s*|\bи\s+)?\b(?:внести|внесите) вручную(?: в нужный пункт)?\.?(?=;|$)",
                              "", old_note, flags=re.I)
        old_status = str(state.get("status") or "")
        if old_status.startswith(("⚠", "✗")):
            old_note = "Исходная проверка — " + old_status + ("\n" + old_note if old_note else "")
        detail = evidence["reason"].strip()
        if confirmed and pending_reason(a) and detail == "Внесение подтверждено в проверенном томе.":
            detail = "Совпадение текста в томе подтверждает только размещение этого фрагмента."
        if from_pdf and confirmed and detail in (
            "Внесение подтверждено в проверенном томе.",
            "Текст и место сверены, правка принята.",
            "Текст и место сверены только в рабочей копии Word из PDF. Исходный PDF не исправлен.",
        ):
            detail = ""
        notes = [detail, old_note, _filled_src_note(state), str(state.get("stale") or ""),
                 str(state.get("origin_warning") or "")]
        if confirmed:
            status = ("Ручная правка подтверждена после сверки" if kind == "manual"
                      else "Автоматическая запись подтверждена")
        else:
            status = "⚠ Внесение правки не подтверждено"
        if from_pdf:
            status += (" только в рабочей копии Word из PDF" if confirmed else ". Рабочая копия Word из PDF")
            status += ". Исходный PDF не исправлен"
        parts.append(dict(evidence, token=token, confirmed=confirmed, label=status,
                          plan_location=_mark_unconfirmed(ru_sections(loc), a), plan_before=old,
                          plan_after=mark_text(plain_md(planned), a),
                          reason="\n".join(dict.fromkeys(n for n in notes if n))))
    complete = bool(approved and not missing and not d.get("no_change"))
    if complete:
        summary = "Специалист подтвердил исполнение замечания по всем томам."
    else:
        summary = "⚠ Внесение правки не подтверждено по замечанию в целом."
        if missing and missing != [""]:
            summary += " Требуют сверки тома " + ", ".join(t for t in missing if t) + "."
        elif not missing:
            summary += " Подтверждение отдельных фрагментов не закрывает замечание."
        if pending := pending_reason(a):
            summary += " Замечание открыто. До выдачи нужно " + pending.rstrip(".") + "."
    return _Issue(complete, summary, reason, tuple(parts), files, refs)


def _issue_body(a: dict, issue: _Issue) -> str:
    lines = [issue.summary]
    details = _edit_block(a)
    if issue.reason and not issue.complete:
        if reason := table_location.separate(issue.reason, a, details):
            lines.append(reason)
    if issue.attachments:
        lines.append("Приложения\n" + "\n".join(item.line for item in issue.attachments))
    for p in issue.parts:
        heading = f"Том {p['token']}. " if p["token"] else ""
        # Word делит даже абзац с keepLines внутри многостраничной строки.
        # Номер и граница подтверждения должны помещаться на одной строке.
        label = p["label"]
        if label.endswith(". Исходный PDF не исправлен"):
            label = "Исходный PDF не исправлен.\n" + label.removesuffix(". Исходный PDF не исправлен")
        lines.append(heading + label + ".")
        if p["confirmed"]:
            lines.append(f"Файл «{p['filename']}». {p['place']}")
            if p["before"]:
                lines.append(f"Было «{p['before']}»")
            lines.append(f"В файле «{p['after']}»")
        if reason := table_location.separate(p["reason"], a, details):
            lines.append("Основания и исходные пометки\n" + reason)
    text = _mark_answer(final_answer_text(a), a)
    if unanswered(a):
        lines.append("Ответ не подготовлен. Требуется проверка специалистом.")
    if text:
        lines.append(text if issue.complete else "Черновик ответа для проверки\n«" + text + "»")
    corr = str(a.get("correction") or "").strip()
    if corr and corr not in final_answer_text(a):
        lines.append("Описание предлагаемой правки\n«" + mark_text(corr, a) + "»")
    if edit_incomplete(a) and _reason(a):
        lines.append("Причина проверки исходного предложения\n" + _mark_unconfirmed(fkko_not_number(_reason(a)), a))
    if details:
        lines.append("Исходное предложение и материалы проверки" + details)
    return "\n\n".join(lines)


def build_issue_documents(project: str, out_dir: Path, decisions: dict, *,
                          answers: list[dict] | None = None) -> dict[str, Path]:
    """Четыре документа из одного снимка, без перепроверки и перезаписи ответов."""
    from .changes_table import _write_issue_changes
    from .gaps import build_gaps_xlsx

    data = _answers(project).get("answers", []) if answers is None else answers
    states, fresh, meta = _delivery_statuses(project, data)
    warning = str(meta.get("note") or "") if meta.get("broken") or meta.get("stale") else ""
    rows = []
    seen = set()
    # До версии 0.67 интерфейс передавал только решения по томам.
    check_materials = isinstance(decisions, dict) and any(
        isinstance(d, dict) and ("sources" in d or "attachments" in d) for d in decisions.values())
    reports = {}
    for volume in (meta.get("report") or {}).get("volumes") or []:
        for report_row in volume.get("rows") or []:
            if isinstance(report_row, dict) and report_row.get("attachments"):
                reports.setdefault(str(report_row.get("number")), []).append(report_row)
    for original in data:
        a = table_location.report_copy(project, dict(_with_corr(original, fresh, meta=meta)))
        a.pop("_corr_unapplied", None)
        a.pop("_corr_scope", None)
        number = str(a.get("number", ""))
        if not number.strip() or number != number.strip() or number == "None" or number in seen:
            raise ValueError(f"Пустой или повторяющийся номер замечания №{number}. Уточните нумерацию ответов.")
        seen.add(number)
        d = decisions.get(number) if isinstance(decisions, dict) else None
        issue = _issue_decision(a, d, states.get(number) or {}, meta,
                                rows=reports.get(number, []), check_materials=check_materials)
        if isinstance(d, dict) and d.get("complete") is True and not issue.complete:
            failed = next((item.line for item in (*issue.attachments, *issue.sources) if not item.verified), "")
            raise ValueError(f"Замечание №{number}. Решение расходится с данными проверки. {failed or issue.summary}")
        a["_issue"] = issue
        rows.append(a)
    dest = Path(out_dir)
    name = re.sub(r'[\\/:*?"<>|]+', "_", project)
    name = f"Ответы_на_замечания_{name}"
    paths = {
        "answers_docx": dest / (name + ".docx"),
        "answers_xlsx": dest / (name + ".xlsx"),
        "changes": dest / "ТАБЛИЦА_изменений.xlsx",
        "gaps": dest / "ВЕДОМОСТЬ_недостающих_данных.xlsx",
    }
    # Даже если передали папку обычного экспорта, текущий комплект не затираем.
    project_dirs = project_paths(project)
    if dest.resolve() in (project_dirs["root"].resolve(), project_dirs["out"].resolve()):
        raise ValueError("Для комплекта нужна отдельная папка. Рабочие документы не изменены.")
    for path in paths.values():
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"Файл «{path.name}» уже существует. Выберите новую папку.")
    _write_answers_docx(project, paths["answers_docx"], rows, warning)
    _write_answers_xlsx(project, paths["answers_xlsx"], rows, warning)
    _write_issue_changes(rows, paths["changes"], warning)
    build_gaps_xlsx(project, out_path=paths["gaps"], answers=rows)
    return paths


def build_deliverables(project: str, out_dir: str | Path | None = None, *,
                       errors: list | None = None) -> dict[str, Path]:
    """Все сдаточные документы по ответам одной командой (Т8, C8: после правок их нужно перевыпустить):
    «Ответы_на_замечания_<проект>.docx/.xlsx», «ТАБЛИЦА_изменений.xlsx», «ВЕДОМОСТЬ_недостающих_данных.xlsx».
    out_dir — папка (по умолчанию out проекта). answers.json меняется только перепроверкой пометок у ответов, правленых
    без неё (v0.62, D-02: flags_stale).
    v0.62, D-04: каждый файл — отдельно: открытый в Excel/Word файл не мешает остальным; не обновлённые — строками в
    errors (если список передан), иначе — исключение со сводкой «не обновлены: …» после попытки записать все."""
    from .docx_writer import _atomic_save
    from .working_set import filenames, writers, write_checked
    from ..paths import check_directory
    d = Path(out_dir) if out_dir else project_paths(project)["out"]
    check_directory(d)
    d.mkdir(parents=True, exist_ok=True)
    try:                                       # v0.62, D-02: пометки ответов, правленых без перепроверки, — заново
        from ..pipeline.block1_answers import recheck_stale_flags
        recheck_stale_flags(project)
    except Exception as e:  # noqa: BLE001 — не перепроверенные останутся с пометкой «пометки не перепроверены»
        print(f"[deliverables] перепроверка пометок не выполнена: {e}", flush=True)

    # Старые клиенты ожидают четыре постоянных имени и допускают частичное обновление.
    # Файл с ошибкой записи не должен заменять ранее подготовленный документ.
    jobs = writers(project, _working_rows(project))
    out: dict[str, Path] = {}
    bad: list[str] = []
    for key, name in filenames(project).items():
        try:
            _atomic_save(d / name, lambda tmp, write=jobs[key]: write_checked(tmp, write))
            out[key] = d / name
        except PermissionError:
            from .docx_writer import busy_text
            bad.append(busy_text([name], again="повторите"))
        except Exception as e:  # noqa: BLE001
            bad.append(f"«{name}»: {str(e)[:200]}")
    if bad:
        if errors is None:
            raise RuntimeError("не обновлены: " + "; ".join(bad)
                               + (f" (обновлены: {', '.join(p.name for p in out.values())})" if out else ""))
        errors.extend(bad)
    return out


# ─────────────── v0.62 (аудит, C-07): текст ячейки xlsx ───────────────
XL_CELL_MAX = 32767                # предел длины текста ячейки Excel; openpyxl молча обрезает до него
XL_FULL_TEXT = "в «Ответы на замечания» (docx)"
_XL_FORMULA_START = ("=", "+", "-", "@")
_XL_NUMBER_RX = re.compile(r"[+\-]?\d+(?:[.,]\d+)?(?:[eE][+\-]?\d+)?")


def xl_text(v, full: str = XL_FULL_TEXT):
    """Значение для ячейки xlsx: без управляющих символов (openpyxl на них падает: IllegalCharacterError) и не длиннее
    предела ячейки Excel — длинный текст обрезается С ПОМЕТКОЙ, где полный текст (раньше openpyxl молча обрезал до 32 767
    знаков). Не строка — как есть."""
    if not isinstance(v, str):
        return v
    from .common import clean_ctrl
    v = clean_ctrl(v)
    if len(v) > XL_CELL_MAX:
        n = len(v)
        mark = f" … [обрезано: в ячейке Excel не больше {XL_CELL_MAX} знаков, а текст — {n}; полный текст — {full}]"
        v = v[:XL_CELL_MAX - len(mark)].rstrip() + mark
    return v


def xl_strings_not_formulas(wb) -> int:
    """Текст, который начинается с «=», «+», «-», «@», — СТРОКА, а не формула: openpyxl записывал «= 10191,18*0,005 = …»
    (цитата формулы тома) формулой, Excel показывал ошибку или предлагал «восстановить» файл. Такой ячейке ставится тип
    «строка» и признак «текст» (quotePrefix: при правке ячейки в Excel она не станет формулой). Число («-5») не трогается.
    Программа сама формул в сдаточные не пишет. → сколько ячеек исправлено."""
    n = 0
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                v = cell.value
                if not isinstance(v, str) or not v.startswith(_XL_FORMULA_START) or _XL_NUMBER_RX.fullmatch(v):
                    continue
                if cell.data_type == "f":
                    cell.data_type = "s"
                cell.quotePrefix = True
                n += 1
    return n



def stale_notes(a: dict) -> list[str]:
    """v0.62, аудит B-09: нормативы ответа (ответ, описание правки, «стало», правки по томам, задание расчётчику), которые
    справочник программы числит заменёнными или утратившими силу, — мягкая пометка «проверить» (правку не блокирует, в том
    не пишется)."""
    try:
        from .docx_writer import stale_normatives
    except Exception:  # noqa: BLE001
        return []
    a = request_view(a)
    texts = [str(a.get(k) or "") for k in ("answer", "correction", "edit_shall")]
    texts.append(calc_display(a.get("calc_task") or ""))
    texts += [str((ed or {}).get("edit_shall") or "") for ed in (a.get("volume_edits") or {}).values() if isinstance(ed, dict)]
    seen: list[str] = []
    for t in texts:
        for _ref, note in stale_normatives(t):
            if note not in seen:
                seen.append(note)
    return [f"⚠ ПО СПРАВОЧНИКУ ПРОГРАММЫ: {n}" for n in seen[:4]]


def _checks_failed(a: dict) -> list[str]:
    """Проверки ответа, не выполненные при перепроверке из-за сбоя программы (volumes.checks_failed)."""
    from ..pipeline.volumes import checks_failed
    return checks_failed(a)


def check_fail_notes(a: dict) -> list[str]:
    """v0.63, круг 7: защитная проверка ответа не выполнена из-за сбоя программы — отдельной строкой сдаточных и
    карточки: что не проверено и что делать; правка такого ответа вносится только вручную."""
    cf = _checks_failed(a)
    if not cf:
        return []
    from ..pipeline.volumes import checks_failed_hint
    return ["⚠ ПРОВЕРКА НЕ ВЫПОЛНЕНА: " + checks_failed_hint(cf) + "; до этого правка в том вносится только вручную"]


def unchecked_notes(a: dict) -> list[str]:
    """v0.62, R_B (R-07): сторож сверил реквизиты ответа не полностью (сработал предел дорогих проверок на сбойном тексте
    ИИ) — отдельной строкой: выдумка за пределом не названа, поэтому правка — только вручную."""
    try:
        from .docx_writer import B_LONG_LABEL
    except Exception:  # noqa: BLE001
        return []
    if any(B_LONG_LABEL in [str(x) for x in (a.get(k) or [])]
           for k in ("unsupported_entities", "unsupported_entities_shall", "unsupported_entities_att")):
        return ["⚠ РЕКВИЗИТЫ ПРОВЕРЕНЫ НЕ ПОЛНОСТЬЮ: в тексте слишком много номеров и записей — программа сверила с "
                "источниками не все; проверить по источникам, в том правка вносится только вручную"]
    return []


MARK_FOREIGN = "[⚠ посторонние символы — проверить]"


def _mark_foreign(t: str) -> str:
    """v0.62, аудит B-12: после каждого куска посторонней письменности — пометка (повторно не ставится)."""
    try:
        from .docx_writer import B_FOREIGN_RX
    except Exception:  # noqa: BLE001
        return t
    for m in reversed(list(B_FOREIGN_RX.finditer(t or ""))):
        t = _put_mark(t, m.end(), MARK_FOREIGN)
    return t


def _mark_stale(t: str) -> str:
    """v0.62, R_B (R-03): после норматива, который справочник программы числит заменённым или отменённым, —
    «[⚠ по справочнику программы заменён на … — проверить]» (замена — до первой скобки); повторно не ставится. Только у
    вхождения, которое нашла проверка (допроверка, п. 4: «ответ Росприроднадзора № 274» рядом с ПП РФ № 274 — без
    пометки), упоминание-история («(ранее СНиП 2.07.01-89)») — без пометки."""
    try:
        from .docx_writer import stale_normatives_at
    except Exception:  # noqa: BLE001
        return t
    ins: list[tuple[int, str]] = []
    for _a, end, ref, note in stale_normatives_at(t or ""):
        if end < 0:
            continue
        what = note.split(" заменён", 1)[1] if " заменён" in note else note.split(" утратил силу", 1)[-1]
        verb = "заменён" if " заменён" in note else "утратил силу"
        what = re.split(r" \(| — проверить", what, 1)[0].strip(" ,;")
        mark = f"[⚠ по справочнику программы {verb}{(' ' + what) if verb == 'заменён' and what else ''} — проверить]"
        ins.append((end, mark))
    for pos, mark in sorted(set(ins), reverse=True):
        # R-F-06 (итоговая проверка): у норматива уже стоит пометка («[⚠ нет в источниках]») — _put_mark вторую подряд не
        # ставит, и «заменён по справочнику» терялось в ручном файле, PDF и перечне: причина дописывается в стоящую пометку
        # через «;» («[⚠ нет в источниках; по справочнику программы заменён на … — проверить]»), повторно — нет
        m = re.match(r" ?\[⚠ ([^\[\]]*)\]", t[pos: pos + 600])
        if m is None:
            t = _put_mark(t, pos, mark)
        elif mark[3:-1] not in m.group(1):
            j = pos + m.end() - 1
            t = t[:j] + "; " + mark[3:-1] + t[j:]
    return t


def foreign_notes(a: dict) -> list[str]:
    """v0.62, аудит B-12: посторонние символы в любом поле ответа (и в «Задании расчётчику», которого в таблице нет)."""
    try:
        from .docx_writer import foreign_script
    except Exception:  # noqa: BLE001
        return []
    a = request_view(a)
    texts = [str(a.get(k) or "") for k in ("answer", "correction", "edit_shall")]
    texts.extend((calc_display(a.get("calc_task") or ""), str(a.get("missing_data") or "")))
    texts += [str(x) for x in (a.get("attachments") or [])]
    texts += [str((ed or {}).get("edit_shall") or "") for ed in (a.get("volume_edits") or {}).values() if isinstance(ed, dict)]
    found: list[str] = []
    for t in texts:
        for x in foreign_script(t):
            if x not in found:
                found.append(x)
    return [f"⚠ В ТЕКСТЕ ПОСТОРОННИЕ СИМВОЛЫ ({'; '.join(found[:3])}) — проверить"] if found else []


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
    _errs: list = []                          # v0.62, D-04: обновлённые — печатаются, не обновлённые — код возврата 1
    for _k, _v in build_deliverables(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None, errors=_errs).items():
        print(f"{_k}: {_v}")
    for _e in _errs:
        print(f"НЕ ОБНОВЛЁН: {_e}")
    if _errs:
        raise SystemExit(1)
