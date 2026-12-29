"""Повторный поиск. Настоящие обработчики страницы и управляемые ответы API без браузера."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

PAGE = Path(__file__).resolve().parents[1] / "app" / "gui" / "index.html"
_STUBS = r"""
const assert = require("node:assert/strict");
const elements = {}, requests = [], tabs = [], notices = [];
function element(id) {
  return elements[id] ||= {id, dataset:{}, innerHTML:"", textContent:"", value:"",
    querySelector:element, querySelectorAll:()=>[], setAttribute(){}, addEventListener(){},
    appendChild(){}, remove(){}, showModal(){this.open=true}, close(){this.open=false;this.onclose?.()}};
}
globalThis.document = {getElementById:element, createElement:element, body:element("body"),
  querySelectorAll:()=>[], querySelector:()=>null, addEventListener(){}};
globalThis.window=globalThis;
globalThis.setInterval=()=>0;
globalThis.localStorage={getItem:()=>null,setItem(){}};
function deferred() {
  let resolve;
  const promise=new Promise(r=>resolve=r);
  return {resolve,promise};
}
const replies = {};
globalThis.fetch = async (url,opt={})=>{
  const u=new URL(url,"https://invalid.example"), name=u.pathname.split("/").pop();
  const data=typeof opt.body==="string"?JSON.parse(opt.body):Object.fromEntries(u.searchParams);
  requests.push({name,data});
  assert.ok(replies[name],"Неожиданный вызов API: "+name);
  return {json:async()=>replies[name](data)};
};
const inspect={number:"31",remark:"Уточнить исходные данные",files:["Документ"],current:{},option:{},revision:"rev"};
const item={number:"31",remark:"Вопрос",loaded:["Документ"],attachments:[],proposal:{job:"job1",state:"ready"}};
const radio={dataset:{vgroup:"Том 6.2",vfile:"Том 6.2 ред.2.pdf"}};
const versions={groups:[{multi:true,key:"Том 6.2",versions:[{file:radio.dataset.vfile}]}]};
element("verBox").querySelectorAll=()=>[radio];
"""
_INIT = r"""
P="А"; window._ansEpoch=1;
let dirty=false;
answerCanLeave=()=>!dirty;
showTab=n=>tabs.push(n);
toast=t=>notices.push(t);
const save=deferred();
replies.reask=r=>r.action==="inspect"?inspect:save.promise;
const dlg=element("dialog"), closeButton=element("[data-close]"), keep=element("[data-keep]"),
      choose=element("[data-choose]");
"""


def _run(tmp_path, check):
    node = shutil.which("node")
    if not node:
        pytest.skip("Для проверки обработчиков страницы нужен Node.js")
    script = re.search(r"<script>\s*(.*?)\s*</script>", PAGE.read_text(encoding="utf-8"), re.S)[1]
    # Загрузка всей программы с настоящими запросами не нужна. Функции api и apiRaw остаются.
    script = script.removesuffix("boot();")
    f = tmp_path / "page.js"
    f.write_text(_STUBS + "\n" + script + "\n(async()=>{\n" + _INIT + check +
                 '\nconsole.log("done");})().catch(e=>{console.error(e);process.exitCode=1;});', "utf-8")
    result = subprocess.run([node, str(f)], capture_output=True, timeout=30)
    assert result.returncode == 0 and result.stdout.strip().endswith(b"done"), result.stderr.decode("utf-8", "replace")


def test_choose_only_once_and_cannot_cancel_while_saving(tmp_path):
    _run(tmp_path, """
await showReask(item,P);
const pending=choose.onclick();
assert.ok(choose.disabled && keep.disabled && closeButton.disabled);
let prevented=false;
dlg.oncancel({preventDefault(){prevented=true}});
keep.onclick(); closeButton.onclick(); await choose.onclick();
assert.ok(prevented && dlg.open);
assert.deepEqual(requests.map(r=>r.data.action),["inspect","choose"]);
assert.deepEqual(requests[1].data,{project:"А",job:"job1",number:"31",action:"choose",revision:"rev"});
save.resolve({status:"draft"}); await pending;
assert.ok(!dlg.open);
assert.deepEqual(tabs,[3]);
assert.equal(window._requestedAnswer,"31");
""")


@pytest.mark.parametrize("change", ["dirty=true", 'P="Б"', 'P="Б";resetAnswerView();P="А"'])
def test_delayed_choice_never_discards_another_card(tmp_path, change):
    _run(tmp_path, """
await showReask(item,P);
const pending=choose.onclick();
""" + change + """
window._ans=[{number:"32"}];window._ansSel=0;
element("tab3").innerHTML="Несохранённая правка №32";
save.resolve({status:"draft"}); await pending;
assert.equal(element("tab3").innerHTML,"Несохранённая правка №32");
assert.equal(window._ans[window._ansSel].number,"32");
assert.deepEqual(tabs,[]);
""")


def test_failed_save_keeps_dialog_available(tmp_path):
    _run(tmp_path, """
