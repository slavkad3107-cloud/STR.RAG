"""Просмотр пары оригиналов принадлежит одной карточке и не меняет текст или решение."""
import json
from pathlib import Path
import runpy

import pytest

run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]

_PAIR = r"""
const pin=()=>click('sourcePin'),compare=()=>click('sourceCompare');
const images=()=>child("pairImages"), status=()=>child("pairMessage").textContent;
const pictures=()=>[0,1].map(i=>child('pairView'+i).children[0].children[0]);
const setup=async()=>{
  await openSource();await pin();
  assert.ok(child('sourceCompare').disabled);
  await click('sourceNext');
  assert.ok(!child('sourceCompare').disabled);
};
const responses=()=>log.filter(e=>e.name==='source_page');
const readOnly=()=>assert.ok(log.every(e=>e.name==='source_page'||['inspect','inspect_found'].includes(e.q.action)));
"""


def test_compare_and_independent_zoom(tmp_path):
    run(tmp_path, _PAIR+"""
await setup();await compare();
assert.deepEqual(responses().map(e=>Number(e.q.page)),[61,62,61,62]);
assert.deepEqual(pictures().map(i=>i.alt.split(' · ').at(-1)),['PDF 61','PDF 62']);
assert.ok(child('pairOrigin1').textContent.includes('PDF 61'));
assert.equal(child('pairOrigin0').textContent,'');
assert.ok(status().includes('Один PDF'));
await click('pairZoom1');
assert.deepEqual(pictures().map(i=>i.parent.style.width),['100%','185%']);
await click('pairZoom0');await click('pairZoom1');
assert.deepEqual(pictures().map(i=>i.parent.style.width),['185%','100%']);
await click('pairBack');
assert.equal(images().children.length,0);assert.ok(!child('sourceNormal').hidden);
assert.equal(Number(child('sourceNumber').value),62);
await click('sourceUnpin');
assert.ok(child('sourceCompare').hidden&&!pairedPages.has(card));
readOnly();
""")


def test_two_hits_same_ordinal_and_different_handles(tmp_path):
    run(tmp_path, _PAIR+"""
const hit1={file:filename,loc:"PDF 61",key:"first"};
const hit2={file:'Другая <подборка>.pdf',loc:"PDF 61",key:"other"};
fetchPage=q=>q.lookup==='other'?pdf(61,{file:hit2.file,sha256:'b'.repeat(64)}):pdf();
await inspectSource(card,11,true,hit1,1);await tick();await pin();await click('sourceClose');
await inspectSource(card,11,true,hit2,2);await tick();await compare();
assert.deepEqual(responses().map(e=>e.q.lookup),['first','other','first','other']);
assert.ok(responses().every(e=>e.q.ordinal==='11'&&e.q.pool==='found'));
assert.ok(!status().includes("Один PDF"));
assert.equal(child("pairTitle1").textContent,hit2.file+' · PDF 61');
assert.ok(!images().innerHTML.includes('<подборка>'));
readOnly();
""")


@pytest.mark.parametrize("i", [0, 1])
@pytest.mark.parametrize("problem", ["sha", "page", "name", "pages", "missing", "key", "empty", "wrong_type", "image"])
def test_failed_check_shows_no_pair(tmp_path, i, problem):
    run(tmp_path, _PAIR+'const side='+str(i)+',issue='+json.dumps(problem)+';'+"""
await setup();
fetchPage=q=>{
 const n=Number(q.page);
 if(n!==61+side)return pdf(n);
 if(issue==='key')return {error:'Срок поиска истёк'};
 const fields={
  sha:{sha256:"c".repeat(64)},page:{page:66},name:{file:'другой.pdf'},pages:{pages:79},
  missing:{missing:true},empty:{image:''},wrong_type:{image:55},image:{image:'data:text/html;base64,QQ=='}
 };
 return pdf(n,fields[issue]);
};
await compare();
assert.ok(status().length&&!status().includes('Повторно сверяю'));
assert.equal(images().children.length,0);
assert.equal(!child('pairPick').hidden,side===0&&issue==='missing');
await click('pairBack');assert.ok(canvas());
readOnly();
""")


@pytest.mark.parametrize("event", ["close", "back", "escape", "revision", "project", "question", "broken"])
@pytest.mark.parametrize("waiting", [61,62])
def test_late_page_does_not_replace_state(tmp_path, event, waiting):
    run(tmp_path, _PAIR+'const event='+json.dumps(event)+',waitFor='+str(waiting)+';'+"""
await setup();
const late=deferred(), main=canvas().children[0];
fetchPage=q=>Number(q.page)===waitFor?late.promise:pdf(Number(q.page));
const req=child("sourceCompare").onclick();await tick();
assert.ok(status().includes('Повторно'));
if(event==='close')await click('sourceClose');
if(event==='back')await click('pairBack');
if(event==='escape')sheet.oncancel({preventDefault(){}});
if(event==='revision')card.revision='other';
if(event==='project')P='Б';
if(event==='question')window._ansSel=2;
if(event==='broken')main.onerror();
late.resolve(pdf(waitFor));await req;
assert.ok(!child("pairView0")?.isConnected&&!child("pairView1")?.isConnected);
if(['back','escape','broken'].includes(event))assert.ok(child('pairPanel').hidden&&sheet.open);
if(event==='broken')assert.ok(message().includes('Не удалось показать PDF')&&child('sourceCompare').disabled);
readOnly();
""")


