"""Несколько явно выбранных абзацев одной ручной правки в неизменной редакции Word."""
from __future__ import annotations

from collections import Counter
import re

from .manual_review import STALE


def items(target):
    """Старые одиночные задания сохраняют формат. Группу старая программа не примет за один абзац."""
    if target is None:
        return []
    if not isinstance(target, dict):
        raise ValueError(STALE)
    if "items" in target:
        group = target["items"]
        if set(target) != {"items"} or not isinstance(group, list) or len(group) < 2:
            raise ValueError(STALE)
    else:
        group = [target]
    seen = set()
    for part in group:
        if (not isinstance(part, dict) or "items" in part or type(part.get("index")) is not int
                or part["index"] < 0 or part["index"] in seen
                or not all(isinstance(part.get(k), str) and part[k].strip() for k in ("place", "before", "after"))
                or part["before"].strip() == part["after"].strip()):
            raise ValueError(STALE)
        seen.add(part["index"])
    return list(group)


def change(targets, ri, action, original, new):
    """Идентификатор места — индекс исходного w:p в выданной редакции, не номер в списке."""
    key = str(ri)
    old = items(targets.get(key))
    if action == "append":
        if not old or original is not None:
            raise ValueError(STALE)
        group = old + [new]
    else:
        if original is None:
            if len(old) > 1:
                raise ValueError("Выберите конкретное место. В этой строке несколько заданий.")
            if not old and action == "clear":
                raise ValueError(STALE)
            group = [new] if action == "target" else []
        else:
            if type(original) is not int or not any(p["index"] == original for p in old):
                raise ValueError(STALE)
            group = [p for p in old if p["index"] != original]
            if action == "target":
                group.append(new)
    assigned = {p["index"] for k, t in targets.items() if k != key for p in items(t)}
    for entry in group:
        if entry["index"] in assigned:
            raise ValueError("Для этого абзаца уже есть задание в другом замечании. Сверьте оба замечания.")
    if len({p["index"] for p in group}) != len(group):
        raise ValueError("Этот абзац уже выбран. Измените существующее задание или выберите другое место.")
    group.sort(key=lambda t: t["index"])
    if len(old) == len(group) and all(
            all(a[k] == b[k] for k in ("index", "place", "before", "after"))
            for a, b in zip(old, group)):
        raise ValueError("Это задание уже сохранено.")
    if not group:
        targets.pop(key)
        return
    value = group[0] if len(group) == 1 else {"items": group}
    items(value)
    targets[key] = value


def validate(targets, rows):
    seen = set()
    for ri, target in targets.items():
        if (not ri.isdecimal() or str(int(ri)) != ri or rows[int(ri)]["mode"] != "manual"
                or target is None):
            raise ValueError(STALE)
        for part in items(target):
            if part["index"] in seen:
                raise ValueError(STALE)
            seen.add(part["index"])


def flatten(plan):
    """Проверить все места за один проход, в том числе коллизии с чужими замечаниями."""
    for group, row in enumerate(plan):
        if "_sites" not in row:
            yield row
            continue
        for part in row["_sites"]:
            yield dict(row, was=part["before"], shall=part["after"], _target_index=part["index"],
                       _address_group=group)


def text(group, field):
    if not group:
        return ""
    if len(group) == 1:
        return group[0].get(field, "")
    if field == "place":
        return ", ".join(p["place"] for p in group)
    return "\n\n".join(f"{p['place']}\n{p.get(field) or '—'}" for p in group)


def combine(fragments):
    count = sum(x["match"] is True for x in fragments)
    complete = count == len(fragments)
    reason = f"Совпали все места ({count})." if complete else (
        f"Совпало мест {count} из {len(fragments)}. Проверьте каждое место до согласования.")
    if not complete:
        reason += " " + next((p["reason"] for p in fragments if not p["match"] and p.get("reason")), "")
    return dict(match=complete, reason=reason, fragments=fragments,
                **{k: text(fragments, k) for k in ("place", "before", "after")})


