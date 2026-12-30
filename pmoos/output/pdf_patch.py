# -*- coding: utf-8 -*-
"""Правки ПОВЕРХ оригинального PDF тома (v0.55, вердикт dex-дебата 15.09.2026, п. 2b).

Том ООС приходит как PDF с рамками и штампами ГОСТ; конверсия в docx без
оформления — только рабочая копия. Чтобы форма листа не нарушалась, правки
кладутся прямо в копию PDF:
  * найденное «было» — жёлтая подсветка + выноска (sticky note) с текстом
    «стало» и номером замечания + закладка «★ ПРАВКА №N» (как делал
    эксперт-человек в эталонной сессии);
  * текстовый слой у таких PDF битый (+0x1D6), поэтому слова берутся через
    get_text("words") и декодируются (docx_writer.decode_garbled); поиск —
    по нормализованным словам со скользящим окном.
Замены текста внутри PDF (redact + insert) — отдельный шаг, здесь не делается:
форма важнее, а результат виден в аннотациях и в «Перечне изменений».
"""
from __future__ import annotations

import re
from pathlib import Path

from .docx_writer import clip_phrases as _clip_phrases, decode_garbled, dedup_reasons as _dedup_reasons
from .docx_writer import NO_PLACE_TEXT
from ..quote_values import difference, excerpt_difference, separate_units

_WORD_RX = re.compile(r"[а-яёa-z0-9]+")


def _norm_tokens(s: str) -> list[str]:
    s = separate_units(s or "").lower().replace("ё", "е").replace("­", "")
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"(?<=[мm])(?:\^([23])|([²³]))", lambda m: m[1] or ("2" if m[2]=="²" else "3"), s)
    s = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?!\d))", "", s)
    s = re.sub(r"(?<=°)с\b", "c", s)
    return _WORD_RX.findall(s)


class _PageWords(list):
    """Рядом с поисковыми словами сохраняем исходное написание и отдельные знаки."""
    def __init__(self):
        super().__init__()
        self.raw = []


def _page_tokens(page) -> list[tuple[list[str], tuple[float, float, float, float]]]:
    """[(токены слова, bbox)] в порядке чтения; слово декодировано."""
    out = _PageWords()
    for w in page.get_text("words"):
        x0, y0, x1, y1, text = w[0], w[1], w[2], w[3], w[4]
        word = decode_garbled(text)
        out.raw.append(word)
        out.append((_norm_tokens(word), (x0, y0, x1, y1)))
    return out


def _number_conflict(words, used, was):
    if not used or not hasattr(words, "raw"):
        return ""
    lo, hi = min(used), max(used)+1
    raw = words.raw
    left = " ".join(raw[max(0, lo-4):lo])
    middle = " ".join(raw[lo:hi])
    right = " ".join(raw[hi:hi+4])
    full = left + " " + middle + " " + right
    return difference(was, full, len(left)+1, len(left)+1+len(middle))


def _quote_rects(words, used, was):
    """Включить знаки, которые PDF хранит отдельными словами без букв и цифр."""
    lo, hi = min(used), max(used)
    if hasattr(words, "raw"):
        raw = words.raw
        # Знак и единица на краях уже проверены в _number_conflict.
        if re.match(r"\s*[<>=≤≥±∓+≈~−–—\-\u00ad]", was):
            while lo and re.fullmatch(r"[<>=≤≥±∓+≈~−–—/\-\u00ad]+", raw[lo-1]):
                lo -= 1
        if re.search(r"[%‰‱°]\s*[.;,]?\s*$", was) and hi+1 < len(raw):
            if re.fullmatch(r"[%‰‱°][.;,]?", raw[hi+1]):
                hi += 1
    return [words[i][1] for i in range(lo, hi+1)]


def page_tokens_cache(doc) -> list[list[tuple[list[str], tuple[float, float, float, float]]]]:
    """Слова всех страниц один раз (408 страниц ≈ 40 с; поиск 75 цитат
    по готовому кэшу — секунды)."""
    return [_page_tokens(doc[i]) for i in range(doc.page_count)]


def find_quote(doc, was: str, *, max_miss: float = 0.10, pages: list[int] | None = None,
               cache: list | None = None):
    """Где в PDF встречается цитата «было»: (номер страницы 0-based, [bbox…], доля совпадений).
    Предпочитается ТОЧНОЕ совпадение; при нескольких неточных — лучшее."""
    exact, best = _scan_quote(doc, was, max_miss=max_miss, pages=pages, cache=cache, first_only=True)
    if exact:
        return exact[0][:3]
    return best[:3] if best else None


def find_quote_all(doc, was: str, *, max_miss: float = 0.10, pages: list[int] | None = None,
                   cache: list | None = None) -> list[tuple]:
    """ВСЕ точные вхождения цитаты (без перекрытий) — Т8, A11: одна и та же фраза «было» стоит в томе в
    нескольких местах (6.1 №7: п. 1 и п. 2.1.4). Точных нет — [лучшее неточное] или [].
    Элемент: (pno, [bbox…], score, before_tokens, after_tokens) — слова вокруг места для выбора нужного."""
    exact, best = _scan_quote(doc, was, max_miss=max_miss, pages=pages, cache=cache, first_only=False)
    return exact or ([best] if best else [])


