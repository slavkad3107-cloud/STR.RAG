"""Сверка расчётных листов «Сварка» и приложения УПРЗА в пределах одного PDF.

Номер варианта в расчёте и номер ИЗА — разные реквизиты. Сопоставление
подсказывает, что проверить при переносе, и не подменяет исходные таблицы.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
import re

from . import source_emissions as air

_NUM = re.compile(r"[0-9]{1,10}(?:[.,][0-9]{1,12})?")
_FIXED = re.compile(r"[0-9]{1,10}[.,][0-9]{1,12}")
_ID = re.compile(r"[0-9]{4}")
_CALC = re.compile(
    r"Площадка: (\d+) Цех: (\d+) Вариант: ([0-9]{4}) Название источника выбросов: "
    r"[^:]{1,100} Операция: №\s*\d+ (сварка|резка) Результаты расч[её]тов Код Название вещества "
    r"Без уч[её]та очистки Очистка \([^)]{1,8}\) С уч[её]том очистки г/с т/год % г/с т/год$", re.I)
_PARAMS = ("Код в-ва Наименование вещества Выброс, (г/с) Выброс, (т/г) F Лето Зима "
           "Cm/ПДК Xm Um Cm/ПДК Xm Um")
_TOTAL = ("№ пл. № цех. № ист. Тип F Макс. выброс (г/с) Валовый выброс (т/г) "
          "Средний выброс (г/с)")
_OPERATIONS = {"сварка": "сварка", "сварочные работы": "сварка", "резка": "резка"}
_START = "Расчет произведен программой «Сварка»"


def _num(value):
    return Decimal(value.replace(",", "."))


def _flat(text):
    return " ".join(text.split())


def _cells(text):
    return [s.strip() for s in text.splitlines() if s.strip()]


def _substance(text):
    """Точное название либо явно известные варианты одного названия."""
    key = _flat(text.replace("- ", "")).casefold()
    return {
        "хром (в пересчете на хрома (vi) оксид)": "хрома (vi) оксид",
        "азота диоксид (двуокись азота; пероксид азота)": "азот (iv) оксид (азота диоксид)",
        "углерода оксид (углерод окись; углерод моноокись; угарный газ)": "углерод оксид",
        "марганец и его соединения (в пересчете на марганец (iv) оксид)": "марганец и его соединения",
    }.get(key, key)


def _records(cells, width):
    """Код, название в одну или несколько строк, ровно width числовых полей."""
    i = 0
    while i < len(cells) and _ID.fullmatch(cells[i]):
        code = cells[i]
        i += 1
        start = i
        while i < len(cells) and i - start < 4 and not _NUM.fullmatch(cells[i]):
            if not re.search("[а-яё]", cells[i], re.I) or ":" in cells[i]:
                return
            i += 1
        name = " ".join(cells[start:i])
        values = cells[i:i+width]
        if not name or len(values) != width or not all(_NUM.fullmatch(s) for s in values):
            return
        # У каждого следующего вещества четырёхзначный код. Если колонка
        # потеряна, он не должен становиться последним числом предыдущего.
        if width == 9:
            if not re.fullmatch(r"[1-3]", values[2]):
                return
            decimal_cells = values[:2] + values[3:]
        else:
            decimal_cells = values
        if not all(_FIXED.fullmatch(s) for s in decimal_cells):
            return
        i += width
        if i < len(cells) and _NUM.fullmatch(cells[i]) and not _ID.fullmatch(cells[i]):
            return
        yield code, _substance(name), values


def _calculation(text):
    if (text.count(_START) != 1 or text.count("Вариант:") != 1
            or text.count("Операция:") != 1 or text.count("Результаты расчетов") != 1):
        return
    cells = _cells(text)
    if "Расчетные формулы" not in cells:
        return
    stop = cells.index("Расчетные формулы")
    start = next((i for i in range(stop) if _ID.fullmatch(cells[i])), None)
    if not start or not (m := _CALC.search(" ".join(cells[:start]))):
        return
    site, shop, number, operation = m.groups()
    for code, name, (raw_g, raw_t, cleaning, rate, mass) in _records(cells[start:stop], 5):
        if (_num(cleaning) >= 100 or _num(rate) > _num(raw_g) or _num(mass) > _num(raw_t)
                or _num(cleaning) == 0 and (_num(raw_g) != _num(rate) or _num(raw_t) != _num(mass))):
            continue
        yield (number, code), (name, operation.lower(), site, shop, rate, mass)


def _stamp(text):
    from .uprza_emissions import _ungarble
    labels = re.findall(r"(?<!\S)([\w./-]+/ООС)\s+Лист\b", _ungarble(text))
    return labels[0] if len(labels) == 1 else None


def _construction(text):
    title = _flat(text)
    if ("УПРЗА" not in title or title.count("ВИД:") != 1 or title.count("ВР:") != 1
            or not re.search(r"(?im)^[ \t]*ВИД: \d+, строительство[ \t]*\r?\n[ \t]*ВР: \d+,", text)):
        return None
    match = re.search(r"Предприятие: (\d+), (.{1,190}?) Город:", title)
    view = re.search(r"ВИД: (\d+), [^,]+ ВР: (\d+),", title)
    stamp = _stamp(text)
    if match and view and stamp:
        return (stamp, *match.groups(), *view.groups())
    return None


def _parameters(text):
    first = air._ROW.search(text)
    if not first or not air._header(text[:first.start()], complete=True):
        return
    site = re.search(r"№ пл\.: (\d+), № цеха: (\d+)$", _flat(text[:first.start()]))
    if not site:
        return
    stop = re.search(r"(?im)^\s*(?:№ пл\.|таблица|приложение|параметры|итоги|ВИД:)", text[first.start():])
    block = text[first.start():first.start()+stop.start()] if stop else text[first.start():]
    for match in air._ROW.finditer(block):
        operation = _OPERATIONS.get(_flat(match["name"]).lower())
        if not operation:
            continue
        cells = _cells(block[match.end():])
        pos = next((i for i, t in enumerate(cells[:24]) if _ID.fullmatch(t)), None)
        if not pos or " ".join(cells[:pos]) != _PARAMS:
            continue
        for code, name, values in _records(cells[pos:], 9):
            yield (match["number"], code), (name, operation, *site.groups(), values[0], values[1])


def _totals(text):
    for part in text.split("Вещество:")[1:]:
        head, sep, body = _flat(part).partition(_TOTAL)
        # Итог бывает на следующей странице. Читаем только целые строки
        # с явным заголовком этого листа, продолжение следующего не добавляем.
        if not sep or not _ID.fullmatch(head[:4]) or head[4:5] != " ":
            continue
        data = body.partition("Итого:")[0].split()
        if not data or len(data) % 8 or not all(_NUM.fullmatch(v) for v in data):
            continue
        if any(not _ID.fullmatch(data[i+2]) or not all(_FIXED.fullmatch(n) for n in data[i+5:i+8])
               for i in range(0, len(data), 8)):
            continue
        for i in range(0, len(data), 8):
            site, shop, number, _, _, rate, mass, _ = data[i:i+8]
            yield (number, head[:4]), (_substance(head[5:]), site, shop, rate, mass)


def check_document(units):
    """Сравниваем только страницы файла. Не склеиваем разные листы, формы и годы."""
    counts = Counter(page for page, _, tab, _ in units if not tab and type(page) is int)
    pages = {n: t for n, t, tab, loc in units if not tab and type(n) is int and n > 0
             and counts[n] == 1 and loc == f"стр. {n}" and isinstance(t, str)}
    calc, params, totals = defaultdict(list), defaultdict(list), defaultdict(list)
    reasons, compared, issues = [], [], []
    for page, text in pages.items():
        if _START in text:
            got = list(_calculation(text))
            if not got:
                reasons.append(f"PDF {page} — не удалось разобрать расчёт «Сварка».")
            for key, row in got:
                calc[key].append((page, row))
        if ("Параметры источников выбросов" not in text and "Выбросы источников по веществам" not in text):
            continue
        if not (period := _construction(pages.get(page-1, ""))):
            continue
        for key, row in _parameters(text):
            params[key].append((page, period, row))
        if text.count("Выбросы источников по веществам") != 1 or _stamp(text) != period[0]:
            continue
        # У продолжения нет общего заголовка. Принимаем его только
        # непосредственно следом с тем же шифром и повтором шапки.
        for n in range(page, page + 40):
            part = pages.get(n, "")
            if n > page and (_stamp(part) != period[0] or _TOTAL not in _flat(part)
                             or "ВИД:" in part or "Выбросы источников" in part
                             or "Параметры источников" in part):
                break
            for key, row in _totals(part):
                totals[key].append((n, period, row))
    for key in sorted(calc.keys() | params.keys()):
        number, code = key
        if len(calc[key]) != 1 or len(params[key]) != 1:
            if not calc[key] and len(params[key]) == 1:
                reason = f"PDF {params[key][0][0]} — нет однозначной строки исходного расчёта"
            elif not params[key] and len(calc[key]) == 1:
                reason = f"PDF {calc[key][0][0]} — нет однозначной строки параметров источника"
            else:
                reason = "найдено несколько возможных пар"
            reasons.append(f"Номер {number}, код {code}. {reason}.")
            continue
        cp, (name, op, site, shop, rate, mass) = calc[key][0]
        pp, period, (pn, po, ps, pw, pr, pm) = params[key][0]
        if _stamp(pages[cp]) != period[0]:
            reasons.append(f"PDF {cp} и {pp-1} — не подтверждён общий шифр тома.")
            continue
        if (cp >= pp or (name, op) != (pn, po) or _num(rate) <= 0 or _num(rate) != _num(pr)):
            reasons.append(f"PDF {cp} и {pp}, вариант {number}, код {code} — проверьте операцию, вещество и г/с.")
            continue
        summary = None
        if len(totals[key]) == 1:
            sp, sv, (sn, ss, sw, sr, sm) = totals[key][0]
            if sv != period:
                reasons.append(f"PDF {pp-1} и сводка PDF {sp}, номер {number} — "
                               "разные шифры, предприятия или варианты расчёта. Сводка не привязана.")
            if (sp > pp and sv == period and (name, ps, pw) == (sn, ss, sw)
                    and _num(pr) == _num(sr) and _num(pm) == _num(sm)):
                summary = sp
        check = dict(source=number, code=code, name=name, operation=op, rate=rate, calculated=mass, reported=pm,
                     calculation_page=cp, parameter_page=pp, summary_page=summary,
                     calculation_site=f"{site}/{shop}", parameter_site=f"{ps}/{pw}")
        compared.append(check)
        if _num(mass) != _num(pm):
            issues.append(check)
    if not calc and not reasons:
        reasons.append("Расчётные листы «Сварка» в поддерживаемом виде не найдены.")
    return dict(checked=len(compared), issues=issues, compared=compared, reasons=reasons)



def check_files(chunks, by_file, expected=None, *, checker=None):
    """Проверка вторична по отношению к переносу перечней. Не смешиваем редакции."""
    revisions = defaultdict(set)
    for payload in chunks:
        name = payload.get("file")
        if name in by_file and not payload.get("is_table"):
            revisions[name].add(tuple(str(payload.get(k) or "") for k in
                                      ("doc_sha", "raw_sha", "version", "project")))
    reports = {}
    for name in dict.fromkeys(expected or by_file):
        if not isinstance(name, str) or not name.lower().endswith(".pdf"):
            continue
        units = by_file.get(name)
        if not units:
            reason = "В индексе нет фрагментов этого тома. Сверка не выполнена."
        elif len(revisions[name]) != 1:
            reason = "Нет единой редакции документа для проверки."
        else:
            try:
                reports[name] = (checker or check_document)(units)
                continue
            except Exception:
                # Не сообщаем содержимое фрагментов в журнале или сообщении об ошибке.
                reason = "Ошибка разбора страниц. Сверьте расчёт и приложение вручную."
        reports[name] = dict(checked=0, issues=[], compared=[], reasons=[reason])
    return reports


def _format(value):
    return value.replace(".", ",")


def notices(reports):
    """Одинаковое сообщение в интерфейсе и в начале задания расчётчику."""
    if not reports:
        return ["Сверка переноса данных «Сварка» недоступна. Проверьте расчётные листы и приложение вручную."]
    count = sum(report["checked"] for report in reports.values())
    problems = sum(len(report["issues"]) for report in reports.values())
    lines = [f"Строительство. Сопоставлено строк по сварке и резке — {count}. "
             f"Расхождений в годовых значениях — {problems}." if count else
             "Сверка переноса данных «Сварка» не выполнена."]
    if count and any(report["reasons"] for report in reports.values()):
        lines[0] += " Сверка неполная."
    for name, report in sorted(reports.items()):
        title = _flat(name)
        for row in report["issues"]:
            rate = _format(row["rate"])
            amount, reported = _format(row["calculated"]), _format(row["reported"])
            lines.append(f"{title} · {row['operation']}, код {row['code']} ({row['name']}). "
                         f"При {rate} г/с указаны разные годовые выбросы.")
            lines.append(f"  PDF {row['calculation_page']} · «Сварка», вариант {row['source']}, "
                         f"после очистки — {amount} т/год. Площадка/цех {row['calculation_site']}.")
            lines.append(f"  PDF {row['parameter_page']} · параметры источника №{row['source']} — "
                         f"{reported} т/г. Площадка/цех {row['parameter_site']}.")
            if row["summary_page"]:
                lines.append(f"  PDF {row['summary_page']} · «Выбросы источников по веществам» — "
                             f"те же {reported} т/г для №{row['source']}.")
        reasons = report["reasons"]
        if reasons:
            lines.append(title + " · " + " ".join(dict.fromkeys(reasons)))
    if problems:
        lines.append("До переноса сверьте площадку, цех и данные модели. Совпадение номера варианта "
                     "и номера источника само по себе не подтверждает их связь. Значения не исправлялись.")
    if count:
        lines.append("Сверены только распознанные пары строк с совпадающими операцией, веществом и г/с. "
                     "Номера PDF указаны от начала файла. Расчёт рассеивания не проверялся.")
    return lines
