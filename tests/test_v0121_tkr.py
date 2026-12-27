"""Сверка напечатанной позиции ведомости. В испытаниях используется вымышленный объект."""
from __future__ import annotations

import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import tkr_review as tkr

run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]
fitz = pytest.importorskip("fitz")
_OBJECT = "«Реконструкция дорожного участка»"
_CODE = "100/20-П-2/ТКР.АД"
_POSITION = "2.7.18"
_WORK = "Демонтаж бетонных бортовых камней вручную"
_DATA = [_POSITION, _WORK, "пм/т", "112/12.7", "Справочная масса = 0.11 т"]
_CAPTION = ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во", "Примечание"]


def _text(p, x, y, text, **opts):
    p.insert_font(fontname="FT", fontbuffer=fitz.Font("tiro").buffer)
    p.insert_text((x, y), text, fontsize=8, fontname="FT", **opts)


def _line(p, y, fields):
    xs = [60, 110, 340, 390, 447, 568]
    for x, val in zip(xs, fields):
        _text(p, x+5, y+20, val)
    for x in xs:
        p.draw_rect((x-.3, y+.3, x+.3, y+34.7), color=None, fill=(0, 0, 0))
    p.draw_rect((xs[0]-.3, y+34.7, xs[-1]+.3, y+35.3), color=None, fill=(0, 0, 0))


def _doc(*, data=None, title="Том 3.1.2", part="Часть 2. II пусковой комплекс",
         cap=None, code=_CODE, stamp=_CODE+"-ВР15", label="Лист", sheet="7", extra=None, name=_OBJECT):
    doc = fitz.open()
    for i in range(2):
        p = doc.new_page()
        for j, s in enumerate([_OBJECT, "ПРОЕКТНАЯ ДОКУМЕНТАЦИЯ", part, code, title if i else "Том 3.1.2"]):
            if s:
                _text(p, 200, 190+j*30, s)
    p = doc.new_page()
    _text(p, 120, 35, "Объект: "+name)
    _text(p, 310, 805, stamp)
    _text(p, 550, 793, label)
    _text(p, 555, 812, sheet)
    p.draw_rect((59.7, 59.7, 568.3, 60.3), color=None, fill=(0, 0, 0))
    _line(p, 60, cap or _CAPTION)
    _line(p, 95, data or _DATA)
    _line(p, 130, extra or ["2.7.19", "Устройство покрытия", "м²", "10", ""])
    return doc


def _report():
    with _doc() as doc:
        rows = tkr.extract(doc, 3)
    assert len(rows) == 1
    return rows[0]


def test_document_and_subprocess():
    with _doc() as doc:
        result = tkr.analyze(doc.tobytes(), 3, "Том 3.1.2.pdf")
        assert result["pages"] == 3
        t, = result["tables"]
        assert [t[k] for k in ("position", "work", "unit", "quantity", "note")] == _DATA
        assert t["mark"] == _CODE + "-ВР15" and t["sheet"] == 7
        assert (t["volume"], t["pk"], t["object"]) == ("3.1.2", "2", _OBJECT)
        assert t["cell_boxes"][3] == pytest.approx([390, 95, 447, 130], abs=.01)
        assert not {"calculated", "recommended", "confirmed"}.intersection(t)
        with pytest.raises(ValueError):
            tkr.analyze(doc.tobytes(), 3, "Том 3.1.3.pdf")


@pytest.mark.parametrize("index,value", [
    (0, "4.12"), (1, "Разборка бортового камня"), (2, "п.м./т"),
    (3, "5/0,6"), (3, "105/11"), (4, "Вес 1 шт 0,12т"),
])
def test_original_spelling(index, value):
    values = _DATA.copy()
    values[index] = value
    with _doc(data=values) as doc:
        t, = tkr.extract(doc, 3)
        assert [t[k] for k in ("position", "work", "unit", "quantity", "note")] == values


@pytest.mark.parametrize("index,value", [
    (0, "БР 90.20.10"), (0, "1"), (0, "1.2 и 2.3"), (0, ""),
    (1, "Установка бортовых камней"), (1, "Монтаж бетонных бортовых камней"),
    (1, "Демонтаж плитки"), (1, "Разборка бортового камня отменена"),
    (1, "Демонтаж бетонных бортовых камней. Исключить"),
    (1, "Разборка бортового камня и установка новых"),
    (2, "шт/т"), (2, "м²/т"), (2, "км/кг"), (2, "пм"), (2, ""),
    (3, "112"), (3, "/12.7"), (3, "112/"), (3, "0/12.7"), (3, "-1/4"),
    (3, "112/1/12"), (3, "11 2/12.7"), (3, "105/0,0"), (3, "112/1.2.7"),
    (4, ""), (4, "Справочная масса = 0 т"), (4, "Вес 1 шт. 17 кг"), (4, "Плотность 2,3")
])
def test_wrong_or_missing_field(index, value):
    values = _DATA.copy()
    values[index] = value
    with _doc(data=values) as doc:
        assert not tkr.extract(doc, 3)