def _scan_quote(doc, was: str, *, max_miss: float = 0.10, pages: list[int] | None = None,
                cache: list | None = None, first_only: bool = True, conflicts=None, min_tokens=3):
    """→ (точные вхождения, лучшее неточное); вхождение — (pno, [bbox…], score, before, after)."""
    q = _norm_tokens(was)
    if len(q) < min_tokens:
        return [], None
    q_digits = {t for t in q if t.isdigit()}
    rng = list(pages) if pages is not None else list(range(doc.page_count))
    flats: dict[int, tuple[list, list]] = {}

    def _flat(pno: int):
        if pno not in flats:
            # У старого кэша из одних слов нет знаков величин. Если передан
            # сам PDF, восстанавливаем исходное написание со страницы.
            # Отдельный поиск по готовым токенам доступен и без документа.
            words = cache[pno] if cache is not None else None
            if words is None or (not hasattr(words, "raw") and hasattr(doc, "load_page")):
                words = _page_tokens(doc[pno])
            fl: list[tuple[str, int]] = []
            for wi, (toks, _) in enumerate(words):
                for t in toks:
                    fl.append((t, wi))
            flats[pno] = (words, fl)
        return flats[pno]

    n = len(q)

    def _match_at(flat: list, start: int) -> tuple[int, set[int], set[str], int, int]:
        """Сопоставить цитату с токенами страницы от позиции start.
        Слово, разорванное переносом («представле» + «ны»), склеивается;
        допускается пропуск одного токена цитаты. → (совпало, индексы слов, токены, пропуски, конец)."""
        matched, qi, k, gaps = 0, 0, start, 0
        used: set[int] = set()
        seen: set[str] = set()
        limit = min(len(flat), start + n + 3)
        while qi < n and k < limit:
            t, wi = flat[k]
            qt = q[qi]
            if t == qt:
                matched += 1; used.add(wi); seen.add(t); qi += 1; k += 1
            elif k + 1 < len(flat) and qt.startswith(t) and t + flat[k + 1][0] == qt:
                matched += 1; used.add(wi); used.add(flat[k + 1][1]); seen.add(qt); qi += 1; k += 2
            elif qi + 1 < n and t == q[qi + 1]:
                matched += 1; used.add(wi); seen.add(t); qi += 2; k += 1; gaps += 1
            elif t and qt.startswith(t) and k + 2 < len(flat) and t + flat[k + 1][0] + flat[k + 2][0] == qt:
                matched += 1; used.update((wi, flat[k + 1][1], flat[k + 2][1])); seen.add(qt); qi += 1; k += 3
            else:
                k += 1; gaps += 1
                if k - start > n + 3:
                    break
        return matched, used, seen, gaps, k

    def _around(pno: int, flat: list, start: int, end: int) -> tuple[list[str], list[str]]:
        """Слова до и после места (по 25; в начале страницы — с конца предыдущей)."""
        before = [t for t, _ in flat[max(0, start - 25): start]]
        if len(before) < 25 and pno > 0 and (pno - 1) in rng:
            prev = _flat(pno - 1)[1]
            before = [t for t, _ in prev[-(25 - len(before)):]] + before
        after = [t for t, _ in flat[end: end + 25]]
        return before, after

    # 1) ТОЧНОЕ совпадение (с учётом переносов) — приоритет: иначе похожая
    #    фраза с другими номерами таблиц на соседней странице выигрывала
    best = None
    exact: list[tuple] = []
    for pno in rng:
        words, flat = _flat(pno)
        if len(flat) < n * 0.7:
            continue
        start = 0
        stop = max(1, len(flat) - int(n * 0.7))
        while start < stop:
            if flat[start][0] != q[0] and not q[0].startswith(flat[start][0]):
                start += 1
                continue
            matched, used, seen, gaps, end = _match_at(flat, start)
            if matched >= n * (1-max_miss) and gaps <= 2:
                reason = _number_conflict(words, used, was)
                if reason:
                    if conflicts is not None and not conflicts:
                        conflicts.append(reason)
                    start += 1
                    continue
            if matched == n and gaps == 0:
                b_, a_ = _around(pno, flat, start, end)
                exact.append((pno, _quote_rects(words, used, was), 1.0, b_, a_))
                if first_only:
                    return exact, best
                start = max(end, start + 1)          # следующее вхождение — без перекрытия
                continue
            score = matched / n
            if gaps <= 2 and score >= 1 - max_miss and q_digits <= seen and (best is None or score > best[2]):
                b_, a_ = _around(pno, flat, start, end)
                best = (pno, [words[i][1] for i in sorted(used)], min(.99, round(score - 0.01 * gaps, 2)), b_, a_)
            start += 1
    # 2) точного нет — лучшее неточное, у которого совпали ВСЕ числа цитаты
    return exact, best


_LOC_PAGE_RX = re.compile(r"(?:стр\.?|(?<![А-Яа-яЁёA-Za-z])с\.)\s*(\d{1,4})", re.I)   # v0.62 (A-11): и «с. 29»
_LOC_TABLE_RX = re.compile(r"табл(?:ица|ицу|ице|ицы|\.)?\s*№?\s*(\d+(?:\.\d+)+|\d+)", re.I)
_LOC_ITEM_RX = re.compile(r"(?:п\.|пункт[а-я]*|раздел[а-я]*|подраздел[а-я]*)\s*(\d+(?:\.\d+){0,4})", re.I)


def page_lines(doc) -> list[list[tuple[str, tuple[float, float, float, float]]]]:
    """Строки всех страниц: [(декодированный текст строки, bbox)] — для поиска
    заголовков пунктов и таблиц (правки-ДОБАВЛЕНИЯ без «было»)."""
    out = []
    for i in range(doc.page_count):
        rows: dict[tuple[int, int], list] = {}
        for w in doc[i].get_text("words"):
            rows.setdefault((w[5], w[6]), []).append(w)
        lines = []
        for key in sorted(rows):
            ws = sorted(rows[key], key=lambda w: w[0])
            text = decode_garbled(" ".join(w[4] for w in ws)).strip()
            if text:
                lines.append((text, (min(w[0] for w in ws), min(w[1] for w in ws),
                                     max(w[2] for w in ws), max(w[3] for w in ws))))
        out.append(lines)
    return out


_LOC_APP_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])приложени[а-яё]{0,3}\s*(?:№\s*)?(\d+(?:\.\d+)*|[АБВГДЕЖИКЛМНПРСТУФХЦШЩЭЮЯ](?:\.\d+)*)"
                         r"(?![А-Яа-яЁёA-Za-z0-9])", re.I)


