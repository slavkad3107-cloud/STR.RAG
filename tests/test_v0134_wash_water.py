"""Сверка воды. В учебной таблице четыре разные концентрации."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import wash_water as water, wash_review as wr
from pmoos.output.pdf_reference import _font_path

fitz = pytest.importorskip("fitz")
CONDITIONS = [
    "4.1. Водопотребление и водоотведение на период реконструкции",
    "плане раздела 122-П-2/ПОС1, на графической части). Для предотвращения загрязнения при-",
    "легающих улиц на выезде со строительной площадки организуется мойка колес автотранспорта",
    "установкой «Мойдодыр» с замкнутой циркуляцией воды, производительностью 1,20 м3/час. Сточ-",
    "Таблица 4.1.", "Характеристики очистной установки мойки колес автотранспорта",
    "Концентрации загрязняющих веществ на входе и выходе очистной установки, мг/л",
    "на входе", "на выходе (влажность 57%)", "взвеш. Вещества", "нефтепр.", "Взвеш. Вещества", "нефтепр.",
    "2600", "110", "170", "41",
    "В результате зачистки емкости установки мойки колес образуются отходы «осадок (шлам)",
    "механической очистки нефтесодержащих сточных вод, содержащий нефтепродукты в количестве",
    "менее 15 %, обводненный» (7 23 101 01 39 4). Расчет объемов образования отходов представлен в",
    "разделе 5 данного тома.",
]


def test_pairs_and_independent_humidity():
    data = water._values(CONDITIONS)
    assert data == dict(limits=["2600", "170", "110", "41"], humidity="57", flow="1,20")
    assert water._changes(dict(data, humidity="25", flow="1,2"), data) == []


@pytest.mark.parametrize("i,field", [
    (13, "suspended_in"), (14, "oil_in"), (15, "suspended_out"), (16, "oil_out"), (3, "flow")
])
def test_one_digit_in_one_cell(i, field):
    rows = CONDITIONS.copy()
    rows[i] = rows[i].replace("1,20", "1,23") if i == 3 else "97"
    assert water._changes(water._values(CONDITIONS), water._values(rows)) == [field]


@pytest.mark.parametrize("index,old,new", [
    (0, "реконструкции", "эксплуатации"), (1, "предотвращения", "оценки"),
    (2, "организуется", "не ведется"), (3, "1,20", "0"), (3, "м3/час", "л/мин"),
    (3, "м3/час", "кВт"), (4, "4.1.", "4.11."), (5, "мойки", "погрузки"),
    (6, "мг/л", "мг/м3"), (7, "входе", "выходе"), (8, "выходе", "входе"),
    (8, "57%", "157%"), (8, "57%", "57"), (9, "взвеш. Вещества", "нефтепр."),
    (10, "нефтепр.", "ПАВ"), (11, "Взвеш.", "Растворённые"), (12, "нефтепр.", "ПАВ"),
    (13, "2600", "-1"), (14, "110", "1/2"), (15, "170", "16%"), (16, "41", ""),
    (17, "осадок", "вещества"), (18, "сточных", "подземных"), (19, "39 4", "39 3"), (20, "5", "6")
])
def test_wrong_association(index, old, new):
    rows = CONDITIONS.copy()
    assert old in rows[index]
    rows[index] = rows[index].replace(old, new)
    with pytest.raises(ValueError):
        water._values(rows)


def sample(change=""):
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    previous = runpy.run_path(str(Path(__file__).with_name("test_v0133_wash.py")))
    raw = previous["sample"]()
    with fitz.open(stream=raw, filetype="pdf") as doc:
        page = doc.new_page(pno=2, width=700, height=800)

        def text(x, y, value, center=False):
            if center:
                x -= fitz.Font(fontfile=font).text_length(value, fontsize=9)/2
            page.insert_text((x, y), value, fontname="T1", fontfile=font, fontsize=9)

        for x, label in [(320, "122-П-2/ООС"), (560, "Лист"), (615, "19")]:
            text(x, 756, label)
        text(615, 24, "19")
        for i, line in enumerate(CONDITIONS[:6]):
            text(80, 90+i*18, line)
        edges = [80, 210, 340, 470, 600]
        for j, values in enumerate((CONDITIONS[6:7], CONDITIONS[7:9], CONDITIONS[9:13], CONDITIONS[13:17])):
            bounds = edges[::4//len(values)]
            y = 201+18*j
            for x in bounds:
                page.draw_rect((x, y, x+.5, y+17.5), color=None, fill=(0, 0, 0))
            for i, v in enumerate(values):
                text((bounds[i]+bounds[i+1])/2, y+12, v, True)
        for j in range(5):
            y = 200.5+18*j
            page.draw_rect((80, y, 600.5, y+.5), color=None, fill=(0, 0, 0))
        for i, s in enumerate(CONDITIONS[17:]):
            text(80, 300+18*i, s)
        if change == "line":
            page.draw_line((225, 255), (225, 271), color=(0, 0, 0), width=.55)
        elif change == "stroke":
            page.draw_line((221, 257), (240, 257), color=(0, 0, 0), width=.55)
        elif change == "text":
            text(234, 267, "900")
        elif change == "cover":
            page.draw_rect((339, 222, 341, 268), color=None, fill=(1, 1, 1))
        return doc.tobytes()


@pytest.fixture(scope="module")
def water_source():
    raw = sample()
    result = wr._review(raw)
    assert result["water"] is not None
    return raw, result


def test_real_pdf_crosscheck(water_source):
    raw, _ = water_source
    r = wr.analyze(raw)
    assert r["inputs"]["pdf"] == 5 and r["calc"]["product"] == "1,000"
    w = r["water"]
    assert w["pdf"] == 3 and w["sheet"] == 19 and w["changes"] == ["oil_out"]
    assert len(w["hit"]["areas"]) == 8
    assert w["hit"]["areas"][5][0] > w["hit"]["areas"][6][0]


@pytest.mark.parametrize("change", ["line", "stroke", "text", "cover"])
def test_optional_bad_table_keeps_main_result(change):
    raw = sample(change)
    r = wr.validate(wr._review(raw), raw)
    assert r["water"] is None and r["days"] == 125


@pytest.mark.parametrize("field,value", [
    ("flow", "1,3"), ("limits", []), ("pdf", 4), ("sheet", False),
    ("humidity", "25"), ("changes", []), ("hit", None)
])
def test_changes_in_child_result(water_source, field, value):
    raw, r = water_source
    received = deepcopy(r)
    received["water"][field] = value
    checked = wr.validate(received, raw)
    assert checked["water"] is None and checked["mass"] == "0,96"


def test_failed_optional_render_does_not_hide_primary_pages(water_source, monkeypatch):
    from pmoos.output import source_page
    raw, _ = water_source
    real = source_page._render

    def simulate(src, n):
        if n == 3:
            raise ValueError("Нет страницы")
        return real(src, n)
    monkeypatch.setattr(source_page, "_render", simulate)
    got = wr.analyze(raw)
    assert got["water"] is None and len(got["hits"]) == 2 and got["inputs"]["units"] == 1
