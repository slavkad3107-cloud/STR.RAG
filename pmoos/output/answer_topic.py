"""Проверки предмета конкретного поля. Сохранённые ответы никогда не переписываем."""
from __future__ import annotations

import re

from . import noise_request
from ..answer_fields import answer_value, request_text
from ..pipeline.source_scope import volumes

_NOISE = re.compile(r"\b(?:шум\w*|акустич\w*|уров\w*\s+звук\w*|дба)\b", re.I)
_AIR = re.compile(r"\b(?:выброс\w*|рассеив\w*|атмосфер\w*|упрза|воздух\w*|пылен\w*)\b", re.I)
_EXCLUDED = re.compile(
    r"\b(?:(?:пере)?расч[её]т|пересч[её]т)\s+выбросов(?:\s+загрязняющих\s+веществ)?"
    r"\s+не\s+(?:требуется|нужен|предусмотрен)\b", re.I)
_EMISSION = re.compile(
    r"\b(?:(?:(?:пере)?расч[её]т\w*|пересч[её]т\w*|(?:пере)?счит\w*|рассчит\w*|"
    r"объ[её]м\w*|масс\w*|количеств\w*|уточн\w*|определ\w*)\s+(?:\w+\s+){0,3})?"
    r"выброс\w*(?:\s+загрязняющих\s+веществ)?\b", re.I)
_AIR_ITEM = re.compile(
    r"(?:(?:исходные\s+)?(?:данные|сведения)\s+(?:по|о|об)\s+)?"
    r"выброс\w*(?:\s+загрязняющих\s+веществ)?[.! ]*", re.I)
_AIR_CALC = re.compile(
    r"\b(?:перерасч[её]т|пересч[её]т|расч[её]т|рассчит|пересчит|рассч[её]т|определ|уточн|объ[её]м|масс|количеств)\w*"
    r"(?:\s+(?!шум|акуст|звук)\w+){0,3}\s+выброс\w*(?:\s+загрязняющих\s+веществ)?\b|"
    r"\bвыброс\w*(?:\s+(?!шум|акуст|звук)\w+){0,4}?\s+(?:(?:пере|рас)счит\w*|определен\w*|определён\w*|"
    r"уточн[её]н\w*|перерасч[её]т\w*|пересч[её]т\w*)", re.I)
_STUMPS = re.compile(r"\b(?:отход\w*\s+(?:от\s+)?|объ[её]м\w*\s+)?(?:корчев\w*|выкорчев\w*)\s+пн\w*", re.I)
_AIR_POINT = re.compile(r"\b(?:фактор\w*\s+)?химическ\w*\s+загрязн\w*\s+(?:атмосферн\w*\s+)?воздух\w*", re.I)
_LENGTH = re.compile(r"\b(?:протяж[её]нност\w*|длин[ауыеой]+)\s+(?:\w+\s+){0,2}(?:дорог|трасс|участк)\w*", re.I)
_STAFF = re.compile(r"\bчисленност\w*\s+(?:работающ|работник|персонал)\w*", re.I)
_DURATION = re.compile(r"\b(?:срок\w*|продолжительност\w*)\s+строительств\w*", re.I)
_SCOPE = re.compile(
    r"\b(?:не\s+(?:относ\w*|требу\w*|выполн\w*|предусмотр\w*|затраг\w*|явля\w*|вход\w*|нуж\w*|"
    r"рассматри\w*|измен\w*|примен\w*|производ\w*|провод\w*|учитыва\w*|пересчит\w*|каса\w*|"
    r"связан\w*|внес\w*|учт[её]\w*|пересматрив\w*)|отношения\s+не\s+име\w*|"
    r"без\s+(?:перерасч\w*|измен\w*)|исключ\w*|ошибочн\w*|удал[её]н\w*|замен[её]н\w*)\b", re.I)
_REFERENCE = re.compile(
    r"\b(?:вместо|по\s+данным|из|согласно|для(?=\s+расч)|по|см\.)\s+(?:материал\w*\s+)?"
    r"(?:пересч[её]т|(?:пере)?расч[её]т)\w*\s+выброс\w*", re.I)
_QUOTED = re.compile(r'«[^»]*»|„[^“]*“|“[^”]*”|"[^"]*"')
_CLAUSE = re.compile(r"(?<!\d)[.!?](?=\s|$)|[;,\n]|\s+(?:но|однако|а\s+также)\s+|\s+(?=без\s+измен)", re.I)
_LABELS = {"answer": "Ответ", "missing_data": "Не хватает данных", "calc_task": "Задание расчётчику",
           "correction": "Описание правки",
           "edit_shall": "Стало", "edit_was": "Было"}


def _phrase(text, pattern, *, request=False):
    """Ищем фразу в утверждении, пропускаем прямые цитаты и пояснения о границах."""
    for part in _CLAUSE.split(_QUOTED.sub(" … ", text)):
        if _SCOPE.search(part):
            continue
        if pattern is _AIR_CALC and not (request and not _NOISE.search(part)):
            part = _REFERENCE.sub(" … ", part)
        for found in pattern.finditer(part):
            return found[0]
    return ""


