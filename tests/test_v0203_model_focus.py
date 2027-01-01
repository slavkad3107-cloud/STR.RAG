"""Проверка поведения формы ИИ между ответом сервера и вводом пользователя."""

from pathlib import Path
import shutil
import subprocess

import pytest

HTML = Path(__file__).resolve().parents[1] / "app" / "gui" / "index.html"


def script(start, end):
    source = HTML.read_text("utf-8")
    return source[source.index(start) : source.index(end, source.index(start))]


def run(js):
    node = shutil.which("node")
    if not node:
        pytest.skip("Для обработчиков формы нужен Node")
    subprocess.run([node, "-e", js], check=True, timeout=15)


@pytest.mark.parametrize(
    "event",
    [
        "focus",
        "draft",
        "reset",
        "during_reset",
        "old_selection",
        "local_only",
        "allow_paid",
        "changed_provider",
        "untouched",
        "first",
    ],
)
def test_refresh_policy(event):
    run(
        script("let serviceLoad=", "function updateServicePanel(")
        + r"""
const assert = require("node:assert/strict");
const field = {}, other = {}, document = {activeElement: other};
const form = {dataset:{},contains:el=>el===field};
const $ = id=>({aiProv:{value:'ovh'},aiManual:form})[id];
const previous = {local_only:false,allow_paid:false};
const data = {mode:{...previous},providers:[{name:'ovh'}]};
const method = """
        + repr(event)
        + r""";
let reset = false, keep = false;
switch(method){
 case "focus": document.activeElement=field; keep=true; break;
 case "draft": form.dataset.edited="1"; keep=true; break;
 case "reset": reset=true; form.dataset.edited="1"; document.activeElement=field;break;
 case "during_reset": reset=true; serviceEdit++; keep=true; break;
 case "old_selection": form.dataset.stale="1"; keep=true; break;
 case "local_only": data.mode.local_only=true; form.dataset.edited="1";break;
 case "allow_paid": data.mode.allow_paid=true;document.activeElement=field;break;
 case "changed_provider": data.providers=[];form.dataset.edited="1";break;
}
assert.equal(keepModelEditor(method==="first"?null:form,previous,data,reset,0),keep);
"""
    )


def test_refresh_keeps_the_input_attached():
    run(
        script("function updateServicePanel(", "async function renderService(")
        + r"""
const assert = require("node:assert/strict");
let removed=false, updated=false, output=[];
const heading={replaceWith(el){updated=el==="new"}};
const old={remove(){removed=true}};
const card={querySelector(q){assert.equal(q,".msg");return heading}};
const tab={children:[old,card],prepend(...nodes){output=nodes}};
card.parentElement=tab;
const next={querySelector(){return "new"},remove(){layout.children.pop()}};
const layout={children:["status",next],querySelector(){return next}};
const $=id=>({tab6:tab,aiManualCard:card})[id];
updateServicePanel(layout,true);
assert(removed && updated);assert.deepEqual(output,["status"]);
let complete=false;
tab.replaceChildren=()=>{complete=true};
updateServicePanel(layout,false);
assert(complete);
"""
    )


def test_blur_must_not_approve_a_stale_choice():
    run(
        script("let serviceLoad=", "function keepModelEditor(")
        + r"""
const assert=require("node:assert/strict");
const fields={aiManual:{dataset:{stale:"1"}},aiDraft:{},aiResetChoice:{}};
const $=id=>fields[id];
const target={id:"aiModelTxt"};
serviceChanged({type:"change",target});
assert.equal(fields.aiManual.dataset.stale,"1");
serviceChanged({type:"input",target:{id:"aiSingle"}});
assert.equal(fields.aiManual.dataset.stale,"1");
serviceChanged({type:"input",target});
assert(!fields.aiManual.dataset.stale && fields.aiResetChoice.hidden);
"""
    )


@pytest.mark.parametrize("interrupted", [False, True])
def test_late_automatic_selection_cannot_clear_a_new_draft(interrupted):
    run(
        script("async function aiAuto()", "async function aiSet()")
        + r"""
const assert=require("node:assert/strict");
let serviceEdit=4,serviceBusy=false,reset, META;
const window={_ai:{mode:{},selection_revision:"first"}};
const renderService=value=>{reset=value};
function toast() {}
function err(e){throw e}
async function refreshHeader(){}
async function api(){return {provider:"local",model:"test"}}
const action=aiAuto();
const edit="""
        + str(interrupted).lower()
        + r""";
if(edit)serviceEdit++;
action.then(()=>assert.equal(reset,!edit)).catch(e=>{console.error(e);process.exitCode=1});
"""
    )


@pytest.mark.parametrize("new_input", [False, True])
def test_reset_survives_navigation_but_not_new_input(new_input):
    run(
        script("let serviceLoad=", "function keepModelEditor(")
        + r"""
const assert=require("node:assert/strict");
serviceEdit=4;
resetRequestedAt=serviceEdit;
serviceLoad++;
serviceLoad++;
const edited="""
        + str(new_input).lower()
        + r""";
if(edited)serviceEdit++;
assert.equal(takeModelReset(),!edited);
assert.equal(takeModelReset(),false);
"""
    )


@pytest.mark.parametrize("event", ["own", "new", "other"])
def test_manual_receipt_does_not_replace_a_newer_selection(event):
    run(
        script("async function aiSet()", "async function pollStartup()")
        + r"""
const assert=require("node:assert/strict");
let serviceBusy=false, META;
const window={_ai:{mode:{},selection_revision:"before"}};
const fields={aiManual:{dataset:{edited:"1"},querySelectorAll:()=>[]},
              aiAutoPick:{},privacy:{},aiModelTxt:{value:"local"},aiPin:{},aiProv:{},aiSingle:{}};
const $=id=>fields[id];
function toast() {}
function err(e){throw e}
function renderService(){}
async function refreshHeader(){}
async function api(url,body){
  if(url==="ai_select"){
    assert.equal(body.expected_selection,"before");
    return {provider:"local",model:"local",selection_revision:"mine"};
  }
}
const event="""
        + repr(event)
        + r""";
const result=aiSet();
if(event==="new")window._ai={mode:{},selection_revision:"changed"};
if(event==="other")window._ai.selection_revision="changed";
result.then(()=>{
  assert.equal(window._ai.selection_revision,event==="own"?"mine":"changed");
  assert(!serviceBusy);
}).catch(e=>{console.error(e);process.exitCode=1});
"""
    )


def test_restore_only_controls_in_unchanged_mode():
    run(
        script("function serviceControlToRestore(", "async function renderService(")
        + r"""
const assert=require("node:assert/strict");
const document={activeElement:{id:""}};
const mode={local_only:false,allow_paid:false};
for(const id of ["privacy","aiAutoPick","aiProbeBtn","aiAutoBtn"]){
  document.activeElement.id=id;
  assert.equal(serviceControlToRestore(mode,mode),id);
  assert.equal(serviceControlToRestore(mode,{...mode,local_only:true}),null);
  assert.equal(serviceControlToRestore(mode,{...mode,allow_paid:true}),null);
}
for(const id of ["","aiModelTxt","aiPin","aiSingle","outside"]){
  document.activeElement.id=id;
  assert.equal(serviceControlToRestore(mode,mode),null);
}
"""
    )