def _table_in_item(loc: str, label: str, hs: list, lines: list, toc_pages: set) -> tuple[tuple, str]:
    """v0.62 (A-08): из нескольких таблиц с одним номером — та, что стоит в пункте, названном в «где править» последним
    перед таблицей («п. 5.1, п. 5.2, п. 5.3, Таблица 5.11» → в п. 5.3): первая таблица не раньше заголовка пункта и до
    следующего заголовка того же уровня. → (место, пояснение)."""
    num_t = label.split(" ", 1)[1]
    i_t = loc.lower().find("табл")
    items = [m.group(1).rstrip(".") for m in _LOC_ITEM_RX.finditer(loc[:i_t] if i_t >= 0 else loc) if "." in m.group(1)]
    if items:
        it = items[-1]
        rx_i = re.compile(r"^\s*" + re.escape(it) + r"\.?\s+[А-ЯЁA-Z«\"]")
        start = next((pno for pno, pl in enumerate(lines) if pno not in toc_pages
                      for text, _b in pl if rx_i.search(text) and len(text) >= 12
                      and not re.search(r"(\.{3,}|…)\s*\d*\s*$", text)), None)
        if start is not None:
            lvl = it.count(".")
            nxt_rx = re.compile(r"^\s*(\d+(?:\.\d+){%d})\.?\s+[А-ЯЁA-Z«\"]" % lvl)   # следующий пункт того же уровня
            end = next((pno for pno in range(start + 1, len(lines)) if pno not in toc_pages
                        for text, _b in lines[pno] if (mm := nxt_rx.match(text)) and mm.group(1) != it
                        and len(text) >= 12 and not re.search(r"(\.{3,}|…)\s*\d*\s*$", text)), len(lines))
            inside = [h for h in hs if start <= h[0] <= end]
            if inside:
                return inside[0], f"выбрана в п. {it}"
    return hs[0], f"выбрана первая (стр. {hs[0][0] + 1}), проверьте"


def find_location(doc, location: str, lines: list | None = None):
    """Страница и bbox места правки по полю «где править»: заголовок таблицы →
    заголовок пункта → «стр. N». Строки оглавления (хвост — номер страницы или
    отточие) пропускаются. → (pno, bbox, как нашли) либо None."""
    # v0.62 (A-04): скобка «(«было»: стр. N)» — страница цитаты, а «было» в кавычках — не название места
    loc = re.sub(r"\(«было»:\s*(?:том\s+\d+(?:\.\d+)*,\s*)?", "(", location or "")
    lines = lines if lines is not None else page_lines(doc)
    toc_pages = {pno for pno, pl in enumerate(lines)
                 if sum(1 for t, _ in pl if re.search(r"\.{5,}|…{3,}", t)) >= 6}
    targets: list[tuple[str, re.Pattern]] = []
    for m in _LOC_TABLE_RX.finditer(loc):
        targets.append((f"таблица {m.group(1)}",
                        re.compile(r"^\s*табл(?:ица|\.)\s*№?\s*" + re.escape(m.group(1)) + r"(?!\d|\.\d)", re.I)))
    # номер тома («Том 6.3») и раздела ПД («раздел 6» = ООС) — не номера пунктов внутри тома (приёмка Т7:
    # 6.3 №57 «Том 6.3, раздел 6.3, таблица…» — выноска встала у «6.3 Животный мир»; №71 «раздел 6,
    # пункт «Приложения»» — у главы 6 вместо приложений во всех трёх томах)
    vol_toks = set(re.findall(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)*)", loc, re.I))
    sec_nums = {t.split(".")[0] for t in vol_toks}
    for m in _LOC_ITEM_RX.finditer(loc):
        num = m.group(1).rstrip(".")
        if num in vol_toks:
            continue                      # «раздел 6.3» рядом с «Том 6.3» — это сам том
        if "." not in num and (num in sec_nums or not re.search(r"раздел", m.group(0), re.I)):
            continue                      # «п. 5» слишком общо; «раздел 6» — раздел ПД, а не глава тома
        targets.append((f"п. {num}", re.compile(r"^\s*" + re.escape(num) + r"\.?\s+[А-ЯЁA-Z«\"]")))
    # место, названное в кавычках («Приложения», «Перечень мероприятий…»), — заголовок с таким текстом
    for qn in re.findall(r"[«\"„]([^»\"“]{4,60})[»\"“]", loc):
        if re.search(r"охран\w*\s+окружающ|\bп?мо+с\b|\bоос\b", qn, re.I):
            continue                      # название самого раздела — есть на каждой странице
        targets.append((f"«{qn[:30]}»", re.compile(r"^\s*" + re.escape(qn.strip()) + r"(?![а-яё])", re.I)))
    # v0.62 (A-09): «Приложение 4.2» — заголовок приложения (после пунктов и таблиц: они точнее)
    for m in _LOC_APP_RX.finditer(loc):
        targets.append((f"приложение {m.group(1)}",
                        re.compile(r"^\s*приложение\s*(?:№\s*)?" + re.escape(m.group(1)) + r"\.?(?![\d]|\.\d)", re.I)))

    def _hits(label: str, rx) -> list[tuple[int, tuple]]:
        out_h: list[tuple[int, tuple]] = []
        for pno, pl in enumerate(lines):
            if pno in toc_pages:
                continue
            for text, bbox in pl:
                if not rx.search(text):
                    continue
                if label.startswith("п. ") and (len(text) < 12 or len(re.findall(r"[A-Za-zА-Яа-яЁё]{3,}", text)) < 2):
                    continue              # «5.1 Итого» — ячейка таблицы, а не заголовок пункта
                if re.search(r"(\.{3,}|…)\s*\d*\s*$", text) or re.search(r"\s\d{1,3}\s*$", text):
                    continue              # строка оглавления
                out_h.append((pno, bbox))
                if not label.startswith("таблица "):
                    return out_h          # не таблица — первое место, как раньше
        return out_h
    for label, rx in targets:
        hs = _hits(label, rx)
        if not hs:
            continue
        if len(hs) > 1:
            # v0.62 (A-08): номер таблицы в томе повторяется (6.2: две «Таблицы 5.11» — стр. 78 и 82) — та, что в пункте,
            # названном в «где править» перед таблицей; не определить — первая, но с оговоркой
            pick, why = _table_in_item(loc, label, hs, lines, toc_pages)
            pno, bbox = pick
            return pno, bbox, f"{label} (в томе их {len(hs)} — {why})"
        return hs[0][0], hs[0][1], label
    m = _LOC_PAGE_RX.search(loc)
    if m:
        pno = int(m.group(1)) - 1
        if 0 <= pno < doc.page_count:
            pl = lines[pno]
            return pno, (pl[0][1] if pl else (40.0, 40.0, 60.0, 60.0)), f"стр. {pno + 1}"
    return None


