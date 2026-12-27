"""Проверка действий в диалоге по коду настоящей страницы."""
import runpy
from pathlib import Path

_run = runpy.run_path(str(Path(__file__).with_name("test_v075_noise_ui.py")))["_run"]

_INIT = r"""
const saved=[], events=[];
const data={stamp:"abc",targets:["6.1"],review:["6.1","6.2"],
 items:["6.1","6.2","6.3","6.4"].map(volume=>({volume,file:"<том>"+volume,eligible:volume!=="6.4",reason:volume==="6.4"?"Дубль":""}))};
api=async (name,b)=>{assert.equal(name,"destination");if(b.action==="inspect")return data;
  assert.equal(b.action,"apply");saved.push(b);return {number:31,status:"draft"};};
toast=s=>events.push(s);
invalidateIssue=()=>events.push("issue");
clearAnswerPreview=()=>events.push("preview");
renderAnswers=async n=>events.push(String(n));
const put=(id,v)=>{child(id).checked=v;child(id).onchange();};
const note=v=>{child("routeNote").value=v;child("routeNote").oninput();};
"""


def test_choose_separate_review_and_edit_and_reset_outputs(tmp_path):
    _run(tmp_path, _INIT + r"""
assert.ok(!routeCard({...card,no_change:true}).includes("routeOpen"));
assert.ok(!routeCard({...card,status:"rejected"}).includes("routeOpen"));
await chooseVolumes(card);
assert.ok(sheet.open && child("routeApply").disabled);
assert.ok(!child("routeBasis").hidden);
await click("routeBasis");
assert.ok(child("route0_0").checked && child("route0_0").disabled && child("route1_0").checked);
assert.ok(child("route0_1").checked && !child("route1_1").checked);
assert.ok(child("route0_3").disabled && child("route1_3").disabled);
assert.ok(!child("routeForm").innerHTML.includes("<том>") && child("routeForm").innerHTML.includes("Дубль"));
put("route1_0",false);
note("  По титулу  ");
assert.ok(child("routeBasis").hidden);
assert.ok(child("routeApply").disabled && !child("route0_0").disabled);
put("route1_2",true);
assert.ok(child("route0_2").checked && child("route0_2").disabled);
note("    ");assert.ok(child("routeApply").disabled);
note("  По титулу  ");
allowClose=false;await click("routeClose");await click("routeApply");
assert.ok(sheet.open && !saved.length);
allowClose=true;await click("routeApply");
assert.deepEqual(saved,[{project:P,number:"31",revision:"r31",action:"apply",stamp:"abc",
  targets:["6.3"],review:["6.1","6.2","6.3"],note:"По титулу"}]);
assert.ok(!sheet.open);
assert.deepEqual(events.slice(0,3),["issue","preview","31"]);
""")


def test_failed_apply_keeps_note_and_new_project_cannot_reuse_it(tmp_path):
    _run(tmp_path, _INIT + r"""
await chooseVolumes(card);note("Сохранить основание");
api=async()=>{throw new Error("Сменился файл");};
await click("routeApply");
assert.equal(child("routeError").textContent,"Сменился файл");
assert.equal(child("routeNote").value,"Сохранить основание");
assert.ok(sheet.open && !child("routeClose").disabled);
api=async()=>saved.push("wrong");
P="Другой проект";await click("routeApply");
assert.equal(saved.length,0);
await click("routeClose");
assert.ok(!sheet.open);
""")


def test_late_catalog_closes_without_assigning_new_project(tmp_path):
    _run(tmp_path, _INIT + r"""
const late=deferred();api=()=>late.promise;
const waiting=chooseVolumes(card);
P="Второй проект";late.resolve(data);await waiting;
assert.ok(!sheet.open && !child("routeNote"));
""")
