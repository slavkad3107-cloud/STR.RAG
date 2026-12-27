"""Код окна выбора редакций с той же страницы, которую открывает рабочий ярлык."""
import runpy
from pathlib import Path

_run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]

_FORM = r"""
Element.prototype.insertAdjacentHTML=function(pos,s){
  assert.equal(pos,"beforeend");
  const box=new Element("div");box.innerHTML=s;this.appendChild(box);this.added=s;
};
const first={file:"ПОС файл 1.pdf",cover:"<2024>",answers:[],chunks:10};
const other={file:"ПОС файл 2.pdf",cover:"2022",answers:["27","50"],chunks:11};
const groups=[{key:"POS::1",base:"Том 5.1",section:"POS",versions:[first,other],multi:true}];
const stats={available:true,stamp:"rev",registry:"empty",groups,notices:["нет копии"],errors:[],
  files:2,verified:2,conflicts:1,originals:0,chunks:21};
const calls=[];
api=async (name,b)=>{
  assert.equal(name,"version_recovery");
  if(b.action==="inspect")return stats;
  calls.push(b);
  return {ok:true,files:2,groups:1,inactive:[other.file],affected:other.answers,backup:"backup"};
};
invalidateIssue=()=>{};clearAnswerPreview=()=>{};loadVersions=async()=>{};
const write=()=>{
  const text=child("editionNote"),ok=child("editionConfirm");
  text.value="  Сверка титулов  ";text.oninput();ok.checked=true;ok.onchange();
};
"""


def test_requires_explicit_choice_separate_consent_and_note(tmp_path):
    _run(tmp_path, _FORM + r"""
await reviewVersions();
assert.ok(sheet.open && child("editionSave").disabled);
assert.ok(!child("edition0_0").checked&&!child("edition0_1").checked);
assert.ok(child("editionBody").added.includes("&lt;2024&gt;"));
write();assert.ok(child("editionSave").disabled);
child("edition0_0").checked=true;child("edition0_0").onchange();
assert.ok(!child("editionConfirm").checked && child("editionSave").disabled);
assert.ok(child("editionImpact").textContent.includes("№27, №50"));
write();await click("editionSave");
assert.deepEqual(calls,[{project:P,action:"apply",stamp:"rev",selections:{"POS::1":first.file},
  note:"Сверка титулов",confirm:true}]);
assert.ok(child("editionBody").innerHTML.includes("№27, №50") && child("editionSave").hidden);
await click("editionCancel");assert.ok(!sheet.open);
""")


def test_refuse_replacing_valid_registry(tmp_path):
    _run(tmp_path, _FORM + r"""
Object.assign(stats,{available:false,registry:"filled",reason:"Существует",errors:["не совпал текст"]});
await reviewVersions();
assert.equal(child("editionStatus").textContent,"Существует");
assert.ok(!child("editionNote") && child("editionSave").disabled);
assert.ok(child("editionBody").innerHTML.includes("не совпал текст"));
await click("editionCancel");assert.ok(!sheet.open && !calls.length);
""")


def test_change_project_while_loading(tmp_path):
    _run(tmp_path, _FORM + r"""
const late=deferred();api=()=>late.promise;
const waiting=reviewVersions();P="Иной проект";late.resolve(stats);await waiting;
assert.ok(!sheet.open && !child("editionNote"));
""")


def test_can_keep_independent_files_and_cancel_dirty_form(tmp_path):
    _run(tmp_path, _FORM + r"""
await reviewVersions();
child("edition0_all").checked=true;child("edition0_all").onchange();
write();allowClose=false;await click("editionCancel");
assert.ok(sheet.open);
await click("editionSave");
assert.deepEqual(calls[0].selections,{"POS::1":{separate:true}});
""")


def test_refuse_blind_resubmit_after_stale_result(tmp_path):
    _run(tmp_path, _FORM + r"""
await reviewVersions();
child("edition0_1").checked=true;child("edition0_1").onchange();write();
api=async()=>{throw new Error("Состав изменился");};
await click("editionSave");
assert.equal(child("editionError").textContent,"Состав изменился");
assert.ok(child("editionSave").disabled&&!child("editionCancel").disabled);
await click("editionCancel");assert.ok(!sheet.open);
""")