def _merge_line_rects(rects: list) -> list[tuple[float, float, float, float]]:
    """Прямоугольники слов → прямоугольники строк (слова одной строки склеены)."""
    out: list[list[float]] = []
    for r in sorted(rects, key=lambda r: (round(r[1], 0), r[0])):
        if out and abs(out[-1][1] - r[1]) < 3 and r[0] - out[-1][2] < 25:
            out[-1][2] = max(out[-1][2], r[2])
            out[-1][1] = min(out[-1][1], r[1])
            out[-1][3] = max(out[-1][3], r[3])
        else:
            out.append([r[0], r[1], r[2], r[3]])
    return [tuple(x) for x in out]


def _ctx_score(hit: tuple, ctx: dict) -> int:
    """Совпадение слов вокруг места в PDF со словами вокруг окна правки в томе (docx)."""
    if not ctx or len(hit) < 5:
        return 0
    b = set(_norm_tokens(ctx.get("before") or "")[-25:])
    a = set(_norm_tokens(ctx.get("after") or "")[:25])
    return len(b & set(hit[3])) + len(a & set(hit[4]))


def _choose_hits(hits: list[tuple], n_occ: int, contexts: list[dict]) -> list[tuple]:
    """Лишние вхождения различаем только по независимому контексту каждой замены."""
    if not hits or hits[0][2] < 1:
        return []
    if len(hits) == n_occ:
        return hits
    if len(hits) < n_occ or len(contexts) != n_occ:
        return []
    chosen = set()
    for ctx in contexts:
        scores = [_ctx_score(hit, ctx) for hit in hits]
        score = max(scores)
        if score < 2 or scores.count(score) != 1:
            return []
        chosen.add(scores.index(score))
    return [hits[i] for i in sorted(chosen)] if len(chosen) == n_occ else []


def _choose_in_fragments(doc, found, was, fragments, count, contexts, cache, *, require_window=False):
    """По полному окну Word выбрать повтор цитаты, не расширяя подсветку до окна."""
    if not require_window and (len(found) <= count or len(fragments) != count):
        return _choose_hits(found, count, contexts)
    if len(fragments) != count:
        return []
    chosen = set()
    spans = {}
    pages = sorted({h[0] for h in found})
    tokens = _norm_tokens(was)
    for i, fragment in enumerate(fragments):
        indices = list(range(len(found)))
        if require_window or _norm_tokens(fragment) != tokens:
            if fragment not in spans:
                windows, _ = _scan_quote(doc, fragment, max_miss=0, cache=cache, first_only=False,
                                         pages=pages)
                spans[fragment] = [(w[0], set(w[1])) for w in windows]
            if require_window and not spans[fragment]:
                return []
            if spans[fragment]:
                indices = [j for j, hit in enumerate(found)
                           if any(page == hit[0] and rects.issuperset(hit[1])
                                  for page, rects in spans[fragment])]
        ctx = [contexts[i]] if len(contexts) == count else []
        hits = _choose_hits([found[j] for j in indices], 1, ctx)
        if not hits:
            return []
        chosen.add(id(hits[0]))
    return [hit for hit in found if id(hit) in chosen] if len(chosen) == count else []


def _quote_matches(doc, it, was, count, cache):
    """Причина сомнения исключает и запасной выбор по похожему началу «стало»."""
    from .placement_address import IncompleteRange, labelled_places, pages
    address = it.get("edit_location") or ""
    try:
        allowed = pages(address)
        grouped = labelled_places(address, allowed, it, count) if allowed and count > 1 else False
    except IncompleteRange as exc:
        return [], str(exc)
    if it.get("location_mismatch"):
        return [], "место в ответе не соответствует замечанию"
    contexts = it.get("contexts") or []
    found_texts = list(it.get("found_texts") or [])
    for fragment in found_texts:
        if mismatch := excerpt_difference(was, fragment):
            return [], mismatch
    # В томе могли заменить лишь часть абзаца. Сначала ищем именно «Было».
    # Фактический абзац уточняет привязку повторов, а не расширяет подсветку.
    texts = [was] if was else []
    short = bool(was and found_texts and it.get("applied") and len(_norm_tokens(was)) < 3)
    if it.get("applied") and found_texts and not short and found_texts[0] not in texts:
        texts.append(found_texts[0])
    reason = ""
    for q in texts:
        conflicts = []
        # Короткую цитату можно показывать только внутри независимо
        # подтверждённого длинного фрагмента, а не вместо него весь абзац.
        found, best = _scan_quote(doc, q, cache=cache, first_only=False, conflicts=conflicts,
                                  min_tokens=1 if short else 3)
        if not found:
            if conflicts:
                return [], conflicts[0]
            if short:
                return [], "Короткую цитату «Было» не удалось подтвердить в изменённом фрагменте."
            if best and not reason:
                reason = "«Было» в PDF не найдено дословно. Найден только похожий текст, требуется точная цитата"
            continue
        hits = _choose_in_fragments(doc, found, q, found_texts, count, contexts, cache,
                                    require_window=short)
        if not hits:
            candidates = list(dict.fromkeys(str(h[0]+1) for h in found))
            numbers = ", ".join(candidates[:10]) + ("…" if len(candidates) > 10 else "")
            return [], (f"не удалось однозначно выбрать место цитаты. Найдено {len(found)}, "
                        f"ожидалось {count}. Страницы PDF для сверки — {numbers}")
        if allowed and not grouped and {h[0]+1 for h in hits} != allowed:
            return [], "проверьте расхождение найденных страниц PDF с адресом"
        return hits, ""
    return [], reason


