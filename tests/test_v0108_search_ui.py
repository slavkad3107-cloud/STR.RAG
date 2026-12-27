"""Настоящие обработчики окна выбора с локальным управляемым API."""
from test_v074_reask_ui import _run


VIEW = r"""
const rows=[{},{},{}], marks=[{},{},{}], entries=element("[data-results]");
entries.querySelectorAll=key=>key==="[data-row]"?rows:key==="[data-mark]"?marks:[];
const run=element("[data-start]"), clear=element("[data-clear]"), find=element("[data-find]");
find.focus=()=>{};
const items=[{...item,number:"7",revision:"r7",remark:"<script>Опасная строка",proposal:null},
 {...item,revision:"r31"}, {...item,number:"31.2",revision:"r312",proposal:null}];
replies.missing_docs=()=>({items,selection:"current",warnings:[]});
globalThis.confirm=()=>true;
"""


def test_exact_number_and_hidden_selection(tmp_path):
    _run(tmp_path, VIEW + r"""
await openProjectSearch();
assert.equal(run.disabled,true);
assert.ok(!entries.innerHTML.includes("<script>"));
assert.equal(requests[0].data.selection,"1");
find.value="№31";find.oninput();
assert.deepEqual(rows.map(r=>r.hidden),[true,false,true]);
marks[1].checked=true;entries.onchange();
find.value="опасная";find.oninput();
assert.deepEqual(rows.map(r=>r.hidden),[false,true,true]);
assert.ok(element("[data-count]").textContent.includes("№31"));
marks[0].checked=true;entries.onchange();
clear.onclick();
assert.ok(run.disabled);
marks[1].checked=true;entries.onchange();
globalThis.confirm=()=>false;
await run.onclick();
assert.equal(requests.length,1);
globalThis.confirm=()=>true;
const action=run.onclick();
await run.onclick();
assert.equal(requests.length,2);
assert.deepEqual(requests[1].data,{project:"А",action:"start",mode:"project",numbers:["31"],
 revisions:{"31":"r31"},selection:"current"});
assert.ok(run.disabled && closeButton.disabled);
save.resolve({pid:33,marked:1});
await action;
assert.ok(!dlg.open);
""")


def test_dirty_project_change_and_warning(tmp_path):
    _run(tmp_path, VIEW + r"""
dirty=true;
await openProjectSearch();
assert.equal(requests.length,0);
dirty=false;
await openProjectSearch();
marks[1].checked=true;entries.onchange();
const ready=element("[data-ready]");
ready.checked=true;ready.onchange();
assert.deepEqual(rows.map(r=>r.hidden),[true,false,true]);
P="Другой";
await run.onclick();
assert.equal(requests.length,1);
P="А";
save.resolve({error:"Повторите индексацию"});
await run.onclick();
assert.ok(dlg.open && !run.disabled);
assert.equal(element("[data-note]").textContent,"Повторите индексацию");
assert.ok(marks[1].checked);
""")


def test_running_and_late_load(tmp_path):
    _run(tmp_path, VIEW + r"""
replies.missing_docs=()=>({items,selection:"s",running:true});
await openProjectSearch();
marks[0].checked=true;entries.onchange();
assert.ok(run.disabled);
await run.onclick();
assert.equal(requests.length,1);
dlg.close();
const pending=deferred();
replies.missing_docs=()=>pending.promise;
const wait=openProjectSearch();
P="Б";
pending.resolve({items,selection:"late"});
await wait;
assert.ok(!dlg.open);
""")
