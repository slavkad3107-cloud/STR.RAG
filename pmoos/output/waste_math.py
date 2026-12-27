"""Сверка арифметики одной разобранной таблицы бытовых отходов."""
from __future__ import annotations

import re
from fractions import Fraction


_FIELDS = (("V", "Объём", "м³"), ("M", "Масса", "т"))
_UNITS = {"рабочие": "на1рабочего", "сотрудники": "на1сотрудника"}


def _places(text: str) -> int:
    return len(text.replace(",", ".").partition(".")[2])


def _number(row: dict, key: str, *, integer: bool = False) -> Fraction:
    text = row.get(key)
    pattern = r"[0-9]+" if integer else r"[0-9]+(?:[.,][0-9]+)?"
    if not isinstance(text, str) or len(text) > 64 or not re.fullmatch(pattern, text):
        raise ValueError(f"В графе {key} требуется одно неотрицательное число. Сверьте ячейку с PDF.")
    if "precision" in row:
        p = row["precision"]
        if not isinstance(p, dict) or type(p.get(key)) is not int or p[key] != _places(text):
            raise ValueError(f"Разрядность {key} не совпадает с печатным числом. Прочитайте таблицу заново.")
    return Fraction(text.replace(",", "."))


def _ratio(row: dict) -> tuple[int, int]:
    k = row.get("K")
    if not isinstance(k, str) or not re.fullmatch(r"[0-9]{1,64}/[0-9]{1,64}", k):
        raise ValueError("Для K нужна дробь с целыми числителем и знаменателем.")
    numerator, denominator = map(int, k.split("/"))
    if not numerator or not denominator:
        raise ValueError("Числитель и знаменатель коэффициента K должны быть положительными.")
    printed = row.get("K_printed", "")
    if not isinstance(printed, str):
        raise ValueError("Проверьте значение K после знака равенства.")
    if len(printed) > 64:
        raise ValueError("Слишком длинная запись K после знака равенства.")
    raw = row.get("K_raw")
    left, right = k.split("/")
    expected = left + r"\s*/\s*" + right + (r"\s*=\s*" + re.escape(printed) if printed else "")
    if "K_raw" in row and (not isinstance(raw, str) or not re.fullmatch(expected, raw.strip())):
        raise ValueError("Дробь и напечатанное значение K не совпадают с исходной ячейкой.")
    return numerator, denominator


