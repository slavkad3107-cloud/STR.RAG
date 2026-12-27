"""Сверка таблиц одного PDF. Все примеры искусственные, без проектных данных."""
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from pmoos.output import noise_individual as ni, noise_review, page_review

fitz = pytest.importorskip("fitz")
fixture = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_tables.py")))
ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]


def _example(case="ok"):
    with fitz.open() as doc:
        page = doc.new_page()
        font = fitz.Font("helv").buffer
        page.insert_font(fontname="Test", fontbuffer=font)

        def put(y, text, x=42, hidden=False):
            page.insert_text((x, y), text, fontname="Test", fontsize=9, render_mode=3 if hidden else 0)

        put(42, "Таблица 7.3. Результаты расчетов работы уровня шума строительной техники")
        put(60, "(насос)", hidden=case == "invisible")
        put(80, "N расчет на эквивалентный уровень")
        if case == "split":
            page = doc.new_page()
            page.insert_font(fontname="Test", fontbuffer=font)
        if case == "break":
            put(96, "Таблица 7.4. Показатели другой установки")
        if case == "background":
            page.draw_rect((416, 115, 480, 142), color=None, fill=(1, 1, 1))
        formula = "10 L зд. (РТ1) экв = L экв +10 lg n*t/T -15 lg (r/ro)"
        y = 22 if case == "above" else 130
        put(y, formula if case != "foreign" else formula.replace("15 lg", "20 lg"))
        put(y, "32,1", x=455)
        if case in ("duplicate", "other_point"):
            put(157, formula if case == "duplicate" else formula.replace("РТ1", "РТ2"))
            put(157, "72,0", x=455)
        if case in ("covered", "title"):
            rect = (416, 115, 480, 142) if case == "covered" else (42, 48, 80, 63)
            page.draw_rect(rect, color=None, fill=(1, 1, 1))
        if case == "rotated":
            page.set_rotation(90)
        while len(doc) < (34 if case == "edge" else 3):
            doc.new_page()
        return doc.tobytes()


def _summary(start=3):
    return dict(status="match", start=start, end=start + 1, number="7.12", rows=[
        dict(ordinal="", name="Совместная работа", value="40,1"),
        dict(ordinal="1", name="Работа насоса, La, дБА", value="22,0"),
        dict(ordinal="2", name="Работа вентилятора, La, дБА", value="32,1")])


@pytest.mark.parametrize("case", ["above", "rotated", "invisible", "title", "covered", "duplicate",
                                  "other_point", "break", "foreign"])
def test_doubtful_individual_is_not_evidence(case):
    with fitz.open(stream=_example(case), filetype="pdf") as doc:
        assert not ni._sources(doc, 3)


@pytest.mark.parametrize("case", ["ok", "split", "edge", "background"])
def test_title_and_value_can_be_checked_on_separate_pages(case):
    start = 33 if case == "edge" else 3
    with fitz.open(stream=_example(case), filetype="pdf") as doc:
        a, b = _summary(start), _summary(start)
        ni.attach(doc, start, [a])
        ni.attach(doc, start + 1, [b])
        assert a == b
        v = a["individual"]
        row, missing = v["rows"]
        s = row["source"]
        assert row["printed"] == "22,0" and s["value"] == "32,1"
        assert s["title_page"] == 1 and s["page"] == (2 if case == "split" else 1)
        assert s["title_boxes"] and s["cell_boxes"] and s["point"] == "РТ1"
        assert missing["relation"] == "missing" and not v["calculated"] and "extra" not in v
        assert ni.consistent(a)
        if case == "edge":
            assert not ni._sources(doc, 34)


def _records():
    def source(n, equipment, value):
        return dict(table=n, page=2, title_page=1, equipment=equipment, value=value,
                    point="РТ1", page_size=[200, 300], cell_boxes=[[20, 40, 100, 50]],
                    title_size=[200, 300], title_boxes=[[20, 10, 100, 20]])
    return [source("7.3", "насос, двигатель", "32,1"), source("7.5", "вентилятор", "22,0")]


def test_assignment_by_names_not_nearest_value():
    t = _summary()
    v = t["individual"] = ni._comparison(t, _records())
    assert ni.consistent(t)
    assert [r["relation"] for r in v["rows"]] == ["listed", "name"]
    assert [r["source"]["value"] for r in v["rows"]] == ["32,1", "22,0"]
    assert float(v["calculated"].replace(",", ".")) == pytest.approx(32.505, abs=.002)
    assert v["extra"] == "40,1" and v["with_extra"] != v["calculated"]


@pytest.mark.parametrize("case", ["duplicate", "newer", "chapter", "same_table", "future_page",
                                  "other_point", "missing", "same_machine", "several"])