await showReask(item,P);
const pending=choose.onclick();
save.resolve({error:"Не записано"}); await pending;
assert.equal(element("[data-error]").textContent,"Не записано");
assert.ok(dlg.open && !choose.disabled && !keep.disabled && !closeButton.disabled);
assert.deepEqual(tabs,[]);
keep.onclick();assert.ok(!dlg.open);
""")


def test_other_project_cannot_receive_late_list_or_next_upload(tmp_path):
    _run(tmp_path, """
const listing=deferred(), upload=deferred(), box=element("missBox");
replies.missing_docs=()=>listing.promise;
const p=loadMissingDocs(); P="Б";
listing.resolve({items:[item]}); await p;
assert.ok(!window._missView && !box.innerHTML);
P="А"; await loadMissingDocs();
assert.equal(window._missView.project,"А");
replies.upload=()=>upload.promise;
const task=upMissing({dataset:{missn:"31"},files:[{name:"Первый"},{name:"Второй"}]},window._missView.seq);
P="Б"; upload.resolve({saved:["Первый"]}); await task;
const sent=requests.filter(r=>r.name==="upload");
assert.equal(sent.length,1);
assert.equal(sent[0].data.project,"А");
assert.equal(sent[0].data.remark,"31");
""")


def test_other_project_cannot_inherit_version_controls(tmp_path):
    _run(tmp_path, """
const old=deferred();
replies.versions=()=>old.promise;
const pending=loadVersions();P="Б";
old.resolve(versions);await pending;
assert.equal(element("verBox").innerHTML,"");
P="А";await loadVersions();
assert.ok(element("verBox").innerHTML.includes(radio.dataset.vfile));
const select=radio.onchange;
P="Б";await select();
resetAnswerView();P="А";await select();
assert.ok(!requests.some(r=>r.name==="version_set"));
const write=deferred();
replies.version_set=()=>write.promise;
await loadVersions();
const task=radio.onchange();P="Б";write.resolve({ok:true});await task;
assert.deepEqual(requests.at(-1),{name:"version_set",data:{project:"А",group:"Том 6.2",file:radio.dataset.vfile}});
assert.deepEqual(notices,[]);
""")


def test_failed_repeat_still_offers_the_chosen_previous_answer(tmp_path):
    _run(tmp_path, """
const previous={dataset:{previous:"0"}},box=element("missBox");
box.querySelectorAll=k=>k==="[data-previous]"?[previous]:[];
replies.missing_docs=()=>({items:[{...item,proposal:{job:"job2",state:"failed"},previous_job:"job1"}]});
await loadMissingDocs();
assert.ok(box.innerHTML.includes("data-previous"));
previous.onclick();
assert.deepEqual(requests.at(-1),{name:"reask",data:{project:"А",job:"job1",number:"31",action:"inspect"}});
""")


def test_delayed_repeat_start_does_not_reload_the_next_project(tmp_path):
    _run(tmp_path, """
const start=deferred(), box=element("missBox");
globalThis.confirm=()=>true;
box.querySelectorAll=k=>k==="[data-repeat]:checked"?[{dataset:{repeat:"1"}}]:[];
replies.missing_docs=()=>({items:[item,{...item,number:"31.2",revision:"revision2"}]});
replies.ai_task=()=>({project:"А",revision:"task1",value:""});
replies.reask=()=>start.promise;
await loadMissingDocs();
const task=reaskLoaded(window._missView.seq);
await new Promise(r=>setImmediate(r));
assert.deepEqual(requests.map(r=>r.name),["missing_docs","ai_task","reask"]);
assert.deepEqual(requests[1].data,{project:"А"});
P="Б";resetAnswerView();
start.resolve({pid:42,marked:1});await task;
assert.deepEqual(requests.map(r=>r.name),["missing_docs","ai_task","reask"]);
assert.deepEqual(requests[2].data,{project:"А",action:"start",numbers:["31.2"],revisions:{"31.2":"revision2"},task_revision:"task1"});
assert.deepEqual(notices,[]);
assert.equal(window._missView,null);
""")


def test_project_switch_while_checking_task_does_not_start_repeat(tmp_path):
    _run(tmp_path, """
const pending=deferred(), box=element("missBox");
globalThis.confirm=()=>true;
box.querySelectorAll=k=>k==="[data-repeat]:checked"?[{dataset:{repeat:"1"}}]:[];
replies.missing_docs=()=>({items:[item,{...item,number:"31.2",revision:"revision2"}]});
replies.ai_task=()=>pending.promise;
await loadMissingDocs();
const task=reaskLoaded(window._missView.seq);
P="Б";resetAnswerView();
pending.resolve({project:"А",revision:"task1",value:""});await task;
assert.deepEqual(requests.map(r=>r.name),["missing_docs","ai_task"]);
assert.deepEqual(notices,[]);
assert.equal(window._missView,null);
""")
