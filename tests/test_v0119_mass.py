"""Проверка одной выбранной страницы с демонтажем. Примеры не зависят от томов объекта."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import mass_review as mr, source_page

fitz = pytest.importorskip("fitz")
run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]

NAME = "Лом бетонных изделий, отходы бетона в кусковой форме"
TITLE = "Таблица 12.30. " + NAME + " (8 22 201 01 21 5)"
ROWS = [
    ["Наименование конструктивных элементов", "Вид работ", "Объем, м3", "Количество, т"],
    ["Секция - 36 п.м. (ВР8 п. 2.4)", "Демонтаж секции", "1,25", "3,4 (плотность 2,4 т/ куб. м)"],
    ["ИТОГО отхода на объекте:", None, "1,25", "3,4"],
]


def _pdf(changes=None, *, title=TITLE, summary="– 3,40", mode="", many=False):
    with fitz.open() as doc:
        page = doc.new_page(width=740, height=550)
        page.insert_font(fontname="Fixture", fontbuffer=fitz.Font("helv").buffer)

        def put(x, y, text, hidden=False):
            page.insert_text((x, y), text, fontname="Fixture", fontsize=9, render_mode=3 if hidden else 0)

        put(30, 66, title)
        if mode == "repeat":
            put(30, 38, title)
        rows = deepcopy(ROWS)
        if many:
            rows.insert(1, ["Секция 2", "Демонтаж секции", "1,25", "3"])
        xs, ys = (30, 285, 417, 501, 710), [82+44*i for i in range(len(rows)+1)]
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y), width=.55)
        for j, x in enumerate(xs):
            page.draw_line((x, ys[0]), (x, ys[-2 if j == 1 else -1]), width=.55)
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if value:
                    if (i, j) == (1, 2) and mode == "overlap":
                        for k, glyph in enumerate(value):
                            put(xs[j]+14+k*2, ys[i]+23, glyph)
                        continue
                    if (i, j) == (1, 2) and mode == "pale":
                        page.insert_text((xs[j]+14, ys[i]+23), value, fontname="Fixture", fontsize=9, color=(1, 1, 0))
                        continue
                    put(xs[j]+14, ys[i]+23, (changes or {}).get((i, j), value), mode == "hidden" and i == 1 and j == 3)
        if mode == "minus":
            page.draw_line((421, 146), (429, 146), width=.95)
        if mode == "paint":
            page.draw_rect((431, 139, 441, 150), fill=(1, 1, 1))
        if mode == "annot":
            page.add_highlight_annot(fitz.Rect(430, 135, 470, 154))
        if mode == "rotate":
            page.set_rotation(90)
        put(30, ys[-1]+24, "Количество отходов «" + NAME + "» составит")
        put(30, ys[-1]+39, summary + " т/период (1,25 м3/ период).")
        if mode == "duplicate":
            put(30, ys[-1]+56, "Количество  отходов «" + NAME + "» составит 3,42 т/период (1,25 м3/период).")
        if mode == "extra":
            put(30, ys[-1]+56, "ИТОГО отхода на объекте: 1,25 м3, 5,42 т.")
        if mode == "fragment":
            put(30, ys[-1]+56, "Количество")
            put(102, ys[-1]+56, "отходов «" + NAME + "» составит 3,42 т/период (1,25 м3/период).")
        if mode == "wide":
            put(30, ys[-1]+56, "И Т О Г О отхода на объекте: 1,25 м3, 5,42 т.")
        if mode == "two":
            put(30, ys[-1]+56, "Общий")
            put(72, ys[-1]+56, "итог: 1,25 м3, 5,42 т.")
        doc.new_page()
        return doc.tobytes()


def _read(*args, **kwargs):
    with fitz.open(stream=_pdf(*args, **kwargs), filetype="pdf") as doc:
        return mr.extract(doc, 1)


def _one(*args, **kwargs):
    t, = _read(*args, **kwargs)
    return mr._report(t, 1)


@pytest.fixture(scope="module")
def result():
    return mr.analyze(_pdf(), 1)


def test_separate_printed_product_and_summary(result):
    assert result["pages"] == 2
    table, = result["tables"]
    row, = table["rows"]
    assert table["number"] == "12.30" and table["sheet"] is None
    assert (row["mass"], row["density"], row["product"], row["difference"]) == ("3,4", "2,4", "3", "0,4")
    assert len(row["cell_boxes"]) == 4 and len(table["total"]["cell_boxes"]) == 3
    assert table["total"]["mass_matches"] and table["total"]["volume_matches"]
    assert table["summary"]["matches"] and table["summary"]["mass"] == "3,40"
    assert not mr.analyze(_pdf(), 2)["tables"]


@pytest.mark.parametrize("changes", [
    {(0, 1): "Вид материала"}, {(0, 2): "Объем, л"}, {(0, 3): "Количество, кг"},
    {(1, 1): "Монтаж секции"}, {(1, 2): "1,25 0,25"}, {(1, 2): "-1,25"}, {(1, 2): "1 25"},
    {(1, 3): "3,4 (плотность 2,4 кг/м3)"}, {(1, 3): "3,4 (плотность 0 т/м3)"},
    {(1, 3): "3,4 (плотность 2,4)"}, {(1, 3): "3,4 (плотность 2,4 т/м3) 2"},
    {(2, 0): "Подытог"}, {(2, 2): "итого 1,25"}, {(2, 3): "3,4/4"},
])
def test_no_guessing(changes):
    assert not _read(changes)


@pytest.mark.parametrize("mode", ["repeat", "minus", "paint", "annot", "hidden", "rotate", "pale", "overlap"])
def test_no_false_matches(mode):
    assert not _read(mode=mode)


@pytest.mark.parametrize("title", [TITLE.replace("201", "911"), TITLE.replace("бетона", "кирпича"),
                                   "Продолжение таблицы 12.30", "Как показано в таблице 12.30", ""])
def test_caption_and_code(title):
    assert not _read(title=title)


def test_not_borrowed_and_totals_independent():
    t = _one(many=True)
    assert t["rows"][0]["density"] is t["rows"][0]["product"] is t["rows"][0]["difference"] is None
    assert t["rows"][1]["density"] == "2,4"
    assert t["total"]["sum_mass"] == "6,4" and not t["total"]["mass_matches"]
    assert t["total"]["sum_volume"] == "2,5" and not t["total"]["volume_matches"]
    assert t["summary"]["matches"]


def test_repeated_values_without_product():
    t = _one({(1, 3): "3.400"})
    assert t["rows"][0]["density"] is None and t["total"]["mass_matches"]


@pytest.mark.parametrize("inside", ["−3,4", "-3,4", "–3,4", "от 2 до 3,4"])
def test_unreliable_summary(inside):
    assert _one(summary=inside)["summary"] is None


def test_summary_mismatch_only():
    t = _one(summary="3,41")
    assert not t["summary"]["matches"] and t["total"]["mass_matches"]


@pytest.mark.parametrize("mode", ["extra", "duplicate", "fragment", "wide", "two"])
def test_ambiguous_summary(mode):
    assert _one(mode=mode)["summary"] is None


@pytest.mark.parametrize("unit", ["т/м³", "т/м3", "т/куб. м"])
def test_density_units(unit):
    t = _one({(1, 3): f"3,4 (плотность 2,4 {unit})"})
    assert t["rows"][0]["product"] == "3"


def test_not_rounded_to_force_a_match():
    t = _one({(1, 2): "1.253", (1, 3): "3,0 (плотность 2,4 т/м3)"})
    assert t["rows"][0]["product"] == "3,0072" and t["rows"][0]["difference"] == "-0,0072"


def test_reject_inconsistent_child_result(monkeypatch):
    tab, = _read()
    monkeypatch.setattr(mr.page_review, "run", lambda *a: dict(pages=2, tables=[tab]))
    for key, wrong in [("start", 2), ("caption", "таблица"), ("page_size", [100, 100]),
                       ("boxes", tab["boxes"][:-1]), ("raw", [ROWS[1], ROWS[0], ROWS[2]])]:
        prev, tab[key] = tab[key], wrong
        with pytest.raises(ValueError):
            mr.analyze(b"ignored", 1)
        tab[key] = prev


def test_not_mixed_with_other_checks():
    with pytest.raises(ValueError, match="один вид"):
        source_page.read_page("x", "x.pdf", "0"*64, 1, mass=True, waste=True)


def _start(result):
    return "const t=" + json.dumps(result["tables"][0], ensure_ascii=False) + ";\n" + """
