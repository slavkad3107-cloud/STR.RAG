"""Проверка окна сверки шума на JavaScript страницы. Настоящие PDF и сеть не нужны."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "app" / "gui" / "index.html"
_STUBS = r"""
const assert = require("node:assert/strict");
const els = {}, log = [], copied = [], onWindow = new Set();
const child = id=>els[id];
let sheet, allowClose=true;
class Element {
  constructor(tag){
    this.tag=tag;this.children=[];this.style={};this.hidden=false;this.disabled=false;
    this.isConnected=true;this.value="";this._html=this._text="";this.classList=new Set();
    this.classList.remove=k=>this.classList.delete(k);
  }
  set innerHTML(html){
    this.replaceChildren();
    this._html=html;
    for(const [all,tag,id] of html.matchAll(/<(\w+)\b[^>]*\bid="([^"]+)"[^>]*>/g)){
      const el=els[id]=new Element(tag);
      el.hidden=/\bhidden\b/.test(all);el.disabled=/\bdisabled\b/.test(all);
      if(id.startsWith("noiseRow")||id.startsWith("noiseTotal")||id.startsWith("wasteParagraph")){
        el.row=new Element("tr");el.row.cells=[{textContent:id}];
      }
      this.appendChild(el);
    }
  }
  get innerHTML(){return this._html;}
  set textContent(s){this.replaceChildren();this._text=s;}
  get textContent(){return this._text;}
  setAttribute(name,value){this[name]=value;}
  appendChild(el){el.parent=this;this.children.push(el);}
  replaceChildren(...children){
    for(const c of [...this.children]) c.remove();
    this._html=this._text="";
    for(const c of children) this.appendChild(c);
  }
  remove(){
    this.isConnected=false;
    if(this.parent)this.parent.children=this.parent.children.filter(c=>c!==this);
    for(const c of [...this.children])c.remove();
  }
  querySelector(q){const el=child(q.slice(1));return el?.isConnected?el:null;}
  closest(tag){return tag==="tr"?this.row:null;}
  showModal(){this.open=true;}
  close(){this.open=false;this.onclose?.();}
  focus(){} select(){this.selected=true;} scrollIntoView(){}
}
globalThis.document = {
  body:new Element("body"), createElement:tag=>tag==="dialog"?(sheet=new Element(tag)):new Element(tag),
  getElementById:child, querySelectorAll:()=>[], querySelector:()=>null, addEventListener(){}
};
globalThis.window=globalThis;
window.addEventListener=(type,fn)=>onWindow.add(fn);
window.removeEventListener=(type,fn)=>onWindow.delete(fn);
globalThis.localStorage={getItem:()=>null,setItem(){}};
globalThis.confirm=()=>allowClose;
globalThis.setInterval=()=>0;
Object.defineProperty(globalThis,"navigator",{value:{clipboard:{writeText:async text=>copied.push(text)}}});
function deferred(){
  let resolve;
  const promise=new Promise(r=>resolve=r);
  return {resolve,promise};
}
const tick=()=>new Promise(r=>setImmediate(r));
const sha="a".repeat(64), filename="Участок 1/Том 6.2.pdf";
const image="data:image/png;base64,AA==";
const card={number:"31",revision:"r31",sources:[{file:filename,loc:"PDF 61",snippet:"Проверка"}]};
card.found_sources=card.sources;
const boxes=y=>[[10,y,40,y+20],[40,y,140,y+20],[140,y,190,y+20]];
const table={
  number:"3.33",heading:"Совместная работа",start:61,end:62,
  rows:[{ordinal:"",name:"Совместная работа",value:"",page:61,cell_boxes:boxes(20)},
        {ordinal:"1",name:"Кран <основной> & тягач",value:"46,0",page:61,cell_boxes:boxes(60)},
        {ordinal:"2",name:"Автомобиль",value:"46,0",page:62,cell_boxes:boxes(40)}],
  total:"49",total_page:62,total_boxes:boxes(80),page_sizes:{61:[200,300],62:[200,400]},
  issues:[],warnings:["Уточнить состав и режим работы."],status:"match",calculated:"49,01",interval:"48,960 … 49,061"
};
const pdf=(page=61,extra={})=>({file:filename,sha256:sha,page,pages:68,origin:"Копия",image,...extra});
const reportData=(tables=[table],extra={})=>({...pdf(),tables,...extra});
const review={page:61,verified:true,history:[],options:[]};
let fetchPage=q=>pdf(+q.page), fetchReview=()=>review, fetchNoise=()=>reportData();
globalThis.fetch=async (url,opt={})=>{
  const u=new URL(url,"https://invalid.example"),name=u.pathname.split("/").pop();
  const q=typeof opt.body==="string"?JSON.parse(opt.body):Object.fromEntries(u.searchParams);
  log.push({name,q,body:opt.body});
  assert.ok(["source_review","source_page"].includes(name));
  return {json:async()=>name==="source_review"?fetchReview(q):q.check?fetchNoise(q,opt.body):fetchPage(q,opt.body)};
};
const canvas=()=>child("sourceImage").children[0];
const marker=()=>canvas()?.children.find(c=>c.className==="sourceMarker");
const message=()=>child("sourceMessage").textContent;
const result=()=>child("noiseResult");
const click=async id=>{const el=child(id);assert.ok(el?.isConnected&&!el.disabled,id);await el.onclick();await tick();};
async function openSource(found=false){await inspectSource(card,0,found);await tick();}
async function pickFile(file){
  const input=child("sourceInput");input.files=[file];input.value="имя";
  input.onchange({target:input});await tick();assert.equal(input.value,"");
}
"""
_INIT = """
P="Объект А";window._ans=[card];window._ansSel=0;window._ansFor=P;window._ansEpoch=1;
"""


def _run(tmp_path, check):
    node = shutil.which("node")
    if not node:
        pytest.skip("Для проверки JavaScript нужен Node.js")
    script = re.search(r"<script>\s*(.*?)\s*</script>", PAGE.read_text(encoding="utf-8"), re.S)[1]
    f = tmp_path / "page.js"
    f.write_text(_STUBS + "\n" + script.removesuffix("boot();") + "\n(async()=>{\n" + _INIT + check +
                 '\nconsole.log("done");})().catch(e=>{console.error(e);process.exitCode=1;});', "utf-8")
    result = subprocess.run([node, str(f)], capture_output=True, timeout=30)
    assert result.returncode == 0 and result.stdout.strip().endswith(b"done"), result.stderr.decode("utf-8", "replace")


def test_continuation_highlights_the_right_page_and_copies_only_the_request(tmp_path):
    _run(tmp_path, """
