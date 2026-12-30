"""Незавершённое изменение проверяем по тексту, который уйдёт специалисту и в том."""
from __future__ import annotations

import re
import unicodedata

from .common import final_answer_text
from .calculation_guard import excerpts, loss as calculation_loss

_PREFIX = re.compile(r"^\s*правка\s+не\s+завершена\b", re.I)
_MARK = re.compile(r'(?m)(?:^|(?<=[;.!?:]))[^\S\r\n]*(\d{1,3})[.)]\s+(?=[\w«„"“(–—-])')
_REFERENCE = re.compile(r"(?:\d|\b(?:п|пп|подп|разд|ст|стр|с|л|гл|табл|рис|прил|см|ч|т|г|поз))\.$", re.I)
_DONE = re.compile(r"\b(?:уточнен|изменен|исправлен|скорректирован|добавлен|приведен|внесен|обновлен|дополнен)"
                   r"(?:а|ы|о)?\b", re.I)
_LENGTH = re.compile(r"\b(?:длин[ауые]|протяженност[ьи])\b", re.I)


def _clean(text):
    return " ".join(unicodedata.normalize("NFKC", text).replace("\u200b", "").replace("\ufeff", "")
                    .replace("\xad", "").split())


def list_reason(was, shall):
    """Проверка частичной замены списка. Разделы с десятичной нумерацией не считаем пунктами."""
    if not was or not shall:
        return ""
    # Сохраняем разрывы строк. В перечнях после номера обычны строчные
    # буквы, неразрывные пробелы, кавычки и числа с единицами измерения.
    def markers(text):
        value = unicodedata.normalize("NFKC", text).replace("\u200b", "").replace("\ufeff", "")
        # У «п. 1.18)» и «Таблица 5.5.» последняя цифра не начинает пункт.
        return [int(m[1]) for m in _MARK.finditer(value)
                if not _REFERENCE.search(value[max(0, m.start()-16):m.start()])]

    new = markers(shall)
    if len(new) < 2:
        return ""
    old = markers(was)
    if not old or min(new) >= min(old):
        return ""
    # При замене даже целого пункта №3 нельзя заново вставить №1 и №2.
    span = (f"{new[0]}–{new[-1]}" if new == list(range(new[0], new[0]+len(new)))
            else ", ".join(map(str, new[:8])) + ("…" if len(new) > 8 else ""))
    return (f"сверить границы списка. В «было» первый явный номер {old[0]}, а в «стало» пункты {span}. "
            "Выберите в подлиннике весь заменяемый фрагмент или сократите правку до его границ")


def _edits(a):
    from ..pipeline.volumes import shall_parts
    from ..pipeline.volnum import volume_numbers
    own = a.get("volume_edits") or {}
    parts = {t: s for t, s, _ in shall_parts(a)}
    targets = a.get("target_volumes") or volume_numbers(str(a.get("edit_location") or ""))
    volumes = list(dict.fromkeys([str(v) for v in targets] + [t for t in parts if t]))
    from ..pipeline.volumes import cleared_shall
    for token in volumes or [""]:
        if token and cleared_shall(a, token):
            continue
        data = own.get(token) or {}
        yield token, data.get("edit_was") or a.get("edit_was") or "", parts.get(token, parts.get("", ""))


def _road_claims(text, edits, remark="", *, only_volume=""):
    """Длина в цитате подтверждает исходные данные. Заявленную замену ищем в назначенном томе."""
    from ..pipeline.source_context import read_quantity
    from ..pipeline.source_routes import _identifiers, _lengths, _MEASURE, _metres, _stage
    from ..pipeline.volnum import volume_numbers
    expected = {name for _, name in _identifiers(remark) if _stage(name)}
    for n, word in enumerate(("перв", "втор", "треть", "четверт", "пят"), 1):
        if re.search(rf"\b{word}\w+\s+пусков\w+\s+комплекс", remark.replace("ё", "е"), re.I):
            expected.add(f"ПК {n}")
    # Убираем ссылку на основание до разделения по предложениям. «Стр. 22»
    # внутри скобок иначе отрезает закрывающую скобку у номера тома-источника.
    text = re.sub(r"\(\s*(?:по\b|см\.|согласно\b|источник\b)[^()]*\)", "", text, flags=re.I)
    parts = re.split(r"(?<!\d)[.!?;]\s+|\n+", text.replace("ё", "е"))
    for i, phrase in enumerate(parts):
        if not _LENGTH.search(phrase) or not _DONE.search(phrase):
            continue
        if re.search(r"\b(?:не|будет|нужно|требуется|следует|должн\w*)\s*$", phrase[:_DONE.search(phrase).start()], re.I):
            continue
        if not _MEASURE.search(phrase) and i+1 < len(parts):
            following = parts[i+1].strip()
            if (_MEASURE.search(following) and not _DONE.search(following)
                    and re.match(r"^(?:(?:ее|данная|указанная|общая)\s+)?(?:длин[ауые]|протяженност[ьи]|"
                                 r"ПК\s*№?\s*(?:[IVX]+|\d+)|[+−-]?\d+(?:[.,]\d+)?\s*к?м\b)", following, re.I)):
                phrase += ". " + following
        declared = set(volume_numbers(phrase))
        if only_volume and declared and only_volume not in declared:
            continue
        sentence = read_quantity(phrase)
        names = {name for _, name in _identifiers(sentence) if _stage(name)} or expected
        measures = list(_MEASURE.finditer(sentence))
        if len(names) > 1 and measures:
            yield "указать длину каждого пускового комплекса отдельным предложением и сверить со «Стало»"
            continue
        stage = next(iter(names), "")
        for match in measures:
            dest = [(v, s) for v, _, s in edits if not declared or v in declared or not v]
            missing = declared - {v for v, _ in dest} if declared and all(v for v, _ in dest) else set()
            if not dest:
                missing.update(declared or {""})
            for v, value in dest:
                value = read_quantity(value)
                lengths = {r.metres for _, r in _lengths(value, list(_identifiers(value)))
                           if not stage or r.stage == stage}
                if lengths != {_metres(match)}:
                    missing.add(v)
            if missing:
                where = ", ".join(sorted(missing - {""}))
                where = f" для тома {where}" if where else ""
                label = " " + stage if stage else ""
                amount = sentence[match.start("n"):match.end("u")].strip()
                yield (f"сопоставить ответ и «стало»{where}. В ответе заявлена длина{label} {amount}. "
                       "Внесите подтверждённое изменение в нужный том или уточните ответ")