t.start=61;
fetchNoise=()=>reportData([t]);
card.remark='Уточнить количество лома бетонных изделий';
card.edit_was_src={file:filename,loc:'стр. 61'};
card.sources[0].loc='стр. 61';
"""


def test_ui_real_calculation_and_links(tmp_path, result):
    run(tmp_path, _start(result) + r"""
assert.deepEqual(massLink(card),{ordinal:0,page:61});
await inspectSource(card,0,false,null,1,61);
assert.equal(log.at(-1).q.check,"mass");
assert.equal(log.at(-1).q.shown_sha,sha);
for(const s of ["12.30","1,25 м³ × 2,4 т/м³ = 3 т","0,4 т","3,40 т","Сверьте состав демонтажа"])
  assert.ok(result().innerHTML.includes(s),s);
const first=marker();assert.ok(first);
await click("noiseTotal0");assert.ok(!first.isConnected);
await click("wasteParagraph0");assert.ok(marker());
await click("noiseCopy");assert.ok(copied[0].includes(filename)&&copied[0].includes("0,4 т"));
await click("noiseBack");assert.ok(!marker()&&!child("sourceEvidence").hidden);
await click("massCheck");assert.ok(marker());
""")


def test_no_automatic_action_for_other_question(tmp_path, result):
    run(tmp_path, _start(result) + """
