"""Параметры ИЗА и две сводки «Выбросы источников по веществам».

Распознаём текстовый слой отчётов УПРЗА с отдельными графами. Подмена
номера по совпадению значений запрещена, в том числе при переходе листа.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from . import source_emissions as air
from .uprza_transfer import _flat, _stamp, _num, _ID, _PARAMS, _TOTAL

_SITE = re.compile(r"№ пл\.: (\d+), № цеха: (\d+)")
_HEAD = "Выбросы источников по веществам"
_SUMMER = "№ пл. № цех. № ист. Тип Выброс (г/с) F Лето Зима Cm/ПДК Xm Um Cm/ПДК Xm Um"
_STOP = ("Выбросы источников по группам суммации", "Расчет проводился по веществам")
_VALUE = re.compile(r"[0-9]{1,10}[.,][0-9]{1,18}(?:[Ee]-?[0-9]{1,3})?")
_KIND = re.compile(r"[1-9]|1[0-2]")
_VIEW = re.compile(
    r"ВИД: (\d+), (строительство|эксплуатация (?:19|20)\d{2}) ВР: (\d+), ([^:]{1,120}) Расчетные константы:", re.I)
_ORG = re.compile(r"Предприятие: (\d+), (.{1,190}?) Город: (.{1,120}?) Район: (.{1,120}?) Адрес предприятия:")
_MODE = re.compile(r"Расчет: «(Расчет рассеивания(?: с учетом застройки)? по МРР-2017» \(лето\)|"
                   r"Упрощенный расчет среднегодовых концентраций по МРР-2017»)(?: |$)")


class _Invalid(ValueError):
    """Неполная форма. Не выдавать частичную строку за проверенную."""


def _title(text):
    s = _flat(text)
    if "УПРЗА" not in s or any(s.count(t) != 1 for t in ("ВИД:", "ВР:", "Предприятие:", "Расчет:")):
        return None
    # Упоминание ВИД или ВР в тексте примечания не является титулом.
    if not re.search(r"(?m)^[ \t]*ВИД: \d+, [^\r\n]+\r?\n[ \t]*ВР: \d+, [^\r\n]+\r?$", text):
        return None
    if not all(re.search(r"(?m)^[ \t]*" + field, text)
               for field in ("Предприятие:", "Город:", "Район:", "Расчет:")):
        return None
    stamp, org, view, mode = _stamp(text), _ORG.search(s), _VIEW.search(s), _MODE.search(s)
    if stamp and org and view and mode:
        period = view[2].lower().split()[-1]
        key = (stamp, *org.groups(), view[1], period, view[3], view[4])
        return period, key, mode[1].startswith("Упрощенный")


@dataclass
class _Cells:
    """Номер физической страницы сохраняется у каждой ячейки."""
    data: list[tuple[int, str]]
    pos: int = 0

    def peek(self):
        return self.data[self.pos][1] if self.pos < len(self.data) else None

    def page(self):
        return self.data[min(self.pos, len(self.data)-1)][0]

    def take(self, pattern=None):
        value = self.peek()
        if value is None or pattern and not re.fullmatch(pattern, value):
            raise _Invalid(f"PDF {self.page()} — проверьте число и порядок граф.")
        self.pos += 1
        return value

    def header(self, expected):
        head = self.take()
        while head != expected:
            if not expected.startswith(head + " "):
                raise _Invalid(f"PDF {self.page()} — не подтверждён заголовок таблицы.")
            head += " " + self.take()

    def value(self):
        page = self.page()
        value = self.take()
        if re.fullmatch(r"[0-9]{1,10}[.,][0-9]{1,18}[Ee]-", value) and self.page() == page:
            value += self.take(r"[0-9]{2,3}")
        if not _VALUE.fullmatch(value):
            raise _Invalid(f"PDF {page} — неполное число в графе выбросов.")
        return value

    def substance(self):
        parts = []
        for _ in range(4):
            t = self.peek()
            if not t or t.startswith("№") or not re.search("[а-яё]", t, re.I) or ":" in t:
                break
            parts.append(self.take())
        if not parts:
            raise _Invalid(f"PDF {self.page()} — нет названия вещества.")
        return _flat(" ".join(parts).replace("- ", "")).casefold()


def _offset(text, n, stamp):
    """Смещение определяет штамп конкретного отчёта, а не позиция титула в книге."""
    from .uprza_emissions import _ungarble
    lines = [t.strip() for t in text.splitlines() if t.strip()]
    head = _flat(_ungarble(" ".join(lines[:12])))
    hit = re.fullmatch(re.escape(stamp) + r" Лист (\d{1,6}) Изм Кол\.уч Лист № док\. Подп\. Дата \1 \. \. \. \.", head)
    if not hit:
        raise _Invalid(f"PDF {n} — не распознан штамп отчёта.")
    return int(hit[1]) - n


def _parameters(pages, start, period, offset):
    # В этих таблицах нет отдельного штампа на каждом листе. Считываем
    # только непрерывную последовательность между титулом и летней сводкой.
    data = []
    for n in range(start, start + 40):
        text = pages.get(n, "")
        if _HEAD in text and n > start:
            break
        if not text or "ВИД:" in text or "ВР:" in text or _stamp(text):
            raise _Invalid(f"PDF {n} — нарушено продолжение параметров источников.")
        if n == start:
            sheet = re.match(r"\s*([0-9]{1,6})\s+Параметры", text)
            if sheet and int(sheet[1]) != n + offset:
                raise _Invalid(f"PDF {n} — номер листа параметров не согласуется с титулом.")
            site = _SITE.search(text)
            if (not site or not air._header(text[:site.end()], complete=True)
                    or "При отсутствии отметок источник не учитывается." not in _flat(text[:site.start()])):
                raise _Invalid(f"PDF {n} — не подтверждены графы или легенда учёта источников.")
            text = text[site.start():]
        # Пустые ячейки — в том числе отметка учёта, объём и скорость ГВС.
        data.extend((n, line.strip()) for line in text.splitlines())
    else:
        raise _Invalid(f"PDF {start} — не найдена граница параметров.")
    rows = []
    cells = _Cells(data)
    site = shop = None
    while cells.peek() is not None:
        if match := _SITE.fullmatch(cells.peek()):
            site, shop = match.groups()
            cells.take()
        page = cells.page()
        sign = cells.take(r"[+%\-]?")
        source = cells.take(_ID)
        name = cells.take(r"[А-Яа-яЁёA-Za-z][^:|]{0,88}")
        cells.take(r"\d{1,2}")  # вариант источника
        kind = cells.take(_KIND)
        for pattern in (air._VAL, air._VAL, "", "", air._VAL, air._COORD, air._VAL, "-", "-",
                        air._VAL, air._COORD, air._COORD, air._COORD, air._COORD):
            cells.take(pattern or rf"(?:{air._VAL})?")
        if cells.data[cells.pos-1][0] != page:
            raise _Invalid(f"PDF {page} — строка источника разделена между страницами.")
        cells.header(_PARAMS)
        count = 0
        while cells.peek() and _ID.fullmatch(cells.peek()):
            p = cells.page()
            code = cells.take()
            substance = cells.substance()
            rate, mass = cells.value(), cells.value()
            factor = cells.take("[1-3]")
            for _ in range(6):
                cells.take(_VALUE)
            if cells.data[cells.pos-1][0] != p:
                raise _Invalid(f"PDF {p} — строка вещества разделена между страницами.")
            rows.append(dict(period=period, site=site, shop=shop, source=source, name=name,
                             kind=kind, sign=sign, code=code, substance=substance, factor=factor,
                             rate=rate, mass=mass, source_page=page, parameter_page=p))
            count += 1
        if not count:
            raise _Invalid(f"PDF {page} — нет строк веществ у источника №{source}.")
    if not rows:
        raise _Invalid(f"PDF {start} — нет строк параметров.")
    return rows, n


def _summary_cells(pages, start, stamp, offset):
    """Убираем только проверенный штамп. Не переходим к группам суммации."""
    data = []
    for n in range(start, start + 40):
        text = pages.get(n, "")
        if _stamp(text) != stamp or "ВИД:" in text or "ВР:" in text:
            raise _Invalid(f"PDF {n} — пропуск или другой шифр в сводке.")
        lines = [t.strip() for t in text.splitlines() if t.strip()]
        if _offset(text, n, stamp) != offset:
            raise _Invalid(f"PDF {n} — номер листа сводки не согласуется с титулом.")
        body = lines[12:]
        if n == start:
            if (not body or body[0] != _HEAD or body.count(_HEAD) != 1
                    or "12 - Передвижной." not in body):
                raise _Invalid(f"PDF {n} — не подтверждено начало сводки по веществам.")
            body = body[body.index("12 - Передвижной.")+1:]
        for t in body:
            if t.startswith(_STOP):
                if not data:
                    raise _Invalid(f"PDF {n} — пустая сводка.")
                return _Cells(data)
            data.append((n, t))
    raise _Invalid(f"PDF {start} — не найден конец сводки.")


def _summary(pages, start, stamp, offset, annual):
    cells = _summary_cells(pages, start, stamp, offset)
    rows = []
    while cells.peek() is not None:
        code = cells.take(r"Вещество: [0-9]{4}")[-4:]
        substance = cells.substance()
        cells.header(_TOTAL if annual else _SUMMER)
        count = 0
        while cells.peek() != "Итого:":
            page = cells.page()
            site, shop = cells.take(r"\d+"), cells.take(r"\d+")
            source, kind = cells.take(_ID), cells.take(_KIND)
            if annual:
                factor = cells.take("[1-3]")
                rate, mass = cells.value(), cells.value()
                cells.value()  # средний выброс — отдельная графа
            else:
                rate, mass = cells.value(), None
                factor = cells.take("[1-3]")
                for _ in range(6):
                    cells.take(_VALUE)
            if page != cells.data[cells.pos-1][0]:
                raise _Invalid(f"PDF {page} — неполная строка сводки.")
            rows.append(dict(site=site, shop=shop, source=source, code=code, kind=kind, factor=factor,
                             substance=substance, rate=rate, mass=mass, page=page))
            count += 1
        if not count:
            raise _Invalid(f"PDF {cells.page()} — нет строк источников для {code}.")
        cells.take()
        for _ in range(3):
            cells.take(r"[0-9]{1,18}(?:[.,][0-9]{1,18})?(?:[Ee]-?[0-9]{1,3})?")
    return rows


def _index(rows):
    by_key = defaultdict(list)
    for row in rows:
        key = tuple(row[k] for k in ("site", "shop", "source", "code"))
        by_key[key].append(row)
    return by_key


def _attributes(row):
    return row["kind"], row["substance"], row["factor"]


def _pair(row):
    return _num(row["rate"]), _num(row["mass"])


def _compare(params, summer, annual, result, period):
    # Номер в сводке проверяется даже при отсутствии отметки в параметрах.
    sources, warm, year = map(_index, (params, summer, annual))
    partners = defaultdict(list)
    for item in params:
        partners[item["code"], _attributes(item), _pair(item)].append(item)
    for key in sorted(sources.keys() | warm.keys() | year.keys()):
        site, shop, number, code = key
        desc = f"{period}, пл./цех {site}/{shop}, №{number}, код {code}"
        params_here, s, a = sources[key], warm[key], year[key]
        if len(params_here) != 1 or len(s) > 1 or len(a) > 1:
            why = "нет строки параметров" if not params_here else "повтор номера и кода"
            result["reasons"].append(f"{desc} — {why}.")
            continue
        row = params_here[0]
        if row["sign"] not in ("+", "%"):
            if s or a:
                result["reasons"].append(f"{desc} — есть в сводке, проверьте отметку учёта на PDF {row['source_page']}.")
            else:
                result["excluded"].append(row)
            continue
        if not s or not a:
            missing = "обеих сводках" if not s and not a else ("летней сводке" if not s else "среднегодовой сводке")
            result["reasons"].append(f"{desc} — нет строки в {missing}. Параметры на PDF {row['parameter_page']}.")
            continue
        s, a = s[0], a[0]
        if not _attributes(row) == _attributes(s) == _attributes(a):
            result["reasons"].append(f"{desc} — различаются название вещества, тип или F. "
                                     f"PDF {row['parameter_page']}, {s['page']}, {a['page']}.")
            continue
        entry = dict(row, summer_page=s["page"], summer_rate=s["rate"], annual_page=a["page"],
                     annual_rate=a["rate"], annual_mass=a["mass"], other_source=None)
        result["compared"].append(entry)
        if _pair(row) != _pair(a) or _num(row["rate"]) != _num(s["rate"]):
            result["issues"].append(entry)
            # Указатель для ручного просмотра, никогда не ключ сопоставления.
            others = partners[code, _attributes(a), _pair(a)]
            if len(others) == 1 and _num(s["rate"]) == _num(a["rate"]):
                other = others[0]
                if (other["source"] != number and other["site"] == site and other["shop"] == shop
                        and len(sources[site, shop, other["source"], code]) == 1):
                    entry.update(other_source=other["source"], other_page=other["parameter_page"],
                                 other_name=other["name"])


def check_document(units):
    """Только однозначные пары отчётов в одном томе и периоде."""
    counts = Counter(n for n, _, tab, _ in units if not tab and type(n) is int)
    pages = {n: t for n, t, tab, loc in units if not tab and type(n) is int and n > 0
             and counts[n] == 1 and loc == f"стр. {n}" and isinstance(t, str)}
    reasons = []
    result = dict(checked=0, compared=[], issues=[], excluded=[], reasons=reasons)
    attached = set()
    titles = defaultdict(lambda: ([], []))
    for page, text in sorted(pages.items()):
        if "УПРЗА" not in text or "ВИД:" not in text and "ВР:" not in text:
            continue
        if not (title := _title(text)):
            reasons.append(f"PDF {page} — не распознаны реквизиты или вид расчёта УПРЗА.")
            continue
        period, key, annual = title
        titles[period][annual].append((page, key))
    for period, (first, second) in titles.items():
        if len(first) != 1 or len(second) != 1:
            reasons.append(f"{period.capitalize()} — нет однозначной пары летнего и среднегодового отчётов.")
            continue
        (p, key), (q, other) = first[0], second[0]
        if key != other or q <= p:
            reasons.append(f"PDF {p} и {q} — проверьте шифр, предприятие, ВИД, ВР и порядок отчётов.")
            continue
        try:
            offset = _offset(pages[p], p, key[0])
            if _offset(pages[q], q, key[0]) != offset:
                raise _Invalid(f"PDF {p}, {q} — не подтверждена последовательность листов двух отчётов.")
            params, start = _parameters(pages, p+1, period, offset)
            summer = _summary(pages, start, key[0], offset, False)
            annual = _summary(pages, q+1, key[0], offset, True)
            attached.update((p+1, start, q+1))
        except _Invalid as exc:
            reasons.append(f"{period.capitalize()}. {exc}")
            continue
        _compare(params, summer, annual, result, period)
    for n, text in pages.items():
        if n not in attached and (("Параметры источников выбросов" in text and "Типы источников:" in text)
                                  or (_HEAD in text and "Вещество:" in text)):
            reasons.append(f"PDF {n} — таблица не привязана к проверенной паре отчётов.")
    if not titles and not reasons:
        reasons.append("Не найдены парные отчёты УПРЗА в поддерживаемом виде.")
    result["checked"] = len(result["compared"])
    return result


def conflicts(reports):
    """Только строки с расхождением, без остальных исходных данных расчёта."""
    return [dict(row, document=_flat(name)) for name, report in sorted((reports or {}).items())
            for row in report["issues"]]


def notices(reports):
    if not reports:
        return ["Сводки по веществам недоступны. Сверьте параметры ИЗА вручную."]
    count = sum(report["checked"] for report in reports.values())
    diff = sum(len(report["issues"]) for report in reports.values())
    excluded = sum(len(report.get("excluded", ())) for report in reports.values())
    status = (f"Сопоставлено с обеими сводками — {count}. Расхождений — {diff}. "
              f"Без учёта по легенде — {excluded}.")
    if any(report["reasons"] for report in reports.values()):
        status += " Сверка неполная." if count else " Сверка не выполнена."
    lines = [status]
    for name, report in sorted(reports.items()):
        title = _flat(name)
        for row in report["issues"]:
            lines.append(f"{title} · {row['period']} · №{row['source']} «{row['name']}» "
                         f"(пл./цех {row['site']}/{row['shop']}, PDF {row['source_page']}) · код {row['code']}.")
            lines.append(f"  Параметры, PDF {row['parameter_page']} — {row['rate']} г/с и {row['mass']} т/г. "
                         f"Лето, PDF {row['summer_page']} — {row['summer_rate']} г/с. "
                         f"Среднегодовой отчёт, PDF {row['annual_page']} — "
                         f"{row['annual_rate']} г/с и {row['annual_mass']} т/г.")
            if row["other_source"]:
                lines.append(f"  В параметрах те же значения, что в сводках, указаны у "
                             f"№{row['other_source']} «{row['other_name']}», PDF {row['other_page']}.")
        if report["reasons"]:
            lines.append(title + " · " + " ".join(dict.fromkeys(report["reasons"])))
    if diff:
        lines.append("Сверьте состав работающих источников и отметки учёта в расчётной модели. "
                     "Совпадение чисел не доказывает замену источника. Номера и величины не изменены.")
    if count:
        lines.append("Сопоставлены только распознанные строки. В летней сводке проверены г/с, "
                     "в среднегодовой — максимальные г/с и валовые т/г. Адреса PDF от начала файла.")
    return lines
