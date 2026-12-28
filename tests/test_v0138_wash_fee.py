"""Переход между перечнем и платой на собственных числах, без вызова ИИ."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import shutil
import subprocess

import pytest

from app.gui import server
from pmoos.output import fee_review, source_page, wash_fee as link, wash_review

fitz = pytest.importorskip("fitz")
ROOT = Path(__file__).parent
sample_fee = runpy.run_path(str(ROOT/"test_v0132_fee_page.py"))["sample"]
sample_wash = runpy.run_path(str(ROOT/"test_v0137_wash_ledger.py"))["sample"]
ANSWER = runpy.run_path(str(ROOT/"test_v0133_wash.py"))["ANSWER"]
SHA = "6"*64
BODY = dict(project="Проверка", action="wash_fee", shown_sha=SHA, revision="текущая", number=ANSWER["number"])


def entry(n, name="Бой кирпича", mass="1,11", grade="5"):
    return dict(number=str(n), name=name, mass=mass, grade=grade)


def charge(n, name="Бой кирпича", mass="1,110", grade="5"):
    return dict(number=str(n), name=name, hazard=grade, values=[mass, "14,2", "1", "15,76"])


@pytest.mark.parametrize("a,b,status", [
    ("1,1249", "1,12", "rounded"), ("1,125", "1,13", "rounded"), ("1,125", "1,12", "different"),
    ("1,2", "1,200", "exact"), ("4,49999", "4", "rounded"), ("4,50", "4", "different"),
    ("4.499", "4,500", "different"), ("1 230,01", "1230,010", "exact"),
    ("0,004", "0,00", "rounded"), ("0,105", "0,10", "different"),
])
def test_printed_precision_in_either_direction(a, b, status):
    assert link._mass(a, b) == link._mass(b, a) == status


@pytest.mark.parametrize("mass", [None, "—", "1e2", "nan", "-1", "1,1т", "123 45", ""])
def test_invalid_quantity(mass):
    with pytest.raises(ValueError):
        link._mass(mass, "1,00")


def test_no_positional_or_mass_matching():
    entries = [entry(1, "Лом стекла"), entry(2, mass="13")]
    rows = [charge(1), charge(2, "Лом стекла")]
    initial = deepcopy((entries, rows))
    assert link._pairs(entries, rows) == [
        dict(number="1", entry="2", match="exact", mass="different"),
        dict(number="2", entry="1", match="exact", mass="exact")]
    assert (entries, rows) == initial


@pytest.mark.parametrize("diff,kind", [
    ("БОЙ   КИРПИЧА", "exact"), ("Бой кирпича (вид обращения – размещение)", "exact"),
    ("Бой кирпича (вид обращения – утилизация)", "ambiguous"),
    ("Бой кирпича (кроме отходов производства)", "none"), ("Бой кирпича (утилизация)", "none"),
    ("Лом кирпича", "none"), ("Бой кирпи-ча", "hyphen"), ("Бой ки-рпи-ча", "none"),
    ("Бой кирпича (вид обращения – сжигание)", "none"), ("Бой кирпича -", "none"),
])
def test_name_qualifiers_are_not_discarded(diff, kind):
    p = link._pairs([entry(3, diff)], [charge(6)])[0]
    assert p["match"] == kind
    assert p["entry"] == ("3" if kind in {"exact", "hyphen"} else None)


@pytest.mark.parametrize("left,right", [
    (["Кирпич", "Кирпич"], ["Кирпич"]), (["Кирпич"], ["Кирпич", "Кирпич"]),
    (["Кирпич", "Кир-пич"], ["Кирпич"]), (["Кирпич"], ["Кирпич", "Кир-пич"]),
])
def test_no_guess_between_duplicates(left, right):
    pairs = link._pairs([entry(i, t) for i,t in enumerate(left)], [charge(i,t) for i,t in enumerate(right)])
    assert all(p["match"] == "ambiguous" and p["mass"] is None and p["entry"] is None for p in pairs)


@pytest.mark.parametrize("name,grade", [
    ("Осадок менее 16 %", "4"), ("Осадок менее 15 %", "5"), ("Осадок 15 %", "4"),
])
def test_no_pair_for_different_class_or_percent(name, grade):
    p = link._pairs([entry(7, "Осадок менее 15 %", grade="4")], [charge(3, name, grade=grade)])[0]
    assert p == dict(number="3", entry=None, match="none", mass=None)


@pytest.fixture(scope="module")
def joined():
    raw = sample_wash(split=True)
    fees = sample_fee(stamp_code="122-П-2/ООС", first_sheet=24, pk="II", office="Отходы грунта")
    with fitz.open(filetype="pdf", stream=raw) as pdf, fitz.open(filetype="pdf", stream=fees) as payment:
        pdf.insert_pdf(payment, from_page=2)
        return pdf.tobytes()


@pytest.fixture(scope="module")
def data(joined):
    return link.analyze(joined)


def test_same_volume_and_two_distinct_totals(data):
    x = data["transfer"]
    assert x["table"] == "5.19" and [h["page"] for h in x["hits"]] == [5, 6]
    assert [h["sheet"] for h in data["hits"]] == [24, 25]
    assert [e["page"] for e in x["entries"]] == [5, 6, 6]
    assert x["pairs"][0]["entry"] == "1" and x["pairs"][0]["mass"] == "different"
    assert x["pairs"][1]["entry"] is None and x["pairs"][2]["entry"] is None
    assert [t["value"] for t in x["totals"]] == ["3,01", "3,01"]
    marks = [data["marks"][t["index"]] for t in x["totals"]]
    assert marks[0]["rect"][3] < marks[1]["rect"][1]
    assert data["calc"]["rows"][0]["values"][1:] == ["-"]*3


@pytest.mark.parametrize("i,field,value", [
    (0,"text","Общий расход"), (2,"value","0"), (1,"vals",["4","1","1","4"]),
    (-1,"label","ИТОГО за период эксплуатации"), (-1,"value","-"),
    (-2,"label","ИТОГО за период реконструкции"), (4,"period","эксплуатация"),
    (-2,"value","всего"), (-2,"type","section"), (3,"text","Расходы на ТКО"),
])
def test_wrong_group_or_period(i, field, value):
    items = fee_review._review(sample_fee())["table"]["items"]
    items[i][field] = value
    with pytest.raises(ValueError):
        link._totals(items)


@pytest.mark.parametrize("wrong", ["", " ", None, 1, [], "X"*64, "6"*63, "0"*64])
def test_digest_is_checked_before_reading(wrong, monkeypatch):
    monkeypatch.setattr(source_page, "_index_entry", lambda *a, **k: (1, 2, SHA))
    monkeypatch.setattr(source_page, "read_page", lambda *a, **k: pytest.fail("Рано читать PDF"))
    with pytest.raises(ValueError):
        link.inspect("Объект", ANSWER, wrong)


@pytest.mark.parametrize("changes", [dict(shown_sha=None), dict(file="другой"), dict(revision=""), dict(number=4)])
def test_bad_request_never_reaches_card(changes, monkeypatch):
    monkeypatch.setattr(server, "_citation_card", lambda *a: pytest.fail("Рано открывать карточку"))
    with pytest.raises(ValueError):
        server.api_source_review({}, dict(BODY, **changes))


def test_changed_card_before_return(monkeypatch):
    records = iter([({}, ANSWER), None])
    def read(_):
        found = next(records)
        if not found:
            raise ValueError("Карточка устарела")
        return found
    monkeypatch.setattr(server, "_citation_card", read)
    monkeypatch.setattr("pmoos.pipeline.block1_answers.answers_running", lambda p: False)
    monkeypatch.setattr("pmoos.index.indexer.is_running", lambda p: False)
    monkeypatch.setattr(link, "inspect", lambda p, a, sha: dict(seen=sha))
    with pytest.raises(ValueError, match="устарела"):
        server.api_source_review({}, BODY)


@pytest.mark.parametrize("cell", ["1,005", "Стекло", "2,01", "3,01"])
def test_black_background_before_text_is_not_readable(cell):
    with fitz.open(stream=sample_fee(), filetype="pdf") as doc:
        page = doc[-1]
        rect = page.search_for(cell)[0]
        page.draw_rect(rect, fill=(0,0,0), color=None, overlay=False)
        raw = doc.tobytes()
    with pytest.raises(ValueError):
        fee_review._review(raw)


def test_hidden_grid_with_stale_worker(monkeypatch):
    raw = sample_fee()
    info = fee_review._review(raw)
    with fitz.open(stream=raw, filetype="pdf") as doc:
        doc[-1].draw_rect((413,62,416,80), fill=(1,1,1), color=None)
        hidden = doc.tobytes()
    import hashlib
    info["digest"] = hashlib.sha256(hidden).hexdigest()
    monkeypatch.setattr(fee_review.page_review, "run", lambda *args: fee_review.validate(info, hidden))
    with pytest.raises(ValueError):
        fee_review.analyze(hidden)


def test_display_does_not_mix_revisions_or_pairs(joined, data, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Нужен Node.js")
    html = (ROOT.parent/"app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("function feeValid("):html.index("function dieselValid(")]
    fields = dict(volume="8.2", number=ANSWER["number"], file=ANSWER["oos_volume"], sha256=SHA)
    values = [dict(wash_review.analyze(joined), **fields), dict(data, **fields)]
    script = tmp_path/"review.js"
    script.write_text(code+"\nconst [w,d]="+json.dumps(values)+";\n"+r"""