assert.equal(massLink({...card,remark:'Уточнить количество чёрных металлов'}),null);
assert.equal(massLink({...card,sources:[...card.sources,...card.sources]}),null);
assert.equal(massLink({...card,edit_was_src:{file:filename,loc:'стр. 62'}}),null);
await inspectSource(card,0,false,null,1,62);await tick();
assert.ok(!log.some(e=>e.q.check));
""")


def test_zoom_keeps_paragraph_start_and_amount_columns_in_view(tmp_path, result):
    run(tmp_path, _start(result) + """
await inspectSource(card,0,false,null,1,61);
const box=child("sourceImage");
box.clientWidth=420;
for(const id of ["wasteParagraph0","noiseTotal0","noiseRow0_0"]){
  await click(id);
  Object.assign(marker(),{offsetLeft:80,offsetWidth:800});
  await click("sourceZoom");
  assert.equal(box.scrollLeft,id==="wasteParagraph0"?68:472);
}
""")


def test_mass_view_discard_changed_and_late_results(tmp_path, result):
    run(tmp_path, _start(result) + """
await openSource(true);
fetchNoise=()=>reportData([t],{sha256:"f".repeat(64)});
await click("massCheck");
assert.match(result().textContent,/прервана/);
const late=deferred();fetchNoise=()=>late.promise;
const pending=child("massCheck").onclick();
assert.ok(child("noiseCheck").disabled&&child("wasteCheck").disabled&&child("massCheck").disabled);
await click("sourceNext");late.resolve(reportData([t]));await pending;
assert.ok(!result().innerHTML&&!marker());
""")


def test_mass_view_missing_results(tmp_path, result):
    run(tmp_path, _start(result) + """
await openSource();
fetchNoise=()=>reportData([]);
await click("massCheck");
assert.match(result().innerHTML,/ручная сверка/);
assert.ok(!marker());
t.rows[0].product=null;
fetchNoise=()=>reportData([t]);await click("massCheck");
assert.match(result().textContent,/Неполные данные/);
""")
