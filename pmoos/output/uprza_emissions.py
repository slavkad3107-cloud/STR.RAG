# -*- coding: utf-8 -*-
"""Выбросы ЗВ из таблиц томов ООС → выгрузка для УПРЗА.

v0.55 (15.09.2026): г/с и т/год берутся из таблиц «Перечень загрязняющих веществ» самого тома
(раньше — только из текста ответов ИИ, и выгрузка была пустой). После декодирования шрифта
таблица читается построчно:

    0301 Азота диоксид (Двуокись азота;
    пероксид азота)
    ПДК м/р 0,20000
    3
    0,3677651
    1,880935

v0.56 «Приёмка» (06.11.2026, проверка Т7 на ПРИМЕРЕ). Раньше каждый фрагмент базы разбирался
отдельно: подпись таблицы и период брались «первые в фрагменте», дубли перекрытия схлопывались по
(код, стр., значения). Итог: строки «2045 год» со стр. 35 уходили в «строительство» с подписью
следующей таблицы, 15 настоящих строк разных этапов терялись как «дубли», 0123 «диЖелезо…»
(строчная буква) и 0703 в научной записи не распознавались, блок «Всего за период» не выгружался,
№ ИЗА брались из номеров писем. Теперь:

  1. stitch_chunks() — фрагменты одной страницы склеиваются по перекрытию (нарезка идёт с
     перекрытием ~200 знаков), из начала страницы убирается штамп (номер листа запоминается);
  2. scan_document() — том читается ПОДРЯД, как человек: подпись таблицы, период, этап
     строительства («Земляные работы…», «Всего за период…») и год эксплуатации («2025 год»)
     берутся по ближайшему заголовку ВЫШЕ строки; лист расчёта источника — «Источник: 5501-5510»;
  3. строка: код (со строчной буквы — только если код есть в справочнике ЗВ), наименование,
     критерий, класс, г/с и т/год ТЕКСТОМ, как в томе (без округления): научная запись, два
     числа в одной строке, разрыв экспоненты переносом («7,3787000E-» / «09»), прочерк г/с
     в блоке «Всего за период»;
  4. контроль: строки блока сверяются с итогом «Всего веществ» ЭТОГО ЖЕ блока (тот же том,
     таблица, период, этап/год): число веществ, сумма г/с и сумма т/год;
  5. № ИЗА — только рядом со словами «ИЗА / источник / ист.» и из таблиц «Параметры источников
     выбросов»; диапазоны («5501-5510») разворачиваются; номера писем и документов не берутся.

Доработка по ревью (06.11.2026): после номера «источника» не должно стоять единицы, дробной части,
года или хвоста документа («источника 1500 м», «2000 мг/м3», «3209-85» — не ИЗА); номер, известный
только из диапазона, помечается (в «Параметрах источников» его может не быть); сумма блока сверяется
с допуском на округление строк тома; повтор строки внутри блока убирается ДО сверки с итогом;
таблицы-единицы пропускаются, только если повторяют текст своей страницы PDF, а отдельные таблицы
DOCX/XLSX вида «Перечень» разбираются (ячейки «|» → строки).
"""
from __future__ import annotations

import bisect
import itertools
import re
from decimal import Decimal, InvalidOperation

# ─────────────────────────── строки таблиц выбросов ───────────────────────────
_ROW_RX = re.compile(r"^\s*(\d{4})\s+(\S.*?)\s*$")                  # «0301 Азота диоксид…»
_NUMTOK = r"\d+[.,]\d+(?:[eE][-+]?\d+)?"
_NUM_RX = re.compile(rf"^\s*({_NUMTOK})\s*$")                        # одно число с дробной частью
_NUMS_RX = re.compile(rf"^\s*(?:{_NUMTOK}|[-–—])(?:\s+(?:{_NUMTOK}|[-–—]))+\s*$")   # несколько в строке
_DASH_RX = re.compile(r"^\s*[-–—]\s*$")
_CRIT_RX = re.compile(r"(ПДК\s*(?:м\.?\s*/?\s*р\.?|с\.?\s*/?\s*с\.?|с\.?\s*/?\s*г\.?)|ОБУВ)\s*"
                      r"(\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?)?", re.I)
_CLASS_RX = re.compile(r"^\s*([1-4])\s*$")
_INT_RX = re.compile(r"^\s*(\d{1,4})\s*$")
_EXP_BREAK_RX = re.compile(r"\d[.,]\d+[eE][-+]?$")                    # «7,3787000E-» (продолжение ниже)
_EXP_TAIL_RX = re.compile(r"^(\d{1,3})(?=\s|$)")
_HEADER_WORDS = {"вещество", "использ.", "использ", "кри-", "критерий", "терий", "значение", "критерия,",
                 "критерия", "мг/м3", "мг/м³", "класс", "опас-", "ности", "опасности", "выброс", "загрязняющего",
                 "вещества", "вещества,", "код", "наименование", "г/с", "г/сек.", "г/сек", "т/год", "т/г",
                 "(г/с)", "(т/год)", "(т/г)", "оценки", "используемый"}


class _HeaderRx:
    """Строка шапки таблицы «Перечень»: все слова — из словаря шапки («Использ. Кри-», «г/сек.»…)."""
    @staticmethod
    def match(s: str) -> bool:
        toks = (s or "").lower().split()
        return bool(toks) and all(t in _HEADER_WORDS for t in toks)


_HEADER_RX = _HeaderRx()
_WEAK_HEADER_WORDS = {"вещество", "вещества", "вещества,", "загрязняющего", "оценки"}


def _strong_header(s: str) -> bool:
    """Шапка, которая НЕ может быть хвостом названия («Взвешенные ⏎ вещества» — это название)."""
    toks = (s or "").lower().split()
    return _HEADER_RX.match(s) and any(t not in _WEAK_HEADER_WORDS for t in toks)
_TOTAL_RX = re.compile(r"^\s*Всего\s+веществ\s*:?\s*(\d+)?\s*(.*)$", re.I)
_SUBTOTAL_RX = re.compile(r"^\s*(?:в\s+том\s+числе\s+тв[её]рдых|жидких\s*/?\s*газообразных)\s*:?\s*(\d+)?\s*(.*)$",
                          re.I)
_YEAR_HEAD_RX = re.compile(r"^\s*(?:на\s+)?((?:19|20)\d\d)\s*(?:г\.?|год)\s*\.?\s*$", re.I)
_PERIOD_TOTAL_RX = re.compile(r"^\s*Всего\s+за\s+(?:весь\s+)?период", re.I)
_TABLE_CAP_RX = re.compile(r"^\s*Таблица\s*(\d+(?:\.\d+)*)\.?")      # подпись: «Таблица 3.4.» в начале строки
_LIST_CAP_RX = re.compile(r"^\s*Перечень\s+загрязняющих\s+веществ", re.I)
_LIST_WORDS_RX = re.compile(r"Перечень\s+загрязняющих\s+веществ", re.I)
_APPENDIX_RX = re.compile(r"^\s*Приложение\s+(?:№\s*)?(\d+(?:\.\d+)*)\.?(?:\s|$)")
_SHEET_RX = re.compile(r"^\s*Источник(?:\s+выбросов)?\s*(?::|№)?\s*(\d{4}(?:\s*[-–]\s*\d{4})?)\s*[.;,]?\s*$",
                       re.I)                                         # лист расчёта: «Источник: 5501-5510»
_SHEET_NAME_RX = re.compile(r"^\s*Название\s*:\s*(\S.{0,60}?)\s*$")
_PARAMS_TITLE_RX = re.compile(r"^\s*Параметры\s+источников\s+выбросов\s*$", re.I)
_CAPTION_RX = re.compile(r"(период[а-я]*\s+(?:строительств|эксплуатац|реконструкц)[а-я]*|"
                         r"строительн[а-я]+\s+период|эксплуатац[а-я]+\s+период|"
                         r"при\s+(?:реконструкции|строительстве|эксплуатации)|"
                         r"в\s+период\s+(?:реконструкции|строительства|эксплуатации))", re.I)
_PERIOD_RX = _CAPTION_RX

# ─────────────────────────── штамп листа ───────────────────────────
_STAMP_TOKEN_RX = re.compile(r"^(?:\S*\d+/\d+/\d+-\S*|Лист|Изм\.?|Кол\.?\s*уч\.?.*|Подп\.?|Дата|№\s*док\.?|\.)$")
_GARBLE_SHIFT = 0x1D6           # та же таблица, что docx_writer.decode_garbled («Ⱦɚɬɚ» → «Дата»)
_GARBLE_EXTRA = {"ʋ": "№", "ɺ": "ё", "ʌ": "/", "Ɫ": "Л"}