def _round(value: Fraction, places: int) -> Fraction:
    """До ближайшего, на середине вверх. Все величины здесь неотрицательны."""
    scale = 10 ** places
    return Fraction((2 * value.numerator * scale + value.denominator) // (2 * value.denominator), scale)


def _show(value: Fraction, places: int) -> str:
    rounded = _round(value, places)
    digits = str(int(rounded * 10 ** places)).zfill(places + 1)
    return digits[:-places] + "," + digits[-places:] if places else digits


def _sum_note(rows: list[dict], values: list[dict], total: dict, mode: str) -> str:
    raw, rounded, printed = [], [], []
    for key, _, unit in _FIELDS:
        final = sum(v[key] for v in values)
        by_row = sum(_round(v[key], _places(r[key])) for v, r in zip(values, rows))
        p = _places(total[key])
        raw.append(f"{_show(final, p)} {unit}")
        rounded.append(f"{_show(by_row, p)} {unit}")
        printed.append(f"{total[key]} {unit}")
    note = (f"{mode} без округления строк получается {' и '.join(raw)}. "
            f"В итоговой строке напечатано {' и '.join(printed)}.")
    if raw != rounded:
        note += f" Если сначала округлить строки до разрядов таблицы, получится {' и '.join(rounded)}."
    return note


def _rounding_example(rows: list[dict], factors: list[dict], total: dict, k: Fraction) -> str:
    """Только числовая совместимость всей таблицы с промежуточным округлением K."""
    truncated = Fraction((k * 100) // 1, 100)
    for candidate, rule in ((_round(k, 2), "округлении"), (truncated, "усечении")):
        if candidate == k or not candidate:
            continue
        values = [{key: scale * candidate for key, scale in f.items()} for f in factors]
        if not all(_round(v[key], _places(r[key])) == _number(r, key)
                   for r, v in zip(rows, values) for key in ("V", "M")):
            continue
        note = (f"При {rule} K до сотых ({_show(candidate, 2)}) воспроизводятся объёмы и массы "
                "в строках. По этому совпадению нельзя установить методику автора.")
        if rule == "усечении":
            note += f" Округление до ближайшей сотой даёт {_show(k, 2)}."
        return note + " " + _sum_note(rows, values, total, f"При K = {_show(candidate, 2)}")
    return ""


def _density_match(row, rows):
    """Гипотеза для проверки формулы, только внутри одной сопоставимой таблицы."""
    v, m, rho = (_number(row, k) for k in ("V", "M", "rho"))
    places = _places(row["M"])
    # Учитываем последние разряды обоих печатных результатов. Если интервалы
    # соприкасаются, оставляем возможность округления со своей плотностью.
    margin = (Fraction(1, 10**places) + rho/Fraction(10**_places(row["V"]))) / 2
    if not v or not m or abs(v*rho-m) <= margin:
        return ""
    matches = {}
    for candidate in rows:
        other = _number(candidate, "rho")
        if other > 0 and other != rho and _round(v*other, places) == m:
            matches.setdefault(other, []).append(candidate)
    if len(matches) != 1:
        return ""
    value, sources = next(iter(matches.items()))
    source = sources[0]
    where = f"строки «{source['role']}»" if len(sources) == 1 else "других строк"
    return (f"{row['role']}. По напечатанному объёму {row['V']} м³ и своей плотности "
            f"{row['rho']} т/м³ получается {_show(v*rho, places)} т. Масса из PDF воспроизводится "
            f"с плотностью из {where} при округлении до разрядов таблицы "
            f"({row['V']} × {source['rho']} ≈ {_show(v*value, places)} т). "
            "Проверьте ссылку на ячейку плотности и исходный объём. Совпадение не доказывает причину.")


def _volume_match(rows, total, exact):
    """Когда напечатанный итог согласуется с пересчитанной строкой объёма."""
    changed = []
    terms = []
    for row, values in zip(rows, exact):
        rounded = _round(values["V"], _places(row["V"]))
        if rounded != _number(row, "V"):
            changed.append(row)
        terms.append(rounded)
    value, places = _number(total, "V"), _places(total["V"])
    actual = sum(_number(r, "V") for r in rows)
    if len(changed) != 1 or _round(actual, places) == value or _round(sum(terms), places) != value:
        return ""
    expr = " + ".join(_show(n, _places(row["V"])) for n, row in zip(terms, rows))
    return (f"Итог объёма. Напечатанные строки дают {_show(actual, places)} м³. "
            f"Если для строки «{changed[0]['role']}» взять объём по дроби K с округлением "
            f"до точности ячейки, получается итог из PDF ({expr} ≈ {total['V']} м³). "
            "Сверьте исходную формулу и перенос значения в строку.")


def calculate(table: dict) -> dict:
    """Получить проверки и оговорки. Вход — одна таблица waste_tables.extract без issues."""
    if not isinstance(table, dict) or table.get("issues", []) != []:
        raise ValueError("Перед расчётом устраните неоднозначность чтения таблицы.")
    rows, total = table.get("rows"), table.get("total")
    if not isinstance(rows, list) or not rows or not isinstance(total, dict):
        raise ValueError("Нужны строки расчёта и итог одной таблицы.")
    checks, notes = [], []

    def check(label: str, row: dict, key: str, value: Fraction, unit: str, basis: str) -> None:
        expected = _number(row, key)
        p = _places(row[key])
        checks.append(dict(label=label, printed=row[key], calculated=_show(value, p),
                           unit=unit, ok=_round(value, p) == expected, basis=basis))

    roles, days = set(), set()
    exact, decimal, factors, ratios = [], [], [], []
    days_match = True
    for r in rows:
        if not isinstance(r, dict) or not isinstance(r.get("role"), str):
            raise ValueError("Для каждой строки нужна категория работников.")
        role = r["role"].casefold()
        unit = r.get("unit")
        if (role not in _UNITS or not isinstance(unit, str)
                or "".join(unit.casefold().split()) != _UNITS[role]):
            raise ValueError("Категория работников и расчётная единица не согласованы.")
        if role in roles:
            raise ValueError("Повтор категории работников. Уточните состав строк до расчёта.")
        roles.add(role)
        title = r["role"]
        n, m = _number(r, "N"), _number(r, "people", integer=True)
        rho, d = _number(r, "rho"), _number(r, "days", integer=True)
        if not rho or not d:
            raise ValueError("Плотность и число рабочих дней должны быть положительными.")
        if not n or not m:
            notes.append(f"{title}. Норма или число расчётных единиц равны нулю. Проверьте исходные данные.")
        days.add(d)
        top, bottom = _ratio(r)
        ratios.append((top, bottom))
        k = Fraction(top, bottom)
        check(f"{title}. Рабочие дни", r, "days", Fraction(top), "дн.", f"Числитель дроби {r['K']}")
        days_match = days_match and top == d
        scales = {"V": n * m, "M": n * m * rho}
        factors.append(scales)
        variants = [("по дроби K", k, f"({r['K']})", exact)]
        if r.get("K_printed"):
            kp = _number(r, "K_printed")
            check(f"{title}. K после знака равенства", r, "K_printed", k, "", r["K"])
            variants.append(("по напечатанному K", kp, r["K_printed"], decimal))
        for label, coefficient, text, results in variants:
            values = {key: scale * coefficient for key, scale in scales.items()}
            results.append(values)
            for key, name, u in _FIELDS:
                expr = f"{r['N']} × {r['people']} × {text}"
                if key == "M":
                    expr += f" × {r['rho']}"
                check(f"{title}. {name} {label}", r, key, values[key], u, expr)
        check(f"{title}. Масса по напечатанному объёму", r, "M", _number(r, "V") * rho,
              "т", f"{r['V']} × {r['rho']}")

    for key, name, u in _FIELDS:
        check(f"{name}. Сумма напечатанных строк", total, key, sum(_number(r, key) for r in rows),
              u, " + ".join(r[key] for r in rows))
    daily = [total.get(key + "_per_day", "") for key in ("V", "M")]
    if not all(isinstance(v, str) for v in daily) or bool(daily[0]) != bool(daily[1]):
        raise ValueError("Суточные значения объёма и массы должны быть указаны вместе.")
    if not days_match or len(days) != 1:
        notes.append("Рабочие дни различаются в строках или не совпадают с числителем K. "
                     "Уточните общий период. Суточные значения не проверены.")
    if daily[0]:
        for key, name, u in _FIELDS:
            _number(total, key + "_per_day")
            if days_match and len(days) == 1:
                d = next(iter(days))
                check(f"{name} в день", total, key + "_per_day", _number(total, key) / d,
                      u + "/день", f"{total[key]} / {d}")
    if len(set(ratios)) > 1:
        notes.append("В строках разные числители или знаменатели K. Сверьте базу расчёта каждой категории.")
    if decimal and len(decimal) != len(rows):
        notes.append("Значение K после знака равенства есть лишь в части строк. "
                     "Общий итог по такому K не вычислялся.")
    for values, mode in ((exact, "По дроби K"), (decimal, "По напечатанному K")):
        if len(values) == len(rows):
            notes.append(_sum_note(rows, values, total, mode))
    if (not decimal and days_match and len(set(ratios)) == 1
            and any(_round(v[t], _places(r[t])) != _number(r, t)
                    for r, v in zip(rows, exact) for t in ("V", "M"))):
        note = _rounding_example(rows, factors, total, Fraction(*ratios[0]))
        if note:
            notes.append(note)
    notes.append("Каждый результат округлён до разрядов соответствующей ячейки, на середине вверх. "
                 "Объём и массу по формуле считали за период без промежуточных округлений.")
    notes.append("Сверены только печатные числа. Проверьте состав работников, дни, нормы, плотности "
                 "и порядок округления по исходной ведомости.")
    findings = []
    if (len(rows) > 1 and days_match and len(set(ratios)) == 1
            and len({_number(r, "K_printed") if r.get("K_printed") else None for r in rows}) == 1
            and all(_number(r, "N") and _number(r, "people") for r in rows)):
        findings = [s for r in rows if (s := _density_match(r, rows))]
        reconciliation = _volume_match(rows, total, exact)
        if reconciliation:
            findings.append(reconciliation)
    return dict(checks=checks, notes=notes, findings=findings)
