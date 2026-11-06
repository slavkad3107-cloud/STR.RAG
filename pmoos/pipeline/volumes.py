# -*- coding: utf-8 -*-
"""Тома и пусковые комплексы (v0.55 «Опочка», 15.09.2026).

Итог проверки на ОПОЧКЕ (тестировщик по 75 замечаниям): программа путала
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
from pathlib import Path

VOL_RX = re.compile(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)", re.I)
_ROMAN = {"I": "1", "II": "2", "III": "3", "IV": "4", "V": "5"}


def volume_token(name: str) -> str:
    """«Раздел ПД №6_ООС_том 6.1.pdf» → '6.1'; «Том 5.1.1.1_717-…-ПОС1.pdf» → '5.1.1.1'."""
    stem = Path(str(name)).stem
    m = VOL_RX.search(stem)
    if m:
        return m.group(1)
    m = re.search(r"(?<![\d.])(\d{1,2}\.\d+(?:\.\d+)*)(?![\d.])", stem)
    return m.group(1) if m else ""


def pk_of(token: str) -> str | None:
    """Индекс пускового комплекса — последняя компонента номера тома
    (только для многокомпонентных номеров; '10.1' → '1', '6' → None)."""
    if not token or "." not in token:
        return None
    return token.split(".")[-1]


def _state_files(project: str) -> dict[str, dict]:
    from ..paths import project_paths
    p = project_paths(project)["index_state"]
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("files") or {}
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
    out: dict[str, str] = {}
    for rel, fi in _state_files(project).items():
        name = Path(rel).name
        sec = (fi or {}).get("section", "")
        if sec == target or (target == "OOS" and re.search(r"оос|пмоос|мооос", name, re.I)):
            tok = volume_token(name)
            if tok:
                out[tok] = name
    return dict(sorted(out.items()))


def target_volumes(remark_text: str, oos_map: dict[str, str]) -> list[str]:
    """Тома ООС, к которым относится замечание. Названы явно — только они;
    иначе (общее по разделу) — все тома."""
    if not oos_map:
        return []
    text = remark_text or ""
    found = [t for t in re.findall(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)", text, re.I) if t in oos_map]
    # «I пусковой комплекс» → том с ПК 1
    for rom, num in _ROMAN.items():
        if re.search(rf"\b{rom}\s+пусков", text):
            for t in oos_map:
                if pk_of(t) == num and t not in found:
                    found.append(t)
    if found:
        return list(dict.fromkeys(found))
    return list(oos_map)


def ref_volumes(remark_text: str, oos_map: dict[str, str]) -> list[str]:
    """Смежные тома, названные в замечании/основании (не тома ООС)."""
    toks = re.findall(r"том[аеу]?\s*№?\s*(\d+(?:\.\d+)+)", remark_text or "", re.I)
    return list(dict.fromkeys(t for t in toks if t not in oos_map))


def pk_filter(hits: list[dict], pk: str | None, oos_files: set[str] | None = None) -> list[dict]:
    """Фрагменты ЧУЖОГО пускового комплекса: из томов ООС — убрать совсем,
    из смежных разделов — в конец списка (штраф). Без ПК — как есть."""
    if not pk:
        return list(hits)
    oos_files = oos_files or set()
    keep, tail = [], []
    for h in hits:
        f = (h.get("payload") or {}).get("file", "")
        hp = pk_of(volume_token(f))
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


def _best_window(was_n: str, text: str) -> str:
    """Дословный фрагмент текста (по предложениям), покрывающий цитату."""
    sents = re.split(r"(?<=[.;:])\s+", text)
    gw = _grams(was_n)
    best, best_cov = "", 0.0
    for i in range(len(sents)):
        for j in range(i, min(len(sents), i + 3)):
            win = " ".join(sents[i:j + 1])
            cov = len(gw & _grams(normalize(win))) / max(1, len(gw))
            if cov > best_cov or (cov == best_cov and best and len(win) < len(best)):
                best, best_cov = win, cov
            if cov >= 0.999:
                break
    return best.strip()


def verify_was(was: str, hits: list[dict], threshold: float = 0.85) -> dict:
    """Проверить, что «было» действительно есть во фрагментах тома-адресата.
    Возвращает {verified, score, file, loc, quote} — quote = дословный фрагмент
    тома (им и надо заменить «было», если ИИ переставил слова)."""
    was_n = normalize(was)
    if len(was_n) < 12:
        return {"verified": False, "score": 0.0, "file": "", "loc": "", "quote": ""}
    gw = _grams(was_n)
    best = {"verified": False, "score": 0.0, "file": "", "loc": "", "quote": ""}
    for h in hits:
        text = h.get("text") or (h.get("payload") or {}).get("text") or ""
        tn = normalize(text)
        if not tn:
            continue
        if was_n in tn:
            score = 1.0
        else:
            score = len(gw & _grams(tn)) / max(1, len(gw))
        if score > best["score"]:
            pl = h.get("payload") or {}
            best = {"verified": score >= threshold, "score": round(score, 2),
                    "file": pl.get("file", ""), "loc": pl.get("loc", ""),
                    "quote": _best_window(was_n, text) if score >= threshold else ""}
        if score >= 0.999:
            break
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
        from ..output.docx_writer import _all_paragraphs
    except Exception:  # noqa: BLE001
        return out
    for f in sorted(cdir.glob("*.docx")):
        tok = volume_token(f.name)
        if not tok:
            continue
        try:
            mt = f.stat().st_mtime
            hit = _VOL_TEXTS.get(str(f))
            if hit and hit[0] == mt:                 # кэш: перепроверка после каждой ручной правки
                out[tok] = hit[1]
                continue
            d = Document(str(f))
            out[tok] = "\n".join(p.text for p in _all_paragraphs(d))
            _VOL_TEXTS[str(f)] = (mt, out[tok])
        except Exception:  # noqa: BLE001
            continue
    return out


_VOL_TEXTS: dict[str, tuple[float, str]] = {}


def _sliced(text: str, size: int = 4000, step: int = 3000) -> list[dict]:
    """Текст тома окнами (как фрагменты) для verify_was."""
    return [{"text": text[i:i + size], "payload": {}} for i in range(0, max(1, len(text)), step)]


def reverify_answers(project: str, answers: list[dict] | None = None) -> dict:
    """ПОВТОРНАЯ ПРОВЕРКА «БЫЛО» по полному тексту томов (после загрузки томов во
    ВЫГРУЗКУ или после ответов): непроверенные цитаты, которые есть в томе,
    становятся подтверждёнными (с дословной подстановкой). Возвращает сводку;
    при answers=None читает и сохраняет answers.json."""
    from .block1_answers import load_answers, _save
    own = answers is None
    data = load_answers(project) if own else {"answers": answers}
    texts = volume_texts(project)
    if not texts:
        return {"checked": 0, "verified": 0, "note": "тома в corr_sources не загружены"}
    windows = {tok: _sliced(t) for tok, t in texts.items()}
    checked = verified = 0

    def _check(was: str, toks: list[str]) -> dict | None:
        best = None
        for tok in toks or list(windows):
            if tok not in windows:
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
                if r["verified"] and r["quote"]:
                    found.append({"volume": tok, "score": r["score"], "quote": r["quote"][:500]})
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
    for a in data.get("answers", []):
        toks = list(a.get("target_volumes") or [])
        if not a.get("was_verified"):
            was = (a.get("edit_was") or a.get("edit_was_unverified") or "").strip()
            if was:
                checked += 1
                r = _check(was, toks)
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
                    verified += 1
                else:
                    a["edit_was_candidates"] = _candidates(was, toks)
        for tok, ed in (a.get("volume_edits") or {}).items():
            if not isinstance(ed, dict) or ed.get("was_verified"):
                continue
            was = (ed.get("edit_was") or ed.get("edit_was_unverified") or "").strip()
            if was:
                checked += 1
                r = _check(was, [tok])
                if r:
                    ed["edit_was"] = r["quote"] or was
                    ed["was_verified"] = True
                    ed["edit_was_unverified"] = ""
                    verified += 1
    reflagged = _reflag(project, data.get("answers", []), texts)
    if own and (verified or reflagged["changed"]):
        _save(project, data)
    return {"checked": checked, "verified": verified, "volumes": sorted(texts),
            "reflagged": reflagged["changed"], "numbers_cleared": reflagged["cleared"],
            "numbers_added": reflagged["added"], "no_change": reflagged["no_change"]}


def _num_head(label: str) -> str:
    m = _NUM_TOK_RX.search(label or "")
    return re.sub(r"\s", "", m.group(0)).replace(",", ".") if m else (label or "")


_VOL_KEYS: dict[tuple[str, int], str] = {}
_PROJECT_KEYS: dict[str, tuple[float, dict]] = {}


def tok_norm(t: str) -> str:
    """Текст как последовательность слов через один пробел, с пробелами по краям: строчные,
    ё→е, всё, кроме букв и цифр, — пробел. «Подстрока с пробелами по краям» = совпадение
    по границам слов: «ст. 87» → « ст 87 » не находится внутри «ГОСТ 8736-2014»."""
    t = (t or "").lower().replace("ё", "е")
    t = re.sub(r"[^0-9a-zа-я]+", " ", t)
    return " " + t.strip() + " "


def _project_corpus(project: str) -> dict:
    """Текст проекта БЕЗ томов самого раздела (ООС) из кэша поиска bm25_corpus.pkl (база не
    открывается): ключ без пробелов, слова по границам и (лениво) числа с единицами."""
    from ..paths import project_paths
    from ..output.docx_writer import _alnum_key, decode_garbled
    fp = project_paths(project)["root"] / "bm25_corpus.pkl"
    try:
        mt = fp.stat().st_mtime
    except OSError:
        return {"key": "", "tokens": "", "text": ""}
    hit = _PROJECT_KEYS.get(project)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        import pickle
        with fp.open("rb") as f:
            data = pickle.load(f)
        # тома самого раздела (неисправленные ООС) — НЕ источник подтверждения: в них могут
        # быть те же ошибки, что и в «стало» (аудит Opus 25.09: «ст. 87» подтверждалась томом)
        oos_files = set(oos_volumes(project, "OOS").values())
        texts_ = [t for t, pl in zip(data.get("texts") or [], data.get("payloads") or [])
                  if (pl or {}).get("file") not in oos_files]
        text = decode_garbled(" ".join(texts_))
        rec = {"key": _alnum_key(text), "tokens": tok_norm(text), "text": text}
    except Exception:  # noqa: BLE001
        rec = {"key": "", "tokens": "", "text": ""}
    _PROJECT_KEYS.clear()
    _PROJECT_KEYS[project] = (mt, rec)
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
    k = (tok, len(texts.get(tok, "")))
    if k not in _VOL_KEYS:
        _VOL_KEYS.clear()
        _VOL_KEYS[k] = _alnum_key(texts.get(tok, ""))
    return _VOL_KEYS[k]


_VOL_NUM_IDX: dict[tuple[str, int], dict[str, list[tuple[int, str]]]] = {}


def _vol_num_index(tok: str, text: str) -> dict[str, list[tuple[int, str]]]:
    """Числа тома: канон → [(позиция, семейство единицы)], кэш на процесс."""
    k = (tok, len(text or ""))
    if k not in _VOL_NUM_IDX:
        if len(_VOL_NUM_IDX) > 8:
            _VOL_NUM_IDX.clear()
        idx: dict[str, list[tuple[int, str]]] = {}
        for m in _NUM_TOK_RX.finditer(text or ""):
            t = re.sub(r"\s", "", m.group(0)).replace(",", ".")
            c = t.rstrip("0").rstrip(".") if "." in t else t
            um = _UNIT_AFTER_RX.match(text[m.end(): m.end() + 14])
            idx.setdefault(c, []).append((m.start(), (um.lastgroup or "") if um else ""))
        _VOL_NUM_IDX[k] = idx
    return _VOL_NUM_IDX[k]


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


def _claims_done_without_edit(a: dict) -> bool:
    """«Стало» совпало с томом (no_change / already_in_volume), а ответ или correction заявляет
    «уточнено/внесено» — пометить «ПРАВКА НЕ ЗАВЕРШЕНА» (приёмка Т7, №7: no_change=True, но
    «уточнены категория и ВРИ», а answer_overclaims=False — флаг ставился до перепроверки)."""
    if a.get("answer_overclaims") or not (a.get("no_change") or a.get("already_in_volume")):
        return False
    try:
        from .block1_answers import _DONE_RX
    except Exception:  # noqa: BLE001
        return False
    ans = a.get("answer") or ""
    if not (_DONE_RX.search(ans.replace("ё", "е")) or _DONE_RX.search((a.get("correction") or "").replace("ё", "е"))):
        return False
    a["answer_overclaims"] = True
    if not ans.startswith("ПРАВКА НЕ ЗАВЕРШЕНА"):
        a["answer"] = ("ПРАВКА НЕ ЗАВЕРШЕНА — «стало» совпадает с текстом тома: изменение не составлено, "
                       "правку подготовить вручную или обосновать, что она не требуется.\nЧерновик ответа: " + ans)
    if a.get("confidence") != "low":
        a["confidence"] = "low"
    return True


def _is_oos_source(x: dict, oos_files: set[str]) -> bool:
    """Фрагмент из тома самого раздела ООС (ТОМ-АДРЕСАТ или «ПО ТЕМЕ» из его приложений)."""
    return (str(x.get("tag") or "").startswith("ТОМ-АДРЕСАТ") or str(x.get("section") or "") == "OOS"
            or str(x.get("file") or "") in oos_files)


def _reflag(project: str, answers: list[dict], texts: dict[str, str]) -> dict:
    """ПЕРЕПРОВЕРКА ФЛАГОВ готовых ответов без ИИ (раунд 4, тестировщик №4): числа
    «стало» сверяются с ПОЛНЫМ текстом тома-адресата + фрагментами-источниками +
    замечанием. Ложные тревоги (даты, ФККО, шифры, число есть в томе) снимаются,
    пропущенные выдумки «число + единица» добавляются; «стало» ≈ «было» → no_change."""
    try:
        from ..output.docx_writer import _same_text
    except Exception:  # noqa: BLE001
        _same_text = lambda a, b: False      # noqa: E731
    try:
        passport_txt = passport_text(project, oos_volumes(project, "OOS"))
    except Exception:  # noqa: BLE001
        passport_txt = ""
    try:
        oos_files = set(oos_volumes(project, "OOS").values())
    except Exception:  # noqa: BLE001
        oos_files = set()
    vol_tok_cache: dict[str, str] = {}
    changed = cleared = added = nochange = 0
    for a in answers:
        shall = (a.get("edit_shall") or "").strip()
        if not shall:
            continue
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
        ext_sources = [x for x in (a.get("sources") or []) + (a.get("retrieved_sources") or [])
                       if not _is_oos_source(x, oos_files)]
        ctx = "\n".join(near_parts) + "\n" + (a.get("remark") or "") + "\n" + passport_txt + "\n" + \
            "\n".join(str(x.get("snippet") or "") for x in ext_sources)
        old = list(a.get("unsupported_numbers") or [])
        new = unsupported_numbers(shall, ctx, project=project)
        if new:
            # приёмка, рек. 7: 78 % флагов были ложными — число есть в томе, но дальше 1500
            # знаков. Окрестность обязательна только когда «стало» МЕНЯЕТ число из «было»
            # (в «было» есть значение той же единицы); иначе том-адресат подтверждает число,
            # но только ХАРАКТЕРНОЕ (≥ 4 значащих цифр): «0,2 м» или «5 м/с» в длинном томе
            # найдутся всегда (приёмка Т7: «20 °C», «5 м/с», «0,2 м» не ловились)
            _, was_pairs = _num_unit_pairs(a.get("edit_was") or "")
            was_fams = {f for _, f in was_pairs}
            whole_nums, whole_pairs = _num_unit_pairs("\n".join(texts[t] for t in toks))
            kept = []
            for label in new:
                head = _num_head(label)
                canon = head.rstrip("0").rstrip(".") if "." in head else head
                _nm = _NUM_TOK_RX.match(label)
                um = _UNIT_AFTER_RX.match(label[_nm.end():]) if _nm else None
                fam = (um.lastgroup or "") if um else ""
                if fam and fam in was_fams:
                    kept.append(label)                      # меняет значение из «было» — строго
                elif (fam and specific_number(canon) and (canon, fam) in whole_pairs) or (not fam and canon in whole_nums):
                    continue                                # есть в томе — не выдумка (с единицей — только характерное)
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
            _t = (a.get(_k) or "").strip()
            if _t:
                _u = unsupported_numbers(_t, ctx, project=project)
                if _u:
                    _side[_k] = _u
        if _side != (a.get("unsupported_numbers_side") or {}):
            a["unsupported_numbers_side"] = _side
            changed += 1
        # РАСЧЁТНЫЕ ЧИСЛА (узел 4) перепроверкой не снимаются: в расчётном ответе любое число
        # с единицей — догадка ИИ до расчёта (ревью кода Т7, дефект 4: _reflag стирал метку
        # «(расчётное значение без расчёта)» у 8 из 9 ответов и снимал запрет внесения)
        for x in a.get("calc_numbers") or []:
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
        nc = bool((a.get("edit_was") or "").strip()) and _same_text(shall, a.get("edit_was") or "")
        if nc and not a.get("no_change"):
            a["no_change"] = True
            nochange += 1
            changed += 1
        if _claims_done_without_edit(a):
            changed += 1
        # показатели чужого пускового комплекса (приёмка, рек. 6) — без ИИ, по паспорту ПК
        try:
            pp_all = passport(project)
            tvs = list(a.get("target_volumes") or [])
            fp: list[str] = []
            if len(tvs) == 1:
                fp = foreign_pk_values(shall, pk_of(tvs[0]), pp_all)
            for tok, ed in (a.get("volume_edits") or {}).items():
                if isinstance(ed, dict):
                    fp += [f"том {tok}: {x}" for x in foreign_pk_values(ed.get("edit_shall") or "", pk_of(tok), pp_all)]
            if fp != list(a.get("foreign_pk_values") or []):
                a["foreign_pk_values"] = fp
                changed += 1
                if fp and a.get("confidence") != "low":
                    a["confidence"] = "low"
        except Exception:  # noqa: BLE001 — проверка вторична
            pass
        # НЕЧИСЛОВЫЕ ВЫДУМКИ (приёмка: «Полигон № 12», ФГАУ «Рыболовство», ПП № 881 с выдуманным
        # названием — детектор чисел их не видит): нормативы, статьи, названия документов и
        # организации из «стало» и текста ответа, которых нет в замечании, источниках и томе
        try:
            from ..output.docx_writer import _novel_entities, _alnum_key
            # основа подтверждения: замечание, «было», источники ответа (кроме фрагментов тома-адресата)
            # и остальная база проекта (pkey, без ООС). Сам том ООС — НЕ источник (ревью Opus 27.09:
            # «ст. 87» из неисправленного тома снова проходила)
            basis = (a.get("remark") or "") + " " + (a.get("edit_was") or "") + " " + \
                " ".join(str(ed.get("edit_was") or "") for ed in (a.get("volume_edits") or {}).values()
                         if isinstance(ed, dict)) + " " + \
                " ".join(str(x.get("snippet") or "") for x in ext_sources)
            pkey = project_text_key(project)
            ptok = project_text_tokens(project)
            vols_known = project_volume_tokens(project)
            vtoks = " ".join(vol_tok_cache.setdefault(t, tok_norm(texts[t])) for t in toks if t in texts)
            _ne = lambda t: _novel_entities(t, basis, extra_key=pkey, extra_tokens=ptok,   # noqa: E731
                                            known_volumes=vols_known, volume_tokens=vtoks)
            ents_shall = _ne(shall)
            # правки по томам тоже уходят в тома (приёмка Т7: «ЭкоПолигон» в volume_edits №20)
            for _tok, _ed in (a.get("volume_edits") or {}).items():
                if isinstance(_ed, dict) and (_ed.get("edit_shall") or "").strip():
                    ents_shall += [x for x in _ne(_ed["edit_shall"]) if x not in ents_shall]
            # и «Задание расчётчику»: оно уходит расчётчику как исходные данные (приёмка Т7, №14:
            # «Том 8, стр. 38» — такого тома нет; №59/№66: выдуманные исходные числа)
            ents = ents_shall + [x for x in _ne(re.sub(r"^ПРАВКА НЕ ЗАВЕРШЕНА[^\n]*\n", "", a.get("answer") or "")
                                               + "\n" + (a.get("correction") or "") + "\n" + (a.get("calc_task") or ""))
                                 if x not in ents_shall]
            # «что приложить» печатается в таблице ответов (приёмка Т7, №20/24/42/65: «ЭкоПолигон»,
            # «№ 12345», «Полигон‑IV» в перечне приложений без единой пометки)
            ents_att: list[str] = []
            for att in a.get("attachments") or []:
                ents_att += [x for x in _ne(str(att)) if x not in ents_att]
            if ents != list(a.get("unsupported_entities") or []) or "unsupported_entities_shall" not in a \
                    or ents_att != list(a.get("unsupported_entities_att") or []):
                a["unsupported_entities"] = ents
                a["unsupported_entities_shall"] = ents_shall
                a["unsupported_entities_att"] = ents_att
                changed += 1
            if ents and a.get("confidence") != "low":
                a["confidence"] = "low"
            # «СТАЛО» УЖЕ ЕСТЬ В ТОМЕ (приёмка: №29, 44, 66 — «уточнены», а текст повторяет том)
            key = _alnum_key(shall)
            if len(key) >= 80 and not a.get("no_change") and any(key in _vol_key(t, texts) for t in toks):
                a["no_change"] = True
                a["already_in_volume"] = True
                nochange += 1
                changed += 1
        except Exception:  # noqa: BLE001 — проверка вторична
            pass
        # «стало» с числами без источника при «Требуется…» — не вносить; РАСЧЁТНЫЕ числа — не
        # вносить никогда (до расчёта это догадка ИИ)
        su = (bool(a.get("unsupported_numbers")) and bool(a.get("requires_docs"))) or bool(a.get("calc_numbers"))
        if su != bool(a.get("shall_unverified")):
            a["shall_unverified"] = su
            changed += 1
        if (a.get("unsupported_numbers") or a.get("no_change")) and a.get("confidence") == "high":
            a["confidence"] = "medium" if not a.get("no_change") else "low"
            changed += 1
        if _claims_done_without_edit(a):          # «уже есть в томе» выясняется выше, в проверке сущностей
            changed += 1
    return {"changed": changed, "cleared": cleared, "added": added, "no_change": nochange}


# ───────────── выдуманные реквизиты ─────────────
_REQ_PATTERNS = [
    r"(?:лиценз\w*|договор\w*|письм\w*|справк\w*|заключен\w*|протокол\w*|акт\w*)\s*(?:№|N)\s*[\w\-/.‐-―]+",
    r"(?:ООО|АО|ПАО|ЗАО|МУП|ГУП|ФГБУ|ИП)\s*[«\"][^»\"]{2,60}[»\"]",
    r"\b\d{2}\.\d{2}\.(?:19|20)\d{2}\b",
]
_REQ_RX = [re.compile(p, re.I) for p in _REQ_PATTERNS]
# дата после названия НОРМАТИВА («ПП РФ от 16.02.2008 № 87») — не реквизит документа проекта
_NORM_BEFORE_RX = re.compile(r"(?:пп|постановлен\w*|приказ\w*|распоряжен\w*|фз|санпин|сп|гост|"
                             r"гн|сн|рд|методик\w*|закон\w*|кодекс\w*)[^\n]{0,60}$", re.I)


def unsupported_requisites(text: str, context: str) -> list[str]:
    """Реквизиты в ответе, которых нет ни в одном фрагменте контекста."""
    ctx = normalize(context)
    ctx_digits = re.sub(r"\D", " ", ctx)
    out: list[str] = []
    for rx in _REQ_RX:
        for m in rx.finditer(text or ""):
            tok = m.group(0)
            if "___" in tok or "__" in tok:
                continue                      # плейсхолдер «№ ___» — не выдумка
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", tok) and _NORM_BEFORE_RX.search(text[max(0, m.start() - 60):m.start()]):
                continue                      # дата норматива (ПП-87 от 16.02.2008)
            if re.search(r"(?:№|N)\s*[\w]{1,2}$", tok):
                continue                      # обрезанный «№ пр» — не судим
            tn = normalize(tok)
            digits = re.findall(r"\d{2,}", tn)
            if tn in ctx:
                continue
            if digits and all(f" {d} " in f" {ctx_digits} " for d in digits):
                continue
            # название организации: ищем по слову в кавычках
            name = re.search(r"[«\"]([^»\"]+)[»\"]", tok)
            if name and normalize(name.group(1)) in ctx:
                continue
            if tok not in out:
                out.append(tok)
    return out


# ───────────── неподтверждённые ЧИСЛА в «стало» ─────────────
# \u0447\u0438\u0441\u043b\u043e: \u0441 \u0440\u0430\u0437\u0440\u044f\u0434\u0430\u043c\u0438 \u0447\u0435\u0440\u0435\u0437 \u043f\u0440\u043e\u0431\u0435\u043b (\u00ab3 827,05\u00bb) \u0418\u041b\u0418 \u0441\u043f\u043b\u043e\u0448\u043d\u043e\u0439 \u0437\u0430\u043f\u0438\u0441\u044c\u044e (\u00ab3827,05\u00bb, \u00ab2968\u00bb) \u2014 \u043f\u0440\u0438\u0451\u043c\u043a\u0430
# \u04227: \u0441\u043f\u043b\u043e\u0448\u043d\u044b\u0435 \u0447\u0438\u0441\u043b\u0430 \u043e\u0442 1000 \u0434\u0435\u0442\u0435\u043a\u0442\u043e\u0440 \u043d\u0435 \u0432\u0438\u0434\u0435\u043b \u0432\u043e\u0432\u0441\u0435 (\u00ab3827,05 \u043c\u00bb \u0432 \u0422\u041a\u0420.\u0410\u0414 \u043d\u0435 \u043f\u043e\u0434\u0442\u0432\u0435\u0440\u0436\u0434\u0430\u043b\u043e
# \u00ab3 827,05 \u043c\u00bb \u0432 \u00ab\u0441\u0442\u0430\u043b\u043e\u00bb \u2014 \u043b\u043e\u0436\u043d\u0430\u044f \u0442\u0440\u0435\u0432\u043e\u0433\u0430; \u00ab2968 \u0430\u0432\u0442./\u0441\u0443\u0442\u00bb \u0432 \u00ab\u0441\u0442\u0430\u043b\u043e\u00bb \u043d\u0435 \u043f\u0440\u043e\u0432\u0435\u0440\u044f\u043b\u043e\u0441\u044c)
_NUM_TOK_RX = re.compile(r"(?<![\d.,])(?:\d{1,3}(?:[ \u00a0\u202f\u2009]\d{3})+|\d+)(?:[.,]\d+)?(?![\d.,])")


# не числа-значения: коды ФККО, даты, шифры, обозначения нормативов (тестировщик №4:
# ложное «31» из «31 мая 2023 г.» заблокировало верные правки №25 и №48)
_NOT_VALUE_RXS = [
    re.compile(r"\b\d\s\d{2}\s\d{3}\s\d{2}\s\d{2}\s\d\b"),                       # ФККО
    re.compile(r"\b\d{1,2}\s+(?:январ|феврал|март|апрел|ма[яй]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
               r"\w*(?:\s+\d{4})?(?:\s*г(?:ода|\.)?)?", re.I),                          # 31 мая 2023 г.
    re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b"),                                      # 16.02.2008
    re.compile(r"\b(?:ГОСТ(?:\s*Р)?|СП|СНиП|СанПиН|СН|РД|ОДМ|ВСН|МУ|МР|ГН|ФЗ|ПП(?:\s*РФ)?|ИТС|ISO|ИСО|IEC|МЭК)(?:\s*/\s*(?:IEC|МЭК))?"
               r"\s*№?\s*[\d][\d./\-–‑]*\d(?:\s*-\s*\d{2,4})?(?:-р|-ФЗ)?", re.I),   # СанПиН 1.2.3685-21
    re.compile(r"(?:№|N)\s*[\w./\-–‑]+", re.I),                                          # № 2409-р, № 717/14/15-П-1
    re.compile(r"\b\d+(?:[/\-–‑]\d+)+(?:[/\-–‑][А-ЯA-Zа-яa-z\d.]+)+"),                   # 117-24/С
    re.compile(r"\b(?:ст|стать\w+|п|пп|пункт\w*|табл\w*|таблиц\w*|рис\w*|прил\w*|приложени\w*|раздел\w*|глав\w*|"
               r"том\w*|лист\w*|стр|ИЗА|источник\w*\s*№?)\.?\s*№?\s*\d+(?:\.\d+)*"
               r"(?:\s*(?:,|и|–|-|‑|—)\s*№?\s*\d+(?:\.\d+)*)*", re.I),
]
_UNIT_FAMILIES = [
    # интенсивность движения и расходы (приёмка Т7, №55: «2968 авт./сут», «255 авт./ч» проходили без проверки).
    # Имена без «_»: семейства с общей основой до «_» считаются одной единицей («руб.» = «руб./т»),
    # а «5 м/с» не должно подтверждаться «5 м», «т/сут» — «т»
    ("avtday", r"авт\w*\.?\s*/\s*сут\w*"), ("avth", r"авт\w*\.?\s*/\s*ч\w*"), ("edh", r"ед\w*\.?\s*/\s*ч\w*"),
    ("shth", r"шт\w*\.?\s*/\s*ч\w*"), ("tday", r"т/сут\w*"), ("m3year", r"м[³3]/год"),
    ("mgl", r"мг/л\b"), ("mgkg", r"мг/кг\b"), ("kw", r"[кМм]Вт\b"),
    ("t_m3", r"т/м[³3]"), ("kg_m3", r"кг/м[³3]"), ("mg_m3", r"мг/м[³3]"), ("g_s", r"г/с\b"), ("t_year", r"т/год"),
    ("m3_s", r"м[³3]/с\b"), ("m3_h", r"м[³3]/ч\w*"), ("m3_day", r"м[³3]/сут\w*"), ("km_h", r"км/ч\w*"), ("l_s", r"л/с\b"),
    ("ms", r"м/с(?:ек\w*)?\b"),        # скорость ветра/ГВС — не «метры» (было: «5 м/с» считалось «5 м»)
    ("rub_t", r"руб\w*\.?/т\b"),
    ("mes", r"мес\w*"), ("mm", r"мм\b"), ("mg", r"мг\b"), ("m3", r"м[³3]|куб\w*\.?\s*м\w*"),
    ("m2", r"м[²2]|кв\.?\s*м\w*"), ("km", r"км\b|километр\w*"), ("ha", r"га\b|гектар\w*"),
    ("db", r"дб\s?а?\b"), ("kg", r"кг\b"), ("pct", r"%|процент\w*"), ("chel", r"чел\w*"),
    ("sht", r"шт\w*|штук\w*"), ("rub", r"руб\w*"), ("deg", r"°\s?[cс]|град\w*"),
    ("t", r"т\b|тонн\w*"), ("m", r"м\b|метр\w*"), ("sut", r"сут\w*"), ("h", r"ч\b|час\w*"),
]
_UNIT_AFTER_RX = re.compile(r"^\s{0,2}(?:" + "|".join(f"(?P<{k}>{v})" for k, v in _UNIT_FAMILIES) + ")", re.I)


def _mask_not_values(s: str) -> str:
    for rx in _NOT_VALUE_RXS:
        s = rx.sub(lambda m: " " * len(m.group(0)), s)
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


def unsupported_numbers(text: str, context: str, *, strict_units: bool = True,
                        project: str | None = None) -> list[str]:
    """Числа из «стало», которых нет в источниках (фрагменты, паспорт, замечание):
    сочинённые значения. Годы, номера пунктов/таблиц/источников, коды ФККО, даты,
    шифры и обозначения нормативов не считаются. Число С ЕДИНИЦЕЙ («200 м»,
    «70 дБА») подтверждается только той же парой «число + единица» в источниках
    (тестировщик №4: «СЗЗ 200 м» проходило, потому что «200» где-то встречалось).
    project — характерные числа (specific_number) подтверждает и любой том проекта, кроме
    томов ООС (приёмка Т7: «134,8 га» есть в ИЭИ стр. 12, но не во фрагментах ответа)."""
    def _canon(t: str) -> str:
        t = re.sub(r"\s", "", t).replace(",", ".")
        return t.rstrip("0").rstrip(".") if "." in t else t
    ctx_nums, ctx_pairs = _num_unit_pairs(context or "")
    if project:
        try:
            p_nums, p_pairs = project_number_pairs(project)
            ctx_nums = ctx_nums | p_nums
            ctx_pairs = ctx_pairs | p_pairs
        except Exception:  # noqa: BLE001 — нет кэша поиска: только фрагменты
            pass
    masked = _mask_not_values(text or "")
    out: list[str] = []
    for m in _NUM_TOK_RX.finditer(masked):
        raw = m.group(0)
        tok = re.sub(r"\s", "", raw).replace(",", ".")
        if len(tok.replace(".", "")) < 2 or re.fullmatch(r"(?:19|20)\d{2}", tok):
            continue
        c = _canon(raw)
        um = _UNIT_AFTER_RX.match(masked[m.end(): m.end() + 14])
        if um and strict_units:
            fam = um.lastgroup or ""
            # «663,2 руб.» подтверждается и «663,2 руб./т»: сравниваем основу единицы
            base = fam.split("_")[0]
            if (c, fam) in ctx_pairs or any(cc == c and ff.split("_")[0] == base for cc, ff in ctx_pairs):
                continue
            label = f"{raw} {um.group(0).strip()}"
        else:
            if c in ctx_nums:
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
    for m in re.finditer(r"(?:табл\.|таблиц[аеы])\s*([\d.]+\d)", t, re.I):
        parts.append(f"табл. {m.group(1)}")
    for m in re.finditer(r"приложени[еяи]\s*([\d.]+\d)", t, re.I):
        parts.append(f"приложение {m.group(1)}")
    return "; ".join(dict.fromkeys(parts))[:160]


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


def passport(project: str) -> dict[str, dict]:
    """{'1': {'workers': {'value': '82', 'unit': 'чел.', 'file': …, 'alts': [...]}, …}, '2': …}
    — значения показателей по пусковым комплексам (по источнику варианта);
    длина — из ТКР (ПОС даёт длину этапа), сроки/численность — из ПОС; alts —
    расходящиеся значения из других разделов (в ответ выносится расхождение)."""
    from ..data import registry as R
    inds = (R.load_registry(project).get("indicators") or {})
    out: dict[str, dict] = {}
    for key in _PASSPORT_KEYS:
        rec = inds.get(key) or {}
        prefer = _PASSPORT_PREFER.get(key, ("POS", "TKR", "PPO", "PZU"))
        cands: dict[str, list[tuple[tuple, dict]]] = {}
        for v in rec.get("variants") or []:
            for s in v.get("sources") or []:
                pk = pk_of(volume_token(s.get("file", "")))
                if not pk:
                    continue
                pri = prefer.index(s.get("section")) if s.get("section") in prefer else 9
                cands.setdefault(pk, []).append(((pri, -int(v.get("count", 0))),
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


def foreign_pk_values(text: str, pk: str | None, pp: dict[str, dict]) -> list[str]:
    """Показатели ДРУГОГО пускового комплекса в тексте правки для тома ПК `pk` (приёмка,
    рек. 6: в том 6.2 уходили «82 чел.» ПК 1 и «16,8 км» всего объекта): значение чужого
    ПК с той же единицей стоит в тексте, а своего значения там нет."""
    if not pk or not text or pk not in pp:
        return []
    _, pairs = _num_unit_pairs(text)
    fam_of = {"length_route": "km", "workers": "chel", "duration": "mes"}
    out: list[str] = []

    def canon(v: str) -> str:
        v = str(v).replace(",", ".")
        return v.rstrip("0").rstrip(".") if "." in v else v
    for key, fam in fam_of.items():
        own = canon((pp.get(pk, {}).get(key) or {}).get("value") or "")
        if not own:
            continue
        own_present = any(f == fam and _close_num(c, own) for c, f in pairs)
        for other, vals in pp.items():
            if other == pk:
                continue
            val = canon((vals.get(key) or {}).get("value") or "")
            if val and not _close_num(val, own) and any(f == fam and _close_num(c, val) for c, f in pairs) \
                    and not own_present:
                out.append(f"{val} {(vals.get(key) or {}).get('unit', '')} — показатель ПК {other}, а том относится к ПК {pk} "
                           f"(своё значение: {own})")
    # «протяжённость … 16,8 км» — длина всего объекта в томе одного комплекса
    own_len = canon((pp.get(pk, {}).get("length_route") or {}).get("value") or "")
    if own_len:
        for m in re.finditer(r"(?:протяж[её]нност\w*|длин\w*)[^.;\n]{0,160}?(\d+(?:[.,]\d+)?)\s*км\b", text, re.I):
            v = canon(m.group(1))
            if not _close_num(v, own_len) and not any(v in x for x in out):
                out.append(f"протяжённость {m.group(1)} км не совпадает с длиной ПК {pk} ({own_len} км по ТКР)")
    return out


def _close_num(a: str, b: str) -> bool:
    try:
        fa, fb = float(a), float(b)
        return abs(fa - fb) <= 0.005 * max(abs(fa), abs(fb), 1e-9)
    except ValueError:
        return a == b


def passport_text(project: str, oos_map: dict[str, str] | None = None, *, for_answer: bool = True) -> str:
    from ..data import registry as R
    labels = {m["key"]: m["label"] for m in R.INDICATORS}
    pp = passport(project)
    if not pp:
        return ""
    oos_map = oos_map or {}
    lines = []
    for pk, vals in pp.items():
        vol = next((t for t in oos_map if pk_of(t) == pk), "")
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