def _hit_labels(hits: list[tuple], labels: list[str], contexts: list[dict], pos: list[int] | None = None) -> list[str]:
    """Т9: пункт тома («п. 1», «п. 2.1.4») для каждого места PDF у правки в нескольких местах — по словам вокруг
    места (контекст окна правки в docx, _ctx_score); слова не различают места — по порядку в томе (pos) и в PDF.
    Нет подписей — пустые строки."""
    if not hits or not labels or not any(labels):
        return [""] * len(hits)
    out = [""] * len(hits)
    if contexts and len(contexts) == len(labels):
        pairs = sorted(((_ctx_score(h, contexts[j]), -hi, -j, hi, j) for hi, h in enumerate(hits)
                        for j in range(len(labels))), reverse=True)
        used_h, used_l = set(), set()
        for sc, _a, _b, hi, j in pairs:
            if sc <= 0:
                break
            if hi in used_h or j in used_l:
                continue
            out[hi] = labels[j]
            used_h.add(hi)
            used_l.add(j)
        if len(used_h) == len(hits):
            return out
    if len(hits) == len(labels):
        order = sorted(range(len(labels)), key=lambda j: (pos[j] if pos and j < len(pos) else j))
        return [labels[j] for j in order]
    return out


def _shall_anchor(doc, shall: str, cache: list) -> list[tuple]:
    """Т8, A12: начало «стало» уже стоит в томе ДОСЛОВНО — правка дописывает/уточняет это предложение (6.2 №36:
    «Расчет рассеивания … проводился на высоте 2 м» — на стр. 29 и 35 (строительство и эксплуатация), а выноска
    стояла у заголовка п. 3.1 «Климат» на стр. 25). Берём 14…8 первых слов первой фразы (не меньше 8). Таких мест
    1–3 — выноска у каждого (выбирает эксперт; угадывать по теме ненадёжно); больше — фраза общая, не годится."""
    first = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«])|\n", (shall or "").strip())[0]
    # Повторное соединение токенов теряло знак, десятичную запятую и
    # регистр приставки. Берём префиксы исходной строки по целым словам.
    prefixes = {}
    for i, word in enumerate(re.finditer(r"\S+", first)):
        if i >= 32:  # длинная числовая строка без безопасной границы
            break
        prefix = first[:word.end()]
        size = len(_norm_tokens(prefix))
        if size < 8:
            continue
        # Не укорачивать ориентир ровно перед величиной или внутри неё.
        if re.match(r"\s*[<>=≤≥±+≈~−–—\-\u00ad]*\s*\d", first[word.end():]):
            continue
        if difference(prefix, first, 0, word.end()):
            continue
        for n in (8, 10, 12, 14):
            if size >= n:
                prefixes.setdefault(n, prefix)
        if size >= 14:
            break
    for prefix in reversed(list(dict.fromkeys(prefixes.values()))):
        conflicts = []
        hits, _ = _scan_quote(doc, prefix, max_miss=0, cache=cache, first_only=False, conflicts=conflicts)
        if hits:
            return hits if len(hits) <= 3 else []
        if conflicts:
            return []
    return []


def _append_bookmarks(doc, entries):
    """Добавить переходы верхнего уровня после дерева автора, сохранив действия и вложенность."""
    import fitz
    order = sorted(entries, key=lambda row: (row[2], row[1]))
    if not order:
        return
    kind, ref = doc.xref_get_key(doc.pdf_catalog(), "Outlines")
    if kind == "null":
        doc.set_toc(order)
        return
    if kind != "xref":
        raise ValueError("Не удалось проверить указатель исходных закладок PDF.")
    root = int(ref.split()[0])
    kind, previous = doc.xref_get_key(root, "Last")
    if kind == "null" and doc.xref_get_key(root, "First")[0] == "null":
        doc.set_toc(order)
        return
    if kind != "xref" or doc.xref_get_key(int(previous.split()[0]), "Next")[0] != "null":
        raise ValueError("Не удалось подтвердить последнюю исходную закладку PDF.")
    # Не пересоздаём исходные узлы через get_toc()/set_toc(). Такая пара теряет
    # именованные переходы, масштаб, смещения и может прикрепить приложение к выноске.
    kind, raw_count = doc.xref_get_key(root, "Count")
    total = int(raw_count) if kind == "int" else 0
    for _, title, page in order:
        xref = doc.get_new_xref()
        doc.update_object(xref, f"<< /Parent {ref} /Prev {previous} /Title {fitz.get_pdf_str(title)} "
                                f"/Dest [{doc.page_xref(page-1)} 0 R /Fit] >>")
        doc.xref_set_key(int(previous.split()[0]), "Next", f"{xref} 0 R")
        previous = f"{xref} 0 R"
    doc.xref_set_key(root, "Last", previous)
    doc.xref_set_key(root, "Count", str(total + len(order)))