def unsafe_replacement(a, volume, was, shall, *, defer_formula=False):
    """Проверка непосредственно перед выбором места, в том числе по прежней отметке «внести»."""
    from ..pipeline.block1_answers import _draft_answer
    from ..pipeline.legacy_destination import conflict
    if reason := conflict(a):
        return reason
    from .quote_location import conflict as quote_conflict
    if reason := quote_conflict(a):
        return reason
    from ..pipeline.calc_tasks import problem as task_problem
    if reason := task_problem(a):
        return reason
    from .mass_product import field_problem
    if reason := field_problem(shall, "Стало"):
        return reason
    from .text_signs import replacement_reason
    sign = replacement_reason(a, volume, shall)
    boundary = list_reason(was, shall)
    if boundary:
        return boundary
    text = _draft_answer(final_answer_text(a))
    road = next(iter(_road_claims(text, [(volume, was, shall)], a.get("remark") or "", only_volume=volume)), "")
    from .calculation_guard import numeric_loss
    # Если знак требует остановки, проверка всего абзаца при выборе места
    # уже не состоится. Сохраняем более важное объяснение о потере формулы.
    check = numeric_loss if defer_formula and not sign else calculation_loss
    calculation = check(was, shall, excerpts(a, volume))
    return ". Также нужно ".join(filter(None, (road, calculation, sign)))


def issues(a, *, working=False):
    """Причины для текущей редакции. Не меняем авторский ответ или старую историю."""
    from ..pipeline import block1_answers as block
    text = final_answer_text(a)
    results = []
    try:
        from ..pipeline.legacy_destination import conflict
        if reason := conflict(a):
            results.append(reason)
        from .quote_location import reason as quote_reason
        if mismatch := quote_reason(a):
            results.append(mismatch)
        from ..pipeline.calc_tasks import problem as task_problem
        if mismatch := task_problem(a):
            results.append(mismatch)
        edits = list(_edits(a))
        for token, was, shall in edits:
            if reason := list_reason(was, shall):
                results.append(reason)
        draft = block._draft_answer(text)
        from .mass_product import reasons
        results.extend(reasons(a, draft, edits))
        results.extend(_road_claims(draft, edits, a.get("remark") or ""))
        from .answer_topic import reason as topic_reason
        if topic := topic_reason(a):
            results.append(topic)
        # В ведомость и дозагрузку идёт первое действие. Новая сверка
        # не должна вытеснять задание на уточнение длины участка.
        for token, was, shall in edits:
            if shall and not a.get("no_change") and (reason := calculation_loss(was, shall, excerpts(a, token))):
                results.append(reason + (f" (том {token})" if token else ""))
        from .text_signs import findings
        results.extend(item["reason"] for item in findings(a))
        if _PREFIX.match(_clean(text)) or a.get("answer_overclaims"):
            why = str(a.get("overclaim_reason") or "").strip()
            # В рабочем томе сохраняется прежний порядок проверки реквизитов.
            # Служебная приставка программы может исчезнуть после перепроверки.
            # Сверка длины и границ выше действует и для рабочего тома.
            if working and why and a.get("answer_overclaims") and draft != text:
                return list(dict.fromkeys(results))
            if not results or why and "заявлени" not in why:
                results.append(why or "завершить правку и перепроверить ответ с пометкой «Правка не завершена»")
        elif text and a.get("review_removed_claim"):
            # При ручном удалении приставки сверяем итоговый ответ заново.
            # Прочие пометки по реквизитам и подстановкам разрешаются
            # отдельными действиями после сохранения правки.
            current = dict(a, answer=text)
            if reason := block.overclaim_reason(current):
                if not results or "заявлени" not in reason:
                    results.append(reason)
    except (AttributeError, TypeError, KeyError, ValueError, ArithmeticError):
        results.append("проверить поля правки. Сравнить ответ с текстом тома не удалось")
    return list(dict.fromkeys(results))
