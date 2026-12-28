"""Условное умножение по таблице выбросов и границы округления массы."""
from decimal import Decimal
from fractions import Fraction
from io import BytesIO
from pathlib import Path
import json
import shutil
import subprocess

import pytest

from pmoos.output import air_payment_page as layout
from pmoos.pipeline.air_payment import review


def calculate(mass, rate="1", factor="1", value="0,10"):
    return review([dict(mass=mass, rate=rate, value=value)], factor)["rows"][0]


@pytest.mark.parametrize("mass,rate,pay,rounded,fits", [
    ("0,1", "0,1", "0,01", "0,01", True),
    ("0,1", "0,1", "0", "0,01", False),
    ("0,1", "0,1", "0,02", "0,01", False),
    ("0,10", "1", "0,09", "0,10", False),
    ("0,10", "1", "0,11", "0,10", False),
    ("0,10", "0,99", "0,09", "0,10", True),
    ("0,1000", "0,99", "0,09", "0,10", False),
    ("0.10", "0.99", "0.09", "0,10", True),
    ("0,00", "2", "0,01", "0,00", True),
    ("0", "0", "0", "0,00", True),
    ("1", "0", "0,01", "0,00", False),
    ("0,105", "1", "0,10", "0,11", True),
    ("0,105", "1", "0,11", "0,11", True),
    ("10 234,5", "1", "10 234,5", "10234,50", True),
])
def test_payment_boundaries(mass, rate, pay, rounded, fits):
    r = calculate(mass, rate, value=pay)
    assert r["rounded"] == rounded and r["possible"] is fits
    assert r["different"] == (Decimal(rounded.replace(",", ".")) != Decimal(pay.replace(" ", "").replace(",", ".")))


@pytest.mark.parametrize("bad", ["", "-", None, "нет", True, "-0,1", "0.", "5%", "1e-2", "Infinity",
                                 "NaN", "1"*41, "0,1,1", "3 10", "6/7"])
def test_bad_number(bad):
    with pytest.raises(ValueError):
        calculate(bad)


def test_precision_and_rounding_stage():
    rows = [dict(mass="0,105", rate="1", value="0,11")]*2
    data = review(rows, "1")
    assert data["rounded"] == "0,22" and data["at_end"] == "0,21"
    assert (data["minimum"], data["maximum"]) == ("0,20", "0,22")
    assert data["lo_end"] == data["hi_end"] == "0,21"
    assert calculate("2,01", factor="0")["high"] == "0,00"
    with pytest.raises(ValueError):
        calculate("1", value="0,111")
    with pytest.raises(ValueError):
        review([], "1")


@pytest.mark.parametrize("q", ["0", "0.0", "1", "10", "2.02", "3.4567", "0.000000518", "1.18"])
def test_decimal_matches_exact_fractions(q):
    def money(v):
        return Fraction(v.replace(",", "."))*100

    for rate in ("0", "0.01", "1.5", "0.285", "103.789", "489321.4"):
        for k in ("0.09", "1", "1.011", "1.5"):
            step = 10**len(q.partition(".")[2])
            half = Fraction(1, step*2)
            price = Fraction(rate)*Fraction(k)*100
            payment = calculate(q, rate, k)
            lower = max(0, Fraction(q)-half)*price
            upper = (Fraction(q)+half)*price
            assert money(payment["lo"]) == lower
            assert money(payment["hi"]) == upper
            assert money(payment["low"]) == int(lower+Fraction(1, 2))
            assert money(payment["high"]) == -(-(upper+Fraction(1, 2))//1)-1
            assert money(payment["rounded"]) == int(Fraction(q)*price+Fraction(1, 2))


def merged(rule=None, color=(0, 0, 0), dy=0, factor="1,2"):
    fitz = pytest.importorskip("fitz")
    from PIL import Image
    with fitz.open() as doc:
        page = doc.new_page(width=400, height=600)
        page.insert_text((212, 153+dy), factor)
        if rule is not None:
            x, y, end = rule
            page.draw_line((x, y), (end, y), color=color, width=1.1)
        raw = doc.tobytes()
        frame = Image.open(BytesIO(page.get_pixmap(matrix=fitz.Matrix(3, 3)).tobytes()))
        box = list(page.search_for(factor)[0])
    bands = [(y, y+20, [50, 100, 150, 200, 250, 300]) for y in range(80, 200, 20)]
    hit = dict(page=1, sheet=1, size=[400, 600], boxes=[box], lines=[factor], bands=bands)
    air = dict(rows=[dict(mass="1", rate="2", value="2,4")]*3, factor=factor)
    return layout._grid(raw, hit, air, frame, 3, 3)


@pytest.mark.parametrize("rule", [(202, 140, 248), (202, 160, 205), (214, 142, 219)])
@pytest.mark.parametrize("color", [(0, 0, 0), (.81, .81, .81), (1, .87, .1)])
def test_separator_inside_column(rule, color):
    with pytest.raises(ValueError):
        merged(rule, color)


def test_common_factor():
    for params in ({}, dict(rule=(202, 140, 205), color=(1, 1, 1)), dict(dy=-1), dict(factor="1.2")):
        result = merged(**params)
        assert result["at_end"] == "7,20"
        assert result["common"]["rect"] == [200, 120, 250, 180]
    for params in (dict(dy=12), dict(factor="0")):
        with pytest.raises(ValueError):
            merged(**params)


def test_browser_checks_precise_amounts(tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Нужен Node.js")
    html = (Path(__file__).parents[1]/"app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("function costCents("):html.index("function costValid(")]
    rows = [dict(name="A", mass="0,10", rate="0,99", value="0,09", rect=[10, 10, 210, 40]),
            dict(name="Б", mass="0,1000", rate="0,99", value="0,09", rect=[10, 41, 210, 71]),
            dict(name="<в>", mass="0,105", rate="0", value="0", rect=[10, 72, 210, 82])]
    c = review(rows, "1")
    c["common"] = dict(rect=[101, 10, 149, 82], value="1")
    air = dict(rows=rows, factor="1", note=None, products=c, sum=c["printed"], total={"value": c["printed"]})
    script = tmp_path/"review.js"
    script.write_text(code+"\nconst a="+json.dumps(air)+";\n"+r"""
const assert=require("node:assert/strict"),esc=x=>String(x).replaceAll("<","&lt;").replaceAll(">","&gt;");
const good=v=>airProductsValid(v,{},x=>!!x.rect), pick=(k,s)=>esc(s);
assert.ok(good(a));
assert.ok(good({...a,products:null}));
assert.match(airPaymentPanel(a,pick),/точности массы недостаточно/);
assert.match(airPaymentPanel(a,pick),/&lt;в&gt;/);
assert.match(airPaymentPanel({...a,products:null},pick),/Умножение не выполнено/);
assert.match(airPaymentDetail(a,0),/от 0,09 до 0,10/);
for (const modify of [
  m=>m.products.maximum="0,001",m=>m.products.rows[0].different=false,
  m=>m.products.rows[1].possible=true,m=>m.rows[0].mass="0,1000",m=>m.products.common.value="3",
  m=>m.products.at_end="1",m=>m.products.common.rect[1]++,m=>m.products.rows[0].lo="abc",
  m=>m.products.rows.reverse(),m=>m.products.rows.pop(),m=>m.products.lo_end="1"
]){
  const m=structuredClone(a);modify(m);assert.equal(good(m),false);
}
""", encoding="utf-8")
    subprocess.run([node, str(script)], check=True)
