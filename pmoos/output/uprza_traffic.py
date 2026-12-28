"""Проверка расчётов автодороги и двух периодов эксплуатации в пределах одного тома.

Год на расчётном листе и год отчёта сохраняются отдельно. Сопоставление
чисел не разрешает исправление подписей или замену кодов веществ.
"""
from __future__ import annotations

from collections import Counter, defaultdict
import re

from . import uprza_reconcile as rc
from .uprza_transfer import _cells, _flat, _num, _stamp
from ..pipeline import volumes as vol

_BAD = "Не удалось однозначно сверить 3.2 и 4.3. Сверьте листы вручную."
_ROAD = re.compile(r"Расч[её]т выбросов транс?портного потока", re.I)
_STAMP = re.compile(r"[\w./-]+/ООС")
_VOL = re.compile(r"Том\s+№?\s*(\d{1,3}(?:\.\d{1,3})*)", re.I)
_YEAR = r"(?:19|20)[0-9]{2}"
_DEC = r"[0-9]{1,7}(?:[.,][0-9]{1,8})?"
_NUM = re.compile(r"[0-9]{1,9}[.,][0-9]{1,18}(?:[Ee]-[0-9]{2,3})?")
_CARS = ("Легковые", "Легковые дизельные", "Грузовые карбюраторные до 3 т.",
         "Грузовые карбюраторные от 3 т.", "Автобусы карбюраторные", "Грузовые дизельные",
         "Автобусы дизельные", "Грузовые газобаллонные")
# Подписи поддерживаемых печатных форм. Это не справочник нормативных кодов.
_LABELS = {
    "Оксид углерода": ("углерода оксид (углерод окись; углерод моноокись; угарный газ)", "углерода оксид"),
    "Монооксид азота": ("азот (ii) оксид (азот монооксид)", "азот (ii) оксид"),
    "Диоксид азота": ("азота диоксид (двуокись азота; пероксид азота)", "азота диоксид"),
    "Углеводороды, бензин": ("бензин (нефтяной, малосернистый) (в пересчете на углерод)", "бензин"),
    "Углеводороды, керосин": ("керосин (керосин прямой перегонки; керосин дезодорированный)", "керосин"),
    "Метан": ("метан",), "Диоксид серы": ("сера диоксид",),
    "Формальдегид": ("формальдегид (муравьиный альдегид, оксометан, метиленоксид)", "формальдегид"),
    "Бенз(а)пирен": ("бенз/а/пирен",), "Взвешенные вещества": ("взвешенные вещества",),
}
_ROMAN = {v: k for k, v in vol._PK_ROMAN.items()}


def _require(test, reason=_BAD):
    if not test:
        raise rc._Invalid(reason)


def _one(values, reason=_BAD):
    found = list(values)
    _require(len(found) == 1, reason)
    return found[0]


def _cover(pages):
    titles = []
    for n in (1, 2):
        text = pages.get(n, "")
        _require(vol._is_title_page(text), f"PDF {n} — проверьте титул.")
        lines = _cells(text)
        stamp = _one(line for line in lines if _STAMP.fullmatch(line))
        token = _one(m[1] for line in lines if (m := _VOL.fullmatch(line)))
        pk = _one(vol.title_pks(text, title_page=True))
        _require(pk in _ROMAN)
        titles.append((token, stamp, _ROMAN[pk]))
    _require(titles[0] == titles[1], "На титульных страницах различаются реквизиты.")
    return titles[0]


def _normalized(text):
    return re.sub(r"\s*[-‐‑‒–—−]\s*", "-", _flat(text).casefold().replace("ё", "е"))


def _identity(pages, calcs, reports, book_pk):
    """Только форма, где название маршрута стоит в начале заголовка проекта."""
    route = _normalized(calcs[0]["road"].split("автодороги ", 1)[-1])
    road = re.escape(route)
    title = re.compile(r"реконструкция автомобильной дороги " + road + r'(?=-| на участке |»|$)')
    report = re.compile(r"реконструкция (?:авто)?дороги " + road + r" ([1-9]\d?) этап")
    for n in (1, 2):
        _require(len(title.findall(_normalized(pages[n]))) == 1,
                 f"PDF {n} — сопоставьте дорогу на титуле с расчётом 3.2 «{route}».")
    for data in reports.values():
        company = data["company"]
        match = report.fullmatch(_normalized(company))
        _require(match, f"PDF {data['title_page']} — сверьте название «{company}» с дорогой в 3.2 «{route}».")
        # Номер этапа сам по себе не доказывает принадлежность к комплексу.
        # При расхождении требуется установить соответствие вручную.
        _require(_ROMAN.get(match[1]) == book_pk,
                 f"PDF {data['title_page']} — в 4.3 «{company}», на титуле {book_pk} ПК. "
                 "Подтвердите соответствие этапа и пускового комплекса.")