@pytest.mark.parametrize("override", [
    dict(label="Листов"), dict(sheet="7а"), dict(sheet="0"), dict(sheet=""),
    dict(stamp=_CODE+"-Р15"), dict(stamp="105/20-П-2/ТКР.АД-ВР15"),
    dict(code=_CODE.replace("П-2", "П-1")), dict(title="Том 3.1.3"), dict(title=""),
    dict(part="Часть 3. II пусковой комплекс"), dict(part="Часть 2. III пусковой комплекс"),
    dict(name="«Другой дорожный участок»"), dict(cap=_CAPTION[:4]+["Размер"]),
    dict(extra=_DATA), dict(extra=[_POSITION, "Устройство откосов", "м", "20", ""]),
])
def test_ambiguous_sheet(override):
    with _doc(**override) as doc:
        assert not tkr.extract(doc, 3)


@pytest.mark.parametrize("page", [-1, 0, False, 1, 2, 4, "3"])
def test_other_page(page):
    with _doc() as doc:
        assert not tkr.extract(doc, page)


@pytest.mark.parametrize("mode", ["line", "split", "mask", "border", "overprint", "hidden",
                                  "light", "annot", "rotation", "stamp", "unit", "cover"])
def test_drawing_and_text_must_agree(mode):
    with _doc() as doc:
        p = doc[2]
        if mode == "line":
            p.draw_line((393, 112), (429, 112), width=.55)
        elif mode == "split":
            p.draw_line((441, 95), (441, 130), width=.45)
        elif mode == "mask":
            p.draw_rect((393, 98, 431, 121), fill=(1, 1, 1))
        elif mode == "border":
            p.draw_rect((388, 95, 392, 130), color=None, fill=(1, 1, 1))
        elif mode == "stamp":
            p.draw_rect((551, 803, 573, 817), color=None, fill=(1, 1, 1))
        elif mode == "cover":
            doc[1].draw_rect((200, 301, 260, 311), fill=(1, 1, 1))
        elif mode == "unit":
            _text(p, 348, 127, "или м")
        elif mode == "annot":
            p.add_strikeout_annot(fitz.Rect(395, 106, 425, 116))
        elif mode == "rotation":
            p.set_rotation(90)
        else:
            _text(p, 395, 115, "112/12.7", render_mode=3 if mode=="hidden" else 0,
                  color=(1, 1, 1) if mode=="light" else (0, 0, 0))
        assert not tkr.extract(doc, 3)


@pytest.mark.parametrize("field,bad", [
    ("sheet", False), ("page_size", [500, 300]), ("mark", "Штамп"), ("note", None),
    ("quantity", "0/12"), ("cell_boxes", [[1, 2, 3, 4]]*5), ("object", ""), ("start", 2),
    ("stamp_box", [0, 0, 5, 5]), ("stamp_box", [0, 700, 500, float("nan")]),
])
def test_invalid_response(monkeypatch, field, bad):
    t = _report()
    t[field] = bad
    monkeypatch.setattr(tkr.page_review, "run", lambda *args: dict(pages=4, tables=[t]))
    with pytest.raises(ValueError):
        tkr.analyze(b"", 3)


def _js():
    return "const t="+json.dumps(_report(), ensure_ascii=False)+""";
t.start=61;
card.sources[0].snippet=t.work;
fetchNoise=()=>reportData([t]);
"""


def test_ui_positions_zoom_and_quote(tmp_path):
    run(tmp_path, _js()+"""
await openSource(true);
assert.ok(!child('tkrCheck').hidden);
await click('tkrCheck');
assert.equal(log.at(-1).q.check,'tkr');
assert.equal(log.at(-1).q.shown_sha,sha);
for(const s of [t.mark,t.volume,'лист 7',t.quantity,'12.7 т',t.position,t.note,'подушка'])
  assert.ok(result().innerHTML.includes(s),s);
const first=marker();assert.ok(first);
await click('noiseTotal0');assert.ok(marker()&&!first.isConnected);
assert.ok(message().includes('штамп'));
await click('sourceZoom');assert.ok(marker());
await click('noiseRow0_0');assert.ok(message().includes('строка'));
await click('noiseCopy');
for(const s of [filename,t.quantity,t.work,t.unit,t.mark,'требует подтверждения'])assert.ok(copied[0].includes(s));
await click('noiseBack');assert.ok(!marker()&&!child('sourceEvidence').hidden);
""")


def test_ui_stale_or_incomplete(tmp_path):
    run(tmp_path, _js()+"""
await openSource();
for(const data of [reportData([]),reportData([t,t]),reportData([t],{sha256:'c'.repeat(64)}),
                   reportData([{...t,cell_boxes:t.cell_boxes.slice(1)}]),reportData([{...t,stamp_box:[]}])]){
  fetchNoise=()=>data;
  await click('tkrCheck');assert.ok(!marker()&&result().textContent);
  await click('noiseBack');
}
const delayed=deferred();fetchNoise=()=>delayed.promise;
const req=child('tkrCheck').onclick();
await click('sourceNext');delayed.resolve(reportData([t]));await req;
assert.ok(!marker()&&child('noisePanel').hidden);
""")