await openSource(true);
assert.equal(canvas().children[0].alt,filename+" · страница PDF 61");
await click("noiseCheck");
const req=log.at(-1).q;
assert.deepEqual(req,{project:P,number:"31",revision:"r31",ordinal:"0",pool:"found",page:"61",check:"noise",shown_sha:sha});
assert.ok(result().innerHTML.includes("3.33") && result().innerHTML.includes("61–62"));
assert.ok(result().innerHTML.includes("49,01") && result().innerHTML.includes(table.interval));
assert.ok(result().innerHTML.includes("Кран &lt;основной&gt; &amp; тягач"));
assert.ok(result().innerHTML.includes(table.warnings[0]));
await click("noiseRow0_1");
assert.equal(marker().style.top,"20%");
assert.equal(marker().style.width,"90%");
const first=marker();
await click("noiseRow0_2");
assert.ok(!first.isConnected);
assert.equal(child("sourceNumber").value,62);
assert.equal(marker().style.top,"10%");
assert.ok(!child("noiseRow0_1").row.classList.has("marked"));
assert.ok(child("noiseRow0_2").row.classList.has("marked"));
await click("noiseTotal0");
assert.equal(marker().style.top,"20%");
await click("sourceZoom");
assert.equal(canvas().style.width,"185%");
assert.equal(marker().style.top,"20%");
await click("noiseCopy");
assert.equal(copied.length,1);
assert.ok(copied[0].includes(filename) && copied[0].includes("61–62") && copied[0].includes("49,01"));
assert.ok(copied[0].includes(table.warnings[0]));
assert.ok(log.every(e=>e.name==="source_page"||e.q.action==="inspect_found"));
await click("noiseRow0_0");
assert.equal(child("sourceNumber").value,61);
assert.equal(marker().style.left,"5%");
""")


def test_pending_noise_cannot_replace_next_page_or_reopen_after_back(tmp_path):
    _run(tmp_path, """