def _form(text, n, stamp, offset):
    _require(_stamp(text) == stamp and rc._offset(text, n, stamp) == offset,
             f"PDF {n} — сверьте шифр тома и номер листа.")
    # Склеиваем только переносы слов и показателя степени на том же листе.
    content = "\n".join(_cells(text)[12:])
    content = re.sub(r"(?<=[а-яё])-\n(?=[а-яё])", "", content)
    return re.sub(r"(?<=\d[Ee]-)\n(?=\d{2,3}(?:\n|$))", "", content)


def _calculation(text, n):
    message = f"PDF {n} — проверьте заголовок, направления движения, коды и единицы расчёта."
    cells = rc._Cells([(n, t) for t in text.splitlines()])
    cells.take(_ROAD)
    cells.header("Расчет произведен c помощью «Методики определения выбросов автотранспорта для проведения "
                 "сводных расчетов загрязнения атмосферы городов». Санкт-Петербург, 2010 г.")
    source = cells.take(r"Источник выбросов [0-9]{4}").split()[-1]
    city, year = cells.take(r"Город: [А-Яа-яЁё -]{2,80} " + _YEAR).rsplit(" ", 1)
    cells.header("3 Магистраль: 3.2")
    pk, road = cells.take(r"[IVX]{1,5} пусковой комплекс реконструкции автодороги [^:]{2,150}").split(" ", 1)
    _require(pk in _ROMAN.values(), message)
    cells.header("3.2.1 Данные о перегоне Координаты X Y Z (ср. ширина) (начало)")
    for coord in range(5):
        if coord == 3:
            cells.take(r"\(конец\)")
        cells.take("-?" + _DEC)
    cells.header("Длина участка, м")
    length = cells.take(_DEC)
    _require(_num(length) > 0, message)
    cells.header("Данные о транспортном потоке (левое и правое направление) Тип автомашин,")
    cells.take(r"шт/20ми[ни] \(Gk\)")
    cells.header("Правое напр. Левое напр. Скорость, км/ч Коэф. влияния скорости (rv)")
    flow = []
    for name in _CARS:
        cells.header(name)
        flow.append([cells.take(r"[0-9]{1,6}"), cells.take(r"[0-9]{1,6}")])
        cells.take(_DEC)
        cells.take(_DEC)
    cells.header("Данные о выбросах на участке Название вещества Код Выброс, г/с Выброс, т/г")
    substances = {}
    while cells.peek() is not None:
        label = cells.take().removesuffix(":")
        if label == "Углеводороды,":
            label += " " + cells.take().removesuffix(":")
        _require(label in _LABELS and label not in substances, message)
        code, rate, mass = cells.take(rc._ID), cells.take(_NUM), cells.take(_NUM)
        substances[label] = dict(substance=label, code=code, rate=rate, mass=mass)
    _require(set(substances) == _LABELS.keys() and len({v["code"] for v in substances.values()}) == len(_LABELS),
             message)
    return dict(page=n, year=year, source=source, city=city, pk=pk, road=road,
                length=length, flow=flow, substances=substances)


