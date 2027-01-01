# -*- coding: utf-8 -*-
"""Тома и пусковые комплексы (v0.55 «Пример», 15.09.2026).

Итог проверки на ПРИМЕРЕ (тестировщик по 75 замечаниям): программа путала
том-адресат и пусковой комплекс (ПК) — числа I ПК (82 чел., 7,3 км) уезжали
во все три тома ООС, смежные тома чужого ПК шли в источники, «было» было
пересказом замечания. Здесь — детерминированные помощники:

  * volume_token / pk_of — номер тома из имени файла и индекс ПК (последняя
    компонента номера тома: 6.2 → ПК 2; 5.1.1.1 → ПК 1; 3.4.3 → ПК 3);
  * oos_volumes / target_volumes / ref_volumes — какие тома ООС адресует
    замечание («Том 6.2, п. 3.5.2»; «Раздел 6» без тома → все тома) и какие
    смежные тома названы в «Основании» («Том 3.1.2, лист ТКР.АД-ВР19»);
  * pk_filter — фрагменты чужого ПК убираются (ООС) или уходят в конец;
  * verify_was — контракт «было»: цитата обязана встречаться в томе-адресате
    (нормализация + покрытие 3-граммами ≥ 0.85), иначе «место не подтверждено»;
  * unsupported_requisites — реквизиты (номера лицензий/договоров/писем,
    названия ООО, даты), которых нет во фрагментах, — признак выдумки;
  * passport — паспорт проекта по ПК из реестра показателей (по источникам).
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from .value_units import SCALED_UNITS
from .calc_text import display as calc_display
from ..organization_names import (
    _REQ_FORMS, _REQ_FORM_BEFORE_RX, _REQ_GAP, named_organization, quoted_organizations,
    disputed_mention, legal_identity, same_spelling,
)

VOL_RX = re.compile(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)", re.I)
_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5"}


def volume_token(name: str) -> str:
    """«Раздел ПД №6_ООС_том 6.1.pdf» → '6.1'; «Том 5.1.1.1_717-…-ПОС1.pdf» → '5.1.1.1'."""
    # v0.62 (A-10): общий разборщик (volnum) — и том без точки («…_том 8.pdf» → «8»)
    from .volnum import file_volume_token
    return file_volume_token(str(name))


def pk_of(token: str, project: str | None = None) -> str | None:
    """Пусковой комплекс тома — по его ТИТУЛУ (v0.62, A-10, доработка по проверке: схема ПК проекта pk_scheme — в конце
    файла; проект — явный или текущий, use_project). ПК в титуле не назван или проект неизвестен — None (том не «чужой»
    ни для кого). Последняя цифра номера тома ПК не считается: книги 8.1/8.2 одного объекта — не разные ПК, «том 3.9» —
    не ПК 9."""
    if not token:
        return None
    pr = project or getattr(_PK_TL, "project", None)
    if not pr:
        return None
    try:
        return (pk_scheme(pr).get("volumes") or {}).get(str(token).strip())
    except Exception as e:  # noqa: BLE001
        print(f"[pk] ПК тома {token}: {e}", flush=True)
        return None


def _state_files(project: str) -> dict[str, dict]:
    from ..paths import project_paths
    p = project_paths(project)["index_state"]
    if not p.exists():
        return {}
    try:
        with p.open("rb") as stream:
            return json.load(stream).get("files") or {}
    except Exception:  # noqa: BLE001
        return {}


def duplicate_volumes(project: str) -> list[dict]:
    """Возможные ДУБЛИ томов в базе: один номер тома и один раздел у двух файлов (две редакции
    или два экспорта одного тома — аудит Opus 25.09: ПОС1 5.1.1.1 лежал дважды, числа ПОС
    удваивались в подборке). → [{token, section, files: [{name, chunks}]}]."""
    by: dict[tuple[str, str], list[dict]] = {}
    for rel, fi in _state_files(project).items():
        name = Path(rel).name
        tok = volume_token(name)
        if not tok:
            continue
        sec = str((fi or {}).get("section") or "")
        by.setdefault((tok, sec), []).append({"name": name, "chunks": int((fi or {}).get("chunks") or 0)})
    return [{"token": tok, "section": sec, "files": files}
            for (tok, sec), files in sorted(by.items()) if len(files) > 1]


def oos_volumes(project: str, target: str = "OOS") -> dict[str, str]:
    """{'6.1': 'Раздел ПД №6_ООС_том 6.1.pdf', …} — тома целевого раздела в базе."""
    from ..versioning.versions import inactive_files
    from ..versioning.selection import Excluded
    inactive = Excluded(inactive_files(project))
    out: dict[str, str] = {}
    from .volume_assignment import ready_file
    for rel, fi in _state_files(project).items():
        name = Path(rel).name
        if name in inactive or rel in inactive or not ready_file(fi):
            continue
        sec = (fi or {}).get("section", "")
        if sec == target or (target == "OOS" and re.search(r"оос|пмоос|мооос", name, re.I)):
            tok = volume_token(name)
            if tok:
                out[tok] = name
    return dict(sorted(out.items()))


def target_volumes(remark_text: str, oos_map: dict[str, str], project: str | None = None) -> list[str]:
    """Тома ООС, к которым относится замечание. Названы явно — только они;
    иначе (общее по разделу) — все тома."""
    from .volume_assignment import resolve
    return resolve(remark_text, oos_map, project).available


def ref_volumes(remark_text: str, oos_map: dict[str, str]) -> list[str]:
    """Тома для сверки. Отсутствующий адресат остаётся адресатом."""
    from .volume_assignment import roles
    return roles(remark_text, oos_map)[1]


def pk_filter(hits: list[dict], pk: str | None, oos_files: set[str] | None = None,
              project: str | None = None) -> list[dict]:
    """Фрагменты ЧУЖОГО пускового комплекса: из томов ООС — убрать совсем,
    из смежных разделов — в конец списка (штраф). Без ПК — как есть."""
    if not pk:
        return list(hits)
    oos_files = oos_files or set()
    keep, tail = [], []
    for h in hits:
        f = (h.get("payload") or {}).get("file", "")
        hp = pk_of(volume_token(f), project)
        if hp is None or hp == pk:
            keep.append(h)
        elif f in oos_files:
            continue
        else:
            tail.append(h)
    return keep + tail


# ───────────── контракт «было» ─────────────
def normalize(s: str) -> str:
    s = (s or "").lower().replace("ё", "е").replace("­", "")
    s = re.sub(r"-\s*\n\s*", "", s)               # перенос по дефису
    s = re.sub(r"[‐-―−]", "-", s)   # все тире/дефисы → '-'
    # дефис внутри слова («представле-ны» из PDF, скопированный ИИ) — убираем
    # с обеих сторон сравнения (санитарно-защитная → санитарнозащитная — симметрично)
    s = re.sub(r"(?<=[а-яa-z])-(?=[а-яa-z])", "", s)
    s = s.replace(" ", " ")
    s = re.sub(r"[«»\"“”„']", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _grams(s: str, n: int = 3) -> set[tuple[str, ...]]:
    w = re.findall(r"[а-яa-z0-9]+", s)
    if len(w) < n:
        return {tuple(w)} if w else set()
    return {tuple(w[i:i + n]) for i in range(len(w) - n + 1)}


def _was_break(text: str, i: int) -> bool:
    """Обрыв слова, числа или показателя степени из таблиц выбросов."""
    from ..output.issue_sources import _numeric_break
    if not 0 < i < len(text):
        return False
    return ((text[i-1].isalnum() and text[i].isalnum()) or _numeric_break(text, i)
            or (text[i] == "/" and text[i-1].isalpha() and text[i+1:i+2].isalpha())
            or bool(text[i].isalpha() and re.search(r"\b(?:не|ни|без)\s+$", text[max(0, i-10):i], re.I)))


def _was_text(text: str) -> str:
    # До нормализации сохраняем тире из отдельной ячейки OCR и минус
    # перед числом. Внутри перенесённого слова дефис по-прежнему снимаем.
    return normalize(re.sub(r"(?<![а-яёa-z])-(?=\s*\n)", "−", text or "", flags=re.I))


def _exact_was(phrase: str, text: str) -> bool:
    """Полная цитата с целыми значениями. Обе строки уже приведены к одному виду."""
    if not phrase:
        return False
    start = text.find(phrase)
    while start >= 0:
        if not _was_break(text, start) and not _was_break(text, start + len(phrase)):
            return True
        start = text.find(phrase, start + 1)
    return False


def _was_values(text: str) -> list[tuple[str, str]]:
    # Сохраняем знаки, порядок и повторения. Покрытие множеством троек слов
    # не отличает «42,7» от «−42,7» и может скрыть последнюю цифру кода.
    values = []
    for m in re.finditer(r"(?:[+−-]\s*)?\d+(?:[.,/]\d+)*(?:[EeЕе][+−-]?\d+)?", text):
        unit = _UNIT_AFTER_RX.match(text[m.end():m.end() + 24])
        family = unit.lastgroup if unit else ""
        number = re.sub(r"\s+", "", m[0])
        # В записи «численность в смену - 66 человек» дефис отделяет
        # количество, в «− 12 градусов» знак принадлежит числу.
        if family == "chel" and re.match(r"-\s+", m[0]):
            number = number[1:]
        values.append((number, family))
    return values


def _was_negation(text: str) -> list[str]:
    return re.findall(r"\b(?:не|ни|нет|без)\b(?:\s+\w+)?|\bне\w{3,}", text)


def _best_window(was_n: str, text: str) -> str:
    """Дословный фрагмент текста (по предложениям), покрывающий цитату."""
    sents = re.split(r"(?<=[.;:])\s+", text)
    widths = tuple(dict.fromkeys((1, 2, 3, 1 + len(re.findall(r"(?<=[.;:])\s+", was_n)))))
    gw = _grams(was_n)
    best, rank = "", (False, 0.0, 0)
    for i in range(len(sents)):
        for width in widths:
            if i + width > len(sents):
                break
            win = " ".join(sents[i:i + width])
            wn = _was_text(win)
            exact = _exact_was(was_n, wn)
            cov = len(gw & _grams(wn)) / max(1, len(gw))
            if (exact, cov, -len(win)) > rank:
                best, rank = win, (exact, cov, -len(win))
            if exact:
                break
    return _trim_outer_lines(best.strip(), gw)      # v0.63: без чужих строк по краям (таблицы, штамп листа)


def _ambiguous_extension(was: str, quote: str, hits: list[dict]) -> bool:
    """Может ли исходная короткая фраза иметь другое продолжение в томе?

    Сверяем каждое вхождение до расширения до предложения, включая е/ё
    и переносы. Два перекрывающихся окна Word показывают одно место,
    если в доступной им обоим части продолжение совпадает.
    """
    needle, offered = _was_text(was), _was_text(quote)
    if not needle or needle == offered or not _exact_was(needle, offered):
        return False
    offset = offered.index(needle)
    for hit in hits:
        if hit.get("source_conflict"):
            continue
        text = _was_text(hit.get("text") or (hit.get("payload") or {}).get("text") or "")
        pos = text.find(needle)
        while pos >= 0:
            if not _was_break(text, pos) and not _was_break(text, pos + len(needle)):
                origin = pos - offset
                lo, hi = max(0, origin), min(len(text), origin + len(offered))
                if text[lo:hi] != offered[lo-origin:hi-origin]:
                    return True
            pos = text.find(needle, pos + 1)
    return False


def verify_was(was: str, hits: list[dict], threshold: float = 0.85) -> dict:
    """Проверить, что «было» действительно есть во фрагментах тома-адресата.
    В quote возвращаем только проверенный фрагмент. При расхождении чисел
    оставляем candidate для ручной сверки, без автоматической подстановки."""
    result = _was_match(was, hits, threshold)
    if result["verified"] and _ambiguous_extension(was, result["quote"], hits):
        return dict(result, verified=False, file="", loc="", quote="", candidate=result["quote"])
    # В документе Word сверяем текст без страниц. В результатах поиска
    # место должно однозначно соответствовать полной цитате, в том числе
    # если одна и та же страница попалась в нескольких соседних окнах.
    if result["verified"] and any(h.get("parts") or (h.get("payload") or {}).get("loc") for h in hits):
        from .block1_answers import _locate_in_hits
        source = _locate_in_hits(result["quote"], hits)
        # Расширение до предложения не должно выбирать первое из разных
        # окончаний, если в запросе была только их общая часть.
        original = " ".join(was.split()).lower()
        offered = " ".join(result["quote"].split()).lower()
        if source and original != offered and _exact_was(original, offered):
            anchor = _locate_in_hits(was, hits)
            if (not anchor or not anchor.get("page_ok") or anchor["file"] != source["file"]
                    or anchor["loc"] != source["loc"]):
                source = None
        if not source or not source.get("page_ok"):
            return dict(result, verified=False, file="", loc="", quote="", candidate=result["quote"])
        result.update(source=source, file=source["file"], loc=source["loc"])
    return result


def _was_match(was: str, hits: list[dict], threshold: float) -> dict:
    was_n = _was_text(was)
    if len(was_n) < 12:
        return {"verified": False, "score": 0.0, "file": "", "loc": "", "quote": ""}
    gw = _grams(was_n)
    values = _was_values(was)
    best = {"verified": False, "score": 0.0, "file": "", "loc": "", "quote": ""}
    best_rank = (False, 0.0)
    for h in hits:
        if h.get("source_conflict"):
            continue
        text = h.get("text") or (h.get("payload") or {}).get("text") or ""
        tn = _was_text(text)
        if not tn:
            continue
        literal = was_n in tn
        score = 1.0 if literal else len(gw & _grams(tn)) / max(1, len(gw))
        if not literal and (score >= threshold, score) <= best_rank:
            continue
        pl = h.get("payload") or {}
        result = dict(verified=False, score=min(0.99, round(score, 2)), quote="",
                      file=pl.get("file", ""), loc=pl.get("loc", ""))
        if score >= threshold:
            quote = _best_window(was_n, text)
            qn = _was_text(quote)
            from ..quote_values import excerpt_difference
            conflict = excerpt_difference(was, quote)
            proposal_values = _was_values(quote)
            # Регистр важен, например МВт и мВт различаются.
            wrong_units = (len(values) == len(proposal_values)
                           and any(u and u != v for (_, u), (_, v) in zip(values, proposal_values)))
            if not conflict and not wrong_units and _exact_was(was_n, qn):
                return dict(result, verified=True, score=1.0, quote=quote)
            # В №64 примера цитата начинается с «/15-П…» внутри шифра.
            # Разрешаем только полный дословный суффикс с самим разделителем,
            # когда окно восстановило и предшествующую часть шифра.
            if was_n.startswith("/") and was_n in qn:
                prefix = re.search(r"\d+(?:/\d+)+$", qn[:qn.index(was_n)])
                if (prefix and _exact_was(prefix[0] + was_n, qn)
                        and not excerpt_difference(prefix[0] + was, quote)):
                    return dict(result, verified=True, score=1.0, quote=quote)
            if (quote and not literal and not conflict and values == proposal_values
                    and _was_negation(was_n) == _was_negation(qn)):
                result.update(verified=True, quote=quote)
            elif quote:
                result["candidate"] = quote
        if (result["verified"], score) > best_rank:
            best, best_rank = result, (result["verified"], score)
    return best


def volume_texts(project: str) -> dict[str, str]:
    """Полный текст томов из corr_sources (*.docx, включая текстовые рамки) по
    номеру тома — для повторной проверки «было» по ВСЕМУ тому, а не по
    фрагментам поиска."""
    from ..paths import project_paths
    out: dict[str, str] = {}
    cdir = project_paths(project)["root"] / "corr_sources"
    if not cdir.exists():
        return out
    try:
        from docx import Document
        from ..output.docx_writer import _all_paragraphs, _file_key
    except Exception:  # noqa: BLE001
        return out
    for f in sorted(cdir.glob("*.docx")):
        tok = volume_token(f.name)
        if not tok:
            continue
        try:
            key = _file_key(f)                         # повторная загрузка может сохранить дату старого тома
            hit = _VOL_TEXTS.get(str(f))
            if hit and hit[0] == key:                # кэш: перепроверка после каждой ручной правки
                out[tok] = hit[1]
                continue
            d = Document(str(f))
            out[tok] = "\n".join(p.text for p in _all_paragraphs(d))
            _VOL_TEXTS[str(f)] = (key, out[tok])
        except Exception:  # noqa: BLE001
            continue
    return out


_VOL_TEXTS: dict[str, tuple[str, str]] = {}


def _sliced(text: str, size: int = 4000, step: int = 3000) -> list[dict]:
    """Перекрывающиеся окна тома. Срез внутри 123 не должен подтверждать «12»."""
    windows = []
    for i in range(0, max(1, len(text)), step):
        lo, hi = i, min(i + size, len(text))
        while lo < hi and _was_break(text, lo):
            lo += 1
        while lo < hi and _was_break(text, hi):
            hi -= 1
        windows.append({"text": text[lo:hi], "payload": {}})
    return windows


def reverify_answers(project: str, answers: list[dict] | None = None) -> dict:
    """ПОВТОРНАЯ ПРОВЕРКА «БЫЛО» по полному тексту томов (после загрузки томов во
    ВЫГРУЗКУ или после ответов): непроверенные цитаты, которые есть в томе,
    становятся подтверждёнными (с дословной подстановкой). Возвращает сводку;
    при answers=None читает и сохраняет answers.json."""
    from .block1_answers import load_answers, _save
    use_project(project)                              # v0.62 (A-10): схема пусковых комплексов объекта
    own = answers is None
    data = load_answers(project) if own else {"answers": answers}
    texts = volume_texts(project)
    if not texts:
        return {"checked": 0, "verified": 0, "note": "тома в corr_sources не загружены"}
    windows = {tok: _sliced(t) for tok, t in texts.items()}
    checked = verified = 0

    def _check(was: str, toks: list[str], *, exact: bool = False) -> dict | None:
        best = None
        for tok in toks or list(windows):
            if tok not in windows:
                continue
            if exact:
                # Для поля специалиста сохраняем регистр, числа, знаки и единицы.
                phrase = " ".join(was.split())
                if _exact_was(phrase, " ".join(texts[tok].split())):
                    return dict(volume=tok, quote=was, score=1.0)
                continue
            r = verify_was(was, windows[tok])
            if r["verified"] and (best is None or r["score"] > best["score"]):
                best = dict(r, volume=tok)
        return best

    def _candidates(was: str, toks: list[str], k: int = 3) -> list[dict]:
        """Ближайшие дословные фрагменты тома (покрытие ≥ 0.5) — предложить
        пользователю выбрать «было», если ИИ дал пересказ (вердикт dex: топ-3)."""
        found: list[dict] = []
        for tok in toks or list(windows):
            for w in windows.get(tok, []):
                r = verify_was(was, [w], threshold=0.5)
                candidate = r["quote"] or r.get("candidate")
                if candidate:
                    found.append({"volume": tok, "score": r["score"], "quote": candidate[:500]})
        found.sort(key=lambda x: -x["score"])
        out, seen = [], set()
        for c in found:
            key = normalize(c["quote"])[:120]
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
            if len(out) >= k:
                break
        return out
    from ..output.quote_location import conflict as quote_conflict, reviewer
    check_page = reviewer(project, texts)

    def wrong_page(item, targets):
        return quote_conflict(item) or any(check_page(item, t) for t in targets if t in texts)
    invalidated = 0
    for a in data.get("answers", []):
        toks = list(a.get("target_volumes") or [])
        manual = set(a.get("expert_fields") or [])
        top_manual = "edit_was" in manual
        # Совпадение в другом абзаце не подтверждает прежнюю страницу.
        # Оставляем цитату и выдержку на месте для самостоятельной сверки.
        if wrong_page(a, toks):
            checked += 1
            if a.get("was_verified"):
                a["was_verified"] = False
                invalidated += 1
        elif not a.get("was_verified") or top_manual:
            fallback = "" if top_manual else a.get("edit_was_unverified")
            was = (a.get("edit_was") or fallback or "").strip()
            if top_manual:
                a["was_verified"] = False
            if was:
                checked += 1
                r = _check(was, toks, exact=top_manual)
                if r:
                    a["edit_was"] = r["quote"] or was
                    a["was_verified"] = True
                    a["was_score"] = r["score"]
                    a["edit_was_unverified"] = ""
                    a["edit_was_candidates"] = []
                    a.setdefault("edit_was_src", {})
                    if not a["edit_was_src"]:
                        a["edit_was_src"] = {"file": texts and f"том {r['volume']}", "loc": "",
                                             "snippet": (r["quote"] or "")[:600], "score": r["score"]}
                        _was_src_normalize(project, a)    # v0.62 (A-13): имя файла тома и страница, как у ответа ИИ
                    verified += 1
                else:
                    a["edit_was_candidates"] = _candidates(was, toks)
        for tok, ed in (a.get("volume_edits") or {}).items():
            own_manual = f"volume_edits.{tok}.edit_was" in manual
            if isinstance(ed, dict) and wrong_page(
                    dict(ed, edit_location=ed.get("edit_location") or a.get("edit_location")), [tok]):
                checked += 1
                if ed.get("was_verified"):
                    ed["was_verified"] = False
                    invalidated += 1
                continue
            if not isinstance(ed, dict) or (ed.get("was_verified") and not own_manual):
                continue
            fallback = "" if own_manual else ed.get("edit_was_unverified")
            was = (ed.get("edit_was") or fallback or "").strip()
            if own_manual:
                ed["was_verified"] = False
            if was:
                checked += 1
                r = _check(was, [tok], exact=own_manual)
                if r:
                    ed["edit_was"] = r["quote"] or was
                    ed["was_verified"] = True
                    ed["edit_was_unverified"] = ""
                    verified += 1
    reflagged = _reflag(project, data.get("answers", []), texts)
    # v0.62, D-02: все ответы перепроверены по томам — отметка «пометки не перепроверены» снимается
    unstaled = sum(1 for a in data.get("answers", []) if a.pop("flags_stale", None) is not None)
    if own and (verified or invalidated or reflagged["changed"] or unstaled):
        _save(project, data)
    return {"checked": checked, "verified": verified, "volumes": sorted(texts),
            "reflagged": reflagged["changed"], "numbers_cleared": reflagged["cleared"],
            "numbers_added": reflagged["added"], "no_change": reflagged["no_change"]}


def _num_head(label: str) -> str:
    m = _NUM_TOK_RX.search(label or "")
    return re.sub(r"\s", "", m.group(0)).replace(",", ".") if m else (label or "")


_VOL_KEYS: dict[tuple[str, str], str] = {}
_PROJECT_KEYS: dict[str, tuple[tuple, dict]] = {}


def tok_norm(t: str) -> str:
    """Текст как последовательность слов через один пробел, с пробелами по краям: строчные,
    ё→е, всё, кроме букв и цифр, — пробел. «Подстрока с пробелами по краям» = совпадение
    по границам слов: «ст. 87» → « ст 87 » не находится внутри «ГОСТ 8736-2014»."""
    t = (t or "").lower().replace("ё", "е")
    t = re.sub(r"[^0-9a-zа-я]+", " ", t)
    return " " + t.strip() + " "


@lru_cache(maxsize=4)
def _index_sections(path, stamp):
    """Метка нужна для быстрого повторного чтения. Служебное время
    переиндексации само по себе не меняет ни один адрес."""
    with path.open("rb") as stream:
        state = json.load(stream)
    if not isinstance(state, dict) or not isinstance(state.get("files", {}), dict):
        raise ValueError("Нарушена структура состава проекта")
    from ..ingest.workbook import EXTENSIONS
    rows = state.get("files", {})
    if any(n.lower().endswith(EXTENSIONS) for n in rows):
        return stamp
    return tuple((name, (info or {}).get("section")) for name, info in rows.items())


def _corpus_inputs(paths, fp):
    """Без индекса и реестра редакций допустимы проекты старого формата."""
    from ..file_revision import file_revision
    from ..versioning.versions import registry_revision

    def optional(name):
        if name not in paths:
            return None
        try:
            return (registry_revision if name == "versions" else file_revision)(paths[name])
        except FileNotFoundError:
            return None

    index = optional("index_state")
    return (file_revision(fp), optional("versions"),
            _index_sections(paths["index_state"], index) if index is not None else None)


class _CorpusData(dict):
    """Идентификатор входов не является полем текста, страниц или ответа."""
    inputs = None


class _AddressIndex(dict):
    inputs = None


def _project_corpus(project: str) -> dict:
    """Текст проекта БЕЗ томов самого раздела (ООС) из кэша поиска bm25_corpus.pkl (база не
    открывается): ключ без пробелов, слова по границам и (лениво) числа с единицами."""
    from ..paths import project_paths
    empty = {"key": "", "tokens": "", "text": ""}
    for _ in range(2):
        paths = project_paths(project)
        fp = paths["root"] / "bm25_corpus.pkl"
        try:
            mt = _corpus_inputs(paths, fp)
            hit = _PROJECT_KEYS.get(project)
            if hit and hit[0] == mt:
                return hit[1]
            rec = _read_project_corpus(project, fp)
            # Состав или редакция могли смениться за время разбора страниц.
            if mt != _corpus_inputs(paths, fp):
                continue
        except FileNotFoundError:
            return {**empty, "missing": True}
        except (OSError, ValueError, AttributeError) as exc:
            return {**empty, "corpus_error": type(exc).__name__}
        if not rec.get("corpus_error"):
            rec = _CorpusData(rec)
            rec.inputs = mt
            _PROJECT_KEYS.clear()
            _PROJECT_KEYS[project] = (mt, rec)
        return rec
    return {**empty, "corpus_error": "CorpusChanged"}


def _read_project_corpus(project: str, fp: Path) -> dict:
    from ..ingest import workbook
    from ..output.docx_writer import decode_garbled
    from ..versioning.versions import inactive_files
    try:
        import pickle
        with fp.open("rb") as f:
            data = pickle.load(f)
        # zip молча отбрасывает хвост повреждённого индекса. Его нельзя считать проверенным.
        if (not isinstance(data.get("texts"), (list, tuple))
                or not isinstance(data.get("payloads"), (list, tuple))
                or len(data["texts"]) != len(data["payloads"])
                or data.get("count", len(data["texts"])) != len(data["texts"])):
            raise ValueError("нарушена структура корпуса поиска")
        # тома самого раздела (неисправленные ООС) — НЕ источник подтверждения: в них могут
        # быть те же ошибки, что и в «стало» (аудит Opus 25.09: «ст. 87» подтверждалась томом)
        inactive = inactive_files(project)
        oos = oos_volumes(project, "OOS")
        oos_files = set(oos.values())
        sections: dict[str, list[dict]] = {}
        # Отсутствие тома в составе проекта не превращает неисправленный
        # ООС в независимый источник. Для проверки адреса всё равно нужен
        # именно активный том из реестра, а не догадка по имени.
        unlisted = set()
        named = set()
        excluded = {str(f).replace("\\", "/").casefold() for f in inactive}
        disabled = set()
        # v0.63: таблица по линиям сетки (table_src = «grid») повторяет текст своей страницы — в текст проекта и
        # страниц не входит: после переиндексации тома он тот же, что был
        texts, files, starts, words = [], [], [], []
        offset = 0
        # v0.58b (Т13, п. 3): ВСЕ фрагменты базы (и тома ООС) по (файл, страница) — полный текст страниц, которые
        # ушли ИИ в контекст ответа (в answers.json от них остаётся 300 знаков snippet): «данные есть в источниках»
        pages: dict[tuple[str, int], list[str]] = {}
        excel = {}
        excluded_books = workbook.unverified(project, data["payloads"])
        # Поиск склеивает части одной таблицы. Для сверки нужны её собственные строки,
        # иначе число из другой таблицы на странице продолжения подтвердит ложную ссылку.
        grid_tables: dict[str, dict[tuple[int, str], dict[int, list[str]]]] = {}
        for t, pl in zip(data.get("texts") or [], data.get("payloads") or []):
            pl = pl or {}
            name = pl.get("file") or ""
            if name in excluded_books:
                continue
            if name not in named:
                named.add(name)
                rel = name.replace("\\", "/").casefold()
                base = rel.rsplit("/", 1)[-1]
                if rel in excluded or base in excluded:
                    disabled.add(name)
                if name not in oos_files and "оос" in base and volume_token(base):
                    unlisted.add(name)
            if name in disabled:
                continue
            if pl.get("file") in oos_files:
                # Для границ нужны исходные тексты, включая табличные части.
                page = str(pl.get("page_number") or "")
                ci = str(pl.get("chunk_index") or "")
                sections.setdefault(pl["file"], []).append({
                    "ci": int(ci) if ci.isdecimal() else 0, "text": t or "",
                    "page": int(page) if page.isdecimal() else None})
            grid = pl.get("table_src") == "grid"
            if not grid:
                decoded = decode_garbled(t or "")
                if name not in oos_files and name not in unlisted:
                    # Смещение и ПК нужны даже для пустого фрагмента (Т8, B5).
                    starts.append(offset)
                    files.append(pl.get("file") or "")
                    texts.append(decoded)
                    offset += len(decoded) + 1
                    # Между частями всегда пробел. Нормализация по частям
                    # не создаёт промежуточный список слов всего проекта.
                    if normalized := tok_norm(decoded).strip():
                        words.append(normalized)
            if name.lower().endswith(workbook.EXTENSIONS):
                if not grid:
                    excel.setdefault((name, pl["loc"]), []).append(decoded)
                continue
            pg = pl.get("page_number")
            if pg is None:
                mm = re.search(r"\d+", str(pl.get("loc") or ""))
                pg = int(mm.group(0)) if mm else None
            if pl.get("file") and isinstance(pg, int) and not grid:
                pages.setdefault((pl["file"], pg), []).append(decoded)
            elif pl.get("file") and isinstance(pg, int):
                head, _, body = (t or "").partition("\n")
                mm = _GRID_CONT_RX.match(head)
                root = int(mm.group(1)) if mm else pg
                if not (0 < root <= pg and body.strip()):
                    continue
                title = (head[mm.end():].lstrip(" :") if mm else head).removeprefix("Над таблицей: ")
                key = root, " ".join(title.casefold().split())
                grid_tables.setdefault(pl["file"], {}).setdefault(key, {}).setdefault(pg, []).append(body)
        ranges = {token: appendix_ranges(sorted(sections[name], key=lambda c: c["ci"]))
                  for token, name in oos.items() if name in sections}
        tokens = " " + " ".join(words) + " "
        rec = {"key": tokens.replace(" ", ""), "tokens": tokens, "text": " ".join(texts),
               "starts": starts, "files": files, "inactive_files": inactive,
               "pages": pages, "excel": excel, "grid_tables": grid_tables, "_oos": oos, "_appendices": ranges}
    except Exception as exc:  # noqa: BLE001 — сигнал проверяющему, а не «источников нет»
        rec = {"key": "", "tokens": "", "text": "", "corpus_error": type(exc).__name__}
    return rec


def project_text_key(project: str) -> str:
    """Весь проиндексированный текст проекта без пробелов и знаков (без томов ООС) — чтобы
    реальные реквизиты из любого тома проекта (справки ЦГМС в ИЭИ, письма в ИРД) не считались
    выдумкой. Нет кэша — «». Для КОРОТКИХ ключей (номер, статья) годится только
    project_text_tokens: подстрока «274» найдётся в любом длинном тексте."""
    return _project_corpus(project)["key"]


def project_text_tokens(project: str) -> str:
    """Тот же текст проекта словами по границам (см. tok_norm)."""
    return _project_corpus(project)["tokens"]


def project_number_pairs(project: str) -> tuple[set[str], set[tuple[str, str]]]:
    """ХАРАКТЕРНЫЕ числа (specific_number) и их пары «число + единица» во всём тексте проекта
    (без томов ООС); кэш на процесс."""
    rec = _project_corpus(project)
    if "pairs" not in rec:
        nums, pairs = _num_unit_pairs(rec.get("text") or "")
        rec["nums"] = {c for c in nums if specific_number(c)}
        rec["pairs"] = {(c, f) for c, f in pairs if specific_number(c)}
    return rec["nums"], rec["pairs"]


def source_texts(project: str | None, a: dict, *, max_pages: int = 24,
                 skip_tags: tuple[str, ...] = (), include_grids: bool = False) -> list[tuple[str, str]]:
    """v0.58b (Т13, п. 3–4): тексты источников ответа (sources + retrieved_sources) — ПОЛНЫЕ страницы из кэша поиска
    (bm25_corpus.pkl, и тома ООС тоже: приложение тома — источник значений), без кэша — snippet. → [(подпись, текст)],
    подпись — «том 6.1, стр. 183» / «ТКР.НО_том 3.4.2, стр. 49». skip_tags — без фрагментов с такими метками
    («ТОМ-АДРЕСАТ» — окрестность самого «было»: его значения — не «данные из источников»)."""
    from ..output.source_ledger import evidence
    from ..ingest import workbook
    from ..versioning.versions import inactive_files, inactive_sources
    corpus = _project_corpus(project) if project else {}
    pages = corpus.get("pages") or {}
    out: list[tuple[str, str]] = []
    seen: set = set()
    sources = evidence(a)
    inactive = corpus.get("inactive_files")
    if inactive is None and project:
        inactive = inactive_files(project)
    # Старая выдержка нужна для истории. Не подставлять её вместо
    # отсутствующей страницы отключённой редакции в проверку расчёта.
    disabled = set(inactive_sources({"sources": sources}, inactive)) if inactive else set()
    for s in sources:
        if not isinstance(s, dict) or (skip_tags and str(s.get("tag") or "").startswith(skip_tags)):
            continue
        f = str(s.get("file") or "")
        if f in disabled:
            continue
        mm = re.search(r"\d+", str(s.get("loc") or ""))
        excel = f.lower().endswith(workbook.EXTENSIONS)
        key = (f, s.get("loc")) if excel else (f, int(mm.group(0)) if mm else None)
        if key in seen:
            continue
        seen.add(key)
        tok = volume_token(f)
        stem = Path(f).stem
        lab = (f"том {tok}" if tok and "ООС" in f else re.sub(r"^Раздел ПД №\d+_", "", stem)) + \
            (f", {s.get('loc')}" if s.get("loc") else "")
        if excel:
            txt = "\n".join(corpus.get("excel", {}).get(key) or [])
        else:
            txt = "\n".join(pages.get(key) or []) or str(s.get("snippet") or "")
        if include_grids:
            rows = [part for table in corpus.get("grid_tables", {}).get(f, {}).values()
                    for part in table.get(key[1], [])]
            if rows:
                txt = "\n".join([txt] + rows)
        if txt.strip():
            out.append((lab, txt))
        if len(out) >= max_pages:
            break
    return out


def project_volume_tokens(project: str) -> set[str]:
    """Номера томов всех документов в базе объекта («5.1.1.1», «6.2», «3.1.2»…) — для проверки
    ссылок «Том 8, стр. 38» в «стало» (приёмка Т7, №14: такого тома в проекте нет)."""
    out: set[str] = set()
    for f in _state_files(project):
        # и одиночные номера («Раздел ПД №1_ПЗ_том 1.pdf»), которых volume_token не видит
        for m in re.finditer(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)*)", Path(str(f)).stem, re.I):
            out.add(m.group(1))
    return out


def specific_number(c: str) -> bool:
    """«Характерное» число (≥ 4 значащих цифр: 134,8; 3827,05; 200455): случайно совпасть в
    тексте всего проекта оно не может, поэтому подтверждается любым томом проекта. Короткие
    («0,2», «5», «1,19») — только фрагментами по теме (иначе «0,2 м» нашлось бы в «слой 0,1-0,2 м»)."""
    digits = re.sub(r"\D", "", c or "").lstrip("0")
    return len(digits) >= 4


def _vol_key(tok: str, texts: dict[str, str]) -> str:
    """Текст тома без пробелов и знаков (кэш на время процесса) — для проверки «уже есть в томе»."""
    from ..output.docx_writer import _alnum_key
    # Номер и длина бывают одинаковыми и у разных редакций, и у разных объектов.
    k = (tok, texts.get(tok, ""))
    value = _VOL_KEYS.get(k)
    if value is None:
        value = _alnum_key(k[1])
        _VOL_KEYS.clear()
        _VOL_KEYS[k] = value
    return value


_VOL_NUM_IDX: dict[tuple[str, str], dict[str, list[tuple[int, str]]]] = {}


def _vol_num_index(tok: str, text: str) -> dict[str, list[tuple[int, str]]]:
    """Числа тома: канон → [(позиция, семейство единицы)], кэш на процесс."""
    k = (tok, text or "")
    hit = _VOL_NUM_IDX.get(k)
    if hit is None:
        if len(_VOL_NUM_IDX) > 8:
            _VOL_NUM_IDX.clear()
        idx: dict[str, list[tuple[int, str]]] = {}
        for m in _NUM_TOK_RX.finditer(text or ""):
            t = re.sub(r"\s", "", m.group(0)).replace(",", ".")
            c = t.rstrip("0").rstrip(".") if "." in t else t
            um = _UNIT_AFTER_RX.match(text[m.end(): m.end() + 14])
            idx.setdefault(c, []).append((m.start(), (um.lastgroup or "") if um else ""))
        _VOL_NUM_IDX[k] = idx
        return idx
    return hit


def _same_context_in_volume(canon: str, fam: str, raw: str, shall: str, toks: list[str],
                            texts: dict[str, str]) -> bool:
    """Короткое число с единицей есть в томе В ТОМ ЖЕ ОКРУЖЕНИИ, что и в «стало» (≥ 2 общих
    значимых слова в ±120 знаках): «L норм. экв. на прилегающей территории (7‑23 ч)» скопировано
    из тома, а «0,2 м» рядом с «слой 0,1-0,2 м» — другое окружение, не подтверждает."""
    from ..output.docx_writer import _sig_words
    near: set[str] = set()
    for mm in list(re.finditer(re.escape(raw), shall))[:3]:
        near |= _sig_words(shall[max(0, mm.start() - 120): mm.end() + 80])
    if len(near) < 2:
        return False
    for t in toks:
        text = texts.get(t) or ""
        for pos, f in _vol_num_index(t, text).get(canon, [])[:300]:
            if f != fam:
                continue
            if len(near & _sig_words(text[max(0, pos - 120): pos + 80])) >= 2:
                return True
    return False


def _project_context_confirms(project: str | None, canon: str, fam: str, raw: str, shall: str,
                              pk: str | None) -> bool:
    """Короткое число с единицей («8 чел.», «3 м», «27 км») есть в остальной базе проекта (без томов ООС)
    В ТОМ ЖЕ ОКРУЖЕНИИ — ≥ 2 общих значимых слова в ±120 знаков, — и в документе своего ПК или без ПК
    (Т8, B5: однозначные числа стали проверяться, и «ИТР — 8 чел.», «служащие — 1 чел.» из ПОС, «500 м»,
    «27 км» из ИЭИ помечались как выдумка: фрагменты ответа таблицу ПОС не содержат). Число чужого ПК
    (ПОС ПК 1 для тома ПК 2) не подтверждает."""
    if not project or not canon or not fam:
        return False
    rec = _project_corpus(project)
    text = rec.get("text") or ""
    starts, pks = rec.get("starts") or [], _corpus_pks(project, rec)
    if not text or not starts:
        return False
    if "num_idx" not in rec:                     # все «число + единица» базы — один проход (~3 с), кэш на процесс
        idx: dict[tuple[str, str], list[int]] = {}
        for m in _NUM_TOK_RX.finditer(text):
            um = _UNIT_AFTER_RX.match(text[m.end(): m.end() + 14])
            if um:
                t = re.sub(r"\s", "", m.group(0)).replace(",", ".")
                idx.setdefault((t.rstrip("0").rstrip(".") if "." in t else t, um.lastgroup or ""), []).append(m.start())
        rec["num_idx"] = idx
    found = rec["num_idx"].get((canon, fam)) or []
    if not found:
        return False
    from ..output.docx_writer import _sig_words
    near: set[str] = set()
    for mm in list(re.finditer(r"(?<![\d.,])" + re.escape(raw.strip()) + r"(?![\d])", shall))[:3]:
        near |= _sig_words(shall[max(0, mm.start() - 120): mm.end() + 80])
    if len(near) < 2:
        return False
    import bisect
    for p in found[:3000]:
        ci = bisect.bisect_right(starts, p) - 1
        cpk = pks[ci] if 0 <= ci < len(pks) else None
        if pk and cpk and cpk != pk:
            continue
        if len(near & _sig_words(text[max(0, p - 120): p + 80])) >= 2:
            return True
    return False


def _claims_done_without_edit(a: dict) -> bool:
    """«Стало» совпало с томом (no_change / already_in_volume), а ответ или correction заявляет
    «уточнено/внесено» — пометить «ПРАВКА НЕ ЗАВЕРШЕНА» (приёмка Т7, №7: no_change=True, но
    «уточнены категория и ВРИ», а answer_overclaims=False — флаг ставился до перепроверки).
    Т8, B3: частный случай общего правила block1_answers.overclaim_reason — оставлен для
    совместимости; перепроверка зовёт recheck_overclaim (флаг там и ставится, и снимается)."""
    if a.get("answer_overclaims") or not (a.get("no_change") or a.get("already_in_volume")):
        return False
    try:
        from .block1_answers import recheck_overclaim
    except Exception:  # noqa: BLE001
        return False
    recheck_overclaim(a)
    return bool(a.get("answer_overclaims"))


def _already_in_volume(shall: str, was_by_tok: dict[str, str], toks: list[str], texts: dict[str, str]) -> bool:
    """«СТАЛО» УЖЕ ЕСТЬ В ТОМЕ (приёмка: №29, 44, 66 — «уточнены», а текст повторяет том) — но только
    ВНЕ места самого «было» (Т8, B2: правка, удаляющая конец предложения, «…по мере накопления в
    обязательном порядке не реже одного раза в сутки.» → «…по мере накопления.», давала «стало» —
    подстроку тома, потому что оно входит в само «было»: already_in_volume, ответ переписан в
    «ПРАВКА НЕ ЗАВЕРШЕНА», план — пропуск). Найденное в томе «было» вырезается из ключа тома; «было»
    пустое или в томе не найдено — ищем по всему тому, как раньше."""
    from ..output.docx_writer import _alnum_key
    key = _alnum_key(shall)
    if len(key) < 80:
        return False
    for t in toks:
        vk = _vol_key(t, texts)
        if key not in vk:
            continue
        wk = _alnum_key(was_by_tok.get(t) or "")
        if len(wk) >= 12 and wk in vk:
            vk = vk.replace(wk, "\x00")          # разделитель: текст до и после «было» не склеивается
        if key in vk and (not re.search(r"[\d±∓]", shall)
                          or _present_with_values(shall, texts.get(t, ""))):
            return True
    return False


def _present_with_values(shall, text):
    """В очищенном ключе одинаковы, например, «−12» и «12»."""
    from ..quote_values import difference
    phrase = " ".join(shall.split())
    for hit in re.finditer(re.escape(phrase).replace(r"\ ", r"\s+"), text, re.I):
        lo = max(0, hit.start()-80)
        if not difference(shall, text[lo:hit.end()+80], hit.start()-lo, hit.end()-lo):
            return True
    return False


def _unchanged_edit(a, b, same_text):
    from ..quote_values import difference
    return (normalize(a) == normalize(b) and not difference(a, b)) or same_text(a, b)


def _expert_field(a: dict, field: str) -> bool:
    """Поле ответа написал ЭКСПЕРТ (Т8, B1): edit_answer записывает, какие поля он действительно
    изменил (expert_fields). У ответа, правленного до этого (status «edited» без списка), история правки
    неизвестна (Т8, проверка R3): его ТЕКСТ ОТВЕТА считаем экспертным — программа его не переписывает, как
    и раньше, — а «стало» и прочие поля — нет: защита от расчётных чисел ИИ и чисел без источника остаётся,
    как была до v0.56, и снимается, когда эксперт сам поправит «стало» (edit_answer запишет поле)."""
    if "expert_fields" in a:
        return field in (a.get("expert_fields") or [])
    return a.get("status") == "edited" and field == "answer"


def reviewed_field(a: dict, field: str) -> bool:
    """Для сверки содержания недостаточно заменить один нечитаемый знак.

    История правок и запрет автозаполнения всё равно опираются на _expert_field.
    Если старого текста нет, не пытаемся угадать его по соседнему тому.
    """
    if not _expert_field(a, field):
        return False
    originals = a.get("ai_shall")
    if not isinstance(originals, dict) or not originals.get(field):
        return True
    if field == "edit_shall":
        current = a.get(field)
    elif field.startswith("volume_edits.") and field.endswith(".edit_shall"):
        token = field[len("volume_edits."):-len(".edit_shall")]
        edit = (a.get("volume_edits") or {}).get(token)
        current = edit.get("edit_shall") if isinstance(edit, dict) else None
    else:
        return True
    from ..output.text_signs import signs_only
    return not signs_only(originals[field], current)


def calc_real(calc_task) -> bool:
    """«Задание расчётчику» по существу — ЕДИНОЕ правило docx_writer.calc_task_real (Т9: «Нет расчётных задач…»,
    «Расчёт не требуется» — не задание; block1 брал любое непустое поле, docx_writer — нет, у 6.3 №66 три модуля
    давали три разных вердикта). Запас — прежнее имя _calc_real и то же правило здесь."""
    try:
        from ..output import docx_writer as _dw
        fn = getattr(_dw, "calc_task_real", None) or getattr(_dw, "_calc_real", None)
        if fn is not None:
            return bool(fn(calc_task))
    except Exception:  # noqa: BLE001
        pass
    t = str(calc_task or "").strip().lower().replace("ё", "е")
    return bool(t) and not re.match(
        r"(?:нет\s+расчетн|расчет\w*\s+не\s+требуется|не\s+требуется|расчетных\s+задач\s+нет|без\s+расчет)", t)


def ve_field(tok, field: str) -> str:
    """Имя поля правки по тому в expert_fields (Т9): «volume_edits.6.1.edit_shall»."""
    return f"volume_edits.{tok}.{field}"


def cleared_shall(a: dict, tok: str) -> bool:
    """Специалист явно убрал правку одного тома. Общий текст её не замещает."""
    own = (a.get("volume_edits") or {}).get(tok)
    return (ve_field(tok, "edit_shall") in (a.get("expert_fields") or [])
            and (not isinstance(own, dict) or not str(own.get("edit_shall") or "").strip()))


def shall_parts(a: dict) -> list[tuple[str, str, str]]:
    """«Стало», которые уходят в тома (Т9, как docx_writer._volume_answers): (том или «», текст, имя поля в
    expert_fields). Своя правка по тому (кроме ссылки «см. поле edit_shall») идёт в свой том; верхнее «стало» —
    в тома без своей правки (или в единственный том ответа без правок по томам)."""
    top = (a.get("edit_shall") or "").strip()
    own: dict[str, str] = {}
    for tok, ed in (a.get("volume_edits") or {}).items():
        if not isinstance(ed, dict):
            continue
        s = (ed.get("edit_shall") or "").strip()
        if s and not (_TOP_REF_RX.search(s) and top and not _TOP_REF_RX.search(top)):
            own[str(tok)] = s
    tvs = [str(t) for t in (a.get("target_volumes") or [])] or list(own)
    if a.get("target_volumes"):
        own = {k: v for k, v in own.items() if k in tvs}
    if a.get("destination_choice") and len(tvs) > 1:
        top = ""
        own = {k: v for k, v in own.items() if not _TOP_REF_RX.search(v)}
    out: list[tuple[str, str, str]] = []
    if top and (not tvs or any(t not in own and not cleared_shall(a, t) for t in tvs)):
        out.append(("", top, "edit_shall"))
    out += [(tok, s, ve_field(tok, "edit_shall")) for tok, s in own.items()]
    return out


def expert_shall(a: dict) -> bool:
    """Т9: ВСЕ «стало», которые уходят в тома, написал эксперт (верхнее — «edit_shall», правка по тому —
    «volume_edits.<том>.edit_shall» в expert_fields). Т8 смотрел только на верхнее поле: у 15 ответов с правками
    по томам (№10, 34, 70…) правка эксперта в форме до тома не доходила, и флаги ИИ по ним не снимались никогда."""
    parts = shall_parts(a)
    return bool(parts) and all(reviewed_field(a, f) for _t, _s, f in parts)


def checked_shalls(a: dict) -> list[tuple[str, str, str]]:
    """«Стало», по которым считаются флаги правки (расчётные числа, заглушки, служебный текст, «стало» = том) — в
    формате shall_parts. Это всё, что уходит в тома, и ещё верхнее «стало» ИИ, которое в тома не идёт (у всех томов
    своя правка), — пока в тома уходит хоть одна правка ИИ: верхнее поле — «лицо» ответа в карточке и таблице ответов,
    его метки нужны, как и раньше. Т9fix (проверка Y1, №31, 54, 70): когда ВСЁ, что уходит в тома, написал эксперт
    (expert_shall), оставшееся верхнее «стало» ИИ правку не держит — после правки всех трёх томов у №70 оставались
    «3.827» и «выполнить расчёт», у №31/54 — заглушки «<значение>» из верхнего поля, которого в томах нет
    (edit_answer об этом верхнем поле предупреждает)."""
    parts = shall_parts(a)
    top = (a.get("edit_shall") or "").strip()
    if top and not any(f == "edit_shall" for _t, _s, f in parts) and \
            not (parts and all(reviewed_field(a, f) for _t, _s, f in parts)):
        parts = [("", top, "edit_shall")] + parts
    return parts


def stale_top(a: dict) -> bool:
    """Верхнее «стало» есть, но в флагах не участвует (checked_shalls): в тома не идёт, а всё, что идёт, — эксперта."""
    return bool((a.get("edit_shall") or "").strip()) and \
        not any(f == "edit_shall" for _t, _s, f in checked_shalls(a))


def _calc_still_present(calc: list, a: dict) -> list:
    """Т8, B1(1): расчётные числа ИИ, которые ЕЩЁ стоят в «стало»/правках по томам. Эксперт заменил
    «0,2 м» на «7 м» — «0,2» уже не догадка в правке, а «7» — число эксперта, не догадка ИИ: «стало»,
    написанное экспертом, в счёт не идёт. Т9: правку по тому эксперт теперь тоже правит в форме
    (expert_fields «volume_edits.<том>.edit_shall») — её числа в счёт не идут так же."""
    txt = _calc_text(a)
    if not txt:
        return []
    _, pairs = _num_unit_pairs(txt)
    with_unit = {c for c, f in pairs if f}
    flat = re.sub(r"\s+", " ", txt.replace(" ", " ").replace(" ", " ")).lower()
    out = []
    for x in calc or []:
        sx = str(x)
        if re.search(r"[^\d.,\s]", sx):              # «0,5 доли ПДК» — по тексту
            if re.sub(r"\s+", " ", sx).lower() in flat:
                out.append(x)
        elif sx in with_unit:
            out.append(x)
    return out


def _calc_text(a: dict) -> str:
    """«Стало» ИИ, где ищутся расчётные числа: из тех, что проверяются (checked_shalls), — кроме написанных экспертом.
    Т9fix: верхнее «стало» ИИ, которое в тома не идёт, когда всё, что идёт, написал эксперт, — не в счёт (№70)."""
    return "\n".join(s for _t, s, f in checked_shalls(a) if s.strip() and not reviewed_field(a, f))


_PDK_CALC_RX = re.compile(r"\d+[.,]\d+\s*(?:доли|долей)?\s*ПДК", re.I)


def calc_candidates(text: str) -> list[str]:
    """Узел 4 (Opus): в расчётном ответе любое число с единицей и «N доли ПДК» в «стало» — кандидат в «расчётное
    значение без расчёта» (до расчёта это догадка ИИ). Т9: кандидат, а не приговор — см. calc_known."""
    _, pairs = _num_unit_pairs(text or "")
    out = sorted({c for c, f in pairs if f})
    out += sorted({m.group(0) for m in _PDK_CALC_RX.finditer(text or "")})
    return out


def _num_occurrences(text: str, canon: str) -> list[tuple[int, int, str, str]]:
    """Вхождения числа canon С ЕДИНИЦЕЙ в тексте: (начало, конец, как записано, семейство единицы)."""
    out = []
    for m in _NUM_TOK_RX.finditer(text or ""):
        t = re.sub(r"\s", "", m.group(0)).replace(",", ".")
        if (t.rstrip("0").rstrip(".") if "." in t else t) != canon:
            continue
        um = _UNIT_AFTER_RX.match(text[m.end(): m.end() + 14])
        if um:
            out.append((m.start(), m.end(), m.group(0), um.lastgroup or ""))
    return out


def _same_context_in_text(canon: str, fam: str, shall: str, s: int, e: int, text: str) -> bool:
    """То же число с той же основой единицы есть в тексте В ТОМ ЖЕ ОКРУЖЕНИИ, что и вхождение [s, e) в «стало»
    (≥ 2 общих значимых слова в ±120 знаков) — как _same_context_in_volume, но для любого текста (Т9)."""
    if not text:
        return False
    from ..output.docx_writer import _sig_words
    near = _sig_words(shall[max(0, s - 120): e + 80])
    if len(near) < 2:
        return False
    for p, _e2, _raw, f in _num_occurrences(text, canon)[:300]:
        if f == fam and len(near & _sig_words(text[max(0, p - 120): p + 80])) >= 2:
            return True
    return False


def calc_known(x, shall: str, *, known: str = "", toks: list[str] | None = None, texts: dict[str, str] | None = None,
               project: str | None = None, pk: str | None = None) -> bool:
    """Т9 (приёмка Т9-А: №34 «2/25/435», №35 «3/50», №55 «7», №61 «1», №62 «48/80», №70 «75/82/48/…»): число
    «стало» расчётного ответа — НЕ догадка ИИ, если то же число с той же единицей уже есть рядом с тем же смыслом
    (≥ 2 общих значимых слова в ±120 знаков, как _same_context_in_volume): в контексте ответа (known — замечание,
    «было», источники, справка по ПК), в томе-адресате или в базе проекта своего ПК; характерное число (≥ 4 значащих
    цифр) — и без окружения. Так ИИ переписал в «стало» существующий текст тома («на высоте 2 м», «шириной 7 м»,
    «работает суммарно 1 час», показатели ПК из ПОС) — это не результат несделанного расчёта. Догадкой остаётся
    число, которого в контексте нет (6.2 №40: «68 шт.» = 39 + 29 из «было» — пересчитал ИИ). Должно подтверждаться
    КАЖДОЕ вхождение числа с единицей: одно вхождение из тома не оправдывает второе — новое значение рядом."""
    sx = str(x)
    toks, texts = list(toks or []), texts or {}
    if re.search(r"[^\d.,\s]", sx):                      # «0,5 доли ПДК» — только дословно в контексте ответа
        flat = re.sub(r"\s+", " ", sx).lower()
        return bool(flat.strip()) and flat in re.sub(r"\s+", " ", known or "").lower()
    occ = _num_occurrences(shall, sx)
    if not occ:
        return False
    whole_pairs: set | None = None
    for s, e, raw, fam in occ:
        if _same_context_in_text(sx, fam, shall, s, e, known):
            continue
        if toks and _same_context_in_volume(sx, fam, raw, shall, toks, texts):
            continue
        if specific_number(sx):
            if whole_pairs is None:
                whole_pairs = _num_unit_pairs("\n".join(texts.get(t) or "" for t in toks))[1]
                if project:
                    try:
                        whole_pairs = whole_pairs | project_number_pairs(project)[1]
                    except Exception:  # noqa: BLE001 — нет кэша поиска
                        pass
            if (sx, fam) in whole_pairs:
                continue
        if project and _project_context_confirms(project, sx, fam, raw, shall, pk):
            continue
        return False
    return True


def calc_guesses(text: str, **kw) -> list[str]:
    """Расчётные числа-догадки ИИ в «стало» расчётного ответа: кандидаты (calc_candidates) без тех, что уже есть
    в контексте ответа, томе-адресате или базе проекта (calc_known). kw — как у calc_known."""
    return [x for x in calc_candidates(text) if not calc_known(x, text, **kw)]


_ELLIPSIS_RX = re.compile(r"…|\.{3,}")


def was_windows(was: str, toks: list[str], texts: dict[str, str], margin: int = 1500) -> list[str]:
    """Т9 (№43): «было», сокращённое многоточием («Мероприятия … № 13-3005/178 …»), — текст тома вокруг найденного
    «было» (от начала первой части до конца последней, ± margin знаков): реквизиты, которые «стало» берёт из
    вырезанной части «было», — текст самого заменяемого места, а не выдумка. Без многоточия — [] (окрестность для
    чисел строится в _reflag отдельно)."""
    if not was or not _ELLIPSIS_RX.search(was):
        return []
    parts = [p for p in _ELLIPSIS_RX.split(was) if len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", p)) >= 3]
    if not parts:
        return []

    def _rx(p: str, tail: bool) -> "re.Pattern":
        w = re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", p)
        w = w[-6:] if tail else w[:6]
        return re.compile(r"[\W_]+".join(re.escape(x) for x in w), re.I)
    first, last = _rx(parts[0], False), _rx(parts[-1], True)
    out: list[str] = []
    for t in toks:
        text = texts.get(t) or ""
        for m in list(first.finditer(text))[:3]:
            m2 = last.search(text, m.end(), m.end() + 6000) if len(parts) > 1 else None
            end = m2.end() if m2 else m.end()
            out.append(text[max(0, m.start() - margin): end + margin])
    return out


def number_label_spans(text: str, label: str) -> list[tuple[int, int]] | None:
    """Т9 (для пометок в сдаточных, answers_table): где в тексте стоит ИМЕННО то значение, что названо меткой
    детектора с подписью. «2 (служащих — 2)» — только «2» после подписи «служащих» (не «в 2 смены», не «ПК 2»;
    и перед запятой: «служащих — 2,»); «120 (пикетаж км 41+120)» — весь пикет «км 41+120». → [(начало, конец)]
    (пометку ставить после конца); None — метка без подписи (искать по числу и единице, как раньше)."""
    lab = str(label or "").strip()
    pm = _PICKET_LABEL_RX.search(lab)
    if pm:
        key = _picket_key(pm.group(1), pm.group(2))
        return [(m.start(), m.end()) for m in _PICKET_RX.finditer(text or "")
                if _picket_key(m.group("k") or m.group("k2"), m.group("m") or m.group("m2")) == key]
    lt = _LABELLED_TAG.match(lab)
    if lt:
        c, word = lt.group(1), lt.group(2).lower().replace("ё", "е")
        masked = _mask_not_values(text or "")
        out = []
        for m in re.finditer(r"(?<![\d.,])" + re.escape(c) + r"(?!\d|[.,]\d)", masked):
            w = _num_label(masked, m.start(), m.end())
            if w and w.lower().replace("ё", "е") == word:
                out.append((m.start(), m.end()))
        return out
    return None


_TOP_REF_RX = re.compile(r"см\.\s*поле|edit_shall|см\.\s*(?:общ\w*|выше)", re.I)


def foreign_pk_flags(a: dict, pp: dict[str, dict], project: str | None = None) -> list[str]:
    """Показатели чужого ПК по ответу (Т8, B6б): правка по тому — своим ПК; СВОДНОЕ «стало» ответа на
    несколько томов проверяется для каждого тома, куда оно уйдёт (docx_writer._volume_answers: в том
    без своей правки или со ссылкой «см. поле edit_shall») — №70: сводное «стало» с показателями всех
    трёх ПК; правки по томам есть — в тома оно не идёт, флаг не нужен."""
    tvs = [str(t) for t in (a.get("target_volumes") or [])]
    shall = a.get("edit_shall") or ""
    ve = a.get("volume_edits") or {}
    out: list[str] = []
    if len(tvs) == 1:
        out += foreign_pk_values(shall, pk_of(tvs[0], project), pp)
    elif len(tvs) > 1 and shall.strip():
        for t in tvs:
            ed = ve.get(t)
            own = (ed.get("edit_shall") or "").strip() if isinstance(ed, dict) else ""
            if own and not (_TOP_REF_RX.search(own) and not _TOP_REF_RX.search(shall)):
                continue                                  # у тома своя правка — сводное поле туда не идёт
            # сводное поле по построению перечисляет все ПК — «своё значение рядом» его не оправдывает
            out += [f"том {t}: {x}" for x in foreign_pk_values(shall, pk_of(t, project), pp, own_ok=False)]
    for tok, ed in ve.items():
        if isinstance(ed, dict):
            out += [f"том {tok}: {x}" for x in foreign_pk_values(ed.get("edit_shall") or "", pk_of(str(tok), project),
                                                                 pp)]
    return list(dict.fromkeys(out))


def _is_oos_source(x: dict, oos_files: set[str]) -> bool:
    """Фрагмент из тома самого раздела ООС (ТОМ-АДРЕСАТ или «ПО ТЕМЕ» из его приложений). v0.58: приложение тома,
    названное в адресе замечания ({ПРИЛОЖЕНИЕ …}), — источник данных («согласно приложению 3.1»), не «текст с ошибкой»."""
    if str(x.get("tag") or "").startswith("ПРИЛОЖЕНИЕ"):
        return False
    return (str(x.get("tag") or "").startswith("ТОМ-АДРЕСАТ") or str(x.get("section") or "") == "OOS"
            or str(x.get("file") or "") in oos_files)


def _vol_tokens_of(text: str) -> set[str]:
    """Номера томов в «где править» — тем же правилом, что block1 (docx_writer._volume_tokens)."""
    try:
        from ..output.docx_writer import _volume_tokens
        return set(_volume_tokens(text or ""))
    except Exception:  # noqa: BLE001
        return {m.group(1) for m in _TOM_TOK_RX.finditer(text or "") if "." in m.group(1)}


# ─────────── v0.58b (приёмка Т13): заглушки вместо значений тома, данные в источниках, реквизиты, параметры ИЗА ───────────
# «+» — внутри слова: пикет «132+20» — одно значение (прогон 6, №74: было «132», «20» по отдельности)
_WIPE_TOK_RX = re.compile(r"\x00\d+\x00|\w+(?:[.,/\-‑–+]\w+)*")


def _ph_rx() -> "re.Pattern":
    """Заглушка «стало» — то же правило, что у «ПРАВКА НЕ ЗАВЕРШЕНА» (block1_answers._PLACEHOLDER_RX)."""
    from .block1_answers import _PLACEHOLDER_RX
    return _PLACEHOLDER_RX


def _dehyphen(t: str) -> str:
    """Цитата тома без переносов слов («дан-\\nные» → «данные»); переносы строк — пробелы."""
    t = re.sub(r"(?<=[а-яёa-z])[-‑]\s*\n\s*(?=[а-яёa-z])", "", t or "")
    return re.sub(r"\s+", " ", t)


def _wtoks(text: str) -> list[tuple[str, int, int]]:
    """Слова/числа текста: (ключ — строчные, ё→е, «,»→«.»; начало; конец)."""
    return [(m.group(0).lower().replace("ё", "е").replace(",", "."), m.start(), m.end())
            for m in _WIPE_TOK_RX.finditer(text or "")]


# доработка после проверки (№48, 27, 21, 44, 18): что считать затёртым значением и как его назвать эксперту.
# Реквизит/дата: «от 27.12.2025 № 2167», «01 марта 2022 г», «№ 717/14/15-П-2/ПОС1»
_WIPE_REQ_RX = re.compile(
    r"\d{1,2}\.\d{1,2}\.\d{2,4}|(?:№|N)\s*\d|\d{1,2}\s+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|"
    r"октябр|ноябр|декабр)\w*\s+\d{4}", re.I)
_WIPE_FKKO_RX = re.compile(r"(?<!\d)\d\s\d{2}\s\d{3}\s\d{2}\s\d{2}\s\d(?!\d)")
# номер раздела перед заголовком «3.2. Характеристика уровня …» — не значение
_WIPE_HEAD_NUM_RX = re.compile(r"(?<![\d.,])\d+(?:\.\d+)+\.?(?=\s+[А-ЯЁA-Z])")
# ссылка на таблицу/пункт/раздел/том/страницу («таблице 5.4», прогон 6 №38) — адрес, а не значение тома
_WIPE_REF_RX = re.compile(r"(?<![А-ЯЁа-яёA-Za-z])(?:ст|стать\w+|п|пп|пункт\w*|табл\w*|рис\w*|прил\w*|раздел\w*|"
                          r"подраздел\w*|глав\w*|том\w*|лист\w*|стр)\.?\s*№?\s*\d+(?:\.\d+)*", re.I)
# пикет «ПК170+47,06», «132+20» — одно значение
_WIPE_PICKET_RX = re.compile(r"(?<![\d.,])(?:ПК\s*)?\d{1,4}\+\d{2}(?:[.,]\d+)?(?![\d])", re.I)
# заглушка сама несёт значение («<5920 м>»): ИИ поставил значение под вопрос, а не стёр значение тома
_PH_VALUE_RX = re.compile(r"\s*(?:около|≈|~)?\s*-?\d[\d\s.,]*(?:\s*[A-Za-zА-Яа-яЁё°%³²/.]+){0,2}\s*")


def _plain_values(seg: str) -> list[tuple[int, int, str]]:
    """Числа-значения участка: (начало, конец, «число единица»). Не значения: коды ФККО, даты, шифры, номера пунктов
    и разделов (маски _mask_not_values), цифры в названии марки/шифра («LED-100», «ВР20», «W1», «2/ТКР», «4000К» —
    вплотную к букве), минус перед числом — со значением («-10,8»); пикет «ПК170+47,06» — одно значение."""
    out = [(m.start(), m.end(), m.group(0)) for m in _WIPE_PICKET_RX.finditer(seg)]
    masked = _WIPE_PICKET_RX.sub(lambda m: " " * len(m.group(0)), seg)
    masked = _WIPE_HEAD_NUM_RX.sub(lambda m: " " * len(m.group(0)), _mask_not_values(masked))
    for m in _NUM_TOK_RX.finditer(masked):
        a_, b_ = m.start(), m.end()
        pre, pre2 = seg[a_ - 1: a_], seg[max(0, a_ - 2): a_ - 1]
        post = seg[b_: b_ + 2]
        if re.match(r"[A-Za-zА-Яа-яЁё_]", pre) or (pre in "-‑–" and pre and re.match(r"[A-Za-zА-Яа-яЁё]", pre2)) or \
                re.match(r"[A-ZА-ЯЁ_]|/[A-Za-zА-Яа-яЁё]", post):
            continue
        num = seg[a_: b_]
        if re.fullmatch(r"(?:19|20)\d{2}", num) and re.match(r"\s*(?:г\b|г\.|год)", seg[b_: b_ + 6]):
            continue                                      # год («на 2025 г.») — не значение (№10)
        if pre in "-−" and pre and (not pre2 or not re.match(r"[\wА-Яа-яЁё]", pre2)):
            num = "-" + num
        um = _UNIT_AFTER_RX.match(seg[b_: b_ + 14])
        unit = ""
        if um and seg[b_ + um.end(): b_ + um.end() + 1] != "/":      # «2,4 т/ куб. м» — не «2,4 т»
            unit = " " + um.group(0).strip()
        out.append((a_, b_, num + unit))
    return sorted(out)


def placeholder_wipes(was: str, shall: str) -> list[str]:
    """v0.58b (Т13, п. 2: №11, 17, 23, 36, 51, 55, 62): заглушка «стало» стоит на месте КОНКРЕТНОГО значения или
    реквизита «было» — «на высоте 2 м» → «на высоте <значение…> м», «от 28.02.2019 № 206» → «от <дата> № <номер>»,
    «5361 автомобилей» → «<значение…>»: «Принять все» затёрло бы верные данные тома. → значения «было», которые
    заглушка затирает (с единицей, если она стоит следом и осталась в «стало»); [] — нет. Сопоставление «было» и «стало»
    — по словам (difflib): заглушка — одно «слово» на месте участка «было» с цифрами.
    Доработка после проверки: (а) заглушка со значением внутри («<5920 м>», №27) — не затирание; (б) если в том же
    участке «стало» кроме заглушки стоит свой реквизит/дата (№48: «01 марта 2022 г» → «27.12.2025 № 2167 … <год>») или
    свои числа (№21: «Волна LED-100 76» → «FREGAT LED 100 (W1) 4000К <количество>»), значения «было» этого вида
    заменены значениями, а не заглушкой; (в) участок длиннее 3 слов (строка таблицы, перечень) — не кусок текста с
    обрывками распознавания («LED-100 œ 145 шт. (717/14/15 П2/ТКР.ВР2) 145 12800 …»), а отдельные значения («145 шт»,
    «12800», …) и коды ФККО («код ФККО 7 33 100 01 72 4»); номер раздела перед заголовком и однозначные номера строк
    без единицы — не значения."""
    if not (was or "").strip() or not (shall or "").strip():
        return []
    rx = _ph_rx()
    if not rx.search(shall):
        return []
    import difflib
    w = _dehyphen(was)
    sh = _dehyphen(shall)
    phs = [m.group(0) for m in rx.finditer(sh)]
    cnt = iter(range(10 ** 6))
    s = rx.sub(lambda m: f" \x00{next(cnt)}\x00 ", sh)
    wt, st = _wtoks(w), _wtoks(s)
    sm = difflib.SequenceMatcher(None, [k for k, _a, _b in wt], [k for k, _a, _b in st], autojunk=False)
    out: list[str] = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace" or not any(k.startswith("\x00") for k, _a, _b in st[j1:j2]):
            continue
        reg = wt[i1:i2]
        if not any(re.search(r"\d", k) for k, _a, _b in reg):
            continue                                  # заглушка вместо слов («<тип контейнера>») — не значение
        # (а) заглушки участка сами со значением («<5920 м>»)
        idx = [int(k.strip("\x00")) for k, _a, _b in st[j1:j2] if k.startswith("\x00")]
        if all(_PH_VALUE_RX.fullmatch(phs[i].strip("<>[]_ ")) for i in idx if i < len(phs)):
            continue
        seg_w = w[reg[0][1]: reg[-1][2]]
        seg_s = re.sub(r"\x00\d+\x00", " ", s[st[j1][1]: st[j2 - 1][2]])
        # (б) в «стало» участка — свои реквизиты / свои числа: значения «было» того же вида заменены, а не затёрты
        req_s = bool(_WIPE_REQ_RX.search(seg_s))
        plain_s = bool(_plain_values(seg_s))
        # единица следом в «было» (и та же в «стало»): «2» → «2 м»
        unit_after = ""
        if i2 < len(wt) and j2 < len(st) and wt[i2][0] == st[j2][0]:
            um = _UNIT_AFTER_RX.match(w[wt[i2][1]: wt[i2][2]])
            if um and um.end() == wt[i2][2] - wt[i2][1]:
                unit_after = w[wt[i2][1]: wt[i2][2]]
        if len(reg) <= 3 and len(seg_w) <= 40:
            # короткий участок — значение/реквизит/шифр целиком («28.02.2019 № 206», «РОСС RU.CG04.H00023», «2»)
            is_req = bool(_WIPE_REQ_RX.search(seg_w))
            if (is_req and req_s) or (not is_req and plain_s and _plain_values(seg_w)):
                continue
            if not is_req and not re.search(r"\d", _WIPE_REF_RX.sub(" ", seg_w)):
                continue                                  # «таблице 5.4» — адрес, а не значение
            # слова строчными перед значением («январь), ℃ -10,8») — не значение; минус перед числом — значение
            k0 = 0
            while k0 < len(reg) - 1 and not re.search(r"\d", reg[k0][0]) and \
                    re.fullmatch(r"[а-яёa-z]+", w[reg[k0][1]: reg[k0][2]]):
                k0 += 1
            st0 = reg[k0][1]
            if k0 and w[st0 - 1: st0] in "-−" and w[st0 - 1: st0]:
                st0 -= 1
            lab = w[st0: reg[-1][2]].strip(" œ–—:;,(")      # «œ 6350 м» (тире из PDF), «… ПОС1) œ»
            if lab.count(")") > lab.count("("):
                lab = lab.rstrip(" )œ–—-:;,")
            unit = False
            if unit_after and lab and not re.search(r"[A-Za-zА-Яа-яЁё]$", lab.split()[-1]):
                lab += " " + unit_after
                unit = True
            # одни однозначные числа без единицы — номера пунктов списка «1) … 2) …» под «<перечень критериев>»
            if not unit and not any(len(re.sub(r"\D", "", k)) >= 2 for k, _a, _b in reg):
                continue
            labs = [lab] if lab else []
        else:
            # (в) длинный участок — отдельные значения
            labs = []
            if not req_s:
                labs += ["код ФККО " + m.group(0) for m in _WIPE_FKKO_RX.finditer(seg_w)]
            if not plain_s:
                vals = _plain_values(seg_w)
                seen: set[str] = set()
                for n_, (_a, _b, v) in enumerate(vals):
                    if n_ == len(vals) - 1 and unit_after and " " not in v and seg_w[_b:].strip() == "":
                        v += " " + unit_after
                    picket = "+" in v                     # «ПК 73+00» — значение целиком
                    core = re.sub(r"\s", "", v).upper() if picket else _cn(v.split(" ")[0].lstrip("-"))
                    if (not picket and len(re.sub(r"\D", "", v.split(" ")[0])) < 2 and " " not in v) or core in seen:
                        continue                          # номер строки/точки без единицы; повтор значения
                    seen.add(core)
                    labs.append(v)
            labs = labs[:6]
        for lab in labs:
            lab = re.sub(r"\s*œ\s*", " – ", lab).strip(" –")     # тире PDF-конверсии («ТКР.АД œВР20»)
            if lab and lab not in out:
                out.append(lab)
    return out


def _wipe_same(label: str, value: str) -> bool:
    """Затирание placeholder_wipes («2 м», «1990- 2019», «4.70») — о том же значении «было», что пара _fill_pairs_was
    («2», «1990-2019», «4.70»): без пробелов совпадают, или за значением в затирании только единица/буквы."""
    kl = re.sub(r"\s+", "", str(label or ""))
    kv = re.sub(r"\s+", "", str(value or ""))
    return bool(kv) and (kl == kv or (kl.startswith(kv) and not re.search(r"\d", kl[len(kv):])))


def _wipes_at_place(project: str | None, a: dict, tok: str, ed: dict | None, was: str, shall: str,
                    labels: list[str]) -> list[str]:
    """v0.59c, Т14в (мелочь, №11): затирание названо значением из «было» ИИ, которого НА СТРАНИЦЕ МЕСТА ПРАВКИ нет —
    «было» ИИ дословно стоит на другой странице (абзац стр. 35 тома 6.1, «версия 4.70»), а место правки (edit_was_src)
    — стр. 29, где «версия 4.6»; перечень/ТАБЛИЦА/Ответы повторяли «4.70» как «значение из тома». Когда страница места
    надёжна (_fill_place из edit_was_src), кэш страниц есть и значения «было» на странице места в его окружении нет:
    · значение на странице места по тем же словам-окружению однозначно (_value_by_ctx) → «4.6 (на месте правки, стр.
      29; в «было» ИИ — «4.70» со стр. 35)» — с единицей затирания, если она была («2 м» → «5 м»);
    · иначе честно: «в «было» ИИ — «4.70» со стр. 35; на месте правки (стр. 29) в том же окружении не найдено».
    Остальные затирания (значение стоит на странице места, страница ненадёжна или неизвестна, нет пары «заглушка ↔
    значение», нет кэша) — как были. Правило сверки — то же, что у подстановки _fill_from_was."""
    if not project or not labels or not (was or "").strip():
        return labels
    try:
        oos = oos_volumes(project, "OOS")
    except Exception:  # noqa: BLE001
        return labels
    vols = [tok] if tok else [str(t) for t in (a.get("target_volumes") or [])]
    files = [oos[v] for v in vols if v in oos]
    place = _fill_place(a, ed if tok else None, files, project)
    if not place or not place[2]:
        return labels
    pages = (_project_corpus(project).get("pages") or {})
    if (place[0], place[1]) not in pages:
        return labels
    ctx: dict[int, tuple[list[str], list[str], str]] = {}
    pairs = _fill_pairs_was(was, shall, calc=calc_real(a.get("calc_task")), ctx=ctx)
    if not pairs:
        return labels
    _pref, full = _was_verbatim_pages(project, [k for k, _a, _b in _wtoks(_dehyphen(was))], files)
    text, toks = _fill_page_toks(project, place[0], place[1])
    keys = [k for k, _a, _b in toks]
    other = sorted({pg for f, pg in full if (f, pg) != (place[0], place[1])})
    where_was = (" со стр. " + ", ".join(str(p) for p in other)) if other else ""
    out: list[str] = []
    for lab in labels:
        idx = [i for i, (v, _fam) in pairs.items() if _wipe_same(lab, v)]
        if len(idx) != 1:
            out.append(lab)
            continue
        val = pairs[idx[0]][0]
        before, vkeys, after = ctx.get(idx[0]) or ([], [], "")
        if not vkeys or _was_on_page(keys, before, vkeys, after):
            out.append(lab)                               # значение стоит на странице места — затирание честное
            continue
        here = _value_by_ctx(text, toks, before, vkeys, after, val)
        if here:
            kl, kv = re.sub(r"\s+", "", lab), re.sub(r"\s+", "", val)
            unit = kl[len(kv):] if kl.startswith(kv) else ""
            out.append(f"{here}{(' ' + unit) if unit else ''} (на месте правки, стр. {place[1]}; "
                       f"в «было» ИИ — «{lab}»{where_was})")
        else:
            # ревизия Т14в: не «его нет» (проверено лишь то же окружение слов, как у _fill_from_was — значение на странице
            # может стоять в пересказанных ИИ словах), а честно про то, что проверялось
            out.append(f"в «было» ИИ — «{lab}»{where_was}; на месте правки (стр. {place[1]}) в том же окружении не найдено")
    return out


def wipes_for_volume(project: str | None, a: dict, tok: str, was: str, shall: str) -> list[str]:
    """v0.59c, Т14в (ревизия): затирания ОДНОГО «стало» (правка по тому tok или верхнее «стало» при tok «») — то же
    правило, что у answer_wipes(a, project), но без сводки по томам: для перечня/PDF/КОРР и «Что сделать», где
    docx_writer.plan_corrections считает placeholder_wipes сам по (was, shall) и у №11 пишет «4.70» рядом с честным
    полем ответа «4.6 (на месте правки, стр. 29; …)». Без project — ровно placeholder_wipes(was, shall)."""
    labels = placeholder_wipes(was, shall)
    if labels and project:
        ve = a.get("volume_edits") or {}
        ed = ve.get(tok) if tok and isinstance(ve.get(tok), dict) else None
        try:
            labels = _wipes_at_place(project, a, tok, ed, was, shall, labels)
        except Exception:  # noqa: BLE001 — уточнение подписи вторично, затирание остаётся
            pass
    return labels


def answer_wipes(a: dict, project: str | None = None) -> list[str]:
    """placeholder_wipes по всем «стало» ИИ, которые проверяются (checked_shalls; «стало» эксперта — его решение),
    каждое — со своим подтверждённым «было» (правка по тому — со своим; непроверенный пересказ ИИ — не «было»).
    Одно значение в нескольких «стало» (верхнее и правки по томам 6.1–6.3 с одним текстом, прогон 6 №74) — один раз:
    без тома, если оно и в верхнем «стало», иначе «тома 6.1, 6.2: …».
    v0.59c, Т14в: с project затирание, значения которого на странице места правки нет, называется значением со
    страницы места / честно про конфликт (_wipes_at_place); без project — как раньше."""
    ve = a.get("volume_edits") or {}
    top_was = (a.get("edit_was") or "").strip() if a.get("was_verified") or not a.get("edit_was_unverified") else ""
    vols: dict[str, list[str]] = {}
    for tok, s, f in checked_shalls(a):
        if not s.strip() or reviewed_field(a, f):
            continue
        ed = ve.get(tok) if tok else None
        was = top_was
        if isinstance(ed, dict) and (ed.get("edit_was") or "").strip():
            was = ed["edit_was"]
        labels = placeholder_wipes(was, s)
        if labels and project:
            try:
                labels = _wipes_at_place(project, a, tok, ed if isinstance(ed, dict) else None, was, s, labels)
            except Exception:  # noqa: BLE001 — уточнение подписи вторично, затирание остаётся
                pass
        for x in labels:
            t = tok if tok and len(ve) > 1 else ""
            if t not in vols.setdefault(x, []):
                vols[x].append(t)
    out: list[str] = []
    for x, ts in vols.items():
        if "" in ts:
            out.append(x)
        else:
            out.append(("том " if len(ts) == 1 else "тома ") + ", ".join(ts) + ": " + x)
    return out


# заглушка без единицы — что в ней «названо»: марка/тип/модель (ищется название латиницей рядом со словом темы);
# «<название организации>» не ищется: кавычек в источниках много («Правил», «мусор строительный») — подсказка была бы шумом
_NAME_SLOT_RX = re.compile(r"марк|тип\b|модел", re.I)
# заглушка требует РАСЧЁТА («<значение по расчёту>») — дословно в источниках её значения нет
_CALC_SLOT_RX = re.compile(r"расч[её]т|пересч[её]т|рассчит", re.I)
# слова самих заглушек и общие — не тема значения («<значение по ведомостям объемов работ>»)
_SLOT_STOP = {"значе", "уточн", "данны", "ведом", "объем", "работ", "соотв", "указа", "требу", "получ", "резул",
              "расче", "пересч", "метод", "рекоме", "докум", "проек", "разде", "прило", "табли", "колич", "велич",
              "приня", "значи", "основ", "согла"}
# слова фразы перед заглушкой, которые темы не задают («Исходные данные для расчетов … представлены в Приложении»):
# №55 — «расчётная» совпала с «Расчетные нагрузки» ТКР, и «приведенная интенсивность» дорожной одежды (731 авт/сут)
# сошла за интенсивность движения
_SLOT_HEAD_STOP = {"приня", "равны", "соотв", "согла", "соста", "значе", "указа", "данны", "расче", "исход", "харак",
                   "прило", "предс", "основ", "разде", "табли", "пункт", "резул", "велич", "показ", "парам"}


def _slot_keys(text: str) -> set[str]:
    """Ключи темы: значимые слова (основа 5 букв, как _sig_words), аббревиатуры («ГВС», «ДЭС», «ИЗА» — короче 5 букв,
    _sig_words их теряет) и номера от 4 цифр (ИЗА № 5501)."""
    from ..output.docx_writer import _sig_words
    t = (text or "").replace("ё", "е").replace("Ё", "Е")      # «Объёмный» = «Объем»
    return _sig_words(t) | {x.lower() for x in re.findall(r"(?<![А-ЯЁA-Zа-яёa-z])[А-ЯЁ]{2,5}(?![А-ЯЁA-Zа-яёa-z])", t)} | \
        set(re.findall(r"(?<![\d.,])\d{4}(?!\d|[.,]\d)", t))


# интенсивность движения словами («5361 автомобилей в сутки») — та же единица, что «авт./сут» (avtday); общий
# _UNIT_FAMILIES не меняется (его правило «/» держат метки чисел во всех документах)
_INTENS_UNIT_RX = re.compile(r"^\s{0,2}(?:автомоб\w*|авт\.?)\s+в\s+сут\w*", re.I)


def _unit_fam_at(text: str, pos: int) -> tuple[str, str]:
    """(семейство единицы, как записана) сразу после позиции; нет — («», «»)."""
    um = _UNIT_AFTER_RX.match(text[pos: pos + 14])
    im = _INTENS_UNIT_RX.match(text[pos: pos + 30])
    if im and (not um or (um.lastgroup or "") != "avtday"):
        return "avtday", im.group(0).strip()
    return ((um.lastgroup or ""), um.group(0).strip()) if um else ("", "")


def _slot_words(shall: str, start: int, end: int, inner: str) -> tuple[set[str], set[str], str]:
    """Тема места без значения: ключи фразы перед ним (до 140 знаков в пределах предложения — для строки таблицы и
    шапка над ней) и ключи самой заглушки (без её служебных слов «значение по …»); семейство единицы (после места или
    внутри заглушки «<…, м³>")."""
    fam = _unit_fam_at(shall, end)[0]
    if not fam:
        for part in re.split(r"[,;]", inner)[1:]:
            um2 = _UNIT_AFTER_RX.match(part.strip())
            if um2:
                fam = um2.lastgroup or ""
                break
    head = shall[max(0, start - 140): start]
    cut = max(head.rfind(". "), head.rfind(";"))
    if cut >= 0 and cut < len(head) - 20:
        head = head[cut + 1:]
    years = {x for x in _slot_keys(head) if re.fullmatch(r"(?:19|20)\d{2}", x)}
    words = {x for x in _slot_keys(head) - years if x not in _SLOT_HEAD_STOP}
    # из заглушки — что за значение, без того, откуда его брать («<значение по данным дорожного управления>»: №55 —
    # «дорожного» совпало с «дорожной одежды» ТКР)
    what = re.split(r"\s(?:по|из|согласно|в\s+соответствии)\s", " " + inner + " ", maxsplit=1)[0]
    inner_w = {x for x in _slot_keys(what) if x not in _SLOT_STOP}
    return words, inner_w, fam


# v0.58, Т13в, п.5: откуда заглушка велит взять значение («<значение по разделу 3>», «<… по ПОС>», «<… по ТКР.АД том
# 3.1.1, стр. 24>») — подсказка «данные есть в источниках ответа» только из этого источника (№10: «<значение по разделу
# 3>», а подсказка — 25 % / 75 % со стр. 337 самого тома 6.1, ООС: замечание как раз оспаривает эти данные тома)
_SLOT_SRC_SPLIT_RX = re.compile(r"\s(?:по|из|согласно|в\s+соответствии\s+с)\s", re.I)
_SRC_SECTION_RX = re.compile(r"раздел\w*\s*(?:ПД\s*)?№?\s*(\d{1,2})(?![\d.])", re.I)
_SRC_VOLUME_RX = re.compile(r"том\w*\s*№?\s*(\d+(?:\.\d+)+)", re.I)
_SRC_ABBR_RX = re.compile(r"(?<![А-ЯЁA-Zа-яёa-z])([А-ЯЁ]{2,6})(?![А-ЯЁа-яё])")
_SRC_ABBR_GENERIC = {"РФ", "ГОСТ", "СП", "СНИП", "СН", "РД", "ПДК", "ИЗА", "ДЭС", "ГВС", "ПК", "ФККО", "ООПТ", "ЗВ",
                     "ВРИ", "ТБО", "ТКО", "НВОС", "ЗК", "ВК", "ЛК", "ФЗ"}
_LAB_VOL_RX = re.compile(r"(?i)том\s*(\d+(?:\.\d+)*)")


def _slot_source_ok(inner: str, lab: str) -> bool | None:
    """Источник, названный в заглушке, против подписи страницы-источника («том 6.1, стр. 337», «ПОС1_том 5.1.3, стр.
    100»): раздел (первая цифра номера тома), том, сокращение раздела («ПОС», «ТКР»). True — тот источник, False —
    другой, None — заглушка источника не называет (или называет то, что по подписи не проверить)."""
    parts = _SLOT_SRC_SPLIT_RX.split(" " + (inner or "") + " ", maxsplit=1)
    if len(parts) < 2:
        return None
    src = parts[1]
    vm = _LAB_VOL_RX.search(lab or "")
    lab_vol = vm.group(1) if vm else ""
    checks: list[bool] = []
    vols = _SRC_VOLUME_RX.findall(src)
    if vols:
        checks.append(any(lab_vol == v or lab_vol.startswith(v + ".") for v in vols))
    else:
        secs = _SRC_SECTION_RX.findall(src)
        if secs:
            checks.append(bool(lab_vol) and lab_vol.split(".")[0] in secs)
    abbrs = [x for x in _SRC_ABBR_RX.findall(src) if x not in _SRC_ABBR_GENERIC]
    if abbrs and not vols:
        checks.append(any(x in (lab or "") for x in abbrs))
    if not checks:
        return None
    return any(checks)


# v0.58, Т13в, п.5: подпись числа в странице-источнике — слова от предыдущего числа (или начала фразы) до него
# («Максимальное количество работающих 48 чел.», «доля грузовых … в транспортном потоке 25%»); у числа без подписи
# перед ним («Рабочие 84,5% 41 чел.» — у 41 подпись «Рабочие» стоит перед 84,5 %) — слова после него до следующего
# числа. Окно ±120 знаков брало подпись соседнего значения (№51: «41 чел.», «5 чел.» — рабочие и ИТР — при заглушке
# «максимальное количество работающих»)
_LABEL_CUT_RX = re.compile(r";|\.\s+(?=[А-ЯЁA-Z])")


def _value_label(masked: str, s: int, e: int) -> str:
    prev = None
    for m in _NUM_TOK_RX.finditer(masked, max(0, s - 120), s):
        prev = m
    left = masked[(prev.end() if prev else max(0, s - 120)): s]
    cuts = list(_LABEL_CUT_RX.finditer(left))
    if cuts:
        left = left[cuts[-1].end():]
    if re.search(r"[А-Яа-яЁёA-Za-z]{3,}", left):
        return left
    nxt = _NUM_TOK_RX.search(masked, e, min(len(masked), e + 60))
    right = masked[e: nxt.start() if nxt else min(len(masked), e + 60)]
    cut = _LABEL_CUT_RX.search(right)
    return right[:cut.start()] if cut else right


def _num_in(c: str, text: str) -> bool:
    return any(_cn(m.group(0)) == _cn(c) for m in _NUM_TOK_RX.finditer(text or ""))


def placeholder_data(a: dict, src: list[tuple[str, str]], *, limit: int = 4, confirm: str | None = None,
                     topics: list | None = None) -> list[str]:
    """v0.58b (Т13, п. 3: №12, 33, 44 …): данные для места без значения в «стало» ЕСТЬ в источниках ответа (задание
    расчётчику, страницы-источники), а ИИ оставил заглушку / «принята в соответствии с …» и пишет «данных нет».
    Место — заглушка «<…>» или заявление без самого значения (block1._SHALL_NOVALUE_RX). Кандидат — значение той же
    единицы рядом (±120 знаков) с ≥ 2 ключами темы места (в задании расчётчику — с одним: оно всё про замечание);
    заглушка-название (марка/тип/модель) — строка источника со словом самой заглушки и названием латиницей;
    номера ИЗА места — их строки в таблице параметров источников. Значения самого «было» — не «данные из источников»
    (это затирание, shall_placeholder_wipes). → [«0,213467 м3/с (задание расчётчику)», «Монтаж светодиодного
    светильника FREGAT LED шт 13 (ТКР.НО_том 3.4.2, стр. 49)»]: эксперту — подставить значение, а не искать заново."""
    from .block1_answers import _SHALL_NOVALUE_RX
    rx = _ph_rx()
    out: list[str] = []
    calc = str(a.get("calc_task") or "")
    # из задания расчётчику (его пишет ИИ) — только числа, которые есть в источниках ответа / томе (confirm — их полный
    # текст; №12: Qог 0,213467 — из прил. 3.1 тома, стр. 183); без confirm — как есть
    pool = ([("задание расчётчику", calc)] if calc.strip() else []) + list(src or [])
    was_all = "\n".join([str(a.get("edit_was") or "")] + [str(ed.get("edit_was") or "") for ed in
                                                         (a.get("volume_edits") or {}).values() if isinstance(ed, dict)])
    for _tok, shall, f in checked_shalls(a):
        if not shall.strip() or _expert_field(a, f):
            continue
        slots = [(m.start(), m.end(), m.group(0).strip("<>[]_ "), False) for m in rx.finditer(shall)]
        slots += [(m.start(), m.end(), "", True) for m in _SHALL_NOVALUE_RX.finditer(shall.replace("ё", "е"))]
        for start, end, inner, novalue in slots:
            # номера ИЗА места — по порядку в тексте (множество ключей порядка не держит: подсказки менялись от
            # запуска к запуску)
            iza_nums = list(dict.fromkeys(re.findall(r"(?<![\d.,])\d{4}(?!\d|[.,]\d)",
                                                     shall[max(0, start - 140): end] if not novalue else
                                                     shall[start: end])))
            iza_nums = [x for x in iza_nums if not re.fullmatch(r"(?:19|20)\d{2}", x)]
            if novalue:                                   # «Высота источников … № 6509 … принята в соответствии с …»
                words, inner_w = _slot_keys(shall[start: end]) - _SLOT_HEAD_STOP, set()
                pm = _IZA_PARAM_RX.search(shall[start: end])
                fam = (_IZA_UNIT.get(pm.group(1).lower(), ("",))[0] if pm else "")
            else:
                words, inner_w, fam = _slot_words(shall, start, end, inner)
            name_slot = bool(inner) and bool(_NAME_SLOT_RX.search(inner))
            topic = words | inner_w
            best: list[tuple[int, str]] = []
            for lab, text in pool:
                need = 1 if lab == "задание расчётчику" else 2
                # v0.58, Т13в, п.5: заглушка называет источник («<значение по разделу 3>») — страница другого раздела
                # не подсказка (задание расчётчику — о самом замечании, его числа сверены с источниками)
                if need == 2 and _slot_source_ok(inner, lab) is False:
                    continue
                # заявление без значения («Высота … принята в соответствии с …») — только строки ИЗА: числа исходных
                # данных («средняя высота 110 м над уровнем моря») — о другом; «<значение по расчёту>» — не ищется
                if fam and len(topic) >= need and not novalue and not _CALC_SLOT_RX.search(inner):
                    masked = _mask_not_values(text)
                    for nm in _NUM_TOK_RX.finditer(masked):
                        nf, unit = _unit_fam_at(masked, nm.end())
                        if not nf or nf.split("_")[0] != fam.split("_")[0] or _num_in(nm.group(0), was_all) or \
                                (need == 1 and confirm is not None and not _num_in(nm.group(0), confirm)):
                            continue
                        # v0.58, Т13в, п.5: на странице-источнике тема — в ПОДПИСИ самого числа (_value_label), а не в
                        # окне ±120 знаков (там подпись соседнего значения); в задании расчётчику — как раньше
                        near = (text[max(0, nm.start() - 120): nm.end() + 60] if need == 1 else
                                _value_label(masked, nm.start(), nm.end()))
                        k = len(_slot_keys(near) & topic)
                        if k >= need:                     # задание расчётчику — первым: оно про это замечание
                            best.append((k + (20 if need == 1 else 0), f"{nm.group(0)} {unit} ({lab})"))
                if name_slot and inner_w:
                    for ln in re.split(r"\n(?=\s*\d|\s*[А-ЯЁ])|\|", text):
                        ln = re.sub(r"\s+", " ", ln).strip()
                        if 8 <= len(ln) <= 160 and _slot_keys(ln) & inner_w and re.search(r"[A-Z]{3,}", ln):
                            best.append((10 + len(_slot_keys(ln) & topic), f"«{ln[:90]}» ({lab})"))
                for n in [x for x in iza_nums if x in topic][:4]:
                    for r in iza_rows(n, text, limit=1):
                        best.append((4, f"ИЗА {n}: {' '.join(r[:8])} ({lab})"))
            best.sort(key=lambda x: -x[0])
            took = 0
            for _k, v in best:
                # одна и та же строка источника из разных фрагментов («…FREGAT LED шт 13» / «…FREGAT LED шт») — один раз
                key = _alnum_key_v(v.split(" (")[0])
                if any(key in _alnum_key_v(x.split(" (")[0]) or _alnum_key_v(x.split(" (")[0]) in key for x in out):
                    continue
                out.append(v)
                if topics is not None:
                    topics.append(topic)
                took += 1
                if took >= 3:
                    break
            if len(out) >= limit:
                return out[:limit]
    return out


def missing_data_contradiction(a: dict, found: list[str], topics: list[set]) -> str:
    """«Не хватает данных» ИИ о ТОЙ ЖЕ теме, для которой значение нашлось в источниках ответа (≥ 1 общий ключ темы
    места и текста «не хватает данных»: №12 «нет уточнённых значений объёма ГВС для ДЭС» — Qог 0,213467 м3/с есть) →
    текст пометки; «не хватает данных» о другом (№61: протяжённость трассы — а найдены концентрации) — «»."""
    md = re.sub(r"\s+", " ", str(a.get("missing_data") or "")).strip()
    if not md or not found:
        return ""
    mk = _slot_keys(md) - _SLOT_STOP - _SLOT_HEAD_STOP
    hits = [v for v, tp in zip(found, topics) if tp & mk]
    return ("«не хватает данных» противоречит источникам ответа — там есть: " + "; ".join(hits[:3])) if hits else ""


def data_hint_slot(a: dict, hint: str) -> str:
    """v0.58, Т13в, п.5 (повторная приёмка, №51): к какой заглушке «стало» относится подсказка «данные есть в
    источниках ответа». У №51 три заглушки: объёмы отходов «<значение по ведомостям объемов работ>» (м³, т) и
    «максимальному количеству работающих (<значение по ПОС> чел.)»; подсказка «48 чел (ПОС1_том 5.1.3, стр. 100)» —
    ко второй («Максимальное количество работающих 48 чел.»), а в причине стояла сразу после «заполнить поля
    («<значение по ведомостям объемов работ>»)» и читалась как «48 чел вместо объёмов». → текст заглушки той же
    единицы, что у подсказки; «» — заглушка в «стало» одна (и так ясно), подсказка без числа с единицей (строка ИЗА,
    марка), единицу не сопоставить или подходят разные заглушки."""
    nm = _NUM_TOK_RX.match(str(hint or "").strip())
    if not nm:
        return ""
    hf = _unit_fam_at(str(hint).strip(), nm.end())[0].split("_")[0]
    if not hf:
        return ""
    rx = _ph_rx()
    slots: list[tuple[str, str]] = []
    for _tok, shall, f in checked_shalls(a):
        if not shall.strip() or _expert_field(a, f):
            continue
        for m in rx.finditer(shall):
            inner = m.group(0).strip("<>[]_ ")
            slots.append((m.group(0).strip(), _slot_words(shall, m.start(), m.end(), inner)[2].split("_")[0]))
    if len({t for t, _ in slots}) < 2:
        return ""
    hit = list(dict.fromkeys(t for t, fam in slots if fam == hf))
    return hit[0] if len(hit) == 1 else ""


def data_hints_text(a: dict, hints: list, n: int) -> str:
    """Подсказки «данные есть в источниках ответа» для причины и сдаточных: первые n, у каждой — заглушка, к которой
    она относится (data_hint_slot), если заглушек в «стало» несколько: «48 чел (ПОС1_том 5.1.3, стр. 100) — для
    «<значение по ПОС>»»."""
    out = []
    for x in [str(h) for h in (hints or [])][:n]:
        try:
            slot = data_hint_slot(a, x)
        except Exception:                                 # подпись — не повод терять подсказку
            slot = ""
        out.append(x + (f" — для «{slot[:60]}»" if slot else ""))
    return "; ".join(out)


def _alnum_key_v(t: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", (t or "").lower().replace("ё", "е"))


# ─────────── v0.59 (приёмка Т13, «fill»): ПОДСТАНОВКА ЗНАЧЕНИЙ ВМЕСТО ЗАГЛУШЕК ИИ — без ИИ, на перепроверке ───────────
# Т13а: ИИ ставит заглушку «<…>» там, где значение ЕСТЬ — в самом «было» (№11: «РОСС RU.CG04.H00023», версия программы
# — на странице места правки «4.6», см. v0.59b ниже; №23: «от 28.02.2019 № 206»; №17: «27 м3») или в источниках ответа
# (№12: Qог 0,213467 м3/с из приложения 3.1 тома; №61: Свх 4500 мг/л / Свых 200 мг/л со стр. 70 тома 6.3). Флаги
# shall_placeholder_wipes / shall_data_in_sources это показывали, а подставлять приходилось эксперту. Теперь программа
# подставляет сама — только уверенные случаи, — записывает что/откуда (filled_values / filled_values_volume), хранит
# исходное «стало» ИИ (edit_shall_ai) и держит правку «не завершённой», пока эксперт подставленное не проверит.
FILL_HOW_WAS = "из «было»"
FILL_HOW_SRC = "из источника ответа"
# v0.59c, Т14в (ревизия): пометка записи «из «было»» без сверки со страницей места (кэша страниц тома не было) — в
# source («том 6.1, страница не сверена»), потому что потребители (answers_table.fill_source_text, docx_writer.filled_for
# копирует только пять ключей) печатают из записи ровно how/source/page; ключ "checked": false дублирует её для кода
FILL_UNCHECKED = "страница не сверена"
# заглушка сама говорит, что значение должно стать ДРУГИМ (пересчёт, уточнение, новое, перспектива) — старое значение
# «было» не возвращается: «<значение по пересчёту> т» (№17), «<уточнённое значение>» (№12), «<расчётное значение>» (№21)
_FILL_NEW_RX = re.compile(r"расч[её]т|пересч[её]т|рассчит|уточн|нов(?:ое|ый|ая|ые)|обновл|актуал|скоррект|перспект|"
                          r"измен|будущ|проектн", re.I)
# единицы РЕЗУЛЬТАТОВ расчёта (массы и объёмы отходов, выбросы, концентрации, плата, шум): в расчётном ответе такое
# значение из «было» не возвращается, если заглушка велит взять его из источника или «значение» вообще («<значение по
# ведомостям объемов работ> т», №62 — замечание как раз требует пересчитать количество); исходные данные (высота — м,
# температура, скорость, расход ГВС, реквизиты, годы, версии) и голые заглушки «<объем>», «<количество>» — возвращаются
_FILL_RESULT_FAMS = {"t", "kg", "mg", "m3", "m3year", "t_year", "g_s", "mg_m3", "mgl", "mgkg", "t_m3", "kg_m3", "rub",
                     "rub_t", "db", "tday", "m3_h", "m3_day"}
_FILL_PAGE_RX = re.compile(r"стр\.\s*(\d+)")


def _fill_value_text(seg: str) -> str:
    """Значение «было» для вставки: тире PDF-конверсии («œ») по краям — долой, внутри — «–»; разрыв «1990- 2019» →
    «1990-2019»; хвостовая пунктуация и незакрытая скобка («717/14/15-П-2/ПОС1) œ» → «717/14/15-П-2/ПОС1»)."""
    v = re.sub(r"^\s*œ\s*|\s*œ\s*$", "", seg or "")
    v = re.sub(r"\s*œ\s*", " – ", v)
    v = re.sub(r"(?<=\d)\s*[-‑–]\s+(?=\d)", "-", v)
    v = re.sub(r"\s+", " ", v).strip(" ,;:(–—")
    if v.count(")") > v.count("("):
        v = v.rstrip(" )–—-:;,")
    return v


def _value_start(w: str, reg: list) -> int:
    """Начало значения в участке «было» reg (как у placeholder_wipes): слова строчными перед числом («январь), ℃ -10,8»)
    — не значение, минус перед числом — значение."""
    k0 = 0
    while k0 < len(reg) - 1 and not re.search(r"\d", reg[k0][0]) and re.fullmatch(r"[а-яёa-z]+", w[reg[k0][1]: reg[k0][2]]):
        k0 += 1
    st0 = reg[k0][1]
    if st0 and w[st0 - 1: st0] in "-−":
        st0 -= 1
    return st0


def _fill_pairs_was(was: str, shall: str, *, calc: bool = False,
                    ctx: dict[int, tuple[list[str], list[str], str]] | None = None) -> dict[int, tuple[str, str]]:
    """Какие заглушки «стало» (индекс по порядку _ph_rx) стоят ОДИН К ОДНОМУ на месте значения/реквизита «было» →
    {индекс: (значение, семейство единицы)}. Правило — то же, что у placeholder_wipes (короткий участок: ≤ 3 слова,
    ≤ 40 знаков, с цифрой, не ссылка «таблице 5.4», не однозначный номер строки без единицы), и строже: участок «стало»
    — одна заглушка и ничего больше (иначе ИИ переписал участок, а не стёр значение), заглушка не велит взять другое
    значение (_FILL_NEW_RX), в расчётном ответе результат расчёта (единица из _FILL_RESULT_FAMS) не возвращается, если
    заглушка называет источник или «значение».
    v0.59b, Т14а: ctx (если передан словарь) получает окружение значения в «было» — {индекс: (до 3 слов перед значением,
    слова самого значения, слово после)} в ключах _wtoks — для сверки с текстом страницы места правки."""
    if not (was or "").strip() or not (shall or "").strip():
        return {}
    rx = _ph_rx()
    if not rx.search(shall):
        return {}
    import difflib
    w = _dehyphen(was)
    sh = _dehyphen(shall)
    ph_ms = list(rx.finditer(sh))
    phs = [m.group(0) for m in ph_ms]
    cnt = iter(range(10 ** 6))
    s = rx.sub(lambda m: f" \x00{next(cnt)}\x00 ", sh)
    wt, st = _wtoks(w), _wtoks(s)
    sm = difflib.SequenceMatcher(None, [k for k, _a, _b in wt], [k for k, _a, _b in st], autojunk=False)
    out: dict[int, tuple[str, str]] = {}

    def _one(idx: int, reg: list, last: bool, strict: bool = False, at: int = 0) -> None:
        """Одна заглушка (idx) против участка «было» reg (слова); last — за участком в «было» и «стало» одно слово;
        strict (несколько заглушек подряд, «<значение> <значение> <значение>» ← строка таблицы «12800 4380 6,35»):
        голое число без единицы — только под заглушкой «номер/дата/год/версия» («№ <номер>» ← «№ 206»); at — номер
        первого слова reg в «было» (для окружения ctx)."""
        if idx >= len(phs) or not reg or len(reg) > 3 or not any(re.search(r"\d", k) for k, _a, _b in reg):
            return
        inner = phs[idx].strip("<>[]_ ")
        if _PH_VALUE_RX.fullmatch(inner) or _FILL_NEW_RX.search(inner):
            return
        if strict and not _WIPE_REQ_RX.search(w[reg[0][1]: reg[-1][2]]) and \
                not _UNIT_AFTER_RX.match(w[reg[-1][1]: reg[-1][2]]) and not re.search(r"номер|дат|год|верси", inner, re.I):
            return
        full = w[reg[0][1]: reg[-1][2]]
        if len(full) > 40:
            return
        is_req = bool(_WIPE_REQ_RX.search(full))
        if not is_req and not re.search(r"\d", _WIPE_REF_RX.sub(" ", full)):
            return                                        # «таблице 5.4» — адрес, а не значение
        seg_w = w[_value_start(w, reg): reg[-1][2]]
        # доработка после проверки (№55): точка сокращения «2045 г.» — часть значения (слова-токены её не берут), иначе
        # «стало» получится «на 2045 г: …» вместо «на 2045 г.:»; не берётся, когда точка уже стоит в «стало» за заглушкой
        end = reg[-1][2]
        if w[end: end + 1] == "." and re.fullmatch(r"[а-яё]{1,4}", reg[-1][0]) and \
                sh[ph_ms[idx].end(): ph_ms[idx].end() + 1] != ".":
            seg_w = w[_value_start(w, reg): end + 1]
        # заглушка называет ИСТОЧНИК («<значение по справке № 7794>», «<… по данным дорожного управления>»): это тот же
        # документ, по которому значение стоит в томе (его слова есть в «было» — «<значение по МРР-2017>» при
        # «реализующему приложения МРР-2017»), или НОВЫЙ (№53: справка ЦГМС неактуальна, №55: данные запрошены) —
        # тогда старое значение не возвращается; и в любом ответе результат расчёта «по источнику» не возвращается
        sp = _SLOT_SRC_SPLIT_RX.split(" " + inner + " ", maxsplit=1)
        names_src = len(sp) > 1
        if names_src:
            keys = _slot_keys(sp[1]) - _SLOT_STOP - _SLOT_HEAD_STOP
            if not keys or not (keys & _slot_keys(w)):
                return
        # единица следом в «было» и та же в «стало» («2» → «2 м»): семейство — для правила результатов расчёта
        fam = ""
        unit_after = False
        if last:
            um = _UNIT_AFTER_RX.match(w[wt[i2][1]: wt[i2][2]])
            if um and um.end() == wt[i2][2] - wt[i2][1]:
                fam, unit_after = (um.lastgroup or ""), True
        if not fam:
            nm = _NUM_TOK_RX.search(seg_w)
            if nm:
                fam = _unit_fam_at(seg_w, nm.end())[0]
        if not unit_after and not is_req and not any(len(re.sub(r"\D", "", k)) >= 2 for k, _a, _b in reg):
            return                                        # однозначный номер строки/пункта без единицы
        if fam.split("_")[0] in _FILL_RESULT_FAMS and \
                (names_src or (calc and re.search(r"значен|результ|итог", inner, re.I))):
            return
        val = _fill_value_text(seg_w)
        if val:
            out[idx] = (val, fam)
            if ctx is not None:
                nxt = at + len(reg)
                ctx[idx] = ([k for k, _a, _b in wt[max(0, at - 3): at]], [k for k, _a, _b in reg],
                            wt[nxt][0] if nxt < len(wt) else "")

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "replace" or not all(k.startswith("\x00") for k, _a, _b in st[j1:j2]):
            continue                                      # участок «стало» — только заглушки, без своих слов ИИ
        idxs = [int(k.strip("\x00")) for k, _a, _b in st[j1:j2]]
        same_after = i2 < len(wt) and j2 < len(st) and wt[i2][0] == st[j2][0]
        if len(idxs) == 1:
            _one(idxs[0], wt[i1:i2], same_after, at=i1)   # одна заглушка — на месте значения из ≤ 3 слов
        elif len(idxs) == i2 - i1:
            for n_, idx in enumerate(idxs):               # «от <дата> № <номер>» ← «от 28.02.2019 № 206»: по одному
                _one(idx, wt[i1 + n_: i1 + n_ + 1], same_after and n_ == len(idxs) - 1, strict=True, at=i1 + n_)
    return out


def _page_of_text(project: str | None, probe: str, files: list[str]) -> int | str:
    """Страница кэша поиска (bm25_corpus.pkl), где в файлах files встречается текст probe (первые 8 слов, по
    границам слов); нет кэша / не нашлось / нашлось на разных страницах разных файлов — «»."""
    words = re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", probe or "")[:8]
    if len(words) < 4 or not project:
        return ""
    rx = re.compile(r"[\W_]+".join(re.escape(x) for x in words), re.I)
    pages = (_project_corpus(project).get("pages") or {})
    hits = sorted({pg for (f, pg), chunks in pages.items() if f in files and rx.search("\n".join(chunks))})
    return hits[0] if len(hits) == 1 else ""


# ─────────── v0.59b, Т14а (п. 1): значение из «было» — только если оно стоит в томе НА СТРАНИЦЕ МЕСТА ПРАВКИ ───────────
# №11: «было» ИИ — дословный абзац со стр. 35 тома 6.1 (период эксплуатации, «версия 4.70»), а место правки — стр. 29
# (период реконструкции, «версия 4.6»); verify_was (3-граммы, 0,91) и _locate_in_hits (первые 80 знаков) этого не видят,
# и программа подставила «4.70» без страницы (текст «было» нашёлся на двух страницах). Теперь: страница места —
# edit_was_src («стр. 29») или единственная страница, где «было» стоит дословно; значение подставляется, если оно есть
# на этой странице в том же окружении (1–3 слова перед ним и слово после); если «было» не дословное — берётся значение с
# той же страницы по тем же словам-окружению («МРР-2017 œ версия» → «4.6»), когда оно там одно; иначе заглушка остаётся.
# Доработка после двух проверок v0.59b (R13, R3, R9): «было» ИИ, стоящее ДОСЛОВНО на одной странице, но не на странице
# места (№11 на примере: «было» = абзац стр. 35 целиком, место — стр. 29) — КОНФЛИКТ: значение «было», которого на
# странице места нет, не подставляется и не заменяется по окружению (у №11 «<версия программы>» остаётся заглушкой, три
# остальных значения стоят и на стр. 29 — подставляются со стр. 29); замена по окружению — только когда «было» не
# дословное ни на одной странице и страница места — из edit_was_src (не из текста ИИ «где править»); «(стр. N)» из
# «где править» слабее дословной страницы «было» (ИИ пишет номер листа вместо страницы PDF); правка по тому без своего
# «было» берёт страницу места верхнего «было» (как берёт и само «было»).
def _fill_page_toks(project: str | None, file: str, pg: int) -> tuple[str, list[tuple[str, int, int]]]:
    """Текст страницы кэша поиска без переносов (как «было» в _fill_pairs_was) и его слова (_wtoks)."""
    pages = (_project_corpus(project).get("pages") or {}) if project else {}
    text = _dehyphen("\n".join(pages.get((file, pg)) or []))
    return text, _wtoks(text)


def _seq_find(keys: list[str], seq: list[str]) -> list[int]:
    """Начала всех вхождений последовательности слов seq в keys."""
    if not seq or len(seq) > len(keys):
        return []
    first, n = seq[0], len(seq)
    return [i for i in range(len(keys) - n + 1) if keys[i] == first and keys[i: i + n] == seq]


def _was_start_pages(project: str | None, was: str, file: str) -> list[int] | None:
    """v0.62 (A-01): страницы файла, на которых стоит НАЧАЛО цитаты «было» (первые 8 слов подряд, без переносов) — по
    кэшу страниц проекта. None — сверить нечем (нет проекта / кэша / страниц файла, цитата короче 4 слов)."""
    if not project or not file:
        return None
    keys = [k for k, _a, _b in _wtoks(_dehyphen(was or ""))][:8]
    if len(keys) < 4:
        return None
    rec = _project_corpus(project)
    pages = rec.get("pages") or {}
    if not pages:
        return None
    cache = rec.setdefault("_page_word_keys", {})
    needle = " " + " ".join(keys) + " "
    out: list[int] = []
    seen = False
    for (f, pg), chunks in pages.items():
        if f != file:
            continue
        seen = True
        ck = (f, pg)
        if ck not in cache:
            cache[ck] = " " + " ".join(k for k, _a, _b in _wtoks(_dehyphen("\n".join(chunks)))) + " "
        if needle in cache[ck]:
            out.append(pg)
    return sorted(out) if seen else None


def _fix_was_src_page(project: str | None, a: dict) -> bool:
    """v0.62 (A-01): страница «было» сохранённого ответа взята со страницы найденного чанка, а цитата лежит в приклеенном
    соседе (№50 на примере: «стр. 94» при цитате на стр. 95; №64: «стр. 78» при стр. 77). Если по кэшу страниц начало
    цитаты стоит ровно на одной странице того же файла, и она СОСЕДНЯЯ (признак склейки; дальняя страница — другой
    случай: абзац повторяется в томе, №11, это решает подстановка), — страница в edit_was_src и тот же номер в скобках
    «где править» исправляются (прежнее место — в edit_was_src.page_fixed_from). Поле «где править», которое правил
    эксперт, не трогается. → изменено ли."""
    src = a.get("edit_was_src")
    was = (a.get("edit_was") or "").strip()
    if not isinstance(src, dict) or not was or src.get("page_ok"):
        return False
    loc = str(src.get("loc") or "").strip()
    m = re.fullmatch(r"стр\. (\d+)", loc)
    if not m:
        return False
    sp = _was_start_pages(project, was, str(src.get("file") or ""))
    if not sp or len(sp) != 1 or abs(sp[0] - int(m.group(1))) != 1:
        return False
    new = f"стр. {sp[0]}"
    src["page_fixed_from"] = loc
    src["loc"] = new
    src["page_ok"] = True
    el = str(a.get("edit_location") or "")
    if not _expert_field(a, "edit_location"):
        m2 = re.search(r"\((?:«было»:\s*(?:том\s+[\d.]+,\s*)?)?" + re.escape(loc) + r"\)", el)
        if m2:
            a["edit_location"] = el[:m2.start()] + m2.group(0).replace(loc, new) + el[m2.end():]
    return True


def _was_src_normalize(project: str | None, a: dict) -> bool:
    """v0.62 (A-13): edit_was_src, записанный перепроверкой в прежнем виде {"file": "том 6.1", "loc": ""} (№5, 18, 23, 62
    на примере), — в виде ответа ИИ: имя файла тома и страница, где стоит начало цитаты (если она одна по кэшу страниц).
    Нет проекта / тома / кэша — как было. → изменено ли."""
    src = a.get("edit_was_src")
    if not isinstance(src, dict) or not project:
        return False
    m = re.fullmatch(r"том (\d+(?:\.\d+)*)", str(src.get("file") or "").strip())
    if not m or str(src.get("loc") or "").strip():
        return False
    try:
        fname = oos_volumes(project, "OOS").get(m.group(1)) or ""
    except Exception:  # noqa: BLE001
        fname = ""
    if not fname:
        return False
    src["file"] = fname
    sp = _was_start_pages(project, a.get("edit_was") or "", fname)
    if sp and len(sp) == 1:
        src["loc"] = f"стр. {sp[0]}"
        src["page_ok"] = True
    return True


def was_note(loc: str, src: dict) -> str:
    """v0.62 (A-04/A-05): скобка страницы цитаты «было» для «где править»: «(«было»: стр. 29)»; адрес называет
    несколько томов — «(«было»: том 6.1, стр. 70)» (том — файла, где найдена цитата)."""
    page = str((src or {}).get("loc") or "")
    vt = volume_token(str((src or {}).get("file") or ""))
    if vt and len(_vol_tokens_of(loc or "")) > 1:
        return f"(«было»: том {vt}, {page})"
    return f"(«было»: {page})"


def _was_note_volume(a: dict) -> bool:
    """v0.62 (A-05): сохранённый ответ, адрес на несколько томов со скобкой прежнего вида «(стр. 70)» (страница одного
    тома, приписанная ко всем — №73 на примере: «Том 6.1, 6.2, 6.3, п. 4.4 (стр. 70)», стр. 70 — только у тома 6.1) →
    «(«было»: том 6.1, стр. 70)». Только скобка, которую дописала программа (= странице edit_was_src), и не адрес
    эксперта. → изменено ли."""
    src = a.get("edit_was_src")
    el = str(a.get("edit_location") or "")
    if not isinstance(src, dict) or not el or _expert_field(a, "edit_location"):
        return False
    page = str(src.get("loc") or "").strip()
    old = f"({page})"
    if not page.startswith("стр.") or not el.rstrip().endswith(old) or len(_vol_tokens_of(el)) < 2:
        return False
    new = was_note(el, src)
    if new == f"(«было»: {page})":
        return False                                  # том файла не определился — не трогаем
    a["edit_location"] = el.rstrip()[: -len(old)] + new
    return True


def _fill_place(a: dict, ed: dict | None, files: list[str],
                project: str | None = None) -> tuple[str, int, bool] | None:
    """(файл, страница, надёжно) места правки: надёжно — страница из edit_was_src (программа сама нашла «было» в томе):
    у правки по тому — её edit_was_src, а без своего «было» (пустое или то же, что верхнее — fill берёт верхнее «было»)
    — верхний edit_was_src; ненадёжно — «(стр. N)» из «где править» (текст ИИ; у правки по тому без своего «было» —
    верхнее «где править»); файл — том правки (files); нет — None."""
    src, loc = None, ""
    if isinstance(ed, dict):
        src, loc = ed.get("edit_was_src"), str(ed.get("edit_location") or "")
        own_was = (ed.get("edit_was") or "").strip()
        if not own_was or own_was == (a.get("edit_was") or "").strip():
            if not isinstance(src, dict):
                src = a.get("edit_was_src")
            loc = loc or str(a.get("edit_location") or "")
    else:
        src, loc = a.get("edit_was_src"), str(a.get("edit_location") or "")
    if isinstance(src, dict):
        pm = _FILL_PAGE_RX.search(str(src.get("loc") or ""))
        f = str(src.get("file") or "")
        if pm and f in files:
            # v0.62 (A-01): страница edit_was_src бралась у найденного чанка, а цитата могла лежать в приклеенном соседе с
            # соседней страницы: начало «было» стоит не на ней, а ровно на одной СОСЕДНЕЙ странице — место там. Дальняя
            # страница (абзац повторяется в томе, №11) — прежнее правило конфликта; сверить нечем — как раньше
            if project and not src.get("page_ok"):
                _own = (ed.get("edit_was") or "").strip() if isinstance(ed, dict) else ""
                sp = _was_start_pages(project, _own or (a.get("edit_was") or ""), f)
                if sp and len(sp) == 1 and abs(sp[0] - int(pm.group(1))) == 1:
                    return f, sp[0], True
            return f, int(pm.group(1)), True
    if len(files) == 1 and loc:
        # доработка по проверке (R-A-08): «где» — для тома правки (docx_writer.loc_for_volume, как «Куда» в документах):
        # «(«было»: том 6.1, стр. 70)» не даёт стр. 70 томам 6.2 и 6.3 (№73, №1 на примере)
        try:
            from ..output.docx_writer import loc_for_volume
            loc = loc_for_volume(loc, volume_token(files[0])) or ""
        except Exception as e:  # noqa: BLE001
            print(f"[перепроверка] «где» для тома {files[0]}: {e}", flush=True)
    pm = _FILL_PAGE_RX.search(loc)
    if pm and len(files) == 1:
        return files[0], int(pm.group(1)), False
    return None


def _was_verbatim_pages(project: str | None, was_keys: list[str],
                        files: list[str]) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Страницы томов files, где стоит «было»: (где стоит его НАЧАЛО — первые 8 слов подряд; длинное «было» может
    переходить на следующую страницу — целиком его на одной странице нет, где стоит ДОСЛОВНО целиком). №11: абзац
    повторяется в периодах реконструкции (стр. 29) и эксплуатации (стр. 35) — начало на двух страницах, целиком — на одной.
    Короче 4 слов — ([], [])."""
    if not project or len(was_keys) < 4:
        return [], []
    pages = (_project_corpus(project).get("pages") or {})
    pref = was_keys[:8]
    out, full = [], []
    for (f, pg) in sorted(pages):
        if f not in files:
            continue
        _t, toks = _fill_page_toks(project, f, pg)
        keys = [k for k, _a, _b in toks]
        if _seq_find(keys, pref):
            out.append((f, pg))
            if _seq_find(keys, was_keys):
                full.append((f, pg))
    return out, full


def _was_on_page(keys: list[str], before: list[str], val: list[str], after: str) -> bool:
    """Значение val (слова) стоит на странице (keys) в том же окружении: с 1–3 словами перед ним (и словом после,
    если оно есть в «было»); значение в начале «было» — только по слову после."""
    tail = [after] if after else []
    for n in range(min(3, len(before)), 0, -1):
        if _seq_find(keys, before[-n:] + val + tail):
            return True
    return bool(not before and tail and _seq_find(keys, val + tail))


def _value_by_ctx(text: str, toks: list[tuple[str, int, int]], before: list[str], val: list[str], after: str,
                  orig: str) -> str:
    """Значение с страницы места по тем же словам-окружению: за словами before (сначала 3, потом 2, потом 1 — к меньшему
    окружению переход, пока годного кандидата нет: «версия X.Y» без цифры не считается) стоят len(val) слов (и слово
    after, если было), того же вида, что orig (с цифрой; реквизит ↔ реквизит; голое число ↔ голое число; ≤ 40 знаков) —
    и такое значение на странице ОДНО (два разных — «», меньшее окружение их не разведёт); иначе «»."""
    if not before or not val:
        return ""
    keys = [k for k, _a, _b in toks]
    n = len(val)
    for m in range(min(3, len(before)), 0, -1):
        starts = _seq_find(keys, before[-m:])
        if not starts:
            continue
        cands: set[str] = set()
        for p in starts:
            s0, e0 = p + m, p + m + n
            if e0 > len(toks) or (after and (e0 >= len(toks) or keys[e0] != after)):
                continue
            seg = text[toks[s0][1]: toks[e0 - 1][2]]
            cand = _fill_value_text(seg)
            if not cand or len(cand) > 40 or not re.search(r"\d", cand):
                continue
            if bool(_WIPE_REQ_RX.search(cand)) != bool(_WIPE_REQ_RX.search(orig)):
                continue
            if _NUM_TOK_RX.fullmatch(orig) and not _NUM_TOK_RX.fullmatch(cand):
                continue
            cands.add(cand)
        if len(cands) == 1:
            return cands.pop()
        if len(cands) > 1:
            return ""
    return ""


def _fill_rec(placeholder: str, value: str, source: str, page, how: str, was_value: str | None = None,
              checked: bool | None = None) -> dict:
    """Запись подстановки — всегда с ключами placeholder, value, source, page (int или «»), how (потребители:
    карточка, сдаточные, «Проверено — внести» читают только их). Необязательный was_value (доработка после проверки,
    R6): значение взято с страницы места по словам-окружению, а в «было» ИИ стояло ДРУГОЕ («4.6» при «было» «4.70») —
    для пометки «в «было» ИИ — «4.70»», чтобы «из «было»» не спорило с «было», которое эксперт видит рядом.
    v0.59c, Т14в (мелочь): необязательный checked=False — значение взято из «было» БЕЗ сверки со страницей места (кэша
    страниц тома нет, page «»): в source дописывается «, страница не сверена» (FILL_UNCHECKED) — так пометку печатают
    все потребители записи (карточка, «Ответы», ТАБЛИЦА, перечень, PDF: «из «было»: том 6.1, страница не сверена»),
    не зная нового ключа; ключ "checked": false — для кода. checked=True/None в запись не пишется (сверенная запись —
    как раньше)."""
    rec = {"placeholder": str(placeholder or ""), "value": str(value or ""), "source": str(source or ""),
           "page": page if isinstance(page, int) else (int(page) if str(page or "").isdigit() else ""),
           "how": str(how or "")}
    if was_value and str(was_value) != rec["value"]:
        rec["was_value"] = str(was_value)
    if checked is False:
        rec["checked"] = False
        if FILL_UNCHECKED not in rec["source"]:
            rec["source"] = (rec["source"] + ", " if rec["source"] else "") + FILL_UNCHECKED
    return rec


def _number_page_hits(project: str | None, num: str, fam: str, files: list[str],
                      topic: set | None = None) -> list[tuple[str, int, str]]:
    """(файл, страница, окрестность) кэша поиска — каждое место, где стоит число num («0,213467» = «0.213467») С ТОЙ ЖЕ
    единицей (и в скобках: «0.213467 [м3/с]») на странице, где есть хоть одно слово темы заглушки."""
    if not project or not num:
        return []
    c = _cn(num)
    rx = re.compile(r"(?<![\d.,])" + re.escape(c).replace(",", "[.,]") + r"0*(?![\d])")
    pages = (_project_corpus(project).get("pages") or {})
    out: list[tuple[str, int, str]] = []
    for (f, pg), chunks in pages.items():
        if f not in files:
            continue
        text = "\n".join(chunks)
        if topic and not (_slot_keys(text) & topic):      # страница — о том же (лист расчёта ДЭС: «Объёмный расход»)
            continue
        masked = None
        for m in rx.finditer(text):
            after = re.sub(r"^\s*\[\s*", " ", text[m.end(): m.end() + 18])
            if _fill_fam(after, 0) != fam:
                continue
            # подпись самого числа (_value_label: от предыдущего числа / начала фразы), а не окно ±120 знаков — в окно
            # попадает подпись соседней строки («…в смываемой… 4500 мг/л; …в очищенной воде… 200 мг/л»)
            masked = _mask_not_values(text) if masked is None else masked
            out.append((f, pg, _value_label(masked, m.start(), m.end())))
    return sorted(out, key=lambda x: (x[0], x[1]))


def _pages_with_number(project: str | None, num: str, fam: str, files: list[str],
                       topic: set | None = None) -> list[tuple[str, int]]:
    """(файл, страница) кэша поиска, где стоит число num («0,213467» = «0.213467») С ТОЙ ЖЕ единицей (и в скобках:
    «0.213467 [м3/с]») и рядом (±120 знаков) хоть одно слово темы заглушки — для записи «откуда» у значения из задания
    расчётчику; без единицы/темы страница не засчитывается («26» найдётся на любой странице)."""
    return sorted({(f, pg) for f, pg, _near in _number_page_hits(project, num, fam, files, topic)})


# «куб.м/с», «куб. м/час», «куб.м/сут» — те же единицы, что «м3/с», «м3/ч», «м3/сут» (общий _UNIT_FAMILIES видит в них
# «куб.м» = m3; для подстановки единица должна совпадать точно — №12: «<уточнённое значение> куб.м/с» ← «0,213467 м3/с»)
_FILL_CUB_RX = re.compile(r"^\s{0,2}куб\w*\.?\s*м\w*\s*/\s*(с(?:ек)?\b|ч\w*|сут\w*)", re.I)


def _fill_fam(text: str, pos: int) -> str:
    """Семейство единицы сразу после pos — как _unit_fam_at, но «куб.м/с» → m3_s, «куб.м/ч» → m3_h, «куб.м/сут» → m3_day."""
    fam = _unit_fam_at(text, pos)[0]
    cm = _FILL_CUB_RX.match(text[pos: pos + 24])
    if cm:
        d = cm.group(1).lower()
        return "m3_s" if d.startswith("с") and not d.startswith("сут") else "m3_day" if d.startswith("сут") else "m3_h"
    return fam


def _fill_from_was(a: dict, tok: str, shall: str, was: str, *, project: str | None, calc: bool,
                   files: list[str], place: tuple[str, int, bool] | None = None) -> tuple[str, list[dict]]:
    """Подстановка п. 1 (из «было»): → (новое «стало», записи filled_values).
    v0.59b, Т14а: значение подставляется, только если оно стоит в томе на странице места правки в том же окружении;
    у каждой записи — страница. Страница места (place — (файл, страница, надёжно) из _fill_place):
      · надёжная (edit_was_src) — она и есть место; «было», стоящее дословно целиком на ОДНОЙ ДРУГОЙ странице (№11:
        абзац стр. 35 при месте стр. 29), — конфликт: значения, которых на странице места нет, не подставляются и не
        заменяются (заглушка остаётся — эксперт решит сам), остальные (стоят на обеих) — со страницы места;
      · ненадёжная («(стр. N)» из текста ИИ) — уступает странице, где «было» стоит дословно (целиком, иначе — началом);
      · нет — единственная страница, где «было» дословно (целиком, иначе — началом); нет и её — не подставляется.
    «Было» не дословное ни на одной странице (смесь двух мест) при надёжной странице места — значение с страницы места
    по тем же словам-окружению («версия 4.70» → «версия 4.6»), если оно там одно, в записи was_value = значение «было».
    Без кэша страниц тома (нет проекта / bm25_corpus.pkl / страниц файла) сверить нечем — как раньше, страница «»."""
    ctx: dict[int, tuple[list[str], list[str], str]] = {}
    pairs = _fill_pairs_was(was, shall, calc=calc, ctx=ctx)
    if not pairs:
        return shall, []
    rx = _ph_rx()
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    src = f"том {tok}" if tok else ("том " + ", ".join(tv) if tv else "«было» тома")
    pages = (_project_corpus(project).get("pages") or {}) if (project and files) else {}
    has_corpus = any(f in files for f, _pg in pages)
    page_hit: tuple[str, int] | None = None
    by_ctx = False                                        # замена значения «было» по словам-окружению допустима
    if has_corpus:
        pref, full = _was_verbatim_pages(project, [k for k, _a, _b in _wtoks(_dehyphen(was))], files)
        verb = full[0] if len(full) == 1 else (pref[0] if not full and len(pref) == 1 else None)
        if place is None:
            page_hit = verb
        elif not place[2]:
            page_hit = verb or place[:2]
        else:
            page_hit = place[:2]
            by_ctx = not full                             # «было» дословно нигде не стоит — смесь мест, окружение решает
        if page_hit is None:
            return shall, []                              # страница места неизвестна — сверить нечем, не подставляется
        text, toks = _fill_page_toks(project, page_hit[0], page_hit[1])
        keys = [k for k, _a, _b in toks]
        src = f"том {volume_token(page_hit[0])}" if volume_token(page_hit[0]) else src
    out: list[str] = []
    recs: list[dict] = []
    pos = 0
    for i, m in enumerate(rx.finditer(shall)):
        if i not in pairs:
            continue
        val, page, was_val = pairs[i][0], "", None
        if has_corpus:
            before, vkeys, after = ctx.get(i) or ([], [], "")
            if not _was_on_page(keys, before, vkeys, after):
                was_val, val = val, (_value_by_ctx(text, toks, before, vkeys, after, val) if by_ctx else "")
                if not val:
                    continue                              # значения «было» на странице места нет и замены ему нет
            page = page_hit[1]
        out.append(shall[pos: m.start()])
        out.append(val)
        pos = m.end()
        # v0.59c, Т14в: без кэша страниц сверки со страницей места не было — запись помечается checked=False
        recs.append(_fill_rec(m.group(0), val, src, page, FILL_HOW_WAS, was_value=was_val,
                              checked=None if has_corpus else False))
    out.append(shall[pos:])
    return "".join(out), recs


def _lab_pk_page(lab: str, project: str | None = None) -> tuple[str | None, int | str]:
    """Подпись страницы-источника («ПОС1_том 5.1.3, стр. 100», «001-20С-ИЭИ, стр. 20 (таблица)») → (ПК тома или None —
    общий документ без тома, страница или «»)."""
    vm = _LAB_VOL_RX.search(lab or "")
    pm = _FILL_PAGE_RX.search(lab or "")
    return (pk_of(vm.group(1), project) if vm else None), (int(pm.group(1)) if pm else "")


# v0.59b, Т14а (п. 2): отличительные слова входа и выхода очистки — для пар заглушек «на входе … / на выходе …» против
# подписей значений в томе («в смываемой с автомобиля воде — не более 4500 мг/л», «в очищенной воде — не более 200 мг/л»)
_FILL_SIDE_RXS = {
    "\x01вход": re.compile(r"(?<![а-яё])(?:вход\w*|смыва\w*|поступа\w*|неочищ\w*)|до\s+очист", re.I),
    "\x01выход": re.compile(r"(?<![а-яё])(?:выход\w*|очищенн\w*|оборотн\w*)|после\s+очист", re.I),
}


def _fill_marks(text: str) -> set[str]:
    """Метки текста для сопоставления заглушек с кандидатами: сторона очистки (вход/выход) и ключи слов."""
    return {k for k, rx in _FILL_SIDE_RXS.items() if rx.search(text or "")} | _slot_keys(text)


def _fill_choose(cands: list[tuple[int, str, str, str, str]], fam: str, topic: set, *, project: str | None,
                 files: list[str], own_pk: str | None, own_vol: str, place: tuple[str, int] | None = None) -> dict | None:
    """Откуда взять кандидата (все cands — одно значение; кандидат — (вес, число, единица, подпись источника, подпись
    числа)): из задания расчётчику — страница своего тома, где число стоит с той же единицей (предпочтительно страница
    места правки place); со страницы-источника — свой ПК (или общий документ без тома) и известная страница.
    → {source, page, num, unit, labels} (labels — подписи числа в выбранном месте) или None."""
    for _k, num, unit, lab, _near in sorted(cands, key=lambda x: -x[0]):
        if lab == "задание расчётчику":
            hits = _number_page_hits(project, num, fam, files, topic)
            if not hits:
                continue
            at = [h for h in hits if place and (h[0], h[1]) == place] or hits
            f0, pg0 = at[0][0], at[0][1]
            # доработка после проверки (R4): у верхнего «стало» на несколько томов (own_vol «») — тоже «том 6.3», не «6.3»
            vol_src = f"том {own_vol}" if own_vol else (f"том {volume_token(f0)}" if volume_token(f0) else f0)
            return {"source": vol_src, "page": pg0, "num": num, "unit": unit,
                    "labels": [near for f, pg, near in hits if (f, pg) == (f0, pg0)]}
        pk, page = _lab_pk_page(lab, project)
        if page == "" or (pk is not None and own_pk is not None and pk != own_pk) or \
                (pk is not None and own_pk is None):
            continue
        return {"source": re.sub(r",\s*стр\..*$", "", lab), "page": page, "num": num, "unit": unit,
                "labels": [c[4] for c in cands if c[3] == lab]}
    return None


def _fill_src_value(s: dict, chosen: dict) -> tuple[str, dict]:
    val = chosen["num"] if s["unit_after"] else f"{chosen['num']} {chosen['unit']}".strip()
    return val, _fill_rec(s["ph"], val, chosen["source"], chosen["page"], FILL_HOW_SRC)


# слова сравнения в подписи числа — не предмет («не более 4500 мг/л»): по ним две подписи «об одном» не считаются
_FILL_NOSUBJ = {"более", "менее", "превы", "около", "поряд", "свыше", "соста", "равно"}


def _fill_match_group(grp: list[dict], chosen_by: dict[str, dict]) -> dict[int, str]:
    """Группа заглушек одной единицы с одним набором кандидатов (№61: Свх/Свых ← 4500 мг/л, 200 мг/л): {номер заглушки
    в grp: значение}, если каждой заглушке соответствует свой кандидат по ОТЛИЧИТЕЛЬНЫМ словам (метки заглушки, которых
    нет у других заглушек группы — «вход» / «выход») и такое взаимно однозначное соответствие ЕДИНСТВЕННОЕ; иначе {}.
    Доработка после проверки (R2 — «кандидат принимался по исключению»): кандидат подходит заглушке по СОБСТВЕННОЙ
    подписи — хоть одно его место на странице подписано меткой этой заглушки и ни одной меткой других заглушек группы
    («взвешенные вещества в очищенной воде — не более 200 мг/л» — только выход; число 200 у нефтепродуктов «в смываемой
    воде» — другое место, оно подходит входу); и выбранные места — ОБ ОДНОМ: их подписи делят значимое слово
    («взвешенные», «вещества»), которого нет ни в одном невыбранном месте этих чисел (иначе 4500 взвешенных на входе и
    200 нефтепродуктов на выходе сошлись бы за пару — проверка на синтетике: взвешенные 4500/150, нефтепродукты 200/200)."""
    from itertools import permutations, product
    marks = [_fill_marks(s["inner"]) for s in grp]
    own = [m - set().union(*[o for j, o in enumerate(marks) if j != n_]) for n_, m in enumerate(marks)]
    if any(not o for o in own):
        return {}
    vals = sorted(chosen_by)
    occ = {v: [(_fill_marks(x), _slot_keys(x) - _SLOT_STOP - _FILL_NOSUBJ) for x in (chosen_by[v].get("labels") or [])]
           for v in vals}

    def fits(n_: int, v: str) -> list[int]:
        """Места числа v (индексы occ[v]), подписанные меткой заглушки n_ и ни одной меткой других заглушек группы."""
        return [k for k, (mk, _ks) in enumerate(occ[v])
                if own[n_] & mk and not any(own[j] & mk for j in range(len(grp)) if j != n_)]
    good: list[tuple] = []
    for p in permutations(range(len(vals))):
        picks = [fits(n_, vals[p[n_]]) for n_ in range(len(grp))]
        if any(not pk for pk in picks):
            continue
        for combo in product(*picks):
            common = set.intersection(*[occ[vals[p[n_]]][k][1] for n_, k in enumerate(combo)])
            rest = set().union(*[ks for n_, k0 in enumerate(combo) for k, (_mk, ks) in enumerate(occ[vals[p[n_]]])
                                 if k != k0])
            if common - rest:
                good.append(p)
                break
    if len(good) != 1:
        return {}
    return {n_: vals[good[0][n_]] for n_ in range(len(grp))}


def _fill_from_sources(a: dict, tok: str, shall: str, *, project: str | None, pool: list[tuple[str, str]],
                       was_all: str, confirm: str, calc: bool, files: list[str],
                       place: tuple[str, int] | None = None) -> tuple[str, list[dict]]:
    """Подстановка п. 2 (из источников ответа): кандидаты — как у placeholder_data (число той же единицы, подпись
    которого содержит ключи темы заглушки: ≥ 2 на странице-источнике, ≥ 1 в задании расчётчику, и оно подтверждено
    источниками/томом), но подставляется ТОЛЬКО когда все кандидаты — одно и то же значение, источник — свой ПК (том
    своего ПК или общий документ без тома) и страница известна (у задания расчётчику — страница своего тома, где это
    число стоит). Заглушка-название («<марка светильника>») не заполняется: в ведомостях ТКР.НО два светильника
    (FREGAT LED 100 и FREGAT LED 200) — разные значения, подсказка остаётся. В расчётном ответе подставляются только
    исходные данные: «<…по расчёту>» не ищется (как у подсказки), результат расчёта в источниках не стоит."""
    rx = _ph_rx()
    if not rx.search(shall):
        return shall, []
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    own_pk = pk_of(tok, project) if tok else (pk_of(tv[0], project) if len(tv) == 1 else None)
    own_vol = tok or (tv[0] if len(tv) == 1 else "")
    fills: dict[int, tuple[str, dict]] = {}
    slots: list[dict] = []
    for i, m in enumerate(rx.finditer(shall)):
        inner = m.group(0).strip("<>[]_ ")
        if _CALC_SLOT_RX.search(inner) or (inner and _NAME_SLOT_RX.search(inner)):
            continue
        words, inner_w, fam = _slot_words(shall, m.start(), m.end(), inner)
        topic = words | inner_w
        unit_after = bool(_unit_fam_at(shall, m.end())[0])
        if unit_after:
            fam = _fill_fam(shall, m.end())
        if not fam:
            continue
        cands: list[tuple[int, str, str, str]] = []           # (k, число, единица, подпись источника)
        for lab, text in pool:
            need = 1 if lab == "задание расчётчику" else 2
            if len(topic) < need or (need == 2 and _slot_source_ok(inner, lab) is False):
                continue
            masked = _mask_not_values(text)
            for nm in _NUM_TOK_RX.finditer(masked):
                nf, unit = _fill_fam(masked, nm.end()), _unit_fam_at(masked, nm.end())[1]
                # единица — ТА ЖЕ (не основа: «<…, м3/сут>» ≠ «0,6 м3/час», №61 — подсказка так может, подстановка нет)
                if not nf or nf != fam or _num_in(nm.group(0), was_all) or \
                        (need == 1 and not _num_in(nm.group(0), confirm)):
                    continue
                near = (text[max(0, nm.start() - 120): nm.end() + 60] if need == 1 else
                        _value_label(masked, nm.start(), nm.end()))
                k = len(_slot_keys(near) & topic)
                if k >= need:
                    cands.append((k + (20 if need == 1 else 0), nm.group(0), unit, lab, near))
        if not cands:
            continue                                      # нет кандидатов — остаётся подсказка
        slots.append({"i": i, "ph": m.group(0), "inner": inner, "inner_w": inner_w, "fam": fam, "topic": topic,
                      "unit_after": unit_after, "cands": cands, "vals": {_cn(c[1]) for c in cands}})
    pick = dict(project=project, files=files, own_pk=own_pk, own_vol=own_vol, place=place)
    groups: dict[tuple[str, frozenset], list[dict]] = {}
    for s in slots:
        if len(s["vals"]) == 1:                           # одно значение у всех кандидатов — как в v0.59
            chosen = _fill_choose(s["cands"], s["fam"], s["topic"], **pick)
            if chosen:
                fills[s["i"]] = _fill_src_value(s, chosen)
        elif s["inner_w"]:                                # несколько значений — только парами с другими заглушками
            groups.setdefault((s["fam"], frozenset(s["vals"])), []).append(s)
    # v0.59b, Т14а (п. 2, №61): «Свх = <… на входе …, мг/л>, Свых = <… на выходе …, мг/л>» при двух кандидатах одной
    # единицы (4500 мг/л и 200 мг/л): каждой заглушке — свой кандидат по отличительным словам (вход/смываемой ↔
    # выход/очищенной), соответствие взаимно однозначное и единственное, страница своя; иначе — не подставлять
    for (_fam, vals), grp in groups.items():
        if len(grp) != len(vals) or len(grp) > 3:
            continue
        chosen_by: dict[str, dict] = {}
        for v in vals:
            ch = None
            for s in grp:
                ch = _fill_choose([c for c in s["cands"] if _cn(c[1]) == v], s["fam"], s["topic"], **pick)
                if ch:
                    break
            if not ch:
                break
            chosen_by[v] = ch
        if len(chosen_by) != len(vals):
            continue
        match = _fill_match_group(grp, chosen_by)
        for n_, v in match.items():
            fills[grp[n_]["i"]] = _fill_src_value(grp[n_], chosen_by[v])
    if not fills:
        return shall, []
    out: list[str] = []
    recs: list[dict] = []
    pos = 0
    for i, m in enumerate(rx.finditer(shall)):
        if i not in fills:
            continue
        out.append(shall[pos: m.start()])
        out.append(fills[i][0])
        pos = m.end()
        recs.append(fills[i][1])
    out.append(shall[pos:])
    return "".join(out), recs


def _force_fn(a: dict):
    """Том отмечен «Проверено — внести» (force_apply {"6.1": true} / {"*": true} / true): forced(том) → bool; forced("")
    — верхнее «стало» (все тома, куда оно идёт, отмечены). Одно правило для fill_placeholders и filled_unreviewed."""
    fa = a.get("force_apply")
    fa = fa if isinstance(fa, dict) else ({"*": True} if fa is True else {})
    own = {t for t, _s, _f in shall_parts(a) if t}
    top_vols = [str(t) for t in (a.get("target_volumes") or []) if str(t) not in own]   # куда идёт верхнее «стало»

    def forced(t: str) -> bool:
        if fa.get("*"):
            return True
        if t:
            return bool(fa.get(str(t)))
        return bool(top_vols) and all(bool(fa.get(v)) for v in top_vols)
    return forced


def _fill_reconstruct(ai: str, recs: list) -> str:
    """Заполненное «стало» по исходному «стало» ИИ и записям подстановки: каждая заглушка → значение первой ещё не
    использованной записи с той же заглушкой (без записи — остаётся); запись без своей заглушки — текст не
    восстановить → «»."""
    rx = _ph_rx()
    used = [False] * len(recs)
    out: list[str] = []
    pos = 0
    for m in rx.finditer(ai or ""):
        out.append(ai[pos: m.start()])
        pos = m.end()
        for k, r in enumerate(recs):
            if not used[k] and isinstance(r, dict) and str(r.get("placeholder") or "") == m.group(0):
                used[k] = True
                out.append(str(r.get("value") or ""))
                break
        else:
            out.append(m.group(0))
    out.append((ai or "")[pos:])
    return "".join(out) if all(used) else ""


def _fill_positions(ai: str, shall: str) -> list[tuple[str, str]] | None:
    """Что стоит в заполненном «стало» (shall) на месте каждой заглушки исходного «стало» ИИ (ai), по порядку:
    [(заглушка, текст на её месте — значение или сама заглушка)]. Текст между заглушками ищется в shall слева направо;
    не нашёлся (эксперт переписал «стало») или две заглушки подряд без текста между ними — None."""
    rx = _ph_rx()
    ms = list(rx.finditer(ai or ""))
    if not ms:
        return None
    out: list[tuple[str, str]] = []
    pos_ai = pos_sh = 0
    for k, m in enumerate(ms):
        lit = ai[pos_ai: m.start()]
        if lit:
            j = shall.find(lit, pos_sh)
            if j < 0:
                return None
            start = j + len(lit)
        elif k == 0:
            start = 0
        else:
            return None
        nxt = ai[m.end(): ms[k + 1].start()] if k + 1 < len(ms) else ai[m.end():]
        if nxt:
            end = shall.find(nxt, start)
            if end < 0:
                return None
        elif k + 1 == len(ms):
            end = len(shall)
        else:
            return None
        out.append((m.group(0), shall[start: end]))
        pos_ai, pos_sh = m.end(), end
    return out


def _fill_order(ai: str, shall: str, recs: list) -> list:
    """v0.59c, Т14в (мелочь, №61): записи подстановки — в порядке заглушек в «стало», а не в порядке истории
    перепроверок (на примере в проде «26 %» первой — v0.59.0 подставил её, а 4500/200 добавила миграция v0.59b; при
    чистом проходе — «4500 мг/л» первой). Место записи — позиция заглушки исходного «стало» ИИ (ai), на которой в
    текущем «стало» (shall) стоит её значение (_fill_positions); не нашлась (эксперт переписал текст) — первая заглушка
    ai с тем же текстом; без заглушки в ai — в конец. Записи с одинаковым ключом сохраняют взаимный порядок; состав
    записей не меняется."""
    items = [r for r in recs if isinstance(r, dict)]
    if len(items) < 2 or len(items) != len(recs):
        return list(recs)
    rx = _ph_rx()
    phs = [m.group(0) for m in rx.finditer(ai or "")]
    seq = _fill_positions(ai or "", shall or "") or []
    used = [False] * len(seq)
    keyed: list[tuple[int, int, dict]] = []
    for n_, r in enumerate(items):
        ph, val = str(r.get("placeholder") or ""), str(r.get("value") or "")
        idx = len(phs)
        for p, (sph, sval) in enumerate(seq):
            if not used[p] and sph == ph and sval == val:
                used[p] = True
                idx = p
                break
        else:
            if ph in phs:
                idx = phs.index(ph)
        keyed.append((idx, n_, r))
    keyed.sort(key=lambda x: (x[0], x[1]))
    return [r for _i, _n, r in keyed]


def _refill_unpaged(a: dict, tok: str, shall: str, recs: list, files: list[str], pages: dict) -> bool:
    """Доработка после проверки (R1): записи «из «было»» БЕЗ СТРАНИЦЫ (v0.59.0 на примере: №11 «4.70», стр. «» ×4; №36)
    сделаны без сверки со страницей места — когда кэш страниц тома теперь есть, «стало» возвращается к исходному ИИ
    (edit_shall_ai), записи снимаются, и подстановка идёт заново по правилу v0.59b. Только если текущее «стало» — ровно
    исходное с этими записями (ничто другое его не меняло; «стало» эксперта и отмеченные «Проверено — внести» сюда не
    попадают). → откатили ли."""
    if not any(isinstance(r, dict) and str(r.get("how") or "") == FILL_HOW_WAS and r.get("page") in ("", None)
               for r in recs):
        return False
    if not any(f in files for f, _pg in pages):
        return False
    holder = (a.get("volume_edits") or {}).get(tok) if tok else a
    if not isinstance(holder, dict):
        return False
    ai = str(holder.get("edit_shall_ai") or "")
    # v0.59c, Т14в (ревизия, идемпотентность): записи — сначала в порядок по месту (_fill_order), и только потом сверка
    # с текущим «стало»: две записи v0.59.0 с ОДНОЙ заглушкой («<значение>» ×2) в историческом порядке наоборот иначе
    # не сходились с «стало», первый проход их лишь переставлял, а откатывал уже второй — «повтор ничего не меняет»
    # нарушалось
    if not ai or _fill_reconstruct(ai, _fill_order(ai, shall, recs)) != shall:
        return False
    holder["edit_shall"] = ai
    if tok:
        fvv = a.get("filled_values_volume")
        if isinstance(fvv, dict):
            fvv.pop(str(tok), None)
            if not fvv:
                a.pop("filled_values_volume", None)
    else:
        a.pop("filled_values", None)
    return True


def fill_placeholders(project: str | None, a: dict, texts: dict[str, str]) -> tuple[int, list[str]]:
    """v0.59: подставить значения вместо заглушек во всех проверяемых «стало» ИИ ответа (checked_shalls; «стало»
    эксперта не трогается). Исходное «стало» ИИ — в edit_shall_ai (и volume_edits[том].edit_shall_ai; хранится первое,
    повторная перепроверка его не перезаписывает), записи — в filled_values (верхнее «стало») / filled_values_volume[том]
    ({placeholder, value, source, page, how}). → (сколько «стало» изменено, тексты страниц-источников подстановок — для
    контекста сверки чисел). Повторный вызов на уже заполненном ответе ничего не меняет.
    Доработка после проверки (R5): «стало» тома, отмеченного «Проверено — внести» (force_apply), не трогается, как и
    «стало» эксперта — иначе одобренный текст менялся бы молча и уходил в том «по решению эксперта»."""
    if a.get("needs_ai") and not (a.get("edit_shall") or "").strip():
        return 0, []
    if project:
        use_project(project)      # v0.62 (A-10): ПК томов — по титулам проекта, как в перепроверке
    rx = _ph_rx()
    forced = _force_fn(a)
    try:
        oos = oos_volumes(project, "OOS") if project else {}
    except Exception:  # noqa: BLE001
        oos = {}
    pages = (_project_corpus(project).get("pages") or {}) if project else {}
    ve = a.get("volume_edits") or {}
    changed = 0
    # записи v0.59.0 без страницы — откат к исходному «стало» ИИ и подстановка заново (R1)
    for tok, shall, f in checked_shalls(a):
        if _expert_field(a, f) or forced(tok):
            continue
        vols = [tok] if tok else [str(t) for t in (a.get("target_volumes") or [])]
        files = [oos[v] for v in vols if v in oos]
        fvv = a.get("filled_values_volume")
        recs = list((fvv.get(str(tok)) if isinstance(fvv, dict) else None) or []) if tok else \
            list(a.get("filled_values") or [])
        if recs and _refill_unpaged(a, tok, shall, recs, files, pages):
            changed += 1
    parts = [(t, s, f) for t, s, f in checked_shalls(a)
             if s.strip() and not _expert_field(a, f) and not forced(t) and rx.search(s)]
    if not parts and not filled_records(a):
        return changed, []
    calc = calc_real(a.get("calc_task"))
    top_was = (a.get("edit_was") or "").strip() if a.get("was_verified") or not a.get("edit_was_unverified") else ""
    src_all = source_texts(project, a) if project else []
    src = source_texts(project, a, skip_tags=("ТОМ-АДРЕСАТ",)) if project else []
    toks = [str(t) for t in (a.get("target_volumes") or []) if str(t) in texts]
    confirm = "\n".join([t for _l, t in src_all] + [texts.get(t) or "" for t in toks])
    calc_txt = str(a.get("calc_task") or "")
    pool = ([("задание расчётчику", calc_txt)] if calc_txt.strip() and calc else []) + src
    was_all = "\n".join([str(a.get("edit_was") or "")] +
                        [str(ed.get("edit_was") or "") for ed in ve.values() if isinstance(ed, dict)])
    ctx: list[str] = []
    for tok, shall, f in parts:
        ed = ve.get(tok) if tok else None
        was = top_was
        if isinstance(ed, dict) and (ed.get("edit_was") or "").strip():
            was = str(ed["edit_was"])
        vols = [tok] if tok else [str(t) for t in (a.get("target_volumes") or [])]
        files = [oos[v] for v in vols if v in oos]
        place = _fill_place(a, ed if tok else None, files, project)   # v0.59b, Т14а: страница места правки (+ надёжна ли)
        new, recs = _fill_from_was(a, tok, shall, was, project=project, calc=calc, files=files, place=place)
        new, recs2 = _fill_from_sources(a, tok, new, project=project, pool=pool, was_all=was_all, confirm=confirm,
                                        calc=calc, files=files, place=place[:2] if place else None)
        recs += recs2
        if not recs or new == shall:
            continue
        if tok and isinstance(ed, dict):
            ed.setdefault("edit_shall_ai", ed.get("edit_shall") or shall)
            ed["edit_shall"] = new
            fvv = a.setdefault("filled_values_volume", {})
            if not isinstance(fvv, dict):
                fvv = a["filled_values_volume"] = {}
            fvv.setdefault(str(tok), [])
            fvv[str(tok)] = list(fvv[str(tok)]) + recs
        else:
            a.setdefault("edit_shall_ai", a.get("edit_shall") or shall)
            a["edit_shall"] = new
            a["filled_values"] = list(a.get("filled_values") or []) + recs
        changed += 1
    # v0.59b, Т14а (п. 3): у каждой записи — все ключи (потребители читают их без проверок); старые записи без ключа
    # дополняются пустым значением, полные не меняются
    for lst in [a.get("filled_values")] + (list(a["filled_values_volume"].values())
                                           if isinstance(a.get("filled_values_volume"), dict) else []):
        for r in (lst or []):
            if isinstance(r, dict):
                for k in ("placeholder", "value", "source", "page", "how"):
                    r.setdefault(k, "")
    # v0.59c, Т14в (мелочь, №61): порядок записей — по положению заглушки в «стало» (_fill_order), независимо от истории
    # перепроверок; перепроверка существующих записей приводит порядок к тому же виду (это изменение — ответ сохраняется),
    # повторный проход ничего не меняет
    if isinstance(a.get("filled_values"), list):
        srt = _fill_order(str(a.get("edit_shall_ai") or a.get("edit_shall") or ""), str(a.get("edit_shall") or ""),
                          a["filled_values"])
        if srt != a["filled_values"]:
            a["filled_values"] = srt
            changed += 1
    if isinstance(a.get("filled_values_volume"), dict):
        for t, lst in a["filled_values_volume"].items():
            if not isinstance(lst, list):
                continue
            holder = ve.get(str(t)) if isinstance(ve.get(str(t)), dict) else a
            srt = _fill_order(str(holder.get("edit_shall_ai") or holder.get("edit_shall") or ""),
                              str(holder.get("edit_shall") or ""), lst)
            if srt != lst:
                a["filled_values_volume"][t] = srt
                changed += 1
    # страницы, откуда взяты значения (все записи ответа, не только этого прохода — иначе на повторной перепроверке
    # контекст сверки чисел другой и флаги «плавают»)
    for r in filled_records(a):
        if str(r.get("how") or "") != FILL_HOW_SRC:
            continue
        s_, pg = str(r.get("source") or ""), r.get("page")
        lab = f"{s_}, стр. {pg}"
        hit = [t for l_, t in src_all if l_.startswith(lab)]
        if not hit and isinstance(pg, int):
            vm = _LAB_VOL_RX.search(s_)
            f = oos.get(vm.group(1)) if vm else None
            hit = ["\n".join(pages.get((f, pg)) or [])] if f else []
            hit = [h for h in hit if h.strip()]
        ctx += hit[:1]
    return changed, ctx


def filled_records(a: dict) -> list[dict]:
    """Все записи подстановки ответа (верхнее «стало» и правки по томам), без повторов одной пары заглушка → значение."""
    out: list[dict] = []
    seen: set = set()
    recs = list(a.get("filled_values") or [])
    fvv = a.get("filled_values_volume")
    if isinstance(fvv, dict):
        for v in fvv.values():
            recs += list(v or [])
    for r in recs:
        if not isinstance(r, dict) or not str(r.get("value") or "").strip():
            continue
        key = (str(r.get("placeholder") or ""), str(r.get("value") or ""), str(r.get("source") or ""))
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def filled_unreviewed(a: dict) -> list[dict]:
    """Записи подстановки, «стало» которых эксперт ещё НЕ правил (expert_fields) и том не отмечен «проверено — внести»
    (force_apply {"6.1": true} / {"*": true}): пока они есть — правка «не завершена: значения подставлены программой —
    проверьте». Верхнее «стало» считается, пока оно участвует в проверке (checked_shalls). Отметка — _force_fn (одно
    правило с fill_placeholders: отмеченное «стало» программа не заполняет)."""
    forced = _force_fn(a)
    out: list[dict] = []
    chk = {f for _t, _s, f in checked_shalls(a)}
    if "edit_shall" in chk and not reviewed_field(a, "edit_shall") and not forced(""):
        out += [r for r in (a.get("filled_values") or []) if isinstance(r, dict)]
    fvv = a.get("filled_values_volume")
    if isinstance(fvv, dict):
        for t, recs in fvv.items():
            if ve_field(t, "edit_shall") in chk and not reviewed_field(a, ve_field(t, "edit_shall")) and not forced(t):
                out += [r for r in (recs or []) if isinstance(r, dict)]
    return out


def filled_text(recs: list, n: int = 3) -> str:
    """«<номер сертификата>» → «РОСС RU.CG04.H00023» (из «было», том 6.1, стр. 29); … — для причины и сдаточных.
    Запись с was_value (значение взято с страницы места, в «было» ИИ — другое): «… (из «было», том 6.1, стр. 29; в
    «было» ИИ — «4.70»)»."""
    parts = []
    for r in recs[:n]:
        src = str(r.get("source") or "").strip()
        pg = str(r.get("page") or "").strip()
        how = str(r.get("how") or "").strip()
        wv = str(r.get("was_value") or "").strip()
        where = ", ".join(x for x in (how, src, f"стр. {pg}" if pg else "") if x)
        if wv:
            where = (where + "; " if where else "") + f"в «было» ИИ — «{wv[:40]}»"
        if r.get("checked") is False and FILL_UNCHECKED not in src:   # v0.59c, Т14в: без кэша страниц (старая запись)
            where = (where + "; " if where else "") + FILL_UNCHECKED
        parts.append(f"«{str(r.get('placeholder') or '')[:40]}» → «{str(r.get('value') or '')[:60]}»" +
                     (f" ({where})" if where else ""))
    return "; ".join(parts) + (f" и ещё {len(recs) - n}" if len(recs) > n else "")


# ВЫВОД О НЕПРИМЕНИМОСТИ / ОТСУТСТВИИ в «стало» (Т13, №5: «данные водные объекты не относятся к рыбохозяйственным.
# Расчет ущерба водным биоресурсам не выполнялся» — документа ВБР в базе нет): закрывает замечание «по существу»
_CONCL_RX = re.compile(
    r"(?<![а-яё])не\s+(?:относ(?:ится|ятся)|явля(?:ется|ются)|требу(?:ется|ются)|выполнял(?:ся|ась|ось|ись)|"
    r"производил(?:ся|ась|ось|ись)|проводил(?:ся|ась|ось|ись)|попада(?:ет|ют)|затрагива(?:ет|ют)|"
    r"располож\w+|подлеж(?:ит|ат)|оказыва(?:ет|ют)|предусматрива(?:ет|ют)ся|установлен\w*)"
    r"(?:\s+[^.;\n]{0,80})?", re.I)


def unsourced_conclusions(shall: str, was: str, basis: str) -> list[str]:
    """v0.58b (Т13, п. 1, №5): НОВЫЙ (нет в «было») вывод «не относится / не является / не требуется / не выполнялся»
    в «стало», которого нет в источниках ответа (basis — замечание, «было», источники, база проекта): то же отрицание
    с теми же значимыми словами (≥ 2 из сказуемого и того, о чём вывод) должно стоять рядом в источнике. → цитаты
    выводов без опоры."""
    from ..output.docx_writer import _sig_words
    out: list[str] = []
    wk = tok_norm(was)
    low_b = (basis or "").lower().replace("ё", "е")
    for m in _CONCL_RX.finditer(shall or ""):
        # начало предложения: «. » перед заглавной, «;» или новая строка (точки дат «16.12.2025» — не конец фразы)
        st = max([0] + [x.end() for x in re.finditer(r"[.!?]\s+(?=[А-ЯЁA-Z])|[;\n]", shall[: m.start()])])
        sent = shall[st: m.end()].strip()
        if tok_norm(sent).strip() and tok_norm(sent) in wk:
            continue                                      # вывод уже стоит в томе («было») — не новый
        words = _sig_words(sent)
        verb = m.group(0).split()[1].lower().replace("ё", "е")
        pred = _sig_words(m.group(0)) - {verb[:5]}          # о чём вывод: «к рыбохозяйственным», «ущерба»
        if len(words) < 2:
            continue
        ok = False
        for i, nm in enumerate(re.finditer(r"(?<![а-яё])не\s+" + re.escape(verb[:6]), low_b)):
            if i >= 400:
                break
            if len(_sig_words(low_b[max(0, nm.start() - 160): nm.end() + 120]) & words) >= 2 and \
                    (not pred or _sig_words(low_b[nm.start(): nm.end() + 120]) & pred):
                ok = True
                break
        if not ok:
            q = re.sub(r"\s+", " ", sent)
            out.append(q if len(q) <= 110 else "…" + q[-110:].split(" ", 1)[-1])    # хвост фразы — с целого слова
    return out


# РЕКВИЗИТ документа «от ДД.ММ.ГГГГ № N» / «№ N от ДД.ММ.ГГГГ» и его вид (слово перед ним)
_REQ_PAIR_RX = re.compile(
    r"от\s+(\d{1,2}\.\d{1,2}\.\d{4})\s*(?:г\.?|года)?\s*(?:№|N)\s*([\w./\-‑–]+)|"
    r"(?:№|N)\s*([\w./\-‑–]+?)\s*,?\s*от\s+(\d{1,2}\.\d{1,2}\.\d{4})", re.I)
_REQ_KIND_RX = re.compile(r"(приказ|постановлен|распоряжен|письм|решени|сертификат|лицензи|договор|заключени|"
                          r"протокол|справк|ответ|соглашени|разрешени)\w*", re.I)


def _requisites(text: str) -> list[tuple[str, str, str, int]]:
    """[(вид, дата, номер, позиция)] реквизитов «от даты № номер» текста; вид — слово-документ в 90 знаках перед."""
    out = []
    for m in _REQ_PAIR_RX.finditer(text or ""):
        date, num = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
        kinds = list(_REQ_KIND_RX.finditer(text[max(0, m.start() - 90): m.start()]))
        kind = kinds[-1].group(1).lower()[:7] if kinds else ""
        out.append((kind, date, num.strip(".-–‑").lower(), m.start()))
    return out


# общие слова нормативных актов — не тема документа («Об утверждении требований…», «приказ», «порядок»)
_REQ_TOPIC_STOP = {"утвер", "прика", "поряд", "требо", "осуще", "приня", "орган", "сроко", "предс", "посто", "прави",
                   "распо", "минис", "федер", "росси", "закон", "редак", "измен", "внесе", "дейст", "соотв", "основ",
                   "сведе", "докум", "некот", "актов"}


def _req_in(date: str, num: str, text: str, near: set[str] | None = None) -> bool:
    """Тот же реквизит (дата и номер вместе, в любом порядке, ≤ 40 знаков между) есть в тексте; near — и тема та же:
    вокруг найденного (−150…+220 знаков: вид и название документа) ≥ 2 общих значимых слова с текстом вокруг
    реквизита в «стало» (№ 109 от 18.02.2022 в ИЭИ — приказ о программе ПЭК, а «стало» называет так методику ВБР)."""
    from ..output.docx_writer import _sig_words
    d = re.escape(date)
    n = re.escape(num)
    rx = re.compile(d + r"[^\n]{0,40}?(?:№|N)\s*" + n + r"(?![\w])|(?:№|N)\s*" + n + r"[^\n]{0,40}?" + d, re.I)
    for i, m in enumerate(rx.finditer(text or "")):
        if near is None:
            return True
        if i >= 50:
            break
        if len((_sig_words(text[max(0, m.start() - 150): m.end() + 220]) - _REQ_TOPIC_STOP) & near) >= 2:
            return True
    return False


def requisite_swaps(was: str, shall: str, basis: str) -> list[str]:
    """v0.58b (Т13, п. 4, №46: «приказом Минсельхоза от 06.05.2020 № 238» тома → «… от 18.02.2022 № 109»): в «стало»
    реквизит «было» ЗАМЕНЁН другим реквизитом того же вида (приказ на приказ, письмо на письмо), а нового реквизита
    нет в источниках (basis — замечание, источники ответа, база проекта) и в справочнике нормативов нет записи с тем
    же номером, датой и той же темой (≥ 2 общих слова с названием; № 109 от 18.02.2022 — приказ о ПЭК, а не методика
    ВБР). → [«от 06.05.2020 № 238 → от 18.02.2022 № 109»]."""
    from ..output.docx_writer import _sig_words
    old = _requisites(_dehyphen(was))
    if not old:
        return []
    new = _requisites(shall)
    out: list[str] = []
    for kind, date, num, pos in new:
        if any(d == date and n == num for _k, d, n, _p in old):
            continue                                      # тот же реквизит, что в «было»
        gone = [(k, d, n) for k, d, n, _p in old if k == kind and not _req_in(d, n, shall)]
        if not gone:
            continue
        around = shall[max(0, pos - 400): pos + 80]
        near = _sig_words(around) - _REQ_TOPIC_STOP
        if _req_in(date, num, basis, near) or _req_in_registry(date, num, around):
            continue
        k0, d0, n0 = gone[0]
        lab = f"от {d0} № {n0} → от {date} № {num}"
        if lab not in out:
            out.append(lab)
    return out


def _req_in_registry(date: str, num: str, around: str) -> bool:
    """Справочник нормативов: запись с тем же номером и датой И той же темой (≥ 2 общих значимых слова названия с
    текстом вокруг реквизита)."""
    try:
        from ..normatives.engine import _registry
        from ..output.docx_writer import _sig_words
        reg = _registry()
    except Exception:  # noqa: BLE001
        return False
    near = _sig_words(around) - _REQ_TOPIC_STOP
    for it in (reg or {}).values():
        if str(it.get("date") or "").strip() != date:
            continue
        if not re.search(r"(?:№|N)\s*" + re.escape(num) + r"(?![\w])", str(it.get("id") or ""), re.I):
            continue
        if len((_sig_words(str(it.get("title") or "")) - _REQ_TOPIC_STOP) & near) >= 2:   # тема — по названию
            return True
    return False


# параметр источника выбросов в тексте ответа: «высота источника … № 6001 … 0,2 м» (Т13, №36: в томе 6.2 у ИЗА 6001
# высота 5 м). Параметр и номер ИЗА — в одном предложении, значение с единицей — после слова параметра
_IZA_PARAM_RX = re.compile(r"(высот|диаметр|скорост|температур|ширин)\w*", re.I)
_IZA_NUM_RX = re.compile(r"(?:ИЗА|источник\w*(?:\s+выброс\w*)?)\s*(?:№\s*)?((?:\d{4}(?:\s*(?:,|и)\s*(?:№\s*)?)?)+)|"
                         r"№\s*(\d{4})(?!\d)", re.I)
_IZA_UNIT = {"высот": ("m",), "диаметр": ("m",), "ширин": ("m",), "скорост": ("ms",), "температур": ("deg",)}


def _cn(x: str) -> str:
    """Число для сравнения: «0,20» = «0.2» = «0,2»; «5,00» = «5»."""
    x = re.sub(r"\s", "", x or "").replace(".", ",")
    return x.rstrip("0").rstrip(",") if "," in x else x


def iza_rows(num: str, text: str, limit: int = 3) -> list[list[str]]:
    """Строки таблицы параметров источников: номер ИЗА, следом — название (слова, без цифр и «:») и числа: «6001
    Автодорога 1 3 5 0,00 1,29 0,00 7,00 …» → [["1", "3", "5", "0,00", …]] (первые 14 чисел строки). Строки
    результатов расчёта без названия («6001 3 0,1201279 …») и «Источник выбросов 6001 Город: Псков 2025» — не строки
    параметров."""
    out = []
    for m in re.finditer(r"(?<![\d.,])" + re.escape(num) + r"\s+([А-ЯЁA-Z][^\d|:]{2,60}?)\s+(?=\d)", text or ""):
        tail = text[m.end(): m.end() + 260]
        nums = re.findall(r"(?<![\w.,])\d+(?:[.,]\d+)?(?![\w])", tail)[:14]
        if len(nums) >= 4:
            out.append(nums)
            if len(out) >= limit:
                break
    return out


def _iza_grid_values(num: str, param: str, text: str) -> list[str]:
    """Значения только из нужного столбца. Не смещаем ячейки при пустых графах ГВС."""
    if "|" not in text or num not in text:
        return []
    result = []
    cols = None
    for line in text.splitlines():
        if "|" not in line:
            if line.strip() and not re.search(r"№\s*(пл|цех)", line, re.I):
                cols = None
            continue
        row = [s.strip() for s in line.split("|")]
        if not cols or row[cols[0]:cols[0] + 1] != [num]:
            if "№" in line or "номер" in line.lower():
                ids = [i for i, t in enumerate(row) if re.search(r"(?:№|номер)\s*(?:ИЗА|ист)", t, re.I)]
                values = [i for i, t in enumerate(row) if t.casefold().startswith(param)]
                cols = (ids[0], values[0]) if len(ids) == len(values) == 1 else None
            continue
        if cols[1] < len(row) and re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", row[cols[1]]):
            result.append(row[cols[1]])
    return result


def _iza_claims(text: str):
    """Отдельная привязка показателя к источнику для каждого значения в предложении."""
    for sent in re.split(r"(?<=[.;!?])\s+|\n", text or ""):
        params = list(_IZA_PARAM_RX.finditer(sent))
        ids = list(_IZA_NUM_RX.finditer(sent)) if params else []
        if not ids:
            continue
        masked = _mask_not_values(sent)
        start = 0
        active = []
        for i, pm in enumerate(params):
            stop = params[i + 1].start() if i + 1 < len(params) else len(sent)
            fams = _IZA_UNIT.get(pm.group(1).lower(), ())
            for nm in _NUM_TOK_RX.finditer(masked, pm.end(), stop):
                um = _UNIT_AFTER_RX.match(sent[nm.end(): nm.end() + 14])
                if not um or um.lastgroup not in fams:
                    continue
                # «ИЗА 6001: высота 5 м, диаметр 1 м» — прежний источник,
                # «..., а высота источника 6002» — новый. Допустимо «5 м (ИЗА 6001)».
                local = [m for m in ids if start <= m.start() < nm.start()]
                if local:
                    active = local
                elif len(params) == 1 or len(ids) == 1:
                    active = ids
                nums = dict.fromkeys(n for m in active for n in re.findall(r"\d{4}", m.group(1) or m.group(2)))
                if nums:
                    yield pm, (nm.group(0), um.group(0).strip()), nums
                start = nm.end() + um.end()
                break


def iza_param_conflicts(text: str, ctx: list[tuple[str, str]]) -> list[str]:
    """Проверяем параметр по заголовку таблицы. В плоском выводе УПРЗА
    поля «Вар., Тип, Высота, Диаметр» предшествуют возможным пустым графам.
    Для остальных параметров без шапки отмечаем только отсутствующее в строке число."""
    out: list[str] = []
    for pm, val, nums_iza in _iza_claims(text):
        canon = _cn(val[0])
        for n in nums_iza:
            param = pm.group(1).lower()
            grid = [(lab, v) for lab, t in ctx for v in _iza_grid_values(n, param, t)]
            if grid:
                if all(_cn(v) == canon for _, v in grid):
                    continue
                lab, expected = next((lab, v) for lab, v in grid if _cn(v) != canon)
                context = f"{pm.group(0).lower()} {expected} {val[1]}"
            else:
                rows = [(lab, r) for lab, t in ctx for r in iza_rows(n, t)]
                column = {"высот": 2, "диаметр": 3}.get(param)
                standard = [(lab, r) for lab, r in rows if r[0].isdigit() and r[1].isdigit()
                            and len(r[0]) <= 2 and len(r[1]) <= 2]
                if standard and column is not None:
                    rows = [(lab, r) for lab, r in standard if _cn(r[column]) != canon]
                elif any(canon in {_cn(x) for x in r} for _lab, r in rows):
                    continue
                if not rows:
                    continue
                lab, r = rows[0]
                context = " ".join(r[:8])
            msg = f"ИЗА {n}: {pm.group(0).lower()} {val[0]} {val[1]} — в строке ИЗА {n} ({lab}): {context}"
            if msg not in out:
                out.append(msg)
    return out


_T13_FIELDS = ("shall_placeholder_wipes", "shall_data_in_sources", "missing_data_contradicts", "requisite_swaps",
               "iza_param_conflicts", "shall_unsourced_conclusions")
# ответ ПРЕДЛАГАЕТ значение («следует принять 2 м», «необходимо уточнить»), а не описывает том — не сверяется с томом
_PROPOSE_RX = re.compile(r"следует|необходимо|требуется|должн|будет|будут|предлага|рекоменд|\bпринять\b|уточнить|"
                         r"изменить|заменить|вместо", re.I)


def _reflag_t13(project: str | None, a: dict, texts: dict[str, str], toks: list[str]) -> int:
    """Флаги v0.58b (Т13) одного ответа → сколько полей изменилось. Поля: shall_placeholder_wipes, shall_data_in_sources,
    missing_data_contradicts (текст), requisite_swaps, iza_param_conflicts, shall_unsourced_conclusions."""
    src = source_texts(project, a)
    new: dict = {f: [] for f in _T13_FIELDS}
    new["missing_data_contradicts"] = ""
    new["shall_placeholder_wipes"] = answer_wipes(a, project)      # v0.59c: затирание — значением со страницы места
    # данные для заглушки — не из окрестности самого «было» (ТОМ-АДРЕСАТ): её значения — затирание, а не «данные»
    tps: list[set] = []
    new["shall_data_in_sources"] = placeholder_data(
        a, source_texts(project, a, skip_tags=("ТОМ-АДРЕСАТ",)),
        confirm="\n".join([t for _l, t in src] + [texts.get(t) or "" for t in toks]), topics=tps)
    new["missing_data_contradicts"] = missing_data_contradiction(a, new["shall_data_in_sources"], tps)
    ve = a.get("volume_edits") or {}
    top_was = (a.get("edit_was") or a.get("edit_was_unverified") or "").strip()
    rec = _project_corpus(project) if project else {}
    # новый реквизит подтверждают: замечание, источники ответа (полные страницы), том-адресат (реквизит, который в
    # томе уже есть, не выдуман) и база проекта; справочник — в requisite_swaps (с темой)
    basis_req = "\n".join([a.get("remark") or ""] + [t for _l, t in src] + [texts.get(t) or "" for t in toks]
                          + [rec.get("text") or ""])
    basis_concl = "\n".join([a.get("remark") or "", top_was, str(a.get("calc_task") or "")] + [t for _l, t in src]
                            + [rec.get("text") or ""])
    for tok, s, f in checked_shalls(a):
        if not s.strip() or reviewed_field(a, f):
            continue
        ed = ve.get(tok) if tok else None
        was = (str(ed.get("edit_was") or ed.get("edit_was_unverified") or "").strip()
               if isinstance(ed, dict) else "") or top_was
        pre = f"том {tok}: " if tok and len(ve) > 1 else ""
        for x in requisite_swaps(was, s, basis_req):
            if pre + x not in new["requisite_swaps"]:
                new["requisite_swaps"].append(pre + x)
        for x in unsourced_conclusions(s, was, basis_concl):
            if x not in new["shall_unsourced_conclusions"]:
                new["shall_unsourced_conclusions"].append(x)
    said = re.sub(r"^ПРАВКА НЕ ЗАВЕРШЕНА[^\n]*\n", "", a.get("answer") or "") + "\n" + (a.get("correction") or "")
    said = "\n".join(x for x in re.split(r"(?<=[.;!?])\s+|\n", said) if not _PROPOSE_RX.search(x))
    iza_ctx = source_texts(project, a, include_grids=True) if _IZA_PARAM_RX.search(said) else src
    iza_ctx = iza_ctx + [(f"том {t}", texts[t]) for t in toks if t in texts]
    new["iza_param_conflicts"] = iza_param_conflicts(said, iza_ctx)
    n = 0
    for k, v in new.items():
        if v != (a.get(k) if k in a else ("" if k == "missing_data_contradicts" else [])):
            a[k] = v
            n += 1
    return n


# ─────────── v0.63, круг 7: сбой защитной проверки = «проверка не выполнена», а не «чисто» ───────────
# Перепроверка оборачивала каждую защитную проверку ответа в «except Exception: pass» («проверка вторична»): если
# проверка падала на необычном тексте, список пометок ответа оставался прежним (у ни разу не проверенного — пустым), и
# план мог дать замену с непроверенным текстом. Теперь сбой записывается в поле ответа checks_failed — список названий
# проверок, которые не выполнены: такой ответ в плане идёт только вручную (и по отметке «Проверено — внести»), пометка
# видна в карточке, списке и сдаточных. Поле считается заново на каждой перепроверке: проверка прошла — название ушло.
# Старые answers.json без поля читаются как раньше.
CHECKS_FAILED = "checks_failed"
CHECK_FAIL_PREFIX = "[сбой проверки]"            # одинаковое начало строки консоли о сбое — по нему её найдёт журнал
CHECK_CATEGORY = "вид замечания (расчётное или нет)"
CHECK_NUMBERS = "числа «стало»"
CHECK_SAME = "«стало» против «было» и тома"
CHECK_PK = "показатели другого пускового комплекса"
CHECK_ENTITIES = "реквизиты и ссылки"
CHECK_WAS_PAGE = "страница «было»"
CHECK_LOCATION = "адрес правки"
CHECK_FVOL = "ссылки на другие тома"
CHECK_PAGE_REFS = "ссылки на страницы томов"           # v0.63, часть A (page_refs_unconfirmed) — при слиянии веток
CHECK_TABLE_REFS = "значения в таблицах"
CHECK_T13 = "заглушки и подмены реквизитов"
CHECK_READY = "готовность правки"
CHECK_PRIMARY = "реквизиты ответа при получении от ИИ"   # первичный детектор: идёт только при получении ответа
CHECK_WRITE = "правка перед записью в том"                # сторож и защиты «стало» на пути плана и записи тома
# проверки, которые выполняет перепроверка: их названия она ставит и снимает сама; остальные (сбой при получении ответа
# от ИИ) остаются, пока замечание не переспросят
REVERIFY_CHECKS = (CHECK_CATEGORY, CHECK_NUMBERS, CHECK_SAME, CHECK_PK, CHECK_ENTITIES, CHECK_WAS_PAGE, CHECK_LOCATION,
                   CHECK_FVOL, CHECK_PAGE_REFS, CHECK_TABLE_REFS, CHECK_T13, CHECK_READY)


def check_fail_log(number, check: str, ex: BaseException, where: str = "перепроверка") -> None:
    """Сбой защитной проверки — строкой в консоль (её видит журнал фонового поиска ответов) И в журнал программы
    gui_server.log (кнопка «Журнал» на вкладках ДАННЫЕ, ВЫГРУЗКА, УПРЗА): где, номер ответа, какая проверка, тип и
    текст исключения. Перепроверка и запись томов идут и в процессе сервера, где консоль пользователю не видна."""
    line = (f"{CHECK_FAIL_PREFIX} {where}, ответ №{number}: проверка «{check}» не выполнена — "
            f"{type(ex).__name__}: {str(ex)[:300]}")
    try:
        print(line, flush=True)
    except Exception:  # noqa: BLE001 — вторичная: консоли нет (pythonw) или её кодировка не берёт знак
        pass
    try:
        import datetime
        from ..paths import data_root
        # итоговая проверка v0.63 (Н-2): текст исключения может не записаться в UTF-8 (одиночный суррогат из оборванного
        # значка) — такая ошибка выходила из обработчика наружу и роняла перепроверку всех ответов
        with open(data_root() / "gui_server.log", "a", encoding="utf-8", errors="backslashreplace") as f:
            f.write(f"{datetime.datetime.now():%d.%m.%Y %H:%M:%S} {line}\n")
    except Exception:  # noqa: BLE001 — вторичная: журнал недоступен — пометка у ответа всё равно ставится
        pass


def checks_failed(a) -> list[str]:
    """Названия проверок ответа, не выполненных из-за сбоя программы ([] — все выполнены или поля нет)."""
    v = a.get(CHECKS_FAILED) if isinstance(a, dict) else None
    return [str(x) for x in v if str(x).strip()] if isinstance(v, (list, tuple)) else []


def checks_failed_hint(names, todo: str = "") -> str:
    """Причина для ручного файла, сводки, отказа и карточки: «проверка «…» не выполнена из-за сбоя программы — запустите
    перепроверку ещё раз; если повторится — см. Журнал» («» — проверки выполнены)."""
    names = list(dict.fromkeys(str(x) for x in (names or []) if str(x).strip()))
    if not names:
        return ""
    if not todo:
        if set(names) <= {CHECK_PRIMARY}:
            todo = "переспросите это замечание"
        elif set(names) <= {CHECK_WRITE}:
            todo = "запустите запись томов ещё раз"
        else:
            todo = "запустите перепроверку ещё раз" + (
                " (а проверку при получении ответа повторит переспрос замечания)" if CHECK_PRIMARY in names else "")
    one = len(names) == 1
    return (("проверка " if one else "проверки ") + ", ".join(f"«{n}»" for n in names)
            + (" не выполнена" if one else " не выполнены") + f" из-за сбоя программы — {todo}; если повторится — см. Журнал")


def _check_fail(a: dict, failed: list, check: str, ex: BaseException) -> None:
    """Перепроверка: проверка check ответа a упала — в консоль и в список несделанных проверок этого ответа."""
    check_fail_log(a.get("number"), check, ex)
    if check not in failed:
        failed.append(check)


def _set_checks_failed(a: dict, failed: list) -> int:
    """Записать итог перепроверки в поле checks_failed: названия проверок перепроверки — заново (прошла — названия нет),
    чужие (сбой при получении ответа) — как были. → 1, если поле изменилось."""
    keep = [x for x in checks_failed(a) if x not in REVERIFY_CHECKS]
    new = list(dict.fromkeys(keep + [str(x) for x in failed]))
    if new:
        if a.get(CHECKS_FAILED) != new:
            a[CHECKS_FAILED] = new
            return 1
        return 0
    if CHECKS_FAILED in a:
        a.pop(CHECKS_FAILED, None)
        return 1
    return 0


def _reflag(project: str, answers: list[dict], texts: dict[str, str]) -> dict:
    """ПЕРЕПРОВЕРКА ФЛАГОВ готовых ответов без ИИ (раунд 4, тестировщик №4): числа
    «стало» сверяются с ПОЛНЫМ текстом тома-адресата + фрагментами-источниками +
    замечанием. Ложные тревоги (даты, ФККО, шифры, число есть в томе) снимаются,
    пропущенные выдумки «число + единица» добавляются; «стало» ≈ «было» → no_change.
    Т8, B1: флаги считаются ЗАНОВО, а не только выставляются — расчётные числа, «стало» = «было»,
    «уже есть в томе» и «ПРАВКА НЕ ЗАВЕРШЕНА» снимаются, когда причины больше нет (эксперт
    поправил «стало» или ответ); пустое «стало» тоже перепроверяется (флаги старого текста уходят)."""
    use_project(project)          # v0.62 (A-10): ПК томов — по титулам проекта (и из правки эксперта, и из интерфейса)
    # v0.63, круг 7: сбой подготовки, без которой защитная проверка не идёт, — её название получает КАЖДЫЙ ответ
    # Повреждение BM25 делает недостоверными сразу несколько проверок. Не заменяем
    # старые результаты пустыми и не снимаем другие сбои до успешного повторного прохода.
    try:
        corpus = _project_corpus(project)
    except Exception as exc:  # noqa: BLE001 — ошибка подготовки данных до отдельных проверок
        corpus = {"corpus_error": type(exc).__name__}
    affected = [CHECK_PAGE_REFS, CHECK_NUMBERS, CHECK_ENTITIES, CHECK_PK, CHECK_TABLE_REFS]
    if corpus.get("corpus_error") or (not corpus.get("pages") and any(
            x.get(PAGE_REF_FIELD) or set(affected).issubset(checks_failed(x)) for x in answers)):
        error = corpus.get("corpus_error") or "нет страниц для повторной проверки"
        problem = RuntimeError(f"Недоступен индекс BM25 ({error}). Проверьте базу проекта.")
        check_fail_log("все", CHECK_PAGE_REFS, problem)
        changed = sum(_set_checks_failed(x, checks_failed(x) + affected) for x in answers)
        return {"changed": changed, "cleared": 0, "added": 0, "no_change": 0}
    setup_fail: list = []                             # (проверка, исключение)
    try:
        from ..output.docx_writer import _same_text
    except Exception as e:  # noqa: BLE001 — защитная: без сверки текстов «стало» = «было» не видно
        _same_text = lambda a, b: False      # noqa: E731
        setup_fail.append((CHECK_SAME, e))
    try:
        from .block1_answers import recheck_overclaim
    except Exception as e:  # noqa: BLE001 — защитная: «правка не завершена» не считается
        recheck_overclaim = None
        setup_fail.append((CHECK_READY, e))
    try:
        from .block1_answers import recheck_category
    except Exception as e:  # noqa: BLE001 — защитная: расчётное замечание не узнаётся
        recheck_category = None
        setup_fail.append((CHECK_CATEGORY, e))
    try:
        passport_txt = passport_text(project, oos_volumes(project, "OOS"))
    except Exception:  # noqa: BLE001 — вторичная: без справки по ПК числа подтверждаются реже (строгая сторона)
        passport_txt = ""
    try:
        oos_files = set(oos_volumes(project, "OOS").values())
    except Exception as e:  # noqa: BLE001 — защитная: без списка томов ООС их фрагменты подтверждали бы «стало»
        oos_files = set()
        setup_fail += [(CHECK_NUMBERS, e), (CHECK_ENTITIES, e)]
    try:
        pp_all = passport(project)
    except Exception as e:  # noqa: BLE001 — защитная: показатели чужого пускового комплекса не сверяются
        pp_all = None
        setup_fail.append((CHECK_PK, e))
    for _c, _e in setup_fail:
        check_fail_log("все", _c, _e)
    vol_tok_cache: dict[str, str] = {}
    app_ranges: dict | None = None
    sheet_offs: dict = {}
    oos_toks: set | None = None                       # v0.62 (A-03): тома ООС проекта — для ссылок на другой том
    changed = cleared = added = nochange = 0
    for a in answers:
        # Т9: категория и шаблонное «Задание расчётчику» — по текущему классификатору (без ИИ), иначе исправленный
        # классификатор не доходил до готовых ответов (Т9-А: на данных 33 из 34 и 6 лишних при 34 из 34 в коде)
        failed: list[str] = list(dict.fromkeys(c for c, _e in setup_fail))   # круг 7: несделанные проверки ЭТОГО ответа
        from ..versioning.versions import inactive_sources
        disabled = inactive_sources(a, corpus.get("inactive_files") or set())
        if disabled != (a.get("inactive_sources") or []):
            if disabled:
                a["inactive_sources"] = disabled
            else:
                a.pop("inactive_sources", None)
            changed += 1
        cat_state = ""
        if recheck_category is not None:
            try:
                cat_state = recheck_category(a)
            except Exception as e:  # noqa: BLE001 — защитная: от вида замечания зависят «расчётные числа до расчёта»
                cat_state = ""
                _check_fail(a, failed, CHECK_CATEGORY, e)
            if cat_state:
                changed += 1
        # v0.59 (fill): заглушки ИИ, для которых значение есть в «было» или в источниках ответа, заполняются ДО
        # остальных флагов — они считаются уже по заполненному «стало» (затирание и «данные есть» по ним снимаются,
        # а числа сверяются и со страницами, откуда взяты значения)
        fill_ctx: list[str] = []
        try:
            _nf, fill_ctx = fill_placeholders(project, a, texts)
            changed += _nf
        except Exception:  # noqa: BLE001 — вторичная: подстановка значений; без неё заглушки остаются (правка вручную)
            fill_ctx = []
        shall = (a.get("edit_shall") or "").strip()
        if not shall and a.get("needs_ai"):
            changed += _set_checks_failed(a, failed)
            continue                                        # заглушка «ИИ не ответил» — флагов нет
        # Т9fix (проверка Y1, №31, 54, 70): верхнее «стало» ИИ в тома не идёт, а всё, что идёт, написал эксперт, —
        # флаги считаются по его правкам по томам (checked_shalls), а не по оставшемуся «лицу» ИИ
        chk_parts = checked_shalls(a)
        top_stale = bool(shall) and not any(f == "edit_shall" for _t, _s, f in chk_parts)
        if top_stale:
            shall = "\n".join(s for _t, s, _f in chk_parts)
        toks = [t for t in (a.get("target_volumes") or []) if t in texts] or list(texts)
        # из тома — ТОЛЬКО окрестность места правки (±1500 знаков вокруг «было»): сверка по
        # всему тому подтверждала выдумки случайными совпадениями (тестировщик №5: «0,2 м»
        # нашлось в «слой 0,1-0,2 м», «30 м» — в «берёза 20-30 м», «200 м» — в водоохранной зоне)
        near_parts: list[str] = []
        _w5 = re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", (a.get("edit_was") or ""))[:6]
        if len(_w5) >= 4:
            _rx = re.compile(r"[\W_]+".join(re.escape(w) for w in _w5), re.I)
            for t in toks:
                for m in list(_rx.finditer(texts[t]))[:3]:
                    near_parts.append(texts[t][max(0, m.start() - 1500): m.end() + 1500])
        # источники ответа без фрагментов томов ООС (ТОМ-АДРЕСАТ и «ПО ТЕМЕ» из их приложений):
        # неисправленный том не подтверждает «стало» (ревью кода Т7, дефект 1: 68 фрагментов
        # «ПО ТЕМЕ» из файлов томов ООС в 18 ответах подтверждали сущности)
        from ..output.source_ledger import evidence
        # Старый снимок из карточки Excel не может подтверждать число сам собой.
        # Проверенный текущий текст по-прежнему входит в корпус проекта.
        from ..ingest.workbook import EXTENSIONS
        ext_sources = [x for x in evidence(a) if not _is_oos_source(x, oos_files)
                       and not str(x.get("file")).lower().endswith(EXTENSIONS)]
        ctx = "\n".join(near_parts) + "\n" + (a.get("remark") or "") + "\n" + passport_txt + "\n" + \
            "\n".join(str(x.get("snippet") or "") for x in ext_sources) + "\n" + "\n".join(fill_ctx)
        # v0.63, круг 7: числа «стало», задания расчётчику и расчётные числа — одна защитная проверка. Раньше она шла без
        # «try»: сбой на одном ответе ронял перепроверку всех; теперь ответ помечен, остальные проверяются
        calc_now = list(a.get("calc_numbers") or [])
        try:
            old = list(a.get("unsupported_numbers") or [])
            new = unsupported_numbers(shall, ctx, project=project) if shall else []
            # v0.59 (fill): число, подставленное из страницы-источника, подтверждено ею по построению (единица на странице
            # может стоять в скобках — «0.213467 [м3/с]», детектор пары её не видит)
            _fsrc = {_cn(_NUM_TOK_RX.match(str(r.get("value") or "")).group(0)) for r in filled_records(a)
                     if r.get("how") == FILL_HOW_SRC and _NUM_TOK_RX.match(str(r.get("value") or ""))}
            if _fsrc:
                new = [x for x in new if not (_NUM_TOK_RX.match(x) and _cn(_NUM_TOK_RX.match(x).group(0)) in _fsrc)]
            if new:
                # приёмка, рек. 7: 78 % флагов были ложными — число есть в томе, но дальше 1500
                # знаков. Окрестность обязательна только когда «стало» МЕНЯЕТ число из «было»
                # (в «было» есть значение той же единицы); иначе том-адресат подтверждает число,
                # но только ХАРАКТЕРНОЕ (≥ 4 значащих цифр): «0,2 м» или «5 м/с» в длинном томе
                # найдутся всегда (приёмка Т7: «20 °C», «5 м/с», «0,2 м» не ловились)
                _, was_pairs = _num_unit_pairs(a.get("edit_was") or "")
                was_fams = {f for _, f in was_pairs}
                whole_nums, whole_pairs = _num_unit_pairs("\n".join(texts[t] for t in toks))
                _tv = list(a.get("target_volumes") or [])
                pk_ans = pk_of(str(_tv[0]), project) if len(_tv) == 1 else None
                kept = []
                for label in new:
                    # пикет — в томе-адресате или в базе своего ПК; число с подписью — рядом с той же подписью
                    # в томе или в базе своего ПК (Т8, Б-Т8-5: №27, №28)
                    if _PICKET_LABEL_RX.search(label):
                        if not _picket_confirmed(label, toks, texts, project, pk_ans):
                            kept.append(label)
                        continue
                    _lt = _LABELLED_TAG.match(label)
                    if _lt:
                        if not (any(_labelled_near(_lt.group(1), _lt.group(2), texts.get(t) or "") for t in toks)
                                or _labelled_in_project(project, _lt.group(1), _lt.group(2), pk_ans)):
                            kept.append(label)
                        continue
                    head = _num_head(label)
                    canon = head.rstrip("0").rstrip(".") if "." in head else head
                    _nm = _NUM_TOK_RX.match(label)
                    um = _UNIT_AFTER_RX.match(label[_nm.end():]) if _nm else None
                    fam = (um.lastgroup or "") if um else ""
                    if fam and _nm and not specific_number(canon) and \
                            _project_context_confirms(project, canon, fam, _nm.group(0), shall, pk_ans):
                        continue                                # в базе проекта (своего ПК) в том же окружении
                    if fam and fam in was_fams:
                        kept.append(label)                      # меняет значение из «было» — строго
                    elif fam and specific_number(canon) and (canon, fam) in whole_pairs:
                        continue                                # есть в томе — не выдумка (с единицей — только характерное)
                    elif not fam and canon in whole_nums:
                        # число без единицы есть в томе; из строки таблицы — только рядом с подписью строки
                        # или заголовком столбца (Т8, B5: «Высота источника | 0,2 | 5» подтверждалось любым «0,2»)
                        if specific_number(canon) or _table_num_in_volume(canon, label, shall, toks, texts):
                            continue
                        kept.append(label)
                    elif fam and (canon, fam) in whole_pairs and _nm and \
                            _same_context_in_volume(canon, fam, _nm.group(0), shall, toks, texts):
                        continue                                # скопировано из тома вместе с окружением («(7‑23 ч)»)
                    else:
                        kept.append(label)
                new = kept
            # ЧИСЛА В ЗАДАНИИ РАСЧЁТЧИКУ И В ТЕКСТЕ ОТВЕТА (приёмка Т7, находка 14: запрет чисел в «стало»
            # обходился — «0,2 м» уходило в calc_task и correction, где не проверялось): помечаем, не блокируем
            _side = {}
            for _k in ("calc_task", "correction"):
                _t = (calc_display(a.get(_k) or "") if _k == "calc_task" else str(a.get(_k) or "")).strip()
                if _t:
                    _u = unsupported_numbers(_t, ctx, project=project)
                    if _u:
                        _side[_k] = _u
            if _side != (a.get("unsupported_numbers_side") or {}):
                # v0.59c, Т14в (ревизия, для сведения): опустевший список — null, как у ответа, где меток не было никогда
                # (иначе №21 после пути «без кэша страниц → кэш появился» нёс {} против null в проде — одно и то же пусто,
                # но результат перепроверки зависел от пути)
                a["unsupported_numbers_side"] = _side or None
                changed += 1
            # РАСЧЁТНЫЕ ЧИСЛА (узел 4) перепроверкой не снимаются, пока стоят в правке: в расчётном ответе
            # любое число с единицей — догадка ИИ до расчёта (ревью кода Т7, дефект 4: _reflag стирал метку
            # «(расчётное значение без расчёта)» у 8 из 9 ответов и снимал запрет внесения). Т8, B1(1): но
            # число, которого в «стало»/правках по томам уже нет (эксперт заменил «0,2 м» на «7 м»), и
            # «стало», написанное экспертом, — не догадка ИИ: метка и запрет по ним снимаются. Т9: и число, которое
            # уже стоит рядом с тем же смыслом в контексте ответа, томе-адресате или базе проекта (calc_known) —
            # ИИ переписал существующий текст, а не угадал результат (приёмка Т9-А: №34, 35, 55, 61, 62, 70)
            calc_old = list(a.get("calc_numbers") or [])
            edited_task = "calc_task" in (a.get("expert_fields") or ())
            real_task = calc_real(a.get("calc_task"))
            if not edited_task and str(a.get("calc_task") or "").strip() and not real_task:
                # Т9: расчётность — по ОДНОМУ правилу (docx_writer.calc_task_real): задание не по существу («Нет
                # расчётных задач…», 6.3 №66) — чисел «до расчёта» нет (шаблонное задание, снятое классификатором,
                # recheck_category снимает вместе с ними). Пустое задание при уже помеченных числах (старые данные) —
                # метки держатся, как раньше, пока числа стоят в «стало»
                calc_now = []
            else:
                _ctext = _calc_text(a)
                # задание только что поставлено классификатором (замечание стало расчётным) — числа ищутся заново, как
                # при генерации; иначе — только те, что ИИ уже пометил и что ещё стоят в его «стало» (Т8, B1(1))
                # Добавленное задание требует проверки прежнего текста ИИ. Снятие
                # задания само по себе не подтверждает уже отмеченные значения.
                calc_now = (_calc_still_present(calc_old, a) if cat_state != "set" else [])
                if cat_state == "set" or (edited_task and real_task):
                    calc_now = list(dict.fromkeys(calc_now + calc_candidates(_ctext)))
                # Т9: число из контекста ответа, тома-адресата или базы проекта рядом с тем же смыслом — не догадка ИИ
                _known = ctx + "\n" + (a.get("edit_was") or "") + "\n" + "\n".join(
                    str(ed.get("edit_was") or "") for ed in (a.get("volume_edits") or {}).values() if isinstance(ed, dict))
                _tv1 = list(a.get("target_volumes") or [])
                calc_now = [x for x in calc_now if not calc_known(
                    x, _ctext, known=_known, toks=toks, texts=texts, project=project,
                    pk=pk_of(str(_tv1[0]), project) if len(_tv1) == 1 else None)]
            if calc_now != calc_old:
                a["calc_numbers"] = calc_now
                changed += 1
            for x in calc_now:
                lab = f"{x} (расчётное значение без расчёта)"
                if lab not in new:
                    new.append(lab)
            if sorted(_num_head(x) for x in old) != sorted(_num_head(x) for x in new):
                new_heads = {_num_head(x) for x in new}
                old_heads = {_num_head(x) for x in old}
                cleared += len(old_heads - new_heads)
                added += len(new_heads - old_heads)
                a["unsupported_numbers"] = new
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная: пометки чисел остаются прежними, ответ — «не проверено»
            calc_now = list(a.get("calc_numbers") or [])
            _check_fail(a, failed, CHECK_NUMBERS, e)
        # «СТАЛО» = «БЫЛО» — считается заново (Т8, B1(2): флаг только ставился и не снимался)
        _was = (a.get("edit_was") or "").strip()
        _ve0 = a.get("volume_edits") or {}

        def _was_of(t: str, _ve0=_ve0, _was=_was) -> str:
            # Т9fix: правки по томам эксперта — каждая со своим «было» (или верхним, если своего нет)
            _e = _ve0.get(t)
            return ((_e.get("edit_was") or "").strip() if isinstance(_e, dict) else "") or _was
        try:
            if top_stale:
                nc = any(s.strip() and _was_of(t) and _unchanged_edit(s, _was_of(t), _same_text)
                         for t, s, _f in chk_parts)
            else:
                nc = bool(shall) and bool(_was) and _unchanged_edit(shall, _was, _same_text)
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): прежнее значение, ответ — «не проверено»
            nc = bool(a.get("no_change")) and not bool(a.get("already_in_volume"))
            _check_fail(a, failed, CHECK_SAME, e)
        # показатели чужого пускового комплекса (приёмка, рек. 6) — без ИИ, по паспорту ПК
        try:
            if pp_all is not None:                          # паспорт не загрузился — проверка названа в setup_fail
                fp = foreign_pk_flags(a, pp_all, project)
                if fp != list(a.get("foreign_pk_values") or []):
                    a["foreign_pk_values"] = fp
                    changed += 1
                    if fp and a.get("confidence") != "low":
                        a["confidence"] = "low"
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): пометки прежние, ответ — «не проверено»
            _check_fail(a, failed, CHECK_PK, e)
        # НЕЧИСЛОВЫЕ ВЫДУМКИ (приёмка: «Полигон № 12», ФГАУ «Рыболовство», ПП № 881 с выдуманным
        # названием — детектор чисел их не видит): нормативы, статьи, названия документов и
        # организации из «стало» и текста ответа, которых нет в замечании, источниках и томе
        try:
            from ..output.docx_writer import _novel_entities
            # основа подтверждения: замечание, «было», источники ответа (кроме фрагментов тома-адресата)
            # и остальная база проекта (pkey, без ООС). Сам том ООС — НЕ источник (ревью Opus 27.09:
            # «ст. 87» из неисправленного тома снова проходила)
            basis = (a.get("remark") or "") + " " + (a.get("edit_was") or "") + " " + \
                " ".join(str(ed.get("edit_was") or "") for ed in (a.get("volume_edits") or {}).values()
                         if isinstance(ed, dict)) + " " + \
                " ".join(str(x.get("snippet") or "") for x in ext_sources)
            # Т9 (№43): «было», сокращённое многоточием, — сверка и с текстом тома вокруг найденного «было» (±1500
            # знаков): реквизиты из вырезанной части «было» («№ 13-3005/178», «№ 3209-85») — текст самого места
            _wins = was_windows(a.get("edit_was") or "", toks, texts)
            for _vt, _ved in (a.get("volume_edits") or {}).items():
                if isinstance(_ved, dict) and str(_vt) in texts:
                    _wins += was_windows(str(_ved.get("edit_was") or ""), [str(_vt)], texts)
            if _wins:
                basis += " " + " ".join(_wins)
            pkey = project_text_key(project)
            ptok = project_text_tokens(project)
            vols_known = project_volume_tokens(project)
            vtoks = " ".join(vol_tok_cache.setdefault(t, tok_norm(texts[t])) for t in toks if t in texts)
            # круг 6: исходный текст тех же томов — только для проверки «название организации целиком» (_pool_raw)
            _pool_raw_register(vtoks, [texts[t] for t in toks if t in texts])
            _ne = lambda t: _novel_entities(t, basis, extra_key=pkey, extra_tokens=ptok,   # noqa: E731
                                            known_volumes=vols_known, volume_tokens=vtoks)
            def _ne_shall(t: str) -> list:
                """Сущности «стало» — по тексту, как он записан, И по тексту, каким его увидят план и запись
                (docx_writer.req_text: без разметки «**…**», «`…`», «__…__»). Третья допроверка v0.63 (R4-04): сторож
                называл «ООО «**ЭкоТранс-Сервис**»» со значками разметки, запись значки снимала — и названной сущности
                в «стало» уже «не было»: правка с выдуманной организацией шла в том заменой БЕЗ отметки эксперта;
                «ООО **ЭкоТранс-Сервис**» и «ООО «__ЭкоТранс__»» сторож не называл вовсе (так же и в main)."""
                from ..output.docx_writer import req_text
                e = _ne(t)
                ct = req_text(t)
                if ct and ct != str(t).strip():
                    e = e + [x for x in _ne(ct) if x not in e]
                return e
            ents_shall = _ne_shall(shall) if shall else []
            # правки по томам тоже уходят в тома (приёмка Т7: «ЭкоПолигон» в volume_edits №20)
            for _tok, _ed in (a.get("volume_edits") or {}).items():
                if isinstance(_ed, dict) and (_ed.get("edit_shall") or "").strip():
                    ents_shall += [x for x in _ne_shall(_ed["edit_shall"]) if x not in ents_shall]
            # и «Задание расчётчику»: оно уходит расчётчику как исходные данные (приёмка Т7, №14:
            # «Том 8, стр. 38» — такого тома нет; №59/№66: выдуманные исходные числа)
            ents = ents_shall + [x for x in _ne(re.sub(r"^ПРАВКА НЕ ЗАВЕРШЕНА[^\n]*\n", "", a.get("answer") or "")
                                               + "\n" + str(a.get("correction") or "") + "\n" + calc_display(a.get("calc_task") or ""))
                                 if x not in ents_shall]
            # «что приложить» печатается в таблице ответов (приёмка Т7, №20/24/42/65: «ЭкоПолигон»,
            # «№ 12345», «Полигон‑IV» в перечне приложений без единой пометки)
            ents_att: list[str] = []
            for att in a.get("attachments") or []:
                ents_att += [x for x in _ne(str(att)) if x not in ents_att]
            # аудит v0.62 (B, П1): и когда изменился только список «стало» (сущность перенесли из ответа в «стало»
            # или убрали из «стало», а общий набор тот же) — иначе план и «Проверено — внести» берут старый список
            if ents != list(a.get("unsupported_entities") or []) or "unsupported_entities_shall" not in a \
                    or ents_shall != list(a.get("unsupported_entities_shall") or []) \
                    or ents_att != list(a.get("unsupported_entities_att") or []):
                a["unsupported_entities"] = ents
                a["unsupported_entities_shall"] = ents_shall
                a["unsupported_entities_att"] = ents_att
                changed += 1
            if ents and a.get("confidence") != "low":
                a["confidence"] = "low"
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): список сущностей прежний, ответ — «не проверено»
            _check_fail(a, failed, CHECK_ENTITIES, e)
        # «СТАЛО» УЖЕ ЕСТЬ В ТОМЕ — вне места самого «было» (Т8, B2) и тоже заново на каждой перепроверке
        try:
            _ve = a.get("volume_edits") or {}
            was_by_tok = {t: ((_ve.get(t) or {}).get("edit_was") if isinstance(_ve.get(t), dict)
                              and ((_ve.get(t) or {}).get("edit_was") or "").strip() else _was) for t in toks}
            if top_stale:                   # Т9fix: каждая правка эксперта — со своим томом и своим «было»
                aiv = any(s.strip() and t in texts and _already_in_volume(s, {t: _was_of(t)}, [t], texts)
                          for t, s, _f in chk_parts)
            else:
                aiv = bool(shall) and _already_in_volume(shall, was_by_tok, toks, texts)
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): прежнее значение, ответ — «не проверено»
            aiv = bool(a.get("already_in_volume"))
            _check_fail(a, failed, CHECK_SAME, e)
        new_nc = nc or aiv
        if new_nc != bool(a.get("no_change")) or aiv != bool(a.get("already_in_volume")):
            if new_nc and not a.get("no_change"):
                nochange += 1
            a["no_change"] = new_nc
            if aiv or "already_in_volume" in a:
                a["already_in_volume"] = aiv
            changed += 1
        # «стало» с числами без источника при «Требуется…» — не вносить; РАСЧЁТНЫЕ числа — не
        # вносить никогда (до расчёта это догадка ИИ). Т8, B1(1): числа в «стало», которое написал
        # эксперт, — его решение, а не выдумка ИИ: правку они не запрещают (в списке остаются)
        # Т9fix: «стало», написанное экспертом, — и правки по томам эксперта, когда верхнее поле ИИ в тома не идёт
        su = (bool(a.get("unsupported_numbers")) and bool(a.get("requires_docs"))
              and not (reviewed_field(a, "edit_shall") or top_stale)) or bool(calc_now)
        if su != bool(a.get("shall_unverified")):
            a["shall_unverified"] = su
            changed += 1
        if (a.get("unsupported_numbers") or a.get("no_change")) and a.get("confidence") == "high":
            a["confidence"] = "medium" if not a.get("no_change") else "low"
            changed += 1
        # v0.62 (A-01): страница «было» сохранённого ответа — у той страницы, где цитата стоит (не у соседнего чанка)
        try:
            if _fix_was_src_page(project, a):
                changed += 1
            if _was_note_volume(a):                   # v0.62 (A-05): страница одного тома в адресе на несколько
                changed += 1
            if _was_src_normalize(project, a):        # v0.62 (A-13): «том 6.1» без страницы → файл тома и страница
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): ответ — «не проверено»
            print(f"[перепроверка] №{a.get('number')}: страница «было» не сверена: {e}", flush=True)
            _check_fail(a, failed, CHECK_WAS_PAGE, e)
        # МЕСТО ПРАВКИ ПРОТИВ АДРЕСА ЗАМЕЧАНИЯ (v0.58) — заново на каждой перепроверке: чужой том (location_mismatch) и
        # пункт/таблица/приложение/страница вне адреса замечания (location_item_mismatch) с причиной; эксперт поправил
        # «где править» — флаг и причина уходят
        try:
            if app_ranges is None:
                app_ranges = volume_appendix_ranges(project)
                sheet_offs = volume_sheet_offsets(project)        # v0.62 (A-06): «лист N» → страница PDF
            why = location_check(a, app_ranges, sheet_offs)
            _tvl = {str(t) for t in (a.get("target_volumes") or [])}
            _lvl = _vol_tokens_of(a.get("edit_location") or "")
            vol_mm = bool(_lvl and _tvl and not (_lvl & _tvl))
            reason = why or (f"«где править» указывает на том {', '.join(sorted(_lvl))}, а замечание — к тому "
                             f"{', '.join(sorted(_tvl))}: в том ООС автоматически не вносится" if vol_mm else "")
            if vol_mm != bool(a.get("location_mismatch")) or bool(why) != bool(a.get("location_item_mismatch")) \
                    or reason != (a.get("location_mismatch_reason") or ""):
                a["location_mismatch"] = vol_mm
                a["location_item_mismatch"] = bool(why)
                a["location_mismatch_reason"] = reason
                changed += 1
            if (vol_mm or why) and a.get("confidence") == "high":
                a["confidence"] = "medium"
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): место правки против адреса замечания не сверено
            _check_fail(a, failed, CHECK_LOCATION, e)
        # v0.62 (A-04): «где править» против САМОГО ТОМА (пункта/таблицы нет, таблица вне пункта, «было» вне пункта) —
        # заново на каждой перепроверке; эксперт поправил адрес — причина уходит
        try:
            st = location_struct_check(project, a)
            if st != (a.get("location_struct") or {}):
                if st:
                    a["location_struct"] = st
                else:
                    a.pop("location_struct", None)
                changed += 1
            if st and a.get("confidence") == "high":
                a["confidence"] = "medium"
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): адрес правки не сверен с томом
            print(f"[перепроверка] №{a.get('number')}: адрес правки не сверен с томом: {e}", flush=True)
            _check_fail(a, failed, CHECK_LOCATION, e)
        # v0.62 (A-03): ссылка на ДРУГОЙ том ООС в текстах ответа (не том-адресат и не том из замечания); доработка по
        # проверке (R-A-07): том другого ПК — пометка и правка вручную; ПК томов по титулам не известен — мягкая пометка
        # (foreign_volume_soft), правка не переводится в ручные; том того же ПК (книга того же ПК) — не пометка
        try:
            if oos_toks is None:
                try:
                    oos_toks = set(texts) | set(oos_volumes(project, "OOS"))
                except Exception:  # noqa: BLE001 — вторичная: тома ООС берутся из загруженных томов
                    oos_toks = set(texts)
            fv, fsoft = foreign_volume_split(a, oos_toks, project)
            for key, val in (("foreign_volume_refs", fv), ("foreign_volume_soft", fsoft)):
                if val != (a.get(key) or []):
                    if val:
                        a[key] = val
                    else:
                        a.pop(key, None)
                    changed += 1
            if fv and a.get("confidence") == "high":
                a["confidence"] = "medium"
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): ссылки на другие тома не проверены
            print(f"[перепроверка] №{a.get('number')}: ссылки на другие тома не проверены: {e}", flush=True)
            _check_fail(a, failed, CHECK_FVOL, e)
        # v0.63 (A-13, п. 3): ссылка ИИ «том X, стр. N» в тексте ответа — на странице (±1) нет чисел предложения
        try:
            pr = page_refs_unconfirmed(project, a)
            if pr != (a.get(PAGE_REF_FIELD) or []):
                if pr:
                    a[PAGE_REF_FIELD] = pr
                else:
                    a.pop(PAGE_REF_FIELD, None)
                changed += 1
            if pr and a.get("confidence") == "high":
                a["confidence"] = "medium"
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7, при слиянии): ссылки на страницы не проверены
            print(f"[перепроверка] №{a.get('number')}: ссылки на страницы не проверены: {e}", flush=True)
            _check_fail(a, failed, CHECK_PAGE_REFS, e)
        # Вывод о готовности опирается на проверку таблиц, но и сам может
        # дописать предупреждение в предложение, входящее в ключ проверки.
        table_text = a.get("answer"), a.get("user_answer")
        try:
            from ..table_refs import refresh_table_checks
            changed += refresh_table_checks(a, corpus)
        except Exception as e:  # noqa: BLE001 — отказ сверки блокирует автоматическую запись
            _check_fail(a, failed, CHECK_TABLE_REFS, e)
        # v0.58b (приёмка Т13) — заново на каждой перепроверке, до «ПРАВКА НЕ ЗАВЕРШЕНА» (её причина их называет):
        # заглушка «стало» вместо значения «было» (п. 2), данные для заглушки в источниках ответа и «не хватает данных»
        # против них (п. 3), замена реквизита «было» неподтверждённым, параметр ИЗА в ответе против строки ИЗА тома,
        # вывод «не относится / не требуется» без опоры (п. 1, 4)
        try:
            changed += _reflag_t13(project, a, texts, toks)
        except Exception as e:  # noqa: BLE001 — защитная (круг 7): заглушки на месте значений и подмены реквизитов
            _check_fail(a, failed, CHECK_T13, e)
        # «ПРАВКА НЕ ЗАВЕРШЕНА» — по общему правилу (Т8, B3) после всех флагов: ставится и снимается
        try:
            if recheck_overclaim is not None and recheck_overclaim(a):
                changed += 1
        except Exception as e:  # noqa: BLE001 — защитная (круг 7; раньше без «try» — падала вся перепроверка)
            _check_fail(a, failed, CHECK_READY, e)
        if table_text != (a.get("answer"), a.get("user_answer")):
            try:
                from ..table_refs import refresh_table_checks
                changed += refresh_table_checks(a, corpus)
            except Exception as e:  # noqa: BLE001
                _check_fail(a, failed, CHECK_TABLE_REFS, e)
        if "source_selection_issues" in a:
            try:
                from .source_context import refresh
                old_issues = a.get("source_issues")
                refresh(a)
                changed += int(a["source_issues"] != old_issues)
            except Exception as e:
                _check_fail(a, failed, CHECK_READY, e)
        changed += _set_checks_failed(a, failed)
    return {"changed": changed, "cleared": cleared, "added": added, "no_change": nochange}


# ───────────── выдуманные реквизиты ─────────────
_REQ_PATTERNS = [
    r"(?:лиценз\w*|договор\w*|письм\w*|справк\w*|заключен\w*|протокол\w*|акт\w*)\s*(?:№|N)\s*[\w\-/.‐-―]+",
    r"(?<!\w)(?:ООО|АО|ПАО|ЗАО|МУП|ГУП|ФГБУ|ИП)\s*(?:(?:НТЦ|НПП|НИИ|НПО)\s*)?[«\"][^«»\"]{1,300}[»\"]",
    r"\b\d{2}\.\d{2}\.(?:19|20)\d{2}\b",
]
_REQ_RX = [re.compile(p, re.I) for p in _REQ_PATTERNS]
# дата после названия НОРМАТИВА («ПП РФ от 16.02.2008 № 87») — не реквизит документа проекта
_NORM_BEFORE_RX = re.compile(r"(?:пп|постановлен\w*|приказ\w*|распоряжен\w*|фз|санпин|сп|гост|"
                             r"гн|сн|рд|методик\w*|закон\w*|кодекс\w*)[^\n]{0,60}$", re.I)


_REQ_VOL_TOKS: dict = {}


def requisite_pools(project: str, toks: "list | None" = None) -> tuple:
    """v0.63 (B, п. 3): слова базы проекта (без томов ООС) и томов-адресатов (tok_norm) — для первичного детектора
    реквизитов: настоящий реквизит из тома или из ИЭИ, которого нет во фрагментах поиска, — не выдумка. Тома — из
    corr_sources (если загружены); слова тома — из памяти, пока текст тома тот же."""
    out: list[str] = []
    try:
        pt = project_text_tokens(project)
        if pt:
            out.append(pt)
        texts = volume_texts(project) if toks else {}
        for t in toks or []:
            txt = texts.get(str(t))
            if not txt:
                continue
            hit = _REQ_VOL_TOKS.get((project, str(t)))
            if hit is None or hit[0] is not txt:
                hit = _REQ_VOL_TOKS[(project, str(t))] = (txt, tok_norm(txt))
            out.append(hit[1])
    except Exception as e:  # noqa: BLE001 — без пулов детектор работает как раньше (только по фрагментам)
        print(f"[реквизиты] база проекта и тома для первичной проверки недоступны: {type(e).__name__}: {e}", flush=True)
    return tuple(out)


# Общие с записью правок признаки организаций — в organization_names.
_REQ_NAME_SCAN = 50000      # мест названия в одном пуле; дальше — не подтверждено (организация остаётся названной)


# Круг 6: название должно стоять в источнике ЦЕЛИКОМ. Пул слов не показывает, где название кончается: «ооо чистый город»
# подтверждал и «ООО «Чистый»», и «ООО Чистый Регион» (по первому слову). Конец названия виден в ИСХОДНОМ тексте пула:
# закрывающая кавычка сразу за названием, а у названия без кавычек — следующее слово не с заглавной буквы (тем же
# правилом, каким сторож берёт название без кавычек). Судим только то, что видно: если исходного текста пула нет или
# название в нём не нашлось в том написании, какое можно проверить, — остаётся прежнее правило «после формы»
_ORG_RAW_SCAN = 4000        # мест первого слова названия в исходном тексте; дальше — «проверить нечем»
_ORG_WHOLE_MEMO: dict = {}
_ORG_AL = "0-9A-Za-zА-Яа-яЁё"
_ORG_QOPEN_RX = re.compile(r"[«\"“„‟‘‚‹][ \t]*$")
_ORG_QREST_RX = re.compile(r"\s*(?:([»\"”“’‘›])|[-‐‑–]\s*[" + _ORG_AL + r"]|[" + _ORG_AL + r"])")
_ORG_QTAIL_RX = re.compile(r"([^«»\"“”„‟‹›\n]{1,70})[»\"”“’‘›]")
_ORG_CONT_RX = re.compile(
    r"[-‐‑–][" + _ORG_AL + r"]|[ \t\u00a0\u202f]+"
    r"(?!(?:Согласно|Договор|Письмо|Справка|Приложение|Таблица|Том|Раздел)(?![а-яё]))"
    r"(?!(?:ИНН|ОГРН|ОГРНИП|КПП|ОКПО|ОКАТО|ОКТМО|ОКВЭД|БИК|ФИО|ЕГРЮЛ|ЕГРИП|РФ)(?![" + _ORG_AL + r"]))"
    r"(?![А-ЯЁ][а-яё]+[ \t]+(?:области|района|края|округа|республики)(?![а-яё]))"
    r"(?![А-ЯЁ]\.)[А-ЯЁA-Z][" + _ORG_AL + r"]")


def _org_name_whole_in_raw(t: str, name: str, raw: str, after: str = "", *, identity=None) -> "bool | None":
    """Название t (слова tok_norm; name — как оно написано в проверяемом тексте) стоит в исходном тексте источника после
    формы собственности ЦЕЛИКОМ → True; стоит только началом более длинного названия («Чистый» в «ООО «Чистый город»»)
    → False; после формы собственности не нашлось в написании, которое можно проверить, → None.
    after — проверяемый текст сразу за названием (у названия без кавычек): если он продолжается теми же словами, что и
    название источника («ООО Чистый город по договору» — правило взяло «Чистый», «город» со строчной стоит за ним), это
    то же название целиком."""
    aft = tok_norm(after[:160]) if after else ""
    # итог — из памяти: одна и та же организация проверяется в каждом ответе проекта, а исходный текст базы один
    mk = (id(raw), t, name, aft[:60], identity)
    hit = _ORG_WHOLE_MEMO.get(mk)
    if hit is not None and hit[0] is raw:
        return hit[1]
    r = _org_name_whole_scan(t, name, raw, aft, identity)
    if len(_ORG_WHOLE_MEMO) >= 4000:
        _ORG_WHOLE_MEMO.clear()
    _ORG_WHOLE_MEMO[mk] = (raw, r)
    return r


def _org_name_whole_scan(t: str, name: str, raw: str, aft: str, identity=None) -> "bool | None":
    words = t.split()
    if not words or not raw:
        return None
    rx = re.compile((r"[^" + _ORG_AL + r"]{1,6}").join(re.escape(w).replace("е", "[её]") for w in words)
                    + r"(?![" + _ORG_AL + r"])", re.I)
    first = re.split(r"[^" + _ORG_AL + r"]+", (name or "").strip(" \t«»\"“”„‟‘’‚‛‹›"))[0] if name else ""
    w0 = words[0]
    seen: set = set()
    hits = examined = 0
    for v in dict.fromkeys(x for x in (first, first.upper(), first.capitalize(), w0.capitalize(), w0.upper(), w0) if x):
        p = raw.find(v)
        while p >= 0:
            hits += 1
            if hits > _ORG_RAW_SCAN:
                return None
            if p not in seen and (p == 0 or not raw[p - 1].isalnum()):
                seen.add(p)
                mm = rx.match(raw, p)
                if mm and named_organization(tok_norm(raw[max(0, p - 130): p]), normalized=True):
                    examined += 1
                    if identity is not None:
                        prefix = raw[max(0, p - 130):p]
                        if ((identity and legal_identity(prefix) != identity)
                                or not same_spelling(raw[p:mm.end()], name)
                                or disputed_mention(prefix, raw[mm.end():mm.end() + 130])):
                            p = raw.find(v, p + 1)
                            continue
                        if _ORG_QOPEN_RX.search(raw, max(0, p - 4), p) and not re.match(
                                r'\s*[»"”“’‘›]', raw[mm.end():mm.end() + 8]):
                            p = raw.find(v, p + 1)
                            continue
                    rest = raw[mm.end(): mm.end() + 80]
                    if _ORG_QOPEN_RX.search(raw, max(0, p - 4), p):
                        mc = _ORG_QREST_RX.match(rest)
                        if mc is None or mc.group(1):
                            return True               # за названием — закрывающая кавычка (или знак): название целиком
                        if aft:
                            mt = _ORG_QTAIL_RX.match(rest)        # хвост названия источника до закрывающей кавычки
                            tail = tok_norm(mt.group(1)) if mt else ""
                            if tail.strip() and aft.startswith(tail):
                                return True           # проверяемый текст продолжается тем же хвостом названия
                    elif not _ORG_CONT_RX.match(rest):
                        return True                   # без кавычек: дальше не слово с заглавной буквы
            p = raw.find(v, p + 1)
    return False if examined else None


def _org_name_state(t: str, pools: tuple, raws: tuple = (), name: str = "", after: str = "", *, identity=None) -> str:
    """Название организации t (слова по tok_norm) в пулах: «whole» — стоит после формы собственности целиком (или конец
    названия проверить нечем — как раньше); «prefix» — после формы собственности стоит только началом более длинного
    названия; «none» — после формы собственности не стоит. raws — исходные тексты пулов в том же порядке («» — нет)."""
    if not t:
        return "none"
    pat = " " + t + " "
    state = "none"
    for k, pl in enumerate(pools):
        i = pl.find(pat) if pl else -1
        n = 0
        hit = False
        while i >= 0 and n < _REQ_NAME_SCAN:
            prefix = pl[max(0, i - 110): i + 1]
            if named_organization(prefix, normalized=True) and (not identity or legal_identity(prefix) == identity):
                hit = True
                break
            i = pl.find(pat, i + 1)
            n += 1
        if not hit:
            continue
        raw = (raws[k] if k < len(raws) else "") or _pool_raw(pl)
        if not raw:
            # Старые индексы без исходного текста не доказывают значимые знаки.
            if identity is not None and re.search(r"[^\w\s‐‑-]", name):
                continue
            return "whole"
        result = _org_name_whole_in_raw(t, name, raw, after, identity=identity)
        if result is True or (identity is None and result is None):
            return "whole"
        state = "prefix"
    return state


def _org_name_in_pools(t: str, pools: tuple, raws: tuple = (), name: str = "", *, before=None) -> bool:
    """Название организации t (слова по tok_norm) стоит в одном из пулов после формы собственности — и целиком, если
    передан исходный текст пулов (raws)."""
    identity = legal_identity(before) if before is not None else None
    return _org_name_state(t, pools, raws, name, identity=identity) == "whole"


_ORG_POOL_RAWS: dict = {}       # id(пул слов) → [пул слов, исходный текст или его части] — тома-адресаты перепроверки


def _pool_raw_register(pl: str, parts: list) -> None:
    """Запомнить исходный текст пула слов pl (части — тексты томов в том же порядке; склеиваются при первой нужде)."""
    if not pl:
        return
    if len(_ORG_POOL_RAWS) >= 16:
        _ORG_POOL_RAWS.clear()
    _ORG_POOL_RAWS[id(pl)] = [pl, parts]


def _pool_raw(pl: str) -> str:
    """Исходный текст пула слов: база проекта (кэш _PROJECT_KEYS), том-адресат первичного детектора (кэш
    requisite_pools) или тома-адресаты перепроверки (_pool_raw_register); иначе «»."""
    if not pl:
        return ""
    for _mt, rec in list(_PROJECT_KEYS.values()):
        if rec.get("tokens") is pl:
            return rec.get("text") or ""
    for txt, toks in list(_REQ_VOL_TOKS.values()):
        if toks is pl:
            return txt
    hit = _ORG_POOL_RAWS.get(id(pl))
    if hit is not None and hit[0] is pl:
        if not isinstance(hit[1], str):
            hit[1] = " ".join(hit[1])
        return hit[1]
    return ""


def _req_in_pools(tok: str, text: str, a: int, b: int, pools: tuple) -> bool:
    """Реквизит tok (место text[a:b]) подтверждён базой проекта или томом-адресатом — по правилам сторожа перепроверки
    (docx_writer): организация — название в кавычках по границам слов; «документ № N» — номер рядом с тем же типом
    документа / «№» / датой; дата — одной записью «№ N от Д» со своим номером, без номера — сама дата."""
    try:
        from ..output import docx_writer as DW
        if re.fullmatch(r"\d{2}\.\d{2}\.(?:19|20)\d{2}", tok):
            p = DW._b_date_parts(tok)
            if not p:
                return False
            forms = DW._b_date_forms(p)
            for mr in DW._B_REC_RX.finditer(text, max(0, a - 90), min(len(text), b + 90)):
                if mr.start() <= a and b <= mr.end():
                    num = (mr.group("n1") or mr.group("n2") or "").rstrip(".-‐‑–/")
                    num_t = DW._tok_norm(num).strip()
                    return bool(num_t) and any(DW._b_pair_in(num_t, forms, pl) for pl in pools)
            return any(DW._b_in_pools(f, pools) for f in forms)
        name = re.search(r"[«\"]([^»\"]+)[»\"]", tok)
        if name:
            return _org_name_in_pools(DW._tok_norm(name.group(1)).strip(), pools, (), name.group(1))
        mn = re.search(r"(?:№|N)\s*\S", tok)
        if mn:
            if re.fullmatch(r"(?:19[5-9]\d|20[0-4]\d)", tok[mn.end() - 1:].strip().rstrip(".,;:-–/")):
                # проверка v0.63 (R63-03): номер, похожий на год («письмо № 2025»), база «подтверждает» датами писем
                # («письмо от 04.12.2025») — такой номер без своей даты остаётся названным, как в main
                return False
            return DW._ref_confirmed("№ " + tok[mn.end() - 1:], text, a + mn.start(), pools, requisite=True,
                                     raws=tuple(DW._raw_of_tokens(pl) for pl in pools))
    except Exception:  # noqa: BLE001 — сверка вторична: без неё реквизит остаётся названным, как раньше
        return False
    return False


def _qfold(s: str) -> str:
    """v0.63, круг 5: копия текста для проверок — парные “…”, „…“, ‘…’ записаны как «…» (docx_writer.quote_fold; длина и
    места знаков те же). Сам текст не меняется: найденное возвращается так, как написано в тексте.
    Круг 6 (R4-07): без «except» — сбой свёртки не должен молча вернуть проверку к виду «только «…» и "…"»; модуль
    docx_writer импортируется здесь, а не в начале файла, только из-за взаимного импорта."""
    from ..output.docx_writer import quote_fold
    return quote_fold(s or "")


def unsupported_requisites(text: str, context: str, pools: tuple = ()) -> list[str]:
    """Реквизиты в ответе, которых нет ни в одном фрагменте контекста. pools (v0.63) — слова базы проекта и
    томов-адресатов (requisite_pools): реквизит, который подтверждают они, не называется.
    v0.63, круг 5: организация в кавычках “…”, „…“, ‘…’ — та же организация, что в «…»: поиск идёт по копии текста со
    свёрнутыми кавычками (scan), а в список попадает запись так, как она стоит в тексте (src) — по ней её потом находят
    заглушка при записи, пометки сдаточных и карточка."""
    pools = tuple(p for p in (pools or ()) if p)
    src = text or ""
    scan = _qfold(src)
    ctx = normalize(_qfold(context))
    ctx_digits = re.sub(r"\D", " ", ctx)
    org_tokens = (tok_norm(context), *pools)
    org_names: set[int] = set()
    out: list[str] = []
    for rx in _REQ_RX:
        for m in rx.finditer(scan):
            tok, ftok = src[m.start():m.end()], m.group(0)
            if "___" in tok or "__" in tok:
                continue                      # плейсхолдер «№ ___» — не выдумка
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tok) and _NORM_BEFORE_RX.search(scan[max(0, m.start() - 60):m.start()]):
                continue                      # дата норматива (ПП-87 от 16.02.2008)
            if re.search(r"(?:№|N)\s*[\w]{1,2}$", tok):
                continue                      # обрезанный «№ пр» — не судим
            # Н-1. Для организации ошибочно принимать за подтверждение фрагмент более
            # длинного названия, общеупотребительное слово или отдельно совпавшие цифры.
            name = re.search(r'[«"]([^»"]+)[»"]', ftok)
            if name:
                key = tok_norm(name.group(1)).strip()
                org_names.add(m.start() + name.start())
                if (not _org_name_in_pools(key, org_tokens, (context,), name.group(1), before=ftok[:name.start()])
                        and tok not in out):
                    out.append(tok)
                continue
            tn = normalize(ftok)
            digits = re.findall(r"\d{2,}", tn)
            if tn in ctx:
                continue
            if digits and all(f" {d} " in f" {ctx_digits} " for d in digits):
                continue
            if pools and _req_in_pools(ftok, scan, m.start(), m.end(), pools):
                continue                      # v0.63: есть в базе проекта или в томе-адресате — настоящий
            if tok not in out:
                out.append(tok)
    for start, end in quoted_organizations(scan):
        name = scan[start + 1:end - 1]
        key = tok_norm(name).strip()
        if start in org_names or "__" in name:
            continue
        org_names.add(start)
        if not _org_name_in_pools(key, org_tokens, (context,), name, before=scan[max(0, start - 125):start]):
            if src[start:end] not in out:
                out.append(src[start:end])
    return out


# ───────────── неподтверждённые ЧИСЛА в «стало» ─────────────
# \u0447\u0438\u0441\u043b\u043e: \u0441 \u0440\u0430\u0437\u0440\u044f\u0434\u0430\u043c\u0438 \u0447\u0435\u0440\u0435\u0437 \u043f\u0440\u043e\u0431\u0435\u043b (\u00ab3 827,05\u00bb) \u0418\u041b\u0418 \u0441\u043f\u043b\u043e\u0448\u043d\u043e\u0439 \u0437\u0430\u043f\u0438\u0441\u044c\u044e (\u00ab3827,05\u00bb, \u00ab2968\u00bb) \u2014 \u043f\u0440\u0438\u0451\u043c\u043a\u0430
# \u04227: \u0441\u043f\u043b\u043e\u0448\u043d\u044b\u0435 \u0447\u0438\u0441\u043b\u0430 \u043e\u0442 1000 \u0434\u0435\u0442\u0435\u043a\u0442\u043e\u0440 \u043d\u0435 \u0432\u0438\u0434\u0435\u043b \u0432\u043e\u0432\u0441\u0435 (\u00ab3827,05 \u043c\u00bb \u0432 \u0422\u041a\u0420.\u0410\u0414 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u043b\u043e
# \u00ab3 827,05 \u043c\u00bb \u0432 \u00ab\u0441\u0442\u0430\u043b\u043e\u00bb \u2014 \u043b\u043e\u0436\u043d\u0430\u044f \u0442\u0440\u0435\u0432\u043e\u0433\u0430; \u00ab2968 \u0430\u0432\u0442./\u0441\u0443\u0442\u00bb \u0432 \u00ab\u0441\u0442\u0430\u043b\u043e\u00bb \u043d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u044f\u043b\u043e\u0441\u044c)
# v0.58 (Т11, п. 5): число перед точкой/запятой конца фразы («высота 0,5.», «374, из них») раньше не находилось
# вовсе — «(?![\d.,])» отбрасывало его; теперь отбрасывается только продолжение числа («1.5.3», «0,25,» в «0,25,0,5»
# по-прежнему не делится), а знак препинания после числа — нет
_NUM_TOK_RX = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)(?:[.,]\d+)?(?!\d|[.,]\d)")


# не числа-значения: коды ФККО, даты, шифры, обозначения нормативов (тестировщик №4:
# ложное «31» из «31 мая 2023 г.» заблокировало верные правки №25 и №48)
_NOT_VALUE_RXS = [
    re.compile(r"\b\d\s\d{2}\s\d{3}\s\d{2}\s\d{2}\s\d\b"),                       # ФККО
    re.compile(r"\b\d{1,2}\s+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
               r"\w*(?:\s+\d{4})?(?:\s*г(?:ода|\.)?)?", re.I),                          # 31 мая 2023 г.
    # 16.02.2008; не начало шифра норматива «СанПиН 1.2.3685-21» (v0.58: иначе хвост «-21,» оставался числом —
    # после правки _NUM_TOK_RX число перед запятой стало видно)
    re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b(?![-–‑]\d)"),
    re.compile(r"(?<![\w./-])(?:19|20)\d{2}-\d{1,2}-\d{1,2}(?!\w|[-./]\d)"),
    re.compile(r"\b(?:ФЗ|ПП(?:\s*РФ)?)\s*(?:№\s*)?\d+(?:-р|-ФЗ)?", re.I),
    re.compile(r"(?:№|N)\s*[\w./\-–‑]+", re.I),                                          # № 2409-р, № 717/14/15-П-1
    # номер пункта списка в начале строки «15. Общие положения», «3) …» — не значение (v0.58: после правки
    # _NUM_TOK_RX число перед точкой стало видно)
    re.compile(r"(?m)^[ \t]*\d{1,3}[.)](?=[ \t]+\S)"),
    re.compile(r"\b\d+(?:[/\-–‑]\d+)+(?:[/\-–‑][А-ЯA-Zа-яa-z\d.]+)+"),                   # 002-20/С
    re.compile(r"\b(?:ст|стать\w+|п|пп|пункт\w*|табл\w*|таблиц\w*|рис\w*|прил\w*|приложени\w*|раздел\w*|глав\w*|"
               r"том\w*|лист\w*|ИЗА|источник\w*(?:\s*№|\s*(?=\.))?)\.?\s*(?:№\s*)?\d+(?:\.\d+)*"
               r"(?:\s*(?:,|и|–|-|‑|—)\s*(?:№\s*)?\d+(?:\.\d+)*)*", re.I),
]
_UNIT_FAMILIES = [
    *SCALED_UNITS,
    # интенсивность движения и расходы (приёмка Т7, №55: «2968 авт./сут», «255 авт./ч» проходили без проверки).
    # Семейство — полная единица с её знаменателем: рубли и рубли за тонну не взаимозаменяемы.
    ("avtday", r"авт\w*\.?\s*/\s*сут\w*"), ("avth", r"авт\w*\.?\s*/\s*ч\w*"), ("edh", r"ед\w*\.?\s*/\s*ч\w*"),
    ("shth", r"шт\w*\.?\s*/\s*ч\w*"), ("tday", r"т\s*/\s*сут\w*"),
    ("m3year", r"(?:м[³3]|куб\.?\s*м)\s*/\s*год"),
    ("mgl", r"мг\s*/\s*л\b"), ("mgkg", r"мг\s*/\s*кг\b"),
    ("t_m3", r"т\s*/\s*м[³3]"), ("kg_m3", r"кг\s*/\s*м[³3]"), ("mg_m3", r"мг\s*/\s*м[³3]"),
    ("mg_s", r"мг\s*/\s*с(?:ек\w*)?\b"), ("g_s", r"г\s*/\s*с(?:ек\w*)?\b"),
    ("t_year", r"(?:т|тонн\w*)\s*/\s*год"), ("kg_year", r"кг\s*/\s*год"),
    ("m3_s", r"(?:м[³3]|куб\.?\s*м)\s*/\s*с(?:ек\w*)?\b"), ("m3_h", r"(?:м[³3]|куб\.?\s*м)\s*/\s*ч\w*"),
    ("m3_day", r"(?:м[³3]|куб\.?\s*м)\s*/\s*сут\w*"), ("km_h", r"км\s*/\s*ч\w*"), ("l_s", r"л\s*/\s*с\b"),
    ("ms", r"м\s*/\s*с(?:ек\w*)?\b"),
    ("rub_t", r"руб\w*\.?\s*/\s*(?:т|тонн\w*)\b"),
    ("mes", r"мес\w*"), ("mm", r"мм\b"), ("mg", r"мг\b"), ("m3", r"м[³3]|куб\w*\.?\s*м\w*"),
    ("m2", r"м[²2]|кв\.?\s*м\w*"), ("km", r"км\b|километр\w*"), ("ha", r"га\b|гектар\w*"),
    ("db", r"дб\s?а?\b"), ("kg", r"кг\b"), ("pct", r"%|процент\w*"), ("chel", r"чел\w*"),
    ("sht", r"шт\w*|штук\w*"), ("rub", r"руб\w*"), ("deg", r"°\s?[cс]|град\w*"),
    # «т» — не сокращения «т.е.», «т.д.», «т.п.», «т.к.», «т.ч.» (Т8, проверка F4: «5 т.е. по оси» давало
    # «5 т»); «дней/дня/дн.» — те же сутки (Т8, проверка R4: «7 суток» проверялось, «5 дней» — нет)
    ("t", r"т\b(?!\.\s?[а-яё]\.)|тонн\w*"), ("m", r"м\b|метр\w*"),
    ("sut", r"сут\w*|дн(?:ей|я|и)\b|дн\.|день\b"), ("h", r"ч\b|час\w*"),
]
_UNIT_AFTER_RX = re.compile(r"^\s{0,2}(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _UNIT_FAMILIES) + ")", re.I)


# номер пункта списка ВНУТРИ строки (v0.58, находка проверки: маска «^15.» выше видит номер только в начале строки,
# а список, склеенный ИИ в абзац, — «…следующее: 1) Заменены …. 2) Уточнены …», «…стока. 12. Пересчёт …», «…: 14.
# Термины … и 15. Общие положения» — давал метку на номерах от 10). Кандидат — число + «.»/«)» + пробел + заглавная
# (или «, (). Номер пункта, если перед ним конец фразы («;», «!», «?», «.» после слова от 5 букв, скобки, кавычки или
# числа — не после сокращения «т.ч.», «п.», «ок.»), начало строки, двоеточие при «)» — или есть соседний номер того же
# списка (N−1 / N+1 с тем же знаком, причём хотя бы один из пары стоит после конца фразы / двоеточия / с начала
# строки). Одиночное «и 15. Общие положения» без соседа по форме не отличить от значения в конце фразы («из них 5 и
# 15. Остальные…», «Количество: 374. Из них…») — это та самая слепая зона, которую закрыла правка _NUM_TOK_RX, поэтому
# такое число проверяется по источникам (метка — только если его нет ни во фрагментах, ни в замечании, ни в базе)
_LIST_MARK_RX = re.compile(r"(?<![\d.,])(\d{1,3})([.)])(?=[ \t]+[«\"(]?[А-ЯЁA-Z])")
_ABBR_TAIL_RX = re.compile(r"([А-ЯЁа-яёA-Za-z]*)\.$")


def _list_marker_spans(s: str) -> list[tuple[int, int]]:
    """Позиции номеров пунктов списка внутри строки (см. _LIST_MARK_RX) — для маски «не значение»."""
    cands: list[tuple[int, str, int, int, str]] = []      # (номер, знак, начало, конец, сила: strong/colon/weak)
    for m in _LIST_MARK_RX.finditer(s or ""):
        pb = s[: m.start()].rstrip(" \t ")
        last = pb[-1:]
        if last in ("", "\n", "\r", ";", "!", "?"):
            kind = "strong"
        elif last == ":":
            kind = "colon"
        elif last == ".":
            prev = pb[-2:-1]
            wm = _ABBR_TAIL_RX.search(pb)
            kind = "strong" if (prev in (")", "»", "\"") or prev.isdigit() or (wm and len(wm.group(1)) >= 5)) \
                else "weak"
        else:
            kind = "weak"
        cands.append((int(m.group(1)), m.group(2), m.start(1), m.end(1), kind))
    out: list[tuple[int, int]] = []
    for n, sign, a, b, kind in cands:
        nb = [k for nn, ss, _, _, k in cands if ss == sign and abs(nn - n) == 1]
        if kind == "strong" or (kind == "colon" and (sign == ")" or nb)) \
                or (kind == "weak" and any(k in ("strong", "colon") for k in nb)):
            out.append((a, b))
    return out


# В примечании «страницы PDF 197–198, 198 м» последние 198 м остаются
# величиной. Не поглощаем продолжения шифров, дроби и интервалы с единицей.
_PAGE_LABEL = re.compile(r"\b(?:стр\.?\s*|страниц(?:а|ы|е|у|ах|ам|ами)?\s+|PDF\s+)(?:№\s*)?(?=\d)", re.I)
_PAGE_NUMBER = r"[0-9]{1,5}(?!\w|[.,/]\d)"
_PAGE_ITEM = re.compile(_PAGE_NUMBER + r"(?:[ \t ]*[-‐–—‑][ \t ]*(?:№\s*)?" + _PAGE_NUMBER + r")?")
_PAGE_NEXT = re.compile(r"(?:[ \t ]*,\s+|\s+и\s+)(?:№\s*)?", re.I)
_PAGE_MORE = re.compile(r"(?:\s*[-‐–—‑/]\s*\d|[  \u202f]\d{3}(?!\d))")


def _mask_pages(text: str) -> str:
    parts = []
    start = 0
    for label in _PAGE_LABEL.finditer(text):
        i = label.end()
        while item := _PAGE_ITEM.match(text, i):
            end = item.end()
            if _PAGE_MORE.match(text, end) or _UNIT_AFTER_RX.match(text[end:end+40].lstrip()):
                break
            parts.extend((text[start:i], " " * (end-i)))
            start = end
            sep = _PAGE_NEXT.match(text, end)
            if not sep:
                break
            i = sep.end()
    return "".join(parts) + text[start:] if parts else text


def _mask_not_values(s: str) -> str:
    from .source_designations import mask_designations
    # номера пунктов списка — по исходному тексту (маски ниже затирают «п.», «т.ч.» и конец фразы пробелами);
    # все замены сохраняют длину, позиции совпадают
    spans = _list_marker_spans(s or "")
    s = mask_designations(_mask_pages(s or ""))
    for rx in _NOT_VALUE_RXS:
        s = rx.sub(lambda m: " " * len(m.group(0)), s)
    for a, b in spans:
        s = s[:a] + " " * (b - a) + s[b:]
    return s


def _num_unit_pairs(s: str) -> tuple[set[str], set[tuple[str, str]]]:
    def _canon(t: str) -> str:
        t = re.sub(r"\s", "", t).replace(",", ".")
        return t.rstrip("0").rstrip(".") if "." in t else t      # 0,20 == 0.2, но 20 ≠ 2
    nums: set[str] = set()
    pairs: set[tuple[str, str]] = set()
    for m in _NUM_TOK_RX.finditer(s or ""):
        c = _canon(m.group(0))
        nums.add(c)
        um = _UNIT_AFTER_RX.match(s[m.end(): m.end() + 14])
        if um:
            pairs.add((c, um.lastgroup or ""))
    return nums, pairs


# ключи слов подписи строки таблицы: первые 4 буквы слов от 3 букв («Сумма La» ↔ «La сумм, дБА 49»,
# «L норм. экв.» ↔ «L норм. экв.на…» — 5-буквенные основы _sig_words тут не совпадали: «сумма» ≠ «сумм»,
# «жилая» ≠ «жилым»); общие слова шапок и единицы измерения рядом с любым числом — не ключи
_KEY_STOP = {"для", "при", "или", "что", "как", "это", "все", "всег", "итог", "том", "тома", "лист", "стр", "табл",
             "наим", "знач", "вели", "пока", "един", "изме", "номе", "прим", "данн", "пара", "коли", "дба", "чел",
             "руб", "год", "года", "сут", "мес", "час", "тонн", "куб", "его", "так", "без", "над", "под", "про",
             "чере", "согл", "соот", "разд", "пунк", "прил"}


def _keys(text: str) -> set[str]:
    out: set[str] = set()
    for w in re.findall(r"[а-яa-z]{3,}", (text or "").lower().replace("ё", "е")):
        k = w[:4]
        if k not in _KEY_STOP and w not in _KEY_STOP:
            out.add(k)
    return out


def _row_words(text: str, pos: int) -> set[str] | None:
    """Число в позиции pos стоит в строке markdown-таблицы («Высота источника | 0,2 | 5») → ключи слов
    подписи строки (первая ячейка с буквами) и заголовка его столбца; не в таблице — None (Т8, B5)."""
    ls = text.rfind("\n", 0, pos) + 1
    le = text.find("\n", pos)
    line = text[ls: le if le >= 0 else len(text)]
    if line.count("|") < 2:
        return None
    cells = line.split("|")
    col = line[: pos - ls].count("|")
    label = next((c for c in cells if re.search(r"[А-Яа-яЁёA-Za-z]{3,}", c)), "")
    words = set(_keys(label))
    block: list[str] = []                       # строки этой же таблицы выше текущей
    for ln in reversed(text[:ls].split("\n")[:-1]):
        if ln.count("|") < 2:
            break
        block.append(ln)
    block.reverse()
    head = ""
    for i, ln in enumerate(block):
        if i and re.fullmatch(r"[\s|:\-–—]+", ln):
            head = block[i - 1]                 # заголовок — строка над «---|---»
            break
    if not head and block:
        head = block[0]
    hc = head.split("|") if head else []
    if col < len(hc):
        words |= _keys(hc[col])
    return words


def _words_near(canon: str, words: set[str], text: str, positions: list[int], radius: int = 120) -> bool:
    """Рядом (±radius знаков) с одним из вхождений числа в text есть хоть один из ключей слов подписи."""
    for p in positions[:300]:
        if _keys(text[max(0, p - radius): p + radius]) & words:
            return True
    return False


def _table_num_in_volume(canon: str, raw: str, shall: str, toks: list[str], texts: dict[str, str]) -> bool:
    """Число без единицы из «стало» подтверждается томом (Т8, B5): не из таблицы — любым вхождением
    (как раньше); из строки markdown-таблицы — только вхождением рядом с подписью строки/заголовком."""
    rx = re.compile(r"(?<![\d.,])" + re.escape(raw.strip()) + r"(?![\d])")
    words: set[str] = set()
    for mm in list(rx.finditer(shall))[:3]:
        w = _row_words(shall, mm.start())
        if w is None:
            return True
        words |= w
    if not words:
        return True
    for t in toks:
        text = texts.get(t) or ""
        if _words_near(canon, words, text, [p for p, _f in _vol_num_index(t, text).get(canon, [])]):
            return True
    return False


# ПИКЕТАЖ — одно значение, а не два числа (Т8, Б-Т8-5: №27 «участок км 35+200 – км 41+120» — второй пикет
# выдуман, ПК 2 — км 42+264,5 – 48+187; «41» и «120» по отдельности находились в любом контексте). С приставкой
# «км»/«ПК» — и с пробелами вокруг «+»; без приставки — только слитно и с 2–3 цифрами метров («2+3» — не пикет)
_PICKET_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])(?P<pre>км|пк)\.?\s*(?P<k>\d{1,4})\s*\+\s*(?P<m>\d{1,3}(?:[.,]\d+)?)(?![\d+]|[.,]\d)|"
    r"(?<![\d.,+])(?P<k2>\d{1,4})\+(?P<m2>\d{2,3}(?:[.,]\d+)?)(?![\d+]|[.,]\d)", re.I)
_PICKET_TAG = "пикетаж"
_VOL_PICKETS: dict[tuple[str, int], set[str]] = {}
_PICKET_LABEL_RX = re.compile(r"\(" + _PICKET_TAG + r"\s+(?:км\s+|ПК\s+)?(\d{1,4})\+([\d.,]+)\)$")


def _picket_key(k: str, m: str) -> str:
    """«35+200,0» → «35+200», «ПК 136+50,00» → «136+50» (одна запись при любом числе нулей)."""
    m = m.replace(",", ".")
    if "." in m:
        m = m.rstrip("0").rstrip(".")
    return f"{int(k)}+{m}"


def _picket_keys(text: str) -> set[str]:
    out: set[str] = set()
    for pm in _PICKET_RX.finditer(text or ""):
        out.add(_picket_key(pm.group("k") or pm.group("k2"), pm.group("m") or pm.group("m2")))
    return out


def _picket_confirmed(label: str, toks: list[str], texts: dict[str, str], project: str | None,
                      pk: str | None) -> bool:
    """Пикет из метки детектора есть в томе-адресате или в базе проекта (документ своего ПК или без ПК)."""
    lm = _PICKET_LABEL_RX.search(label or "")
    if not lm:
        return False
    key = _picket_key(lm.group(1), lm.group(2))
    for t in toks:
        ck = (t, len(texts.get(t) or ""))
        if ck not in _VOL_PICKETS:                # пикеты тома — один проход, кэш на процесс
            if len(_VOL_PICKETS) > 8:
                _VOL_PICKETS.clear()
            _VOL_PICKETS[ck] = _picket_keys(texts.get(t) or "")
        if key in _VOL_PICKETS[ck]:
            return True
    if not project:
        return False
    rec = _project_corpus(project)
    text, starts, pks = rec.get("text") or "", rec.get("starts") or [], _corpus_pks(project, rec)
    if not text or not starts:
        return False
    if "picket_idx" not in rec:                  # все пикеты базы — один проход, кэш на процесс
        idx: dict[str, list[int]] = {}
        for pm in _PICKET_RX.finditer(text):
            idx.setdefault(_picket_key(pm.group("k") or pm.group("k2"), pm.group("m") or pm.group("m2")),
                           []).append(pm.start())
        rec["picket_idx"] = idx
    import bisect
    for p in rec["picket_idx"].get(key, [])[:3000]:
        ci = bisect.bisect_right(starts, p) - 1
        cpk = pks[ci] if 0 <= ci < len(pks) else None
        if not (pk and cpk and cpk != pk):
            return True
    return False


# ОДНОЗНАЧНОЕ ЧИСЛО С ПОДПИСЬЮ без единицы (Т8, Б-Т8-5, №28: «служащих — 2», «МОП: 2»): проверяется, как
# «2 чел.», но подтверждается только тем же числом РЯДОМ с той же подписью (в контексте любое «2» есть
# всегда). Подпись — слово перед « — »/«: » в той же строке; номер списка («отходов:\n1.»), отрицательное
# число таблицы («дБА -2»), единица вместо подписи, классы/категории/ПК/этапы — не подпись
_LABEL_BEFORE_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])([А-Яа-яЁёA-Za-z]{3,})[»\")]?(?:[ \t]+[—–-][ \t]+|[ \t]*:[ \t]*)\Z")
# слова-«номера», а не количества: «класс опасности — 4», «категория — 3», «этап — 2» (в подписи и перед ней)
_LABEL_NOT_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:класс|категор|групп|степен|опасн|этап|очеред|пусков|комплекс|"
                           r"вариант|тип|разряд|уровн|позици|номер|пункт|раздел|прил|табл|рис|стр|лист|том|итог|всег|"
                           r"ПК(?![А-Яа-яЁё]))", re.I)
_LABELLED_TAG = re.compile(r"^(\d) \(([А-Яа-яЁёA-Za-z]{3,}) — \1\)$")
_NEXT_TRIPLET = re.compile(r"[ \u00a0\u202f\u2009]\d{3}(?!\d)")


def _num_label(text: str, start: int, end: int) -> str:
    """Подпись однозначного числа без единицы («служащих» у «служащих — 2») или «»."""
    nxt = text[end: end + 1]
    if _NEXT_TRIPLET.match(text, end):
        return ""                                # вся величина «1 200,50 м³» проверяется через _NUM_TOK_RX
    if nxt == "+":
        return ""                                # «2+3» — не значение с подписью
    win = text[max(0, start - 40): start]
    lm = _LABEL_BEFORE_RX.search(win)
    if not lm:
        return ""
    # номер пункта списка, а не значение: «использовать: 1) Методика…», «требуется: 1. Определить…» (реальные
    # «Задания расчётчику» №10, №41); «(служащих — 2)» — скобка закрывает открытую перед подписью
    if nxt == ")" and win.rfind("(") <= win.rfind(")"):
        return ""
    if nxt == "." and ":" in lm.group(0) and text[start:end] == "1":
        return ""
    w = lm.group(1)
    if _LABEL_NOT_RX.search(text[max(0, start - 30): start]) or _UNIT_AFTER_RX.match(w + " "):
        return ""
    return w


def _labelled_hits(c: str, word: str, low: str):
    """Позиции слов той же основы, что и подпись (первые 4 буквы), у которых ВПЛОТНУЮ стоит число c: до 12 знаков
    перед словом («3 служащих») или до 15 после его конца («служащие — 3», «| Служащие | 3 |»). Шире нельзя:
    «служащие — 3 чел.; таблица 2» подтверждало бы «служащих — 2»."""
    stem = word.lower().replace("ё", "е")[:4]
    nrx = re.compile(r"(?<![\d.,])" + re.escape(c) + r"(?!\d|[.,]\d)")
    for sm in re.finditer(r"(?<![а-яa-z])" + re.escape(stem) + r"[а-яa-z]*", low):
        spans = ((max(0, sm.start() - 12), sm.start()), (sm.end(), sm.end() + 15))
        # У границы окна оставшаяся часть числа может быть уже за окном.
        if any(nrx.match(low, m.start()) and not _NEXT_TRIPLET.match(low, m.end())
               for start, stop in spans for m in nrx.finditer(low, start, stop)):
            yield sm.start()


def _labelled_near(c: str, word: str, text: str) -> bool:
    """То же число c у слова той же основы, что и подпись (_labelled_hits)."""
    return next(_labelled_hits(c, word, (text or "").lower().replace("ё", "е")), None) is not None


def _labelled_in_project(project: str | None, c: str, word: str, pk: str | None) -> bool:
    """Число с подписью — в базе проекта (без томов ООС) рядом с той же подписью, в документе своего ПК или без
    ПК (ПОС ПК 1 не подтверждает «служащих — 2» тома ПК 2)."""
    if not project:
        return False
    rec = _project_corpus(project)
    text, starts, pks = rec.get("text") or "", rec.get("starts") or [], _corpus_pks(project, rec)
    if not text or not starts:
        return False
    if "low" not in rec:
        rec["low"] = text.lower().replace("ё", "е")
    import bisect
    for p in _labelled_hits(c, word, rec["low"]):
        ci = bisect.bisect_right(starts, p) - 1
        cpk = pks[ci] if 0 <= ci < len(pks) else None
        if not (pk and cpk and cpk != pk):
            return True
    return False


def rounds_to(c: str, v: str) -> bool:
    """v0.58b (Т13, №4: «3,827 км» в «стало» при «3.82705 км» в справке по ПК — ложная метка «число не подтверждено»):
    c (канон «3.827») — округление v («3.82705») до знаков c; у v знаков после запятой больше, у c — от 3 значащих
    цифр («0,2» из «0,213467» — не округление, а другое значение)."""
    if not c or not v or c == v or not re.fullmatch(r"\d+(?:\.\d+)?", c) or not re.fullmatch(r"\d+(?:\.\d+)?", v):
        return False
    d = len(c.split(".")[1]) if "." in c else 0
    dv = len(v.split(".")[1]) if "." in v else 0
    if dv <= d or len(re.sub(r"\D", "", c).lstrip("0")) < 3:
        return False
    return abs(float(v) - float(c)) <= 0.5 * 10 ** -d + 1e-9


def unsupported_numbers(text: str, context: str, *, strict_units: bool = True,
                        project: str | None = None) -> list[str]:
    """Числа из «стало», которых нет в источниках (фрагменты, паспорт, замечание):
    сочинённые значения. Годы, номера пунктов/таблиц/источников, коды ФККО, даты,
    шифры и обозначения нормативов не считаются. Число С ЕДИНИЦЕЙ («200 м»,
    «70 дБА») подтверждается только той же парой «число + единица» в источниках
    (тестировщик №4: «СЗЗ 200 м» проходило, потому что «200» где-то встречалось).
    project — характерные числа (specific_number) подтверждает и любой том проекта, кроме
    томов ООС (приёмка Т7: «134,8 га» есть в ИЭИ стр. 12, но не во фрагментах ответа).
    Т8, B5: однозначные числа проверяются, если у них есть единица («5 м/с», «8 ч», «2 м» раньше
    не проверялись никогда); число без единицы из строки markdown-таблицы подтверждается только
    вхождением рядом (±120 знаков) со значимым словом подписи строки или заголовка столбца."""
    def _canon(t: str) -> str:
        t = re.sub(r"\s", "", t).replace(",", ".")
        return t.rstrip("0").rstrip(".") if "." in t else t
    ctx_nums, ctx_pairs = _num_unit_pairs(context or "")
    own_pairs = set(ctx_pairs)                       # пары самого контекста ответа (для округления, v0.58b)
    if project:
        try:
            p_nums, p_pairs = project_number_pairs(project)
            ctx_nums = ctx_nums | p_nums
            ctx_pairs = ctx_pairs | p_pairs
        except Exception:  # noqa: BLE001 — нет кэша поиска: только фрагменты
            pass
    ctx_pos: dict[str, list[int]] = {}

    def _positions(c: str) -> list[int]:
        if not ctx_pos:
            for mm in _NUM_TOK_RX.finditer(context or ""):
                ctx_pos.setdefault(_canon(mm.group(0)), []).append(mm.start())
            ctx_pos.setdefault("", [])
        return ctx_pos.get(c, [])
    masked = _mask_not_values(text or "")
    out: list[str] = []
    # пикетаж — одним значением (Т8, Б-Т8-5, №27); метка начинается с метров — пометка в сдаточных встаёт
    # после всего пикета («км 41+120 [⚠]»), а не между «41» и «+120»
    ctx_pk: set[str] | None = None
    for pm in _PICKET_RX.finditer(masked):
        k, mt = pm.group("k") or pm.group("k2"), pm.group("m") or pm.group("m2")
        if ctx_pk is None:
            ctx_pk = _picket_keys(context or "")
        if _picket_key(k, mt) not in ctx_pk:
            pre = (pm.group("pre") or "").lower()
            label = f"{mt} ({_PICKET_TAG} {'ПК ' if pre == 'пк' else 'км ' if pre else ''}{k}+{mt})"
            if label not in out:
                out.append(label)
    masked = _PICKET_RX.sub(lambda mm: " " * len(mm.group(0)), masked)
    # однозначное число с подписью без единицы («служащих — 2», «МОП: 2», в том числе перед точкой/запятой,
    # которых _NUM_TOK_RX не видит) — подтверждается только рядом с той же подписью (Т8, Б-Т8-5, №28)
    for m in re.finditer(r"(?<![\d.,])\d(?!\d|[.,]\d)", masked):
        if _UNIT_AFTER_RX.match(masked[m.end(): m.end() + 14]):
            continue                              # «2 чел.» — общий порядок ниже
        word = _num_label(masked, m.start(), m.end())
        if word and not _labelled_near(m.group(0), word, context or ""):
            label = f"{m.group(0)} ({word} — {m.group(0)})"
            if label not in out:
                out.append(label)
    for m in _NUM_TOK_RX.finditer(masked):
        raw = m.group(0)
        tok = re.sub(r"\s", "", raw).replace(",", ".")
        um = _UNIT_AFTER_RX.match(masked[m.end(): m.end() + 14])
        if not um and re.fullmatch(r"(?:19|20)\d{2}", tok):
            continue  # «в 2026 г.» — год, «2026 т» — проверяемая масса
        if len(tok.replace(".", "")) < 2 and not (um and strict_units):
            continue                          # однозначное без единицы — не значение («1 раз», «в 2 смены»)
        c = _canon(raw)
        if um and strict_units:
            fam = um.lastgroup or ""
            if (c, fam) in ctx_pairs:
                continue
            # «Ставка 663,2 руб.» в обоих текстах названа ставкой. Единственное
            # сокращение обозначения, которое допустимо при явной подписи с двух сторон.
            if (fam == "rub" and (c, "rub_t") in own_pairs
                    and re.search(r"\bставк[аиуеой]{1,2}\s*[:=–—-]?\s*$", masked[max(0, m.start() - 24):m.start()], re.I)
                    and any(_canon(rate.group(1)) == c for rate in re.finditer(
                        r"\bставк[аиуеой]{1,2}\s*[:=–—-]?\s*(\d+(?:[.,]\d+)?)\s*руб\w*\.?\s*/\s*т\b",
                        context, re.I))):
                continue
            # v0.58b (Т13, №4): округление значения из ИСТОЧНИКОВ ответа («3,827 км» при «3.82705 км» в справке по
            # своему ПК) — то же значение, не выдумка; только по контексту ответа (не по всей базе) и от 3 значащих цифр
            if any(ff == fam and rounds_to(c, cc) for cc, ff in own_pairs):
                continue
            label = f"{raw} {um.group(0).strip()}"
        else:
            if c in ctx_nums:
                words = None if specific_number(c) else _row_words(text or "", m.start())
                if not words or _words_near(c, words, context or "", _positions(c)):
                    continue
            label = raw
        if label not in out:
            out.append(label)
    return out


def location_from_remark(remark: str) -> str:
    """Адрес правки из текста замечания: «п.2.1.4», «табл. 3.33», «приложение 4.2»."""
    t = remark or ""
    parts = []
    for m in re.finditer(r"(?:п\.|пункт[аеу]?)\s*([\d.]+\d)", t, re.I):
        parts.append(f"п. {m.group(1)}")
    for m in re.finditer(r"(?:табл\.|таблиц[аеы])\s*([\d.]+\d(?:[а-яё](?![а-яё]))?)", t, re.I):   # v0.62: «3.8а»
        parts.append(f"табл. {m.group(1)}")
    for m in re.finditer(r"приложени[еяи]\s*([\d.]+\d)", t, re.I):
        parts.append(f"приложение {m.group(1)}")
    for x in _app_letters(t):                         # v0.62 (A-11): «Приложение А», «прил. Б.1»
        parts.append(f"приложение {x}")
    return "; ".join(dict.fromkeys(parts))[:160]


# ───────────── адрес замечания и «где править» (v0.58) ─────────────
# Т9/Т11, ТОП-10 п. 1: location_mismatch сверял только НОМЕР ТОМА — «Том 6.1, п. 3.3.1, Таблица 3.6» при адресе
# замечания «Том 6.1, приложение 4.2» (№12, 13), «п. 4.1.1» при «п. 1; п. 5.1» (№6), «стр. 29» при «приложение 4.2»
# (№11, 33, 34) проходили как верное место. Адрес замечания — то, что стоит после «Том 6.х» до следующего тома или
# основания (норматив, «Методическое пособие», «Раздел 5, Том 5.1.3»): пункты/таблицы/приложения ИЗ ДРУГИХ документов
# («ПП № 87, п.40», «раздел 2.2.2 Пособия») в адрес тома не попадают
_TOM_TOK_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z_])том[аеу]?\s*(?:№\s*)?(\d+(?:\.\d+)*)", re.I)
_ADDR_STOP_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z_])(?:том[аеу]?\s*(?:№\s*)?\d|раздел\w*\s+\d+(?!\.\d))|«|постановлени|правительств|федеральн|"
    r"закон|кодекс|\bГрК\b|ГОСТ|СанПиН|\bСП\s*\d|методическ|рекомендаци|отч[её]т|\bИРД\b|ведомост\w+\s+объем", re.I)
_ITEM_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:пп?\.|пункт\w*|подраздел\w*)\s*(?:№\s*)?(\d+(?:\.\d+)*)|"
                      r"(?<![А-Яа-яЁёA-Za-z])раздел\w*\s*(\d+\.\d+(?:\.\d+)*)", re.I)
_NUM_LIST = r"((?:\s*(?:,|и|[-‑–—])\s*\d+(?:\.\d+)*(?![\d.]*\s*(?:г\b|км|м\b)))*)"
_TABLE_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:табл\.?|таблиц\w*)\s*(?:№\s*)?(\d+(?:\.\d+)*(?:[а-яё](?![а-яё]))?)"
                       + _NUM_LIST, re.I)
_APP_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:прил\.?|приложени\w*)\s*(?:№\s*)?(\d+(?:\.\d+)*)" + _NUM_LIST, re.I)
_PAGE_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:стр\.?|с\.|страниц[а-яё]{0,3})\s*(\d+)(?:\s*[-‑–—]\s*(\d+))?", re.I)
# v0.62 (A-11): «п. 5.7, 5.8», «пп. 3.1 и 3.2», «подпункт 3.3.1» — пункты перечнем (в перечне — только номера с точками)
_ITEM_TAIL_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:пп?\.|пункт[а-яё]{0,3}|подпункт[а-яё]{0,3})[ \t]*(?:№[ \t]*)?"
                           r"\d+(?:\.\d+)*((?:[ \t]*(?:,|и)[ \t]*\d+(?:\.\d+)+)+)", re.I)
_SUBITEM_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])подпункт[а-яё]{0,3}[ \t]*(?:№[ \t]*)?(\d+(?:\.\d+)*)", re.I)
# «Приложение А», «прил. Б.1» (буквы ГОСТ Р 2.105); «В соответствии…» после «Приложения» — не номер
_APP_LET_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:[Пп]рил\.?|[Пп]риложени[а-яё]{0,3}|ПРИЛОЖЕНИ[А-ЯЁ]{0,3})[ \t]*(?:№[ \t]*)?"
                         r"([АБВГДЕЖИКЛМНПРСТУФХЦШЩЭЮЯ](?:\.\d+)*)(?![А-Яа-яЁёA-Za-z0-9])")
# «лист 63», «л. 63» — номер листа в штампе (в страницу PDF переводит location_check, если сдвиг тома надёжен)
_SHEET_NUM_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:лист[а-яё]{0,2}|л\.)[ \t]*(\d{1,4})(?![\d]|[.,]\d)", re.I)


def _app_letters(t: str) -> list[str]:
    """Буквенные номера приложений в тексте («Приложение А», «прил. Б.1»), без предлогов («Приложения В соответствии»)."""
    out: list[str] = []
    for m in _APP_LET_RX.finditer(t or ""):
        if m.group(1) in ("В", "С", "К", "У") and re.match(r"[ \t]+[а-яё]", t[m.end():m.end() + 3]):
            continue
        if m.group(1) not in out:
            out.append(m.group(1))
    return out


_WAS_PAGE_OPEN_RX = re.compile(r"\(«было»:\s*(?:том\s+\d+(?:\.\d+)*,\s*)?")


def loc_plain(loc: str) -> str:
    """v0.62 (A-04): «где править» для разбора адреса: скобка «(«было»: стр. N)» / «(«было»: том 6.1, стр. N)» — в
    прежнем виде «(стр. N)» / «(том 6.1, стр. N)» (кавычка «было» не должна обрывать адрес и считаться названием)."""
    return _WAS_PAGE_OPEN_RX.sub("(", loc or "")


def volume_segments(text: str) -> list[tuple[str, str]]:
    """[(номер тома, текст после «Том N» до следующего тома/основания)] — адрес по томам."""
    t = loc_plain(text)
    ms = list(_TOM_TOK_RX.finditer(t))
    out: list[tuple[str, str]] = []
    for i, m in enumerate(ms):
        seg = t[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(t)]
        st = _ADDR_STOP_RX.search(seg)
        out.append((m.group(1), seg[: st.start()] if st else seg))
    return out


def _num_list(first: str, tail: str) -> list[str]:
    """«4.1» + «–4.3» → 4.1, 4.2, 4.3; «3.33» + «, 3.34, 3.35» → три номера; «4» + «, 5» → 4, 5."""
    out = [first]
    prev = first
    for sep, num in re.findall(r"\s*(,|и|[-‑–—])\s*(\d+(?:\.\d+)*)", tail or ""):
        if sep in "-‑–—" and "." in prev and "." in num and prev.rsplit(".", 1)[0] == num.rsplit(".", 1)[0]:
            a, b = int(prev.rsplit(".", 1)[1]), int(num.rsplit(".", 1)[1])
            if 0 < b - a <= 20:
                out += [f"{prev.rsplit('.', 1)[0]}.{k}" for k in range(a + 1, b + 1)]
                prev = num
                continue
        out.append(num)
        prev = num
    return out


def address_refs(text: str) -> dict[str, set]:
    """Ссылки на места тома в тексте: пункты, таблицы, приложения, страницы."""
    t = text or ""
    items = {m.group(1) or m.group(2) for m in _ITEM_RX.finditer(t)}
    tables = {x for m in _TABLE_RX.finditer(t) for x in _num_list(m.group(1), m.group(2))}
    apps = {x for m in _APP_RX.finditer(t) for x in _num_list(m.group(1), m.group(2))}
    # v0.62 (A-11): пункты перечнем, подпункт, буквенные приложения
    for m in _ITEM_TAIL_RX.finditer(t):
        items.update(re.findall(r"\d+(?:\.\d+)+", m.group(1)))
    items.update(m.group(1) for m in _SUBITEM_RX.finditer(t))
    apps.update(_app_letters(t))
    pages: set[int] = set()
    for m in _PAGE_RX.finditer(t):
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        pages.update(range(a, min(b, a + 30) + 1) if b >= a else {a})
    out = {"items": items, "tables": tables, "apps": apps, "pages": pages}
    sheets = {int(m.group(1)) for m in _SHEET_NUM_RX.finditer(t)}
    if sheets:
        out["sheets"] = sheets                    # v0.62 (A-06): номер листа в штампе — не страница PDF
    return out


def remark_address(remark: str) -> dict[str, dict[str, set]]:
    """{том: ссылки} — адрес замечания по томам (несколько упоминаний одного тома объединяются)."""
    out: dict[str, dict[str, set]] = {}
    for tok, seg in volume_segments(remark):
        r = address_refs(seg)
        cur = out.setdefault(tok, {"items": set(), "tables": set(), "apps": set(), "pages": set()})
        for k, v in r.items():
            cur.setdefault(k, set())
            cur[k] |= v
    return out


def _chapters(r: dict) -> set[str]:
    return {x.split(".")[0] for x in (r.get("items") or set()) | (r.get("tables") or set())}


def _app_compat(a: str, b: str) -> bool:
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def _in_range(p: int, rng) -> bool:
    """Страница в диапазоне приложения (±1: «стр.» в ответе бывает номером листа, а не страницы PDF)."""
    return bool(rng) and rng[0] - 1 <= p <= rng[1] + 1


def _fmt_refs(r: dict) -> str:
    def _k(x: str):
        return tuple(int(p) for p in x.split(".") if p.isdigit())
    parts = [f"п. {x}" for x in sorted(r.get("items") or (), key=_k)] + \
        [f"табл. {x}" for x in sorted(r.get("tables") or (), key=_k)] + \
        [f"приложение {x}" for x in sorted(r.get("apps") or (), key=_k)]
    if not parts and r.get("pages"):
        ps = sorted(r["pages"])
        parts = [f"стр. {ps[0]}" + (f"–{ps[-1]}" if ps[-1] != ps[0] else "")]
    return "; ".join(parts[:8])


def _loc_vs_address(tok: str, seg: str, addr: dict[str, dict[str, set]], ranges: dict, off: int | None = None) -> str:
    """Место правки (часть «где править» для тома tok) против адреса замечания; причина или «».
    v0.62 (A-06): off — сдвиг «страница PDF − лист» тома (sheet_offset): «лист N» переводится в страницу PDF; без
    сдвига номер листа не сверяется."""
    L = address_refs(seg)
    sh = L.pop("sheets", set())
    if sh and off is not None:
        L["pages"] |= {s + off for s in sh}
    if not any(L.values()):
        return ""                                 # «Таблица параметров источников выбросов» — сверить нечем
    R = dict(addr.get(tok) or {})
    rsh = R.pop("sheets", set())
    if rsh and off is not None:
        R["pages"] = set(R.get("pages") or set()) | {s + off for s in rsh}
    if not any((R.get(k) for k in ("items", "tables", "apps"))) and R.get("pages") and L["pages"] \
            and not (L["items"] or L["tables"] or L["apps"]):
        # v0.62 (A-06): замечание называет только страницу/лист, «где править» — только страницу: сверить номера (±1)
        if not any(abs(p - q) <= 1 for p in L["pages"] for q in R["pages"]):
            rs = sorted(R["pages"])
            src = f"лист {sorted(rsh)[0]} = стр. {sorted(rsh)[0] + off}" if rsh and off is not None else f"стр. {rs[0]}"
            return f"место правки ({_fmt_refs(L)}) — не та страница, что в замечании ({src}), том {tok}"
        return ""
    if not any((R.get(k) for k in ("items", "tables", "apps"))):
        # адреса в этом томе замечание не даёт — но пункт мог прийти из адреса ДРУГОГО тома замечания (Т8, №4:
        # «Том 6.3, п. 24» из «Раздел 5, Том 5.1.3, п.24»)
        if L["items"] and not L["apps"]:
            for ot, orf in addr.items():
                if ot != tok and L["items"] <= (orf.get("items") or set()):
                    return (f"место правки (п. {', '.join(sorted(L['items']))}) — пункт из адреса другого документа "
                            f"(Том {ot}); для тома {tok} замечание пункта не называет — найти место в томе {tok}")
        return ""
    if _chapters(R) & _chapters(L):
        return ""                                 # тот же раздел тома (п. 3.5.1 при адресе «п. 3.3.2») — не спорим
    if any(_app_compat(a, b) for a in R.get("apps", ()) for b in L["apps"]):
        # «где править» — ОДНО приложение и страница «было» вне него (№34: «Приложение 4.2 (стр. 29)»); перечень
        # приложений («Приложения 4.1–4.3 (стр. 25)») — несколько мест, страница «было» относится к одному из них
        if len(L["apps"]) == 1 and not (L["items"] or L["tables"]) and L["pages"]:
            rngs = [(b, ranges.get(b)) for b in L["apps"] if ranges.get(b)]
            if rngs and not any(_in_range(p, r) for p in L["pages"] for _b, r in rngs):
                b, r = rngs[0]
                ps = sorted(L["pages"])
                return (f"в «где править» — приложение {b}, но место (стр. {ps[0]}) вне приложения {b} "
                        f"(стр. {r[0]}–{r[1]}): «было» взято не из приложения")
        return ""
    if L["pages"] and R.get("apps") and any(_in_range(p, ranges.get(a)) for p in L["pages"] for a in R["apps"]):
        return ""                                 # страница внутри приложения из адреса (№57: «стр. 192» = прил. 4.2)
    if not (L["items"] or L["tables"] or L["apps"]):
        apps = [(a, ranges.get(a)) for a in sorted(R.get("apps") or ()) if ranges.get(a)]
        if not apps:
            return ""                             # только страницы при адресе из пунктов — сверить нечем
        return (f"место правки ({_fmt_refs(L)}) — вне " + ", ".join(
            f"приложения {a} (стр. {r[0]}–{r[1]})" for a, r in apps) + f", названного в замечании (том {tok})")
    return f"место правки ({_fmt_refs(L)}) не совпадает с адресом замечания ({_fmt_refs(R)}) в томе {tok}"


def location_check(a: dict, ranges: dict[str, dict] | None = None, sheet_offsets: dict | None = None) -> str:
    """Сверка «где править» (общего и по томам) с адресом замечания (v0.58): причина или «». ranges — диапазоны
    страниц приложений томов ({том: {«4.2»: (195, 246)}}, appendix_ranges): без них страницы не сверяются."""
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    if not tv:
        return ""
    addr = remark_address(a.get("remark") or "")
    pairs: list[tuple[str, str]] = []
    loc = str(a.get("edit_location") or "")
    if loc.strip():
        segs = volume_segments(loc)
        if segs:
            pairs += [(t, s) for t, s in segs if t in tv]
        elif len(tv) == 1:
            pairs.append((tv[0], loc_plain(loc)))  # «где править» без тома — единственный том-адресат
    for t, ed in (a.get("volume_edits") or {}).items():
        vl = str(ed.get("edit_location") or "") if isinstance(ed, dict) else ""
        if vl.strip() and str(t) in tv:
            segs = [(x, s) for x, s in volume_segments(vl) if x == str(t)]
            pairs += segs or ([] if volume_segments(vl) else [(str(t), loc_plain(vl))])
    for t, seg in pairs:
        why = _loc_vs_address(t, seg, addr, (ranges or {}).get(t) or {}, (sheet_offsets or {}).get(t))
        if why:
            return why
    return ""


def volume_sheet_offsets(project: str | None) -> dict[str, int]:
    """v0.62 (A-06): {том ООС: сдвиг «страница PDF − лист»} — только тома с надёжным сдвигом (sheet_offset)."""
    out: dict[str, int] = {}
    try:
        for tok, f in (oos_volumes(project, "OOS").items() if project else ()):
            off = sheet_offset(project, f)
            if off is not None:
                out[tok] = off
    except Exception:  # noqa: BLE001
        return {}
    return out


# ───────────── приложения тома и листы смежных томов (v0.58) ─────────────
# Заголовок приложения — отдельная строка «Приложение 3.1. Расчет …» вне оглавления (в оглавлении — отточие с
# номером страницы); приложение длится до заголовка следующего приложения, не вложенного в него (3 → до 4; 3.1 → до 3.2)
_APP_HEAD_RX = re.compile(r"(?m)^[ \t]*(?:ПРИЛОЖЕНИЕ|Приложение)[ \t]+№?[ \t]*(\d+(?:\.\d+)*)\.?(?:[ \t]+\S[^\n]*)?$")
_TOC_RX = re.compile(r"(?:\.{6,}|…{3,})\s*\d+\s*$", re.M)
_APP_HEAD_LET_RX = re.compile(r"(?m)^[ \t]*(?:ПРИЛОЖЕНИЕ|Приложение)[ \t]+([АБВГДЕЖИКЛМНПРСТУФХЦШЩЭЮЯ](?:\.\d+)*)\.?"
                              r"(?![А-Яа-яЁёA-Za-z0-9])(?:[ \t]+\S[^\n]*)?$")


def appendix_ranges(chunks: list[dict]) -> dict[str, tuple[int, int]]:
    """{«3.1»: (стр. начала, стр. конца)} по чанкам одного тома ([{page, text}] в порядке следования)."""
    heads: list[tuple[int, str]] = []
    let_heads: list[tuple[int, str]] = []
    last_page = 0
    for c in chunks:
        p = c.get("page")
        if not isinstance(p, int):
            continue
        last_page = max(last_page, p)
        txt = c.get("text") or ""
        if _TOC_RX.search(txt):
            continue
        for m in _APP_HEAD_RX.finditer(txt):
            heads.append((p, m.group(1)))
        for m in _APP_HEAD_LET_RX.finditer(txt):     # v0.62 (A-11): «Приложение А» (ГОСТ Р 2.105)
            if not (m.group(1) in ("В", "С", "К", "У") and re.match(r"[ \t]+[а-яё]", txt[m.end(1):m.end(1) + 3])):
                let_heads.append((p, m.group(1)))
    if not heads:
        heads = let_heads                         # буквенная нумерация — только у тома без цифровой (иначе это вложенные
    heads.sort(key=lambda x: x[0])                # документы приложений: «Приложение А к протоколу»)
    out: dict[str, tuple[int, int]] = {}
    for i, (p, num) in enumerate(heads):
        if num in out:
            continue
        end = last_page
        for p2, n2 in heads[i + 1:]:
            if n2 != num and not n2.startswith(num + "."):
                end = p2 - 1 if p2 > p else p2
                break
        out[num] = (p, max(p, end))
    return out


def volume_appendix_ranges(project: str) -> dict[str, dict[str, tuple[int, int]]]:
    """Диапазоны из того же снимка, что и страницы, таблицы и текст для проверки."""
    return _project_corpus(project).get("_appendices") or {}


def remark_appendices(remark: str, toks) -> list[tuple[str, str]]:
    """Приложения томов-адресатов, названные в адресе замечания: [(том, «3.1»)] («Том 6.1, приложение 4.2. Том 6.1,
    приложение 3.1» → 6.1/4.2, 6.1/3.1)."""
    toks = {str(t) for t in toks or ()}
    out: list[tuple[str, str]] = []
    for tok, seg in volume_segments(remark):
        if tok not in toks:
            continue
        for m in _APP_RX.finditer(seg):
            for x in _num_list(m.group(1), m.group(2)):
                if (tok, x) not in out:
                    out.append((tok, x))
    return out


# «лист ТКР.АД - ВР1», «листы ТКР.НО.ВР1-ВР4», «лист ТКР.НО.СО»: шифр листа из основания замечания
_SHEET_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])лист\w*\s+((?:[А-ЯЁA-Z]{2,6}\s*[.\-–—]\s*){1,3})([А-ЯЁA-Z]{1,4})\s*(\d{1,3})?"
    r"(?:\s*[-–—]\s*(?:[А-ЯЁA-Z]{1,4})?\s*(\d{1,3}))?")


def remark_sheets(remark: str, oos_map: dict[str, str] | None = None, limit: int = 6) -> list[tuple[str, str]]:
    """Листы смежных томов из основания: [(том, шифр «ТКР.НО.ВР1»)], диапазон «ВР1-ВР4» раскрывается."""
    out: list[tuple[str, str]] = []
    for tok, _seg in volume_segments(remark):
        if oos_map and tok in oos_map:
            continue
        m0 = re.search(r"(?<![А-Яа-яЁёA-Za-z_])том[аеу]?\s*№?\s*" + re.escape(tok), remark or "", re.I)
        if not m0:
            continue
        rest = (remark or "")[m0.end():]
        nxt = _TOM_TOK_RX.search(rest)
        rest = rest[: nxt.start()] if nxt else rest
        for m in _SHEET_RX.finditer(rest):
            pre = ".".join(p for p in re.split(r"\s*[.\-–—]\s*", m.group(1).strip()) if p)
            kind, a, b = m.group(2), m.group(3), m.group(4)
            nums = [""] if not a else [str(k) for k in range(int(a), (int(b) if b and int(b) >= int(a) else int(a)) + 1)]
            for n in nums[:limit]:
                code = f"{pre}.{kind}{n}"
                if (tok, code) not in out:
                    out.append((tok, code))
    return out[:limit]


def sheet_rx(code: str) -> re.Pattern:
    """Регэксп шифра листа в штампе: «ТКР.НО.ВР1» ↔ «…/ТКР.НО.ВР1», «ТКР.АД-ВР1», «ТКР.Ад - ВР1»; «ВР1» ≠ «ВР11»."""
    parts = [p for p in re.split(r"[.\-–—\s]+", code) if p]
    last = parts[-1]
    m = re.match(r"([А-ЯЁA-Z]+)(\d*)$", last, re.I)
    tail = (re.escape(m.group(1)) + (r"\s*" + m.group(2) if m.group(2) else "")) if m else re.escape(last)
    body = r"[\s.\-–—]*".join([re.escape(p) for p in parts[:-1]] + [tail])
    return re.compile(r"(?<![А-Яа-яЁёA-Za-z])" + body + r"(?![\dА-Яа-яЁёA-Za-z])", re.I)


_ANY_SHEET_RX = re.compile(r"[А-ЯЁA-Z]{2,5}\s*[.\-–]\s*(?:[А-ЯЁA-Zа-я]{2,5}\s*[.\-–]\s*)?(?:ВР|СО|ГЧ|ПЗ)\s*\d{0,2}(?!\d)")


def sheet_pages(chunks: list[dict], code: str) -> set[int]:
    """Страницы тома со штампом листа code (без оглавления/ведомости документов: на такой странице 3+ разных
    шифров листов — считается по всей странице, оглавление режется на чанки)."""
    rx = sheet_rx(code)
    codes_by_page: dict[int, set[str]] = {}
    refs_by_page: dict[int, int] = {}
    hit: set[int] = set()
    for c in chunks:
        p = c.get("page")
        if not isinstance(p, int):
            continue
        t = c.get("text") or ""
        codes_by_page.setdefault(p, set()).update(re.sub(r"[\s.\-–]", "", x.upper()) for x in _ANY_SHEET_RX.findall(t))
        # строки-ссылки «стр. 177» — признак содержания/ведомости документов (3.1.1 стр. 4: шифр ВР1 один на странице)
        refs_by_page[p] = refs_by_page.get(p, 0) + len(_TOC_PAGE_REF_RX.findall(t))
        if rx.search(t):
            hit.add(p)
    return {p for p in hit if len(codes_by_page.get(p, ())) < 3 and refs_by_page.get(p, 0) < 3}


_TOC_PAGE_REF_RX = re.compile(r"(?m)^\s*(?:\|\s*)?стр\.\s*\d+(?:\s*[-–]\s*\d+)?\s*(?:\|\s*)?$")


def looks_like_toc(text: str) -> bool:
    """Фрагмент — содержание/ведомость документов (отточия с номерами страниц, 3+ ссылок «стр. N» отдельными строками,
    3+ разных шифров листов), а не данные: тема «объёмы работ» приносила ведомость документов ТКР.АД стр. 4 (№61/62/66)."""
    t = text or ""
    if len(_TOC_RX.findall(t)) >= 2 or len(_TOC_PAGE_REF_RX.findall(t)) >= 3:
        return True
    return len({re.sub(r"[\s.\-–]", "", x.upper()) for x in _ANY_SHEET_RX.findall(t)}) >= 3


def _norm_key(ident: str) -> str:
    """Числовое обозначение норматива из его названия: «ПП РФ № 913» → «913»."""
    toks = re.findall(r"\d[\d./\-]*\d|\d{3,}", ident or "")
    return max(toks, key=len) if toks else ""


def normatives_block(limit: int = 12, scope_text: str | None = None) -> str:
    """Справка ИИ об устаревших нормативах из data/normatives.yaml (replaced/
    cancelled): «X → заменён Y» — чтобы в «стало» не попадал ПП-913 как
    «актуальная редакция» (16.09.2026)."""
    try:
        from ..normatives.engine import _registry
        reg = _registry()
    except Exception:  # noqa: BLE001
        return ""
    lines = []
    items = list(reg.values())
    if scope_text is None:
        # без темы — сначала то, что чаще всего встречается в разделе ООС (справочник 06.11.2026 вырос до ~180
        # записей, и «первые 12 по порядку файла» перестали содержать ПП № 913 и ОНД-86)
        _pri = re.compile(r"плат|ставк|овос|воздейств|отход|выброс|атмосфер|рыбохоз|водн|вод\b|шум|санитарно-защит|"
                          r"сзз|рекультив|почв|онд", re.I)
        items.sort(key=lambda it: 0 if _pri.search(f"{it.get('id')} {it.get('title')}") else 1)
    for item in items:
        st = str(item.get("status") or "")
        if st in ("replaced", "cancelled"):
            what = item.get("id", "")
            if scope_text is not None:
                # ТОЛЬКО ПО ТЕМЕ (тестировщик №4: блок целиком протекал в ответы —
                # СП 131 и СанПиН 1.2.3685-21 появились в 22 ответах как «обоснование»):
                # строка даётся, если устаревший документ назван в замечании/фрагментах
                key = _norm_key(str(what))
                if not key or not re.search(r"(?<![\d.])" + re.escape(key) + r"(?![\d])", scope_text):
                    continue
            rep = item.get("replaced_by") or ""
            lines.append(f"- {what}: {'заменён' if st == 'replaced' else 'отменён'}"
                         + (f" → {rep}" if rep else ""))
    return "\n".join(lines[:limit])


# ───────────── паспорт проекта по ПК ─────────────
_PASSPORT_KEYS = ("length_route", "workers", "duration", "area_plot")
_PASSPORT_PREFER = {"length_route": ("TKR", "AR", "PPO", "PZU", "POS"),
                    "area_plot": ("PPO", "PZU", "TKR", "AR", "POS"),
                    "workers": ("POS", "TKR", "PPO", "PZU"),
                    "duration": ("POS", "TKR", "PPO", "PZU")}


def passport(project: str, *, indicators: dict | None = None) -> dict[str, dict]:
    """{'1': {'workers': {'value': '82', 'unit': 'чел.', 'file': …, 'alts': [...]}, …}, '2': …}
    — значения показателей по пусковым комплексам (по источнику варианта);
    длина — из ТКР (ПОС даёт длину этапа), сроки/численность — из ПОС; alts —
    расходящиеся значения из других разделов (в ответ выносится расхождение)."""
    from ..data import registry as R
    inds = indicators if indicators is not None else (R.load_registry(project).get("indicators") or {})
    inds = R.duration.for_documents(inds)
    out: dict[str, dict] = {}
    for key in _PASSPORT_KEYS:
        rec = inds.get(key) or {}
        # При спорном общем сроке ПК не подставлять вместо него частный
        # срок из соседнего тома (например, только на строительство моста).
        excluded = {pk_of(volume_token(file), project)
                    for file in rec.get("excluded_duration_files", [])} if key == "duration" else set()
        prefer = _PASSPORT_PREFER.get(key, ("POS", "TKR", "PPO", "PZU"))
        cands: dict[str, list[tuple[tuple, dict]]] = {}
        for v in rec.get("variants") or []:
            for s in v.get("sources") or []:
                pk = pk_of(volume_token(s.get("file", "")), project)
                if not pk or pk in excluded:
                    continue
                pri = prefer.index(s.get("section")) if s.get("section") in prefer else 9
                # Подтверждение специалиста в его ПК важнее частоты упоминаний.
                selected = (rec.get("source") == "chosen" and s == rec.get("provenance")
                            and v.get("value") == rec.get("value"))
                cands.setdefault(pk, []).append(((not selected, pri, -int(v.get("count", 0))),
                                                 {"value": v.get("value"), "unit": v.get("unit") or rec.get("unit", ""),
                                                  "file": s.get("file", ""), "loc": s.get("loc", ""),
                                                  "section": s.get("section", "")}))
        for pk, lst in cands.items():
            lst.sort(key=lambda x: x[0])
            best = lst[0][1]
            alts = []
            def _close(a: str, b: str) -> bool:
                # 3,82705 и 3,82706 км — одно значение (округление), не «расхождение»
                try:
                    fa, fb = float(a), float(b)
                    return abs(fa - fb) <= 0.005 * max(abs(fa), abs(fb), 1e-9)
                except ValueError:
                    return a == b
            for _, d in lst[1:]:
                if d.get("section") not in prefer:
                    continue
                if not _close(d["value"], best["value"]) and d["section"] != best["section"] and \
                        all(not _close(d["value"], a["value"]) for a in alts):
                    alts.append(d)
            out.setdefault(pk, {})[key] = dict(best, alts=alts[:2])
    return dict(sorted(out.items()))


# СМЫСЛ ПОКАЗАТЕЛЯ ПК рядом с числом (Т8, B6а): №73 — «ручья … протяжённостью менее 10 км» считалось
# протяжённостью тома 6.2; показатель ПК — только протяжённость трассы/участка, численность работающих,
# продолжительность (срок) строительства; расстояния («в 10 км от…»), население, длины водотоков — нет
def _word_rx(alts: str) -> re.Pattern:
    """Слова с начала слова: «жител» не должно находиться внутри «продолжительность», «смен» — в «изменение»."""
    return re.compile(r"(?<![А-Яа-яЁёA-Za-z])(?:" + alts + r")", re.I)


_PK_MEANING = {
    # (слова показателя, слова «чего» — для строгого смысла, слова другого смысла — исключают)
    "length_route": (_word_rx(r"протяж[её]нн\w*|длин\w*"),
                     _word_rx(r"трасс\w*|участ\w*|автодорог\w*|дорог\w*|реконструкц\w*|пусков\w*|ПК(?![А-Яа-яЁё])"),
                     _word_rx(r"руч[ьеуя]\w*|рек[аиуе](?![а-яё])|водото\w*|канав\w*|озер\w*|пруд\w*|"
                              r"расстояни\w*|удал[её]н\w*")),
    "workers": (_word_rx(r"численност\w*|работающ\w*|рабоч\w*|строител\w*|персонал\w*|ИТР(?![А-Яа-яЁё])|"
                         r"кадр\w*|смен\w*"), None,
                _word_rx(r"населени\w*|жител\w*|прожива\w*")),
    # срок накопления/хранения отходов, действия договора, эксплуатации — не срок строительства
    "duration": (_word_rx(r"продолжительн\w*|срок\w*"),
                 _word_rx(r"строител\w*|строительств\w*|реконструкц\w*|работ\w*|производств\w*"),
                 _word_rx(r"накоплен\w*|хранени\w*|действи[яе]\w*|эксплуатац\w*|гаранти\w*|аренд\w*")),
}
# «в течение 12 месяцев» без слов «продолжительность/срок» (Т8, проверка F5) — срок, только если рядом
# сказано, ЧЕГО: «Строительство ведётся в течение 12 месяцев»
_DURATION_WEAK_RX = _word_rx(r"в\s+течени[еи]")
# конец фразы — «;», перевод строки или точка с пробелом ПЕРЕД ЗАГЛАВНОЙ буквой: точка сокращения
# («82 чел. (ПК 1) и 60 чел. (ПК 2)», Т8, проверка F5) фразу не обрывает
_CLAUSE_END_RX = re.compile(r"[;\n]|\.(?!\d)\s+(?=[А-ЯЁA-Z])")
# ЯВНАЯ МЕТКА ПК у числа (Т8, проверка F5): «60 чел. (ПК 2)», «82 чел. по ПК 1», «ПК 1 — 82 чел.»,
# «(II пусковой комплекс)». После числа — без запятой: в «ПК 1 — 82 чел., ПК 2 — 75 чел.» метка после
# запятой относится к следующему числу
_PK_NUM = r"(\d{1,2}|[IVX]{1,4})(?![\dA-Za-zА-Яа-яЁё])"
_PK_LABEL_AFTER_RX = re.compile(
    r"^\.?\s{0,2}\(?\s{0,2}(?:по\s+|для\s+|на\s+)?(?:(?:ПК|пусков\w*\s+комплекс\w*)\s*[-№]?\s*" + _PK_NUM +
    r"|" + _PK_NUM + r"[\s-]*(?:го|й|ой)?\s+пусков\w*\s+комплекс)", re.I)
_PK_LABEL_BEFORE_RX = re.compile(
    r"(?:ПК|пусков\w*\s+комплекс\w*)\s*[-№]?\s*" + _PK_NUM + r"\s*\)?\s*(?:[—–:-]\s*|\s)(?:[а-яё]+\s+){0,2}$", re.I)
_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}


def _pk_label(text: str, start: int, end: int) -> str | None:
    """Номер ПК, явно названный у числа в [start, end) — сразу после единицы или перед числом; иначе None."""
    m = _PK_LABEL_AFTER_RX.match(text[end: end + 40])
    if not m:
        m = _PK_LABEL_BEFORE_RX.search(text[max(0, start - 40): start])
    if not m:
        return None
    g = next((x for x in m.groups() if x), "")
    return _ROMAN.get(g.upper(), g) if g else None


def _pk_meaning(text: str, start: int, end: int, key: str, strong: bool = False) -> bool:
    """У числа в [start, end) — явный смысл показателя ПК key: слова показателя в той же фразе перед
    числом (≤ 160 знаков) или сразу после единицы («82 чел. работающих»); слов другого смысла (ручей,
    расстояние, население, накопление отходов) нет. strong — ещё и «чего» (протяжённость ТРАССЫ/УЧАСТКА,
    срок СТРОИТЕЛЬСТВА); «в течение N мес.» — срок только со словом «чего»."""
    need, what, other = _PK_MEANING[key]
    left = text[max(0, start - 160): start]
    cut = list(_CLAUSE_END_RX.finditer(left))
    if cut:
        left = left[cut[-1].end():]
    right = text[end: end + 40]
    _r = _CLAUSE_END_RX.search(right)
    right = right[: _r.start()] if _r else right
    win = left + " " + right
    if other is not None and other.search(win):
        return False
    if not need.search(win):
        return key == "duration" and bool(_DURATION_WEAK_RX.search(win)) and bool(what.search(win))
    return not strong or what is None or bool(what.search(win))


def foreign_pk_values(text: str, pk: str | None, pp: dict[str, dict], *, own_ok: bool = True) -> list[str]:
    """Показатели ДРУГОГО пускового комплекса в тексте правки для тома ПК `pk` (приёмка,
    рек. 6: в том 6.2 уходили «82 чел.» ПК 1 и «16,8 км» всего объекта): значение чужого
    ПК с той же единицей стоит в тексте, а своего значения там нет.
    Т8, B6а: число считается показателем ПК только при явном смысле (протяжённость трассы/участка,
    численность работающих, продолжительность строительства) и совпадении с ДРУГИМ ПК, а не со
    своим — своё значение включает и расхождение по другому разделу (alts: 3,397 км по ПОС у ПК 3 —
    его собственное, №4); «ручей протяжённостью менее 10 км» (№73) — не протяжённость тома.
    own_ok=False — для сводного «стало», которое уходит в несколько томов: своё значение рядом с
    чужими его не оправдывает (сводное перечисляет все ПК).
    Т8, проверка F5: число с явной меткой ПК («60 чел. (ПК 2)», «ПК 1 — 82 чел.») — для своего ПК это
    своё значение, для чужого — обоснованное упоминание, не подмена (кроме сводного «стало», own_ok=False)."""
    if not pk or not text or pk not in pp:
        return []
    fam_of = {"length_route": "km", "workers": "chel", "duration": "mes"}
    out: list[str] = []

    def canon(v: str) -> str:
        v = str(v).replace(",", ".")
        return v.rstrip("0").rstrip(".") if "." in v else v

    def values(rec: dict | None) -> list[str]:
        rec = rec or {}
        vs = [canon(rec.get("value") or "")] + [canon(x.get("value") or "") for x in (rec.get("alts") or [])
                                                if isinstance(x, dict)]
        return [v for v in vs if v]
    occ: list[tuple[str, str, int, int]] = []           # (число, семейство единицы, начало, конец)
    own_labeled: set[int] = set()                         # начала чисел с меткой СВОЕГО ПК
    for m in _NUM_TOK_RX.finditer(text):
        um = _UNIT_AFTER_RX.match(text[m.end(): m.end() + 14])
        if um and um.lastgroup in fam_of.values():
            s_, e_ = m.start(), m.end() + len(um.group(0))
            lab_ = _pk_label(text, s_, e_) if own_ok else None
            if lab_ and lab_ != pk:
                continue                                 # названо значением ДРУГОГО ПК — упоминание, не подмена
            if lab_:
                own_labeled.add(s_)
            occ.append((canon(re.sub(r"\s", "", m.group(0))), um.lastgroup, s_, e_))
    for key, fam in fam_of.items():
        own_vals = values(pp.get(pk, {}).get(key))
        if not own_vals:
            continue
        meant = [c for c, f, s, e in occ if f == fam and (s in own_labeled or _pk_meaning(text, s, e, key))]
        if own_ok and any(_close_num(c, o) for c in meant for o in own_vals):
            continue
        for other, vals in pp.items():
            if other == pk:
                continue
            rec = vals.get(key) or {}
            for v in values(rec):
                if any(_close_num(v, o) for o in own_vals) or not any(_close_num(c, v) for c in meant):
                    continue
                lab = f"{v} {rec.get('unit', '')} — показатель ПК {other}, а том относится к ПК {pk} (своё значение: {own_vals[0]})"
                if lab not in out:
                    out.append(lab)
    # «протяжённость реконструируемого участка … 16,8 км» — длина всего объекта в томе одного комплекса:
    # явная протяжённость ТРАССЫ/УЧАСТКА, не равная своей (ни основной, ни по другому разделу)
    own_len = values(pp.get(pk, {}).get("length_route"))
    if own_len:
        for c, f, s, e in occ:
            if f != "km" or not _pk_meaning(text, s, e, "length_route", strong=True):
                continue
            if any(_close_num(c, o) for o in own_len) or any(c in x for x in out):
                continue
            raw = text[s: e].split()[0] if text[s: e].split() else c
            out.append(f"протяжённость {raw} км не совпадает с длиной ПК {pk} ({own_len[0]} км по ТКР)")
    return out


def _close_num(a: str, b: str) -> bool:
    try:
        fa, fb = float(a), float(b)
        return abs(fa - fb) <= 0.005 * max(abs(fa), abs(fb), 1e-9)
    except ValueError:
        return a == b


def passport_text(project: str, oos_map: dict[str, str] | None = None, *,
                  for_answer: bool = True, values: dict | None = None) -> str:
    from ..data import registry as R
    labels = {m["key"]: m["label"] for m in R.INDICATORS}
    pp = passport(project) if values is None else values
    if not pp:
        return ""
    oos_map = oos_map or {}
    lines = []
    for pk, vals in pp.items():
        vol = next((t for t in oos_map if pk_of(t, project) == pk), "")
        head = f"ПК {pk}" + (f" (том {vol})" if vol else "")
        parts = []
        for k, d in vals.items():
            s = f"{labels.get(k, k)}: {d['value']} {d['unit']} [{d['file']}, {d['loc']}]"
            if d.get("alts"):
                s += " (РАСХОЖДЕНИЕ: " + "; ".join(f"{a['value']} {a['unit']} по {a['file']}" for a in d["alts"]) + \
                     (" — укажи расхождение в ответе)" if for_answer else " — в тексте использовать основное значение)")
            parts.append(s)
        lines.append(f"- {head}: " + "; ".join(parts))
    return "\n".join(lines)


# ───────────── v0.62 (A-04): указатель адресов тома и сверка «где править» с САМИМ томом ─────────────
# Раньше «где править» сверялось только с адресом замечания (location_check). Адрес, которого в томе нет, проходил
# молча: №71 на примере — «Том 6.1, Том 6.2, Том 6.3, п. 2.1.4, Таблица 2.3» (дословно пример из подсказки ИИ; таблицы
# 2.3 нет ни в одном томе), №70 — п. 6.5.1 и таблица 4.2, №6 — п. 4.1.1; «п. 3.3.1, Таблица 3.8 (стр. 29)» — таблица 3.8
# стоит на стр. 35 в п. 3.3.2; «Том 6.2, Раздел 5, п. 5.4 (стр. 79)» — п. 5.4 начинается на стр. 86.
# Указатель строится по кэшу страниц проекта (bm25_corpus.pkl, база не открывается): пункты — по оглавлению тома и
# заголовкам в теле, таблицы — по подписям, приложения — по appendix_ranges. Сверка осторожная: «нет в томе» говорится,
# только когда номера нет ни в оглавлении, ни среди заголовков (у таблицы и приложения — нет ни подписи, ни упоминания);
# том без распознанной структуры (меньше 5 пунктов) не сверяется вовсе.
_ADDR_HEAD_RX = re.compile(r"^[ \t]*(\d{1,2}(?:\.\d{1,2}){0,3})\.?[ \t]+([А-ЯЁA-Z][^\n|]{2,})$", re.M)
_ADDR_TOC_NUM_RX = re.compile(r"^[ \t]*(\d{1,2}(?:\.\d{1,2}){0,3})\.?(?:[ \t]+(\S[^\n]*))?$", re.M)
_ADDR_LINE_NUM_RX = re.compile(r"^[ 	]*(\d{1,2}(?:\.\d{1,2}){1,3})\.?(?=[ 	]|$)", re.M)
_ADDR_TAB_CAP_RX = re.compile(r"^[ \t]*Таблиц[а-яё]{1,2}[ \t]*(?:№[ \t]*)?(\d+(?:\.\d+)*(?:[а-яё](?![а-яё]))?)(?![\d])",
                              re.M | re.I)
_ADDR_TAB_ANY_RX = re.compile(r"(?<![А-Яа-яЁё])табл(?:\.|иц[а-яё]{1,3})[ \t]*(?:№[ \t]*)?(\d+(?:\.\d+)*(?:[а-яё](?![а-яё]))?)",
                              re.I)
_ADDR_APP_ANY_RX = re.compile(r"(?<![А-Яа-яЁё])приложени[а-яё]{1,3}[ \t]*(?:№[ \t]*)?(\d+(?:\.\d+)*)", re.I)
# пример адреса из подсказки ИИ прежних версий (block1_answers.ANSWER_PROMPT до v0.62) — ИИ переписывал его как адрес
_ADDR_OLD_EXAMPLE = ({"2.1.4"}, {"2.3"})
LOC_EXAMPLE_NOTE = "адрес совпадает с примером из подсказки ИИ — место правки ИИ не назвал"


def _addr_key(num: str) -> tuple:
    return tuple(int(x) for x in str(num).split(".") if x.isdigit())


def _first_word(title: str) -> str:
    m = re.search(r"[А-Яа-яЁёA-Za-z]{2,}", title or "")
    return m.group(0).lower().replace("ё", "е") if m else ""


def address_index(page_texts: dict[int, str], app_ranges: dict | None = None) -> dict:
    """Указатель адресов одного тома по тексту его страниц ({страница: текст}):
    items {номер: (стр. начала, стр. конца)}, item_nums — все номера пунктов (оглавление + заголовки тела),
    tables {номер: [страницы подписей]}, table_nums / app_nums — номера с подписью или упоминанием, apps — диапазоны
    приложений, ok — структура распознана (от 5 пунктов)."""
    app_ranges = dict(app_ranges or {})
    pgs = sorted(page_texts)
    toc_pages = {pg for pg in pgs if len(_TOC_RX.findall(page_texts[pg] or "")) >= 4}
    toc_first: dict[str, str] = {}
    for pg in sorted(toc_pages):
        for m in _ADDR_TOC_NUM_RX.finditer(page_texts[pg] or ""):
            fw = _first_word(m.group(2) or "")
            if m.group(1) not in toc_first or (fw and not toc_first[m.group(1)]):
                toc_first[m.group(1)] = fw
    first_app = min((r[0] for r in app_ranges.values() if r), default=None)
    body = [pg for pg in pgs if pg not in toc_pages and (first_app is None or pg < first_app)]
    heads: dict[str, int] = {}
    for pg in body:
        for m in _ADDR_HEAD_RX.finditer(page_texts[pg] or ""):
            num, title = m.group(1), m.group(2).strip()
            if num in heads or _TOC_RX.search(m.group(0)):
                continue
            if toc_first:
                if num not in toc_first:
                    continue
                if toc_first[num] and _first_word(title) != toc_first[num]:
                    continue                              # строка перечня «2. Работы…» при главе «2. ОХРАНА…»
                if not toc_first[num] and "." not in num and not title.isupper():
                    continue
            elif "." not in num and not title.isupper():
                continue                                  # без оглавления одноуровневый заголовок — только ЗАГЛАВНЫМИ
            heads[num] = pg
    order = sorted(heads.items(), key=lambda kv: (kv[1], _addr_key(kv[0])))
    last_body = body[-1] if body else (pgs[-1] if pgs else 0)
    items: dict[str, tuple[int, int]] = {}
    for i, (num, pg) in enumerate(order):
        end = last_body
        lvl = len(_addr_key(num))
        for n2, p2 in order[i + 1:]:
            if len(_addr_key(n2)) <= lvl:
                end = p2
                break
        items[num] = (pg, max(pg, end))
    tables: dict[str, list[int]] = {}
    table_nums: set[str] = set()
    app_nums: set[str] = set(app_ranges)
    for pg in pgs:
        if pg in toc_pages:
            continue
        t = page_texts[pg] or ""
        for m in _ADDR_TAB_CAP_RX.finditer(t):
            if pg not in tables.setdefault(m.group(1), []):
                tables[m.group(1)].append(pg)
        table_nums.update(_ADDR_TAB_ANY_RX.findall(t))
        app_nums.update(_ADDR_APP_ANY_RX.findall(t))
        app_nums.update(_app_letters(t))            # v0.62 (A-11): «Приложение А»
    # номер в начале строки тела — возможный заголовок, не попавший ни в оглавление, ни в распознанные (в сомнении
    # пункт считается существующим: лучше промолчать, чем ложно сказать «нет в томе»)
    loose: set[str] = set()
    for pg in body:
        loose.update(_ADDR_LINE_NUM_RX.findall(page_texts[pg] or ""))
    item_nums = set(toc_first) | set(heads) | loose
    return {"items": items, "item_nums": item_nums, "tables": tables, "table_nums": table_nums | set(tables),
            "apps": app_ranges, "app_nums": app_nums,
            "ok": sum(1 for x in (set(toc_first) | set(heads)) if "." in x) >= 5}


def volume_address_index(project: str | None) -> dict[str, dict]:
    """{том ООС: address_index} для одного состава томов, редакций и страниц.
    Нет проекта / кэша / страниц тома — {} (сверять нечем)."""
    if not project:
        return {}
    rec = _project_corpus(project)
    pages = rec.get("pages") or {}
    if not pages:
        return _AddressIndex()
    hit = rec.get("_addr_index")
    if isinstance(hit, dict):
        return hit
    out: dict[str, dict] = {}
    try:
        apps_all = rec["_appendices"] if "_appendices" in rec else volume_appendix_ranges(project)
        by_file: dict[str, dict[int, str]] = {}
        oos = rec["_oos"] if "_oos" in rec else oos_volumes(project, "OOS")
        names = set(oos.values())
        for (f, pg), chunks in pages.items():
            if f in names:
                by_file.setdefault(f, {})[pg] = "\n".join(chunks)
        for tok, fname in oos.items():
            if by_file.get(fname):
                out[tok] = address_index(by_file[fname], apps_all.get(tok) or {})
    except Exception as e:  # noqa: BLE001 — указатель вторичен: без него адрес просто не сверяется
        out = {}
        # R-F-08: один раз на объект (итог кэшируется) — иначе сверка «адрес не сходится с томом» молча не выполняется
        print(f"[адрес] указатель пунктов и таблиц томов не построен — сверка адреса правки с томом не выполняется: "
              f"{str(e)[:200]}", flush=True)
    out = _AddressIndex(out)
    out.inputs = getattr(rec, "inputs", None)
    rec["_addr_index"] = out
    return out


def current_address_index(project, index, snapshot=None):
    """При пакетной проверке указатель мог быть построен до смены тома."""
    if isinstance(index, _AddressIndex) and project:
        if snapshot is None:
            snapshot = _project_corpus(project)
        if index.inputs != getattr(snapshot, "inputs", None):
            return volume_address_index(project)
    return index


def _struct_pairs(a: dict, tv: list[str]) -> list[tuple[str, str, str]]:
    """[(том, часть «где править» про этот том, «было» этой части)] — верхнее «где» по томам (перечень «Том 6.1, 6.2,
    6.3, п. 4.4» — одна часть на каждый названный том) и правки по томам."""
    out: list[tuple[str, str, str]] = []
    loc = str(a.get("edit_location") or "")
    top_was = str(a.get("edit_was") or "")
    ve = a.get("volume_edits") if isinstance(a.get("volume_edits"), dict) else {}
    if loc.strip():
        segs = volume_segments(loc)
        if segs:
            for t, s in segs:
                cm = re.match(r"(?:\s*(?:,|;|и|[-‑–—])\s*\d+(?:\.\d+)+)+", s)
                toks = [t]
                if cm:
                    toks = sorted(_vol_tokens_of("том " + t + cm.group(0)) | {t}, key=_addr_key)
                    s = s[cm.end():]
                out += [(x, s, top_was) for x in toks if x in tv and not isinstance(ve.get(x), dict)]
        elif len(tv) == 1 and not isinstance(ve.get(tv[0]), dict):
            out.append((tv[0], loc_plain(loc), top_was))
    for t, ed in ve.items():
        vl = str(ed.get("edit_location") or "") if isinstance(ed, dict) else ""
        if vl.strip() and str(t) in tv:
            segs = [(x, s) for x, s in volume_segments(vl) if x == str(t)]
            was = str(ed.get("edit_was") or "") or top_was
            out += [(x, s, was) for x, s in segs] or ([] if volume_segments(vl) else [(str(t), loc_plain(vl), was)])
    return out


def _fmt_pages(pgs) -> str:
    pgs = sorted(set(pgs))
    return "стр. " + (f"{pgs[0]}–{pgs[-1]}" if len(pgs) > 1 and pgs[-1] - pgs[0] == len(pgs) - 1 and len(pgs) > 2
                      else ", ".join(str(p) for p in pgs))


def location_struct_check(project: str | None, a: dict, index: dict | None = None) -> dict[str, str]:
    """Сверка «где править» с самим томом (v0.62, A-04): {том: причина} — только тома с расхождением.
    а) пункта / таблицы / приложения с таким номером в томе нет;
    б) таблица стоит вне названных пунктов (пара «пункт + таблица», взятая из адреса замечания, не оспаривается);
    в) цитата «было» стоит на странице вне названных пунктов.
    Адрес, который правил эксперт (expert_fields), не сверяется — это его решение."""
    idx_all = current_address_index(project, index) if index is not None else volume_address_index(project)
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    if not idx_all:
        tv = []  # ниже сохраняется ранее установленное противоречие таблицы и цитаты
    try:
        oos = oos_volumes(project, "OOS") if project else {}
    except Exception:  # noqa: BLE001
        oos = {}
    addr = remark_address(a.get("remark") or "")
    src = a.get("edit_was_src") if isinstance(a.get("edit_was_src"), dict) else {}
    out: dict[str, list[str]] = {}
    for tok, seg, was in _struct_pairs(a, tv):
        idx = idx_all.get(tok)
        if not idx or not idx.get("ok"):
            continue
        field = f"volume_edits.{tok}.edit_location" if isinstance((a.get("volume_edits") or {}).get(tok), dict) \
            else "edit_location"
        if _expert_field(a, field):
            continue
        L = address_refs(seg)
        R = addr.get(tok) or {}
        why: list[str] = []
        # а) нет в томе
        miss_i = sorted((x for x in L["items"] if "." in x and x not in idx["item_nums"]), key=_addr_key)
        miss_t = sorted((x for x in L["tables"] if x not in idx["table_nums"]), key=_addr_key)
        miss_a = sorted((x for x in L["apps"] if x not in idx["app_nums"]
                         and not any(_app_compat(x, y) for y in idx["app_nums"])), key=_addr_key)
        for x in miss_i:
            par = x.rsplit(".", 1)[0]
            note = " (так в замечании)" if x in (R.get("items") or ()) else \
                (f" (есть п. {par})" if "." in par and par in idx["item_nums"] else "")
            why.append(f"в томе {tok} нет п. {x}{note}")
        for x in miss_t:
            why.append(f"в томе {tok} нет таблицы {x}" + (" (так в замечании)" if x in (R.get("tables") or ()) else ""))
        for x in miss_a:
            why.append(f"в томе {tok} нет приложения {x}" + (" (так в замечании)" if x in (R.get("apps") or ()) else ""))
        if miss_t and (L["items"], L["tables"]) == _ADDR_OLD_EXAMPLE:
            why.append(LOC_EXAMPLE_NOTE)
        rng = {x: idx["items"][x] for x in L["items"] if x in idx["items"]}
        # б) таблица вне названных пунктов
        if rng:
            from_remark = bool(R.get("items")) and bool(R.get("tables"))
            for x in sorted(L["tables"], key=_addr_key):
                pg = idx["tables"].get(x) or []
                if not pg or (from_remark and x in R["tables"] and (L["items"] & R["items"])):
                    continue
                if not any(r[0] <= p <= r[1] for p in pg for r in rng.values()):
                    why.append(f"таблица {x} в томе {tok} стоит на {_fmt_pages(pg)} — это не " + ", ".join(
                        f"п. {i} (стр. {r[0]}–{r[1]})" for i, r in sorted(rng.items(), key=lambda kv: _addr_key(kv[0]))))
        # в) цитата «было» вне названных пунктов
        if rng and was.strip() and not miss_i:
            fname = oos.get(tok) or ""
            sp = _was_start_pages(project, was, fname) if fname else None
            if not sp and src and str(src.get("file") or "") == fname:
                pm = _FILL_PAGE_RX.search(str(src.get("loc") or ""))
                sp = [int(pm.group(1))] if pm else None
            if sp and not any(r[0] <= p <= r[1] for p in sp for r in rng.values()):
                why.append(f"цитата «было» в томе {tok} стоит на {_fmt_pages(sp)} — это не " + ", ".join(
                    f"п. {i} (стр. {r[0]}–{r[1]})" for i, r in sorted(rng.items(), key=lambda kv: _addr_key(kv[0]))))
        if why:
            cur = out.setdefault(tok, [])
            cur += [w for w in why if w not in cur]
    # Внутри одного и того же пункта могут оказаться разные материалы.
    from .table_location import detect
    for tok, message in detect(project, a, idx_all).items():
        out.setdefault(tok, []).append(message)
    return {tok: "адрес правки не сходится с томом: " + "; ".join(v) for tok, v in out.items()}


def location_struct_text(a: dict, tok: str = "") -> str:
    """Причина «адрес не сходится с томом» ответа: для тома tok — его причина; без тома — все (по томам через «; »).
    Поля нет (ответ прежней версии, не перепроверялся) — «»."""
    st = a.get("location_struct")
    if not isinstance(st, dict) or not st:
        return ""
    if tok:
        return str(st.get(str(tok)) or "")
    vals = list(dict.fromkeys(str(v) for _k, v in sorted(st.items(), key=lambda kv: _addr_key(str(kv[0]))) if v))
    if len(vals) <= 1:
        return vals[0] if vals else ""
    # доработка по проверке (R-A-12): одна причина на ответ — «в томах 6.1, 6.2, 6.3 нет таблицы 2.3», без повторов
    pref = "адрес правки не сходится с томом: "
    parts: dict[str, list[str]] = {}
    for v in vals:
        for p in (v[len(pref):] if v.startswith(pref) else v).split("; "):
            m = re.match(r"в томе (\d+(?:\.\d+)*) (.+)$", p)
            key, tk = ((m.group(2), m.group(1)) if m else (p, ""))
            cur = parts.setdefault(key, [])
            if tk and tk not in cur:
                cur.append(tk)
    out = [(f"в томах {', '.join(t)} {k}" if len(t) > 1 else f"в томе {t[0]} {k}") if t else k for k, t in parts.items()]
    return pref + "; ".join(out)


# ───────────── v0.62 (A-03): ссылка на ДРУГОЙ том ООС в тексте ответа, «стало», задании расчётчику ─────────────
# Том правки сверялся только в поле «где править» (location_mismatch). В текстах ответов к томам 6.1 / 6.2 / 6.3 примера
# стояло «(НИИ Атмосфера, 2012 г., Том 6.2, приложение 4.2)», «Том 6.1, Приложение 4.3» — том другого пускового
# комплекса (№11, 36, 56; у №56 — внутри «стало» для тома 6.3), без пометки. Теперь: тома ООС проекта, названные в
# текстах ответа, которых нет ни среди томов-адресатов, ни в самом замечании, → foreign_volume_refs (пометка у ссылки,
# причина в статусе); в «стало» — правка в обычном пути только вручную (отметка «Проверено — внести» — решение эксперта).
# Поля, которые написал эксперт, не проверяются.
FVOL_FIELDS = ("answer", "correction", "edit_shall", "calc_task", "missing_data")


def _fvol_texts(a: dict) -> list[tuple[str, str]]:
    """[(поле, текст)] ответа, где ищется ссылка на другой том; ответ — без приставки программы."""
    try:
        from .block1_answers import _draft_answer
    except Exception:  # noqa: BLE001
        _draft_answer = (lambda s: s)
    out: list[tuple[str, str]] = []
    for f in FVOL_FIELDS:
        t = str(a.get(f) or "")
        if f == "answer":
            t = _draft_answer(t)
        elif f == "calc_task":
            t = calc_display(t)
        if t.strip():
            out.append((f, t))
    for tok, ed in (a.get("volume_edits") or {}).items():
        if isinstance(ed, dict) and str(ed.get("edit_shall") or "").strip():
            out.append((f"volume_edits.{tok}.edit_shall", str(ed["edit_shall"])))
    return out


def foreign_volume_refs(a: dict, oos_toks, project: str | None = None) -> list[str]:
    """Тома ООС проекта (oos_toks), названные в текстах ответа, — не тома-адресаты и не тома из замечания, ДРУГОГО
    пускового комплекса (доработка R-A-07; см. foreign_volume_split); по порядку номеров. Нет томов-адресатов или томов
    ООС — []."""
    return foreign_volume_split(a, oos_toks, project)[0]


def foreign_volume_split(a: dict, oos_toks, project: str | None = None) -> tuple[list[str], list[str]]:
    """(тома другого ПК, тома с неизвестным ПК) среди томов ООС, названных в текстах ответа (не адресаты и не из
    замечания). ПК — по титулам (pk_of): ПК тома и всех томов-адресатов известны и разные — «другой том ООС» (правка
    вручную); тот же ПК (книги одного ПК) — не пометка; ПК хоть одного не известен — мягкая пометка без перевода в ручные."""
    oos = {str(t) for t in (oos_toks or ())}
    tv = {str(t) for t in (a.get("target_volumes") or [])}
    if not oos or not tv:
        return [], []
    allowed = tv | _vol_tokens_of(a.get("remark") or "")
    found: set[str] = set()
    for f, t in _fvol_texts(a):
        if reviewed_field(a, f):
            continue
        found |= (_vol_tokens_of(t) & oos) - allowed
    tpk = {pk_of(t, project) for t in tv}
    hard, soft = [], []
    for x in sorted(found, key=lambda x: tuple(int(p) for p in x.split(".") if p.isdigit())):
        xp = pk_of(x, project)
        if xp and None not in tpk:
            if xp not in tpk:
                hard.append(x)
        else:
            soft.append(x)
    return hard, soft


def foreign_volume_in_shall(a: dict, shall: str, tok: str = "") -> list[str]:
    """Тома из foreign_volume_refs ответа, названные в этом «стало» (правка в том tok)."""
    refs = [str(x) for x in (a.get("foreign_volume_refs") or [])]
    if not refs or not (shall or "").strip():
        return []
    named = _vol_tokens_of(shall)
    return [x for x in refs if x in named and x != str(tok)]


def foreign_volume_reason(a: dict, vols: list[str], tok: str = "") -> str:
    """Причина ручного внесения: в «стало» ссылка на другой том ООС."""
    tv = [str(t) for t in (a.get("target_volumes") or [])]
    to = f"том {tok}" if tok else ("том " + ", ".join(tv) if tv else "этот том")
    return (f"в «стало» ссылка на другой том ООС ({', '.join('том ' + v for v in vols)}), а правка — в {to}: проверьте "
            f"ссылку и внесите вручную")


# ───────────── v0.62 (A-10, доработка по проверке R_A): пусковой комплекс тома — по его ТИТУЛУ ─────────────
# Раньше ПК тома = последняя цифра его номера (pk_of), а у генерации — своё правило по номеру (_pk_from_token). У книг
# одного объекта (8.1 — текст, 8.2 — приложения) книги становились «разными ПК» (поиск выбрасывал вторую книгу), а на
# самой примере смежные тома ПОС.СВСУ1 5.1.1.2, ПОС3.1 5.3.1.2, ТКР.ИС 3.2.1.2, ТСОДД 3.8.2 (по титулу — I ПК) считались
# ПК 2, ЖД «том 3.9» (III ПК) — ПК 9. Теперь одно правило для ответов, перепроверки, корректировки и генерации:
#   · ПК тома — из его ТИТУЛА (страницы 1–3 тома в кэше страниц проекта bm25_corpus.pkl), для всех томов корпуса:
#     «Часть 1. Книга 2. I пусковой комплекс», «II ПУСКОВОЙ КОМПЛЕКС», «Первый пусковой комплекс», «2-й пусковой
#     комплекс», «Пусковой комплекс № 1 / 1 / I», «ПК-1», «1 ПК», «Строительство 1-го пускового комплекса»;
#   · строка титула — отрезок строки до точки, где кроме названия ПК не больше двух слов (у «пускового комплекса» —
#     одного; «Часть», «Книга», «Том», «Этап» не считаются): «Сроки строительства 1 пускового комплекса приняты по ПОС»
#     на стр. 2 — не титул; страница, где названо несколько ПК (состав проекта, «I и II пусковые комплексы»), — тоже;
#   · последняя цифра номера тома ПК НЕ считается; ПК в титуле не назван — None: том не «чужой» ни для кого (фильтр его
#     не выбрасывает, проверки «показатель другого ПК» к нему не применяются);
#   · ни у одного тома ПК не назван — проверка «чужой ПК» не выполняется: строка PK_NONE_NOTE в журнале и в предпросмотре
#     корректировки.
# Схема — в файле проекта pk_scheme.json (читается там, где нужна; кэш — пока не изменились файл и кэш страниц):
#   "mode": "auto" / «авто» — по титулам; "none" / «нет» — ПК не учитывать;
#   "manual": {"8.2": "1", "3.9": ""} — ПК томов вручную (перекрывают титул; "" — у тома ПК нет);
#   "detected" — что найдено по титулам (пишет программа, ручные поля сохраняет).
# Файл, который не читается (ошибка JSON) или с неизвестным режимом, не перезаписывается: причина — в журнале, ПК — по
# титулам. Для вызовов без явного project (план корректировки, генерация) «текущий проект» задаёт use_project(project) в
# начале каждого входа — ответы, перепроверка (_reflag: и после правки эксперта, и после отметки в интерфейсе),
# fill_placeholders, корректировка, генерация; сама схема всегда читается из файла проекта, а не хранится в потоке.
import threading as _pk_threading

PK_SCHEME_FILE = "pk_scheme.json"
PK_NONE_NOTE = "пусковые комплексы по титулам томов не найдены — проверка «чужой ПК» не выполняется"
PK_OFF_NOTE = "пусковые комплексы отключены вручную (pk_scheme.json) — проверка «чужой ПК» не выполняется"
PK_SCHEME_HELP = ("mode: auto (авто) — пусковой комплекс тома по его титулу; none (нет) — пусковые комплексы не учитывать. "
                  "manual: ПК томов вручную, например {\"8.2\": \"1\"}; \"\" — у тома ПК нет. detected — найдено по "
                  "титулам (заполняет программа).")
_PK_TL = _pk_threading.local()
_PK_CACHE: dict[str, tuple] = {}
_PK_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5", "VI": "6", "VII": "7", "VIII": "8", "IX": "9", "X": "10"}
_PK_ORD = {"перв": "1", "втор": "2", "трет": "3", "четв": "4", "пят": "5", "шест": "6", "седьм": "7", "восьм": "8",
           "девят": "9", "десят": "10"}
_PK_MODES = {"auto": "auto", "авто": "auto", "по титулам": "auto", "none": "none", "нет": "none", "без пк": "none",
             "off": "none"}
_PK_NW = r"(?<![А-Яа-яЁёA-Za-z0-9])"
_PK_ROM = r"(?P<rom>X|IX|VIII|VII|VI|V|IV|III|II|I)"
# «I / 1-й / Первый пусковой комплекс», «1-го пускового комплекса»
_PK_BEFORE_RX = re.compile(
    _PK_NW + r"(?:" + _PK_ROM + r"|(?P<num>\d{1,2})(?:-?(?:ый|ой|ий|ого|го|ому|му|ым|ом|й|м))?"
    r"|(?P<ord>перв|втор|трет|четв[её]рт|пят|шест|седьм|восьм|девят|десят)(?:ьего|ьему|ьим|ьем|ого|ому|ый|ой|ий|ым|ом))"
    r"[ \t ]+(?P<w>пусков[а-яё]{0,4})[ \t ]+комплекс(?P<e>[а-яё]{0,3})(?![а-яё])", re.I)
# «Пусковой комплекс № 1», «Пусковой комплекс 1», «Пусковой комплекс I»
_PK_AFTER_RX = re.compile(
    _PK_NW + r"(?P<w>пусков[а-яё]{0,4})[ \t ]+комплекс(?P<e>[а-яё]{0,3})[ \t ]*(?:№[ \t ]*)?"
    r"(?:(?P<num>\d{1,2})(?![\d+]|[.,‑–-]\d)|" + _PK_ROM + r"(?![А-Яа-яЁёA-Za-z0-9]))", re.I)
# «ПК-1», «ПК № 1», «1 ПК», «I ПК», «1-й ПК» — «ПК» только заглавными; пикет («ПК 145-35», «ПК 14+50») — не ПК
_PK_ABBR_RX = re.compile(
    _PK_NW + r"(?:ПК[ \t ]?(?:-[ \t ]?)?(?:№[ \t ]?)?(?P<num>\d{1,2})(?![\d+]|[.,‑–-]\d)"
    r"|(?:" + _PK_ROM + r"|(?P<num2>\d{1,2})(?:-?(?:ый|ой|ий|й))?)[ \t ]ПК(?![А-Яа-яЁёA-Za-z0-9]))")
_PK_MANY_RX = re.compile(r"пусков[а-яё]{0,4}[ \t ]+комплекс(?:ы|ов|ам|ами|ах)(?![а-яё])", re.I)
_PK_SEG_SPLIT_RX = re.compile(r"[\n;|]|\.(?!\S)")
_PK_WORD_RX = re.compile(r"[А-Яа-яЁёA-Za-z]{2,}")
_PK_STRUCT_WORDS = {"часть", "книга", "том", "этап", "очередь", "раздел", "подраздел", "выпуск"}
# R2-01: титульная страница — короткая, с «Том N» или «Проектная/Рабочая документация», без основной надписи («Изм.»,
# «Кол.уч») листа текста; на ней ПК ищется и внутри длинной строки названия — в скобках и после запятой
_PK_TITLE_TOM_RX = re.compile(r"(?<![А-Яа-яЁёA-Za-z])том[ \t\u00a0]*(?:№[ \t\u00a0]*)?\d{1,3}(?:[.\-‑–]\d{1,3})*"
                              r"[ \t\u00a0]*$", re.I)        # «Том 5.1.1.2» — в конце строки, без точки
_PK_TITLE_DOC_RX = re.compile(r"(?:проектная|рабочая)[ \t\u00a0]+документация|титульный[ \t\u00a0]+лист", re.I)
_PK_PREPS = {"в", "во", "на", "для", "из", "по", "при", "к", "ко", "у", "о", "об", "от", "до", "с", "со", "за", "под",
             "над", "через"}
_PK_STAMP_RX = re.compile(r"Кол\.?[ \t\u00a0]*уч")          # вместе с «Изм.» — основная надпись листа текста
# v0.63 (ПК тома со сканом титула): распознанный текст первых страниц лежит в базе как обычный текст страницы, но
# распознавание (Tesseract, rus+eng) на настоящих титулах примера читает римские «II» и «III» как русские «П» и «Ш»:
# «Часть 2. П пусковой комплекс», «Книга 3. Ш пусковой комплекс» — у 30 томов из 48 ПК по распознанному титулу не
# определялся («I» читается верно; неверного ПК не было ни разу). На ТИТУЛЬНОЙ странице отдельная заглавная «П» / «Ш»
# прямо перед «пусковой комплекс» (именительный падеж) — II / III пусковой комплекс.
_PK_OCR_LETTERS = {"П": "2", "Ш": "3"}
_PK_OCR_RX = re.compile(_PK_NW + r"(?P<ocr>[ПШ])[ \t\u00a0]+(?P<w>[Пп]усковой|ПУСКОВОЙ)[ \t\u00a0]+"
                        r"(?:комплекс|КОМПЛЕКС)(?P<e>)(?![А-Яа-яЁё])")
_PK_PART_SPLIT_RX = re.compile(r"[(),]")


def _is_title_page(text: str) -> bool:
    """R2-01: страница похожа на титул (обложку) тома: до 3000 знаков; строка кончается на «Том N» или строка —
    «Проектная документация» (ссылка «см. том 5.1.» в тексте — не признак); основной надписи листа текста («Изм.»,
    «Кол.уч») нет."""
    t = text or ""
    if len(t) > 3000 or ("Изм." in t and _PK_STAMP_RX.search(t)):
        return False
    return any(len(ln) <= 400 and bool(_PK_TITLE_TOM_RX.search(ln) or _PK_TITLE_DOC_RX.fullmatch(ln.strip()))
               for ln in t.split("\n"))


# Круг 2 (проверка R_A, R3-07): буква — номер ПК только в начале строки (части строки) либо после знака препинания или
# «Часть 2» / «Книга 3» (точку распознавание теряет): на титулах примера — «Часть 2. П пусковой комплекс», «Книга 3. Ш
# пусковой комплекс», «Часть3 . Ш пусковой комплекс». «Стадия П» — стадия проектирования, «717/14/15-П» — шифр, «Раздел
# П» — не номер; и если номер стоит ЗА словами («П Пусковой комплекс 1», «…-П Пусковой комплекс № 3»), номер ПК — он.
_PK_OCR_PRE_RX = re.compile(r"(?:[.,;:(«\"]|(?<![А-Яа-яЁё])и|(?<![А-Яа-яЁё])(?:часть|книга|том|этап|очередь)[ \t\u00a0]*\d{1,2})"
                            r"[ \t\u00a0]*$", re.I)       # «П пусковой комплекс и Ш пусковой комплекс» — названы оба
_PK_OCR_STAGE_RX = re.compile(r"(?<![А-Яа-яЁё])стади[яи][ \t\u00a0]*[:.\-–—]?[ \t\u00a0]*$", re.I)


def _pk_ocr_ok(m) -> bool:
    s, pos = m.string, m.start()
    pre = s[max(0, pos - 40): pos]
    if _PK_OCR_STAGE_RX.search(pre) or _PK_AFTER_RX.match(s, m.start("w")):
        return False
    return not s[:pos].strip() or bool(_PK_OCR_PRE_RX.search(pre))      # строка титула — не длиннее 160 знаков


def _pk_value(m) -> str | None:
    g = m.groupdict()
    if g.get("ocr"):                          # v0.63: «П» / «Ш» распознанного титула — II / III
        return _PK_OCR_LETTERS.get(g["ocr"]) if _pk_ocr_ok(m) else None
    if g.get("rom"):
        return _PK_ROMAN.get(g["rom"].upper())
    for k in ("num", "num2"):
        if g.get(k):
            n = int(g[k])
            return str(n) if 1 <= n <= 20 else None
    if g.get("ord"):
        o = g["ord"].lower().replace("ё", "е")
        return next((v for s, v in _PK_ORD.items() if o.startswith(s)), None)
    return None


def title_pks(text: str, title_page: bool = False) -> set[str]:
    """Номера пусковых комплексов, названные в СТРОКАХ ТИТУЛА текста страницы (см. выше); «*» — названо сразу несколько
    («I и II пусковые комплексы»). title_page=True (страница — титул, _is_title_page): ещё и внутри длинной строки
    названия — части в скобках и между запятыми («…км 52+000 (I пусковой комплекс)», «…, I пусковой комплекс»),
    только в именительном падеже («в составе 1 пускового комплекса» — не название)."""
    out: set[str] = set()
    for seg in _PK_SEG_SPLIT_RX.split(text or ""):
        seg = seg.strip()
        if title_page and seg and len(seg) <= 1000 and not _PK_MANY_RX.search(seg):
            out |= _title_parts_pks(seg)
        if not seg or len(seg) > 160:
            continue
        if _PK_MANY_RX.search(seg):
            out.add("*")
            continue
        found: list[tuple[int, int, str, bool]] = []
        for rx in (_PK_BEFORE_RX, _PK_AFTER_RX, _PK_ABBR_RX) + ((_PK_OCR_RX,) if title_page else ()):
            for m in rx.finditer(seg):
                v = _pk_value(m)
                if v:
                    w = (m.groupdict().get("w") or "").lower()
                    found.append((m.start(), m.end(), v, bool(w) and (w != "пусковой" or bool(m.groupdict().get("e")))))
        if not found:
            continue
        rest = seg
        for s, e, _v, _o in sorted(found, key=lambda x: -x[0]):
            rest = rest[:s] + " " + rest[e:]
        extra = [w for w in _PK_WORD_RX.findall(rest) if w.lower() not in _PK_STRUCT_WORDS]
        if any(x[3] for x in found) and _PK_PREPS & {w.lower() for w in re.findall(r"[А-Яа-яЁё]+", rest)}:
            continue                                    # «в составе 1 пускового комплекса» — фраза, не название
        if len(extra) > (1 if any(x[3] for x in found) else 2):
            continue                                    # фраза текста, а не строка титула
        out |= {x[2] for x in found}
    return out


def _title_parts_pks(seg: str) -> set[str]:
    """R2-01: ПК в частях строки названия на титуле (в скобках, между запятыми): «I пусковой комплекс» / «Пусковой
    комплекс № 1» в именительном падеже, кроме ПК — не больше двух слов."""
    out: set[str] = set()
    for part in _PK_PART_SPLIT_RX.split(seg):
        part = part.strip()
        if not part or len(part) > 160:
            continue
        found = []
        for rx in (_PK_BEFORE_RX, _PK_AFTER_RX, _PK_OCR_RX):
            for m in rx.finditer(part):
                v = _pk_value(m)
                if v and (m.group("w") or "").lower() == "пусковой" and not m.group("e"):
                    found.append((m.start(), m.end(), v))
        if not found:
            continue
        rest = part
        for s, e, _v in sorted(found, key=lambda x: -x[0]):
            rest = rest[:s] + " " + rest[e:]
        if len([w for w in _PK_WORD_RX.findall(rest) if w.lower() not in _PK_STRUCT_WORDS]) <= 2:
            out |= {x[2] for x in found}
    return out


def _title_pk_of(pages: dict[int, str]) -> tuple[str | None, int | None]:
    """(ПК, страница) по первым страницам тома (1–3): первая ТИТУЛЬНАЯ страница (_is_title_page; R2-01: фраза текста на
    стр. 2 тома без обложки — не титул), где назван ровно один ПК; нет — (None, None)."""
    for pg in sorted(p for p in pages if isinstance(p, int) and p <= 3):
        if not _is_title_page(pages[pg]):
            continue
        pks = title_pks(pages[pg], title_page=True)
        if len(pks) == 1 and "*" not in pks:
            return next(iter(pks)), pg
    return None, None


def detect_pk_scheme(project: str, *, title_pages=None) -> dict:
    """ПК томов проекта по титулам: {"volumes": {том: ПК}, "files": {файл: [ПК, стр.]}, "conflicts": [тома, у файлов
    которых титулы называют разные ПК — у них ПК нет], "checked": были ли в кэше первые страницы томов}."""
    try:
        pages = title_pages if title_pages is not None else ((_project_corpus(project).get("pages") or {}) if project else {})
    except Exception as e:  # noqa: BLE001
        print(f"[pk] кэш страниц проекта не прочитан: {e}", flush=True)
        pages = {}
    by_file: dict[str, dict[int, str]] = {}
    for (f, pg), chunks in pages.items():
        if isinstance(pg, int) and pg <= 3:
            by_file.setdefault(f, {})[pg] = "\n".join(chunks)
    files: dict[str, list] = {}
    vols: dict[str, str] = {}
    bad: set[str] = set()
    for f in sorted(by_file):
        pk, pg = _title_pk_of(by_file[f])
        if not pk:
            continue
        files[f] = [pk, pg]
        tok = volume_token(f)
        if tok and vols.setdefault(tok, pk) != pk:
            bad.add(tok)
    for t in bad:
        vols.pop(t, None)
    return {"checked": bool(by_file), "volumes": dict(sorted(vols.items())), "files": files,
            "conflicts": sorted(bad)}


def _pk_norm(v) -> str | None:
    """ПК из ручной настройки: «2», «II», 2 → «2»; «» / null — нет ПК (None); прочее — «?» (ошибка настройки)."""
    s = str(v if v is not None else "").strip().upper()
    if not s:
        return None
    if s in _PK_ROMAN:
        return _PK_ROMAN[s]
    return str(int(s)) if s.isdigit() and 1 <= int(s) <= 20 else "?"


@contextmanager
def temporary_pk_scheme():
    """Расчёт на время просмотра без записи файла и без прогрева общего кэша."""
    previous = getattr(_PK_TL, "preview", None)
    project = current_project()
    _PK_TL.preview = {}
    try:
        yield
    finally:
        _PK_TL.preview = previous
        _PK_TL.project = project


def pk_scheme(project: str | None, *, title_pages=None) -> dict:
    """Схема ПК проекта (см. выше): {"mode": "auto" | "none", "volumes": {том: ПК}, "detected": {...}, "manual": {...},
    "note": строка для журнала и предпросмотра («» — ПК есть), "problem": что не так с pk_scheme.json («» — всё в
    порядке)}. Итог по титулам записывается в pk_scheme.json (ручные поля сохраняются)."""
    if not project:
        return {"mode": "auto", "volumes": {}, "detected": {}, "manual": {}, "note": "", "problem": ""}
    from ..paths import project_paths
    root = project_paths(project)["root"]
    fp, cp = root / PK_SCHEME_FILE, root / "bm25_corpus.pkl"

    def _mt(p) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    preview = getattr(_PK_TL, "preview", None)
    cache = _PK_CACHE if preview is None else preview
    hit = cache.get(project)
    if hit and hit[0] == (_mt(cp), _mt(fp)):
        return hit[1]
    saved, problem = None, ""
    if fp.exists():
        try:
            saved = json.loads(fp.read_text(encoding="utf-8"))
            if not isinstance(saved, dict):
                raise ValueError("в файле не объект JSON")
        except Exception as e:  # noqa: BLE001
            saved, problem = None, f"{PK_SCHEME_FILE} не прочитан ({e})"
    mode, manual = "auto", {}
    if saved is not None:
        raw = str(saved.get("mode") or "auto").strip().lower()
        man = saved.get("manual") or {}
        if raw not in _PK_MODES:
            problem = (f"{PK_SCHEME_FILE}: неизвестный режим «{saved.get('mode')}» (можно «auto» / «авто» — по титулам, "
                       f"«none» / «нет» — без пусковых комплексов)")
        elif not isinstance(man, dict) or any(_pk_norm(v) == "?" for v in man.values()):
            problem = f"{PK_SCHEME_FILE}: в «manual» ожидается {{\"том\": \"номер ПК\"}}, например {{\"8.2\": \"1\"}}"
        else:
            mode = _PK_MODES[raw]
            manual = {str(k).strip(): _pk_norm(v) for k, v in man.items()}
    det = detect_pk_scheme(project) if title_pages is None else detect_pk_scheme(project, title_pages=title_pages)
    vols = dict(det.get("volumes") or {})
    for k, v in manual.items():
        if v:
            vols[k] = v
        else:
            vols.pop(k, None)
    if mode == "none":
        vols = {}
    note = PK_OFF_NOTE if mode == "none" else ("" if vols else PK_NONE_NOTE)
    if mode != "none" and vols:
        note = _pk_partial_note(project, vols, manual)
    sc = {"mode": mode, "volumes": vols, "detected": det, "manual": {k: v or "" for k, v in manual.items()},
          "note": note, "problem": problem}
    if problem:
        print(f"[pk] {project}: {problem} — пусковые комплексы определены по титулам томов, файл не изменён", flush=True)
    if note:
        print(f"[pk] {project}: {note}", flush=True)
    if preview is None and not problem and det.get("checked"):
        new = {"mode": (saved or {}).get("mode") or "auto", "manual": (saved or {}).get("manual") or {},
               "detected": {k: det.get(k) for k in ("volumes", "files", "conflicts")}, "help": PK_SCHEME_HELP}
        if new != saved:
            try:
                fp.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError as e:
                print(f"[pk] {PK_SCHEME_FILE} не записан: {e}", flush=True)
    cache[project] = ((_mt(cp), _mt(fp)), sc)
    return sc


def _pk_partial_note(project: str, vols: dict, manual: dict) -> str:
    """R2-01: у части томов ООС ПК по титулу есть, у других нет (титул — скан, ПК в нём не назван) — их фрагменты шли бы
    в ответы к томам другого ПК как общие: строка для журнала и предпросмотра. Том, которому эксперт сам задал «без ПК»
    (manual ""), не называется."""
    try:
        oos = [str(t) for t in oos_volumes(project, "OOS")]
    except Exception:  # noqa: BLE001
        return ""
    miss = sorted((t for t in oos if t not in vols and t not in manual),
                  key=lambda x: tuple(int(p) for p in x.split(".") if p.isdigit()))
    if not miss or not any(t in vols for t in oos):
        return ""
    one = len(miss) == 1
    return (f"у {'тома' if one else 'томов'} {', '.join(miss)} пусковой комплекс по титулу не определён — задайте его в "
            f"{PK_SCHEME_FILE} (или проверьте {'титул' if one else 'титулы'})")


def use_project(project: str | None) -> dict:
    """«Текущий проект» потока для pk_of без явного project (см. выше) и его схема ПК; None — снять."""
    _PK_TL.project = project or None
    if not project:
        return {}
    try:
        return pk_scheme(project)
    except Exception as e:  # noqa: BLE001
        print(f"[pk] схема пусковых комплексов {project}: {e}", flush=True)
        return {}


def current_project() -> str | None:
    return getattr(_PK_TL, "project", None)


def volume_pk_map(project: str | None = None) -> dict[str, str]:
    """{том: ПК по титулу} проекта (явного или текущего); ПК нет или проект неизвестен — {}."""
    pr = project or current_project()
    if not pr:
        return {}
    try:
        return dict(pk_scheme(pr).get("volumes") or {})
    except Exception as e:  # noqa: BLE001
        print(f"[pk] схема пусковых комплексов {pr}: {e}", flush=True)
        return {}


def pk_note(project: str | None = None) -> str:
    """Строка для журнала и предпросмотра корректировки: ПК по титулам не найдены / отключены; ПК есть — «»."""
    pr = project or current_project()
    try:
        return str(pk_scheme(pr).get("note") or "") if pr else ""
    except Exception:  # noqa: BLE001
        return ""


def _corpus_pks(project: str | None, rec: dict) -> list:
    """ПК фрагментов кэша корпуса (по титулам томов — схема ПК проекта) для сверки чисел «в документе своего ПК»;
    пересчитывается, когда меняется схема."""
    if "files" not in rec and isinstance(rec.get("pks"), list):
        return rec["pks"]                         # готовый список ПК (запись кэша прежнего вида)
    vols = volume_pk_map(project) if project else {}
    sig = tuple(sorted(vols.items()))
    c = rec.get("_pks_by")
    if c and c[0] == sig:
        return c[1]
    toks: dict[str, str] = {}
    out = []
    for f in rec.get("files") or []:
        if f not in toks:
            toks[f] = volume_token(f)
        out.append(vols.get(toks[f]))
    rec["_pks_by"] = (sig, out)
    return out


# ───────────── v0.62 (A-06): страница PDF и номер листа в штампе ─────────────
# Везде в документах «стр. N» — порядковая страница PDF-файла тома, а в штампе листа стоит свой номер (на примере лист =
# стр. − 1; эксперт пишет листами: «лист 63» — это стр. 64). Сдвиг определяется по штампам страниц тома, только если он
# надёжен: не меньше 10 страниц со штампом и у 95 % из них разница «страница − лист» одна и та же; иначе — нет (номер
# листа не показывается и не пересчитывается).
PAGE_NOTE = "«стр. N» — номер страницы PDF-файла по порядку, а не номер листа в штампе (они могут отличаться)"
_STAMP_SHEET_RX = re.compile(r"Лист[ \t]*\n(?:[ \t]*\n){0,12}[ \t]*(\d{1,4})[ \t]*\n[ \t]*Изм")


def sheet_offset(project: str | None, file: str) -> int | None:
    """Сдвиг «страница PDF − номер листа в штампе» тома file (по кэшу страниц проекта), если он надёжен; иначе None."""
    if not project or not file:
        return None
    rec = _project_corpus(project)
    pages = rec.get("pages") or {}
    cache = rec.setdefault("_sheet_offset", {})
    if file in cache:
        return cache[file]
    from collections import Counter
    offs: Counter = Counter()
    for (f, pg), chunks in pages.items():
        if f != file or not isinstance(pg, int):
            continue
        m = _STAMP_SHEET_RX.search("\n".join(chunks)[:1500])
        if m:
            offs[pg - int(m.group(1))] += 1
    tot = sum(offs.values())
    best = offs.most_common(1)[0] if offs else None
    res = best[0] if best and tot >= 10 and best[1] >= 0.95 * tot else None
    cache[file] = res
    return res


def sheet_note(project: str | None, file: str, page) -> str:
    """«(лист 18)» к странице PDF 19 тома file — если сдвиг надёжен и номер листа другой; иначе «»."""
    try:
        off = sheet_offset(project, file)
        if off is None or not str(page).isdigit() or off == 0 or int(page) - off < 1:
            return ""
        return f" (лист {int(page) - off})"
    except Exception:  # noqa: BLE001
        return ""


# ───────────── v0.63 (A-13, п. 3): ссылка ИИ «том X, стр. N» в тексте ответа — против самой страницы ─────────────
# В текстах ответов ИИ пишет «В том 6.2 (стр. 81-82) … указаны объемы отходов корчевания пней … 63,08 т (70,08 м³)» — а на
# стр. 80–83 тома 6.2 этих чисел нет (они в томе 6.1, стр. 80–81); пометки не было. Теперь ссылка сверяется со страницей
# (и соседними ±1: страница фрагмента — начало куска, лист в штампе = страница − 1) — осторожно, без ложных пометок:
#   · проверяемое — ЧИСЛА того же предложения (части до «;»): с единицей или от 3 значащих цифр; запись числа и пересчёт
#     единиц — как у сторожа чисел генерации (section_gen._Ctx: «7,3 км» = «7300 м», округление от 3 значащих цифр);
#     коды, даты, номера документов, пикеты, номера страниц и таблиц числами не считаются (section_gen._gmask);
#   · предложение без таких чисел или с оценкой («около», «примерно», «всего», «итого») — не проверяется: слова пересказа
#     со страницей не сверишь («параметры рассеивания — том 6.1, стр. 296» — на странице «Результаты расчета по веществам»);
#   · хотя бы одно число предложения есть на странице ±1 — ссылка подтверждена;
#   · чисел нет, но на странице ±1 есть содержательная фраза предложения (два значимых слова подряд) — пометки нет: страница
#     та, число могло быть записано иначе. Исключение — когда программа ДОКАЗЫВАЕТ, что ссылка ошибочна: характерное число
#     предложения (от 4 значащих цифр или от 3 с единицей) стоит в другом месте базы рядом со словами того же предложения
#     («63,08 т» — том 6.1, стр. 80: «Количество отходов корчевания пней … составит 63,08 т») — пометка ставится, место
#     названо в причине;
#   · нет ни чисел, ни фраз — пометка.
# Страницы нет в базе (скан без текста, тома нет в проекте) — не проверяется. Поля эксперта и приставка программы в
# ответе не проверяются. Пометка «[⚠ значение 63,08 т на стр. 81–82 тома 6.2 не найдено — сверить]» — в документах и
# карточке (answers_table._mark_pref), в том не идёт; «стало» с такой ссылкой в том само не вносится
# (docx_writer._pref_reason).
#
# Круг 2 (проверка R_A):
#   · R3-04 — чьё число. «Свои» числа ссылки: когда числа стоят ПЕРЕД ссылками («63,08 т (том 6.1, стр. 80) и 53,29 т
#     (том 6.2, стр. 76)») — числа между предыдущей ссылкой и этой; когда предложение начинается со ссылки, а числа идут
#     ЗА ссылками («По тому 6.1 (стр. 80) … 63,08 т, по тому 6.2 (стр. 76) — 53,29 т», «том 3.1.1, стр. 24 — 7,3 км, том
#     3.1.2, стр. 22 — 5,92 км») — числа от этой ссылки до следующей; ссылки подряд без чисел между ними («В том 6.2 (стр.
#     81-82) и том 6.3 (стр. 79) указаны … 63,08 т и 16,0 т соответственно») делят общие числа. Отрезок, где числа есть,
#     но все непроверяемые («5 мин»), чужими числами не подменяется. И главное: «не найдено» — только число, которого нет
#     на страницах НИ ОДНОЙ ссылки того же предложения; у ссылок с общими числами — ещё и только когда страницы всех
#     ссылок этой части предложения есть в базе.
#   · R3-06 — число на странице, разбитое пробелом или переносом строки («63 ,08», «63, 08», «63,⏎08»), считается
#     найденным: запись числа (от 3 цифр) сверяется со страницей и без пробелов.
#   · R3-10 — пометка называет, ЧТО не найдено: значения (до трёх) из «своих», которых нет ни на одной странице.
#   · R3-11 — итог поиска «в другом месте базы» запоминается: сто одинаковых неподтверждённых ссылок — один поиск.
#   · Ссылка в виде имени файла («…_том 3.1.2.pdf, стр. 22», «(по Разделу ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 23)») — та же
#     ссылка «том X, стр. N»: сверяется так же; имя файла без номера тома («001-20С-ИЭИ.pdf, стр. 38») не сверяется.
PAGE_REF_FIELD = "page_refs_unconfirmed"
_PREF_RX = re.compile(
    r"(?<![А-Яа-яЁёA-Za-z])[Тт]ом[аеу]?[ \t\u00a0]*(?:№[ \t\u00a0]*)?(?P<vol>\d{1,3}(?:\.\d{1,3})*)"
    r"(?P<ext>\.(?:pdf|PDF|docx?|DOCX?))?[ \t\u00a0]*(?:[,(][ \t\u00a0]*)?"
    r"(?:стр\.|с\.|страниц[аеы]?)[ \t\u00a0]*(?P<pg>\d{1,4})"
    r"(?P<tail>(?:[ \t\u00a0]{0,2}(?:,|и|[-–—])[ \t\u00a0]{0,2}\d{1,4}(?![\d.]|,\d|[ \t\u00a0]{0,2}[А-Яа-яЁёA-Za-z%°]))*)\)?", re.I)
# начало имени файла перед «том N.pdf»: «Разделу ПД №3_ТКР.АД_» — в числа предложения не идёт
_PREF_FNAME_RX = re.compile(r"(?:Раздел[а-яё]{0,3}[ \t\u00a0]{1,2}ПД[ \t\u00a0]{1,2})?[^\s()\[\],;«»\"]{1,80}$")
_PREF_MIN_PAGE_TEXT = 200                 # меньше — страницы в базе нет (скан без текста): не проверяется
_PREF_OTHERS_MAX = 24                     # со сколькими страницами других ссылок предложения сверяется число (ближайшие)
_PREF_WORD_RX = re.compile(r"[а-яёa-z]{5,}")


_PREF_GLUE_RX = re.compile(r"[A-Za-zА-Яа-яЁё]{4,}|\d")


def _pref_glued(between: str) -> bool:
    """Между двумя ссылками — только связка (« и », «, », «, а также в »): ссылки стоят подряд и делят общие числа."""
    return len(between) <= 40 and not _PREF_GLUE_RX.search(between.replace("также", ""))


def _pref_find(s: str) -> list:
    """Ссылки «том X, стр. N» строки. Имя файла («…_том 3.1.2.pdf, стр. 22») — ссылка; «…_том 6.1, стр. 5» без расширения
    (обрывок имени файла) — нет."""
    return [m for m in _PREF_RX.finditer(s) if m.group("ext") or s[max(0, m.start() - 1): m.start()] != "_"]


def _pref_span(s: str, m) -> tuple[int, int]:
    """Место ссылки в строке; у имени файла — вместе с началом имени («Разделу ПД №3_ТКР.АД_том 3.1.3.pdf, стр. 23»)."""
    if m.group("ext") and s[max(0, m.start() - 1): m.start()] == "_":
        lo = max(0, m.start() - 120)
        pm = _PREF_FNAME_RX.search(s[lo: m.start()])
        if pm:
            return lo + pm.start(), m.end()
    return m.start(), m.end()


# Круг 3 (допроверка R_A, п. 1): «…составит 63,08 т. Места накопления показаны в томе 6.1 (стр. 95).» — точку после «т»,
# «км», «чел» _split_sentences концом предложения не считает (сокращение), и число уходило к ссылке СЛЕДУЮЩЕГО
# предложения: ложная пометка у верной ссылки, а неверную ссылку второго предложения «подтверждала» страница первой.
# Для сверки ссылок «число + единица.» перед словом с заглавной буквы — конец предложения. Не конец: дальше скобка («48
# чел. (Раздел ПД №5_ПОС1_том 5.1.3.pdf, стр. 100)»), сама ссылка («63,08 т. Том 6.2, стр. 81», «…т. См. том 6.2, стр.
# 81») или год («в 2024 г. Минприроды…»). Цена: ссылка следующего предложения, относящаяся к числу по смыслу («…63,08 т.
# Данные приведены в томе 6.2 (стр. 81).»), не сверяется — пропуск вместо ложной пометки.
_PREF_UNIT_END_RX = re.compile(
    r"(?:(?<=\d)|(?<=\d[ \t\u00a0])|(?<=/)|(?<=кв\.)|(?<=кв\.[ \t\u00a0])|(?<=куб\.)|(?<=куб\.[ \t\u00a0])|(?<=тыс\.)|"
    r"(?<=тыс\.[ \t\u00a0])|(?<=млн\.)|(?<=млн\.[ \t\u00a0]))"
    r"(?P<u>т|г|м|км|см|чел|шт|ед|сут|ч|мин|сек|мес|руб)\.[ \t\u00a0]+(?=[А-ЯЁ]{1,6}(?:[а-яё]|[ \t\u00a0][а-яё0-9«]))")
_PREF_YEAR_END_RX = re.compile(r"(?:19|20)\d{2}[ \t\u00a0]?$")
_PREF_LEAD_RX = re.compile(r"(?:[Сс]м\.[ \t\u00a0]{0,2})?")
# Круг 3 (п. 2): последняя часть имени файла перед «том» — «…ТКР.АД_», «…БТИ_»
_PREF_STEM_RX = re.compile(r"[^\s()\[\],;«»\"_]{1,60}_$")


def _pref_sents(line: str) -> list[str]:
    """Предложения строки для сверки ссылок на страницы: _split_sentences и ещё граница после «число + единица.»."""
    from .section_gen import _split_sentences
    out: list[str] = []
    for sent in _split_sentences(line):
        if ". " not in sent and ".\u00a0" not in sent and ".\t" not in sent:
            out.append(sent)
            continue
        quotes = [(q.start(), q.end()) for q in re.finditer(r"«[^«»\n]{0,600}»", sent)]
        start = 0
        for m in _PREF_UNIT_END_RX.finditer(sent):
            if any(a < m.start() < b for a, b in quotes):
                continue
            if m.group("u") == "г" and _PREF_YEAR_END_RX.search(sent[max(0, m.start() - 6): m.start()]):
                continue                                  # «в 2024 г. Минприроды…» — год, не граммы
            nxt = sent[m.end(): m.end() + 240]
            nxt = nxt[_PREF_LEAD_RX.match(nxt).end():]
            rm = next(iter(_pref_find(nxt)), None)
            if rm is not None and _pref_span(nxt, rm)[0] == 0:
                continue                                  # дальше — сама ссылка: «63,08 т. Том 6.2, стр. 81»
            out.append(sent[start: m.end()].rstrip())
            start = m.end()
        if start < len(sent):
            out.append(sent[start:])
    return out


def _pref_named(clause: str, m, files: list[str]) -> list[str] | None:
    """Ссылка — имя файла с началом («…ТКР.АД_том 3.1.2.pdf»): файлы базы с ТАКИМ именем (последняя часть имени перед «том»
    совпадает); None — начала имени в тексте нет («том 3.1.2.pdf, стр. 22»). Пустой список — назван файл, которого в базе
    нет («Справка БТИ_том 6.1.pdf»): с томом 6.1 базы такая ссылка не сверяется."""
    if not m.group("ext") or clause[max(0, m.start() - 1): m.start()] != "_":
        return None
    sm = _PREF_STEM_RX.search(clause[max(0, m.start() - 61): m.start()])
    if not sm:
        return None
    key = sm.group(0).lower() + "том"
    return [f for f in files if key in f.lower()]


def _pref_pages(first: str, tail: str) -> list[int]:
    ps = [int(first)]
    for sep, x in re.findall(r"(,|и|[-–—])[ \t ]{0,2}(\d{1,4})", tail or ""):
        x = int(x)
        if sep in "-–—" and 0 < x - ps[-1] <= 30:
            ps += list(range(ps[-1] + 1, x + 1))
        elif x not in ps:
            ps.append(x)
    return ps[:12]


def _pref_pages_txt(ps) -> str:
    ps = sorted({int(p) for p in ps})
    if len(ps) > 1 and ps[-1] - ps[0] == len(ps) - 1:
        return f"{ps[0]}–{ps[-1]}"
    return ", ".join(str(p) for p in ps)


def _pref_stems(text: str) -> list[str]:
    """Значимые слова по порядку → основы (5 букв), без общих слов (как docx_writer._sig_words, но с порядком)."""
    from ..output import docx_writer as _dw
    _dw._sig_words("")                                   # заполнить список общих слов
    out = []
    for w in _PREF_WORD_RX.findall(_dw.decode_garbled(text or "").lower().replace("ё", "е")):
        if w not in _dw._STOP_RU and w[:5] not in _dw._STOP_PREF:
            out.append(w[:5])
    return out


def _pref_phrase_on(claim: str, near: str) -> bool:
    """Содержательная фраза предложения (два значимых слова подряд) есть на странице: те же два слова не дальше трёх
    значимых слов друг от друга."""
    cw = _pref_stems(claim)
    pairs = {(a, b) for a, b in zip(cw, cw[1:]) if a != b}
    if not pairs:
        return False
    pos: dict[str, list[int]] = {}
    need = {x for p in pairs for x in p}
    for i, w in enumerate(_pref_stems(near)):
        if w in need:
            pos.setdefault(w, []).append(i)
    for a, b in pairs:
        pb = pos.get(b) or []
        if pb and any(abs(i - j) <= 3 for i in (pos.get(a) or [])[:400] for j in pb[:400]):
            return True
    return False


def _pref_page_text(rec: dict, f: str, p: int) -> str:
    cache = rec.setdefault("_pref_ptxt", {})
    key = (f, p)
    if key not in cache:
        cache[key] = " ".join((rec.get("pages") or {}).get(key) or [])
    return cache[key]


_GRID_CONT_RX = re.compile(r"\s*Продолжение таблицы \(начало на стр\. (\d+)\)")


def _pref_table_rows(rec: dict, files: list[str], ps: list[int], near: set[int]) -> list[str]:
    """Н-4. За пределами ±1 сверяются только строки той же таблицы, без постороннего текста страниц."""
    out: list[str] = []
    for f in files:
        for (root, title), by_page in rec.get("grid_tables", {}).get(f, {}).items():
            if not any(p == root or p in by_page for p in ps):
                continue
            for pg, parts in by_page.items():
                if pg not in near:
                    out.extend(parts)
    return out


def _pref_elsewhere(rec: dict, files: list[str], near: set[int], nums: list[tuple], claim: str) -> str:
    """Характерное число предложения стоит в другом месте базы рядом со словами того же предложения → «63,08 т — том 6.1,
    стр. 80»; не найдено — «»."""
    from ..output.docx_writer import _sig_words
    from .section_gen import _sig_digits, _value_rx
    strong = [(raw, c, fam, lbl) for raw, c, fam, lbl in nums if _sig_digits(raw) >= 4 or (fam and _sig_digits(raw) >= 3)]
    if not strong:
        return ""
    stems = _sig_words(claim)
    if len(stems) < 2:
        return ""
    # Круг 2 (R3-11): сбойный ответ повторяет одну ссылку сотни раз — поиск по всей базе один раз на (страницы, числа, слова)
    memo = rec.setdefault("_pref_else", {})
    mkey = (tuple(files), tuple(sorted(near)), tuple((x[1], x[3]) for x in strong[:3]), tuple(sorted(stems)))
    if mkey in memo:
        return memo[mkey]
    if len(memo) > 2000:
        memo.clear()
    pages = rec.get("pages") or {}
    keys = [k for k in pages if isinstance(k[1], int) and not (k[0] in files and k[1] in near)]
    anchor = min(near) + 1 if near else 0
    keys.sort(key=lambda k: (k[0] not in files, abs(k[1] - anchor) if k[0] in files else 0, k[0], k[1]))
    where = ""
    for raw, c, _fam, lbl in strong[:3]:
        rx = _value_rx(c, "")
        probe = c.split(".")[0][-3:]                      # быстрый отбор страниц: последние цифры целой части
        for f, p in keys:
            t = _pref_page_text(rec, f, p)
            if probe not in t:
                continue
            for m in rx.finditer(t):
                if len(stems & _sig_words(t[max(0, m.start() - 200): m.end() + 200])) >= 2:
                    tok = volume_token(f)
                    where = f"{lbl} — {'том ' + tok if tok else f}, стр. {p}"
                    break
            if where:
                break
        if where:
            break
    memo[mkey] = where
    return where


def page_refs_unconfirmed(project: str | None, a: dict, trace: list | None = None) -> list[dict]:
    """Ссылки ИИ «том X, стр. N» в текстах ответа, которые страница (±1) не подтверждает (см. выше):
    [{vol, pages, field, ref — ссылка как в тексте, after — текст за ней (для места пометки), nums — значения, которых нет
    ни на одной странице ссылок предложения, where — где значение стоит на самом деле или «»}]. Нет проекта / кэша
    страниц — []. trace — журнал для проверки: по записи на каждую ссылку {field, vol, pages, clause, nums, found, status}."""
    if not project:
        return []
    rec = _project_corpus(project)
    if rec.get("corpus_error"):
        raise RuntimeError(f"Не удалось прочитать индекс BM25 ({rec['corpus_error']})")
    pages = rec.get("pages") or {}
    if not pages:
        return []
    from bisect import bisect_right
    from .section_gen import _Ctx, _DERIVED_RX, _GNUM_T, _GUNIT_RX, _gcanon, _gmask, _norm_chars, _sig_digits
    vf = rec.get("_pref_files")
    if vf is None:
        vf = {}
        for f in sorted({k[0] for k in pages}):
            t = volume_token(f)
            if t:
                vf.setdefault(t, []).append(f)
        rec["_pref_files"] = vf
    ctxs = rec.setdefault("_pref_pctx", {})
    on_memo: dict[tuple, bool] = {}
    ph_memo: dict[tuple, bool] = {}
    out: list[dict] = []
    seen: set[tuple] = set()

    def note(it, status, nums=(), found=()):
        if trace is not None:
            trace.append({"field": it["field"], "vol": it["vol"], "pages": it["pages"], "clause": it["clause"].strip(),
                          "nums": [x[3] for x in nums], "found": list(found), "status": status})

    def page_ctx(it):
        """(ключ, [текст страниц ±1, числа страниц | None — страниц нет в базе, текст без пробелов | None])."""
        key = (tuple(it["files"]), tuple(sorted(it["near"])), tuple(it["pages"]))
        if key not in ctxs:
            if len(ctxs) > 400:
                ctxs.clear()
            parts = [_pref_page_text(rec, f, q) for f in it["files"] for q in sorted(it["near"])]
            parts += _pref_table_rows(rec, it["files"], it["pages"], it["near"])
            txt = " … ".join(parts)
            # Нормализуем именно разрыв дроби («63,⏎08»), без склейки целых соседних ячеек.
            txt = re.sub(r"(?<!\d)(?<!\d[,.])(\d+)\s{0,3}([,.])\s{0,3}(\d{1,3})(?!\d|[,.]\d)", r"\1\2\3", txt)
            txt = re.sub(r"(?<=[а-я³3.])\s{0,2}/\s{0,2}(?=[а-я])", "/", txt, flags=re.I)
            ctx = _Ctx(txt) if len(txt.strip()) >= _PREF_MIN_PAGE_TEXT else None
            ctxs[key] = (txt, ctx, {c for c, _ in ctx.pairs} if ctx else set())
        return key, ctxs[key]

    def on(key, pc, x) -> bool:
        """Если у значения есть единица, подтвердить его может только та же размерность.
        Для плоского текста таблиц без единиц у отдельных ячеек остаётся проверка самого числа."""
        raw_n, c, fam, _lbl = x
        mk = (key, raw_n, fam)
        if mk not in on_memo:
            _txt, ctx, with_units = pc
            if ctx is None:
                ok = False
            elif not fam:
                ok = c in ctx.nums or ctx._rounded(c, None)
            else:
                ok = ((c, fam) in ctx.pairs or ctx.converted(c, fam)
                      or (c in ctx.nums and c not in with_units)
                      or (ctx._rounded(c, None) and any(f == fam and rounds_to(c, v) for v, f in ctx.pairs)))
            on_memo[mk] = ok
        return on_memo[mk]
    for field, text in _fvol_texts(a):
        if reviewed_field(a, field) or not re.search(r"стр|с\.", text, re.I):
            continue
        for line in text.split("\n"):
            if not _PREF_RX.search(line):
                continue
            for sent in _pref_sents(line):                # круг 3: «…63,08 т. Места…» — два предложения
                items: list[dict] = []                    # ссылки предложения
                for clause in sent.split(";"):
                    refs = _pref_find(clause)
                    if not refs:
                        continue
                    cn = _norm_chars(clause)
                    refs_n = _pref_find(cn)
                    aligned = len(refs_n) == len(refs)
                    claim = cn
                    for rm in reversed(refs_n):           # ссылки — пробелами той же длины: места чисел сохраняются
                        s0, e0 = _pref_span(cn, rm)
                        claim = claim[:s0] + " " * (e0 - s0) + claim[e0:]
                    derived = bool(_DERIVED_RX.search(claim))
                    cm = _gmask(claim)
                    k = len(refs)
                    # числа части предложения по отрезкам: 0 — до первой ссылки, i — между ссылками i-1 и i, k — за
                    # последней; в отрезке — каждое число (None — непроверяемое: одна значащая цифра, год)
                    segs: list[list] = [[] for _ in range(k + 1)]
                    bounds = [rm.start() for rm in refs_n] if aligned else []
                    for nm in _GNUM_T.finditer(cm):
                        raw = nm.group(0)
                        c = _gcanon(raw)
                        chk = None
                        if _sig_digits(raw) >= 2:
                            um = _GUNIT_RX.match(cm[nm.end(): nm.end() + 16])
                            fam = um.lastgroup if um else None
                            if fam or (_sig_digits(raw) >= 3 and not re.fullmatch(r"(?:19|20)\d{2}", c)):
                                chk = (raw, c, fam, (raw + (" " + um.group(0).strip() if um else "")).strip())
                        if aligned:
                            segs[bisect_right(bounds, nm.start())].append(chk)
                    # числа стоят ЗА ссылками: до первой ссылки чисел нет, за последней — есть (R3-04)
                    after_style = aligned and not segs[0] and bool(segs[k])
                    part: list[dict] = []
                    for ri, m in enumerate(refs):
                        ps = _pref_pages(m.group("pg"), m.group("tail"))
                        files = vf.get(m.group("vol")) or []
                        skip = "" if aligned else "не проверяется: запись ссылок в предложении неоднозначна"
                        # Круг 3 (допроверка R_A, п. 2): имя файла названо с началом («…ТКР.АД_том 3.1.2.pdf») — сверяется
                        # файл базы с таким именем; файла с таким именем в базе нет («Справка БТИ_том 6.1.pdf») — с томом
                        # 6.1 базы ссылка не сверяется (и числа соседних ссылок её страницами не подтверждаются)
                        named = _pref_named(clause, m, files) if files else None
                        if named is not None and not named:
                            skip, files = skip or "не проверяется: файла с таким именем в базе нет", []
                        elif named:
                            files = named
                        elif m.group("ext") and len(files) > 1:   # имя файла без начала, но целиком — тот самый файл
                            files = [f for f in files if clause[:m.end("ext")].endswith(f)] or files
                        part.append({"field": field, "m": m, "clause": clause, "claim": claim, "derived": derived,
                                     "vol": m.group("vol"), "pages": ps, "files": files,
                                     "near": {q for p in ps for q in (p - 1, p, p + 1) if q > 0},
                                     "own": [], "extra": [], "group": [], "skip": skip})
                    # ссылки подряд («том 6.2 (стр. 81-82) и том 6.3 (стр. 79)», «…стр. 80, том 6.2, стр. 76») — группа с
                    # общими числами: между ними нет ни чисел, ни слов длиннее трёх букв (кроме «также»)
                    gi = 0
                    while aligned and gi < k:
                        gj = gi
                        while gj + 1 < k and not segs[gj + 1] and \
                                _pref_glued(cn[refs_n[gj].end(): _pref_span(cn, refs_n[gj + 1])[0]]):
                            gj += 1
                        group = part[gi: gj + 1]
                        if after_style:                   # «По тому 6.1 (стр. 80) … 63,08 т, по тому 6.2 (стр. 76) — 53,29 т»
                            cand, extra = segs[gj + 1], []
                        elif segs[gi]:                    # «63,08 т (том 6.1, стр. 80) и 53,29 т (том 6.2, стр. 76)»
                            cand = segs[gi]               # числа за последней ссылкой её подтвердят, но не опровергнут
                            extra = [x for x in segs[k] if x] if gj == k - 1 else []
                        else:                             # своих чисел нет; за последней ссылкой — ничьи: её
                            cand, extra = (segs[k] if gj == k - 1 else []), []
                        for it in group:
                            it["own"], it["extra"], it["group"] = [x for x in cand if x], extra, group
                        gi = gj + 1
                    items += part
                for idx, it in enumerate(items):
                    m, nums = it["m"], it["own"]
                    if it["skip"]:
                        note(it, it["skip"])
                        continue
                    if not nums:
                        note(it, "не проверяется: при ссылке нет чисел (с единицей или от 3 значащих цифр)")
                        continue
                    if it["derived"]:                     # оценка / сумма — числа на странице дословно не будет
                        note(it, "не проверяется: оценка или сумма («около», «всего», «итого»)", nums)
                        continue
                    key, pc = page_ctx(it)
                    if pc[1] is None:                     # страницы нет в базе — проверить нечем
                        note(it, "не проверяется: страницы нет в базе (том не в проекте / скан)", nums)
                        continue
                    found = list(dict.fromkeys(x[3] for x in nums if on(key, pc, x)))
                    missing = [x for x in nums if not on(key, pc, x)]
                    # В цепочке совместных ссылок числа ещё не распределены по томам.
                    # Ссылка посреди предложения может относиться только к данным после неё.
                    suffix = [x[3] for x in it["extra"] if on(key, pc, x)]
                    if not missing or (found and len(it["group"]) > 1) or (not found and suffix):
                        note(it, "подтверждена: значение в источнике", nums, found or suffix)
                        continue
                    # R3-04: «не найдено» — только число, которого нет на страницах НИ ОДНОЙ ссылки предложения (ближайшие
                    # по тексту ссылки — первыми; не больше _PREF_OTHERS_MAX разных страниц)
                    others: dict[tuple, list] = {}
                    for d in range(1, min(len(items), 4 * _PREF_OTHERS_MAX) + 1):
                        for j in (idx - d, idx + d):
                            if 0 <= j < len(items) and len(others) < _PREF_OTHERS_MAX:
                                k2, pc2 = page_ctx(items[j])
                                if k2 != key and pc2[1] is not None:
                                    others.setdefault(k2, pc2)
                    rest = [x for x in missing if not any(on(k2, pc2, x) for k2, pc2 in others.items())]
                    if not rest:
                        note(it, "не помечена: числа стоят на страницах других ссылок предложения", nums)
                        continue
                    if len(it["group"]) > 1 and (len(it["group"]) > _PREF_OTHERS_MAX or
                                                 any(page_ctx(o)[1][1] is None for o in it["group"])):
                        note(it, "не помечена: числа общие для нескольких ссылок, страниц одной из них нет в базе", nums)
                        continue
                    where = _pref_elsewhere(rec, it["files"], it["near"], rest, it["claim"])
                    if not where and (key, it["claim"]) not in ph_memo:
                        ph_memo[(key, it["claim"])] = _pref_phrase_on(it["claim"], pc[0])
                    unit_conflict = any(fam and c in pc[2] for _raw, c, fam, _label in rest)
                    if not where and not found and not unit_conflict and ph_memo[(key, it["claim"])]:
                        note(it, "не помечена: чисел на странице ±1 нет, но фраза предложения на ней есть", nums)
                        continue                          # страница та: фраза предложения на ней есть
                    note(it, "ПОМЕЧЕНА" + (f": {where}" if where else ""), rest)
                    ref = m.group(0).strip()
                    k3 = (it["field"], it["vol"], tuple(it["pages"]), ref)
                    if k3 in seen:
                        continue
                    seen.add(k3)
                    out.append({"vol": it["vol"], "pages": it["pages"], "field": it["field"], "ref": ref,
                                "after": it["clause"][m.end(): m.end() + 30],
                                "nums": list(dict.fromkeys(x[3] for x in rest))[:6], "where": where})
    return out


def page_ref_label(r: dict) -> str:
    return f"том {r.get('vol')}, стр. {_pref_pages_txt(r.get('pages') or [])}"


def page_ref_brief(r: dict) -> str:
    """Коротко, для строки состояния (R3-10: и там названо, что не найдено): «том 6.2, стр. 81–82 (нет значений 63,08 т,
    70,08 м³)»; запись без чисел — «том 6.2, стр. 81–82»."""
    vals = _pref_values(r)
    if not vals:
        return page_ref_label(r)
    return f"{page_ref_label(r)} (нет {'значения ' + vals[0] if len(vals) == 1 else 'значений ' + ', '.join(vals)})"


def _pref_values(r: dict, limit: int = 3) -> list[str]:
    """Значения записи, которых на странице нет (без скобок — пометка сама в квадратных скобках)."""
    vals = [re.sub(r"[\[\]\n]", " ", str(x)).strip() for x in (r.get("nums") or [])]
    return [v for v in dict.fromkeys(vals) if v][:limit]


def page_ref_mark(r: dict) -> str:
    """Пометка у ссылки в тексте — называет, что не найдено (R3-10): «[⚠ значение 63,08 т на стр. 81–82 тома 6.2 не
    найдено — сверить]», «[⚠ значения 63,08 т, 70,08 м³ на стр. 81–82 тома 6.2 не найдены — сверить]»."""
    where = f"на стр. {_pref_pages_txt(r.get('pages') or [])} тома {r.get('vol')}"
    vals = _pref_values(r)
    if not vals:
        return f"[⚠ {where} не найдено — сверить]"
    if len(vals) == 1:
        return f"[⚠ значение {vals[0]} {where} не найдено — сверить]"
    return f"[⚠ значения {', '.join(vals)} {where} не найдены — сверить]"


def page_refs_text(a: dict, recs: list[dict] | None = None) -> str:
    """Причина одной строкой (карточка, ручная строка): какие ссылки на страницы не подтверждены и почему."""
    recs = recs if recs is not None else [r for r in (a.get(PAGE_REF_FIELD) or []) if isinstance(r, dict)]
    if not recs:
        return ""
    parts = []
    for r in recs:
        vals = _pref_values(r, 6)
        what = ("значения " + vals[0] if len(vals) == 1 else "значений " + ", ".join(vals)) if vals else "чисел предложения"
        s = f"{page_ref_label(r)} — {what} на этих страницах (и соседних) нет"
        if r.get("where"):
            s += f"; по базе {r['where']}"
        if s not in parts:
            parts.append(s)
    return "ссылка на страницу не подтверждена: " + "; ".join(parts)


def page_refs_in_shall(a: dict, shall: str, tok: str = "") -> list[dict]:
    """Неподтверждённые ссылки на страницы, стоящие в этом «стало» (правка в том tok)."""
    fields = {"edit_shall", f"volume_edits.{tok}.edit_shall"}
    return [r for r in (a.get(PAGE_REF_FIELD) or []) if isinstance(r, dict) and r.get("field") in fields
            and str(r.get("ref") or "") and str(r["ref"]) in (shall or "")]


# ───────────── v0.63 (линза C, замечание итоговой проверки): «было» без чужих строк по краям ─────────────
# _best_window берёт фрагмент «по предложениям», а предложение кончается только на «. », «; », «: ». В строках таблицы
# (ячейка — строка, знаков препинания нет) «предложение» тянулось от последней точки выше до первой точки ниже: «было»
# из двух ячеек после проверки становилось восемью строками — «и дата» (обрывок штампа «Подп. и дата»), подпись
# таблицы, вся шапка, обе ячейки и соседняя третья. Такое «было» показывалось пользователю и шло в план правок: замена
# по нему затёрла бы подпись и шапку таблицы (её останавливали только сторожа записи тома). Теперь крайние строки
# фрагмента, в которых нет ни слова цитаты, отбрасываются — но только по «жёсткому» переводу строки (_hard_break):
# длинная строка сплошного текста продолжается на следующей, и такое предложение остаётся целым, как раньше.
WINDOW_WRAP_LINE = 60          # строка не короче — обычная строка сплошного текста (перенос по ширине страницы)


_WINDOW_HYPHEN_END_RX = re.compile(r"[А-Яа-яЁёA-Za-z]-$")
_WINDOW_NUMBER_LINE_RX = re.compile(r"[\d\s.,%+\-–—]*\d[\d\s.,%+\-–—]*")


def _hard_break(prev_line: str, next_line: str = "") -> bool:
    """Перевод строки между prev_line и next_line — граница (конец фразы / ячейки), а не перенос по ширине страницы.
    Не граница (круг 2, R63C-03): длинная строка сплошного текста; перенос слова («павиль-» / «онов»); строка,
    продолженная со строчной буквы («Проектом предусмотрено» / «устройство …», «Демонтаж ж/б» / «плит крыши»).
    Строка из одного числа — ячейка таблицы: после неё граница всегда («6,418564188» / «в том числе твердых : 5»)."""
    s = (prev_line or "").strip()
    if not s or s[-1] in ".!?;:":
        return True
    if len(s) >= WINDOW_WRAP_LINE:
        return False
    if _WINDOW_HYPHEN_END_RX.search(s[-3:]):
        return False
    if _WINDOW_NUMBER_LINE_RX.fullmatch(s):
        return True
    nx = (next_line or "").lstrip()
    return not (nx[:1].isalpha() and nx[:1].islower())


def _trim_outer_lines(win: str, gw: set) -> str:
    """Фрагмент-цитата без крайних строк, в которых нет слов цитаты (см. комментарий выше). gw — тройки слов цитаты."""
    lines = win.split("\n")
    n = len(lines)
    if n < 2 or not gw:
        return win

    def cov(lo: int, hi: int) -> int:
        return len(gw & _grams(normalize("\n".join(lines[lo:hi]))))

    full = cov(0, n)
    if not full:
        return win
    # границы, по которым фрагмент можно начать / закончить: «жёсткий» перевод строки перед строкой k (круг 2,
    # R63C-03: начало и конец — на любой жёсткой границе, а не только после череды коротких строк: иначе фрагмент
    # начинался с половины слова «онов (…» или терял начало предложения из конца предыдущей строки)
    hard = [False] + [_hard_break(lines[k - 1], lines[k]) for k in range(1, n)]
    starts = [0] + [k for k in range(1, n) if hard[k]]
    # самое позднее начало, при котором покрытие цитаты не падает (покрытие по сдвигу не растёт — деление пополам)
    a, b = 0, len(starts) - 1
    while a < b:
        m = (a + b + 1) // 2
        if cov(starts[m], n) == full:
            a = m
        else:
            b = m - 1
    lo = starts[a]
    ends = [k for k in range(lo + 1, n) if hard[k]] + [n]
    a, b = 0, len(ends) - 1
    while a < b:
        m = (a + b) // 2
        if cov(lo, ends[m]) == full:
            b = m
        else:
            a = m + 1
    hi = ends[a]
    if (lo, hi) == (0, n) or cov(lo, hi) != full:
        return win
    return "\n".join(lines[lo:hi]).strip()
