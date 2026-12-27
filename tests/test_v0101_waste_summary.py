"""Различия между строками бытовых отходов, общим итогом и текстом под таблицей."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import waste_math as calc, waste_review as review, waste_summary as summary

fitz = pytest.importorskip("fitz")
fixture = runpy.run_path(str(Path(__file__).with_name("test_v085_waste_tables.py")))
ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]


def _table():
    common = dict(days="168", K="168/250", K_printed="0,672", K_raw="168/250 = 0,672")
    rows = [dict(role="Рабочие", unit="на 1 рабочего", N="0,22", people="33", rho="0,18",
                 V="4,879", M="0,878", **common),
            dict(role="Сотрудники", unit="на 1 сотрудника", N="1,1", people="5", rho="0,1",
                 V="3,969", M="0,714", **common)]
    return dict(rows=rows, total=dict(V="8,575", M="1,592"))


def test_density_and_volume_are_independent_questions():
    source = _table()
    before = deepcopy(source)
    result = calc.calculate(source)
    mass, volume = result["findings"]
    assert "3,969 × 0,18" in mass and "0,397" in mass and "0,714" in mass
    assert "4,879 + 3,696" in volume and "8,848" in volume and "8,575" in volume
    assert source == before
    for row in result["checks"]:
        if row["label"] == "Сотрудники. Масса по напечатанному объёму":
            assert not row["ok"] and row["calculated"] == "0,397"


@pytest.mark.parametrize("kind", ["days", "ratio", "print", "partial", "n", "people"])
def test_period_and_conditions_must_agree(kind):
    source = _table()
    row = source["rows"][0]
    if kind == "days":
        row["days"] = "196"
    if kind == "ratio":
        row.update(K="168/365", K_raw="168/365=0,672")
    if kind == "print":
        row.update(K_printed="0,67", K_raw="168/250=0,67")
    if kind == "partial":
        row.update(K_printed="", K_raw="168/250")
    if kind in ("n", "people"):
        row["N" if kind == "n" else "people"] = "0"
    assert not calc.calculate(source)["findings"]


@pytest.mark.parametrize("volume,mass,own,other,match", [
    ("4,840", "0,871", "0,1", ["0,18"], True),
    ("4,840", "0,871", "0,1", ["0,18", "0,180"], True),
    ("4,840", "0,871", "0,1", ["0,17996", "0,18"], False),
    ("3,969", "0,714", "0,10", ["0.18"], True),
    ("3,696", "0,714", "0,10", ["0.18"], False),
    ("6,292", "1,113", "0,18", ["0,1"], False),
    ("5,643", "0,564", "0,1", ["0,18"], False),
    ("0,01", "0,001", "0,18", ["0,10"], False),
    ("0,100", "0,018", "0,10", ["0,18", "0,181"], False),
    ("0,10", "0,011", "0,10", ["0,11"], False),
    ("2.000", "0.220", "0.20", ["0.11", "0.31"], True),
    ("17,600", "3,168", "0,18", ["0,180"], False),
    ("0", "0", "0,18", ["0,1"], False),
])
def test_print_resolution_and_unique_density(volume, mass, own, other, match):
    row = dict(role="Сотрудники", V=volume, M=mass, rho=own)
    choices = [row]+[dict(rho=x, role="Рабочие") for x in other]
    message = calc._density_match(row, choices)
    assert bool(message) == match
    if len(other) > 1 and len({calc.Fraction(s.replace(",", ".")) for s in other}) == 1:
        assert "Рабочие" not in message and "других строк" in message


def test_volume_is_not_suggested_when_total_already_agrees():
    table = _table()
    table["total"]["V"] = "8,848"
    mass, = calc.calculate(table)["findings"]
    assert "плотностью" in mass


def _pdf(kind=""):
    with fitz.open() as pdf:
        def line(t, x, y):
            p.insert_text((x, y), t, fontname="Fixture", fontsize=10)

        code = "41-П-4/ООС"
        for i in range(3):
            p = pdf.new_page(width=750, height=800)
            p.insert_font(fontname="Fixture", fontbuffer=fitz.Font("helv").buffer)
            if i < 2:
                line(code, 110, 82)
                line("Часть 4. IV пусковой комплекс", 110, 111)
                line("Том 8.4", 110, 141)
                if i and kind == "title":
                    line("I", 365, 111)
                continue
            line("52-П-4/ООС" if kind == "code" else code, 315, 761)
            line("Лист", 680, 742)
            line("27", 686, 762)
            fixture["_draw"](p, top=65)
            if kind == "stamp":
                line("2", 675, 762)
            if kind == "absent":
                continue
            pk = {"neutral": "", "same": "IV пускового комплекса ", "unrecognized": "II ПК "}.get(
                kind, "V пускового комплекса ")
            total = fixture["_TEXT"][(4, 5)].split()[0]
            m = fixture["_TEXT"][(4, 6)].split()[0]
            if kind == "number":
                m = "123,123"
            if kind == "unit":
                m += " кг"
            line("Количество отхода Мусор от офисных и бытовых помещений организаций несортиро-", 61, 269)
            line("ванный (исключая крупногабаритный), образующегося в процессе жизнедеятельности работ-", 49, 284)
            line(f"ников, занятых на реконструкции {pk}автодороги составит - {m} т/период", 49, 299)
            line(f"({total} м3/ период).", 49, 314)
            if kind == "hidden":
                p.draw_rect(fitz.Rect(55, 286, 355, 302), fill=(1, 1, 1))
            if kind == "extra":
                line("I", 610, 299)
            if kind == "between":
                line("другой вид отхода", 90, 258)
        return pdf.tobytes()


def _report(kind=""):
    return review.analyze(_pdf(kind), 3)["tables"][0]


@pytest.mark.parametrize("qualifier", ["I–III", "I/III", "за исключением III", "кроме IV", "III и IV",
                                      "не III", "III–IV", "I, II и III", "а также II"])
def test_qualified_or_multiple_complexes(qualifier):
    with fitz.open(stream=_pdf(), filetype="pdf") as doc:
        rows = summary.basis._records(doc[2])[-4:]
        lines = [r[0].replace("V пускового", qualifier+" пускового") for r in rows]
        with pytest.raises(ValueError):
            summary._paragraph(lines)


@pytest.mark.parametrize("kind,stated,count", [("", "V", 1), ("same", "IV", 0), ("neutral", "", 1), ("number", "V", 2)])
def test_pdf_summary(kind, stated, count):
    report = _report(kind)
    s = report["summary"]
    assert s["target"] == "IV" and s["stated"] == stated
    assert s["sheet"] == 27 and s["token"] == "8.4" and len(s["notes"]) == count
    assert s["box"][1] > report["total"]["cell_boxes"][0][3]
    assert "несортированный" in s["quote"]
    if kind == "number":
        assert "123,123" in s["notes"][-1]


@pytest.mark.parametrize("kind", ["absent", "title", "hidden", "code", "stamp", "unit", "extra",
                                  "between", "unrecognized"])
def test_uncertain_summary_does_not_prevent_table_check(kind):
    report = _report(kind)
    assert "summary" not in report and report["checks"]
    assert "Пояснение под таблицей" in report["notes"][-1]


@pytest.fixture(scope="module")
def result():
    return _report()


@pytest.mark.parametrize("kind", ["ok", "caption", "note", "pk", "stamp", "sheet", "box", "unit",
                                  "empty", "wrong_sum", "malformed"])
def test_summary_screen(tmp_path, result, kind):
    obj = json.dumps([result, kind], ensure_ascii=False)
    ui(tmp_path, "const [t,kind]="+obj+";\n"+"""
const s=t.summary;
if(kind==="pk")s.stated="III";
if(kind==="stamp")s.code="";
if(kind==="sheet")s.sheet=-3;
if(kind==="box")s.box[1]=0;
if(kind==="caption")s.quote="Пусто";
if(kind==="unit")s.quote=s.quote.replace("т/период","кг");
if(kind==="empty")s.notes=[];
if(kind==="wrong_sum")s.M="124";
if(kind==="note")s.notes=[null];
if(kind==="malformed")t.findings=[""];
t.start=61;
fetchNoise=()=>reportData([t]);
await openSource(true);await click("wasteCheck");
if(kind==="ok"){
 assert.ok(result().innerHTML.includes(s.quote));
 await click("wasteParagraph0");assert.ok(marker());
 assert.equal(marker().style.top,s.box[1]*100/t.page_size[1]+"%");
 await click("noiseCopy");
 assert.ok(copied[0].includes(s.quote)&&copied[0].includes(s.notes[0]));
 await click("noiseBack");assert.ok(!marker());
}else assert.ok(!result().innerHTML.includes("wasteParagraph0"));
""")