const assert=require("node:assert/strict"),esc=x=>String(x).replaceAll("<","&lt;").replaceAll(">","&gt;");
const a={number:w.number,oos_volume:w.file,wash_request:{volume:w.volume}};
assert.ok(transferValid(a,w,d));
assert.equal(transferMass("2,235","2,24"),"rounded");
assert.equal(transferMass("0,001","0"),"rounded");
assert.equal(transferMass("2,23","2.235"),"different");
assert.equal(transferMass("1 200,50","1200,5"),"exact");
assert.equal(transferMass("1 200 01","120001"),null);
for (const modify of [
  k=>k.transfer.pairs[0].mass="exact", k=>k.calc.rows[0].values[0]="2,15",
  k=>k.sha256="c".repeat(64), k=>k.transfer.totals.reverse(), k=>k.transfer.pairs.reverse(),
  k=>k.transfer.head.page++, k=>k.transfer.hits[0].sheet++, k=>k.transfer.entries[0].rect[0]=-1,
  k=>k.transfer.entries[0].grade="5", k=>k.transfer.entries[1].name="<div/>",
  k=>k.transfer.pairs[1].entry="1", k=>k.transfer.entries[0].code=k.transfer.entries[1].code
]){
  const other=JSON.parse(JSON.stringify(d));
  modify(other);
  if (other.transfer.entries[1].name==="<div/>")assert.ok(transferPanel(other).includes("&lt;div/&gt;"));
  else assert.ok(!transferValid(a,w,other));
}
for(const token of ["Масса различается","Нет точной пары","3,01","3,02","5.19"])assert.ok(transferPanel(d).includes(token));
""",encoding="utf-8")
    subprocess.run([node, str(script)], check=True, timeout=20)