def test_no_sum_when_pairing_is_ambiguous(case):
    t, src = _summary(), _records()
    if case == "duplicate":
        src.append(src[0])
    elif case == "several":
        src.append(dict(src[0], table="7.6"))
    elif case == "same_machine":
        t["rows"][2]["name"] = "насос"
    elif case == "newer":
        src[0]["table"] = "7.20"
    elif case == "chapter":
        src[0]["table"] = "6.3"
    elif case == "same_table":
        src[0]["table"] = "7.5"
    elif case == "future_page":
        src[0]["page"] = 4
    elif case == "other_point":
        src[0]["point"] = "РТ2"
    else:
        src.pop()
    v = t["individual"] = ni._comparison(t, src)
    assert not v["calculated"] and not v["point"] and "with_extra" not in v
    assert ni.consistent(t)


@pytest.mark.parametrize("case", ["swap", "wrong_sum", "unavailable", "wrong_point", "changed_level",
                                  "ordinal", "name", "extra", "type", "missing_key"])
def test_invalid_worker_data_does_not_destroy_summary(monkeypatch, case):
    t = _summary()
    v = t["individual"] = ni._comparison(t, _records())
    first, second = v["rows"]
    if case == "swap":
        first["source"], second["source"] = second["source"], first["source"]
    elif case == "wrong_sum":
        v["calculated"] = "11,5"
    elif case == "unavailable":
        t["status"] = "unavailable"
    elif case == "wrong_point":
        first["source"]["point"] = "РТ2"
    elif case == "changed_level":
        first["source"]["value"] = "90,1"
    elif case == "extra":
        v["extra"] = "12,3"
    elif case == "type":
        first["source"] = None
    elif case == "missing_key":
        del v["rows"]
    else:
        first[case] = "подмена"
    raw = page_review._MARKER + json.dumps(dict(pages=4, tables=[t])).encode()
    monkeypatch.setattr(page_review.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=raw))
    out, = noise_review.analyze(b"ignored", 3)["tables"]
    assert out["rows"] == t["rows"] and out["individual_error"] and "individual" not in out


@pytest.mark.parametrize("cut", [3, 4, 5, 6])
def test_open_from_continuation(cut):
    rows = [fixture[k] for k in ("HEAD", "SUB", "A", "B", "TOTAL", "NORM", "DELTA")]
    raw = fixture["_split"](rows[:cut], (rows[0], *rows[cut:]))
    start, = noise_review._review(raw, 1)["tables"]
    other, = noise_review._review(raw, 2)["tables"]
    assert other == start and other["end"] == 2 and other["start"] == 1


def test_repeated_caption_on_the_join_is_reported_from_both_pages():
    rows = [fixture[k] for k in ("HEAD", "SUB", "A", "B", "TOTAL", "NORM", "DELTA")]
    with fitz.open() as doc:
        fixture["_draw"](doc.new_page(), rows[:4], y=692)
        page = doc.new_page()
        fixture["_draw"](page, (rows[0], *rows[4:]), y=45, caption="")
        fixture["_draw"](page, rows, y=283)
        raw = doc.tobytes()
    first, = noise_review._review(raw, 1)["tables"]
    a, b = noise_review._review(raw, 2)["tables"]
    assert a == first and a["number"] == b["number"] and a["start"] < b["start"]
    assert all("повторяется" in t["warnings"][0] for t in (a, b))


def test_ui_lookup_and_request(tmp_path):
    t = _summary(61)
    for row in t["rows"]:
        row.update(page=61, cell_boxes=[[1, 2, 3, 4]] * 3)
    t["individual"] = ni._comparison(t, [dict(s, page=42, title_page=41) for s in _records()])
    ui(tmp_path, "const t={...table,..." + json.dumps(t) + "};\n" + """
const data=reportData([t]);
fetchNoise=()=>data;
await openSource(true);await click("noiseCheck");
assert.ok(result().innerHTML.includes("7.3")&&result().innerHTML.includes("7.5"));
await click("noiseRowSource0_0");assert.equal(child("sourceNumber").value,42);assert.ok(marker());
await click("noiseRowTitle0_0");assert.equal(child("sourceNumber").value,41);assert.ok(marker());
await click("noiseCopy");
assert.ok(copied[0].includes("32,1")&&copied[0].includes(t.individual.with_extra));
const v=t.individual,[a,b]=v.rows;
a.source.value="90,1";assert.ok(!noiseDataValid(data));
a.source.value="32,1";
[a.name,b.name]=[b.name,a.name];assert.ok(!noiseDataValid(data));
[a.name,b.name]=[b.name,a.name];
a.source.value="22,00";assert.ok(!noiseText(filename,[t]).includes("Строка 1"));
v.calculated="";v.point="";delete v.extra;delete v.with_extra;
a.source.point="РТ2";assert.ok(noiseText(filename,[t]).includes("точки различаются"));
a.relation="missing";delete a.source;
assert.ok(noiseText(filename,[t]).includes("расчёт не установлен"));
t.calculated="";t.interval="";t.status="unavailable";assert.ok(!noiseDataValid(data));
""")