await openSource();
const late=deferred();
fetchNoise=()=>late.promise;
const first=child("noiseCheck").onclick();
assert.ok(child("noiseCheck").disabled);
await click("sourceNext");
late.resolve(reportData());await first;
assert.equal(+child("sourceNumber").value,62);
assert.ok(!child("noiseCheck").disabled && child("noisePanel").hidden && !result().innerHTML);
await click("sourcePrev");
const old=deferred();
fetchNoise=()=>old.promise;
const checking=child("noiseCheck").onclick();
await click("noiseBack");
assert.ok(!child("sourceEvidence").hidden && child("noisePanel").hidden);
fetchNoise=()=>reportData([]);
await click("noiseCheck");
const empty=result().innerHTML;
assert.match(empty,/продолжение/i);
old.resolve(reportData());await checking;
assert.equal(result().innerHTML,empty);
""")


@pytest.mark.parametrize("event", [
    'window._ans=[{...card,number:"32"}]',
    'P="Объект Б"',
    'await click("sourceClose")',
])
def test_late_result_after_card_project_or_dialog_change(tmp_path, event):
    _run(tmp_path, """
await openSource();
const late=deferred();fetchNoise=()=>late.promise;
const task=child("noiseCheck").onclick(), panel=result();
""" + event + """
late.resolve(reportData());await task;
assert.ok(!panel.innerHTML && !marker());
assert.equal(log.filter(e=>e.q.check).length,1);
assert.deepEqual(copied,[]);
""")


def test_failed_download_or_render_cannot_keep_old_highlight(tmp_path):
    _run(tmp_path, """
await openSource();
const oldImage=canvas().children[0];
await click("noiseCheck");await click("noiseRow0_1");
assert.ok(marker());
await click("noiseBack");
assert.ok(!marker() && !child("sourceEvidence").hidden);
assert.doesNotMatch(message(),/Рамкой отмечена/);
await click("sourceNext");
oldImage.onerror();
assert.ok(!child("noiseCheck").disabled);
const inFlight=deferred();fetchNoise=()=>inFlight.promise;
const pending=child("noiseCheck").onclick();
canvas().children[0].onerror();
inFlight.resolve(reportData([table],{page:62}));await pending;
assert.ok(child("noiseCheck").disabled && child("noisePanel").hidden && !marker());
assert.match(message(),/не удалось/i);
""")


def test_chosen_pdf_is_used_for_check_and_continuation_until_exit(tmp_path):
    _run(tmp_path, """
const chosen=new Blob(["%PDF-учебный"]), wrong=new Blob(["%PDF-другая редакция"]);
fetchPage=(q,content)=>content===chosen?pdf(+q.page):content===wrong?{error:"Иная редакция"}:
  {missing:true,reason:"Нужен оригинал"};
