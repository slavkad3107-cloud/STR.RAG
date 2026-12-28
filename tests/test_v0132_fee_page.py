"""Плата в исходном PDF. Учебная сетка, собственные числа, без сети и материалов проекта."""
from copy import deepcopy
import os
from pathlib import Path
import runpy

import pytest

from app.gui import server
from pmoos.output import fee_review as fee, fee_page as fp, source_page as viewer
from pmoos.output.pdf_reference import _font_path

fitz = pytest.importorskip("fitz")
TASK = "Сверить расчёт платы за размещение отходов за период реконструкции. Том 8.4, п. 7.4."
NAME = "ООС_том 8.4.pdf"
ANSWER = dict(number="173.4", remark=TASK, oos_volume=NAME, target_volumes=["8.4"])
CODE = "101-П-Б/ООС"
BODY = dict(project="Стенд", revision="123", number="173.4", action="fee")


@pytest.mark.parametrize("text", [
    TASK, TASK.replace("п. 7.4.", "табл. 7.5."), TASK.replace("7.4.", "7.4.2, табл. 7.5."),
    TASK.replace("Сверить расчёт", "Откорректировать расчет").replace("за период", "на период"),
    TASK.replace(" ", "\u202f"), TASK.replace("размещение ", "размещение\n"),
])
def test_requested_by_text_not_saved_status_or_number(text):
    assert fee.requested(dict(ANSWER, remark=text, status="draft", sources=[])) == {"volume": "8.4"}


@pytest.mark.parametrize("edit", [
    {"remark": "Проверить нумерацию таблицы 7.5. Том 8.4."},
    {"remark": TASK.replace("отходов", "осадка")}, {"remark": TASK.replace("реконструкции", "эксплуатации")},
    {"remark": TASK.replace("п. 7.4.", "табл. 7.50.")}, {"remark": TASK.replace("п. 7.4.", "табл. 7.6.")},
    {"remark": "Не требуется " + TASK}, {"remark": TASK.replace("8.4", "8.41")},
    {"remark": TASK.replace("Том", "ПК II. Том")}, {"remark": ""}, {"remark": None},
    {"oos_volume": "ПОС_том 8.4.pdf"}, {"oos_volume": "ООС_том 8.5.pdf"}, {"oos_volume": None},
    {"oos_volume": "../" + NAME}, {"oos_volume": "ООС_том 8.4.docx"},
    {"target_volumes": ["8.4", "8.5"]}, {"target_volumes": ["8.3"]},
])
def test_ambiguous_never_guessed_from_answer(edit):
    assert not fee.requested(dict(ANSWER, answer=TASK, calc_task=TASK, **edit))


def sample(change="", *, first_sheet=11, stamp_code=CODE, pk="I", office="Мусор офисный", summary=None):
    try:
        font = str(_font_path())
    except ValueError:
        pytest.skip("Для создания PDF нужен шрифт Windows")
    with fitz.open() as pdf:
        def text(x, y, s, size=9):
            p.insert_text((x, y), s, fontname="T1", fontfile=font, fontsize=size)

        def new():
            return pdf.new_page(width=700, height=800)

        def stamp(sheet, code=CODE):
            for x, label in [(320, code), (560, "Лист"), (615, str(sheet))]:
                text(x, 756, label)

        def band(top, values):
            xs = [90, 125, 255, 330, 414, 510, 581, 670]
            if len(values) == 1:
                xs = [90, 670]
            if len(values) == 2:
                xs = [90, 581, 670]
            height = 16 * max(v.count("\n")+1 for v in values) + 10
            for x in xs:
                p.draw_rect((x, top, x+.65, top+height), color=None, fill=(0, 0, 0))
            for x, v in zip(xs, values):
                for i, line in enumerate(v.splitlines()):
                    text(x+4, top+height/2+3+(i-v.count("\n")/2)*14, line, 8)
            return top+height+1

        for _ in range(2):
            p = new()
            text(80, 60, CODE)
            text(80, 95, "Том 8.4")
            text(80, 140, "I пусковой комплекс")
        p = new()
        stamp(first_sheet, stamp_code)
        text(90, 85, "7.4.2. Природоохранные платежи за размещение отходов")
        text(90, 110, "Таблица 7.5.")
        caption = "Расчет платы за размещение отходов на период реконструкции (I пусковой комплекс)"
        text(90, 130, caption.replace("(I ", "(II ") if change == "pk" else caption.replace("(I ", f"({pk} "))
        y = band(160, ["N", "Наименование\nотходов", "Класс\nопасности", "Масса,\nт/период",
                       "Ставка платы,\nруб./кг" if change == "kg" else "Ставка платы,\nруб./т на 2019 г.",
                       "Доп.\nкоэффициент\n2021 г.", "Плата,\nруб./период"])
        y = band(y, ["Период реконструкции. Твердые коммунальные отходы"])
        y = band(y, ["1", office, "4", "2,5", "-", "-", "-"])
        y = band(y, ["ИТОГО ТКО", "-"])
        band(y, ["Период реконструкции. Отходы за исключением ТКО"])
        if change != "missing":
            p = new()
            stamp(15 if change == "sheet" else first_sheet+1, "103-П-Б/ООС" if change == "code" else stamp_code)
            y = band(60, ["2", "Бетон", "5", "1", "1,005", "1", "1,00"])
            y = band(y, ["3", "Стекло", "5", "2", "1,005", "1", "2,01"])
            y = band(y, ["ИТОГО за размещение отходов кроме ТКО", "3,01"])
            if change != "no_total":
                y = band(y, ["ИТОГО за период реконструкции:", "3,01"])
            if summary:
                text(640, 20, str(first_sheet+1))
                summary(p, y+28, text, False)
                p = new()
                stamp(first_sheet+2, stamp_code)
                text(640, 20, str(first_sheet+2))
                summary(p, 60, text, True)
                return pdf.tobytes()
            text(90, y+28, "7.4.3. Общие затраты")
            text(90, y+48, "Таблица 7.5." if change == "duplicate" else "Таблица 7.6.")
            if change in ("stripe", "fill"):
                p.draw_rect((418, 72, 434, 72.55 if change == "stripe" else 78),
                            color=None, fill=(1, 1, 1))
        return pdf.tobytes()


