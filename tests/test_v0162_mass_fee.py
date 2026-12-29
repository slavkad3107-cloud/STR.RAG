"""Плата в том же PDF. Отказ от угадывания по сумме, номеру и похожему названию."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

from pmoos.output import mass_fee as link

prior = runpy.run_path(str(Path(__file__).with_name("test_v0157_book_mass.py")))
case = prior["case"]
prepared = prior["prepared"]
WASTE = "Лом бетонных изделий, отходы бетона в кусковой форме"
MIX = "Лом бетонных, железобетонных изделий в смеси при демонтаже строительных конструкций"
CODE = "100-П-2/ООС"
VOLUME = "8.2"


def fee_line(n, name=WASTE, grade="5", quantity="1,2"):
    return dict(number=str(n), name=name, hazard=grade, page=9, index=n,
                values=[quantity, "5", "1", "6"], exact="6", rounded="6")


def test_match_full_name_even_when_neighbour_has_same_mass():
    rows = [fee_line(1, MIX, "4"), fee_line(2, WASTE.upper().replace(" ", "\n")), fee_line(3, "Бой кирпича")]
    assert link._match(rows) is rows[1]


@pytest.mark.parametrize("rows", [
    [], [fee_line(1, MIX, "4")], [fee_line(1, grade="4")], [fee_line(1, grade="V")],
    [fee_line(1), fee_line(2, quantity="3,7")], [fee_line(1, grade="4"), fee_line(2)],
    [fee_line(1, WASTE.replace("о", "o"))],
    [fee_line(1), fee_line(2, WASTE.replace("й", "и"))],
    [fee_line(1), fee_line(2, "Отходы бетона в кусковой форме")],
    [fee_line(1), fee_line(2, WASTE.replace("о", "o"))],
    [fee_line(1), fee_line(2, WASTE.replace("о", "ｏ").replace("с", "c"))],
    [fee_line(1), fee_line(2, WASTE.replace("Лом", "Бой").replace("отходы", "отх."))],
    [fee_line(1), fee_line(2, WASTE+" (утилизация)")], [fee_line(1, WASTE+" (вид обращения – размещение)")],
    [fee_line(1), fee_line(2, WASTE.replace("бетона", "бето-на"))],
    [fee_line(1), fee_line(2, "Отходы с кодом 8 22 201 01 21 5")],
    [fee_line(2)], [fee_line(1), fee_line(1, MIX, "4")], [dict(fee_line(1), rounded=None)],
])
def test_unconfirmed(rows):
    with pytest.raises(ValueError):
        link._match(rows)


@pytest.fixture
def charge(monkeypatch):
    header = dict(code=CODE, token=VOLUME, pk="2")
    src = dict(start=4, sheet=3, mark=CODE, number="5.6", total={"mass": "1,20"},
               caption="Таблица 5.6. "+WASTE+" (8 22 201 01 21 5)")
    parsed = dict(title=header, page_count=10, pages=[8, 9], sheets=[7, 8],
                  table=dict(table_no="7.5", items=[], fee_source=dict(
                      units_read=True, caption="II пусковой комплекс")))
    rows = [fee_line(1, MIX, "4"), fee_line(2)]
    monkeypatch.setattr(link.fee, "_verified", lambda *_: parsed)
    monkeypatch.setattr(link.fee, "_present", lambda *_: {"calc": {"rows": rows}})
    monkeypatch.setattr(link.wash_fee, "_totals", lambda *_: [])
    return src, parsed, rows


@pytest.mark.parametrize("mass, status", [("1,2", "exact"), ("1,201", "rounded"), ("1,25", "different"),
                                          ("1,21", "rounded"), ("1,200", "exact")])
def test_controlled_precision(charge, mass, status):
    src, _, _ = charge
    src["total"]["mass"] = mass
    result = link.analyze(b"", src, 10, VOLUME)["from_mass"]
    assert result == dict(table="5.6", page=4, sheet=3, mass=mass, row="2", comparison=status)


@pytest.mark.parametrize("field", ["pk", "token", "mark", "pages", "order", "sheet", "units", "caption",
                                   "wrong_table", "wrong_code", "other_fee", "empty_mass"])
def test_check_volume_before_pairing(charge, field):
    src, parsed, _ = charge
    if field == "pk":
        parsed["title"]["pk"] = "1"
    if field == "token":
        parsed["title"]["token"] = "9.2"
    if field == "mark":
        src["mark"] = "101-П-2/ООС"
    if field == "pages":
        parsed["page_count"] = 12
    if field == "order":
        src.update(start=8, sheet=7)
    if field == "sheet":
        parsed["sheets"] = [5, 6]
    if field == "units":
        parsed["table"]["fee_source"]["units_read"] = False
    if field == "caption":
        src["caption"] += " Продолжение"
    if field == "wrong_table":
        src["number"] = "5.5"
    if field == "wrong_code":
        src["caption"] = src["caption"].replace("21 5", "21 4")
    if field == "other_fee":
        parsed["table"]["table_no"] = "7.6"
    if field == "empty_mass":
        src["total"]["mass"] = "—"
    with pytest.raises(ValueError):
        link.analyze(b"", src, 10, VOLUME)


@pytest.mark.parametrize("reason", ["wrong_page", "wrong_table", "wrong_hash", "wrong_code",
                                    "wrong_hit", "ambiguous", "duplicate", "other_start",
                                    "no_table", "other_title", "no_target", "mixed", "other_bytes"])
def test_decline_before_work(prepared, reason, monkeypatch):
    prepared.query["check"] = "mass_fee"
    monkeypatch.setattr(link, "analyze", lambda *_: pytest.fail("Рано проверять плату"))
    prior["test_stale_or_ambiguous"](prepared, reason)


def test_same_document_only(prepared, monkeypatch):
    from app.gui import server
    doc = prepared
    doc.query["check"] = "mass_fee"
    doc.rows.append(dict(number="5.4", start=1))
    before = deepcopy(doc.answer)

    def verify(raw, item, count, volume):
        assert raw == doc.raw and item == doc.rows[0] and count == 2
        return dict(from_mass=dict(row="3"), pages=count)

    monkeypatch.setattr(link, "analyze", verify)
    result = server.api_source_page(doc.query, doc.raw)
    assert result["from_mass"]["row"] == "3" and result["number"] == str(doc.query["number"])
    assert result["sha256"] == doc.sha and result["page"] == 1
    assert doc.answer == before


def test_fee_note_and_matching_in_browser(tmp_path):
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Нужен Node.js")
    html = (Path(__file__).resolve().parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("function massFeeValid("):html.index("async function inspectFee(")]
    code += html[html.index("function transferMass("):html.index("function transferValid(")]
    code += html[html.index("function massFormula("):html.index("function massNotes(")]
    f = tmp_path / "mass_fee.cjs"
    f.write_text(code + r"""
