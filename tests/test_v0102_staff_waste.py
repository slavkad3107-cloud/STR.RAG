"""Переход между двумя листами с подтверждёнными адресами и расчётом."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import staff_waste_review as sw

fitz = pytest.importorskip("fitz")
ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]
fixture = runpy.run_path(str(Path(__file__).with_name("test_v0101_waste_summary.py")))
STAMP = "41-П-4/ООС"


def sample(change=""):
    with fitz.open(stream=fixture["_pdf"]("same"), filetype="pdf") as doc:
        page = doc.new_page(pno=2, width=750, height=800)
        page.insert_font(fontname="Fixture", fontbuffer=fitz.Font("helv").buffer)

        def line(s, y, x=60):
            page.insert_text((x, y), s, fontname="Fixture", fontsize=10)

        line(STAMP if change != "code" else "42-П-4/ООС", 760, 315)
        line("Лист", 742, 680)
        line("16" if change == "stamp" else "26", 762, 686)
        line("Мусор от офисных и бытовых помещений организаций несортированный (исключая", 300)
        line("крупногабаритный) (7 33 100 01 72 4)" if change != "type" else "остатки другого отхода", 315)
        line("Максимальная численность работников, занятых в наиболее многочисленную смену - 13 человек,", 330)
        count = "4" if change == "other" else "2"
        code = "41-П-4" if change != "pos" else "41-П-5"
        line(f"из них 11 - рабочих, {count} - ИТР, служащие, охрана (согласно данным тома {code}/ПОС1).", 345)
        days = "110" if change == "days" else "120"
        duration = f"Общая продолжительность производства работ составит 6 месяцев ({days} рабочих дней)."
        line(duration if change != "unknown" else "Срок не известен", 360)
        line("Накопление бытовых отходов, образующихся в результате жизнедеятельности строительных", 375)
        line("рабочих и ИТР, определяется:", 390)
        variants = dict(section="10. Расчёт другого отхода", second="Для рабочих принято 113 рабочих дней.",
                        replacement="Вместо таблицы 12.30 читать таблицу 12.31", duplicate=duration,
                        shift="Общая продолжительность производства работ составит 8 месяцев (155 рабочих дней).")
        if change in variants:
            line(variants[change], 409)
        if change == "cover":
            page.draw_rect(fitz.Rect(55, 350, 600, 362), fill=(1, 1, 1))
        line("Результаты расчётов образования бытовых отходов от жизнедеятельности работников,", 430)
        number = "12.31" if change == "wrong" else "12.30"
        line(f"занятых на реконструкции автодороги, представлены в таблице {number}.", 445)
        return doc.tobytes()


def test_link_positive():
    result = sw.analyze(sample(), 3)
    ctx = result["context"]
    assert ctx["workers"] == 11 and ctx["shift"] == 13 and ctx["other"] == 2 and not ctx["notes"]
    assert ctx["number"] == "12.30" and ctx["days"] == 120 and ctx["months"] == "6"
    assert ctx["waste_code"] == "7 33 100 01 72 4" and ctx["pos_code"] == "41-П-4/ПОС1"
    assert result["image"].startswith("data:image/png;base64,")
    assert result["tables"][0]["summary"]["sheet"] == 27 and ctx["sheet"] == 26


@pytest.mark.parametrize("kind", ["code", "stamp", "wrong", "unknown", "cover", "section",
                                  "second", "replacement", "duplicate", "shift", "type"])
def test_cannot_infer_from_neighbour(kind):
    with pytest.raises(ValueError):
        sw.analyze(sample(kind), 3)


@pytest.mark.parametrize("kind,expected", [("days", 2), ("other", 2), ("pos", 1)])
def test_comparison_notes(kind, expected):
    result = sw.analyze(sample(kind), 3)
    assert len(result["context"]["notes"]) == expected


@pytest.fixture(scope="module")
def original():
    raw = sample()
    worker = json.loads(json.dumps(sw._review(raw, 3)))
    report = sw.analyze(raw, 3)
    report.update(image="data:image/png;base64,abc", page=4, file="Том 8.4.pdf", sha256="a"*64, number="31")
    return raw, worker, report


@pytest.mark.parametrize("kind", ["hash", "table", "duration", "stamp", "page", "bool", "reference",
                                  "dates", "quote", "size", "topic", "extra"])
def test_reject_inconsistent_result(original, kind):
    raw, worker, _ = original
    data = deepcopy(worker)
    if kind == "hash":
        data["digest"] = "b"*64
    if kind == "table":
        data["table"]["number"] = "15"
    if kind == "duration":
        data["duration"][0] += "2"
    if kind == "stamp":
        data["stamp"][0][0] = "нет"
    if kind == "page":
        data["page"] = 2
    if kind == "bool":
        data["page"] = True
    if kind == "reference":
        data["reference"][-1][0] = "иная таблица"
    if kind == "dates":
        data["duration"][1][1] = 90
    if kind == "quote":
        data["staff"][0][0] = ""
    if kind == "size":
        data["size"][1] = 0
    if kind == "topic":
        data["waste"] = []
    if kind == "extra":
        data["reference"].append(data["reference"][0])
    with pytest.raises(ValueError):
        sw.validate(data, raw, 3)


@pytest.mark.parametrize("kind", ["ok", "stale", "late", "invalid", "nohash", "file", "caption", "pg",
                                  "workers", "sheet", "duration", "missing", "box", "summary"])
def test_card_jump(tmp_path, original, kind):
    obj = json.dumps([kind, original[2]], ensure_ascii=False)
    ui(tmp_path, "const [kind,jump]="+obj+";\n"+"""