@pytest.fixture(scope="module")
def clean():
    raw = sample()
    return raw, fee._review(raw)


def test_two_sheets_are_linked_and_amounts_unchanged(clean):
    raw, result = clean
    assert result["pages"] == [3, 4] and result["sheets"] == [11, 12]
    assert fee.validate(result, raw) == result
    fee._verify(raw, result)
    t = result["table"]
    assert t["fee_source"]["rate_year"] == "2019" and t["fee_source"]["factor_year"] == "2021"
    assert t["fee_review"]["checked"] == 2 and t["fee_review"]["dashes"] == 1
    calc = fee._calculate(t)
    assert calc["rounded"] == "3,02" and calc["at_end"] == "3,02"
    assert calc["total"] == calc["printed"] == "3,01"
    assert calc["rows"][1]["different"] and calc["rows"][1]["exact"] == "1,005"
    assert calc["rows"][0]["values"] == ["2,5", "-", "-", "-"]
    assert "rounded" not in calc["rows"][0]


@pytest.mark.parametrize("change", ["pk", "kg", "missing", "sheet", "code", "no_total", "duplicate", "stripe", "fill"])
def test_source_rejected(change):
    with fitz.open(stream=sample(change), filetype="pdf") as doc:
        with pytest.raises(ValueError):
            fp.extract(doc, "1")
        assert not doc.is_closed


@pytest.mark.parametrize("field", ["digest", "labels", "order", "page", "row", "amount", "title", "area", "mark", "size"])
def test_process_result_rejected(clean, field):
    raw, original = clean
    r = deepcopy(original)
    if field == "digest":
        r["digest"] = "0"*64
    elif field == "labels":
        r["sheets"][1] += 1
    elif field == "order":
        r["hits"].reverse()
    elif field == "page":
        r["pages"][0] += 1
    elif field == "row":
        r["marks"].pop(0)
    elif field == "amount":
        r["table"]["items"][-1]["value"] = "4"
    elif field == "title":
        r["title"]["code"] = "other"
    elif field == "area":
        r["hits"][1]["rect"] = [90, 214, 650, 310]
    elif field == "mark":
        r["marks"][-1]["rect"] = [90, 214, 650, 240]
    elif field == "size":
        r["hits"][1]["size"][0] = 45
    with pytest.raises(ValueError):
        fee.validate(r, raw)


def test_different_file_with_same_size_and_mtime_is_not_shown(tmp_path, monkeypatch):
    cls = runpy.run_path(str(Path(__file__).with_name("test_v069_source_page.py")))["Sample"]
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    doc = cls(tmp_path)
    file = doc.place()
    before = file.stat()

    def during(raw, page):
        file.write_bytes(raw[:-1]+bytes([raw[-1] ^ 1]))
        os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert before.st_size == file.stat().st_size
        return 2, "image"

    monkeypatch.setattr(viewer, "_render", during)
    with pytest.raises(ValueError):
        doc.read()


@pytest.mark.parametrize("field", ["file", "page", "ordinal", "lookup", "sha256", "number", "revision"])
def test_cannot_choose_arbitrary_source(field, monkeypatch):
    body = dict(BODY)
    body[field] = None if field in BODY else "4"
    monkeypatch.setattr(server, "_citation_card", lambda *_: pytest.fail("Запрос должен быть отклонён раньше"))
    with pytest.raises(ValueError):
        server.api_source_review({}, body)


