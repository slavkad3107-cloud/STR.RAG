"""Доли работников и проверка двух возможных баз без присвоения методики."""
from decimal import localcontext
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import staff_pos_review as mod

ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]


def _input(values=(50, 40, 5, 3, 2, 35), percentages=("80", "10", "6", "4", "70")):
    labels = ["Рабочие", "ИТР", "Служащие", "МОП", "Рабочие в наиболее многочисленную смену"]
    lines = ["Максимальное количество работающих", str(values[0]), "чел."]
    for name, percent, v in zip(labels, percentages, values[1:]):
        lines.append(f"{name} {percent}%")
        if len(lines) == 16:
            lines.append("(мужчины 100%)")
        lines.extend([str(v), "чел."])
    return dict(values=list(values), lines=lines)


@pytest.mark.parametrize("values,expected", [
    ([82, 69, 9, 3, 1, 57], ["69,29", "9,02", "2,624", "1,066", "57,4", "48,3"]),
    ([75, 63, 8, 3, 1, 52], ["63,375", "8,25", "2,4", "0,975", "52,5", "44,1"]),
    ([48, 41, 5, 1, 1, 33], ["40,56", "5,28", "1,536", "0,624", "33,6", "28,7"]),
])
def test_comparison_exact(values, expected):
    main = _input(values, ["84,5", "11", "3,2", "1,3", "70"])
    notes = []
    with localcontext() as ctx:
        ctx.prec = 3
        result = mod._shares(main, notes)
    assert not notes
    assert result["percent_sum"] == "100"
    assert [r["result"] for r in result["categories"]+result["variants"]] == expected
    assert [r["adjacent"] for r in result["variants"]] == [True, False]
    assert [r["printed"] for r in result["variants"]] == [values[-1]]*2
    assert set(result) == {"percent_sum", "categories", "variants"}


@pytest.mark.parametrize("values,flags", [
    ([50, 40, 5, 3, 2, 35], [True, False]),
    ([50, 40, 5, 3, 2, 28], [False, True]),
    ([50, 40, 5, 3, 2, 32], [False, False]),
    ([50, 40, 5, 3, 2, 36], [False, False]),
    ([50, 40, 5, 3, 2, 34], [False, False]),
])
def test_shift_hypotheses(values, flags):
    notes = []
    result = mod._shares(_input(values), notes)
    assert [r["adjacent"] for r in result["variants"]] == flags
    assert len(notes) == int(not any(flags))


def test_equal_bases_can_never_choose_one():
    data = _input([500, 500, 0, 0, 0, 350], ("100", "0", "0", "0", "70"))
    notes = []
    variants = mod._shares(data, notes)["variants"]
    assert not notes
    assert all(r["adjacent"] for r in variants)
    assert variants[0]["label"] != variants[1]["label"]


def test_percent_is_not_truncated():
    data = _input([99999, 99998, 1, 0, 0, 70000], ("99,999", "0,001", "0", "0", "70"))
    notes = []
    report = mod._shares(data, notes)
    assert report["categories"][0]["result"] == "99998,00001"
    assert report["categories"][1]["result"] == "0,99999"
    assert not notes


@pytest.mark.parametrize("percentage", ["0", "10,001", "9,999", "91", "100"])
def test_any_total_difference_is_shown(percentage):
    notes = []
    mod._shares(_input(percentages=["80", percentage, "6", "4", "70"]), notes)
    assert "Сумма долей" in notes[0]


@pytest.mark.parametrize("bad", ["", "8e1", "101", "-1", "0,0001", "80.05", "80 %", "9-10", "19 21"])
def test_invalid_percentage(bad):
    with pytest.raises(ValueError):
        mod._shares(_input(percentages=[bad, "10", "6", "4", "70"]), [])


def test_same_sum_swapped_categories():
    data = _input([75, 63, 3, 8, 1, 52], ("84,5", "11", "3,2", "1,3", "70"))
    notes = []
    result = mod._shares(data, notes)
    assert result["percent_sum"] == "100" and sum(data["values"][1:5]) == 75
    assert len(notes) == 2 and "ИТР" in notes[0] and "Служащие" in notes[1]
    assert "8,25" in notes[0] and "2,4" in notes[1]


@pytest.mark.parametrize("issue", ["ok", "missing", "extra", "name", "tab", "pct", "num", "base", "wrong_sum",
                                    "source", "result", "sign", "wrong_base", "markup", "adjacent", "precision",
                                    "units", "swapped", "caption", "minimum", "change"])
def test_visual_arithmetic(tmp_path, issue):
    main = _input([75, 63, 8, 3, 1, 52], ["84,500", "11", "3,2", "1,3", "70"])
    model = json.dumps([main, mod._shares(main, []), issue], ensure_ascii=False)
    ui(tmp_path, "const [main,shares,kind]="+model+";\n"+"""
const r=shares.categories[0],v=shares.variants[1];
if(kind==="missing")shares.categories.pop();
if(kind==="extra")shares.variants.push(v);
if(kind==="name")r.label="ИТР";
if(kind==="tab")main.lines[6]="ИТР 52%";
if(kind==="pct")r.percent="85";
if(kind==="num")r.printed=70;
if(kind==="base")r.base=8;
if(kind==="wrong_sum")shares.percent_sum="0,1";
if(kind==="source")main.values[1]=7;
if(kind==="result")r.result="63,376";
if(kind==="sign")r.result="-63,375";
if(kind==="wrong_base")v.base=75;
if(kind==="adjacent")v.adjacent=true;
if(kind==="precision")v.result="44,10000000001";
if(kind==="markup")v.label="<img>";
if(kind==="units")main.lines[18]="дней";
if(kind==="minimum")main.lines[0]="Минимальное количество работающих";
if(kind==="caption")main.lines[15]="Весь персонал в смену 70%";
if(kind==="change")main.lines[16]="(женщины)";
if(kind==="swapped"){
  for(const [a,b] of [[6,9],[7,10]])[main.lines[a],main.lines[b]]=[main.lines[b],main.lines[a]];
  [main.values[2],main.values[3]]=[main.values[3],main.values[2]];
  const rows=shares.categories;
  [rows[1],rows[2]]=[rows[2],rows[1]];
}
if(kind==="ok"){
 const html=staffShares(main,shares);
 for(const s of ["75 × 84,5% = 63,375","75 × 70% = 52,5","63 × 70% = 44,1","Вне округления","ПОС · 52 чел."])
  assert.ok(html.includes(s),s);
}else assert.throws(()=>staffShares(main,shares));
""")
