"""Проверка простых явных произведений массы в окончательной редакции.

Сравниваем только записанные множители. Цитата не удостоверяет арифметику.
Не восстанавливаем из текста отсутствующие величины и не меняем документ.
"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, localcontext
import re

from .calculation_guard import _TIMES

_NUMBER = r"[0-9]{1,15}(?:[.,][0-9]{1,12})?"
_MASS = r"(?:кг|т(?:онн(?:а|ы|у)?)?)\b"
_FACTOR = rf"(?:{_MASS}\s*/\s*(?:сут(?:ки|ок)?|день)\b\.?|(?:дн(?:ей|я)?|день|сут(?:ки|ок)?)\b\.?)"
_ITEM = rf"{_NUMBER}(?:\s*{_FACTOR})?"
_PRODUCT = rf"{_ITEM}(?:\s*{_TIMES}\s*{_ITEM}){{1,5}}"
_FINAL = rf"(?P<result>{_NUMBER})\s*(?P<unit>{_MASS})(?!\s*/)"
_LEFT = r"(?<![\w.,^])"
_DIRECT = re.compile(_LEFT + rf"(?P<expression>{_PRODUCT})\s*[=≈]\s*{_FINAL}", re.I)
_REVERSE = re.compile(_LEFT + rf"{_FINAL}\s*=\s*(?P<expression>{_PRODUCT})(?!\w|[.,]\d)", re.I)
_VALUE = re.compile(_NUMBER)
_MARK = re.compile(r"(?<!\w)(?:[A-Za-zА-Яа-яЁё]{1,4}(?:[._]\w{1,8})?)\s*=\s*"
                   r"<[ \t]*(?:[а-яёa-z][^<>\n]{0,160}|…|\.{2,}|_+|\?+)?[ \t]*>", re.I)
_CONTEXT = re.compile(
    r"""\b(?:ошибочн\w*|неверн\w*|неправильн\w*|ошибк\w*|исправить|вместо|было(?=\s*(?:[:«„“‘'"]|$))|опечатк\w*|"""
    r"не\s+(?:подтвержда\w*|соответству\w*|сходится|верно|применять|использовать))\b", re.I)
_STOP = re.compile(
    r"[;!?\n]|(?<!\d)[.](?!\d)|\b(?:стало|теперь|взамен|исправлено|исправили|принят[аоы]?|"
    r"да[её]т|результат|верно|правильно|ошибки\s+в\s+названии)\b", re.I)
_ORIGINAL = re.compile(r"\b(?:исходн\w*|в\s+томе|в\s+проекте|в\s+источнике|цитат\w*|напечатан\w*)\b", re.I)
_EXPLANATION = re.compile(
    r"""\s*[»”"“’']?\s*[,:\-–—]?\s*"""
    r"(?:(?:это|что|является|арифметическ\w*)\s+){0,3}"
    r"(?:неверн|ошибочн|неправильн|ошибк|не\s+(?:подтвержд|соответств|сходится))", re.I)
_NEXT = re.compile(
    r"""^\s*[»”"“’']?\s*\.\s*(?:(?:это|в\s+этой\s+записи)\s+(?:арифметическая\s+)?"""
    r"(?:ошибка\b|неверно\b)|ошибка\s+(?:умножения|вычисления|подсч[её]та)\b)", re.I)
_ADOPTED = re.compile(
    r"""^\s*[»”"“’']?\s*[.,;:—–-]?\s*принима\w*\s+(?:это\s+)?"""
    r"(?:равенство|произведение|выражение)\s+без\s+изменений", re.I)


def _reported(text, hit):
    before = text[max(0, hit.start()-110):hit.start()]
    after = text[hit.end():hit.end()+90]
    left = _STOP.split(before)[-1]
    quote = left.rstrip().endswith(("«", '"', "“", "„", "‘", "'")) and _ORIGINAL.search(left)
    if _ADOPTED.match(after):
        return False
    return bool(quote or _CONTEXT.search(left) or _EXPLANATION.match(after) or _NEXT.match(after))


def _incomplete(text, hit):
    # Не вычисляем хвост более длинного выражения или часть составного числа.
    prefix = text[max(0, hit.start()-90):hit.start()]
    left = prefix.rstrip()
    right = text[hit.end():hit.end()+40].lstrip()
    if re.search(r"(?:^|\n)[ \t]*-[ \t]+$", prefix) or re.search(
            r"\b(?:п\.|пункт|табл\.|раздел)\s*\d+(?:\.\d+)*\s+$", prefix, re.I):
        left = ""
    return (re.search(r"(?:\d|[+*/÷×·⋅∙^−-]|\d\s*[хXxХ])$", left)
            or re.match(r"(?:[+*/÷×·⋅∙^=]|[хXxХ]\s*\d|[−-]\s*\d)", right))


def _decimal(value):
    return Decimal(value.replace(",", "."))


def _mismatch(text):
    if "=" not in text and "≈" not in text:
        return ""
    for pattern in (_DIRECT, _REVERSE):
        for hit in pattern.finditer(text):
            if _incomplete(text, hit) or _reported(text, hit):
                continue
            product = hit["expression"]
            units = re.findall(rf"({_MASS})\s*/", product, re.I)
            kg = hit["unit"].lower() == "кг"
            if len(units) > 1 or any((u.lower() == "кг") != kg for u in units):
                continue
            with localcontext() as ctx:
                ctx.prec = 180
                value = Decimal(1)
                for number in _VALUE.findall(product):
                    value *= _decimal(number)
                stated = _decimal(hit["result"])
                if value.quantize(stated, rounding=ROUND_HALF_UP) == stated:
                    continue
                actual = format(value, "f").replace(".", ",")
                return (f"проверить умножение «{hit[0]}». По указанным множителям получается "
                        f"{actual} {hit['unit']}. Сверьте исходные данные и округление")
    return ""


def field_problem(value, label):
    if not isinstance(value, str) or not any(sign in value for sign in ("=", "≈")):
        return ""
    text = value.replace("\u00ad", "").replace("\u200b", "")
    if issue := _mismatch(text):
        return f"в поле «{label}» {issue}"
    if "<" in text:
        for mark in _MARK.finditer(text):
            if not _reported(text, mark):
                return f"в поле «{label}» заполнить «{mark[0]}» по проверенному источнику и сверить расчёт"
    return ""


def reasons(answer, text, edits):
    if reason := field_problem(text, "Ответ"):
        yield reason
    if not answer.get("no_change"):
        for token, _, shall in edits:
            label = "Стало" + (f" · том {token}" if token else "")
            if reason := field_problem(shall, label):
                yield reason


def reason(answer):
    from .answer_changes import _edits
    from ..answer_fields import answer_value
    from ..pipeline.block1_answers import _draft_answer
    return next(reasons(answer, _draft_answer(answer_value(answer)), _edits(answer)), "")