const assert=require("node:assert/strict"),esc=String;
const t={number:"5.6",start:4,sheet:3,mark:"100-П-2/ООС",total:{mass:"1,20",mass_matches:true,volume_matches:true},
  rows:[{density:null}],summary:{matches:true}};
const g={mark:t.mark,mass:"1,20",source:t.number,hits:[{page:7}],entries:[],table:"5.9"};
const source={pages:10,sha256:"c".repeat(64),file:"Пример.pdf"};
const link={source,t,g,volume:"8.2"},row={number:"3",name:"Лом бетонных изделий,отходы бетона в кусковой форме",
    hazard:"5",rounded:"6",values:["1,2","5","1","6"]};
const d={...source,page:4,title:{code:t.mark,pk:"2"},volume:"8.2",hits:[{page:8,sheet:7}],
  calc:{rows:[row]},from_mass:{row:"3",table:"5.6",page:4,sheet:3,mass:"1,20",comparison:"exact"}};
assert.ok(massFeeValid(link,d));
assert.ok(!massFeeValid(link,{...d,sha256:"b".repeat(64)}));
assert.ok(!massFeeValid(link,{...d,volume:"8.3"}));
assert.ok(!massFeeValid(link,{...d,volume:"9.2"}));
assert.ok(!massFeeValid(link,{...d,calc:{rows:[row,row]}}));
assert.ok(!massFeeValid(link,{...d,calc:{rows:[{...row,hazard:"4"}]}}));
assert.match(massFeeNote(link,d),/Совпали напечатанные массы/);
for(const key of ["volume_matches","mass_matches"]){
 t.total[key]=false;
 assert.match(massFeeNote(link,d),/расходится с суммой строк/);
 assert.doesNotMatch(massFeeNote(link,d),/Совпали напечатанные массы/);
 t.total[key]=true;
}
t.summary.matches=false;
assert.match(massFeeNote(link,d),/Пояснение под таблицей отличается/);
""", encoding="utf-8")
    subprocess.run([node, str(f)], check=True, timeout=20)


@pytest.mark.parametrize("caption", [
    "I пусковой комплекс", "П.К. 1", "І пусковой комплекс", "I п.к.", "П.К. № 3",
    "1-й и 2-й ПК", "1-й и 2-й пусковые комплексы", "ПК 2-й и 3-й", "ПК 2.1",
    "II ПК, III пуск. компл.", "III пуск. компл. (II ПК)", "II ПК и иные", "Плата (II ПК / прочие)",
    "ПК № 2, № 3", "ПК II / III", "ПК № 2 и № 3", "ПК II или III", "ПК № 2; № 3",
    "II пусковой комплекс и П.К. 1", "ПК 10+00 – ПК 40+20", "Реконструкция",
])
def test_title_must_identify_the_same_complex(charge, caption):
    src, parsed, _ = charge
    parsed["table"]["fee_source"]["caption"] = caption
    with pytest.raises(ValueError):
        link.analyze(b"", src, 10, VOLUME)


@pytest.mark.parametrize("caption", [
    "Расчёт платы (II пусковой комплекс – ПК 10+00 – ПК40+20).", "2-й ПК", "II пуск. компл.",
    "II пусковой комплекс – ПК 10+00 – ПК40+20", "П.К. 2", "ІІ пусковой комплекс", "II п.к.", "ПК № 2",
])
def test_chainage_is_not_another_complex(charge, caption):
    src, parsed, _ = charge
    parsed["table"]["fee_source"]["caption"] = caption
    assert link.analyze(b"", src, 10, VOLUME)["from_mass"]["row"] == "2"


@pytest.mark.parametrize("variant, count", [
    ("Таблица 7.5. Расчёт платы за размещение отходов", 2),
    ("Таблица № 7.5 – расчёт платы", 2), ("Табл. 7.5", 2),
    ("Таблица 7.05.", 2), ("Продолж. табл. 7.5", 2), ("Продолжение таблицы\n7.5.", 2),
    ("Продолжение таблицы 7.5", 2), ("Окончание табл. № 7.5", 2),
    ("Таблица 7.50", 1), ("Таблица 7.5.1", 1), ("см. таблицу 7.5", 1),
])
def test_second_heading_even_on_same_sheet(variant, count):
    from types import SimpleNamespace
    from pmoos.output import fee_page
    page = SimpleNamespace(number=3, get_text=lambda: "Таблица 7.5.\n"+variant)
    assert list(fee_page._find([page])) == [4] * count
