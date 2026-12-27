"""Проверка двух листов ПОС, отдельной смены и выбора оригинала."""
from copy import deepcopy
import json
from pathlib import Path
import runpy

import pytest

from pmoos.output import staff_pos_review as mod

fitz = pytest.importorskip("fitz")
ui = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]
CODE = "101-П-4/ПОС1"
SHA = "a"*64
NAME = "Том 9.2.1_ПОС1.pdf"
ANSWER = dict(number="33", target_volumes=["8.4"], oos_volume="ООС_том 8.4.pdf",
              remark="Уточнить количество строителей по данным ПОС. Том 8.4, п.2; п.7.3. Том 9.2.1, п.10; п.18.")
MAIN = "10. Обоснование потребности строительства в рабочих кадрах"
CHECK = "18. Технико-экономические показатели ПОС."


def _pdf(problem=""):
    from pmoos.output.pdf_reference import _font_path
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    with fitz.open() as pdf:
        def line(s, x, y):
            p.insert_text((x, y), str(s), fontname="T1", fontfile=font, fontsize=11)

        def grid(y, height):
            for x in (61, 366, 465, 545):
                p.draw_rect(fitz.Rect(x, y, x+.6, y+height), color=None, fill=(0, 0, 0))

        for i in range(2):
            p = pdf.new_page(width=590, height=800)
            line("Часть 4. IV пусковой комплекс", 45, 70)
            line(CODE, 45, 100)
            line("Том 9.2.2" if i and problem == "volume" else "Том 9.2.1", 45, 130)
        for i in range(3):
            p = pdf.new_page(width=590, height=800)
            for k, s in enumerate(("Инв.", "Подп.", "Взам.")):
                line(s, 30, 200+25*k)
            line(("111-П-4/ПОС1" if problem == "seal" and i == 0 else CODE)+"-ПЗ", 310, 772)
            for k, s in enumerate(("Изм.", "Дата", "Подпись")):
                line(s, 22+85*k, 772)
            line("Лист", 525, 742)
            line(1 if i == 1 and problem == "prev" else i+8, 530, 770)
            if i == 1 and problem == "extra_number":
                line("0", 544, 770)
            if i == 0:
                line("10. Введение" if problem == "topic" else MAIN, 60, 85)
                if problem == "extra_point":
                    line("1", 53, 85)
                if problem == "hide":
                    p.draw_rect(fitz.Rect(58, 65, 510, 90), fill=(1, 1, 1))
            elif i == 1:
                if problem == "later":
                    line("11. Продолжение", 55, 75)
                captions = ["Максимальное количество работающих", "Рабочие 80%", "ИТР 10%",
                            "Служащие 6%", "МОП 4%", "Рабочие в наиболее многочисленную смену 70%"]
                for j, (title, value) in enumerate(zip(captions, [50, 40, 5, 3, 2, 35])):
                    y = 110+j*22
                    grid(y-15, 35 if j == 5 else 20)
                    line(title, 70, y)
                    if j == 5:
                        line("(мужчины 100%)", 70, y+14)
                        y += 7
                    line(value, 409 if value < 10 else 406, y+(7 if j == 2 and problem == "offset" else 0))
                    line("т" if problem == "unit" and j == 3 else "чел.", 490, y)
                if problem == "faint":
                    p.insert_text((400, 110), "5", fontname="T1", fontfile=font, fontsize=11, color=(.985,)*3)
                if problem == "extra_unit":
                    line("/дн", 516, 110)
                if problem == "prefix":
                    line("!", 64, 110)
                if problem == "image":
                    p.insert_image(fitz.Rect(422, 98, 429, 111), stream=b"P6\n1 1\n255\n\x00\x00\x00")
                if problem == "overlap":
                    line("7", 416, 110)
                if problem == "hidden":
                    p.draw_rect(fitz.Rect(400, 95, 430, 112), fill=(1, 1, 1))
                if problem == "stamp":
                    p.draw_rect(fitz.Rect(520, 759, 548, 777), fill=(1, 1, 1))
            elif problem != "absent":
                grid(105, 20)
                line(CHECK, 60, 85)
                line("Максимальная численность работающих", 70, 120)
                line(50, 405, 120)
                line("чел", 490, 120)
                if problem == "duplicate":
                    line("Максимальная численность работающих", 70, 148)
        return pdf.tobytes()


def _unpack(raw):
    return json.loads(json.dumps(mod._review(raw)))


def test_control_positive_and_rendering():
    raw = _pdf()
    report = mod.analyze(raw)
    assert report["title"] == dict(token="9.2.1", pk="4", code=CODE, count=2)
    a, b = report["hits"]
    assert a["values"] == [50, 40, 5, 3, 2, 35] and b["values"] == [50]
    assert (a["page"], a["sheet"], a["heading_page"], b["sheet"]) == (4, 9, 3, 10)
    assert all(h["image"].startswith("data:image/png;base64,") for h in (a, b))