await openSource();
assert.ok(!child("sourcePick").hidden && child("noiseCheck").disabled);
const count=log.length;
await pickFile({size:0});await pickFile({size:256*1024*1024+1});
assert.equal(log.length,count);
await pickFile(wrong);
assert.ok(!canvas() && child("noiseCheck").disabled);
assert.match(message(),/Иная редакция/);
await pickFile(chosen);
assert.ok(canvas() && child("sourcePick").hidden);
await click("noiseCheck");await click("noiseTotal0");
assert.ok(log.slice(-3).every(req=>req.body===chosen));
assert.equal(log.at(-2).q.shown_sha,sha);
assert.equal(log.at(-1).q.page,"62");
await click("sourceClose");
assert.ok(!sheet.open);
await openSource();
assert.equal(log.at(-1).body.size,0);
assert.ok(!child("sourcePick").hidden && child("noiseCheck").disabled);
""")


def test_late_page_does_not_replace_manual_navigation(tmp_path):
    _run(tmp_path, """
await openSource();await click("noiseCheck");
const delayed=deferred();
fetchPage=q=>q.page==="62"?delayed.promise:pdf(+q.page);
await click("noiseRow0_2");
assert.ok(child("noiseCheck").disabled && !canvas());
child("sourceNumber").value=63;
await click("sourceGo");
delayed.resolve(pdf(62));await tick();
assert.equal(+child("sourceNumber").value,63);
assert.ok(canvas().children[0].alt.endsWith("63"));
assert.ok(!marker() && child("noisePanel").hidden && !child("noiseCheck").disabled);
""")


@pytest.mark.parametrize("change", ['{file:"Иной.pdf"}', '{pages:65}', '{sha256:"b".repeat(64)}'])
def test_redirected_page_cannot_highlight_another_edition(tmp_path, change):
    _run(tmp_path, """
await openSource();await click("noiseCheck");
fetchPage=q=>pdf(+q.page,""" + change + """);
await click("noiseRow0_2");
assert.ok(!marker() && child("noisePanel").hidden && child("noiseCheck").disabled);
assert.match(message(),/редакци|страниц|подтвердить документ/i);
""")


@pytest.mark.parametrize("change", [
    '{file:"Иной.pdf"}', '{pages:71}', '{page:62}', '{sha256:"f".repeat(64)}',
    '{missing:true}', '{error:"Превышено время разбора"}',
])
def test_noise_must_match_the_visible_original(tmp_path, change):
    _run(tmp_path, """
await openSource();
fetchNoise=()=>reportData([table],""" + change + """);
await click("noiseCheck");
assert.ok(result().textContent && !result().innerHTML && !marker());
assert.ok(!child("noiseCheck").disabled);
fetchNoise=()=>reportData();await click("noiseCheck");
assert.ok(result().innerHTML.includes("3.33"));
""")


def test_input_validation_and_partial_results_keep_the_original(tmp_path):
    _run(tmp_path, """
await openSource();
const initial=log.length;
child("sourceNumber").value=62;
await click("noiseCheck");
assert.equal(log.length,initial);
assert.match(message(),/страниц/i);
child("sourceNumber").value=0;
await click("sourceGo");
assert.equal(log.length,initial);
assert.equal(+child("sourceNumber").value,61);
fetchNoise=()=>reportData([{...table,issues:["Пустая ячейка <проверить>"],status:"unavailable",
  rows:[{...table.rows[1],value:""}],total:"",total_page:null,total_boxes:[],calculated:"",interval:"",warnings:[]}]);
await click("noiseCheck");
assert.match(result().innerHTML,/Расчёт недоступен/);
assert.match(result().innerHTML,/Пустая ячейка &lt;проверить&gt;/);
assert.doesNotMatch(result().innerHTML,/Сумма сходится|49,01/);
assert.ok(!child("noiseTotal0"));
navigator.clipboard.writeText=async()=>{throw Error("Нет доступа");};
await click("noiseCopy");
assert.ok(child("noiseText").selected && child("noiseNotice").textContent.includes("Ctrl+C"));
""")


def test_exit_preserves_manual_note_and_does_not_change_source(tmp_path):
    _run(tmp_path, """