def compare(src, dst, plan):
    from .docx_compare import compare_docx
    checked = compare_docx(src, dst, list(flatten(plan)))
    results = checked["rows"]
    pos, rows = 0, []
    for row in plan:
        sites = row.get("_sites")
        if not sites:
            rows.append(results[pos])
            pos += 1
            continue
        fragments = []
        for site in sites:
            part = results[pos]
            pos += 1
            if (part["match"] and any(part[key] != site[key] for key in ("place", "before", "after"))):
                raise ValueError(STALE)
            fragments.append(dict(part, index=site["index"]))
        rows.append(combine(fragments))
    if pos != len(results):
        raise ValueError(STALE)
    return dict(checked, rows=rows)


def consistent(target, result):
    group = items(target)
    fragments = result.get("fragments")
    if len(group) < 2:
        return fragments is None
    if not isinstance(fragments, list) or len(fragments) != len(group):
        return False
    for part, fragment in zip(group, fragments, strict=True):
        if (not isinstance(fragment, dict) or type(fragment.get("match")) is not bool
                or type(fragment.get("index")) is not int or fragment["index"] != part["index"]
                or fragment["match"] and any(part[k] != fragment.get(k) for k in ("place", "before", "after"))):
            return False
    return all(result.get(k) == v for k, v in combine(fragments).items())


def _reused(before, after):
    """Сохранённое значение нельзя повторно использовать в другом месте без сверки."""
    numbers = re.compile(r"\d+(?:[.,]\d+)?")
    old, new = numbers.findall(before), numbers.findall(after)
    common = set(old) & set(new)
    if not common:
        return False
    counts = Counter(old)
    if any(n > counts[v] for v, n in Counter(new).items() if v in common):
        return True
    remaining = iter(old)
    return any(v not in remaining for v in new if v in common)


def _pending(value):
    from .answer_pending import pending_reason
    # Не терять пометку в середине склеенного из строк текста.
    if re.search(r"\bправка\s+не\s+завершена\b", value, re.I):
        return "завершить правку и убрать пометку «Правка не завершена»"
    return pending_reason({"answer": value})


def content_issues(answer, part):
    """Результат сверки файла подтверждает место, но не введённые вручную значения."""
    from .calculation_guard import loss
    from ..pipeline.source_context import check_values
    from ..pipeline.source_scope import targets
    sources = answer.get("sources") or []
    files = targets(answer, [s.get("file") for s in sources if isinstance(s, dict)])

    def problems(value):
        # Число и единица могут оказаться на разных строках, но границы
        # абзацев важны для отрицаний и пометок о неготовности.
        return check_values(sources, "", "", value.replace("\n", " "), {}, files,
                            answer.get("remark") or "", individual=True, paragraphs=value)

    findings = []
    # Объединяем только соседние абзацы. Номер письма, числовое значение
    # и единица измерения после конверсии PDF могут находиться на разных строках.
    groups = []
    for row in part.get("fragments") or [part]:
        if (not groups or "index" not in row or row["index"] != groups[-1][-1]["index"] + 1):
            groups.append([])
        groups[-1].append(row)
    for group in groups:
        before = "\n".join(x["before"] for x in group)
        after = "\n".join(x["after"] for x in group)
        label = f"Том {part['token']}, {text(group, 'place')}."
        if reason := loss(before, after):
            findings.append(f"{label} В файле Word нужно {reason}.")
        try:
            old = before.replace("\n", " ")
            new = after.replace("\n", " ")
            previous = set(problems(before))
            current = problems(after)
            added = [reason for reason in current if reason not in previous]
            if not added and current and _reused(old, new):
                added.append("Изменились порядок или количество повторов чисел. " + current[0])
            for entry in [*group, {"before": old, "after": new}]:
                reason = _pending(entry["after"])
                if reason and reason != _pending(entry["before"]):
                    added.append("В тексте Word требуется " + reason + ".")
            added = list(dict.fromkeys(added))
            for reason in added[:6]:
                findings.append(f"{label} Проверьте текст Word. {reason}")
            if len(added) > 6:
                findings.append(f"{label} Других расхождений — {len(added)-6}.")
        except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
            findings.append(f"Том {part['token']}. Не удалось сверить исправленный текст с источниками.")
    return findings
