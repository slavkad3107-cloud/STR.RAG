"""Перечень из трёх строк. Точка переноса не привязана к номеру, названию объекта или значению."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import wash_ledger as ledger, wash_review as review
from pmoos.output.pdf_reference import _font_path

fitz = pytest.importorskip("fitz")


def sample(*, split=False, cover=None, mass="0,960", volume="0,6", code="7 23 101 01 39 4"):
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    raw = runpy.run_path(str(Path(__file__).with_name("test_v0133_wash.py")))["sample"]()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        def text(x, y, value, size=9):
            page.insert_text((x, y), value, fontname="T1", fontfile=font, fontsize=size)

        def rule(x, top, r, end):
            page.draw_rect((x, top, r, end), color=None, fill=(0, 0, 0))

        def horizontal(edges, y):
            for x, r in zip(edges, edges[1:]):
                rule(x+.5, y-.5, r, y)

        def band(edges, top, height):
            for x in edges:
                rule(x, top, x+.5, top+height-.5)

        xs = [80, 107, 332, 435, 505, 590, 675]
        head = xs[:-2]+xs[-1:]
        sums = xs[:1]+xs[-3:]
        rows = [
            ["1", ["Отходы грунта"], "8 11 111 11 11 4", "4", "3,2135", "2,15"],
            ["2", ["Осадок (шлам) механической очистки нефтесодержащих",
                   "сточных вод, содержащий нефтепродукты в количестве",
                   "менее 15 %, обводненный (вид обращения – размещение)"], code, "4", volume, mass],
            ["Итого 4-го класса опасности", "3,8135", "3,110"],
            ["3", ["Бой кирпича"], "8 11 111 11 11 5", "5", "1,002", "0,1117"],
            ["Итого 5-го класса опасности", "1,002", "0,1117"],
            ["Итого:", "4,816", "3,222"]]
        for j, entries in enumerate([rows[:1], rows[1:]] if split else [rows]):
            page = doc.new_page(width=700, height=800)
            for x, value in [(320, "122-П-2/ООС"), (560, "Лист"), (615, str(22+j))]:
                text(x, 756, value)
            text(615, 24, str(22+j))
            if not j:
                for i, t in enumerate([ledger._SECTION, "Перечень отходов с описанием классов опасности",
                                       "представлен в таблице 5.19.", "Таблица 5.19.",
                                       "Перечень отходов, образующихся при реконструкции проезда"]):
                    text(80, 80+i*18, t)
            horizontal(head, 180)
            band(head, 180, 34)
            band(xs, 214, 18)
            horizontal(xs[-3:], 214)
            for x, header in zip(xs, [["№", "п.п."], ["Наименование образующихся строительных отходов"],
                                     ["Код по ФККО"], ["Класс", "опасности", "(I-V)"],
                                     ["Количество (за весь период", "реконструкции)"]]):
                for i, t in enumerate(header):
                    text(x+3, 193+13*i, t, 8)
            text(542, 227, "м3")
            text(624, 227, "т")
            top = 232
            previous = xs
            for row in entries:
                edges = xs if len(row) == 6 else sums
                horizontal(xs if len(previous) == 7 or len(edges) == 7 else sums, top)
                band(edges, top, 51)
                for x, s in zip(edges, row):
                    if isinstance(s, list):
                        for i, t in enumerate(s):
                            text(x+4, top+13+13*i, t, 7)
                    else:
                        text(x+4, top+23, s)
                previous = edges
                top += 51
            horizontal(previous, top)
            if cover and j == int(split):
                page.draw_rect(cover, color=None, fill=(1, 1, 1))
        return doc.tobytes()


@pytest.fixture(scope="module")
def result():
    raw = sample()
    res = review._review(raw)
    assert res["ledger"]
    return raw, res


@pytest.mark.parametrize("split", [True, False])
def test_review_and_images(split):
    d = review.analyze(sample(split=split))
    g = d["ledger"]
    assert d["inputs"]["mass"] == "0,96" and g and g["row"]["mass"] == "0,960"
    assert d["inputs"]["m3"] == "0,600" and g["row"]["m3"] == "0,6" and not g["changes"]
    assert g["table"] == "5.19" and g["head"]["page"] == 5 and g["count"] == 3
    assert g["row"]["page"] == 5+split and g["row"]["sheet"] == 22+split
    assert len(g["hits"]) == 1+split and all(h["image"].startswith("data:image/png") for h in g["hits"])
    assert [t["status_mass"] for t in g["totals"]] == ["exact", "exact", "rounded"]
    assert [t["status_m3"] for t in g["totals"]] == ["exact", "exact", "rounded"]
    assert g["totals"][-1]["sum_m3"] == "4,8155" and g["totals"][-1]["sum_mass"] == "3,2217"
    assert not d.get("water")


@pytest.mark.parametrize("keys", [("mass",), ("m3",), ("mass", "m3")])
def test_changes_with_independent_total(keys):
    d = review._review(sample(mass="2,10" if "mass" in keys else "0,960",
                              volume="4,12" if "m3" in keys else "0,6"))["ledger"]
    assert d["changes"] == list(keys)
    for k in keys:
        assert [x["status_"+k] for x in d["totals"]] == ["different", "exact", "different"]


@pytest.mark.parametrize("mask", [
    (588, 294, 592, 321), (509, 331, 670, 335), (588, 217, 592, 228), (337, 299, 397, 312),
    (593, 294, 598, 309), (514, 300, 515, 307), (588, 441, 592, 467),
])
def test_covered_border_code_or_value(mask):
    d = review._review(sample(cover=mask))
    assert d["ledger"] is None and d["mass"] == "0,96"


def test_empty_white_space():
    assert review._review(sample(cover=(545, 315, 565, 328)))["ledger"]


@pytest.mark.parametrize("field,value", [
    ("count", 4), ("table", "5.10"), ("changes", ["mass"]), ("totals", []), ("hits", []),
    ("row", {}), ("head", None), ("row.code", "7 23 101 01 38 4"), ("row.mass", "0,6"),
    ("row.number", "1"), ("row.sheet", 20), ("row.rect", [1, 2, 3, 4]),
])
def test_recheck_from_worker(result, field, value):
    raw, data = result
    bad = deepcopy(data)
    obj = bad["ledger"]
    if "." in field:
        name, field = field.split(".")
        obj = obj[name]
    obj[field] = value
    checked = review.validate(bad, raw)
    assert checked["ledger"] is None and checked["mass"] == "0,96"


@pytest.mark.parametrize("key,sub", [
    ("Таблица 5.19.", "Таблица 5.91."), ("Итого:", "Справочно"), ("м3", "т"), ("т", "кг"),
    ("7 23 101 01 39 4", "7 23 101 01 38 4"), ("7 23 101 01 39 4", "7 23 101 01 39 5"),
    ("Код по ФККО", "Обозначение"), ("Лист", "Стр."), ("3,2135", "3,2a35"),
    ("Отходы грунта", "Отходы грунта"), ("1", "3"), ("Итого 4-го класса опасности", "Итого 5-го класса опасности"),
    ("менее 15 %, обводненный (вид обращения – размещение)", "менее 15 %, обезвоженный (вид обращения – размещение)"),
])
def test_must_match_grid_and_captions(result, key, sub):
    raw, data = result
    bad = deepcopy(data)
    hit = bad["ledger"]["hits"][0]
    idx = hit["lines"].index(key)
    hit["lines"][idx] = sub
    if key == sub:
        hit["boxes"][idx] = hit["boxes"][idx-1]
    assert review.validate(bad, raw)["ledger"] is None


@pytest.mark.parametrize("mask", [
    (588, 294, 592, 321), (509, 331, 670, 335), (588, 217, 592, 228), (337, 299, 397, 312),
    (593, 294, 598, 309), (514, 300, 515, 307), (588, 441, 592, 467),
])
def test_stale_child_bounds_cannot_confirm_hidden_grid_or_number(result, mask, monkeypatch):
    import hashlib
    raw = sample(cover=mask)
    stale = dict(deepcopy(result[1]), digest=hashlib.sha256(raw).hexdigest())
    monkeypatch.setattr(review.page_review, "run", lambda *args: review.validate(stale, raw))
    got = review.analyze(raw)
    assert got["ledger"] is None and got["inputs"]["mass"] == "0,96"


@pytest.mark.parametrize("coord", ["left", "top"])
def test_consistent_but_shifted_bands(result, coord):
    raw, data = result
    bad = deepcopy(data)
    base = review.validate(data, raw)
    hits = bad["ledger"]["hits"]
    bands = hits[0]["bands"]
    if coord == "left":
        for _, _, edges in bands:
            edges[0] -= 18
    else:
        for i in [2, 3]:
            top, bottom, edges = bands[i]
            bands[i] = (top+4 if i == 3 else top, bottom+4 if i == 2 else bottom, edges)
    base["ledger"] = ledger.unpack(hits, base)
    with pytest.raises(ValueError):
        ledger.render(raw, base, review._same_text)


def test_multiple_ledger_sources_not_selected():
    raw = sample()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        doc.fullcopy_page(4)
        got = review._review(doc.tobytes())
    assert got["ledger"] is None and got["mass"] == "0,96"


def test_same_numbers_but_different_code():
    assert review._review(sample(code="7 23 101 01 38 4"))["ledger"] is None
