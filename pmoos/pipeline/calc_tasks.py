"""Правка задания без изменения ответа, подмены расчёта или номеров источников."""
from __future__ import annotations

import re
from datetime import datetime

from .calc_text import display

# Номера из явного перечня ИЗА. Не собираем все числа, даты, номера приказов,
# листов или веществ, встретившиеся в замечании. Начальные нули значимы.
_LABEL = re.compile(
    r"\b(?:ИЗА(?:В)?|источник(?:ов|а|и|у|е|ам|ами|ах)?\s+"
    r"(?:выброс(?:ов|а)?(?:\s+в\s+атмосферу)?|загрязнения\s+атмосферы))"
    r"(?:\s+ДЭС)?\s*[:(]?\s*(?:с\s+)?(?:№{1,2}|N(?:o|°)?\.?)?\s*", re.I)
_NUM = re.compile(r"[0-9]{4,6}(?!\w|[./][0-9]|,(?![0-9]{4,6}\b)[0-9])"
                  r"(?!\s*(?:год\w*\b|гг?\.(?:\s|$)|[мm][²³23]?/))", re.I)
_NEXT = re.compile(r"(?:\s*(?:[,;]\s*(?:и\s+)?|(?:и|или)\s+)(?:№{1,2}|N(?:o|°)?\.?)?"
                   r"|\s+(?:№{1,2}|N(?:o|°)?\.?))\s*", re.I)
_RANGE = re.compile(r"\s*(?:[-‐−–—…]|по\b)\s*(?:№\s*)?(?=[0-9])", re.I)


def identifiers(text):
    """Только однозначно заданные числовые группы. Не дополняем открытые диапазоны."""
    values = {}
    for label in _LABEL.finditer(text):
        i = label.end()
        while item := _NUM.match(text, i):
            n = item[0]
            i = item.end()
            if span := _RANGE.match(text, i):
                last = _NUM.match(text, span.end())
                if not last or len(n) != len(last[0]) or not 0 <= int(last[0])-int(n) <= 100:
                    return []
                for number in range(int(n), int(last[0])+1):
                    values[str(number).zfill(len(n))] = None
                i = last.end()
            else:
                values[n] = None
            if len(values) > 200:
                return []
            sep = _NEXT.match(text, i)
            if not sep:
                break
            i = sep.end()
    return list(values)


def compare(a):
    task = display(a.get("calc_task") or "")
    if not task:
        return {}
    need = identifiers(str(a.get("remark") or ""))
    if not need:
        return {}
    actual = identifiers(task)
    missing = [v for v in need if v not in actual]
    extra = [v for v in actual if v not in need]
    return dict(expected=need, actual=actual, missing=missing, extra=extra)


def problem(a):
    """Сравнение списков не заменяет проверку периода, названия работ и параметров."""
    diff = compare(a)
    if not diff or not diff["actual"] or not diff["missing"]:
        return ""
    text = "сверить номера ИЗА. В задании расчётчику отсутствуют номера из замечания — " + ", ".join(diff["missing"])
    if diff["extra"]:
        text += ". Проверьте также дополнительные номера"
    return text + ". Сопоставьте источники с таблицей исходных данных."


def for_work(a):
    """В рабочих файлах исключаем спорное поручение, оставляем действие для проверки."""
    diff = compare(a)
    if diff and diff["actual"] and diff["missing"]:
        return ("Задание приостановлено. Сверьте номера ИЗА. В задании нет указанных в замечании "
                + ", ".join(diff["missing"]) + ". Откройте карточку и проверьте перечень до передачи на расчёт.")
    return display(a.get("calc_task") or "")


def history(a):
    rows = a.get("calc_history") or []
    if not isinstance(rows, list):
        return []
    return [dict(text=display(r.get("text") or ""), at=str(r.get("at") or ""),
                 manual=bool(r.get("manual")), proposal=bool(r.get("proposal"))) for r in rows if isinstance(r, dict)]


def remember(a, previous):
    rows = a.setdefault("calc_history", [])
    if not isinstance(rows, list):
        raise ValueError("Не удалось прочитать историю задания. Проверьте копию проекта.")
    rows.append(dict(text=previous or "", at=datetime.now().astimezone().isoformat(timespec="seconds"),
                     manual="calc_task" in (a.get("expert_fields") or ())))


def keep_after_search(old, new):
    """Повторный поиск предлагает ответ. Специалист выбирает задание отдельно."""
    from copy import deepcopy
    if "calc_task" not in (old.get("expert_fields") or ()):
        return
    previous = old.get("calc_history") or []
    if not isinstance(previous, list):
        raise ValueError("Не удалось прочитать историю задания. Проверьте копию проекта.")
    rows = deepcopy(previous)
    offered = new.get("calc_task") or ""
    chosen = old.get("calc_task") or ""
    if display(offered) and display(offered) != display(chosen):
        rows.append(dict(text=offered, proposal=True, manual=False, at=new.get("generated_at") or ""))
    new.update(calc_task=deepcopy(chosen), expert_fields=["calc_task"], calc_history=rows)
    ai = dict(new.get("ai_text") or {})
    ai.pop("calc_task", None)
    if "calc_task" in (old.get("ai_text") or {}):
        ai["calc_task"] = deepcopy(old["ai_text"]["calc_task"])
    if ai or "ai_text" in new:
        new["ai_text"] = ai
    # До новой сверки не выдаём предупреждения от предложенного задания за
    # результат проверки ручного и не теряем его действующие предупреждения.
    side = dict(new.get("unsupported_numbers_side") or {})
    side.pop("calc_task", None)
    old_numbers = (old.get("unsupported_numbers_side") or {}).get("calc_task")
    if old_numbers:
        side["calc_task"] = deepcopy(old_numbers)
    new["unsupported_numbers_side"] = side or None
    entities = list(new.get("unsupported_entities") or [])
    for label in old.get("unsupported_entities") or []:
        if label not in entities and str(label) in display(chosen):
            entities.append(label)
    if entities:
        new["unsupported_entities"] = entities