@pytest.mark.parametrize("problem", ["topic", "volume", "later", "prev", "seal", "unit", "offset", "absent",
                                     "duplicate", "hide", "stamp", "hidden", "overlap", "prefix", "image", "extra_unit", "extra_number", "extra_point", "faint"])
def test_must_fail_closed(problem):
    raw = _pdf(problem)
    with pytest.raises(ValueError):
        mod.validate(_unpack(raw), raw)


@pytest.mark.parametrize("change", ["header", "shape", "numbers", "negative", "decimal", "infinite", "hash",
                                    "page", "shift", "percent", "zero", "size", "unit", "pk", "stamp"])
def test_wrong_worker_payload(change):
    raw = _pdf()
    data = _unpack(raw)
    hit = data["hits"][0]
    table = hit["table"]
    if change == "header":
        hit["heading"][0] = CHECK
    if change == "shape":
        table.pop()
    if change == "numbers":
        table[4][1][0] -= 50
    if change == "negative":
        table[4][0] = "-5"
    if change == "decimal":
        table[4][0] = "5,5"
    if change == "infinite":
        table[2][1][0] = float("inf")
    if change == "hash":
        data["digest"] = SHA
    if change == "page":
        hit["page"] = True
    if change == "shift":
        table[15][0] = "Все работающие в смену 70%"
    if change == "percent":
        table[3][0] = "Рабочие 80"
    if change == "zero":
        table[1][0] = "0"
    if change == "size":
        hit["size"][1] = None
    if change == "unit":
        table[11][0] = "чел./день"
    if change == "pk":
        data["title"]["pk"] = ""
    if change == "stamp":
        hit["stamp"][0][0] = "Чужой"
    with pytest.raises(ValueError):
        mod.validate(data, raw)


def test_second_reader_compares_digits():
    raw = _pdf()
    payload = _unpack(raw)
    payload["hits"][0]["table"][4][0] = "43"
    with pytest.raises(ValueError):
        mod._verify_pages(raw, mod.validate(payload, raw))


def _pair():
    src = dict(title=dict(token="8.4", code="101-П-4/ООС", pk="4"),
               hits=[dict(point="2", shift=41, workers=35), dict(point="7.3", shift=41, workers=35)],
               sha256=SHA, number="33", pos="9.2.1", pos_points=["10", "18"])
    pos = dict(title=dict(token="9.2.1", code=CODE, pk="4"),
               hits=[dict(point="10", values=[50, 40, 5, 3, 2, 35]), dict(point="18", values=[50])])
    return src, pos


@pytest.mark.parametrize("kind", ["code", "points", "missing", "pk", "other"])
def test_foreign_book(kind):
    src, pos = _pair()
    if kind == "code":
        pos["title"]["code"] = "102-П-4/ПОС1"
    if kind == "points":
        src["pos_points"].reverse()
    if kind == "missing":
        src["title"]["pk"] = ""
    if kind == "pk":
        pos["title"]["pk"] = "3"
    if kind == "other":
        pos["title"]["token"] = "9.2"
    with pytest.raises(ValueError):
        mod._compare(src, pos)


def test_totals_and_shift_are_separate():
    src, pos = _pair()
    original = deepcopy(src)
    assert mod._compare(src, pos)["notes"] == []
    assert src == original
    pos["hits"][0]["values"] = [51, 40, 5, 3, 2, 41]
    report = mod._compare(src, pos)
    assert len(report["notes"]) == 5 and report["subtotal"] == 50
    assert "Пункт 7.3" in report["notes"][-1]
    assert src == original


@pytest.mark.parametrize("kind", ["ok", "stale", "switched", "copy", "moved", "ambiguous", "disabled",
                                  "wrong_version", "wrong_hash", "wrong_path", "absent", "withdrawn"])
