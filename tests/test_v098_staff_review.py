"""Поиск исходной численности на двух листах. Без архивных документов и сети."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import staff_review as sr
from pmoos.output import source_page
from pmoos.output.issue_sources import _editions

fitz = pytest.importorskip("fitz")
ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]
TASK = ("Уточнить количество строителей согласно данным Раздела ПОС. "
        "Том 8.4, п.2; п.7.3. Раздел 9, Том 9.2.1, п.10; п.18.")
ANSWER = dict(number="33", remark=TASK, target_volumes=["8.4"], oos_volume="ООС_том 8.4.pdf")
QUOTE = ("Максимальная численность работников в наиболее многочисленную смену — "
         "24 человека, из них 17 — рабочих.")
CODE = "101-П-Б/ООС"


@pytest.mark.parametrize("s", [TASK, TASK.replace("количество строителей", "численность работников"),
                               TASK.replace("п.2; п.7.3", "п. 2 и п. 7.3"),
                               TASK.replace("согласно данным Раздела", "по данным")])
def test_points_are_not_from_pos(s):
    assert sr.requested(dict(ANSWER, remark=s)) == dict(volume="8.4", points=["2", "7.3"],
                                                        pos="9.2.1", pos_points=["10", "18"])


@pytest.mark.parametrize("s", [
    "Не "+TASK, TASK+" Кроме рабочих.", TASK.replace("8.4", "8.5"),
    TASK.replace("7.3", "2"), TASK.replace("7.3", "7.3, п.9.4"),
    TASK.replace("9.2.1", "8.4"), TASK.replace("7.3", "7.3.1–7.3.3"),
    TASK.replace("строителей", "рабочих дней"), TASK.replace("18", "10"), None,
])
def test_ambiguous_request(s):
    assert not sr.requested(dict(ANSWER, remark=s))
    assert not sr.requested(dict(ANSWER, target_volumes=["8.4", "8.5"]))


def _doc(issue=""):
    from pmoos.output.pdf_reference import _font_path
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    with fitz.open() as pdf:
        def add(lines, mask=None):
            p = pdf.new_page(width=590, height=800)
            for i, t in enumerate(lines):
                y = 52+22*i
                p.insert_text((32, y), t, fontname="T1", fontfile=font, fontsize=11)
                if i == mask:
                    p.draw_rect(fitz.Rect(28, y-14, 550, y+5), fill=(1, 1, 1))

        add(["Проектная документация", CODE, "Том 8.4"], 2 if issue == "cover" else None)
        add(["Проектная документация", CODE, "Том 8.7" if issue == "second" else "Том 8.4"])
        add([CODE, "Лист", "9", "2. Общие сведения об объекте"], 3 if issue == "title" else None)
        add([CODE, "Лист", "10", QUOTE], 3 if issue == "hidden" else None)
        add([CODE if issue != "code" else "102-П-Д/ООС", "Лист", "12",
             "7.3. Виды и количество отходов", QUOTE], 2 if issue == "stamp" else None)
        if issue == "repeat":
            add([CODE, "Лист", "13", "7.3. Виды и количество отходов", QUOTE])
        return pdf.tobytes()


@pytest.fixture(scope="module")
def example():
    return _doc()


def test_original_both_pages(example):
    result = sr.analyze(example)
    assert result["pages"] == 5
    assert result["title"] == dict(code=CODE, pk="", count=2, token="8.4")
    assert [(h["point"], h["heading_page"], h["page"], h["sheet"], h["shift"], h["workers"])
            for h in result["hits"]] == [("2", 3, 4, 10, 24, 17), ("7.3", 5, 5, 12, 24, 17)]
    assert all(h["image"].startswith("data:image/png;base64,") for h in result["hits"])


@pytest.mark.parametrize("kind", ["cover", "second", "title", "hidden", "code", "stamp", "repeat"])
def test_hidden_or_ambiguous_pages(kind):
    with pytest.raises(ValueError):
        sr.analyze(_doc(kind))


@pytest.mark.parametrize("field,value", [
    ("boxes", [[0, 0, 999, 300]]), ("boxes", [[0, 0, 1, float("nan")]]),
    ("size", ["600", 800]), ("lines", ["Водоснабжение строителей"]),
    ("lines", ["Максимальная численность работников на площадке 24 человека"]),
    ("lines", [QUOTE.replace("17", "12")]), ("sheet", False),
    ("page", 3), ("heading_page", 2), ("header", "7.8. Общие сведения"),
    ("code", "103-П-В/ООС"), ("accepted", True),
])
def test_message_validation(example, field, value):
    data = sr._review(example)
    data["hits"][0][field] = value
    with pytest.raises(ValueError):
        sr._verify_pages(example, sr.validate(data, example))


@pytest.mark.parametrize("case", ["missing", "same_name", "inactive", "duplicate", "folder", "valid"])
def test_exact_registry(tmp_path, case):
    name = "сейчас/ООС.pdf"
    v = dict(file="ранее/ООС.pdf" if case == "same_name" else name, is_current=case != "inactive")
    g = dict(versions=[v], current_file=v["file"])
    groups = {"a": g}
    if case == "duplicate":
        groups["b"] = g
    if case != "missing":
        (tmp_path/"versions.json").write_text(json.dumps({"groups": groups}), "utf-8")
    if case in {"missing", "same_name"}:
        with pytest.raises(ValueError):
            _editions(tmp_path, (), [name], exact=True)
    else:
        disabled = _editions(tmp_path, (), [name.replace("/", "\\") if case == "folder" else name], exact=True)
        assert (name.casefold() in disabled) == (case in {"inactive", "duplicate"})


@pytest.mark.parametrize("wrong", ["Водоснабжение", QUOTE.replace("24", "25"),
                                   QUOTE.replace("17", "1,7"), QUOTE.replace("17", "18"),
                                   QUOTE.replace("в наиболее многочисленную смену", "на площадке")])
def test_previous_quote_needs_scope_and_numbers(wrong):
    hits = [{"lines": [QUOTE]}]
    assert not sr._same_quote(wrong, hits)
    assert sr._same_quote(QUOTE, hits)
    assert sr._same_quote(QUOTE.replace("—", "œ"), hits)


@pytest.mark.parametrize("kind", ["correct", "title", "order", "code", "generation", "missing", "same_page"])
def test_answer_binding(monkeypatch, kind):
    result = dict(page=1, title=dict(token="8.4"), hits=[
        dict(lines=[QUOTE], point=p, code=CODE, sheet=sheet, page=sheet+1, shift=24, workers=17)
        for p, sheet in [("2", 10), ("7.3", 12)]])
    if kind == "title":
        result["title"]["token"] = "8.5"
    if kind == "order":
        result["hits"].reverse()
    if kind == "code":
        result["hits"][1]["code"] = "Иной"
    if kind == "missing":
        result["missing"] = True
    if kind == "same_page":
        result["hits"][1]["page"] = 11
    states = iter([1, 2 if kind == "generation" else 1])
    monkeypatch.setattr(source_page, "_index_entry", lambda *a, **k: (None, next(states), "a"*64))
    monkeypatch.setattr(source_page, "read_page", lambda *a, **k: deepcopy(result))
    if kind == "correct":
        found = sr.inspect("Тест", dict(ANSWER, edit_was="Водопотребление"))
        assert "Было" in found["notes"][0] and found["points"] == ["2", "7.3"]
    else:
        with pytest.raises(ValueError):
            sr.inspect("Тест", ANSWER)


@pytest.mark.parametrize("kind", ["ok", "stale", "late", "denied", "number", "cover", "stamp", "folder",
                                  "wrong_point", "missing", "extra", "type", "image", "box", "heading", "error"])
def test_card_controls(tmp_path, kind):
    ui(tmp_path, "const kind="+json.dumps(kind)+";\n"+"""
