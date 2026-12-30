"""Проверка расчёта осадка от мойки из действующего ООС. Без записи в ответы."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP, localcontext
import hashlib
import re
import sys

from . import fee_review as fee, page_review, wash_ledger, wash_page as wp, wash_water

_TASK = re.compile(
    r"(?:уточнить|проверить|сверить|откорректировать|скорректировать) количество "
    r"(?:образования |образующихся )?отходов от установки мойки кол[её]с автотранспорта"
    r"(?: и сверить исходные данные)?\s*[.;] "
    r"том\s*№?\s*(?P<vol>\d{1,2}\.\d{1,2})\s*,?\s*(?:п\.|пункт)\s*5\.1(?:\s*\.)?"
    r"(?: постановление правительства РФ от \d{1,2} [а-яё]+ \d{4} г\. №\s*\d+, п\.\s*\d+,? [а-я]\)\.?)?", re.I)


def requested(answer):
    return fee._requested_volume(answer, _TASK) or fee.requested(answer)


def inspect(project, answer):
    result = fee._inspect_volume(project, answer, requested(answer), wash=True)
    if fee._requested_volume(answer, _TASK):
        result["data_request"] = data_request(result)
    return result


def data_request(result):
    """Запрос об исходных условиях. Страницы взяты из проверенной текущей книги."""
    data = result["inputs"]
    first, last = result["hits"]
    return (f"Том {result['volume']}, п. 5.1, листы {first['sheet']} и {last['sheet']} "
            f"(PDF {first['page']} и {last['page']}). Для расчёта осадка от мойки колёс уточните по ПОС число "
            f"установок и режим работы. В расчёте принята одна установка, {data['hours']} ч/сут, {data['days']} дн. "
            f"Укажите модификацию и подтвердите паспортом расход воды {data['flow']} м³/ч. "
            f"Предоставьте протокол для осадка с влажностью {data['humidity']} % и обоснование применимости "
            f"аналога. Проверьте ссылку на приложение {data['appendix']}, исходные концентрации взвешенных "
            "веществ и нефтепродуктов на входе и выходе, плотность и порядок округления.")


def _review(raw):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        title = wp.sr._title(doc)
        pages = wp.scan(doc)
        result = wp.extract(doc, title, pages)
        try:
            result["water"] = wash_water.extract(doc, title, pages)
        except (ValueError, RuntimeError, TypeError, IndexError, KeyError, ArithmeticError):
            # На старой редакции п. 5.1 может читаться и без таблицы 4.1.
            result["water"] = None
        try:
            result["ledger"] = wash_ledger.extract(doc, result, pages)
        except (ValueError, RuntimeError, TypeError, IndexError, KeyError, ArithmeticError):
            result["ledger"] = None
        try:
            from .wash_link_review import _extract
            result["composition"] = _extract(doc, title, pages)
        except Exception:
            # Неоднозначный состав ПД закрывает только переход к ПОС.
            result["composition"] = None
        return dict(result, digest=hashlib.sha256(raw).hexdigest())


def validate(result, raw):
    try:
        wp._check(result["digest"] == hashlib.sha256(raw).hexdigest())
        wp._check(set(result["title"]) == {"token", "pk", "count", "code"})
        wp._check(all(set(h) == {"page", "sheet", "size", "lines", "boxes"} for h in result["hits"]))
        wp.sr._oos_part(result["title"])
        decoded = wp.unpack(result["title"], result["hits"], result["page_count"])
        for key, value in decoded.items():
            wp._check(type(result[key]) is type(value) and result[key] == value)
        clean = dict(decoded, title=result["title"], hits=result["hits"], page_count=result["page_count"])
        try:
            clean["water"] = wash_water.validate(result.get("water"), clean)
        except (TypeError, KeyError, ValueError, IndexError, AttributeError, ArithmeticError):
            clean["water"] = None
        try:
            clean["ledger"] = wash_ledger.validate(result.get("ledger"), clean)
        except (TypeError, KeyError, ValueError, IndexError, AttributeError, ArithmeticError):
            clean["ledger"] = None
        # Строки состава повторно читает PDFium только при запросе ПОС.
        # До этого поля не попадают в окно и не служат основанием для выбора книги.
        if result.get("composition"):
            clean["_composition"] = result["composition"]
        return clean
    except (TypeError, KeyError, ValueError, IndexError, AttributeError) as exc:
        raise ValueError(wp._ERROR) from exc


def _same_text(s, actual):
    if s.endswith("-") and actual.endswith("\x02"):
        actual = actual[:-1] + "-"
    if fee._same_text(s, actual):
        return True
    if "\x03" not in actual:
        return False
    if "«" in s or "»" in s:
        return fee._same_text(s.replace("«", "©").replace("»", "ª"), actual)
    # В PDFium код 32 перед числом соответствует знаку равенства, а
    # межсловный пробел имеет код 3. Второе написание м3 сверено отдельно.
    if s.endswith(" м¹).") and "ñ" in actual and " \x03" in actual:
        return fee._same_text(s.replace("=", "").replace("¹", "ñ"), actual)
    return False


def _calculate(data):
    """Два независимых способа проверки. Ни один не заменяет проектное решение."""
    def fmt(x, digits):
        return format(x.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP), "f").replace(".", ",")

    with localcontext() as ctx:
        ctx.prec = 70
        a, b, c, d = map(wp._decimal, data["limits"])
        flow, hours, moisture, density, daily, mass = (wp._decimal(data[k]) for k in
            ("flow", "hours", "humidity", "density", "daily", "mass"))
        days = data["days"]
        dry = ((a-b)+(c-d)) * flow * hours / 1_000_000
        wet = dry * 100 / (100-moisture)
        product = daily * days
        places = max(3, -daily.as_tuple().exponent)
        return dict(product=fmt(product, places), delta=fmt(mass-product, max(places, -mass.as_tuple().exponent)),
                    different=mass != product, dry=fmt(dry, 9), wet=fmt(wet, 9), period=fmt(wet*days, 6),
                    m3=fmt(product/density, 3), printed_m3=fmt(mass/density, 3),
                    period_m3=fmt(wet*days/density, 3))


def _verified(raw, page):
    data = page_review.run(raw, page, "wash", wp._ERROR)
    try:
        fee._verify(raw, data, _same_text, strict_edges=True)
    except Exception as exc:
        raise ValueError(wp._ERROR) from exc
    return data


def _basis(raw, page):
    """Запоминаем проверенные исходные строки. Изображения и запрос собираются отдельно."""
    from .source_page import _wash_analysis
    return _wash_analysis("basis", _verified, raw, page, hashlib.sha256(raw).hexdigest())


def analyze(raw, page=1):
    from .source_page import _render
    data = _basis(raw, page)
    data.pop("_composition", None)
    try:
        extra = wash_water.render(raw, data, _same_text)
    except Exception:
        # Независимая сверка не должна скрывать два проверенных листа п. 5.1.
        extra = None
    try:
        ledger = wash_ledger.render(raw, data, _same_text)
    except Exception:
        ledger = None
    data.pop("ledger", None)
    data.pop("water", None)
    title, count, hits = data.pop("title"), data.pop("page_count"), data.pop("hits")
    for hit in hits:
        pages, hit["image"] = _render(raw, hit["page"])
        wp._check(pages == count)
        boxes = hit.pop("boxes")
        del hit["lines"]
        spans = ((4, 9), (9, 15), (17, 21)) if hit is hits[0] else ((4, 6), (6, 8), (8, 11))
        hit["areas"] = [wp._box([(None, box) for box in boxes[i:j]]) for i, j in spans]
    return dict(pages=count, title=title, hits=hits, inputs=data, calc=_calculate(data), water=extra, ledger=ledger)


if __name__ == "__main__":
    page_review.emit(_review(sys.stdin.buffer.read()))