def test_cancel_restart_and_old_image_error(tmp_path):
    run(tmp_path, _PAIR+"""
await setup();await compare();
const old=pictures()[1];await click('pairBack');await compare();
old.onerror();assert.ok(pictures().length===2&&pictures().every(i=>i.isConnected));
pictures()[0].onerror();assert.equal(images().children.length,0);
assert.ok(status().includes("не отображается"));
await click("pairBack");await compare();assert.ok(pictures().length===2&&pictures().every(i=>i.isConnected));
readOnly();
""")


def test_pin_remembers_location_only_manual_file_is_not_held(tmp_path):
    run(tmp_path, _PAIR+"""
const raw=new Blob(["first"]);
let missing=true;
fetchPage=(q,body)=>+q.page===61&&missing&&!body.size?{missing:true,reason:"Нужен PDF"}:pdf(+q.page);
await openSource(true);assert.ok(child("sourcePin").disabled);
await pickFile(raw);await pin();
const kept=pairedPages.get(card);
assert.ok(!("upload" in kept)&&!("image" in kept)&&!Object.values(kept).includes(raw));
await click('sourceClose');
fetchReview=()=>({...review,page:62});
await openSource();await compare();
assert.ok(!child('pairPick').hidden);
const input=child("pairInput");
input.files=[new Blob([])];await input.onchange({target:input});
assert.ok(status().includes("256 МБ")&&!child("pairPick").hidden);
input.files=[raw];await input.onchange({target:input});
assert.equal(input.value,"");assert.ok(child("pairPick").hidden);
assert.ok(pictures()[0].alt.includes('61')&&pictures()[1].alt.includes('62'));
readOnly();
""")


def test_old_pin_not_visible_on_other_revision_or_card(tmp_path):
    run(tmp_path, _PAIR+"""
await setup();await click('sourceClose');
window._ans[0]={...card};
await inspectSource(window._ans[0],0);await tick();
assert.ok(!child('sourcePin').hidden&&child('sourceCompare').hidden);
await click('sourceClose');window._ans[0]=card;card.revision="r32";
await openSource();assert.ok(!pairedPages.has(card)&&child('sourceCompare').hidden);
readOnly();
""")


def test_verified_and_unverified_addresses(tmp_path):
    run(tmp_path, _PAIR+"""
fetchReview=()=>({...review,verified:false});
await setup();await compare();
for(const id of ['pairOrigin0','pairOrigin1'])assert.ok(child(id).textContent.includes('не подтверждено'));
assert.ok(child('pairOrigin1').textContent.includes('другого листа'));
readOnly();
""")


@pytest.mark.parametrize("event", ["next", "input", "failed", "error", "picker"])
def test_choice_cannot_be_applied_from_a_different_page(tmp_path, event):
    run(tmp_path, _PAIR+'const event='+json.dumps(event)+';'+"""
fetchReview=()=>({...review,options:[{key:'one',page:61,loc:'стр. 61',kind:'Строка'}]});
let confirms=0;globalThis.confirm=()=>{confirms++;return false;};
await openSource();child('place0').onchange();
child('sourceNote').value="Черновик основания";child('sourceNote').oninput();
if(event==='input'){
 child('sourceNumber').value=63;child('sourceNumber').oninput();
}else if(event==="failed"){
 canvas().children[0].onerror();
}else{
 if(event==='error')fetchPage=()=>({error:'Недоступен PDF'});
 await click('sourceNext');
 if(event==='picker')await pickFile(new Blob(["edition"]));
}
assert.ok(child("sourceApply").textContent.includes("Вернуться"));
fetchPage=q=>pdf(+q.page);
await click('sourceApply');assert.equal(confirms,0);
assert.ok(canvas().children[0].alt.endsWith("61"));
assert.equal(child('sourceNote').value,"Черновик основания");
await click('sourceApply');assert.equal(confirms,1);
readOnly();
""")


def test_index_without_file_requires_explicit_warning(tmp_path):
    run(tmp_path, _PAIR+"""
fetchReview=()=>({...review,options:[{key:'one',page:61,loc:'стр. 61',kind:'Строка'}]});
fetchPage=()=>({missing:true,reason:'Оригинал отсутствует'});
await openSource(true);child('place0').onchange();await tick();
child('sourceNote').value="Источник из индекса";child('sourceNote').oninput();
assert.ok(child('sourcePin').disabled&&child('sourceApply').textContent.includes("только текст"));
let msg="";globalThis.confirm=value=>{msg=value;return false;};
await click('sourceApply');
assert.ok(msg.includes("Оригинал PDF не открыт")&&msg.includes("стр. 61"));
readOnly();
""")