fetchReview=()=>({...review,options:[{key:"one",page:61,kind:"Строка",loc:"PDF 61",snippet:"Выдержка"}]});
const initial=onWindow.size;
await openSource();
child("place0").onchange();
child("sourceNote").value="Нужна сверка по тому";child("sourceNote").oninput();
await click("noiseCheck");await click("noiseRow0_1");
allowClose=false;await click("sourceClose");
assert.ok(sheet.open);
await click("noiseBack");
assert.equal(child("sourceNote").value,"Нужна сверка по тому");
assert.ok(!child("sourceApply").disabled);
allowClose=true;sheet.oncancel({preventDefault(){}});
assert.ok(!sheet.open && onWindow.size===initial);
assert.ok(log.every(e=>e.name==="source_page"||e.q.action==="inspect"));
""")


@pytest.mark.parametrize("bad", [
    "null",
    '[{...table,rows:[],total:"",calculated:"",warnings:[],status:"match"}]',
    '[{...table,start:62}]',
    '[{...table,rows:[{...table.rows[1],page:60}],page_sizes:{60:[200,300]}}]',
    '[{...table,total_page:63}]',
    '[{...table,issues:["Пропуск строки"]}]',
])
def test_bad_result_never_claims_a_match_or_links_to_an_unrelated_page(tmp_path, bad):
    _run(tmp_path, """
fetchNoise=()=>reportData(""" + bad + """);
await openSource();await click("noiseCheck");
assert.ok(result().textContent && !result().innerHTML);
assert.doesNotMatch(result().textContent,/Cannot read|undefined|TypeError|Сумма сходится/);
assert.ok(!child("noiseRow0_0") && !child("noiseCopy"));
assert.equal(+child("sourceNumber").value,61);
assert.ok(canvas() && !marker());
""")


def test_selecting_a_row_resets_unopened_page_and_clears_the_previous_frame(tmp_path):
    _run(tmp_path, """
const row={...table.rows[2],page:61,cell_boxes:boxes(-10)};
fetchNoise=()=>reportData([{...table,rows:[table.rows[1],row]}]);
await openSource();await click("noiseCheck");
child("sourceNumber").value=67;
await click("noiseRow0_0");
assert.equal(+child("sourceNumber").value,61);
assert.ok(marker());
await click("noiseRow0_1");
assert.ok(!marker());assert.doesNotMatch(message(),/Рамкой отмечена/);
assert.ok(!child("noiseRow0_0").row.classList.has("marked"));
""")


def test_latest_file_choice_wins_even_when_previous_download_finishes_last(tmp_path):
    _run(tmp_path, """
const wrong=new Blob(["%PDF-1"]),correct=new Blob(["%PDF-2"]),late=deferred();
fetchPage=(q,body)=>body===wrong?late.promise:body===correct?pdf(+q.page):{missing:true,reason:"Нужен оригинал"};
await openSource();
await pickFile(wrong);
await pickFile(correct);
late.resolve({error:"Другая редакция"});await tick();
assert.ok(canvas() && !child("noiseCheck").disabled && child("sourcePick").hidden);
await click("noiseCheck");
assert.equal(log.at(-1).body,correct);
assert.ok(result().innerHTML.includes("3.33"));
""")


def test_different_source_after_close_does_not_inherit_the_first_report(tmp_path):
    _run(tmp_path, """
const other="Участок 2/Том 6.2.pdf", nextHash="b".repeat(64), late=deferred();
await openSource();fetchNoise=()=>late.promise;
const first=child("noiseCheck").onclick();
await click("sourceClose");
const next={...card,number:"32",revision:"r32",sources:[{file:other,loc:"PDF 1"}]};
window._ans=[next];
fetchReview=()=>({...review,page:1});
fetchPage=q=>pdf(+q.page,{file:other,sha256:nextHash,pages:1});
fetchNoise=()=>reportData([],{file:other,sha256:nextHash,page:1,pages:1});
await inspectSource(next,0);await tick();
assert.ok(child("sourcePrev").disabled && child("sourceNext").disabled);
await click("noiseCheck");
const empty=result().innerHTML;
assert.match(empty,/продолжение/i);
late.resolve(reportData());await first;
assert.equal(result().innerHTML,empty);
assert.equal(log.at(-1).q.number,"32");assert.equal(log.at(-1).q.shown_sha,nextHash);
assert.equal(+child("sourceNumber").value,1);
assert.ok(canvas().children[0].alt.includes(other));
""")


def test_two_tables_with_different_results_and_repeated_ordinals(tmp_path):
    _run(tmp_path, """