def annotate_pdf(src_pdf: str | Path, items: list[dict], out_pdf: str | Path) -> dict:
    """items: [{number, edit_was, edit_shall, edit_location, warn?, location_mismatch?, place_unreliable?, place_why?,
    occurrences?, contexts?}] → копия PDF с подсветкой/выносками/закладками. Возвращает отчёт по каждому пункту."""
    import fitz  # PyMuPDF
    from .docx_writer import _stamp_text
    from .pdf_notes import NoteLayout
    layout = NoteLayout()
    without_icons: dict[int, list[int]] = {}
    src_pdf, out_pdf = Path(src_pdf), Path(out_pdf)
    doc = fitz.open(str(src_pdf))
    report: list[dict] = []
    toc = []
    placed = at_heading = 0
    lines = None
    loose: list[tuple] = []
    try:
        cache = page_tokens_cache(doc)
        for index, it in enumerate(items):
            num = str(it.get("number", "?"))
            if not str(it.get("edit_location") or "").strip():
                # v0.62 (A-13): пустой адрес — одними словами во всех документах (было «ГДЕ: —»)
                it = dict(it, edit_location=NO_PLACE_TEXT)
            was = (it.get("edit_was") or "").strip()
            shall = (it.get("edit_shall") or "").strip()
            if not shall:
                report.append({"number": num, "status": "пропуск", "note": "нет текста «стало»"})
                continue
            # статус финал-проверки уже начинается с «⚠» («⚠ заменено — проверить числа…»), а выноска сама пишет
            # «⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ:» — без второго значка (Т8, проверка R7: «…ВНЕСЕНИЕМ: ⚠ заменено…»)
            warn = re.sub(r"^\s*⚠\s*", "", str(it.get("warn") or ""))
            # v0.58, Т13в, п.1: все причины ручной строки (их стало больше) — без повторов и до 1200 знаков
            warn = _clip_phrases(_dedup_reasons(warn), 1200)
            # Т8, Б-Т8-5: в тексте выноски «стало» — с пометками у неподтверждённых значений («[⚠ нет в источниках]»,
            # «[⚠ число не подтверждено]»); место ищется по чистому «стало»
            shall_show = (it.get("edit_shall_marked") or "").strip() or shall
            # v0.59, п.2/п.3: правка внесена по решению эксперта («Проверено — внести») — в шапке выноски
            # «⚠ ПРОВЕРИТЬ»; значения, подставленные программой вместо заглушек ИИ, — отдельной строкой «◈»
            forced_ = bool(it.get("forced"))
            # v0.59b, Т14а, п.4 (№11/№36): «стало» совпало с томом после подстановки значений программой — правка ИИ
            # пустая, в том ничего не вносится; выноска у места «было» говорит об этом прямо
            not_composed = bool(it.get("not_composed"))
            # v0.59c, Т14в, п.5д: отметка «Проверено — внести» стояла, а внести не удалось (force_failed) — ЕДИНАЯ шапка
            # «— ОТМЕЧЕНО «ВНЕСТИ», НЕ ВНЕСЕНА: <почему>» у выноски в любом месте (у пункта, у похожего текста, в сводке
            # на стр. 1); раньше у №27 стояло «НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ», у №55 — шапки не было
            ff_head = ""
            if it.get("force_failed") and not forced_ and not not_composed:
                ff_why = re.sub(r"^\s*отмечено\s+«внести»,\s*но\s+", "", warn, flags=re.I).split(";")[0].strip()
                ff_head = " — ОТМЕЧЕНО «ВНЕСТИ», НЕ ВНЕСЕНА" + (f": {_clip_phrases(ff_why, 200)}" if ff_why else "")
            fhead = (" — ⚠ ПРАВКА НЕ СОСТАВЛЕНА" if not_composed else
                     " — ВНЕСЕНА ПО РЕШЕНИЮ ЭКСПЕРТА, ⚠ ПРОВЕРИТЬ" if forced_ else ff_head)
            # проверка R-apply: правка по решению эксперта УЖЕ внесена в рабочую копию — «перед внесением» ей не подходит
            wpref = ("⚠ ПРАВКА НЕ СОСТАВЛЕНА: " if not_composed else
                     "⚠ ПРОВЕРИТЬ ВНЕСЁННОЕ: " if forced_ else "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: ")
            if not_composed:
                forced_ = "not_composed"               # в сводке на стр. 1 — своя шапка (см. ниже)
            fx = (f"◈ ПОДСТАВЛЕНО ПРОГРАММОЙ (проверить): {_clip_phrases(str(it.get('filled_note')), 600)}\n"
                  if str(it.get("filled_note") or "").strip() else "")
            n_occ = max(1, int(it.get("occurrences") or 1))
            applied = bool(it.get("applied"))
            hits, problem = ([], "") if it.get("place_unreliable") else _quote_matches(doc, it, was, n_occ, cache)
            if it.get("place_unreliable") or problem:
                # Т8, A12: программа сама сочла место не по теме замечания — выноска не к случайному совпадению
                # (6.x №71: у «Списка сокращений» на стр. 13), а в сводку на первой странице. Своя причина (place_why) —
                # у «стало» со штампом листа: там место не «не по теме», а текст правки надо очистить (проверка R3)
                why = problem or str(it.get("place_why") or "") or "место правки в томе не подтверждено (не по теме замечания)"
                if applied and not forced_:
                    why += ". Изменена рабочая копия Word. Проверьте её по оригиналу"
                loose.append((index, num, it.get("edit_location") or "—", was, shall_show,
                              why + (f"; ⚠ {_clip_phrases(warn, 1000)}" if warn else "") + (f"; {fx.strip()}" if fx else ""),
                              forced_, ff_head))
                report.append({"number": num, "status": "сводка на стр. 1", "page": 1,
                               "reason": why, "note": f"{why} — см. сводку на первой странице"})
                continue
            if not hits:
                # ДОБАВЛЕНИЕ без «было» либо цитата не найдена: выноска у того же текста тома, с которого
                # начинается «стало» (Т8, A12), иначе у заголовка пункта/таблицы из «где править»; нет и его —
                # в сводку на 1-й странице (тестировщик №3: в PDF попадало 28 правок из 91)
                why = "цитата «было» в PDF не найдена" if was else "добавление (без «было»)"
                nf_ = "в PDF не найдено дословно" if applied else "не найдено дословно"
                if applied:
                    why += " (в рабочую копию docx правка внесена)"
                if it.get("location_mismatch"):
                    why += "; место в ответе не соответствует замечанию"
                if lines is None:
                    lines = page_lines(doc)
                # место из ответа не сходится с замечанием — у пункта не ставим
                where = None if it.get("location_mismatch") else \
                    find_location(doc, it.get("edit_location") or "", lines)
                anchors: list[tuple] = []
                # подпись таблицы и название в кавычках из «где править» точнее; «п. N» и «стр. N» из ответа ИИ —
                # нет (6.2 №36: «пункт 3.1 (описание расчётов)» — это «Климат»): сначала похожий текст тома
                if not (where and (where[2].startswith("таблица") or where[2].startswith("«"))) \
                        and not it.get("location_mismatch") and "|" not in shall and not _stamp_text(shall):
                    anchors = _shall_anchor(doc, shall, cache)
                if anchors and was and len(anchors) > 1:
                    # Нельзя выбирать место по началу «Стало», если отсутствует
                    # указанное «Было», а начало одинаково в разных местах.
                    anchors, where = [], None
                    why += ". Начало «стало» повторяется, выберите место вручную"
                if anchors:
                    pages_a: list[int] = []
                    for a_no, anchor in enumerate(anchors):
                        pno, rects = anchor[0], anchor[1]
                        r0 = fitz.Rect(*rects[0])
                        alt = (f" — МЕСТО {a_no + 1} ИЗ {len(anchors)} (такое начало фразы в томе встречается "
                               f"{len(anchors)} раза — выбрать нужное)") if len(anchors) > 1 else ""
                        visible = layout.add(
                            doc[pno], r0,
                            f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num} — У ПОХОЖЕГО ТЕКСТА ТОМА (начало «стало» дословно совпадает "
                            + ("с этим местом; в рабочую копию docx правка внесена, место в PDF найдено по похожему "
                               "тексту)" if applied else "с этим местом; место не подтверждено программой)")
                            + f"{alt}{fhead}\n"
                            + (f"{wpref}{warn}\n" if warn else "") + fx
                            + f"ГДЕ: похожий текст на стр. {pno + 1} PDF\nАДРЕС ИЗ ОТВЕТА: {it['edit_location']}\n"
                            + (f"БЫЛО ({nf_}): {_cut_note(was, NOTE_WAS_MAX, applied)}\n" if was else "")
                            + f"СТАЛО / ДОБАВИТЬ: {_cut_note(shall_show, NOTE_SHALL_MAX, applied)}",
                            icon="Insert", number=num, index=index)
                        if not visible:
                            without_icons.setdefault(index, []).append(a_no + 1)
                        toc.append([1, f"☆ ПРАВКА №{num} (у похожего текста"
                                    + (f", {a_no + 1}/{len(anchors)}" if len(anchors) > 1 else "")
                                    + f") — стр. {pno + 1}" + ("" if visible else " · см. перечень"), pno + 1])
                        pages_a.append(pno + 1)
                    at_heading += 1
                    row = {"number": num, "status": "выноска у похожего текста", "page": pages_a[0], "reason": why,
                           "note": f"{why}; начало «стало» совпадает с текстом тома — выноска там, стр. "
                                   + ", ".join(map(str, pages_a))}
                    if len(pages_a) > 1:
                        row["pages"] = pages_a
                    report.append(row)
                    continue
                if where:
                    pno, bbox, label = where
                    r0 = fitz.Rect(*bbox)
                    head_ = (f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num} — ВНЕСЕНА В РАБОЧУЮ КОПИЮ (docx), МЕСТО В PDF — У ПУНКТА{fhead}\n"
                             if applied else
                             f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num}{ff_head}\n" if ff_head else      # v0.59c, Т14в, п.5д
                             f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num} — НЕ ПОДТВЕРЖДЕНА ПРОГРАММОЙ\n" if warn
                             else f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num} — РАЗМЕСТИТЬ В ЭТОМ ПУНКТЕ\n")
                    visible = layout.add(
                        doc[pno], r0,
                        head_ + (f"{wpref}{warn}\n" if warn else "") + fx
                        +
                        f"ГДЕ: {label}, стр. {pno + 1} PDF\nАДРЕС ИЗ ОТВЕТА: {it['edit_location']}\n"
                        + (f"БЫЛО ({nf_}): {_cut_note(was, NOTE_WAS_MAX, applied)}\n" if was else "")
                        + f"СТАЛО / ДОБАВИТЬ: {_cut_note(shall_show, NOTE_SHALL_MAX, applied)}",
                        icon="Insert", number=num, index=index)
                    if not visible:
                        without_icons.setdefault(index, []).append(1)
                    toc.append([1, f"☆ ПРАВКА №{num} ({label}) — стр. {pno + 1}"
                                + ("" if visible else " · см. перечень"), pno + 1])
                    at_heading += 1
                    report.append({"number": num, "status": "выноска у пункта", "page": pno + 1, "reason": why,
                                   "note": f"{why}; выноска у «{label}», стр. {pno + 1}",
                                   "label": label})              # v0.62 (A-08): у чего именно выноска
                else:
                    loose.append((index, num, it.get("edit_location") or "—", was, shall_show,
                                  why + (f"; ⚠ {_clip_phrases(warn, 1000)}" if warn else "") + (f"; {fx.strip()}" if fx else ""),
                                  forced_, ff_head))
                    report.append({"number": num, "status": "сводка на стр. 1", "page": 1, "reason": why,
                                   "note": f"{why}; место в PDF не определено — см. сводку на первой странице"})
                continue
            pages_: list[int] = []
            labs = _hit_labels(hits, list(it.get("place_labels") or []), it.get("contexts") or [], it.get("place_pos"))
            places_: list[dict] = []
            for h_no, hit in enumerate(hits):
                pno, rects = hit[0], hit[1]
                page = doc[pno]
                try:
                    # одна подсветка на правку: слова склеены в строки (тестировщик №4:
                    # ~1370 отдельных подсветок «по слову» в трёх томах)
                    quads = [fitz.Rect(*r).quad for r in _merge_line_rects(rects)]
                    a = page.add_highlight_annot(quads=quads)
                    a.set_info(title=f"STR.RAG №{num}")
                    a.update()
                except Exception as exc:
                    raise ValueError(f"Не удалось выделить цитату №{num} на странице PDF {pno+1}.") from exc
                multi = (f" — МЕСТО {h_no + 1} ИЗ {len(hits)} (та же фраза стоит в томе в нескольких местах — "
                         f"правка во всех)") if len(hits) > 1 else ""
                # В «ГДЕ» только текущая страница. Введённую строку сохраняем отдельно.
                lab = labs[h_no] if h_no < len(labs) else ""
                r0 = fitz.Rect(*rects[0])
                address = (lab + ", " if lab else "") + f"стр. {pno + 1} PDF"
                visible = layout.add(page, r0,
                                           f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num}{multi}{fhead}\n"
                                           + (f"{wpref}{warn}\n" if warn else "") + fx
                                           +
                                           f"ГДЕ: {address}\n"
                                           + (f"ЭТО МЕСТО: {lab}, стр. {pno + 1} (место {h_no + 1} из {len(hits)})\n"
                                              if len(hits) > 1 and lab else "")
                                           + f"АДРЕС ИЗ ОТВЕТА: {it['edit_location']}\n"
                                           + f"БЫЛО: {_cut_note(was, NOTE_WAS_MAX, applied)}\n"
                                           + f"СТАЛО: {_cut_note(shall_show, NOTE_SHALL_MAX, applied)}",
                                           icon="Comment", number=num, index=index, highlight=a)
                if not visible:
                    without_icons.setdefault(index, []).append(h_no + 1)
                toc.append([1, f"★ ПРАВКА №{num}" + (f" ({h_no + 1}/{len(hits)}" + (f", {lab}" if lab else "") + ")"
                                                     if len(hits) > 1 else "")
                            + f" — стр. {pno + 1}" + ("" if visible else " · текст в подсветке"), pno + 1])
                pages_.append(pno + 1)
                places_.append({"label": lab, "page": pno + 1})
            placed += 1
            row = {"number": num, "status": "аннотация", "page": pages_[0], "score": hits[0][2],
                   "note": f"подсветка «было» + выноска со «стало», стр. {', '.join(map(str, pages_))}"}
            if len(pages_) > 1 or n_occ > 1:
                row["pages"] = pages_
                if any(p_["label"] for p_ in places_):
                    row["places"] = places_
                    row["note"] = "подсветка «было» + выноска со «стало»: " + "; ".join(
                        (f"{p_['label']} — " if p_["label"] else "") + f"стр. {p_['page']}" for p_ in places_)
                if len(pages_) < n_occ:
                    row["note"] += f"; в PDF найдено мест: {len(pages_)} из {n_occ}"
            report.append(row)
        # сводка правок без определённого места — выноски столбиком на 1-й странице
        for index, num, loc, was, shall, why_l, forced_l, ffh_l in loose:
            # Т9 (приёмка: у 6 сводных выносок не было «⚠ ПРОВЕРИТЬ», у №71 — даже значка «⚠»): место в PDF не найдено —
            # правку эксперт проверяет всегда; причина — после литерала, без второго «⚠»
            why_s = re.sub(r"^\s*⚠\s*", "", why_l)
            nc_l = forced_l == "not_composed"          # v0.59b, Т14а, п.4: пустая правка ИИ после подстановки
            visible = layout.add(
                doc[0], None,
                f"ПРАВКА ПО ЗАМЕЧАНИЮ №{num}{ffh_l} — МЕСТО ОПРЕДЕЛИТЬ ВРУЧНУЮ"   # v0.59c, п.5д: та же шапка force_failed
                # проверка R-apply: правка по решению эксперта уже в рабочей копии — в PDF лишь не нашлось места
                + (" (⚠ ПРАВКА НЕ СОСТАВЛЕНА)" if nc_l else
                   " (В РАБОЧУЮ КОПИЮ ВНЕСЕНА ПО РЕШЕНИЮ ЭКСПЕРТА)" if forced_l else "") + "\n"
                + ("⚠ ПРАВКА НЕ СОСТАВЛЕНА: " if nc_l else
                   "⚠ ПРОВЕРИТЬ ВНЕСЁННОЕ: " if forced_l else "⚠ ПРОВЕРИТЬ ПЕРЕД ВНЕСЕНИЕМ: ")
                + f"{_clip_phrases(_dedup_reasons(why_s), 1200)}\n"
                f"ГДЕ: {loc}\n"
                + (f"БЫЛО: {_cut_note(was, NOTE_WAS_MAX, bool(forced_l) and not nc_l)}\n" if was else "")
                + f"СТАЛО / ДОБАВИТЬ: {_cut_note(shall, NOTE_SHALL_MAX, bool(forced_l) and not nc_l)}",
                icon="Help", number=num, index=index)
            if not visible:
                without_icons.setdefault(index, []).append(1)
        if loose:
            toc.append([1, f"☆ ПРАВКИ БЕЗ МЕСТА ({len(loose)}) — стр. 1", 1])
        for index, marks in layout.marks.items():
            report[index]["preview_marks"] = marks
        for index, places in without_icons.items():
            row = report[index]
            pages = row.get("pages") or [row["page"]]
            row["no_icon_places"] = places
            row["no_icon_pages"] = [pages[i-1] for i in places]
            hint = "Без значка на стр. " + ", ".join(map(str, dict.fromkeys(row["no_icon_pages"])))
            if len(pages) > 1:
                hint += (" (место " if len(places) == 1 else " (места ")
                hint += ", ".join(map(str, places)) + f" из {len(pages)})"
            if row["status"] == "аннотация":
                hint += ". Текст в подсветке и перечне изменений"
            else:
                if row["status"] == "сводка на стр. 1":
                    hint += ". Место правки не определено"
                    toc.append([1, f"☆ №{row['number']} без места · см. перечень изменений", 1])
                elif row.get("label"):
                    hint += ". Ориентир — " + row["label"]
                else:
                    hint += ". Найден только похожий текст"
                hint += ". См. перечень изменений. Причина — " + row["reason"]
            row["note"] = hint
        _append_bookmarks(doc, toc)
        out_pdf.parent.mkdir(parents=True, exist_ok=True)
        doc.save(str(out_pdf), garbage=1, deflate=True)
    finally:
        doc.close()
    return {"output": str(out_pdf), "placed": placed, "at_heading": at_heading, "loose": len(loose),
            "total": len(items), "rows": report, "no_icons": sum(map(len, without_icons.values()))}


# ───────────── v0.62 (аудит, C-02): текст выноски не обрезается молча ─────────────
NOTE_WAS_MAX = 1500        # «было» в выноске (до v0.62 — 400 знаков без пометки)
NOTE_SHALL_MAX = 4000      # «стало» в выноске (до v0.62 — 1300 знаков без пометки)


def _cut_note(t: str, n: int, applied: bool = False) -> str:
    """Текст для выноски PDF не длиннее n знаков; обрезанный — с пометкой, где полный текст. Раньше «было» обрывалось на
    400, «стало» — на 1300 знаках без единого знака об этом: посреди слова и посреди таблицы (Пример: 8 выносок с
    обрезанным «стало», 20 — с обрезанным «было»). applied — правка внесена в рабочую копию (в файле ручных правок её нет)."""
    t = t or ""
    if len(t) <= n:
        return t
    where = "в таблице изменений" if applied else "в файле ручных правок"
    return t[:n].rstrip() + f" … [обрезано — полный текст {where}]"
