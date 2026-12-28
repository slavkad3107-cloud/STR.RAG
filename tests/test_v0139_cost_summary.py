"""Разрыв сводки на два листа, перенос без ТКО и два независимых сложения."""
from copy import deepcopy
from pathlib import Path
import json
import runpy
import shutil
import subprocess
import textwrap

import pytest

from app.gui import server
from pmoos.output import cost_page as cp, cost_review as cr, fee_review as fee, source_page as viewer

base = runpy.run_path(str(Path(__file__).with_name("test_v0132_fee_page.py")))


def sample(split=1, waste="3,01", air="2,09", total="5,1", note=True):
    def draw(page, y, text, second):
        def lines(value, width=88):
            nonlocal y
            for line in textwrap.wrap(value, width):
                text(90, y, line)
                y += 14

        def band(labels):
            nonlocal y
            group = [textwrap.wrap(s, width) for s, width in zip(labels, (64, 23))]
            end = y + max(map(len, group))*15 + 10
            for x in (90, 490, 670):
                page.draw_rect((x, y, x+.7, end), color=None, fill=(0, 0, 0))
            for x, cell in zip((95, 495), group):
                for i, s in enumerate(cell):
                    text(x, y+14+15*i, s)
            for t in (y-.75, end):
                page.draw_rect((90, t, 670, t+.75), color=None, fill=(0, 0, 0))
            y = end+.75

        if not second:
            lines("7.4.3. Перечень и расчет затрат на реализацию природоохранных мероприятий и компенсационных выплат")
            lines(cp._TITLE+" представлена в таблице 7.6.")
            lines("Таблица 7.6.")
        if second == (split == 0):
            lines(cp._TITLE)
        if second or split:
            band(cp._HEADER)
        if second != (split == 2):
            band((cp._WASTE, waste))
        if second:
            band((cp._AIR, air))
            band(("ИТОГО:", total))
            if note:
                text(90, y+13, "*- ориентировочная стоимость работ, компенсационных выплат")
    return base["sample"](summary=draw)


@pytest.fixture(scope="module")
def clean():
    raw = sample()
    return raw, cr._review(raw)


@pytest.mark.parametrize("split", [0, 1, 2])
def test_pages(split):
    f = cr.analyze(sample(split))["summary"]
    assert f["source_air"] is None and len(f["hits"]) == 1
    assert (f["head"]["page"], f["caption"]["page"], f["waste"]["page"]) == (4, 4 if split else 5, 4 if split == 2 else 5)
    assert f["total"]["sheet"] == 13 and f["waste_source"]["value"] == "3,01"
    assert f["sum"] == "5,10" and f["waste_match"] and f["sum_match"]


@pytest.mark.parametrize("waste,air,total,transfer,addition", [
    ("2,09", "3,01", "5,10", False, True),
    ("3,01", "2,09", "5,11", True, False),
    ("3,02", "2,09", "5,10", False, False),
    ("3,02", "2,09", "5,11", False, True),
    ("3,01", "0", "3,01", True, True),
    ("3,01", "999999999999999,99", "5,11", True, False),
])
def test_two_checks(waste, air, total, transfer, addition):
    raw = sample(waste=waste, air=air, total=total)
    f = cr.validate(cr._review(raw), raw)["summary"]
    assert (f["waste_match"], f["sum_match"]) == (transfer, addition)


def test_note_required_only_for_summary():
    raw = sample(note=False)
    assert fee.analyze(raw)["calc"]["total"] == "3,01"
    with pytest.raises(ValueError):
        cr.analyze(raw)


@pytest.mark.parametrize("n", [-1, -2, -3])
def test_unreadable_stamp(clean, n):
    import fitz
    with fitz.open(filetype="pdf", stream=clean[0]) as doc:
        page = doc[n]
        code, rect, _ = cp.sr._records(page)[0]
        assert code == base["CODE"]
        box = fitz.Rect(rect)
        page.draw_rect(box+(-2, -1, 2, 1), color=None, fill=(0, 0, 0), overlay=False)
        with pytest.raises(ValueError):
            cr.analyze(doc.tobytes())


@pytest.mark.parametrize("n", [-1, -2, -3])
def test_partial_background_under_code_and_table_number(clean, n):
    import fitz
    with fitz.open(filetype="pdf", stream=sample(0) if n == -2 else clean[0]) as doc:
        page = doc[n]
        records = cp.sr._records(page)
        text, rect, _ = next(r for r in records if r[0] == ("Таблица 7.6." if n == -2 else base["CODE"]))
        box = fitz.Rect(rect)
        box.x0 += box.width*.68
        page.draw_rect(box, color=None, fill=(0, 0, 0), overlay=False)
        with pytest.raises(ValueError):
            cr._review(doc.tobytes())


@pytest.mark.parametrize("name", ["sheet", "page", "bands", "size", "horizontal", "lines", "boxes"])
def test_worker_must_explain_both_sheets(clean, name):
    raw, result = clean
    data = deepcopy(result)
    data["hits"][1][name] = dict(sheet=16, page=4, bands=[], size=[1, 1], horizontal=False,
                                 lines=["не та таблица"], boxes=[])[name]
    with pytest.raises(ValueError):
        cr.validate(data, raw)


