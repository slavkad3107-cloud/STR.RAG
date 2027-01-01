"""Даже если ответ пришёл позже перехода между объектами, доступна только текущая выдача."""

from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки окна нужен Node.js")
@pytest.mark.parametrize(
    "event", ["project", "tab", "container", "return", "server", "missing", "open", "single"]
)
def test_export_view(event):
    html = (Path(__file__).parents[1] / "app/gui/index.html").read_text(encoding="utf-8")
    script = html[html.index("function showWorkingSet(") : html.index("/* R-F-07 (итоговая проверка")]
    harness = r"""
const assert=require("node:assert/strict");
const event=process.argv[1], single=event==="single";
let P='Учебный', corrView={}, window={_tabChoice:5}, unlocked=false, pending;
const calls=[], err=()=>{}, answerCanLeave=()=>true, esc=s=>s, busyStart=()=>()=>{unlocked=true};
const formats=['answers_docx','answers_xlsx','changes','gaps','folder'];
const buttons=formats.map(working=>({dataset:{working}}));
const output={contains:b=>buttons.includes(b),querySelectorAll:()=>buttons,querySelector:()=>buttons[0]};
let target=output;
const corrCurrent=(v,p)=>P===p && v===corrView, $=()=>target;
const data={project:P,revision:"abc",count:2,folder:"Файлы",files:Object.fromEntries(formats.slice(0,4).map(k=>[k,k]))};
const api=async(method,body)=>{
  calls.push(body);
  if(body.kind==="working_set_open")return {ok:true};
  return new Promise(resolve=>pending=resolve);
};
(async()=>{
 const task=doExport(single?"changes":"deliverables");
 if(event==='project')P='Второй';
 if(event==='tab')window._tabChoice++;
 if(event==='container')target={};
 if(event==='return')corrView={};
 if(event==='server')data.project='Другой';
 if(event==='missing')delete data.files.changes;
 pending(single?{path:"file.xlsx"}:data);
 await task;
 assert.ok(unlocked);assert.equal(calls.length,1);
 if(single){
   assert.match(output.innerHTML,/file\.xlsx/);
   P='Другой';buttons[0].onclick();
 }else if(event==='open'){
   for(const btn of buttons)await btn.onclick();
   assert.deepEqual(calls.slice(1),formats.map(format=>({project:P,kind:'working_set_open',revision:'abc',format})));
   P='Другой';await buttons[0].onclick();assert.equal(calls.length,6);
 }else{
   assert.equal(output.innerHTML,undefined);assert.equal(target.innerHTML,undefined);
   if(['server','missing'].includes(event))assert.match(output.textContent,/Не выполнено/);
 }
})().catch(e=>{console.error(e);process.exitCode=1});
"""
    subprocess.run(
        ["node", "-", event],
        input=script + harness.replace("argv[1]", "argv[2]"),
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