def test_missing_project_not_created(tmp_path, monkeypatch):
    monkeypatch.setenv("PMOOS_DATA_DIR", str(tmp_path))
    with pytest.raises(ValueError):
        server.api_source_review({}, BODY)
    assert not (tmp_path / "projects" / BODY["project"]).exists()


def test_card_changed_during_analysis(monkeypatch):
    def current(body):
        if seen:
            raise ValueError("Карточка устарела")
        seen.append(body)
        return {}, ANSWER

    seen = []
    monkeypatch.setattr(server, "_citation_card", current)
    monkeypatch.setattr("pmoos.pipeline.block1_answers.answers_running", lambda project: False)
    monkeypatch.setattr("pmoos.index.indexer.is_running", lambda project: False)
    monkeypatch.setattr(fee, "inspect", lambda project, answer: {})
    with pytest.raises(ValueError, match="устарела"):
        server.api_source_review({}, BODY)
    assert seen == [BODY]


def test_pipeline_in_isolated_process(clean):
    raw, _ = clean
    response = fee.analyze(raw)
    assert response["pages"] == 4 and len(response["hits"]) == 2
    assert [h["sheet"] for h in response["hits"]] == [11, 12]
    assert all(h["image"].startswith("data:image/png;base64,") for h in response["hits"])
    assert response["calc"]["total"] == "3,01"
    assert response["calc"]["rows"][-1]["page"] == 4


@pytest.mark.parametrize("value,other,match", [
    ("9", "\x1c", True), ("19,9", "\x14\x1c\x0f\x1c", True), ("19,9", "\x14\x1c\x0f", False),
    ("13,4", "13 4", False), ("1", "11", False), ("-", "\xad", True), ("1", "\x13", False),
])
def test_second_reader_requires_same_characters(value, other, match):
    assert fee._same_text(value, other) is match


def test_popup_content_rejects_stale_pages_and_escapes_text(tmp_path, clean):
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("Нужен Node.js")
    html = (Path(__file__).resolve().parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    code = html[html.index("function feeValid("):html.index("function dieselValid(")]
    t = clean[1]["table"]
    result = dict(number=ANSWER["number"], file=NAME, volume="8.4", sha256="d"*64, source=t["fee_source"],
                  pages=4, title=clean[1]["title"], marks=clean[1]["marks"], calc=fee._calculate(t),
                  review=t["fee_review"], hits=[dict(h, image="data:image/png;base64,AA==") for h in clean[1]["hits"]])
    f = tmp_path / "panel.js"
    f.write_text(code + "\nconst d=" + json.dumps(result) + ";\n" + r"""
const assert=require("node:assert/strict"),esc=x=>String(x).replaceAll("<","&lt;").replaceAll(">","&gt;");
const a={number:"173.4",oos_volume:d.file,revision:"v",fee_request:{volume:"8.4"}};
assert.ok(feeValid(a,d));
assert.ok(!feeValid({...a,number:"112"},d));
assert.ok(!feeValid(a,{...d,hits:d.hits.slice(1)}));
assert.ok(!feeValid(a,{...d,marks:d.marks.slice(1)}));
assert.ok(!feeValid(a,{...d,file:"Другой том.pdf"}));
d.calc.rows[0].name="<img onerror=alert()>";
const markup=feePanel(d);
assert.ok(!markup.includes("<img onerror")&&markup.includes("&lt;img"));
for(const token of ["PDF 3 · лист 11","PDF 4 · лист 12","2019 г.","2021 г.","3,01","3,02","Отличие"])
  assert.ok(markup.includes(token),token);
let opened,resolve,payload,els={};
const P="тест",answerCurrent=obj=>obj===a;
const api=(k,body)=>{assert.equal(k,"source_review");payload=body;return new Promise(done=>{resolve=done})};
const document={body:{appendChild(){}},createElement(){
  return opened={setAttribute(){},querySelector(id){return els[id]??={}},showModal(){this.open=true},
    close(){this.open=false},remove(){this.removed=true}}
}};
(async()=>{
 let pending=inspectFee(a);
 assert.deepEqual(payload,{action:"fee",project:P,number:"173.4",revision:"v"});
 els["#feeClose"].onclick();
 resolve(d);await pending;
 assert.ok(opened.removed&&!els["#feeBody"].innerHTML);
 pending=inspectFee(a);a.revision="другая";resolve(d);await pending;
 assert.ok(opened.removed&&!els["#feeBody"].innerHTML);
})().catch(err=>{console.error(err);process.exitCode=1});
""", "utf-8")
    proc = subprocess.run([node, str(f)], capture_output=True, timeout=20)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