def test_check_two_originals(monkeypatch, tmp_path, kind):
    import hashlib
    import os
    locations = tmp_path/"tmp_uploads"
    locations.mkdir()
    target = locations/NAME
    target.write_bytes(b"012345")
    (locations/ANSWER["oos_volume"]).write_bytes(b"012345")
    sha = hashlib.sha256(b"012345").hexdigest()
    entry = (tmp_path, 15, sha)
    src, pos = _pair()
    obj = dict(ANSWER, sources=[dict(file=NAME, version="new", raw_sha=sha)])
    src.update(sha256=sha)
    pos.update(page=1, sha256=sha)
    index = dict(index_generation=15, files={NAME: dict(raw_sha=sha, version="new")})
    disabled = set()
    if kind == "ambiguous":
        index["files"]["подпапка/"+NAME] = index["files"][NAME]
    if kind == "disabled":
        disabled.add(NAME.casefold())
    if kind == "wrong_version":
        obj["sources"][0]["version"] = "old"
    if kind == "wrong_hash":
        obj["sources"][0]["raw_sha"] = SHA
    if kind == "wrong_path":
        obj["sources"][0]["file"] = "версия/"+NAME
    if kind == "absent":
        pos["missing"] = True

    def second(*args):
        if kind == "switched":
            stamp = target.stat()
            target.write_bytes(b"123456")
            os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        if kind == "moved":
            target.rename(locations/"другая.pdf")
        if kind == "copy":
            (tmp_path/"versions.json").write_text("{}", encoding="utf-8")
        if kind == "withdrawn":
            (locations/ANSWER["oos_volume"]).rename(tmp_path/"архив.pdf")
        return src

    monkeypatch.setattr(mod.issue_sources, "_read_json", lambda *a: index)
    monkeypatch.setattr(mod.issue_sources, "_editions", lambda *a: disabled)
    monkeypatch.setattr(mod.source_page, "_index_entry", lambda *a, **k: entry)
    monkeypatch.setattr(mod.source_page, "read_page", lambda *a, **k: deepcopy(pos))
    monkeypatch.setattr(mod.oos, "inspect", second)
    if kind == "ok":
        assert mod.inspect("demo", obj, sha)["subtotal"] == 50
    else:
        with pytest.raises(ValueError):
            mod.inspect("demo", obj, SHA if kind == "stale" else sha)


@pytest.mark.parametrize("kind", ["ok", "sha", "number", "clone", "wrong_point", "volume", "values",
                                  "evidence", "extra", "summary", "missing", "reject", "pk", "late"])
def test_four_page_controls(tmp_path, kind):
    ui(tmp_path, "const kind="+json.dumps(kind)+";\n"+"""
await (async()=>{
card.staff_request={volume:"8.4",points:["2","7.3"],pos:"9.2",pos_points:["5","9"]};
const code="123-П/ООС";
const hit=(point,page)=>({point,page,sheet:page-1,header:"Пункт "+point,code,heading_page:page-1,
 lines:["рабочие"],shift:24,workers:17,size:[600,800],boxes:[[60,300,560,320]],image:image+point});
const data={...card.staff_request,number:card.number,sha256:sha,file:"Том 8.4.pdf",origin:"Оригинал",
 title:{token:"8.4",count:2,code,pk:"4"},pages:85,hits:[hit("2",12),hit("7.3",53)],notes:[]};
const pos={number:card.number,file:"Том 9.2.pdf",origin:"Оригинал",title:{token:"9.2",code:"123-П/ПОС1",pk:"4",count:1},
 pages:100,oos_sha:sha,sha256:"c".repeat(64),notes:["<текст>"],subtotal:28,hits:[hit("5",66),hit("9",90)]};
for(const [i,h] of pos.hits.entries()){
 h.values=i?[28]:[28,20,4,3,1,17];
 h.lines=h.values.flatMap((n,j)=>j===5?["смена","(мужчины)",String(n),"чел."]:["подпись",String(n),"чел."]);
 h.boxes=h.lines.map(()=>[60,300,540,313]);
}
if(kind==="sha")pos.oos_sha="bad";
if(kind==="number")pos.number="нет";
if(kind==="clone")pos.title.code="789-П/ПОС1";
if(kind==="wrong_point")pos.hits[1].point="12";
if(kind==="volume")pos.title.token="9.3";
if(kind==="values")pos.hits[0].values[1]=7;
if(kind==="evidence")pos.hits[1].image="";
if(kind==="extra")pos.hits.push(hit("15",92));
if(kind==="summary")pos.subtotal=42;
if(kind==="missing")pos.hits.pop();
if(kind==="pk")pos.title.pk="2";
fetchReview=()=>data;
await inspectStaff(card);
const hold=deferred();
fetchReview=()=>kind==="late"?hold.promise:kind==="reject"?{error:"Проверьте редакцию"}:pos;
const pending=click("staffPos");
if(kind==="late"){
 await tick();await click("staffClose");hold.resolve(pos);await pending;
 assert.ok(!sheet.open);return;
}
await pending;
assert.equal(log.length,2);
assert.deepEqual(log[1].q,{action:"staff_pos",project:P,number:card.number,revision:card.revision,shown_sha:sha});
if(kind==="ok"){
 assert.equal(child("staffImage").src,pos.hits[0].image);
 assert.ok(!child("staffCompare").innerHTML.includes("<текст>"));
 assert.ok(child("staffCompare").innerHTML.includes("ИТР 4"));
 for(const i of [3,0,1,2]){
  await click("staffTab"+i);
  assert.equal(child("staffImage").src,(i<2?data:pos).hits[i%2].image);
 }
}else{
 assert.equal(child("staffPosStatus").className,"warn");
 assert.equal(child("staffImage").src,data.hits[0].image);
 assert.ok(!child("staffPos").disabled);
}
await click("staffClose");assert.ok(!sheet.open);
})();
""")