const left={...table,end:61,rows:[table.rows[1]],total:"49",total_page:61,status:"mismatch",
  calculated:"46,00",interval:"45,950 … 46,050",warnings:["Нужна сверка итога"]};
const right={...table,number:"3.34",status:"uncertain",warnings:["Нужны исходные данные"]};
fetchNoise=()=>reportData([left,right]);
await openSource();await click("noiseCheck");
assert.match(result().innerHTML,/Сумма расходится/);
assert.match(result().innerHTML,/Пограничное округление/);
await click("noiseRow0_0");await click("noiseRow1_2");
assert.ok(!child("noiseRow0_0").row.classList.has("marked"));
assert.ok(child("noiseRow1_2").row.classList.has("marked"));
assert.equal(+child("sourceNumber").value,62);
await click("noiseCopy");
assert.ok(copied[0].includes("3.34") && copied[0].includes(left.warnings[0]) && copied[0].includes(right.warnings[0]));
""")


@pytest.mark.parametrize("change", ['{file:"Участок 2/Том 6.2.pdf"}', '{sha256:""}', '{pages:60}'])
def test_first_page_must_match_source_before_offering_review(tmp_path, change):
    _run(tmp_path, """
fetchPage=q=>pdf(+q.page,""" + change + """);
await openSource();
assert.ok(!canvas() && child("noiseCheck").disabled);
assert.doesNotMatch(message(),/совпала с индексом/i);
assert.ok(!child("sourcePick").hidden);
""")


@pytest.mark.parametrize("bad", ["{}", "[[10,10,40,30],[40,200,140,220],[140,10,190,30]]"])
def test_malformed_or_misaligned_boxes_cannot_highlight_the_wrong_line(tmp_path, bad):
    _run(tmp_path, """
const row={...table.rows[1],cell_boxes:""" + bad + """};
fetchNoise=()=>reportData([{...table,rows:[table.rows[0],row,table.rows[2]]}]);
await openSource();await click("noiseCheck");await click("noiseRow0_1");
assert.ok(!marker() && !child("noiseRow0_1").row.classList.has("marked"));
assert.match(message(),/вручную/i);
await click("noiseRow0_2");
assert.ok(marker());
""")


def test_windows_relative_path_and_source_without_start_page(tmp_path):
    _run(tmp_path, r"""
card.sources[0].file="Участок 1\\Том 6.2.pdf";
fetchReview=()=>({...review,page:null});
await openSource();
assert.ok(child("noiseCheck").disabled && !canvas());
child("sourceNumber").value="61";
child("sourceNumber").onkeydown({key:"Enter",preventDefault(){}});
await tick();await click("noiseCheck");
assert.ok(result().innerHTML.includes("3.33"));
""")


def test_following_rows_can_be_opened_without_affecting_the_sum(tmp_path):
    _run(tmp_path, """
fetchNoise=()=>reportData([{...table,after_total:[
  {ordinal:"4",name:"Разность <проект>",value:"-5",page:62,cell_boxes:boxes(120)}
]}]);
await openSource();await click("noiseCheck");
assert.match(result().innerHTML,/Разность &lt;проект&gt;/);
assert.match(result().innerHTML,/в сумму не входят/);
await click("noiseRow0_3");
assert.equal(+child("sourceNumber").value,62);
assert.equal(marker().style.top,"30%");
assert.match(result().innerHTML,/49,01/);
assert.doesNotMatch(child("noiseText").value,/Разность/);
""")