# ─────────────────────────── № ИЗА ───────────────────────────
_IZA_KW = (r"(?:\bИЗА\b|\bист\.|\bисточник(?:и|а|ов|ам|ами|ах|ом|у|е)?\b"
           r"(?:\s+(?:выбросов|выброса|выделения|загрязнения)(?:\s+атмосферы)?)?)")
_IZA_NUM = r"\d{4}(?:\s*[-–]\s*\d{4})?"
# после номера — НЕ единица измерения («от источника 1500 м», «источник 2000 мг/м3», «источником 1200 кВт»),
# не дробная часть («1500,5 м»), не хвост номера документа («3209-85») и не год («2016 г», «2018 года»)
_IZA_UNIT = r"(?:мм|см|км|м|мкг|мг|кг|гг|г|т|МВт|кВт|Вт|кВА|шт|%|л|руб|га|дБ|°)"
_IZA_RX = re.compile(_IZA_KW + r"\s*(?:№\s*№|№№|№|:)?\s*(" + _IZA_NUM + r"(?:\s*(?:,|\+|и)\s*" + _IZA_NUM + r")*)"
                     r"(?![\d/])(?![.,]\d)(?!\s*[-–—]\s*\d)(?!\s*(?:г\.|гг\.|год))"
                     r"(?!\s*" + _IZA_UNIT + r"(?![А-Яа-яЁёA-Za-z]))", re.I)
_IZA_PARAM_NO_RX = re.compile(r"^\s*(\d{4})\s*$")
_IZA_PARAM_HEAD_RX = re.compile(r"^\s*Код\s+в-ва", re.I)

KIND_LIST = "строка перечня"          # строка таблицы «Перечень загрязняющих веществ» (этап / год)
KIND_TOTAL = "итог за период"         # блок «Всего за период …» (годовые итоги, г/с — прочерк)
KIND_SHEET = "расчёт источника"       # лист расчёта одного источника (приложение: «Дизель», ДЭС)
KIND_OTHER = "строка таблицы"         # таблица без «Перечня» или без подписи