await (async()=>{
card.staff_request={volume:"8.4",points:["2","7.3"],pos:"9.2",pos_points:["5","9"]};
const code="123-П/ООС";
const hit=(point,page)=>({point,page,sheet:page-1,header:"Пункт "+point,code,heading_page:page-1,
  lines:["рабочие"],shift:24,workers:17,size:[600,800],boxes:[[60,300,560,320]],image:image+point});
const data={...card.staff_request,number:card.number,sha256:sha,file:"Том 8.4.pdf",origin:"Оригинал",
  title:{token:"8.4",count:2,code,pk:"4"},pages:85,hits:[hit("2",12),hit("7.3",53)],notes:["<текст>"]};
if(kind==="number")data.number="1";
if(kind==="cover")data.title.token="8.5";
if(kind==="stamp")data.hits[1].code="П/Другое";
if(kind==="folder")data.file="Том.docx";
if(kind==="wrong_point")data.hits[1].point="7.4";
if(kind==="missing")data.hits.pop();
if(kind==="extra")data.hits.push(hit("8",60));
if(kind==="type")data.hits[0].workers="24";
if(kind==="image")delete data.hits[1].image;
if(kind==="box")data.hits[0].boxes[0][3]=900;
if(kind==="heading")data.hits[0].heading_page=2;
if(kind==="stale"){
  window._ansSel=1;toast=()=>{};await inspectStaff(card);assert.equal(log.length,0);return;
}
const hold=deferred();
fetchReview=()=>kind==="denied"?{error:"Проверьте редакцию"}:kind==="late"?hold.promise:data;
const waiting=inspectStaff(card);
if(kind==="late"){
  await tick();await click("staffClose");hold.resolve(data);await waiting;
  assert.ok(!sheet.open);return;
}
await waiting;assert.equal(log.length,1);
assert.deepEqual(log[0].q,{action:"staff",project:P,number:card.number,revision:card.revision});
if(kind==="ok"||kind==="error"){
  assert.equal(child("staffContent").hidden,false);
  assert.ok(!child("staffContent").innerHTML.includes("<текст>"));
  assert.equal(child("staffImage").src,data.hits[0].image);
  assert.equal(child("staffMark").style.left,"10%");
  await click("staffTab1");
  assert.ok(child("staffPage").textContent.includes("лист 52"));
  assert.equal(child("staffImage").src,data.hits[1].image);
  assert.ok(child("staffCount").innerHTML.includes("24"));
  await click("staffFit");assert.ok(child("staffCanvas").style.width.includes("930px"));
  await click("staffToggle");assert.ok(child("staffMark").hidden);
  await click("staffZoom");assert.equal(child("staffCanvas").style.width,"100%");
  if(kind==="error"){child("staffImage").onerror();assert.equal(child("staffContent").hidden,true);}
}else{
  assert.ok(child("staffContent").hidden);
  assert.equal(child("staffStatus").className,"warn");
}
await click("staffClose");assert.ok(!sheet.open);
})();
""")
