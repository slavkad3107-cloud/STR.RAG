"""Плата в том же томе ООС. Связь с расчётом массы по названию и классу, без подстановки кода."""
from __future__ import annotations

import re
import unicodedata

from . import fee_review as fee, mass_review, staff_review, wash_fee
from ..pipeline.fee_source import single_complex

_ERROR = ("Строка бетонного лома в таблице 7.5 не подтверждена. Сверьте оба листа, полное название, "
          "класс опасности и количество вручную. Не переносите массу похожей смеси.")
_LOM = re.compile(mass_review._NAME, re.I)
_LOOKALIKE = str.maketrans("aeopcyxkmtbh", "аеорсухкмтвн")


def _conflict(name):
    # В PDF могут смешиваться алфавиты. Такая строка запрещает однозначное
    # сопоставление, но сама по себе никогда не становится выбранной строкой.
    text = unicodedata.normalize("NFKC", name).casefold().translate(_LOOKALIKE)
    flat = re.sub(r"[^а-яё0-9]+", "", text).replace("й", "и")
    return ("ломбетонныхизделии" in flat or "отходыбетонавкусковоиформе" in flat
            or "82220101215" in flat or ("кусков" in flat and "бетон" in flat))


def _require(ok):
    if not ok:
        raise ValueError(_ERROR)


def _match(rows):
    # Не подбирать по количеству, цене, порядку следования или номеру строки.
    # Одинаковое начало названия ещё не означает, что это не другой вид отхода.
    found = []
    for pos, row in enumerate(rows, 1):
        _require(row["number"] == str(pos))
        name = " ".join(row["name"].split())
        if _LOM.fullmatch(name):
            _require(row["hazard"] == "5")
            found.append(row)
        else:
            _require(name and not _conflict(name))
    _require(len(found) == 1)
    item = found[0]
    _require(item.get("rounded") and item.get("exact") and len(item["values"]) == 4)
    return item


def analyze(raw, table, count, volume):
    """Таблица массы уже проверена по текущему буферу PDF, см. source_books.read."""
    selected = fee._verified(raw, table["start"])
    try:
        title = selected["title"]
        _require(staff_review._oos_part(title) and title["token"] == volume
                 and title["code"] == table["mark"] and count == selected["page_count"])
        caption = mass_review._CAPTION.fullmatch(table["caption"])
        _require(caption and caption[1] == table["number"])
        _require(selected["pages"][0] > table["start"]
                 and selected["pages"][0]-selected["sheets"][0] == table["start"]-table["sheet"])
        charge = selected["table"]
        _require(charge["table_no"] == "7.5" and charge["fee_source"]["units_read"])
        _require(single_complex(charge["fee_source"]["caption"], title["pk"]))
        wash_fee._totals(charge["items"])
        result = fee._present(raw, selected)
        item = _match(result["calc"]["rows"])
        mass = table["total"]["mass"]
        origin = dict(table=table["number"], page=table["start"], sheet=table["sheet"],
                      mass=mass, row=item["number"], comparison=wash_fee._mass(mass, item["values"][0]))
        return dict(result, from_mass=origin)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError(_ERROR) from exc