await (async()=>{
card.staff_request={volume:"8.4",points:["2","7.3"],pos:"",pos_points:[]};
const code="41-П-4/ООС";
const hit=(point,page)=>({point,page,sheet:page+23,header:"Пункт "+point,code,heading_page:page,
  lines:["рабочие"],shift:13,workers:11,size:[750,800],boxes:[[60,300,560,320]],image:image+point});
const data={...card.staff_request,number:card.number,sha256:sha,file:jump.file,origin:"Оригинал",
 title:{token:"8.4",count:2,code,pk:"4"},pages:4,hits:[hit("2",2),hit("7.3",3)],notes:[]};
jump.sha256=sha;jump.number=card.number;
if(kind==="invalid")jump.context.waste_code="";
if(kind==="file")jump.file="иной.pdf";
if(kind==="caption")jump.tables[0].number="12.31";
if(kind==="nohash")jump.sha256="";
if(kind==="pg")jump.page=2;
if(kind==="sheet")jump.context.sheet=1;
if(kind==="workers")jump.context.workers=14;
if(kind==="duration")jump.context.days=250;
if(kind==="box")jump.context.reference_boxes[0][3]=999;
if(kind==="summary")jump.tables[0].summary.token="8.5";
if(kind==="missing")jump.tables=[];
fetchReview=()=>data;
await inspectStaff(card);
const hold=deferred();
fetchReview=()=>kind==="late"?hold.promise:kind==="stale"?{error:"Обновите список"}:jump;
const pending=click("staffWaste");
if(kind==="late"){
 await tick();await click("staffClose");hold.resolve(jump);await pending;
 assert.ok(!sheet.open);return;
}
await pending;
assert.deepEqual(log.at(-1).q,{action:"staff_waste",project:P,number:String(card.number),revision:card.revision,shown_sha:sha});
if(kind==="ok"){
 assert.equal(child("staffImage").src,jump.image);
 for(const id of ["staffDuration","staffReference","noiseRow0_0","noiseRow0_1","noiseTotal0","wasteParagraph0"]){
  await click(id);assert.equal(child("staffImage").src,id.startsWith("staff")?data.hits[1].image:jump.image);
 }
 await click("noiseCopy");assert.ok(copied[0].includes(jump.context.duration));
 await click("staffTab0");assert.ok(child("staffWasteContent").hidden);
 await click("staffWaste");assert.equal(log.length,2);
}else{
 assert.equal(child("staffWasteStatus").className,"warn");
 assert.equal(child("staffImage").src,data.hits[0].image);
}
await click("staffClose");
})();
""")