def air_page(result, value, total):
    f = result["fee"]
    hit = dict(page=2, sheet=10, size=[700, 800], horizontal=True, bands=[],
               lines=[f["title"]["code"], "Лист", "10", "10"],
               boxes=[[300, 750, 450, 764], [540, 750, 575, 764], [600, 750, 620, 764], [650, 16, 670, 28]])

    def add(s, x, y):
        if s:
            hit["lines"].append(s)
            hit["boxes"].append([x, y, x+40, y+10])

    for i, t in enumerate(["7.4. Расчет затрат на реализацию природоохранных мероприятий и компенсационных выплат",
                           cp._INTRO, cp._SUB, "Таблица 7.4.", cp._DESCRIPTION]):
        add(t, 90, 60+20*i)
    for i, cells in enumerate([
        ["Наименование загрязняющего вещества", "Количество образующегося вещества, т/год (Мiатм.)",
         "ставка платы. руб./т", "Доп. коэффициент 2020 г.",
         "Платежи за загрязнение атмосферы в пределах нормативов, руб./год (Пн атм.)"],
        ["Период реконструкции I пусковой комплекс (учтены стационарные источники выбросов)"],
        ["Вещество А", "1", "1", "1,2", value],
        ["Вещество Б", "1", "1", "", "1,09"],
        ["Итого на период реконструкции I пусковой комплекс", total]
    ]):
        y = 180+30*i
        xs = {1: [90, 640], 2: [90, 550, 640], 5: [90, 230, 330, 440, 550, 640]}[len(cells)]
        for x, s in zip(xs, cells):
            add(s, x+10, y+10)
        hit["bands"].append([y, y+29, xs])
    return hit


@pytest.mark.parametrize("value,total,sums,transfer", [
    ("1,00", "2,09", True, True), ("1,01", "2,09", False, True),
    ("1,00", "2,10", False, False), ("1,01", "2,10", True, False)
])
def test_air_is_independent(clean, value, total, sums, transfer):
    raw, result = clean
    hit = air_page(result, value, total)
    f = cr.validate(dict(result, air=hit), raw)["summary"]
    a = f["source_air"]
    assert f["sum_match"] and f["waste_match"]
    assert a["year"] == "2020" and a["factor"] == "1,2"
    assert (a["sum_match"], a["match"]) == (sums, transfer)


@pytest.mark.parametrize("word", ["эксплуатации", "нормативов", "т/год", "руб./т", "2020", "I пусковой"])
def test_ambiguous_air_keeps_summary(clean, word):
    raw, result = clean
    hit = air_page(result, "1,00", "2,09")
    hit["lines"] = [s.replace(word, "???") for s in hit["lines"]]
    f = cr.validate(dict(result, air=hit), raw)["summary"]
    assert not f["source_air"] and f["sum_match"] and f["waste_match"]


@pytest.mark.parametrize("wrong", ["", " ", None, 1, [], "X"*64, "6"*63, "0"*64])
def test_digest_before_read(wrong, monkeypatch):
    monkeypatch.setattr(viewer, "_index_entry", lambda *a, **k: (1, 2, "c"*64))
    monkeypatch.setattr(viewer, "read_page", lambda *a, **k: pytest.fail("Рано читать PDF"))
    with pytest.raises(ValueError):
        cr.inspect("Объект", base["ANSWER"], wrong)


@pytest.mark.parametrize("changes", [dict(shown_sha=None), dict(file="другой"), dict(revision=""), dict(number=4)])
def test_bad_request_never_reaches_card(changes, monkeypatch):
    monkeypatch.setattr(server, "_citation_card", lambda *a: pytest.fail("Рано открывать карточку"))
    with pytest.raises(ValueError):
        server.api_source_review({}, dict(dict(base["BODY"], action="fee_summary", shown_sha="f"*64), **changes))


def test_star_is_not_line_break():
    assert cr._same_text("*,", "\r\x0f")
    assert not cr._same_text("*,", "\r\n\x0f")
    assert not cr._same_text("*,", "\x0f")


def test_view(clean, tmp_path):
    node = shutil.which("node")
    if not node:
        pytest.skip("Нужен Node.js")
    html = (Path(__file__).parents[1]/"app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("function feeValid("):html.index("function dieselValid(")]
    fields = dict(volume="8.4", number="173.4", file=base["NAME"], sha256="d"*64)
    data = dict(cr.analyze(clean[0]), **fields)
    script = tmp_path/"review.js"
    script.write_text(code+"\nconst d="+json.dumps(data)+";\n"+r"""
const assert=require("node:assert/strict"),esc=x=>String(x).replaceAll("<","&lt;").replaceAll(">","&gt;");
const a={number:d.number,oos_volume:d.file,wash_request:{volume:d.volume}};
const w=structuredClone(d);
delete w.summary;
assert.ok(costValid(a,w,d));
assert.ok(costValid({...a,fee_request:a.wash_request,wash_request:null},w,d));
assert.match(costPanel(d),/Сверьте вручную/);
assert.equal(costCents("1 253,5"),125350n);
assert.equal(costCents("1 23,5"),null);
assert.equal(costCents("123,555"),null);
for (const modify of [
  k=>k.summary.air.value="2,1",k=>k.summary.waste_match=false,k=>k.summary.sum_match=false,
  k=>k.summary.sum="5,11",k=>k.summary.note.sheet++,k=>k.hits.reverse(),k=>k.calc.total="1,2",
  k=>k.summary.waste_source.rect[1]++,k=>k.summary.total.rect[0]=-1,k=>k.sha256="c".repeat(64),
  k=>k.summary.source_air={},k=>k.summary.hits[0].page++,k=>k.summary.note.text="Без пояснения"
]){
  const m=structuredClone(d);modify(m);assert.equal(costValid(a,w,m),false);
}
""", encoding="utf-8")
    subprocess.run([node, str(script)], check=True)