def _fields(a, *, review_noise=False):
    text = answer_value(a)
    if re.match(r"правка не завершена\b", text, re.I):
        text = re.split(r"черновик ответа\s*:", text, maxsplit=1, flags=re.I)[-1]
    yield "answer", "", text
    yield "missing_data", "", request_text(a.get("missing_data"))
    from ..pipeline.calc_text import display
    yield "calc_task", "", display(a.get("calc_task") or "")
    if review_noise:
        yield "correction", "", str(a.get("correction") or "")
    if a.get("no_change"):
        return
    from .answer_changes import _edits
    own = a.get("volume_edits") or {}
    for token, was, shall in _edits(a):
        edit = own.get(token) or {}
        for field, value in (("edit_shall", shall), ("edit_was", was)):
            if value:
                yield field, token if edit.get(field) else "", str(value)


def _joint(a, remark):
    if not noise_request._JOINT.search(remark):
        return False
    tokens = volumes(a)
    if len(tokens) != 1:
        return False
    token, = tokens
    if not re.fullmatch(r"\d+(?:\.\d+)*", token):
        return False
    # Формат адреса ещё не устанавливает тему. Нужны заголовки действующей книги.
    return bool(noise_request._address(remark, f"Том {token}.pdf"))


def _noise_response(a):
    """Явная сверка шума в ответе на вопрос о совместной работе техники."""
    remark = a.get("remark")
    if not isinstance(remark, str) or not noise_request._JOINT.search(remark) or _AIR.search(remark):
        return False
    text = _QUOTED.sub(" ", answer_value(a))
    return bool(_NOISE.search(text) and (_NOISE.search(remark) or _joint(a, remark)))


def noise_conflicts(a):
    if not _noise_response(a):
        return []
    return [h for h in findings(a) if h["kind"] == "noise" and h["required"]
            and h["field"] in ("missing_data", "correction", "calc_task", "edit_shall")]


def findings(a, project=None):
    """До сверки заголовков неоднозначная тема может дать только подсказку."""
    remark = a.get("remark")
    if not isinstance(remark, str) or not remark.strip() or len(remark) > 40000:
        return []
    noise = bool(_NOISE.search(remark))
    water = (re.search(r"\bочист\w*", remark, re.I)
             and re.search(r"\b(?:поверхностн\w*|тал\w*)\s+сток\w*", remark, re.I)
             and re.search(r"\bвзвешенн\w*\s+веществ\w*", remark, re.I))
    numbering = (re.search(r"\bнумераци\w*\s+приложени\w*", remark, re.I)
                 and re.search(r"\bбуквен\w*", remark, re.I))
    wash = re.search(r"\bмойк\w*\s+кол[её]с\w*", remark, re.I) and re.search(
        r"\b(?:осад\w*|отход\w*|шлам\w*)", remark, re.I)
    air = _AIR.search(_EXCLUDED.sub("", remark))
    joint = not air and _joint(a, remark)
    rules = []
    if (noise or joint) and not air:
        rules.append(("noise", _EMISSION, "Сверьте расчёт выбросов с требованием об уровне шума." if noise
                      else "Сверьте упоминание выбросов с подписями таблиц совместной работы техники.", noise))
    if water and not re.search(r"\b(?:отход|корчев|пн[ея]|выкорчев)", remark, re.I):
        rules.append(("stumps", _STUMPS, "Требуется обосновать очистку стока. Проверьте абзац о корчевании пней.", True))
    if water and not _AIR.search(remark):
        rules.append(("air", _AIR_POINT, "Для очистки стока проверьте выбор таблицы о загрязнении воздуха.", True))
    if (wash or numbering) and not any(p.search(remark) for p in (_LENGTH, _STAFF, _DURATION)):
        if numbering:
            for pattern in (_LENGTH, _STAFF, _DURATION):
                rules.append(("numbering", pattern, "Вопрос о буквенной нумерации приложений. Проверьте, нужны ли здесь параметры строительства.", False))
        if wash:
            rules.append(("wash", _LENGTH, "Проверьте, как длина дороги связана с количеством осадка от мойки колёс.", False))
    if not rules:
        return []
    review_noise = _noise_response(a)
    hits, seen = [], set()
    for field, volume, text in _fields(a, review_noise=review_noise):
        if not text:
            continue
        for kind, pattern, message, required in rules:
            if field == "correction" and kind != "noise":
                continue
            key = field, volume, kind
            if key in seen or (field == "edit_was" and kind != "air"):
                continue
            active = _phrase(text, _AIR_CALC, request=field == "missing_data") if kind == "noise" else ""
            if review_noise and kind == "noise" and field != "answer" and _AIR_ITEM.fullmatch(text.strip()):
                active = active or _phrase(text, _EMISSION)
            if not (quote := active or _phrase(text, pattern)):
                continue
            seen.add(key)
            action = field not in ("edit_was", "calc_task") and (kind != "noise" or bool(active))
            if review_noise and kind == "noise" and field != "answer" and active:
                action = required = True
            hits.append(dict(field=field, volume=volume, kind=kind, quote=quote, action=action,
                             label=_LABELS[field] + (" · том " + volume if volume else ""),
                             message=message, required=required and action))
    if project and joint and not noise and any(h["kind"] == "noise" for h in hits):
        if proof := noise_request.verified_subject(project, a):
            for hit in hits:
                if hit["kind"] == "noise":
                    hit["message"] = proof + " Проверьте фразу о выбросах."
                    hit["required"] = hit["action"]
    return hits


def reason(a, project=None):
    for item in findings(a, project):
        if item["required"]:
            return f"проверить поле «{item['label']}», фрагмент «{item['quote']}». {item['message']}"
    return ""
