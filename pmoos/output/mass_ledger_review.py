"""Сверка бетонного лома с перечнем строительных отходов в той же редакции ООС."""
from __future__ import annotations

import hashlib
import re
import sys
from decimal import Decimal

from . import mass_review, page_review, staff_review, wash_ledger, wash_review

_CODE = "8 22 201 01 21 5"
_NAME = re.compile(mass_review._NAME + r"(?: \(вид обращения [–—-] размещение\))?", re.I)
_PROBLEM = ("Не удалось целиком сверить перечень с исходной таблицей. "
            "Проверьте титул, штампы, продолжение таблицы и код отхода вручную.")


def _require(ok):
    if not ok:
        raise ValueError(_PROBLEM)


_REPEAT = re.compile(
    r"(?:\b(?:продолжение|окончание|конец|продолж\.|прод\.)\s*табл(?:ицы|\.)?|"
    r"^[^\S\n]*таблица)\s*№?\s*(5\s*\.\s*\d{1,3})(?!\d|\.\d)", re.M | re.I)


def _number(text):
    return tuple(map(int, text.split(".")))


def _locate(doc):
    # Первый общий итог недостаточен, если осталось подписанное продолжение
    # или прошла повторная нумерация. Повторно текст всего тома не извлекаем.
    starts = []
    captions = []
    storage = None
    for number, text in wash_ledger._pages(doc):
        joined = " ".join(text.split())
        if wash_ledger._SECTION in joined:
            starts.append(number)
        if not starts:
            continue
        if storage is None and "5.3. Характеристика временного накопления отходов" in joined:
            storage = number
        # Возможное продолжение без подписи узнаём по специфическим графам.
        flat = re.sub(r"[\s\u00ad–—-]+", "", text.casefold())
        if ((not storage or number <= storage or number <= starts[0]+2)
                and "кодпофкко" in flat and ("количество(завесьпериодреконструкции)" in flat
                                            or "наименованиеобразующихсястроительныхотходов" in flat)):
            captions.append((number, None))
        for match in _REPEAT.finditer(text):
            after = " ".join(text[match.end():match.end()+180].split()).lstrip(". ")
            if (storage and number > storage and match[0].strip().casefold().startswith("таблица")
                    and after.startswith("Характеристика мест временного накопления строительных отходов ")):
                continue
            captions.append((number, _number(match[1])))
    first, = starts
    return first, captions


def _extract(raw, page):
    import pymupdf as pdf
    with pdf.open(stream=raw, filetype="pdf") as doc:
        _require(not doc.needs_pass and not doc.is_repaired and 1 <= page < len(doc))
        title = staff_review._title(doc)
        stamp = staff_review._stamp(staff_review._records(doc[page-1]))
        _require(stamp and stamp[0] == title["code"])
        first, captions = _locate(doc)
        _require(first > page)
        hits = [wash_ledger._hit(doc[first-1], title, True)]
        if "Итого:" not in hits[0]["lines"]:
            _require(first < len(doc))
            hits.append(wash_ledger._hit(doc[first], title, False))
        table, = (m[1] for line in hits[0]["lines"]
                  if (m := re.fullmatch(r"Таблица (5\.\d{1,3})\.?", line)))
        _require(all(n <= hits[-1]["page"] or (key is not None and key != _number(table))
                     for n, key in captions))
        return dict(title=title, page_count=len(doc), pdf=page, sheet=stamp[1], hits=hits,
                    digest=hashlib.sha256(raw).hexdigest())


def validate(result, raw):
    """Снова разобрать заголовки, последовательность, числа и итоги в родительском процессе."""
    try:
        _require(result["digest"] == hashlib.sha256(raw).hexdigest())
        _require(set(result["title"]) == {"code", "pk", "token", "count"})
        _require(staff_review._oos_part(result["title"]))
        for key in ("pdf", "sheet", "page_count"):
            _require(type(result[key]) is int and result[key] > 0)
        data = {k: result[k] for k in ("pdf", "sheet", "page_count", "title")}
        data["ledger"] = wash_ledger.read_rows(result["hits"], data)
        return data
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(_PROBLEM) from exc


def _match(table, entries):
    m = mass_review._CAPTION.fullmatch(table["caption"])
    _require(m and m[1] == table["number"])
    _require(entries and len({row["code"] for row in entries}) == len(entries))
    # Одно название с другим кодом или один код с другим названием требует ручного решения.
    for row in entries:
        if row["code"] == _CODE:
            _require(_NAME.fullmatch(row["name"]))
        else:
            simple = re.sub(r"[\s\u00ad–—-]+", "", row["name"].casefold())
            _require(simple and "ломбетонныхизделий" not in simple
                     and "отходыбетонавкусковойформе" not in simple
                     and _CODE.replace(" ", "") not in simple)
    found = next((r for r in entries if r["code"] == _CODE), None)
    if found is None:
        return "absent", []
    _require(found["grade"] == _CODE[-1])
    changes = [key for key, column in (("mass", "mass"), ("volume", "m3"))
               if Decimal(table["total"][key].replace(",", ".")) != Decimal(found[column].replace(",", "."))]
    return ("different" if changes else "equal"), changes


def analyze(raw, table, count, volume):
    data = page_review.run(raw, table["start"], "mass_ledger", _PROBLEM)
    try:
        _require(data["title"]["code"] == table["mark"] and data["title"]["token"] == volume
                 and data["pdf"] == table["start"] and data["sheet"] == table["sheet"]
                 and data["page_count"] == count)
        ledger = data["ledger"]
        _require(_number(ledger["table"]) != _number(table["number"]))
        status, changes = _match(table, ledger["entries"])
        # Изображение и видимость текста сверяем PDFium по тем же байтам.
        _require(all(t["status_"+key] in ("exact", "rounded")
                     for t in ledger["totals"] for key in ("mass", "m3")))
        rendered = wash_ledger.render(raw, data, wash_review._same_text)
        return dict(rendered, code=_CODE, status=status, changes=changes,
                    source=table["number"], mark=table["mark"], sheet=table["sheet"],
                    mass=table["total"]["mass"], volume=table["total"]["volume"])
    except (ValueError, RuntimeError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(_PROBLEM) from exc


if __name__ == "__main__":
    page_review.emit(_extract(sys.stdin.buffer.read(), int(sys.argv[1])))
