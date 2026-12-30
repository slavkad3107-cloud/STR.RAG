# -*- coding: utf-8 -*-
"""ТАБЛИЦЫ ТОМА ООС → ТАБЛИЦЫ ГЕНЕРАЦИИ РАЗДЕЛА (v0.57, по приёмке Т11, ТОП-10 п. 2).

Пять волн v0.56 научили генерацию ПОМЕЧАТЬ неверные значения в таблицах ИИ, но не исправлять их: в прогоне 9 таблицы
5.4.1–5.4.2 (строительство ПК 1 и ПК 2) состояли из значений эксплуатации ПК 2 за 2045 г., пни ПК 3 в 9.1 — значения
ПК 2; всё помечено «◈», но пользоваться таблицами было нельзя, и результат менялся от прогона к прогону. Теперь числовые
таблицы-перечни строит ПРОГРАММА из таблиц тома ООС своего пускового комплекса, ИИ пишет только текст вокруг них:

  1. ВЫБРОСЫ — тот же разбор, что даёт выгрузке УПРЗА 231 строку «Перечня» из 231 (output/uprza_emissions:
     stitch_chunks → scan_document → collect_from_chunks; модуль выгрузки НЕ меняется): код, наименование, класс,
     г/с и т/год ТЕКСТОМ, как в томе, этап строительства / год эксплуатации, страница, итог «Всего веществ» блока и
     сверка блока с этим итогом (_block_status);
  2. ОТХОДЫ — свой разбор таблиц «Перечень отходов» (шапка с «Код по ФККО» и «Количество»), построчно с состоянием,
     как разбор выбросов: № п.п., наименование (переносы «стро-» / «ительных» склеиваются), код ФККО «N NN NNN NN NN N»,
     класс опасности, количество в единицах шапки (м³, т — текстом, как в томе), строки «Итого N-го класса опасности»
     и «Итого:» — как в томе, на своих местах; продолжение таблицы на следующей странице (повтор шапки, штамп листа)
     склеивается; период — по подписи таблицы, шапке («за весь период реконструкции») или ближайшему заголовку выше.
     Контроль: номера строк подряд, у каждой строки все значения, итог каждого класса и общий итог = сумме строк
     (с допуском на округление строк тома). ИТОГОВ В ТОМЕ НЕТ — программа их НЕ считает.
  3. ПЛАТА ЗА РАЗМЕЩЕНИЕ ОТХОДОВ (v0.58, Т12) — таблица «Расчет платы … от размещения отходов» (в томах примера табл. 7.5):
     строки-разделы «Период реконструкции. Отходы …», строки (масса, ставка, коэффициент, плата — текстом), итоги «ИТОГО …»
     как в томе; итоги сверяются с суммой плат строк, не считаются; итоги тома находятся и без разбора таблицы (fee_totals).

Тексты томов берутся из корпуса поиска (тот же, что у сверки значений со страницами; файл bm25_corpus.pkl проекта):
векторная база (Qdrant) для этого не открывается.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from ..output import uprza_emissions as ue

PER_C = "строительство"          # ключи периода — как у uprza_emissions.period_key
PER_O = "эксплуатация"
PER_U = "период не указан"


# ─────────────────────────── фрагменты томов ───────────────────────────
def volume_chunks(project: str, files: list[str], corpus: Any = None) -> list[dict]:
    """Фрагменты (payload: file, loc, page_number, chunk_index, is_table, text) томов files — из корпуса открытого
    поиска (corpus: texts/payloads) или из кэша поиска bm25_corpus.pkl проекта (без Qdrant). Нет ни того, ни другого — []."""
    from ..versioning.selection import read, Excluded
    want = set(files or ())
    if want and project:
        from ..paths import project_paths
        project_paths(project)  # завершаем восстановление прерванной переиндексации
        excluded = Excluded(read(project, check_index=True, chapter=True).disabled)
        want = {f for f in want if f not in excluded}
    if not want:
        return []
    texts = payloads = None
    if corpus is not None:
        texts, payloads = getattr(corpus, "texts", None), getattr(corpus, "payloads", None)
    if not payloads:
        try:
            import pickle
            from ..paths import project_paths
            fp = project_paths(project)["root"] / "bm25_corpus.pkl"
            with fp.open("rb") as f:
                data = pickle.load(f)
            texts, payloads = data.get("texts") or [], data.get("payloads") or []
            data = None
        except Exception:  # noqa: BLE001 — кэша поиска нет: таблицы тома не строятся (честная пометка в генерации)
            return []
    from ..ingest.workbook import unverified
    blocked = unverified(project, payloads or [])
    out: list[dict] = []
    for i, pl in enumerate(payloads or []):
        if not pl or pl.get("file") not in want or pl.get("file") in blocked:
            continue
        c = dict(pl)
        if not c.get("text") and texts is not None and i < len(texts):
            c["text"] = texts[i]
        out.append(c)
    return out


# ─────────────────────────── выбросы (разбор выгрузки УПРЗА) ───────────────────────────
_YEAR_RX = re.compile(r"(?<!\d)((?:19|20)\d\d)\s*(?:г\.?|год)", re.I)


def _period_words(period: str, key: str) -> str:
    """«при реконструкции» → «период реконструкции»; эксплуатация → «период эксплуатации»; не указан — честно."""
    p = (period or "").lower()
    if key == PER_O:
        return "период эксплуатации"
    if key == PER_C:
        return "период реконструкции" if "реконструкц" in p else "период строительства"
    return "период в томе не указан"


def emission_tables(chunks: list[dict], pk_file: dict[str, str]) -> dict[tuple[str, str], list[dict]]:
    """{(ПК, период): [таблица]} из таблиц «Перечень загрязняющих веществ» томов ООС. Таблица — одна таблица тома
    одного периода; блоки с годом эксплуатации («2025 год», «2045 год») — отдельные таблицы (год в подписи), этапы
    строительства и «Всего за период …» — блоки одной таблицы, как в томе. Блок: заголовок (этап / год / итог),
    строки веществ в порядке тома, итог «Всего веществ» тома, статус сверки блока с этим итогом."""
    files = [f for f in pk_file.values() if f]
    if not files or not chunks:
        return {}
    _summ, info = ue.collect_from_chunks(chunks, files)
    blocks = info.get("blocks") or {}
    file_pk = {f: pk for pk, f in pk_file.items()}
    groups: dict[tuple, dict] = {}
    order: list[tuple] = []
    for r in info.get("rows") or []:
        if r.get("kind") not in (ue.KIND_LIST, ue.KIND_TOTAL):
            continue
        f = r.get("file", "")
        pk = file_pk.get(f)
        if not pk:
            continue
        key_p = ue.period_key(r.get("period", ""))
        tkey = r.get("table_no") or r.get("table", "")
        year = r.get("year", "") if r.get("kind") == ue.KIND_LIST else ""
        gk = (pk, key_p, f, tkey, year)
        g = groups.get(gk)
        if g is None:
            cap = r.get("table", "")
            ym = _YEAR_RX.search(cap or "")
            g = groups[gk] = {"kind": "emis", "pk": pk, "file": f, "period_key": key_p,
                              "period": _period_words(r.get("period", ""), key_p),
                              "year": year or (ym.group(1) if ym else ""), "table_no": r.get("table_no", ""),
                              "src_caption": cap, "blocks": [], "_by": {}}
            order.append(gk)
        b = g["_by"].get(r["block"])
        if b is None:
            head = r.get("stage") or (f"{r['year']} год" if r.get("year") else "")
            tot = (blocks.get(f) or {}).get(r["block"])
            b = g["_by"][r["block"]] = {"head": head, "rows": [], "total": tot, "status": r.get("status", ""),
                                         "kind": r.get("kind")}
            g["blocks"].append(b)
        b["rows"].append(r)
    out: dict[tuple[str, str], list[dict]] = {}
    for gk in order:
        g = groups[gk]
        g.pop("_by", None)
        pages = sorted({r.get("page") for b in g["blocks"] for r in b["rows"] if r.get("page") is not None}
                       | {b["total"].get("page") for b in g["blocks"] if b.get("total") and b["total"].get("page")})
        g["pages"] = pages
        bad = [b for b in g["blocks"] if not str(b.get("status", "")).startswith("сверено")]
        g["ok"] = not bad
        g["problems"] = [f"{b['head'] or 'блок'}: {b.get('status') or 'не сверялось'}" for b in bad]
        out.setdefault((g["pk"], g["period_key"]), []).append(g)
    return out


# ─────────────────────────── отходы (свой разбор) ───────────────────────────
_FKKO = r"\d\s?\d{2}\s?\d{3}\s?\d{2}\s?\d{2}\s?\d"
_FKKO_END_RX = re.compile(r"(?<![\d,.])(" + _FKKO + r")\s*$")
_W_CAP_RX = re.compile(r"^\s*Таблица\s*(\d+(?:\.\d+)*)\.?\s*(.*)$")
_W_SECTION_RX = re.compile(r"^\s*\d+(?:\.\d+)+\.?\s+[А-ЯЁ]")              # «5.3. Характеристика временного накопления…»
_W_ROWNO_RX = re.compile(r"^\s*(\d{1,3})\s*\.?\s*$")
_W_CLASS_RX = re.compile(r"^\s*(I{1,3}|IV|V|[1-5])\s*$")
_W_NUM = r"\d+(?:[.,]\d+)?"
_W_NUM_RX = re.compile(rf"^\s*({_W_NUM}|[-–—])\s*$")
_W_NUMS_RX = re.compile(rf"^\s*(?:{_W_NUM}|[-–—])(?:\s+(?:{_W_NUM}|[-–—]))+\s*$")
# v0.57 (ревью, раунд 2): итоговые строки — без взрыва перебора. Прежние регэкспы на строке «1» + 2000 пробелов
# думали 12 с, «Итого» + 300 пробелов + «1x» — дольше 2 минут, «Итого » + 22 цифры + «x» — 3 с (каждая цифра — вдвое
# дольше): пробелы делились между тремя соседними «\s*», цифры одного числа — между «числами» без пробела. Теперь:
# класс «4-го» / «4 -го» / «4 го» / «IV» — «(?:\s*-)?(?:\s*(?:го|й))?\s+класс» (тот же язык, каждый пробел — одной
# части); число не режется посередине («(?!\d)»); пробелы строки перед разбором сводятся к одному (_w_total), строка
# длиннее 400 знаков — не итог. На томах примера разбор тот же (сверено по всем 812 строкам с «Итого» / «класс»).
_W_CLASS_PART = r"(?:\s*-)?(?:\s*(?:го|й))?\s+класс"
_W_TOTAL_RX = re.compile(r"^\s*((?:Итого|ИТОГО|Всего|ВСЕГО)\b[^\d]*?(?:(?:[1-5]|I{1,3}|IV|V)" + _W_CLASS_PART +
                         r"\w*(?:\s+опасност\w*)?)?\s*:?)\s*((?:\s*(?:" + _W_NUM + r"(?!\d)|[-–—]))*)\s*$")
_W_CLASS_TOT_RX = re.compile(r"(?<![\d])([1-5]|I{1,3}|IV|V)" + _W_CLASS_PART, re.I)
_W_TOTAL_MAXLEN = 400


def _w_total(s: str):
    """Итоговая строка тома («Итого 4-го класса опасности 8,8451 1,6352», «Итого:») → совпадение _W_TOTAL_RX или None;
    пробелы сведены к одному, длинная строка — не итог (без долгого перебора на строках обычного текста)."""
    s = re.sub(r"\s+", " ", s or "").strip()
    if len(s) > _W_TOTAL_MAXLEN:
        return None
    return _W_TOTAL_RX.match(s)


_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5"}
_W_UNIT_RX = re.compile(r"^\s*(м3|м³|т|т/год|т/период|кг|кг/год|шт\.?)\s*$", re.I)
_W_HEAD_OK_RX = re.compile(r"ФККО", re.I)
_W_QTY_RX = re.compile(r"Количеств|Масс|Объ[её]м", re.I)
_W_HEAD_LINE_RX = re.compile(r"^(?:№|п\.?\s*п\.?|\.|\(I\s*-\s*V\))$|ФККО|Наименовани|Количеств|опасност|"
                             r"за\s+весь\s+период|образующихся\s+стро", re.I)
_W_HEAD_BAD_RX = re.compile(r"вместимост|МВНО|ставк|плат[аеиы]|руб\.|мероприяти|Площадь", re.I)


def _w_norm(s: str) -> str:
    """Строка тома для разбора: битая кодировка шрифта (ue._ungarble) и «œ» вместо тире (тот же шрифт)."""
    return ue._ungarble(s or "").replace("œ", "–").rstrip()


def _w_lines(units: list[tuple]) -> list[tuple[int | None, str]]:
    """Единицы тома (stitch_chunks) → строки (стр., текст) подряд, без штампов листа; таблица-единица PDF, которая
    повторяет текст своей страницы, пропускается (как в scan_document)."""
    text_pages = {u[0] for u in units if not u[2] and u[0] is not None}
    lines: list[tuple[int | None, str]] = _Lines()
    for u in units:
        page, text, is_table = u[0], u[1], u[2]
        if is_table and page is not None and page in text_pages:
            continue
        src = None
        if is_table:            # отдельная таблица файла (DOCX/XLSX): ячейки «|» → строки
            # v0.63 (C-09): одинаковые соседние ячейки — повтор объединённой ячейки только у таблиц прежнего индекса
            ls = ue._table_unit_lines(text, dedup=ue.merged_repeats(u[3] if len(u) > 3 else ""))
            if ls and ue._DOCX_TABLE_LOC_RX.fullmatch(str(u[3] if len(u) > 3 else "")):
                # v0.63 (C-09): таблица DOCX на своём месте — первая строка после её подписи начинает шапку
                lines.table_starts.add(len(lines) + (1 if len(ls) > 1 and _W_CAP_RX.match(_w_norm(ls[0])) else 0))
                src = str(u[3])
        else:
            ls, _sheet = ue._strip_stamp((text or "").splitlines())
        lines += [(page, _w_norm(ln)) for ln in ls]
        lines.locs += [src] * len(ls)
    return lines


def _src_add(tab: dict, lines, k: int) -> None:
    """Круг 3 (Р2-07): строка k дала таблице программы строку или итог — запомнить таблицу Word, откуда она."""
    locs = getattr(lines, "locs", None) or []
    if 0 <= k < len(locs) and locs[k]:
        tab.setdefault("_src", set()).add(locs[k])


def _src_done(tab: dict) -> None:
    src = tab.pop("_src", None)
    if src:                           # у томов PDF поля нет — таблицы программы те же, что были
        tab["src_locs"] = sorted(src)


def _cap_rest(s: str) -> str:
    """Название таблицы после «Таблица N»: без тире / двоеточия, которыми номер отделён в подписи одним абзацем
    («Таблица 5.10 – Перечень отходов…» — так подпись выглядит в томе из Word)."""
    return (s or "").strip().lstrip("–—-:").strip()


class _Lines(list):
    """Строки тома подряд + table_starts: номера строк, с которых начинается шапка таблицы DOCX (после её подписи).
    В тексте PDF подпись и шапка идут подряд, и разбор находит шапку по её первой строке («№», «N», «Код по ФККО»); у
    таблицы Word ячейка шапки цельная («N п. п.»), и без этой границы шапка уходила в подпись — таблица не строилась."""

    def __init__(self, *a):
        super().__init__(*a)
        self.table_starts: set[int] = set()
        self.locs: list = []          # круг 3 (Р2-07): место таблицы Word, из которой взята строка (иначе None)


def _dec(s: str | None) -> Decimal | None:
    if s in (None, "") or re.fullmatch(r"\s*[-–—]\s*", str(s)):
        return None
    try:
        return Decimal(str(s).replace(",", ".").replace(" ", ""))
    except InvalidOperation:
        return None


def _w_class(s: str) -> str:
    s = (s or "").strip().upper()
    return _ROMAN.get(s, s)


def _w_values(lines: list[tuple], j: int, n_vals: int, limit: int = 4, *, fee=False) -> tuple[list[str], int]:
    """До n_vals чисел подряд (по одному в строке или несколько в строке) с позиции j — ТЕКСТОМ, как в томе."""
    if fee:
        from .fee_source import begins
        # Четыре отдельные графы из PDF имеют приоритет перед делением
        # по пробелам внутри одной строки («5 170,0» — одна масса).
        separate = []
        for pos in range(j, min(len(lines), j + limit + 2)):
            field = lines[pos][1].strip()
            if not field:
                continue
            if not _F_VAL_RX.fullmatch(field):
                break
            separate.append(field)
            if len(separate) == n_vals:
                after = next((lines[i][1].strip() for i in range(pos + 1, min(len(lines), pos + 4))
                              if lines[i][1].strip()), "")
                if (_W_ROWNO_RX.match(field) and _W_NAME_START_RX.match(after)
                        and not _F_TOTAL_RX.match(after) and not _F_SECTION_RX.match(after)
                        and not begins(after)):
                    return separate[:-1], pos
                if _F_VAL_RX.fullmatch(after) and not _W_ROWNO_RX.match(after):
                    return separate[:-1], pos
                return separate, pos + 1
    vals: list[str] = []
    k, seen = j, 0
    while k < len(lines) and len(vals) < n_vals and seen < limit:
        s = lines[k][1].strip()
        if not s:
            k += 1
            continue
        seen += 1
        if re.fullmatch(r"\d{1,3}", s):
            # целое без дробной части, а за ним наименование — это № следующей строки, а не количество
            nxt = next((lines[q][1].strip() for q in range(k + 1, min(len(lines), k + 4)) if lines[q][1].strip()), "")
            if _W_NAME_START_RX.match(nxt) and not (fee and (
                    _F_TOTAL_RX.match(nxt) or _F_SECTION_RX.match(nxt) or begins(nxt))):
                break
        if _W_NUM_RX.match(s) or _W_NUMS_RX.match(s):
            if fee and len(vals) + len(s.split()) > n_vals:
                # Последнее поле с пробелами между тысячами сохраняем целиком.
                # Число из неоднозначной пары граф не выбираем.
                if len(vals) == n_vals - 1 and _F_VAL_RX.fullmatch(s):
                    vals.append(s)
                    k += 1
                break
            for tok in s.split():
                if len(vals) < n_vals:
                    vals.append(tok)
            k += 1
            continue
        break
    return vals, k


def _w_header_units(head: list[str]) -> list[str]:
    """Единицы граф количества по шапке тома в их порядке («м3», «т»); не названы — одна графа «количество»."""
    units = [m.group(1) for h in head for m in [_W_UNIT_RX.match(h)] if m]
    return units or ["количество"]


def _w_table_period(cap: str, head: list[str], phrase: str) -> str:
    for txt in (cap, " ".join(head), phrase):
        k = ue.period_key(txt)
        if k != PER_U:
            return k
    return PER_U


def _w_row_name(lines: list[tuple], j: int, known_total) -> tuple[str, str, int, int | None]:
    """Наименование отхода (до 12 строк, переносы склеиваются) и код ФККО (в своей строке или в конце строки
    названия: «тельных и ремонтных работ 8 90 000 01 72 4») → (наименование, код, позиция после, стр. кода)."""
    parts: list[str] = []
    code, pg = "", None
    k = j
    n = len(lines)
    while k < n and len(parts) < _W_NAME_MAX_LINES:
        s = lines[k][1].strip()
        if not s:
            k += 1
            continue
        mc = _FKKO_END_RX.search(s)
        if mc:
            pre = s[:mc.start()].strip()
            if pre:
                parts.append(pre)
            code, pg = re.sub(r"\s+", " ", mc.group(1)).strip(), lines[k][0]
            k += 1
            break
        if _W_CLASS_RX.match(s) or _W_NUM_RX.match(s) or _W_NUMS_RX.match(s) or known_total(s) \
                or _W_CAP_RX.match(s) or _W_SECTION_RX.match(s):
            break
        parts.append(s)
        k += 1
    return ue._dehyphen_join(parts), code, k, pg


def _fmt_code(code: str) -> str:
    """Код ФККО в записи «N NN NNN NN NN N» (в томе бывает слитно или с другими пробелами)."""
    d = re.sub(r"\D", "", code or "")
    return f"{d[0]} {d[1:3]} {d[3:6]} {d[6:8]} {d[8:10]} {d[10]}" if len(d) == 11 else (code or "")


def parse_waste_tables(units: list[tuple]) -> list[dict]:
    """Таблицы «Перечень отходов» тома (единицы stitch_chunks одного файла) → [{table_no, caption, period_key,
    units (графы количества), items: строки и итоги в порядке тома, pages, status, ok}].

    Строка: {"type": "row", "no", "name", "code", "class", "vals": [м³, т…], "page"}; итог: {"type": "total",
    "label" (как в томе: «Итого 4-го класса опасности», «Итого:»), "class" («4» / «» — общий), "vals", "page"}."""
    lines = _w_lines(units)
    n = len(lines)
    starts = getattr(lines, "table_starts", set())
    tables: list[dict] = []
    cur: dict | None = None
    phrase = ""
    i = 0

    def is_total(s: str) -> bool:
        return bool(_w_total(s))

    def close():
        nonlocal cur
        if cur and any(it["type"] == "row" for it in cur["items"]):
            tables.append(cur)
        cur = None

    while i < n:
        page, raw = lines[i]
        s = raw.strip()
        ph = ue._period_of(s)
        if ph and not cur:
            phrase = ph
        mcap = _W_CAP_RX.match(s)
        if mcap or (cur and _W_SECTION_RX.match(s) and not _W_ROWNO_RX.match(s)):
            close()
            if not mcap:
                i += 1
                continue
            # подпись таблицы и шапка до первой строки «1» с наименованием или итога
            cap_parts = [_cap_rest(mcap.group(2))] if _cap_rest(mcap.group(2)) else []
            head: list[str] = []
            j = i + 1
            while j < n and j <= i + 40:
                t = lines[j][1].strip()
                if not t:
                    j += 1
                    continue
                if _W_ROWNO_RX.match(t) and j + 1 < n and _W_NAME_START_RX.match(lines[j + 1][1].strip() or "x") \
                        and head:
                    break
                if is_total(t) and head:
                    break
                if _W_CAP_RX.match(t) or (j in starts and (i + 1) not in starts):
                    break                   # v0.63: таблица Word без своей подписи чужую (из текста выше) не берёт
                if not head and not re.match(r"^\s*№", t) and len(cap_parts) < 6 and not _W_HEAD_OK_RX.search(t) \
                        and j not in starts:
                    cap_parts.append(t)
                else:
                    head.append(t)
                j += 1
            cap = ue._dehyphen_join(cap_parts)
            htxt = " ".join(head)
            if _W_HEAD_OK_RX.search(htxt) and _W_QTY_RX.search(htxt) and not _W_HEAD_BAD_RX.search(htxt):
                cur = {"table_no": mcap.group(1), "caption": cap[:300], "head": head, "head_set": set(head),
                       "units": _w_header_units(head), "period_key": _w_table_period(cap, head, phrase),
                       "items": [], "page": page, "unexplained": 0}
            i = j
            continue
        if cur is None:
            i += 1
            continue
        if not s:
            i += 1
            continue
        nv = len(cur["units"])
        mt = _w_total(s)
        if mt:
            label = re.sub(r"\s+", " ", mt.group(1)).strip()
            vals = mt.group(2).split() if mt.group(2).strip() else []
            k = i + 1
            if len(vals) < nv:
                more, k = _w_values(lines, i + 1, nv - len(vals))
                vals += more
            mcl = _W_CLASS_TOT_RX.search(label)
            cur["items"].append({"type": "total", "label": label, "class": _w_class(mcl.group(1)) if mcl else "",
                                 "vals": vals, "page": page})
            _src_add(cur, lines, i)
            cur["unexplained"] = 0
            i = k
            if not mcl:                    # общий итог «Итого:» — конец таблицы
                close()
            continue
        mno = _W_ROWNO_RX.match(s)
        nxt = next((lines[k][1].strip() for k in range(i + 1, min(n, i + 4)) if lines[k][1].strip()), "")
        if mno and _W_NAME_START_RX.match(nxt):
            name, code, k, pgc = _w_row_name(lines, i + 1, is_total)
            klass = ""
            while k < n and not lines[k][1].strip():
                k += 1
            if k < n and _W_CLASS_RX.match(lines[k][1]):
                klass = _w_class(lines[k][1])
                k += 1
            vals, k2 = _w_values(lines, k, nv)
            if name and vals:
                cur["items"].append({"type": "row", "no": mno.group(1), "name": name, "code": _fmt_code(code),
                                     "class": klass or (re.sub(r"\D", "", code)[-1:] if code else ""),
                                     "vals": vals, "page": pgc if pgc is not None else page})
                _src_add(cur, lines, i)
                cur["unexplained"] = 0
                i = k2
                continue
            if name:
                # v0.62 (аудит, C-04): номер и наименование строки прочитаны, значения — нет («менее 0,01», наименование
                # длиннее предела): строка тома не разобрана — статус таблицы не «сверено»
                cur.setdefault("dropped", []).append(mno.group(1))
        if s in cur["head_set"] or _W_UNIT_RX.match(s) or _W_HEAD_LINE_RX.search(s):
            i += 1                          # повтор шапки на следующей странице (итоги и строки разобраны выше)
            continue
        cur["unexplained"] += 1
        if cur["unexplained"] > 8:         # обычный текст после таблицы без общего итога
            cur["cut"] = True              # v0.62 (аудит, C-04): таблица закрыта по тексту, а не по итогу «Итого:»
            close()
        i += 1
    close()
    for t in tables:
        t.pop("head_set", None)
        t.pop("unexplained", None)
        _src_done(t)
        _w_dropped_only(t)                 # v0.62 (аудит, C-04)
        t["pages"] = sorted({it["page"] for it in t["items"] if it.get("page") is not None})
        t["status"] = waste_status(t)
        t["ok"] = t["status"].startswith("сверено")
    return tables


def _half_unit(d: Decimal) -> Decimal:
    exp = d.as_tuple().exponent
    return Decimal(5).scaleb((exp if isinstance(exp, int) else -9) - 1)


def _sum_ok(vals: list[Decimal], total: Decimal) -> bool:
    """Сумма строк = итогу тома с допуском на округление: до ½ единицы последнего знака каждой строки и итога."""
    tol = sum((_half_unit(v) for v in vals), _half_unit(total)) * Decimal("1.01")
    return abs(sum(vals, Decimal(0)) - total) <= tol


def waste_status(t: dict) -> str:
    """Контроль разобранной таблицы отходов: номера строк подряд, все значения у строк, итоги тома = сумме строк."""
    rows = [it for it in t["items"] if it["type"] == "row"]
    tots = [it for it in t["items"] if it["type"] == "total"]
    nv = len(t.get("units") or []) or 1
    nos = [int(r["no"]) for r in rows if str(r.get("no", "")).isdigit()]
    if nos and nos != list(range(nos[0], nos[0] + len(nos))):
        miss = sorted(set(range(nos[0], max(nos) + 1)) - set(nos))
        return ("проверить: строки тома разобраны не все" + (f" (нет № {', '.join(map(str, miss[:5]))})" if miss
                                                              else " (номера строк не по порядку)"))
    why = _completeness_problem(t, rows, nos)          # v0.62 (аудит, C-04)
    if why:
        return why
    short = [r["no"] for r in rows if len(r["vals"]) < nv]
    if short:
        return f"проверить: у строки № {short[0]} разобраны не все значения ({nv} граф количества)"
    nocode = [r["no"] for r in rows if not r.get("code")]
    if not tots:
        # v0.62 (аудит, C-04): без итогов полноту таблицы проверить нечем — последняя строка, потерянная при разборе, не
        # видна по номерам (раньше «сверено по номерам строк», и таблица шла в раздел без пометки)
        return (f"проверить: {NO_TOTALS_WORDS} (разобрано строк {len(rows)}, № {nos[0] if nos else 1}–"
                f"{nos[-1] if nos else len(rows)} подряд) — сверьте с томом, особенно последние строки"
                + (f"; без кода ФККО: № {', '.join(nocode[:5])}" if nocode else ""))
    for tot in tots:
        sel = [r for r in rows if not tot["class"] or r.get("class") == tot["class"]]
        for ci in range(min(nv, len(tot["vals"]))):
            tv = _dec(tot["vals"][ci])
            if tv is None:
                continue
            vs = [_dec(r["vals"][ci]) if ci < len(r["vals"]) else None for r in sel]
            vs = [v for v in vs if v is not None]
            if not _sum_ok(vs, tv):
                s = sum(vs, Decimal(0))
                unit = (t.get("units") or ["количество"])[ci] if ci < len(t.get("units") or []) else ""
                return (f"проверить: сумма строк ({ue._num_text(format(s, 'f'))} {unit}) ≠ «{tot['label']}» тома "
                        f"({tot['vals'][ci]})")
    return (f"сверено: строк {len(rows)}, итоги тома = сумме строк"
            + (f"; без кода ФККО: № {', '.join(nocode[:5])}" if nocode else ""))


def waste_tables(chunks: list[dict], pk_file: dict[str, str],
                 by_file: dict | None = None) -> dict[tuple[str, str], list[dict]]:
    """{(ПК, период): [таблица отходов тома]} по томам ООС пусковых комплексов."""
    files = [f for f in pk_file.values() if f]
    if not files or not chunks:
        return {}
    if by_file is None:
        by_file = ue.stitch_chunks([c for c in chunks if c.get("file") in files])
    out: dict[tuple[str, str], list[dict]] = {}
    for pk, f in pk_file.items():
        for t in parse_waste_tables(by_file.get(f) or []):
            t.update(kind="waste", pk=pk, file=f)
            out.setdefault((pk, t["period_key"]), []).append(t)
    return out


# ─────────────────────────── плата за размещение отходов (v0.58) ───────────────────────────
# v0.58 (Т12, п. 2): таблицы платы 10.2.x писал ИИ — 26 строк из 26 верны, а итог ПК 2 «4 283 230,61» выдуман (в томе 6.2,
# стр. 108 и по сумме строк — 4 310 260,61). Теперь таблицу платы строит программа из табл. «Расчет платы за негативное
# воздействие … от размещения отходов» тома своего ПК (в томах примера — табл. 7.5): № п.п., наименование, класс, масса
# т/период, ставка руб./т, доп. коэффициент, плата руб./период — ТЕКСТОМ, как в томе; строки-разделы («Период
# реконструкции. Отходы, относящиеся к твердым коммунальным отходам»), итоги «ИТОГО за размещение…», «ИТОГО за период…» —
# как в томе, на своих местах. Итоги программа НЕ считает: только сверяет их с суммой строк (status).
_F_CAP_OK_RX = re.compile(r"плат\w*.{0,80}?размещени\w*\s+отход|размещени\w*\s+отход\w*.{0,60}?плат", re.I | re.S)
_F_HEAD_OK_RX = re.compile(r"ставк", re.I)
_F_HEAD_PAY_RX = re.compile(r"Платеж|Плата", re.I)
_F_SECTION_RX = re.compile(r"^\s*Период\s+(?:реконструкци|строительств|эксплуатаци)\w*\b", re.I)
_F_TOTAL_RX = re.compile(r"^\s*(?:ИТОГО|Итого|ВСЕГО|Всего)\b")
_F_NUM = rf"(?:\d{{1,3}}(?:[ \u00a0\u202f]\d{{3}})+(?:[.,]\d+)?|{_W_NUM})"
_F_VAL_RX = re.compile(rf"^\s*({_F_NUM}|[-–—])\s*$")
_F_TAIL_VAL_RX = re.compile(rf"[:\s]({_F_NUM})\s*$")


def _fee_numeric(value) -> bool:
    return bool(re.fullmatch(_F_NUM, str(value).strip()))


_F_HEAD_LINE_RX = re.compile(r"^(?:N|№|п\.?|п\.\s*п\.?)$|Наименовани|отходов$|Класс|опасност|Количеств|образующ|классам|"
                             r"ности|т/период|Мiотх|ставк|руб\.|Нiбл|Доп\.|фициент|гг\.|Платеж|размещени|пределах|"
                             r"установлен|ных\s+норма|тивов", re.I)


def _f_period(s: str) -> str:
    k = ue.period_key(s or "")
    if k != PER_U:
        return k
    low = (s or "").lower()
    if "реконструкц" in low or "строительств" in low:
        return PER_C
    if "эксплуатац" in low:
        return PER_O
    return PER_U


def _fee_head(parts):
    # В прописной шапке после переноса тоже стоит прописная буква.
    # В подписях и названиях отходов правила склейки не меняем.
    return re.sub(r"(?<=[А-ЯЁ])-\s+(?=[А-ЯЁ])", "", ue._dehyphen_join(parts))


def parse_fee_tables(units: list[tuple], *, totals_only=False) -> list[dict]:
    """Таблицы «Расчет платы … от размещения отходов» тома (единицы stitch_chunks одного файла) → [{table_no, caption,
    items, pages, status, ok}]. Элемент: {"type": "section", "text", "period"} — строка-раздел тома; {"type": "row", "no",
    "name", "class", "vals": [масса, ставка, коэф., плата], "page", "period"}; {"type": "total", "label", "value", "page",
    "period"} — итог как в томе (подпись склеена из строк)."""
    from . import fee_source
    lines = _w_lines(units)
    n = len(lines)
    starts = getattr(lines, "table_starts", set())
    tables: list[dict] = []
    units_tot = None                         # v0.62 (аудит, C-04): итоги платы тома (fee_totals) — по требованию
    i = 0
    while i < n:
        page, s = lines[i][0], lines[i][1].strip()
        mcap = _W_CAP_RX.match(s)
        if not mcap:
            i += 1
            continue
        cap_parts = [_cap_rest(mcap.group(2))] if _cap_rest(mcap.group(2)) else []
        head: list[str] = []
        j = i + 1
        while j < n and j <= i + 60:
            t = lines[j][1].strip()
            if not t:
                j += 1
                continue
            if _W_CAP_RX.match(t) or _F_SECTION_RX.match(t) or _F_TOTAL_RX.match(t) or \
                    (_W_ROWNO_RX.match(t) and head and j + 1 < n and _W_NAME_START_RX.match(lines[j + 1][1].strip() or "x")) \
                    or (j in starts and (i + 1) not in starts):        # v0.63: чужая подпись из текста выше
                break
            if not head and len(cap_parts) < 8 and not fee_source.begins(t) and j not in starts:
                cap_parts.append(t)
            else:
                head.append(t)
            j += 1
        cap = ue._dehyphen_join(cap_parts)
        htxt = _fee_head(head)
        meta = fee_source.describe(htxt, cap)
        # «Размер платы» годится для поиска адресного итога, но не для
        # автоматического переноса столбца как «Ставка платы».
        want = meta["label"] == "размер" if totals_only else _F_HEAD_OK_RX.search(htxt)
        if not (_F_CAP_OK_RX.search(cap) and want and _F_HEAD_PAY_RX.search(htxt)):
            i = max(j, i + 1)
            continue
        head_set = set(head)
        tab = {"table_no": mcap.group(1), "caption": cap, "items": [], "page": page,
               "fee_source": meta, "head_pages": sorted({x[0] for x in lines[i:j] if x[0] is not None})}
        per = _f_period(cap) if not re.search(r"реконструкц\w*\s+и\s+эксплуатац|строительств\w*\s+и\s+эксплуатац",
                                                cap, re.I) else PER_U
        unexplained = 0
        k = j
        while k < n:
            pg, t = lines[k][0], lines[k][1].strip()
            if not t:
                k += 1
                continue
            if _W_CAP_RX.match(t) or (_W_SECTION_RX.match(t) and not _W_ROWNO_RX.match(t)):
                break
            if fee_source.begins(t):
                q = k + 1
                while q < n and q <= k + 50:
                    u = lines[q][1].strip()
                    if _W_ROWNO_RX.match(u) or _F_SECTION_RX.match(u) or _F_TOTAL_RX.match(u) or _W_CAP_RX.match(u):
                        break
                    q += 1
                repeated = _fee_head([s.strip() for _, s in lines[k:q] if s.strip()])
                if not fee_source.same_header(meta, repeated):
                    meta["conflict"] = "повторная шапка отличается от исходной"
                k = q
                continue
            if _F_SECTION_RX.match(t) and len(t) <= 160:
                per = _f_period(t)
                tab["items"].append({"type": "section", "text": t, "period": per, "page": pg})
                unexplained = 0
                k += 1
                continue
            if _F_TOTAL_RX.match(t):
                parts, val, q = [], None, k
                while q < n and len(parts) < 6:
                    u = lines[q][1].strip()
                    if not u:
                        q += 1
                        continue
                    if parts and _F_VAL_RX.match(u):
                        val, q = _F_VAL_RX.match(u).group(1), q + 1
                        break
                    if parts and (_F_TOTAL_RX.match(u) or _F_SECTION_RX.match(u) or _W_ROWNO_RX.match(u)):
                        break
                    mt = _F_TAIL_VAL_RX.search(u)
                    if mt and (u.rstrip().endswith(mt.group(1))) and not re.search(r"\d+\.\d+\.\d{4}\s*$", u):
                        parts.append(u[:mt.start() + 1].rstrip())
                        val, q = mt.group(1), q + 1
                        break
                    parts.append(u)
                    q += 1
                label = re.sub(r"\s+", " ", ue._dehyphen_join(parts)).strip()
                tp = _f_period(label) if re.search(r"за\s+период", label, re.I) else per
                tab["items"].append({"type": "total", "label": label, "value": val or "", "page": pg, "period": tp})
                _src_add(tab, lines, k)
                unexplained = 0
                k = q
                continue
            mno = _W_ROWNO_RX.match(t)
            nxt = next((lines[x][1].strip() for x in range(k + 1, min(n, k + 4)) if lines[x][1].strip()), "")
            if mno and _W_NAME_START_RX.match(nxt):
                parts, q = [], k + 1
                while q < n and len(parts) < _W_NAME_MAX_LINES:
                    u = lines[q][1].strip()
                    if not u:
                        q += 1
                        continue
                    if _W_CLASS_RX.match(u) or _F_VAL_RX.match(u) or _F_TOTAL_RX.match(u) or _W_CAP_RX.match(u):
                        break
                    parts.append(u)
                    q += 1
                klass = ""
                while q < n and not lines[q][1].strip():
                    q += 1
                if q < n and _W_CLASS_RX.match(lines[q][1]):
                    klass, q = _w_class(lines[q][1]), q + 1
                vals, q2 = _w_values(lines, q, 4, limit=6, fee=True)
                name = ue._dehyphen_join(parts)
                if name and vals:
                    tab["items"].append({"type": "row", "no": mno.group(1), "name": name, "class": klass,
                                         "vals": vals, "page": pg, "period": per})
                    _src_add(tab, lines, k)
                    unexplained = 0
                    k = q2
                    continue
                if name:
                    tab.setdefault("dropped", []).append(mno.group(1))    # v0.62 (аудит, C-04)
            if not any(it["type"] == "total" and re.search(r"за\s+период", it["label"], re.I)
                       for it in tab["items"]):
                if _F_VAL_RX.fullmatch(t) or re.fullmatch(r"[−+]\s*[\d., ]*", t):
                    meta["conflict"] = "найдено число вне распознанных граф таблицы"
                elif re.search(r"ставка платы|коэффициент|руб\.?\s*/|(?:т|кг|м³)\s*/\s*период", t, re.I):
                    meta["conflict"] = "повторная шапка прочитана не полностью"
            if t in head_set or _F_HEAD_LINE_RX.search(t):
                k += 1
                continue
            unexplained += 1
            if unexplained > 8:
                tab["cut"] = True                    # v0.62 (аудит, C-04): закрыта по тексту, а не по итогу
                break
            k += 1
        if any(it["type"] == "row" for it in tab["items"]):
            tab["pages"] = sorted(set(tab["head_pages"]) | {
                it["page"] for it in tab["items"] if it.get("page") is not None})
            if tab["pages"]:
                first, last = tab["pages"][0], tab["pages"][-1]
                seen = {pg for pg, line in lines[i:k] if pg is not None and first <= pg <= last and line.strip()}
                if len(seen) < last - first + 1:
                    tab["read_error"] = True
            _src_done(tab)
            _w_dropped_only(tab)
            # v0.62 (аудит, C-04): итоги платы, которые есть в томе рядом с таблицей, а в разобранной таблице их нет
            if not any(it["type"] == "total" and _fee_numeric(it.get("value")) for it in tab["items"]):
                if units_tot is None:
                    units_tot = fee_totals(units)
                p0, p1 = (tab["pages"][0], tab["pages"][-1] + 2) if tab["pages"] else (None, None)
                tab["vol_totals"] = [x for x in units_tot if p0 is not None and x.get("page") is not None
                                     and p0 <= x["page"] <= p1]
            tab.update(_fee_check(tab))
            tables.append(tab)
        i = max(k, i + 1)
    return tables


def _fee_sequence(t: dict) -> str:
    """Нумерация единого источника, до разбиения его на периоды."""
    rows = [it for it in t["items"] if it["type"] == "row"]
    nos = [int(str(r["no"])) for r in rows if re.fullmatch(r"[0-9]{1,9}", str(r.get("no", "")))]
    if not rows or len(rows) != len(nos) or nos != list(range(nos[0], nos[0] + len(nos))):
        return "проверить: строки тома разобраны не все (номера строк не по порядку)"
    # Внутри вырезки допускается, например, начало с № 9. У всей таблицы
    # нумерация уже проверена и первый номер сверяется с единицей.
    if "_first_fee_no" in t:
        if str(t["_first_fee_no"]) != str(nos[0]):
            return "проверить: пропущена первая строка периода"
        return t.get("_source_issue", "")
    return _completeness_problem(t, rows, nos)


def _fee_parse_issue(t: dict) -> str:
    why = t.get("_source_issue") or _fee_sequence(t)
    if why:
        return why
    rows = [it for it in t["items"] if it["type"] == "row"]
    short = [r["no"] for r in rows if len(r.get("vals") or []) != 4]
    if short:
        return f"проверить: у строки № {short[0]} разобраны не все значения (масса, ставка, коэффициент, плата)"
    if t.get("address_issue"):
        return "проверить: адрес источника противоречив. Сверьте таблицу с оригиналом и обновите индекс"
    if t.get("read_error"):
        return "проверить: при чтении страниц таблицы была ошибка. Сверьте строки с оригиналом"
    if not any(it["type"] == "total" and _fee_numeric(it.get("value")) for it in t["items"]):
        vt_ = t.get("vol_totals") or []
        if vt_:
            x = vt_[-1]
            return (f"проверить: итог тома «{_clip_label(x['label'])}» — {x['value']} (стр. {x['page']}) с таблицей не "
                    f"прочитан — строки таблицы разобраны не все или таблица оборвалась после строки № "
                    f"{rows[-1]['no'] if rows else '—'}; сверьте таблицу с томом")
        return (f"проверить: {NO_TOTALS_WORDS} (разобрано строк {len(rows)}) — сверьте с томом, особенно последние строки")
    return ""


def _fee_check(t: dict) -> dict:
    from . import fee_source
    from .fee_review import review

    problem = _fee_parse_issue(t)
    boundary = ""
    if "fee_source" in t:
        boundary = fee_source.problem(t, (PER_C, PER_O))
        if boundary and not problem:
            problem = "проверить: " + boundary
    check = (dict(checked=0, totals=0, dashes=0, issues=[], blocked=boundary)
             if boundary else review(t["items"]))
    if "fee_source" in t and not problem:
        check["issues"].extend(fee_source.annotations(t))
        if any(issue["kind"] == "empty_total" for issue in check["issues"]):
            problem = "проверить: для итога не найдены числовые платежи в этой группе или периоде"
    if problem:
        status = problem
    elif check["issues"]:
        status = "проверить: " + check["issues"][0]["message"]
    else:
        count = sum(it["type"] == "row" for it in t["items"])
        status = f"сверено: строк {count}, итоги тома = сумме плат строк"
    return dict(status=status, ok=not problem and not check["issues"],
                fee_review=check, fee_parse_issue=problem, fee_boundary=boundary)


def fee_status(t: dict) -> str:
    """Проверить структуру, видимые множители и суммы напечатанных платежей."""
    return _fee_check(t)["status"]


def _clip_label(s: str, n: int = 60) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def _fee_bad_sources(chunks, file):
    failed, conflict, available = set(), set(), set()
    pdf = file.lower().endswith(".pdf")
    for c in chunks:
        if c.get("file") != file:
            continue
        page = ue._page_no(c)
        if pdf and page and str(c.get("text") or "").strip():
            available.add(page)
        if c.get("error"):
            failed.add(page)
        if c.get("source_conflict"):
            conflict.add(page)
        if pdf:
            location = re.match(r"\s*стр\.?\s*(\d{1,8})\b", str(c.get("loc") or ""), re.I)
            if location and c.get("page_number") is not None:
                loc = int(location[1])
                if str(loc) != str(c["page_number"]):
                    conflict.update((page, loc))
    return failed, conflict, available


def fee_tables(chunks: list[dict], pk_file: dict[str, str],
               by_file: dict | None = None, *, totals_only=False) -> dict[tuple[str, str], list[dict]]:
    """{(ПК, период): [таблица платы]} по томам ООС пусковых комплексов: таблица тома на несколько периодов делится
    по строкам-разделам «Период …» (итог «за период …» — своему периоду)."""
    files = [f for f in pk_file.values() if f]
    if not files or not chunks:
        return {}
    if by_file is None:
        by_file = ue.stitch_chunks([c for c in chunks if c.get("file") in files])
    out: dict[tuple[str, str], list[dict]] = {}
    for pk, f in pk_file.items():
        bad_pages, conflicts, available = _fee_bad_sources(chunks, f)
        units = by_file.get(f) or []
        tables = parse_fee_tables(units, totals_only=True) if totals_only else parse_fee_tables(units)
        for t in tables:
            pers = list(dict.fromkeys(it.get("period", PER_U) for it in t["items"] if it["type"] == "row"))
            sequence = _fee_sequence(t)
            if any(it["type"] == "total" and it.get("period") not in pers for it in t["items"]):
                sequence = sequence or "проверить: период итога не соответствует периоду строк"
            if any(it["type"] == "section" and it.get("period") not in pers for it in t["items"]):
                sequence = sequence or "проверить: у заголовка периода нет строк"
            for per in pers:
                items = [it for it in t["items"] if it.get("period") == per]
                part = dict(t, kind="fee", pk=pk, file=f, period_key=per, items=items,
                            pages=sorted(set(t.get("head_pages", [])) | {
                                it["page"] for it in items if it.get("page") is not None}))
                if len(pers) > 1:
                    part["_first_fee_no"] = next(it["no"] for it in items if it["type"] == "row")
                    part["vol_totals"] = [x for x in t.get("vol_totals", []) if _f_period(x["label"]) == per]
                if sequence:
                    part["_source_issue"] = sequence
                pages = part["pages"]
                if pages and f.lower().endswith(".pdf") and pages[-1] > pages[0] + 1:
                    interior = sum(pages[0] < p < pages[-1] for p in available)
                    if interior < pages[-1] - pages[0] - 1:
                        part["read_error"] = True
                for field, errors in (("read_error", bad_pages), ("address_issue", conflicts)):
                    if None in errors or t.get("page") in errors or (
                            pages and any(pages[0] <= p <= pages[-1] for p in errors if p is not None)):
                        part[field] = True
                if part.get("address_issue"):
                    part["pages"] = []
                part.update(_fee_check(part))
                out.setdefault((pk, per), []).append(part)
    return out


_FEE_TOTAL_LINE_RX = re.compile(r"^\s*(?:ИТОГО|Итого)\b.{0,200}?(?:размещени\w*\s+отход|за\s+период)", re.I)


def fee_totals(units: list[tuple]) -> list[dict]:
    """Поиск возможных итогов поблизости. Сам по себе не подтверждает ни плату, ни единицы."""
    lines = _w_lines(units)
    out: list[dict] = []
    i = 0
    while i < len(lines):
        s = lines[i][1].strip()
        if not _F_TOTAL_RX.match(s):
            i += 1
            continue
        parts, val, q = [s], None, i + 1
        mt = _F_TAIL_VAL_RX.search(s)
        if mt and s.rstrip().endswith(mt.group(1)):
            val, parts = mt.group(1), [s[:mt.start() + 1].rstrip()]
        while val is None and q < len(lines) and q <= i + 6:
            u = lines[q][1].strip()
            q += 1
            if not u:
                continue
            mv = _F_VAL_RX.match(u)
            if mv:
                val = mv.group(1)
                break
            parts.append(u)
        label = re.sub(r"\s+", " ", ue._dehyphen_join(parts)).strip()
        if val and _fee_numeric(val) and _FEE_TOTAL_LINE_RX.match(label) and re.search(r"отход|период", label, re.I):
            out.append({"label": label, "value": val, "page": lines[i][0]})
        i = max(q, i + 1)
    return out


def _fallback_fee_totals(chunks, pk, file, by_file, fee):
    """Указатель, если штатная таблица не получена. Тонны и чужие периоды не выдаём за рубли."""
    units = by_file.get(file) or []
    parts = {key: value for key, value in fee.items() if key[0] == pk}
    if not parts and any(re.search(r"размер\s+платы", text, re.I) for _, text, *_ in units):
        parts = fee_tables(chunks, {pk: file}, by_file, totals_only=True)
    out = []
    for tables in parts.values():
        if len(tables) != 1 or tables[0]["fee_parse_issue"]:
            continue
        t = tables[0]
        if any(i["kind"] != "product" for i in t["fee_review"]["issues"]):
            continue
        for it in t["items"]:
            if it["type"] == "total" and _fee_numeric(it.get("value")) and it.get("page"):
                out.append({key: it[key] for key in ("label", "value", "page")})
    return out


# ─────────────────────────── где в томе стоят таблицы-перечни (даже не разобранные) ───────────────────────────
# v0.57 (ревью, раунд 2): если таблицу ПК программа не разобрала, пометка «◈ ПРОВЕРИТЬ» называла только страницу из
# ссылки ИИ (в моделировании «нет таблиц выбросов ПК 2» — «сверьте со стр. 34», а перечни тома — на стр. 30–32).
# Подписи «Перечень загрязняющих веществ…» / «Перечень отходов…» и итоговые строки после них («Всего веществ», «Итого»)
# находятся и тогда, когда сама таблица не разобралась, — пометка отсылает к этим страницам тома.
_EM_CAP_LINE_RX = re.compile(r"^\s*(?:Таблица\s*\d+(?:\.\d+)*\.?\s*)?Перечень\s+загрязняющих\s+веществ", re.I)
_EM_END_LINE_RX = re.compile(r"^\s*(?:Всего\s+веществ|\d{4}\s+[А-ЯЁA-Z])", re.I)     # итог блока или строка «0301 Азота…»
_W_CAP_LINE_RX = re.compile(r"^\s*(?:Таблица\s*\d+(?:\.\d+)*\.?\s*)?Перечень\s+(?:образующихся\s+)?отходов", re.I)
_W_END_LINE_RX = re.compile(r"^\s*(?:Итого|ИТОГО)|(?<![\d,.])" + _FKKO + r"\s*$")       # итог или строка с кодом ФККО


def caption_pages(units: list[tuple]) -> dict[str, list[int]]:
    """{«emis» / «waste»: [стр.]} — страницы тома с подписью таблицы-перечня и с её итоговыми строками (не дальше 3 стр.
    после подписи); страницы оглавления («…… 30») не берутся."""
    found: dict[str, set[int]] = {"emis": set(), "waste": set()}
    last: dict[str, int | None] = {"emis": None, "waste": None}
    for page, s in _w_lines(units):
        if page is None or re.search(r"\.{5,}|…{2,}", s):
            continue
        for kind, cap, end in (("emis", _EM_CAP_LINE_RX, _EM_END_LINE_RX), ("waste", _W_CAP_LINE_RX, _W_END_LINE_RX)):
            if cap.match(s):
                found[kind].add(page)
                last[kind] = page
            elif last[kind] is not None and 0 <= page - last[kind] <= 3 and end.match(s):
                found[kind].add(page)
    return {k: sorted(v) for k, v in found.items()}


# ─────────────────────────── всё вместе ───────────────────────────
class VolumeTables:
    """Таблицы томов ООС объекта: emis / waste — {(ПК, период): [таблица]}; pk_file — {ПК: файл тома}; cap_pages —
    {(вид, ПК): [стр.]}: где в томе стоят таблицы-перечни этого вида (для пометки, если таблица не разобрана)."""

    def __init__(self, pk_file: dict[str, str], emis: dict | None = None, waste: dict | None = None,
                 error: str = "", cap_pages: dict | None = None, fee: dict | None = None,
                 fee_tot: dict | None = None, notes: dict | None = None):
        self.notes = notes or {}             # v0.63: {(вид, ПК): почему таблицы тома DOCX не собрались} — пользователю
        self.pk_file = dict(sorted(pk_file.items()))
        self.emis = emis or {}
        self.waste = waste or {}
        self.error = error
        self.cap_pages = cap_pages or {}
        self.fee = fee or {}                 # v0.58: плата за размещение отходов {(ПК, период): [таблица]}
        self.fee_tot = fee_tot or {}         # v0.58: итоги платы тома {ПК: [{label, value, page}]} — и без разбора таблицы

    def of(self, kind: str) -> dict:
        return {"emis": self.emis, "waste": self.waste, "fee": getattr(self, "fee", {})}.get(kind, self.waste)

    def has(self, kind: str) -> bool:
        return bool(self.of(kind))

    def tables(self, kind: str, pk: str, period_key: str) -> list[dict]:
        return list(self.of(kind).get((pk, period_key)) or [])

    def slots(self, kind: str, pk: str, periods: list[str]) -> list[tuple[str, str]]:
        """Какие таблицы вида kind у ПК есть: [(период, год эксплуатации или «»)] в порядке периодов."""
        return [(q, t.get("year", "") if q == PER_O else "") for q in periods for t in self.tables(kind, pk, q)]


def collect(project: str, pk_file: dict[str, str], corpus: Any = None,
            chunks: list[dict] | None = None) -> VolumeTables:
    """Таблицы выбросов и отходов томов ООС (pk_file — {ПК: файл тома}). Сбой разбора не роняет генерацию:
    пустые таблицы — генерация оставит таблицы ИИ с прежними сторожами и честной пометкой."""
    try:
        if chunks is None:
            chunks = volume_chunks(project, list(pk_file.values()), corpus)
        files = [f for f in pk_file.values() if f]
        by_file = ue.stitch_chunks([c for c in chunks if c.get("file") in files]) if chunks and files else {}
        cap: dict[tuple[str, str], list[int]] = {}
        ftot: dict[str, list[dict]] = {}
        try:
            fee = fee_tables(chunks, pk_file, by_file)
        except Exception:  # noqa: BLE001 — таблица платы не разобралась: у ИИ останется своя с честной пометкой
            fee = {}
        for pk, f in pk_file.items():
            for kind, pages in caption_pages(by_file.get(f) or []).items():
                if pages:
                    cap[(kind, pk)] = pages
            try:                            # итоги платы — вторичны: сбой не роняет таблицы выбросов и отходов
                tots = _fallback_fee_totals(chunks, pk, f, by_file, fee)
            except Exception:  # noqa: BLE001
                tots = []
            if tots:
                ftot[pk] = tots
        emis, waste = emission_tables(chunks, pk_file), waste_tables(chunks, pk_file, by_file)
        try:
            notes = docx_notes(by_file, pk_file, emis, waste, fee)
        except Exception:  # noqa: BLE001 — пояснение вторично
            notes = {}
        return VolumeTables(pk_file, emis, waste, cap_pages=cap, fee=fee, fee_tot=ftot, notes=notes)
    except Exception as e:  # noqa: BLE001
        return VolumeTables(pk_file, error=str(e)[:200])


# ───────────── v0.63 (круг 2, R63C-02): том DOCX — таблицы есть, а программа их не собрала ─────────────
_DOCX_NO_CAPTION = ("у таблицы нет подписи «Таблица N …» на своём месте — прямо над таблицей (под таблицей — только "
                    "если так во всём томе). Поставьте подпись и загрузите том заново либо перенесите таблицу вручную")


def docx_notes(by_file: dict, pk_file: dict[str, str], emis: dict, waste: dict, fee: dict) -> dict[tuple[str, str], str]:
    """{(вид, ПК): пояснение} для томов DOCX нового индекса: в томе есть таблицы с графами таблицы отходов («Код по
    ФККО» + количество) или платы («ставка» + «плата»), а таблица программы этого вида не собрана; таблица выбросов
    собрана, но без номера таблицы тома. Раньше такой том молча оставался без таблиц программы."""
    out: dict[tuple[str, str], str] = {}

    def n_of(tabs: dict, pk: str) -> int:
        return sum(len(ts) for (p, _per), ts in (tabs or {}).items() if p == pk)

    for pk, f in pk_file.items():
        tabs = [u for u in (by_file.get(f) or []) if u[2] and len(u) > 3 and ue._DOCX_TABLE_LOC_RX.fullmatch(str(u[3] or ""))]
        if not tabs:
            continue
        w_like, f_like = [], []
        w_bare, f_bare = [], []           # … из них без своей подписи (первая строка единицы — не «Таблица N …»)
        for u in tabs:
            first = (u[1] or "").splitlines()[:4]
            head = " ".join(first)[:1200]
            bare = not (first and _W_CAP_RX.match(_w_norm(first[0])))
            if _F_HEAD_OK_RX.search(head) and _F_HEAD_PAY_RX.search(head):
                f_like.append(str(u[3]))
                f_bare += [str(u[3])] if bare else []
            elif _W_HEAD_OK_RX.search(head) and _W_QTY_RX.search(head) and not _W_HEAD_BAD_RX.search(head):
                w_like.append(str(u[3]))
                w_bare += [str(u[3])] if bare else []

        def used(tabs_: dict) -> set:
            return {x for (p, _per), ts in (tabs_ or {}).items() if p == pk for t in ts for x in (t.get("src_locs") or [])}

        def some(locs: list) -> str:
            return ", ".join(locs[:3]) + (" …" if len(locs) > 3 else "")

        if w_like and not n_of(waste, pk):
            out[("waste", pk)] = (f"в томе DOCX есть таблицы с графой «Код по ФККО» ({some(w_like)}), но таблицу отходов "
                                  "программа не собрала: " + _DOCX_NO_CAPTION)
        elif w_like:
            # круг 3 (Р2-07): часть таблиц собрана — пояснение о таблице без подписи, из которой не взято ни строки
            # (числа «похожих» и собранных таблиц не сравниваются: расчётные таблицы с кодом ФККО в перечень не входят)
            miss = [x for x in w_bare if x not in used(waste)]
            if miss:
                out[("waste", pk)] = (f"таблица тома DOCX с графой «Код по ФККО» ({some(miss)}) в таблицы отходов программы "
                                      "не вошла: " + _DOCX_NO_CAPTION)
        if f_like and not n_of(fee, pk):
            out[("fee", pk)] = (f"в томе DOCX есть таблица со ставками платы ({some(f_like)}), но таблицу платы "
                                "программа не собрала: " + _DOCX_NO_CAPTION)
        elif f_like:
            miss = [x for x in f_bare if x not in used(fee)]
            if miss:
                out[("fee", pk)] = (f"таблица тома DOCX со ставками платы ({some(miss)}) в таблицы платы программы "
                                    "не вошла: " + _DOCX_NO_CAPTION)
        no_num = [t for (p, _per), ts in (emis or {}).items() if p == pk for t in ts if not t.get("table_no")]
        if no_num:
            out[("emis", pk)] = (f"у таблицы выбросов тома DOCX не найдена подпись «Таблица N …» (таблиц: "
                                 f"{len(no_num)}) — номер таблицы тома в подписи таблицы программы не указан")
    return out


# ─────────────────────────── markdown ───────────────────────────
def _pages_txt(pages: list) -> str:
    ps = sorted({p for p in pages if p is not None})
    if not ps:
        return ""
    if len(ps) > 1 and ps[-1] - ps[0] == len(ps) - 1:
        return f"стр. {ps[0]}–{ps[-1]}"
    return "стр. " + ", ".join(str(p) for p in ps)


def pages_ranges(pages: list) -> str:
    """[30, 31, 32, 34, 35] → «30–32, 34–35» (для пометок: где в томе искать таблицу)."""
    ps = sorted({int(p) for p in pages if p is not None and str(p).isdigit()})
    out: list[str] = []
    i = 0
    while i < len(ps):
        j = i
        while j + 1 < len(ps) and ps[j + 1] == ps[j] + 1:
            j += 1
        out.append(str(ps[i]) if i == j else f"{ps[i]}–{ps[j]}")
        i = j + 1
    return ", ".join(out)


def ref_of(t: dict) -> str:
    pg = _pages_txt(t.get("pages") or [])
    return f"[{t['file']}" + (f", {pg}" if pg else "") + "]"


def _cell(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("|", "/")).strip()


def _vol_tok(f: str) -> str:
    try:
        from .volumes import volume_token
        return volume_token(f) or ""
    except Exception:  # noqa: BLE001
        return ""


def caption(t: dict, num: str) -> str:
    """«Таблица 5.4.1 — Выбросы загрязняющих веществ, ПК 1 (том 6.1), период реконструкции, год в томе не указан —
    по табл. 3.4 тома [файл, стр. 30–32]»."""
    tok = _vol_tok(t["file"])
    if str(t.get("pk", "")).isdigit():
        pkv = f"ПК {t['pk']}" + (f" (том {tok})" if tok else "")
    else:                       # том без пусковых комплексов (раздел 8 «ООС» зданий): ключ «@8.1»
        pkv = f"том {tok}" if tok else t["file"]
    if t["kind"] == "emis":
        what = "Выбросы загрязняющих веществ"
        per = t["period"]
        yr = f", {t['year']} г." if t.get("year") else ", год в таблице тома не указан"
    elif t["kind"] == "fee":
        what = "Плата за размещение отходов"
        per = {PER_C: "период строительства (реконструкции)", PER_O: "период эксплуатации"}.get(
            t["period_key"], "период в томе не указан")
        yr = ""
    else:
        what = "Отходы"
        per = {PER_C: "период строительства (реконструкции)", PER_O: "период эксплуатации"}.get(
            t["period_key"], "период в томе не указан")
        yr = ""
    src = f" — по табл. {t['table_no']} тома" if t.get("table_no") else " — по таблице тома"
    return f"Таблица {num} — {what}, {pkv}, {per}{yr}{src} {ref_of(t)}"


def emission_md(t: dict, num: str) -> str:
    """Таблица выбросов тома в markdown: значения — текстом, как в томе (без округления и пересчёта).
    v0.62 (аудит, C-08): и графы тома «Использ. критерий» и «Значение критерия, мг/м³» (раньше программа их читала, но в
    таблицу не выводила); критерий или его значение в томе не прочитаны — прочерк."""
    out = [caption(t, num), "",
           "| Код | Наименование вещества | Использ. критерий | Значение критерия, мг/м³ | Класс опасности | Выброс, г/с | "
           "Выброс, т/год |",
           "| --- | --- | --- | --- | --- | --- | --- |"]
    multi = len(t["blocks"]) > 1 or any(b["kind"] == ue.KIND_TOTAL for b in t["blocks"])
    for b in t["blocks"]:
        if multi and b["head"] and not (t.get("year") and b["head"].startswith(t["year"])):
            out.append(f"|  | {_cell(b['head'])} |  |  |  |  |  |")
        for r in b["rows"]:
            out.append(f"| {r['code']} | {_cell(r['name'])} | {_cell(r.get('criterion') or '-')} | "
                       f"{_cell(_crit_value_text(r))} | {_cell(r.get('class') or '')} | "
                       f"{_cell(r.get('g_s_text') or '-')} | {_cell(r.get('t_year_text') or '')} |")
        tot = b.get("total")
        if tot:
            out.append(f"|  | Всего веществ: {tot.get('n')} |  |  |  | {_cell(tot.get('g_s') or '-')} | "
                       f"{_cell(tot.get('t_year') or '')} |")
    return "\n".join(out)


def _crit_value_text(r: dict) -> str:
    """v0.62 (аудит, C-08): значение критерия — текстом, как в томе («0,20000», «50»); разбор прежней версии (без текста)
    — из числа; не прочитано — прочерк."""
    t = str(r.get("criterion_value_text") or "").strip()
    if t:
        return t
    v = r.get("criterion_value")
    if isinstance(v, (int, float)):
        return ue._num_text(format(v, "f").rstrip("0").rstrip(".") or "0") if v == v else "-"
    return "-"


def waste_md(t: dict, num: str) -> str:
    """Таблица отходов тома в markdown: строки и итоги — как в томе, на своих местах."""
    units = [{"м3": "м³"}.get(u, u) for u in (t.get("units") or ["количество"])]
    out = [caption(t, num), "",
           "| № п.п. | Наименование отхода | Код по ФККО | Класс опасности | "
           + " | ".join(f"Количество, {u}" if u != "количество" else "Количество" for u in units) + " |",
           "| " + " | ".join(["---"] * (4 + len(units))) + " |"]
    for it in t["items"]:
        vals = list(it["vals"]) + [""] * (len(units) - len(it["vals"]))
        if it["type"] == "row":
            out.append(f"| {it['no']} | {_cell(it['name'])} | {it.get('code') or ''} | {it.get('class') or ''} | "
                       + " | ".join(_cell(v) for v in vals[:len(units)]) + " |")
        else:
            out.append(f"|  | {_cell(it['label'])} |  |  | " + " | ".join(_cell(v) for v in vals[:len(units)]) + " |")
    return "\n".join(out)


def fee_md(t: dict, num: str, *, source_details=True) -> str:
    """Таблица платы за размещение отходов тома (v0.58): строки-разделы, строки и итоги — как в томе, на своих местах;
    числа — текстом, как в томе (программа плату не пересчитывает)."""
    from .fee_source import description
    if t.get("fee_source") and t.get("fee_parse_issue"):
        return (f"◈ ПРОВЕРИТЬ: плата за отходы, табл. {t.get('table_no') or '—'} {ref_of(t)}. "
                f"Графы не перенесены. {t['fee_parse_issue'].removeprefix('проверить: ').capitalize()}.")
    out = []
    if source_details and (info := description(t)):
        out.append(info)
    review = t.get("fee_review") or {}
    for issue in review.get("issues", []):
        if issue["kind"] == "no_total" and t.get("fee_parse_issue"):
            continue
        where = f", стр. {issue['page']}" if issue.get("page") and not t.get("address_issue") else ""
        src = f"табл. {t['table_no']}" if t.get("table_no") else "таблица платы"
        out.append(f"◈ ПРОВЕРИТЬ: плата за отходы, {src} [{t['file']}{where}], {issue['message']}.")
    if out:
        out.append("")
    out.extend([caption(t, num), "",
           "| № п.п. | Наименование отходов | Класс опасности | Количество, т/период | Ставка платы, руб./т | "
           "Доп. коэффициент | Плата, руб./период |",
           "| --- | --- | --- | --- | --- | --- | --- |"])
    for it in t["items"]:
        if it["type"] == "section":
            out.append(f"|  | {_cell(it['text'])} |  |  |  |  |  |")
        elif it["type"] == "row":
            vals = list(it["vals"]) + [""] * (4 - len(it["vals"]))
            out.append(f"| {it['no']} | {_cell(it['name'])} | {it.get('class') or ''} | "
                       + " | ".join(_cell(v) for v in vals[:4]) + " |")
        else:
            out.append(f"|  | {_cell(it['label'])} |  |  |  |  | {_cell(it.get('value') or '')} |")
    return "\n".join(out)


def table_md(t: dict, num: str) -> str:
    if t["kind"] == "fee":
        return fee_md(t, num)
    return emission_md(t, num) if t["kind"] == "emis" else waste_md(t, num)


# ───────────── v0.62 (аудит, C-04): полнота разобранной таблицы отходов / платы ─────────────
# На примере все 9 таблиц разобраны верно, но на той же табл. 5.10 с другой вёрсткой разбор терял строки и писал «сверено»:
# наименование на 14 строк (предел был 12) — 4 строки из 10 и «сверено: строк 4, итоги тома = сумме строк»; таблица без
# «Итого» и последняя строка с «менее 0,01» или наименованием в кавычках — 9 из 10, «сверено по номерам строк»; первая
# строка в кавычках — № 2–10, «сверено»; плата с длинным наименованием — 4 строки из 8 и «итогов в томе нет», хотя итог
# 126550,92 в томе есть. Теперь: наименование до 30 строк и с кавычки; строка с номером и наименованием, но без значений,
# — «не разобрана»; нумерация — от 1; таблица, закрытая по тексту без общего итога, и таблица без итогов — «проверить».
_W_NAME_START_RX = re.compile(r"[А-ЯЁA-Z(«\"„“]")
_W_NAME_MAX_LINES = 30
NO_TOTALS_WORDS = "итогов в томе нет — полноту таблицы программа проверить не может"


def _w_dropped_only(t: dict) -> None:
    """Номера «не разобранных» строк — только те, которых нет среди разобранных (номер класса или листа перед «Итого…»
    тоже похож на начало строки: такой номер уже есть в таблице — не потеря)."""
    got = {str(it.get("no")) for it in t.get("items") or [] if it.get("type") == "row"}
    d = [x for x in dict.fromkeys(t.get("dropped") or []) if x not in got]
    if d:
        t["dropped"] = d
    else:
        t.pop("dropped", None)


def _completeness_problem(t: dict, rows: list[dict], nos: list[int]) -> str:
    """Причина «проверить», если таблица тома разобрана не полностью: строка с номером и наименованием без значений,
    нумерация не с 1, таблица закрыта по обычному тексту после частичных итогов (общего «Итого:» нет). «» — нет."""
    if t.get("dropped"):
        d = t["dropped"]
        return (f"проверить: строка тома № {', '.join(d[:5])} не разобрана — наименование прочитано, значения нет "
                f"(в графе не число или наименование длиннее {_W_NAME_MAX_LINES} строк); таблица прочитана не полностью")
    if nos and nos[0] != 1:
        return (f"проверить: таблица тома разобрана не с первой строки (первая разобранная — № {nos[0]}); таблица "
                f"прочитана не полностью")
    tots = [it for it in t.get("items") or [] if it.get("type") == "total"]
    if t.get("cut") and "units" in t and tots and not any(not it.get("class") for it in tots):
        # таблица отходов (итоги платы проверяет fee_status) с итогами классов, но без общего «Итого:», закрыта текстом
        return (f"проверить: таблица оборвалась после строки № {rows[-1]['no'] if rows else '—'} — общего итога «Итого:» "
                f"нет; таблица прочитана не полностью")
    return ""