def _reports(units, pages, start, stamp, offset, source):
    periods = defaultdict(dict)
    for n, text in pages.items():
        if n <= start or "УПРЗА" not in text or "ВИД:" not in text and "ВР:" not in text:
            continue
        found = rc._title(text)
        _require(found, f"PDF {n} — проверьте вид расчёта УПРЗА.")
        year, key, annual = found
        _require(re.fullmatch(_YEAR, year) and annual not in periods[year] and key[0] == stamp
                 and rc._offset(text, n, stamp) == offset, f"PDF {n} — повтор или другой вид отчёта.")
        periods[year][annual] = (n, key)
    _require(len(periods) == 2 and all(len(p) == 2 for p in periods.values()),
             "В 4.3 нужны два года с летним и среднегодовым отчётами.")
    # Повреждение отдельной таблицы строительства не отменяет проверку эксплуатации.
    result = rc.check_document([u for u in units if type(u[0]) is int and u[0] > start])
    _require(not result["reasons"], "Сначала проверьте привязку параметров УПРЗА к обеим сводкам.")
    out, keys, views = {}, set(), set()
    for year, pair in periods.items():
        p, key = pair[False]
        q, other = pair[True]
        message = f"PDF {p}, {q} — проверьте номера источников, годы, виды расчёта и сводки."
        _require(key == other and p < q and key[5] not in views, message)
        views.add(key[5])
        keys.add(key[:5])
        rows = [r for r in result["compared"] if r["period"] == year]
        _require(len(rows) == len(_LABELS) and not any(r["period"] == year
                 for r in result["issues"] + result["excluded"]), message)
        _require(len({r["code"] for r in rows}) == len(rows) and all(
            r["source"] == source and r["name"] == "Автодорога" and r["kind"] == "3" and
            r["source_page"] == r["parameter_page"] == p+1 and
            p+1 < r["summer_page"] < q < r["annual_page"] for r in rows), message)
        site, shop, sign = _one({(r["site"], r["shop"], r["sign"]) for r in rows})
        by_label = {label: _one((r for r in rows if r["substance"] in aliases), message)
                    for label, aliases in _LABELS.items()}
        out[year] = dict(period=year, title_page=p, annual_title=q, view=key[5], variant=key[7],
                         company_number=key[1], company=key[2], region=key[3], district=key[4],
                         sign=sign, site=site, shop=shop, parameter_page=p+1, values=by_label)
    _require(len(keys) == 1 and len({(d["site"], d["shop"]) for d in out.values()}) == 1,
             "В 4.3 различаются предприятие, площадка или цех.")
    return out


def _compare(calcs, reports, token, stamp, book_pk):
    groups, used = [], set()
    for raw in calcs:
        calc = dict(raw)
        rows = calc.pop("substances")
        scores = {year: sum(rc._pair(row) == rc._pair(report["values"][label])
                            for label, row in rows.items()) for year, report in reports.items()}
        desc = ", ".join(f"{k} г. — {v}/{len(rows)}" for k, v in sorted(scores.items()))
        message = f"PDF {calc['page']} — численные совпадения с 4.3 по двум графам. {desc}. Сверьте варианты."
        period = _one((k for k, v in scores.items() if v == len(rows)), message)
        _require(period not in used, "Два листа расчёта соответствуют одному набору чисел. Сверьте варианты.")
        used.add(period)
        info = dict(reports[period])
        values = info.pop("values")
        pairs, notes = [], []
        if calc["year"] != period:
            notes.append(f"Год в подписи {calc['year']}, числа совпадают с отчётом за {period} год.")
        if calc["pk"] != book_pk:
            notes.append(f"В подписи {calc['pk']} ПК, на титуле {book_pk} ПК.")
        for label, row in rows.items():
            other = values[label]
            if row["code"] != other["code"]:
                notes.append(f"{label}. Разные коды в расчёте и отчёте — {row['code']} и {other['code']}.")
            pairs.append(dict(row, report_code=other["code"], report_rate=other["rate"], report_mass=other["mass"],
                              summer_page=other["summer_page"], annual_page=other["annual_page"]))
        groups.append(dict(calc, **info, volume=token, stamp=stamp, book_pk=book_pk,
                           matches=scores.pop(period), alternatives=scores,
                           same_codes=sum(r["code"] == r["report_code"] for r in pairs),
                           rows=pairs, notes=notes))
    return groups


