"""Первая вкладка подтверждает загрузку только со сведениями своего проекта."""

import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки вкладки нужен Node")
@pytest.mark.parametrize(
    "case",
    [
        "success",
        "busy",
        "503",
        "twice",
        "permanent",
        "no_ack",
        "resume",
        "other_project",
        "different_mode",
        "stale",
        "hidden",
        "away",
        "late_failure",
        "no_info",
        "no_revision",
        "bad_revision",
        "wrong_type",
        "wrong_files",
        "wrong_remarks",
        "wrong_org",
        "empty_name",
        "empty_profile",
        "changed_tab",
        "review",
        "review_other",
        "review_missing",
        "meta_again",
    ],
)
def test_first_window_waits_for_data(case):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text("utf8")
    forms = html[html.index("function launchInfoLoaded(") : html.index("function showTab(")]
    header = html[html.index("async function refreshHeader(") : html.index("async function switchProject(")]
    script = (
        "const mode="
        + json.dumps(case)
        + ";\n"
        + forms
        + header
        + r"""
const assert=require("node:assert/strict");
const window=globalThis, browser=[], timers=[], notices=[];
const project="demo", review=mode.startsWith("review");
const P=mode==="empty_profile"?"":project;
const META={launch_pending:true,review_project:review?project:"",profile_id:"one",version:"demo",mode:{}};
const info={organization:"",header_revision:"a".repeat(64),object_type:"road",uploads:[],remarks:[]};
let calls=0,active=review?3:0;
const table={isConnected:mode!=="hidden",getClientRects:()=>[1]};
const make=(id)=>({classList:{contains:s=>id==="tab"+active,toggle(){}},querySelector:()=>table});
const $=id=>id==="ansQuery"&&mode==="review_missing"?null:["ansQuery","uploadRows"].includes(id)?table:make(id);
const esc=String,modeName=String,err=()=>{},toast=s=>notices.push(s);
const document={querySelectorAll:()=>[]};
const requestAnimationFrame=f=>browser.push(f);
const setTimeout=(f,delay)=>timers.push(f);
window._tabChoice=1;
window._ansFor=mode==="review_other"?"next":P;
const api=async(name,body)=>{
 if(name==="info")return info;
 assert.equal(name,"window_ready");assert.equal(body.profile_id,"one");
 calls++;
 if(mode==="late_failure"){active=6;throw Error("test");}
 if(mode==="permanent"||mode==="503"&&calls===1||mode==="twice"&&calls<3)throw Error("test");
 return {ok:mode!=="no_ack"};
};
(async()=>{
 const wrong={no_revision:["header_revision",""],bad_revision:["header_revision","not a revision"],
 wrong_type:["object_type",{}],wrong_files:["uploads",{}],wrong_remarks:["remarks",null],wrong_org:["organization",[]]};
 if(mode in wrong)info[wrong[mode][0]]=wrong[mode][1];
 if(mode==="resume"){
    const cache={...info};
    Object.keys(info).forEach(k=>delete info[k]);
    await refreshHeader();
    assert.equal(window._info,null);
    assert.deepEqual(browser,[]);
    Object.assign(info,cache);await refreshHeader();
 }else{
    window._infoProject=mode==="other_project"?"other":P;
    window._info=mode==="no_info"?null:info;
    if(mode==="different_mode")META.review_project="other";
    confirmFirstWindow(active);
 }
 if(mode==="stale")window._tabChoice++;
 if(mode==="changed_tab")active=1;
 if(mode==="away")active=6;
 if(mode==="busy")confirmFirstWindow(active);
 await Promise.all(browser.map(f=>f()));
 while(timers.length){assert.ok(calls<=3);await timers.shift()();}
 if(mode==="meta_again"){
    META.launch_pending=true;
    browser.length=0;confirmFirstWindow(active);
    assert.equal(browser.length,0);
 }
 const rejected=mode in wrong||["no_info","other_project","different_mode","stale","changed_tab","away","hidden","review_other","review_missing"].includes(mode);
 const fail=["permanent","no_ack","late_failure"].includes(mode);
 const expected=rejected?0:{'503':2,twice:3,permanent:3,no_ack:3}[mode]||1;
 assert.equal(calls,expected);
 assert.equal(!!window._launchConfirmed,!rejected&&!fail);
 assert.equal(!!window._launchSending,false);
 assert.equal(notices.length,fail&&mode!=="late_failure"?1:0);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    )
    r = subprocess.run(
        [shutil.which("node"), "-"], input=script, encoding="utf-8", capture_output=True, timeout=15
    )
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки вкладки нужен Node")
@pytest.mark.parametrize(
    "event",
    [
        "retry",
        "refusal",
        "old",
        "hidden",
        "leave",
        "duplicate",
        "different",
        "same",
        "same_fail",
        "twice",
        "wrongtab",
        "none",
        "fail2",
        "success",
    ],
)
def test_tab_changed_before_server_response(event):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text("utf8")
    forms = html[html.index("function launchInfoLoaded(") : html.index("function showTab(")]
    script = (
        "const mode="
        + json.dumps(event)
        + ";\n"
        + forms
        + r"""
const assert=require("node:assert/strict");
const window=globalThis, browser=[], timers=[], notices=[], requests=[];
let P="demo",active=0;
const META={launch_pending:true,review_project:"",profile_id:"one",version:"demo"};
const info={organization:"",header_revision:"1".repeat(64),object_type:"road",uploads:[],remarks:[]};
const target={isConnected:true,getClientRects:()=>[1]};
const $=id=>id==="uploadRows"?target:{classList:{contains:s=>active===0}};
const requestAnimationFrame=f=>browser.push(f);
const setTimeout=(f,delay)=>timers.push(f);
const toast=t=>notices.push(t);
window._tabChoice=1;
window._info=info;window._infoProject=P;
const api=(name,body)=>new Promise((yes,no)=>requests.push({yes,no}));
const open=()=>{confirmFirstWindow(0);return browser.shift()();};
(async()=>{
 const first=open();
 assert.equal(requests.length,1);
 if(!mode.startsWith("same"))window._tabChoice+=2;
 if(mode!=="none")await open();
 if(mode==="duplicate"||mode==="twice")await open();
 if(mode==="twice"){window._tabChoice+=2;await open();}
 if(mode==="hidden")target.isConnected=false;
 if(mode==="leave")active=6;
 if(mode==="old")window._tabChoice++;
 if(mode==="wrongtab")META.review_project="other";
 if(mode==="different")P="other";
 assert.equal(requests.length,1);
 if(mode==="success")requests[0].yes({ok:true});
 else if(mode==="refusal")requests[0].yes({ok:false});
 else requests[0].no(new Error("503"));
 await first;
 if(mode.startsWith("same")){
    assert.equal(requests.length,1);assert.equal(timers.length,1);void timers.shift()();
 }
 const needsRetry=["retry","refusal","duplicate","same","same_fail","twice","fail2"].includes(mode);
 assert.equal(requests.length,needsRetry?2:1,mode);
 if(needsRetry){
   if(mode==="fail2"||mode==="same_fail"){
     requests[1].no(new Error("503"));await new Promise(setImmediate);
     assert.equal(timers.length,1);void timers.shift()();
     assert.equal(requests.length,3);requests[2].yes({ok:true});
   }else requests[1].yes({ok:true});
 }
 await new Promise(setImmediate);
 assert.equal(!!window._launchConfirmed,needsRetry||mode==="success");
 assert.equal(!!window._launchSending,false);
 assert.equal(timers.length,0);assert.equal(notices.length,0);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    )
    r = subprocess.run(
        [shutil.which("node"), "-"], input=script, encoding="utf-8", capture_output=True, timeout=15
    )
    assert r.returncode == 0, r.stderr