def _num(s: str) -> float | None:
    try:
        return float(str(s).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _dec(s: str | None) -> Decimal | None:
    if s in (None, ""):
        return None
    try:
        return Decimal(str(s).replace(",", "."))
    except InvalidOperation:
        return None


def _num_text(tok: str) -> str:
    """Число ТЕКСТОМ, как в томе: десятичная запятая, «E» заглавная, без округления."""
    t = tok.strip().replace(".", ",")
    return t.replace("e", "E")


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _ungarble(s: str) -> str:
    out = []
    for ch in s or "":
        o = ord(ch)
        if ch in _GARBLE_EXTRA:
            out.append(_GARBLE_EXTRA[ch])
        elif 0x0230 <= o <= 0x02AF and 0x0410 <= o + _GARBLE_SHIFT <= 0x044F:
            out.append(chr(o + _GARBLE_SHIFT))
        else:
            out.append(ch)
    return "".join(out)


def _dehyphen_join(parts: list[str]) -> str:
    """Строки подписи/заголовка в одну: «асфальтобетон-» + «ные работы» → «асфальтобетонные работы»."""
    out = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if not out:
            out = p
        elif re.search(r"[А-Яа-яЁёA-Za-z]-$", out) and re.match(r"[а-яёa-z]", p):
            out = out[:-1] + p
        else:
            out = out + " " + p
    return re.sub(r"\s+", " ", out).strip()


_KNOWN: set[str] | None = None


def _known_codes() -> set[str]:
    """Коды справочника ЗВ (data/entities/pollutants.yaml + пользовательский)."""
    global _KNOWN
    if _KNOWN is None:
        try:
            from ..entities import pollutants
            _KNOWN = {str(p.get("code") or "").strip() for p in pollutants() if p.get("code")}
        except Exception:  # noqa: BLE001 — справочник недоступен: строчные имена не принимаем
            _KNOWN = set()
    return _KNOWN


def _row_start(s: str, known: set[str]):
    """Начало строки таблицы: «0301 Азота…»; со строчной буквы («0123 диЖелезо…») — только код
    из справочника ЗВ (иначе «2045 год» стал бы «кодом»)."""
    m = _ROW_RX.match(s)
    if not m:
        return None
    name = m.group(2)
    ch = name[0]
    if not ch.isalpha():
        return None
    if ch.islower() and m.group(1) not in known:
        return None
    return m


def _crit_name(raw: str) -> str:
    t = re.sub(r"[\s.]", "", raw.upper())
    if t.startswith("ОБУВ"):
        return "ОБУВ"
    tail = t[3:]
    if "М" in tail:
        return "ПДК м/р"
    if "Г" in tail:
        return "ПДК с/г"
    return "ПДК с/с"


# ─────────────────────────── склейка фрагментов базы ───────────────────────────
def _page_no(pl: dict) -> int | None:
    """Страница PDF фрагмента. У DOCX/XLSX страниц нет: loc «абз. ~40» / «таблица 3» — это номер
    абзаца или таблицы, а не страница (page_number у них — та же цифра из loc)."""
    loc = str(pl.get("loc") or "")
    if loc and not re.match(r"\s*стр\.?\s*\d", loc, re.I):
        return None
    v = pl.get("page_number")
    if isinstance(v, int):
        return v
    m = re.search(r"\d+", loc)
    return int(m.group(0)) if m else None


def _join_overlap(pieces: list[str]) -> str:
    """Фрагменты одной страницы → текст страницы: следующий фрагмент начинается с конца
    предыдущего (перекрытие ~200 знаков) — общий кусок берётся один раз."""
    out = ""
    for p in pieces:
        if not out:
            out = p
            continue
        best = 0
        for k in range(min(len(out), len(p), 700), 15, -1):
            if out.endswith(p[:k]):
                best = k
                break
        out = out + p[best:] if best else out + "\n" + p
    return out


def stitch_chunks(chunks: list[dict]) -> dict[str, list[tuple[int | None, str, bool, str]]]:
    """Фрагменты базы (payload: file, loc, page_number, chunk_index, is_table, text) →
    {файл: [(стр., текст единицы, is_table, loc), …]} в порядке тома."""
    groups: dict[tuple, list[dict]] = {}
    for c in chunks:
        key = (c.get("file") or "", _page_no(c), str(c.get("loc") or ""), bool(c.get("is_table")))
        groups.setdefault(key, []).append(c)
    by_file: dict[str, list[tuple]] = {}
    for (f, pg, _loc, is_t), cs in groups.items():
        cs.sort(key=lambda c: _int(c.get("chunk_index")))
        pieces = [str(c.get("text") or "") for c in cs]
        if is_t and any(c.get("table_cut") == "rows" for c in cs):
            # v0.63: индекс новой версии — таблица разрезана по целым строкам без перекрытия, у куска записана его
            # приклеенная шапка (chunking.build_chunks): снимается ровно она, куски соединяются переводом строки
            by_file.setdefault(f, []).append((pg if pg is not None else -1, _int(cs[0].get("chunk_index")), is_t,
                                              _join_row_pieces(cs), _loc))
            continue
        if is_t and len(pieces) > 1:   # к продолжению таблицы приклеена шапка — снимаем перед склейкой
            head = next((ln.strip() for ln in pieces[0].splitlines() if ln.strip()), "")
            # v0.62 (аудит, C-06): индекс новой версии приклеивает шапку таблицы (chunking.table_header), прежний — первую
            # строку; снимается любая из двух
            from ..ingest.chunking import table_header
            marks = [f"{h}\n(продолжение таблицы)\n" for h in dict.fromkeys((head, table_header(pieces[0]))) if h]
            pieces = [pieces[0]] + [next((p[len(m):] for m in marks if p.startswith(m)), p) for p in pieces[1:]]
        uniq: list[str] = []
        for p in pieces:
            if not uniq or p != uniq[-1]:
                uniq.append(p)
        by_file.setdefault(f, []).append((pg if pg is not None else -1, _int(cs[0].get("chunk_index")), is_t,
                                          _join_overlap(uniq), _loc))
    out: dict[str, list[tuple[int | None, str, bool, str]]] = {}
    for f, units in by_file.items():
        units.sort(key=lambda u: (u[0], u[1]))
        out[f] = [(pg if pg >= 0 else None, text, is_t, loc) for pg, _ci, is_t, text, loc in units]
    return out


def _join_row_pieces(cs: list[dict]) -> str:
    """Куски таблиц одной единицы (индекс v0.63: «table_cut» = «rows») → текст единицы: приклеенная к продолжению шапка
    («table_head» + «(продолжение таблицы)») снята, куски соединены переводом строки, части одной длинной строки
    («row_cont») — пробелом. Куски без этих полей (таблица той же страницы из одного куска) идут как есть."""
    out = ""
    prev = None
    for c in cs:
        p = str(c.get("text") or "")
        th = str(c.get("table_head") or "")
        mark = f"{th}\n(продолжение таблицы)\n" if th else ""
        if mark and p.startswith(mark):
            p = p[len(mark):]
        if c.get("table_cut") != "rows" and prev is not None and p == prev:
            continue                   # повтор целой таблицы подряд (как и раньше — один раз)
        prev = p
        if not out:
            out = p
        elif c.get("row_cont"):
            out = out + " " + p
        else:
            out = out + "\n" + p
    return out


def _strip_stamp(ls: list[str]) -> tuple[list[str], str]:
    """Штамп в начале страницы («717/14/15-П-1/ООС · Лист · 29 · Изм · … · Дата · . . . . · 29»,
    в том числе в битой кодировке) → (строки без штампа, номер листа)."""
    i, n = 0, len(ls)
    sheet = ""
    seen_date = False
    num_after = False
    lim = min(n, 45)
    while i < lim:
        s = ls[i].strip()
        if not s:
            i += 1
            continue
        u = _ungarble(s)
        if seen_date:
            if u == ".":
                i += 1
                continue
            if not num_after and re.fullmatch(r"\d{1,4}", u):
                num_after = True
                sheet = sheet or u
                i += 1
                continue
            break
        if _STAMP_TOKEN_RX.match(u):
            if u == "Дата":
                seen_date = True
            i += 1
            continue
        if re.fullmatch(r"\d{1,4}", u):
            sheet = sheet or u
            i += 1
            continue
        break
    if not seen_date:
        return ls, ""
    return ls[i:], sheet


def _join_broken_exponents(lines: list[tuple]) -> list[tuple]:
    """«7,3787000E-» + «09» → «7,3787000E-09» (перенос экспоненты на следующую строку)."""
    out = list(lines)
    i = 0
    while i < len(out) - 1:
        pg, s = out[i]
        st = s.rstrip()
        if _EXP_BREAK_RX.search(st):
            pg2, s2 = out[i + 1]
            m = _EXP_TAIL_RX.match(s2.strip())
            if m:
                out[i] = (pg, st + m.group(1))
                rest = s2.strip()[m.end():].strip()
                out[i + 1] = (pg2, rest)
        i += 1
    return out


# ─────────────────────────── разбор тома подряд ───────────────────────────
class _State:
    def __init__(self):
        self.last_phrase = ""        # ближайшая выше фраза о периоде (любая строка)
        self.table = ""              # подпись текущей таблицы
        self.table_no = ""
        self.table_is_list = False   # «Перечень загрязняющих веществ»
        self.table_period = ""
        self.table_open = False
        self.table_pos = -1
        self.appendix_period = ""
        self.sheet = ""              # лист расчёта: номер источника («5501-5510»)
        self.sheet_name = ""
        self.sheet_page: int | None = None
        self.sheet_pos = -1
        self.block_uid = 0
        self.block = ""
        self.block_kind = ""         # этап | год | итог
        self.year = ""
        self.expect_block = False
        self.pending: list[str] = []
        self.unexplained = 0
        self.standalone = False      # отдельная таблица файла (DOCX/XLSX): вся единица — одна таблица


def _period_of(text: str) -> str:
    m = _PERIOD_RX.search(text or "")
    return m.group(0) if m else ""


def _line_phrase(s: str, nxt: str) -> str:
    """Фраза о периоде в строке (с учётом переноса «экс-» / «плуатации» на следующую)."""
    ph = _period_of(s)
    if ph:
        return ph
    if nxt and re.search(r"[А-Яа-яЁё]-$", s.rstrip()):
        return _period_of(s.rstrip()[:-1] + nxt.lstrip())
    if nxt:
        joined = s.rstrip() + " " + nxt.lstrip()
        m = _PERIOD_RX.search(joined)
        if m and m.start() < len(s.rstrip()) < m.end():
            return m.group(0)
    return ""


def _skip_noise(s: str) -> bool:
    if not s:
        return True
    u = _ungarble(s)
    return bool(_HEADER_RX.match(u) or _STAMP_TOKEN_RX.match(u))


def _read_values(lines: list[tuple], j: int, n_slots: int = 2, limit: int = 3) -> tuple[list[str | None], int]:
    """Числа/прочерки итоговой строки («Всего веществ : 13» → «1,2569…», «6,4185…»)."""
    vals: list[str | None] = []
    k = j
    seen = 0
    while k < len(lines) and seen < limit and len(vals) < n_slots:
        s = lines[k][1].strip()
        if not s:          # пустые строки между «Всего веществ : 13» и суммами не считаются
            k += 1
            continue
        seen += 1
        if _NUM_RX.match(s) or _DASH_RX.match(s) or _NUMS_RX.match(s):
            for tok in s.split():
                if len(vals) >= n_slots:
                    break
                vals.append(None if _DASH_RX.match(tok) else tok)
            k += 1
            continue
        break
    return vals, k


def _parse_row(lines: list[tuple], i: int, m, total_block: bool,
               known: set[str] | None = None) -> tuple[dict | None, int]:
    """Одна строка таблицы с позиции i (строка i — «код наименование»)."""
    code, name = m.group(1), m.group(2).strip()
    n = len(lines)
    j = i + 1
    known = known if known is not None else _known_codes()
    crit, crit_val, klass = "", None, ""
    crit_txt = ""                        # v0.62 (аудит, C-08): значение критерия текстом, как в томе («0,20000»)
    # продолжение наименования (до 3 строк без чисел/критерия/класса); строка «хвост названия +
    # критерий» («(в пересчете на углерод) ПДК м/р 5,00000») входит в название целиком
    while j < n and j <= i + 3:
        t = lines[j][1].strip()
        mct = _CRIT_RX.search(t)
        if mct and mct.start() > 0 and re.match(r"[(А-Яа-яЁёA-Za-z]", t) and not _CRIT_RX.search(name):
            name = (name[:-1] + t) if re.search(r"[А-Яа-яЁёA-Za-z]-$", name) else (name + " " + t)
            j += 1
            break
        if not t or mct or _NUM_RX.match(t) or _NUMS_RX.match(t) or _DASH_RX.match(t) \
                or _CLASS_RX.match(t) or _INT_RX.match(t) or _row_start(t, known) or _TOTAL_RX.match(t) \
                or _strong_header(t):
            break
        name = (name[:-1] + t) if re.search(r"[А-Яа-яЁёA-Za-z]-$", name) else (name + " " + t)
        j += 1
    mc0 = _CRIT_RX.search(name)
    if mc0:      # критерий в строке названия («… ПДК м/р 1,00»)
        crit = _crit_name(mc0.group(1))
        crit_val = _num(mc0.group(2)) if mc0.group(2) else None
        crit_txt = _num_text(mc0.group(2)) if mc0.group(2) else ""
        name = (name[:mc0.start()] + " " + name[mc0.end():]).strip()
    vals: list[str | None] = []
    k = j
    while k < n and k <= j + 8:
        s = lines[k][1].strip()
        if _row_start(s, known):
            break
        mc = _CRIT_RX.search(s)
        if mc and not crit and not vals and mc.start() == 0:
            crit = _crit_name(mc.group(1))
            crit_val = _num(mc.group(2)) if mc.group(2) else None
            crit_txt = _num_text(mc.group(2)) if mc.group(2) else ""
            k += 1
            continue
        if crit and crit_val is None and not vals and _INT_RX.match(s):
            crit_val = float(s)          # «ОБУВ» + «50» на следующей строке
            crit_txt = s.strip()
            k += 1
            continue
        if _CLASS_RX.match(s) and not klass and not vals:
            klass = s
            k += 1
            continue
        if _NUM_RX.match(s) or _NUMS_RX.match(s) or (total_block and _DASH_RX.match(s)):
            toks = s.split()
            if any(_DASH_RX.match(t) for t in toks) and not total_block:
                break                     # прочерк вне блока «Всего за период» — не строка выбросов
            for tok in toks:
                if _DASH_RX.match(tok):
                    vals.append(None)
                elif crit and crit_val is None and not vals and len(toks) == 1:
                    crit_val = _num(tok)  # значение критерия (ПДК м/р ⏎ 0,20000) — не выброс
                    crit_txt = _num_text(tok)
                else:
                    vals.append(tok)
                if len(vals) >= 2:
                    break
            k += 1
            if len(vals) >= 2:
                break
            continue
        if not s:
            k += 1
            continue
        break
    if len(vals) >= 2:
        gs_t, ty_t = vals[0], vals[1]
    elif total_block and len(vals) == 1 and vals[0] is not None:
        gs_t, ty_t = None, vals[0]       # «Всего за период»: г/с — прочерк, только т/год
    else:
        return None, i + 1
    if ty_t is None:
        return None, i + 1
    row = {"code": code, "name": re.sub(r"\s+", " ", name).strip(" ;,"), "_comma": name.rstrip().endswith(","),
           "criterion": crit, "criterion_value": crit_val, "criterion_value_text": crit_txt, "class": klass,
           "g_s": _num(gs_t) if gs_t is not None else None, "t_year": _num(ty_t),
           "g_s_text": _num_text(gs_t) if gs_t is not None else "", "t_year_text": _num_text(ty_t)}
    return row, k


_IZA_SPLIT_RX = re.compile(r"\s*(?:,|\+|\bи\b)\s*", re.I)


def _iza_expand(txt: str) -> list[tuple[str, str]]:
    """«5501-5510 + 6501» → [(«5501», «5501-5510»), …, («5510», «5501-5510»), («6501», «»)]:
    номер и диапазон, разворотом которого он получен («» — номер записан в томе сам по себе)."""
    out: list[tuple[str, str]] = []
    for part in _IZA_SPLIT_RX.split(txt.strip()):
        m = re.fullmatch(r"(\d{4})(?:\s*[-–]\s*(\d{4}))?", part.strip())
        if not m:
            continue
        a = m.group(1)
        if m.group(2):
            b = m.group(2)
            ia, ib = int(a), int(b)
            if 0 < ib - ia <= 50:
                out += [(f"{x:04d}", f"{a}-{b}") for x in range(ia, ib + 1)]
            else:
                out += [(a, ""), (b, "")]
        else:
            out.append((a, ""))
    return out


def _iza_mentions(lines: list[tuple]) -> list[tuple[str, int | None, str, str, str]]:
    """(№ ИЗА, стр., наименование-подсказка, как найдено, диапазон) — только после слов «ИЗА /
    источник / ист.» и из таблиц «Параметры источников выбросов». «диапазон» («5501-5510») — если
    номер получен разворотом диапазона: отдельно в томе (и в «Параметрах источников») его может не быть."""
    out: list[tuple[str, int | None, str, str, str]] = []
    starts: list[int] = []
    pages: list[int | None] = []
    parts: list[str] = []
    pos = 0
    for pg, ln in lines:
        starts.append(pos)
        pages.append(pg)
        parts.append(ln)
        pos += len(ln) + 1
    text = "\n".join(parts)
    for m in _IZA_RX.finditer(text):
        li = bisect.bisect_right(starts, m.start(1)) - 1
        pg = pages[li] if li >= 0 else None
        nums = _iza_expand(m.group(1))
        hint = ""
        if len([p for p in _IZA_SPLIT_RX.split(m.group(1).strip()) if p.strip()]) == 1:
            # один номер или один диапазон: «Источник №5501-5510 (ДЭС)» — подсказка для всех номеров
            tail = text[m.end(1): m.end(1) + 100]
            mh = re.match(r"\s*\(([^()\n]{3,60})\)", tail) or \
                re.match(r"\s*[œ–—-]\s*([А-Яа-яЁё][^.;()\n]{2,60})", tail)
            if mh:
                hint = mh.group(1).strip()
        for z, rng in nums:
            out.append((z, pg, hint, "текст", rng))
    # таблицы «Параметры источников выбросов»: строка ровно из номера, наименование, затем «Вар.» и
    # «Тип» (целые 1–99 и 1–12), и шапка «Код в-ва» РАНЬШЕ следующей строки-номера (у строк веществ
    # после названия идут г/с, у кодов групп суммации («6204») — текст)
    n = len(lines)
    for i, (pg, ln) in enumerate(lines):
        mz = _IZA_PARAM_NO_RX.match(ln)
        if not mz:
            continue
        nonempty = [k for k in range(i + 1, min(n, i + 12)) if lines[k][1].strip()][:5]
        if not nonempty or not re.match(r"[A-Za-zА-Яа-яЁё]", lines[nonempty[0]][1].strip()):
            continue
        j = nonempty[0]
        vt = [lines[k][1].strip() for k in nonempty[1:]]
        ok_vt = any(re.fullmatch(r"\d{1,2}", vt[q]) and 1 <= int(vt[q]) <= 99
                    and re.fullmatch(r"\d{1,2}", vt[q + 1]) and 1 <= int(vt[q + 1]) <= 12
                    for q in range(min(2, max(0, len(vt) - 1))))
        if not ok_vt:
            continue
        ok = False
        for k in range(j + 1, min(n, j + 45)):
            t = lines[k][1]
            if _IZA_PARAM_HEAD_RX.match(t):
                ok = True
                break
            if _IZA_PARAM_NO_RX.match(t):
                break
        if ok:
            out.append((mz.group(1), pg, lines[j][1].strip()[:60], "параметры источников", ""))
    return out


def _half_unit(d: Decimal) -> Decimal:
    """Половина единицы последнего знака числа, как оно записано в томе: «0,0000001» → 0,00000005."""
    exp = d.as_tuple().exponent
    return Decimal(5).scaleb((exp if isinstance(exp, int) else -9) - 1)


def _block_status(rows: list[dict], total: dict | None) -> str:
    """Сверка строк блока с его итогом «Всего веществ : N | Σг/с | Σт/год».

    Строки в томе округлены каждая отдельно, а итог посчитан по неокруглённым значениям, поэтому
    сумма может отличаться от итога на величину округления: до ½ единицы последнего знака каждой
    строки и итога. Больше — «проверить»; до единицы последнего знака итога — просто «сверено»;
    между ними — «сверено … с точностью до округления (разница …)»."""
    if not total:
        return "не сверялось: у блока нет строки «Всего веществ»"
    n_tot = total.get("n")
    if n_tot is not None and n_tot != len(rows):
        return f"проверить: распознано веществ {len(rows)} из {n_tot} по итогу блока тома"
    checked = []
    for fld, label in (("g_s", "г/с"), ("t_year", "т/год")):
        tv = _dec(total.get(fld))
        if tv is None:
            continue
        vals = [_dec(r.get(fld + "_text")) for r in rows]
        if any(v is None for v in vals):
            return f"проверить: не у всех строк блока есть {label} для сверки с итогом тома"
        s = sum(vals, Decimal(0))
        diff = abs(s - tv)
        if diff <= min(_half_unit(tv) * 2, sum((_half_unit(v) for v in vals), _half_unit(tv))):          # до единицы последнего знака итога
            checked.append("Σ" + label)
            continue
        if diff <= sum((_half_unit(v) for v in vals), _half_unit(tv)):
            checked.append(f"Σ{label} с точностью до округления значений тома "
                           f"(разница {_num_text(format(diff.normalize(), 'f'))})")
            continue
        return (f"проверить: сумма {label} блока {_num_text(format(s, 'f'))} ≠ "
                f"{_num_text(str(total.get(fld)))} в итоге тома")
    if not checked:
        return f"сверено только число веществ ({len(rows)}) — сумм в итоге тома нет"
    missing = "т/год" if checked[0].startswith("Σг/с") else "г/с"
    extra = "" if len(checked) == 2 else f" ({missing} в томе — прочерк)"
    return f"сверено с итогом блока тома: веществ {len(rows)}, {', '.join(checked)}{extra}"


_TABLE_SEP_RX = re.compile(r"\s*\|\s*")


_OLD_DOCX_TABLE_LOC_RX = re.compile(r"\s*таблица\s+\d+\s*", re.I)                    # загрузчик до v0.63: «таблица 13»
_DOCX_TABLE_LOC_RX = re.compile(r"\s*абз\.\s*~?\s*\d+\s*\(таблица\s+\d+(?:\.\d+){0,3}\)\s*", re.I)   # v0.63: «абз. ~492 (таблица 13)», вложенная — «(таблица 13.1)»


def merged_repeats(loc: str) -> bool:
    """Повторяет ли загрузчик текст объединённой ячейки в каждой её графе: да — таблицы DOCX индекса до v0.63 (место
    «таблица K») и единицы без места; нет — таблицы DOCX v0.63 и листы XLSX (там одинаковые соседние ячейки — это два
    настоящих значения: «65,096 | 65,096», и убирать «повтор» нельзя — строка теряла значение)."""
    loc = str(loc or "")
    return not loc.strip() or bool(_OLD_DOCX_TABLE_LOC_RX.fullmatch(loc))


def _table_unit_lines(text: str, dedup: bool = True) -> list[str]:
    """Отдельная таблица файла (DOCX/XLSX: строки «ячейка | ячейка | …») → строки, как в тексте PDF:
    код и наименование — в одну строку («0301 Азота диоксид»), остальные ячейки — по одной в строке;
    пустые ячейки убираются; повторы объединённых ячеек («Земляные работы | Земляные работы | …») — только при
    dedup (см. merged_repeats)."""
    out: list[str] = []
    for row in (text or "").splitlines():
        cells: list[str] = []
        for c in _TABLE_SEP_RX.split(row):
            c = c.strip()
            if c and (not dedup or not cells or c != cells[-1]):
                cells.append(c)
        if len(cells) >= 2 and re.fullmatch(r"\d{4}", cells[0]) and re.match(r"[A-Za-zА-Яа-яЁё]", cells[1]):
            cells = [cells[0] + " " + cells[1]] + cells[2:]
        out += cells
    return out


def _looks_like_list_table(tl: list[str]) -> bool:
    """Отдельная таблица файла — «Перечень загрязняющих веществ»: по названию или по шапке (класс
    опасности + г/с + т/год). Таблица «Параметры источников выбросов» (высота, диаметр, «Код в-ва») — нет."""
    head = " ".join(tl[:30]).lower()
    if _LIST_WORDS_RX.search(head):
        return True
    return bool("класс" in head and re.search(r"г\s*/\s*с", head) and re.search(r"т\s*/\s*г(?:од)?\b", head)
                and not re.search(r"высот|диаметр|код\s+в-ва", head))


def _table_noise(s: str) -> bool:
    """Строка шапки отдельной таблицы файла (слова шапки, «Суммарный выброс…», «г/с») — не заголовок этапа."""
    if _skip_noise(s):
        return True
    return any(t in _HEADER_WORDS for t in s.lower().split()) or \
        bool(re.search(r"выброс|г\s*/\s*с|т\s*/\s*г|мг\s*/\s*м", s, re.I))


def _drop_repeats(rows: list[dict]) -> list[dict]:
    """Повтор ОДНОЙ И ТОЙ ЖЕ строки внутри блока (перекрытие фрагментов не склеилось и кусок текста
    попал дважды) убирается ДО сверки с итогом — иначе блок получил бы ложное «распознано веществ 14
    из 13». Строки разных блоков (этапов, годов) с одинаковыми числами остаются."""
    seen: set[tuple] = set()
    out: list[dict] = []
    for r in rows:
        sig = (r.get("_page"), r.get("block"), r.get("kind"), r.get("code"), r.get("g_s_text"), r.get("t_year_text"))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(r)
    return out


_MASS_RATE = re.compile(r"(?<!\w)(мкг|мг|кг|г|т|mg|kg|g|t)\s*/\s*"
                        r"(сек(?:унд[уы]?)?|год[а]?|сут(?:ки)?|час|ч|мин|[гсc]|s|h|yr|year)(?!\w)", re.I)


def _unit_conflict(lines, start, end):
    """Проверяем явную шапку первого ряда. Числа не пересчитываем по догадке."""
    header = []
    fields = []
    recent = lines[max(start, end - 48):end]
    prior = " ".join(line for page, line in recent if page != lines[end][0])
    continued = re.search(r"(?i)\bкод\b.{0,100}\bнаименование\b", prior)
    for page, line in recent:
        if page != lines[end][0] and not continued:
            continue
        line = re.sub(r"(?i)\b(?:граф[аы]|гр\.|столбец|колонка)\s*№?\s*\d+(?:\.\d+)*", "", line)
        # Подпись графы иногда следует за размерностью. Обычные строки
        # с десятичными результатами из соседних таблиц не принимаем за шапку.
        if _MASS_RATE.match(line.strip()):
            line = re.sub(r"\s+[1-9]\d?\.\d{1,2}\s*$", "", line)
        if "=" not in line and len(line) <= 160 and not re.search(r"\d[.,]\d", line):
            fields.append(line.strip())
    for line in re.split(r"\n(?!\s*/)", re.sub(r"/\s*\n\s*", "/", "\n".join(fields))):
        if re.search(r"(?i)(?<!\w)(?:мкг|мг|кг|г|т)\s*(?:[·⋅*]\s*(?:с|сек|год)\s*(?:⁻¹|\^?[-−]1)"
                     r"|в\s+(?:год|секунду|сутки|час)\b|/\s*с[²³])", line):
            return True
        items = list(_MASS_RATE.finditer(line))
        if not items:
            continue
        for item in items:
            if (re.search(r"(?i)\b(?:тыс|млн)\.?\s*$", line[:item.start()])
                    or re.match(r"(?i)\s*(?:[×*·]\s*10|на\s+1\s*(?:км|м|га)\b)", line[item.end():])):
                return True
            mass, time = (v.lower() for v in item.groups())
            if mass == "г" and time in ("с", "c", "сек"):
                header.append("g")
            elif mass == "т" and time in ("г", "год"):
                header.append("t")
            else:
                return True
    return bool(header and header[0] == "t" and "g" in header)


def _scan_lines(lines: list[tuple], known: set[str], sheets: dict[int, str], st: _State, uid,
                pos_base: int = 0) -> tuple[list[dict], dict[int, dict]]:
    """Строки подряд с состоянием st (подпись таблицы, период, этап/год, лист расчёта) → (строки, итоги
    блоков). uid — общий счётчик блоков документа; pos_base — сдвиг позиций (отдельные таблицы файла)."""
    rows: list[dict] = []
    blocks: dict[int, dict] = {}
    n = len(lines)
    i = 0
    while i < n:
        page, raw = lines[i]
        s = raw.strip()
        nxt = lines[i + 1][1].strip() if i + 1 < n else ""
        ph = _line_phrase(s, nxt)
        if ph:
            st.last_phrase = ph
        # 1. подпись таблицы
        if _TABLE_CAP_RX.match(s) or _LIST_CAP_RX.match(s):
            parts = [s]
            j = i + 1
            while j < n and len(parts) < 6:
                t = lines[j][1].strip()
                if not t or _HEADER_RX.match(t) or _row_start(t, known) or _TABLE_CAP_RX.match(t) \
                        or _TOTAL_RX.match(t) or _YEAR_HEAD_RX.match(t) or _skip_noise(t):
                    break
                parts.append(t)
                j += 1
            cap = _dehyphen_join(parts)[:300]
            mt = _TABLE_CAP_RX.match(s)
            if mt and st.table_open and mt.group(1) == st.table_no and re.search(r"продолжени|окончани", cap, re.I):
                i = j            # «Таблица 3.4 (продолжение)» — та же таблица, этап/год не сбрасываются
                continue
            st.table, st.table_no = cap, (mt.group(1) if mt else "")
            st.table_is_list = bool(_LIST_WORDS_RX.search(cap)) or st.standalone
            st.table_period = _period_of(cap) or (st.table_period if st.standalone else "")
            if st.table_period:
                st.last_phrase = st.table_period
            st.table_open, st.table_pos = True, pos_base + i
            st.sheet = ""
            st.block_uid = next(uid)
            st.block, st.block_kind, st.year = "", "", ""
            st.expect_block, st.pending, st.unexplained = True, [], 0
            i = j
            continue
        # 2. заголовок приложения («Приложение 3.1. Расчет … на период реконструкции»)
        if _APPENDIX_RX.match(s):
            parts = [s] + [lines[j][1].strip() for j in range(i + 1, min(n, i + 3)) if lines[j][1].strip()][:2]
            st.appendix_period = _period_of(_dehyphen_join(parts))
            st.table_open, st.sheet = False, ""
            i += 1
            continue
        # 3. лист расчёта одного источника
        msh = _SHEET_RX.match(s)
        if msh:
            st.sheet = re.sub(r"\s*[-–]\s*", "-", msh.group(1))
            st.sheet_name = ""
            for j in range(i + 1, min(n, i + 6)):
                mn = _SHEET_NAME_RX.match(lines[j][1])
                if mn:
                    st.sheet_name = mn.group(1).strip()
                    break
            st.sheet_page, st.sheet_pos = page, pos_base + i
            st.table_open = False
            i += 1
            continue
        if _PARAMS_TITLE_RX.match(s):
            st.table_open, st.sheet = False, ""
            i += 1
            continue
        # 4. итоги блока
        mt = _TOTAL_RX.match(s)
        if mt and mt.group(1):
            vals, j = (([t if not _DASH_RX.match(t) else None for t in mt.group(2).split()][:2], i + 1)
                       if mt.group(2).strip() else _read_values(lines, i + 1))
            if st.table_open and st.table_is_list:
                blocks[st.block_uid] = {"n": int(mt.group(1)),
                                        "g_s": vals[0] if len(vals) > 0 else None,
                                        "t_year": vals[1] if len(vals) > 1 else None, "page": page}
            st.expect_block, st.pending, st.unexplained = True, [], 0
            i = j
            continue
        msub = _SUBTOTAL_RX.match(s)
        if msub:
            _v, j = _read_values(lines, i + 1) if not msub.group(2).strip() else ([], i + 1)
            st.expect_block, st.pending = True, []
            i = j
            continue
        in_list = st.table_open and st.table_is_list
        # 5. заголовки блоков внутри «Перечня»: год эксплуатации, «Всего за период»
        if in_list and (_YEAR_HEAD_RX.match(s) or _PERIOD_TOTAL_RX.match(s)):
            st.pending = [s]
            st.expect_block = True
            i += 1
            continue
        # 6. строка таблицы
        m = _row_start(s, known)
        if m:
            if in_list and (st.pending or st.expect_block):
                if st.pending:
                    # в отдельной таблице файла заголовок этапа — одна ячейка (последняя строка перед строкой)
                    head = _dehyphen_join(st.pending[-1:] if st.standalone else st.pending)
                    my = _YEAR_HEAD_RX.match(head)
                    st.block_uid = next(uid)
                    st.block = head
                    if my:
                        st.block_kind, st.year = "год", my.group(1)
                    elif _PERIOD_TOTAL_RX.match(head):
                        st.block_kind, st.year = "итог", ""
                    else:
                        st.block_kind, st.year = "этап", ""
                st.pending, st.expect_block = [], False
            row, j = _parse_row(lines, i, m, total_block=in_list and st.block_kind == "итог", known=known)
            if row is None:
                i += 1
                continue
            in_sheet = bool(st.sheet) and st.sheet_pos > st.table_pos and \
                (page is None or st.sheet_page is None or page - st.sheet_page <= 2)
            if in_sheet:
                kind = KIND_SHEET
                table = f"лист расчёта: источник {st.sheet}" + (f" ({st.sheet_name})" if st.sheet_name else "")
                period = st.appendix_period or st.last_phrase
                iza = st.sheet
            elif st.table_open:
                table = st.table
                kind = (KIND_TOTAL if st.block_kind == "итог" else KIND_LIST) if st.table_is_list else KIND_OTHER
                period = st.table_period or st.last_phrase
                iza = ""
            else:
                kind, table, period, iza = KIND_OTHER, "", st.last_phrase, ""
            stage = st.block if (kind in (KIND_LIST, KIND_TOTAL) and st.block_kind in ("этап", "итог")) else ""
            year = st.year if (kind == KIND_LIST and st.block_kind == "год") else ""
            row.update({"kind": kind, "table": table, "table_no": st.table_no if table == st.table else "",
                        "period": period, "stage": stage, "year": year, "iza": iza,
                        "block": st.block_uid if kind in (KIND_LIST, KIND_TOTAL, KIND_OTHER) else -st.sheet_pos - 2,
                        "_page": page, "sheet": sheets.get(page, "") if page is not None else "",
                        "pos": pos_base + i})
            start = rows[-1]["pos"] - pos_base + 1 if rows else 0
            if st.table_open:
                start = max(start, st.table_pos - pos_base)
            if in_sheet:
                start = max(start, st.sheet_pos - pos_base)
            if _unit_conflict(lines, start, i):
                row["unit_conflict"] = True
            rows.append(row)
            st.unexplained = 0
            # хвост наименования после разрыва страницы («…оксометан,» ⏎ шапка ⏎ «метиленоксид)»)
            if row["name"].count("(") > row["name"].count(")"):
                for k in range(j, min(n, j + 30)):
                    t = lines[k][1].strip()
                    if not t or _skip_noise(t):
                        continue
                    if re.match(r"[а-яё]", t) and ")" in t and len(t) <= 60 and not _NUM_RX.match(t):
                        row["name"] = (row["name"][:-1] + t) if re.search(r"[А-Яа-яЁё]-$", row["name"]) \
                            else (row["name"] + (", " if row.get("_comma") else " ") + t)
                    break
                else:                      # v0.63: хвост может стоять в следующей таблице Word (_take_name_tail)
                    row["_tail_sep"] = ", " if row.get("_comma") else " "
            row.pop("_comma", None)
            i = j
            continue
        # 7. прочие строки
        if in_list and st.expect_block:
            noise = _table_noise(s) if st.standalone else _skip_noise(s)
            if not noise and not _NUM_RX.match(s) and not _INT_RX.match(s):
                st.pending.append(s)
                if len(st.pending) > 3:       # 4 строки подряд без таблицы — это уже обычный текст
                    if st.standalone:         # … но отдельная таблица файла не кончается до конца единицы
                        st.pending = st.pending[-3:]
                    else:
                        st.table_open, st.pending = False, []
        elif st.table_open:
            if not _skip_noise(s):
                st.unexplained += 1
                if st.unexplained > 8 and not st.standalone:
                    st.table_open = False
        i += 1
    return rows, blocks


def scan_document(units: list[tuple], known: set[str] | None = None) -> dict:
    """Том подряд → {"rows": строки выбросов, "blocks": итоги блоков, "iza": упоминания ИЗА,
    "sheets": {стр. PDF: номер листа по штампу}, "tables": отдельные таблицы файла}.
    units — [(стр., текст, is_table[, loc])] (stitch_chunks).

    Таблица-единица (is_table) пропускается, если у той же страницы PDF есть текстовая единица (pdfplumber
    повторяет таблицу, текст страницы уже разобран). Отдельные таблицы файла (DOCX/XLSX — у них нет
    текста страницы) вида «Перечень» разбираются: ячейки «|» → строки; период — по тексту самой таблицы
    (подпись в DOCX стоит в абзацах, с таблицей не связана), иначе «период не указан»."""
    known = known if known is not None else _known_codes()
    if any(u[2] and len(u) > 3 and _DOCX_TABLE_LOC_RX.fullmatch(str(u[3] or "")) for u in units):
        return _scan_placed(units, known)      # v0.63 (C-09): том DOCX — текст и таблицы в порядке документа
    lines: list[tuple] = []
    sheets: dict[int, str] = {}
    text_pages = {u[0] for u in units if not u[2] and u[0] is not None}
    tables: list[tuple[int | None, str, str]] = []
    for u in units:
        page, text, is_table = u[0], u[1], u[2]
        loc = u[3] if len(u) > 3 else ""
        if is_table:
            if page is not None and page in text_pages:
                continue          # таблица PDF повторяет текст своей страницы
            tables.append((page, loc, text))
            continue
        ls = (text or "").splitlines()
        ls, sheet_no = _strip_stamp(ls)
        if sheet_no and page is not None:
            sheets.setdefault(page, sheet_no)
        lines += [(page, ln.rstrip()) for ln in ls]
    lines = _join_broken_exponents(lines)
    uid = itertools.count(1)
    rows, blocks = _scan_lines(lines, known, sheets, _State(), uid)
    tables_info: list[dict] = []
    base = len(lines)
    for page, loc, text in tables:
        tl = _table_unit_lines(text, dedup=merged_repeats(loc))     # v0.63: лист XLSX — без «склейки» ячеек
        n_codes = sum(1 for s in tl if _row_start(s, known))
        if not n_codes:
            continue
        info = {"loc": loc, "page": page, "code_rows": n_codes, "parsed": False, "rows": 0}
        tables_info.append(info)
        if not _looks_like_list_table(tl):
            continue          # таблица с кодами веществ, но не «Перечень» (ПДК, фон, параметры источников)
        st = _State()
        st.standalone, st.table_open, st.table_is_list = True, True, True
        st.table = f"{loc or 'таблица'} (отдельная таблица файла)"
        st.table_period = _period_of(" ".join(tl[:12]))
        st.last_phrase = st.table_period
        st.table_pos, st.block_uid, st.expect_block = base - 1, next(uid), True
        t_rows, t_blocks = _scan_lines([(page, s) for s in tl], known, sheets, st, uid, pos_base=base)
        base += len(tl) + 1
        info["parsed"], info["rows"] = True, len(t_rows)
        rows += t_rows
        blocks.update(t_blocks)
    for r in rows:
        r.pop("_tail_sep", None)       # v0.63: служебная пометка _scan_lines
    rows = _drop_repeats(rows)
    # контроль блоков «Перечня» по их итогам «Всего веществ»
    by_block: dict[int, list[dict]] = {}
    for r in rows:
        if r["kind"] in (KIND_LIST, KIND_TOTAL):
            by_block.setdefault(r["block"], []).append(r)
    for uid, brs in by_block.items():
        stt = _block_status(brs, blocks.get(uid))
        for r in brs:
            r["status"] = stt
    for r in rows:
        if r["kind"] == KIND_SHEET:
            r["status"] = "справочно: расчёт одного источника — с итогом таблицы не сверяется"
        elif r["kind"] == KIND_OTHER:
            r["status"] = ("не сверялось: таблица без итога «Всего веществ»" if r.get("table")
                           else "не сверялось: подпись таблицы не найдена")
    return {"rows": rows, "blocks": blocks, "iza": _iza_mentions(lines), "sheets": sheets, "tables": tables_info}


def _take_name_tail(last: dict | None, tl: list[str]) -> list[str]:
    """Наименование последней разобранной строки оборвано на открытой скобке («…оксометан,»), а его хвост
    («метиленоксид)») — первая строка данных следующей таблицы Word (разрыв страницы посреди строки): хвост дописывается
    к наименованию и убирается из строк таблицы (иначе он становился «заголовком этапа»)."""
    if not last or "_tail_sep" not in last or last["name"].count("(") <= last["name"].count(")"):
        return tl
    for k, s in enumerate(tl[:40]):
        t = s.strip()
        if not t or _table_noise(t):
            continue
        if re.match(r"[а-яё]", t) and ")" in t and len(t) <= 60 and not _NUM_RX.match(t):
            last["name"] = (last["name"][:-1] + t) if re.search(r"[А-Яа-яЁё]-$", last["name"]) \
                else (last["name"] + last["_tail_sep"] + t)
            return tl[:k] + tl[k + 1:]
        break
    return tl


def _scan_placed(units: list[tuple], known: set[str]) -> dict:
    """Том DOCX нового загрузчика (v0.63, C-09): таблицы стоят на своих местах («абз. ~N (таблица K)»), поэтому текст и
    таблицы читаются ОДНИМ потоком с одним состоянием — как текст PDF, где ячейки таблицы и так идут строками страницы:
    подпись и период берутся из текста над таблицей, таблица-перечень продолжается через несколько таблиц Word подряд
    (том после конвертера: таблица на каждой странице своя) и через текст между ними, как через разрыв страницы PDF.
    Внутри таблицы действует терпимый разбор отдельной таблицы (шапка — по словам, заголовок этапа — одна ячейка).
    Таблица с кодами веществ, но не «Перечень» (ПДК, фон, параметры источников), не разбирается — как и раньше."""
    sheets: dict[int, str] = {}
    st = _State()
    uid = itertools.count(1)
    rows: list[dict] = []
    blocks: dict[int, dict] = {}
    tables_info: list[dict] = []
    flow: list[tuple] = []         # все строки документа подряд: текст и ячейки таблиц (для номеров ИЗА)
    seg: list[tuple] = []          # строки текста до очередной таблицы

    def flush() -> None:
        nonlocal seg
        if not seg:
            return
        ls = _join_broken_exponents(seg)
        r, b = _scan_lines(ls, known, sheets, st, uid, pos_base=len(flow))
        rows.extend(r)
        blocks.update(b)
        flow.extend(ls)
        seg = []

    for u in units:
        page, text, is_table = u[0], u[1], u[2]
        loc = u[3] if len(u) > 3 else ""
        if not is_table:
            ls, sheet_no = _strip_stamp((text or "").splitlines())
            if sheet_no and page is not None:
                sheets.setdefault(page, sheet_no)
            seg += [(page, ln.rstrip()) for ln in ls]
            continue
        flush()
        tl = _table_unit_lines(text, dedup=merged_repeats(loc))
        n_codes = sum(1 for s in tl if _row_start(s, known))
        first = [s.strip() for s in tl if s.strip()][:2]
        own_cap = bool(first) and bool(_TABLE_CAP_RX.match(first[0]) or _LIST_CAP_RX.match(first[0]))
        is_list = bool(n_codes) and _looks_like_list_table(tl)
        row_first = bool(first) and bool(_row_start(first[0], known) or _TOTAL_RX.match(first[0])
                                         or _SUBTOTAL_RX.match(first[0])
                                         or (len(first) > 1 and _row_start(first[1], known)))
        cont = not own_cap and st.table_open and st.table_is_list and (is_list or row_first)
        info = {"loc": loc, "page": page, "code_rows": n_codes, "parsed": False, "rows": 0, "placed": True}
        if cont:
            # продолжение перечня, начатого выше (текстом или предыдущей таблицей Word): этап/год, итоги, подпись — общие
            tl = _take_name_tail(rows[-1] if rows else None, tl)
            info["continues"] = True
        elif is_list:
            if not own_cap:
                if not (st.table_open and st.table_no and len(flow) - st.table_pos <= 12):
                    # ни своей подписи, ни подписи «Таблица N» в ближайших строках текста — таблица без названия
                    st.table, st.table_no, st.table_period = f"{loc or 'таблица'} (отдельная таблица файла)", "", ""
                st.table_is_list = True
                st.table_period = _period_of(" ".join(tl[:12])) or st.table_period
                if st.table_period:
                    st.last_phrase = st.table_period
                st.table_open, st.table_pos, st.sheet = True, len(flow) - 1, ""
                st.block_uid = next(uid)
                st.block, st.block_kind, st.year = "", "", ""
                st.expect_block, st.pending, st.unexplained = True, [], 0
            else:                  # период — по своей подписи и шапке, иначе по тексту над таблицей
                st.table_period = _period_of(" ".join(tl[:12]))
        if cont or is_list:
            st.standalone = True
            t_rows, t_blocks = _scan_lines([(page, s) for s in tl], known, sheets, st, uid, pos_base=len(flow))
            st.standalone = False
            rows.extend(t_rows)
            blocks.update(t_blocks)
            info["parsed"], info["rows"] = True, len(t_rows)
            info["caption"] = st.table if st.table_no else ""
        elif len([s for s in (text or "").splitlines() if "|" in s]) >= 2 and not st.sheet:
            st.table_open = False              # другая таблица: перечень выше закончился
        if n_codes or info["parsed"]:
            tables_info.append(info)
        flow.extend((page, s) for s in tl)
    flush()
    for r in rows:
        r.pop("_tail_sep", None)
    rows = _drop_repeats(rows)
    by_block: dict[int, list[dict]] = {}
    for r in rows:
        if r["kind"] in (KIND_LIST, KIND_TOTAL):
            by_block.setdefault(r["block"], []).append(r)
    for bid, brs in by_block.items():
        stt = _block_status(brs, blocks.get(bid))
        for r in brs:
            r["status"] = stt
    for r in rows:
        if r["kind"] == KIND_SHEET:
            r["status"] = "справочно: расчёт одного источника — с итогом таблицы не сверяется"
        elif r["kind"] == KIND_OTHER:
            r["status"] = ("не сверялось: таблица без итога «Всего веществ»" if r.get("table")
                           else "не сверялось: подпись таблицы не найдена")
    return {"rows": rows, "blocks": blocks, "iza": _iza_mentions(flow), "sheets": sheets, "tables": tables_info}


def parse_emission_rows(text: str) -> list[dict]:
    """Строки таблицы выбросов из плоского текста (страница/фрагмент или целый том)."""
    res = scan_document([(None, text or "", False)])
    out = []
    for r in res["rows"]:
        r["page"] = r.pop("_page", None)
        out.append(r)
    return out


def merge_rows(rows: list[dict]) -> list[dict]:
    """Одно вещество — одна строка для СВОДНОГО файла: строка с НАИБОЛЬШИМ г/с целиком
    (г/с и т/год из ОДНОЙ строки тома — со своим томом, периодом, этапом и страницей; раньше
    максимумы брались независимо из разных строк). Строки без г/с («Всего за период») — только
    если у вещества других нет (тогда — с наибольшим т/год)."""
    def gs(r):
        v = r.get("g_s")
        return float(v) if v not in (None, "") else None

    by: dict[str, dict] = {}
    for r in rows:
        code = r["code"]
        cur = by.get(code)
        if cur is None:
            by[code] = dict(r, sources=1)
            continue
        cnt = cur["sources"] + 1
        a, b = gs(r), gs(cur)
        better = (a is not None and (b is None or a > b)) or \
                 (a is None and b is None and float(r.get("t_year") or 0) > float(cur.get("t_year") or 0))
        if better:
            klass = cur.get("class")
            cur = by[code] = dict(r)
            if not cur.get("class") and klass:
                cur["class"] = klass
        elif not cur.get("class") and r.get("class"):
            cur["class"] = r["class"]
        cur["sources"] = cnt
    return sorted(by.values(), key=lambda r: r["code"])


def collect_from_chunks(chunks: list[dict], files: list[str] | None = None) -> tuple[list[dict], dict]:
    """Фрагменты базы (payload-словари) → (сводка по веществам, сведения: строки, ИЗА, по файлам).
    Чистая функция — без базы (её же гоняют проверки на выгрузке фрагментов)."""
    wanted = list(files) if files else None
    by_file = stitch_chunks([c for c in chunks if not wanted or c.get("file") in wanted])
    order = wanted or sorted(by_file)
    rows: list[dict] = []
    per_file: dict[str, int] = {}
    iza: dict[tuple[str, str], dict] = {}
    blocks: dict[str, dict] = {}
    tables: list[dict] = []
    for f in order:
        res = scan_document(by_file.get(f) or [])
        got = res["rows"]
        for r in got:
            r["file"] = f
            r["page"] = r.pop("_page", None)
            r["loc"] = f"стр. {r['page']}" if r.get("page") is not None else ""
        rows += got
        if got:
            per_file[f] = len(got)
        blocks[f] = res["blocks"]
        tables += [dict(t, file=f) for t in res.get("tables") or []]
        for z, pg, hint, how, rng in res["iza"]:
            it = iza.setdefault((f, z), {"file": f, "iza": z, "name": "", "pages_text": set(),
                                         "pages_params": set(), "ranges": set(), "single": False, "params": False})
            if how == "параметры источников":
                it["params"] = True        # v0.63: найден в «Параметрах источников» — и у тома без страниц (DOCX)
                if pg is not None:
                    it["pages_params"].add(pg)
                if hint and not it.get("name_params"):
                    it["name_params"] = hint
            else:
                if pg is not None:
                    it["pages_text"].add(pg)
                if hint and not it["name"]:
                    it["name"] = hint
                if rng:
                    it["ranges"].add(rng)
                else:
                    it["single"] = True
    params_by_file: dict[str, set[str]] = {}
    for (f, z), it in iza.items():
        if it["pages_params"] or it["params"]:
            params_by_file.setdefault(f, set()).add(z)
    iza_list = []
    for (f, z), it in sorted(iza.items()):
        pt, pp = sorted(it["pages_text"]), sorted(it["pages_params"])
        rngs = sorted(it["ranges"])
        only_range = bool(rngs) and not it["single"] and not pp and not it["params"]
        iza_list.append({"file": f, "iza": z, "name": it.get("name_params") or it["name"],
                         "pages_text": pt, "pages_params": pp, "in_params": bool(pp or it["params"]),
                         "page": (pp or pt or [None])[0], "ranges": rngs, "only_range": only_range,
                         "note": _iza_note(pp or ([None] if it["params"] else []), rngs, only_range,
                                           params_by_file.get(f, set()))})
    rows = dedup_rows(rows)
    from .uprza_transfer import check_files
    from . import uprza_reconcile, uprza_traffic
    transfer = check_files(chunks, by_file, order)
    reconciliation = check_files(chunks, by_file, order, checker=uprza_reconcile.check_document)
    traffic = uprza_traffic.check_files(chunks, by_file, order)
    return merge_rows(rows), {"per_file": per_file, "raw": len(rows), "rows": rows, "iza": iza_list,
                              "blocks": blocks, "tables": tables, "transfer": transfer,
                              "reconciliation": reconciliation, "traffic": traffic}


def _iza_note(pages_params: list, ranges: list[str], only_range: bool, params: set[str]) -> str:
    """Примечание к № ИЗА для расчётчика: где брать параметры источника (честно — если их в томе нет)."""
    if pages_params:
        return "параметры — в приложении тома «Параметры источников выбросов»"
    if not params:
        return ("приложение «Параметры источников выбросов» в тексте тома не распознано — "
                "параметры источника заполните по тому")
    if only_range:
        inside = sorted({p for p in params for r in ranges if r.split("-")[0] <= p <= r.split("-")[-1]})
        there = ", ".join(inside) if inside else "ни одного"
        return (f"номер получен из диапазона «{', '.join(ranges)}» в тексте тома; в приложении «Параметры "
                f"источников выбросов» отдельно не указан (номера этого диапазона там: {there}) — уточните по тому")
    return "в приложении «Параметры источников выбросов» не найден — уточните по тому"


def collect_from_index(project: str, cfg=None, target: str = "OOS",
                       files: list[str] | None = None) -> tuple[list[dict], dict]:
    """Прочитать таблицы выбранных томов из одного индекса проекта."""
    from .uprza_index import read
    return read(project, cfg, target, files, collect_from_chunks)


def period_key(period: str) -> str:
    """«период строительства/реконструкции» → 'строительство'; «эксплуатации» → 'эксплуатация'."""
    p = (period or "").lower()
    if "эксплуатац" in p:
        return "эксплуатация"
    if "строительств" in p or "реконструкц" in p:
        return "строительство"
    return "период не указан"


def dedup_rows(rows: list[dict]) -> list[dict]:
    """Повтор ОДНОЙ И ТОЙ ЖЕ строки (одна таблица, один блок-этап/год, одна страница, тот же код
    и те же значения — так бывает, когда одна строка попала в два перекрывающихся фрагмента).
    Настоящие строки разных этапов с одинаковыми числами (0703, 1325 во всех этапах) остаются."""
    def val(v):
        return float(v) if v not in (None, "") else None

    seen: set[tuple] = set()
    out: list[dict] = []
    for r in rows:
        sig = (r.get("file", ""), r.get("page"), r.get("block", r.get("table", "")), r.get("kind", ""),
               r.get("stage", ""), r.get("year", ""), period_key(r.get("period", "")), r.get("code"),
               val(r.get("g_s")), val(r.get("t_year")))
        if sig in seen:
            continue
        seen.add(sig)
        out.append(r)
    return out


def split_rows(rows: list[dict]) -> dict[tuple[str, str], list[dict]]:
    """Строки выбросов по (том, период) — вещества трёх пусковых комплексов и двух периодов НЕ
    сливаются (аудит Opus 25.09). Внутри группы убирается только повтор одной и той же строки;
    порядок — как в томе."""
    from ..pipeline.volumes import volume_token
    groups: dict[tuple[str, str], list[dict]] = {}
    for r in dedup_rows(rows):
        key = (volume_token(r.get("file", "")) or r.get("file", ""), period_key(r.get("period", "")))
        groups.setdefault(key, []).append(r)
    return {k: v for k, v in sorted(groups.items())}


def summary_check(group_rows: list[dict]) -> list[dict]:
    """Вид строки и статус контроля для записи в файл. Статус ставит scan_document() по итогу
    «Всего веществ» СВОЕГО блока (тот же том, таблица, период, этап/год); строкам без него —
    честное «не сверялось»."""
    out: list[dict] = []
    for r in group_rows:
        r2 = dict(r)
        r2["kind"] = r.get("kind") or KIND_OTHER
        r2["status"] = r.get("status") or "не сверялось: итог блока не найден"
        out.append(r2)
    return out