def _run(units):
    counts = Counter(n for n, _, tab, _ in units if not tab and type(n) is int)
    pages = {n: t for n, t, tab, loc in units if not tab and type(n) is int and n > 0
             and counts[n] == 1 and loc == f"стр. {n}" and isinstance(t, str)}
    _require(len(pages) == sum(not tab for _, _, tab, _ in units),
             "В текстовом слое есть повтор или неопределённый адрес страницы.")
    calc_pages = sorted(n for n, text in pages.items() if _ROAD.search(text)
                        or "Данные о выбросах на участке" in text)
    _require(len(calc_pages) == 2, "Не найдены два однозначных листа расчёта автодороги по форме 3.2.")
    token, stamp, pk = _cover(pages)
    sheets = []
    for app, heading in [("3.2", "Расчет максимально-разовых и валовых выбросов загрязняющих веществ "
                          "в атмосферу на период эксплуатации."),
                         ("4.3", "Расчет рассеивания загрязняющих веществ в атмосфере "
                          "на период эксплуатации объекта.")]:
        page = _one((n for n, t in pages.items() if len(t) <= 550 and _flat(t).replace("- ", "").endswith(
            f"Приложение {app}. " + heading)), f"Сверьте название приложения {app}.")
        sheets.append(page)
    _require(sheets[0] < calc_pages[0] < calc_pages[1] < sheets[1])
    offset = rc._offset(pages[sheets[0]], sheets[0], stamp)
    for n in sheets:
        _form(pages[n], n, stamp, offset)
    calcs = [_calculation(_form(pages[n], n, stamp, offset), n) for n in calc_pages]
    _require(len({(v["source"], _normalized(v["road"]), v["city"], _num(v["length"])) for v in calcs}) == 1,
             "В расчётах 3.2 различаются номер источника, дорога, город или длина участка.")
    reports = _reports(units, pages, sheets[1], stamp, offset, calcs[0]["source"])
    _identity(pages, calcs, reports, pk)
    return _compare(calcs, reports, token, stamp, pk)


def check_document(units):
    try:
        groups = _run(list(units))
    except rc._Invalid as exc:
        return dict(checked=0, compared=[], issues=[], reasons=[str(exc)])
    except (TypeError, ValueError, KeyError, IndexError, AttributeError, ArithmeticError):
        return dict(checked=0, compared=[], issues=[], reasons=[_BAD])
    return dict(checked=sum(r["matches"] for r in groups), compared=groups,
                issues=[r for r in groups if r["notes"]], reasons=[])


def check_files(chunks, by_file, order):
    from .uprza_transfer import check_files as check
    from ..pipeline.volnum import file_volume_token
    reports = check(chunks, by_file, order, checker=check_document)
    for name, result in reports.items():
        token = file_volume_token(name.replace("\\", "/").rsplit("/", 1)[-1])
        if token and any(r["volume"] != token for r in result["compared"]):
            reports[name] = dict(checked=0, compared=[], issues=[],
                                 reasons=["Номер тома на титуле расходится с именем файла. Проверьте редакцию."])
    return reports


def groups(reports):
    return [dict(row, file=name) for name, report in sorted((reports or {}).items())
            for row in report["compared"]]


def notices(reports):
    rows = groups(reports)
    if not reports:
        return ["Сверка автодороги не выполнена. Для проверки нужны индексированные листы 3.2 и 4.3."]
    matched = sum(r["matches"] for r in rows)
    codes = sum(r["same_codes"] for r in rows)
    lines = [f"Автодорога. Листов расчёта — {len(rows)}. Совпало пар г/с и т/г — {matched}, "
             f"из них с тем же кодом — {codes}.",
             "Сверены строки источника по тексту индекса. Численное совпадение не подтверждает год, "
             "комплекс или выбор кода. Перед вводом сверьте исходные варианты в расчётной модели."]
    for name, report in sorted(reports.items()):
        lines.append(name)
        for why in report["reasons"]:
            lines.append("Сверка не выполнена. " + why)
        for row in report["compared"]:
            lines.append(f"  №{row['source']} · 3.2 PDF {row['page']} · {row['city']} {row['year']}, "
                         f"{row['pk']} ПК. Титул {row['book_pk']} ПК, {row['stamp']}.")
            lines.append(f"  3.2 — {row['road']}. 4.3 — предприятие №{row['company_number']} "
                         f"«{row['company']}», {row['region']}, {row['district']}.")
            lines.append(f"  4.3 · по числам {row['period']} г., ВИД {row['view']}, ВР {row['variant']}. "
                         f"Заголовки PDF {row['title_page']} и {row['annual_title']}, "
                         f"параметры PDF {row['parameter_page']}, учёт «{row['sign']}».")
            lines.extend("  " + note for note in row["notes"])
            for pair in row["rows"]:
                if pair["code"] != pair["report_code"]:
                    lines.append(f"  {pair['substance']} — {pair['rate']} г/с и {pair['mass']} т/г. "
                                 f"Лето PDF {pair['summer_page']}, среднегодовой PDF {pair['annual_page']}.")
            lines.extend(f"  Для сравнения с {year} годом совпало {count} из {row['matches']} пар."
                         for year, count in row["alternatives"].items())
    return lines
