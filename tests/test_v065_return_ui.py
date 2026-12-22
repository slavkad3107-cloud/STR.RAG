"""Настоящий JS страницы и события карточек. Сеть и документы заменены тестовыми данными."""
from pathlib import Path
import runpy


_NODE = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]

_STAGE = r"""
clearTimeout(_el("toast")._t);
P="Порт";
corrView={project:P,seq:++corrSeq,revision:"источники"};
const opened=[], notices=[], sent=[], uploads=[], targets=[], prompts=[];
toast=(s)=>notices.push(s);
openPath=async path=>opened.push(path);
askEntry=async (...args)=>{prompts.push(args);return "";};
const targetDialog=chooseReturnTarget;
chooseReturnTarget=(view,x)=>targets.push([view.project,x.vi,x.ri]);
let dlg,guard;
window.addEventListener=(type,fn)=>{if(type==="beforeunload")guard=fn;};
window.removeEventListener=(type,fn)=>{if(guard===fn)guard=null;};
document.body={appendChild(d){dlg=d;}};
const historyList=_el("returnHistoryBox");
_el("returnHistory").setAttribute=()=>{};
let historyButtons=[];
historyList.querySelectorAll=()=>historyButtons=Array.from(historyList.innerHTML.matchAll(/data-history-item="(\d+)"/g),
  m=>({dataset:{historyItem:m[1]}}));
const make=document.createElement;
document.createElement=tag=>{
  if(tag!=="dialog") return make(tag);
  const controls={};
  return {
    innerHTML:"",setAttribute(){},showModal(){this.open=true;},close(){this.open=false;},remove(){},
    querySelector(selector){
      const id=selector.slice(1);
      if(!this.innerHTML.includes('id="'+id+'"')) return null;
      if(!controls[id]) {
        const el=make("input");
        el.select=()=>{};el.children=[];el.appendChild=child=>el.children.push(child);
        if(id==="reviewState") el.value=this.innerHTML.match(/<option value="([^"]+)" selected>/)?.[1]||"todo";
        if(id==="reviewNote") el.value=this.innerHTML.match(/id="reviewNote"[^>]*>([^<]*)/)[1];
        controls[id]=el;
      }
      return controls[id];
    }
  };
};
const field=id=>dlg.querySelector("#"+id);
const type=(id,text)=>{const a=field(id);a.value=text;if(a.oninput)a.oninput();};
const target={place:"Абзац 8",before:"До выбора",after:"После выбора",index:8};
const task={mode:"manual",number:"1.2",remark:"Уточнить",was:"Старый",shall:"Новый",
  review:{state:"working",note:"Исходный комментарий",revision:2}};
const check={match:true,accepted:false,comment:"",decision_revision:0,place:"Абзац 8",
  reason:"Замена найдена",before:"Проверка <до>",after:"Проверка <после>"};
function report(checked=false,accepted=false){
  const r={...task,target};
  if(checked) r.comparison={...check,accepted,comment:accepted?"Сверено по заданию":"",decision_revision:accepted?7:0};
  return {project:"Порт",review_release:"выпуск 5",volumes:[
    {volume:"Пропуск.docx",rows:[]},
    {volume:"Том 6.1.docx",output_path:"Файл.docx",rows:[r],
      returned:{revision:checked?"редакция 2":"задание 1",name:checked?"Новая версия.docx":"",
        blocks:6,changes:checked?1:0,matches:checked?1:0,accepted:accepted?1:0}},
    {volume:"Том 6.2.docx",output_path:"Файл2.docx",rows:[{...task}],returned:{revision:"",name:""}}
  ]};
}
function show(rep){renderCorrReport(rep);return window._releaseReport;}
function pick(name="Возврат 1+.docx"){
  const picker=_el("returnInput");
  picker.files=[{name}];return picker.onchange();
}
_replies.corr_return=(url,opt)=>{
  const body=JSON.parse(opt.body);sent.push(body);
  if(["copy","open","draft"].includes(body.action))return {path:body.action+".docx"};
  const rep=report(true,body.action==="accept");
  rep.volumes[1].rows[0].comparison.comment=body.comment;
  return {report:rep};
};
_replies.corr_compare=(url,opt)=>{
  uploads.push([Object.fromEntries(new URL(url,"http://localhost").searchParams),opt.body.name]);
  return {report:report(true)};
};
const tick=()=>new Promise(r=>setTimeout(r,5));
"""


def run(tmp_path, script):
    return _NODE(tmp_path, _STAGE + script)


def test_steps_before_upload_and_separate_draft(tmp_path):
    result = run(tmp_path, """
    const view=show(report());
    const panel=_el("corrReport").innerHTML, steps=_el("returnSteps").innerHTML;
    out.visible=panel.indexOf("Сверка исправленного Word")>0 &&
      panel.indexOf("Сверка исправленного Word")<panel.indexOf("<details>");
    out.selected=view.returnVi;
    out.before=[steps.includes("returnDraft"),steps.includes("returnOpen")];
    await _el("returnCopy").onclick();
    _fail.corr_return="Сложное форматирование";
    await _el("returnDraft").onclick();out.failure=_el("returnMessage").textContent;
    delete _fail.corr_return;
    await _el("returnDraft").onclick();
    inspectChange(1,0);
    out.target=dlg.innerHTML.includes("После выбора") && !field("returnAccept");
    type("reviewNote","Несохранённая пометка");
    confirm=()=>false; field("returnTarget").onclick();out.kept=dlg.open && !targets.length;
    confirm=()=>true; field("returnTarget").onclick();out.targets=targets;
    out.sent=sent;out.opened=opened;
    """)
    assert result["visible"] and result["selected"] == 1
    assert result["before"] == [True, False]
    assert result["target"] and result["kept"] and result["targets"] == [["Порт", 1, 0]]
    assert result["opened"] == ["copy.docx", "draft.docx"]
    assert result["failure"] == "Сложное форматирование"
    assert result["sent"][0] == dict(action="copy", project="Порт", release="выпуск 5",
                                    volume="Том 6.1.docx", volume_index=1, revision="задание 1")


def test_compare_identity_filters_and_confirmed_replacement(tmp_path):
    result = run(tmp_path, """
    show(report());
    await pick("Ошибка.pdf");out.ext=_el("returnMessage").textContent;
    await pick();out.first=prompts.length;
    const view=window._releaseReport, rows=view.rows;
    out.filters=["returned","matches","accepted","undecided","open","verified"].map(
      m=>reviewFilter(rows,m,"1","").length);
    out.selected=[_el("reviewMode").value,_el("reviewVolume").value];
    out.same=rows[0].state==="working" && !rows[0].proof;
    await _el("returnOpen").onclick();
    askEntry=async(...args)=>{prompts.push(args);return null;};
    await pick();out.cancelled=uploads.length;
    askEntry=async()=>"";
    await pick();
    out.warning=prompts[0][2];out.uploads=uploads;out.opened=opened;
    """)
    assert "DOCX" in result["ext"] and result["first"] == 0
    assert result["filters"] == [1, 1, 0, 1, 1, 0] and result["same"]
    assert result["selected"] == ["returned", "1"]
    assert result["opened"] == ["open.docx"] and result["cancelled"] == 1
    assert "сброшены" in result["warning"] and "истории" in result["warning"]
    assert result["uploads"][0] == [dict(project="Порт", volume_index="1", volume="Том 6.1.docx",
                                          release="выпуск 5", revision="задание 1", name="Возврат 1+.docx"),
                                     "Возврат 1+.docx"]
    assert result["uploads"][1][0]["revision"] == "редакция 2"


def test_decision_is_distinct_from_review_and_guarded_against_lost_input(tmp_path):
    result = run(tmp_path, """
    show(report(true)); inspectChange(1,0);
    out.escape=dlg.innerHTML.includes("Проверка &lt;после&gt;") && !dlg.innerHTML.includes("<после>");
    const accept=field("returnAccept").onclick;
    await accept();out.required=field("returnDecisionMessage").textContent;
    type("reviewNote","Несохранённая правка");
    out.frozen=field("returnAccept").disabled;await accept();
    type("reviewNote","Исходный комментарий");
    type("returnComment","Сверено по заданию");
    let warned=false;guard({preventDefault(){warned=true;}});
    confirm=()=>false;field("closeReview").onclick();
    out.protected=warned && dlg.open && field("saveReview").disabled;
    _fail.corr_return="Строку уже изменили";await accept();
    out.error=[field("returnDecisionMessage").textContent,field("returnComment").value,field("returnAccept").disabled];
    delete _fail.corr_return;
    await Promise.all([accept(),accept()]);await accept();
    const rows=window._releaseReport.rows;
    out.accepted=reviewFilter(rows,"accepted","","").length;
    out.unchanged=rows[0].state==="working" && !rows[0].proof;
    inspectChange(1,0);const revoke=field("returnRevoke").onclick;
    await revoke();out.reason=field("returnDecisionMessage").textContent;
    type("returnComment","Нужна повторная сверка");await revoke();
    out.cancelled=sent.length;confirm=()=>true;await revoke();
    out.final=reviewFilter(window._releaseReport.rows,"undecided","","").length;
    out.sent=sent;
    """)
    assert result["escape"] and result["frozen"] and result["protected"]
    assert "сверили" in result["required"] and "причину" in result["reason"]
    assert result["error"] == ["Строку уже изменили", "Сверено по заданию", False]
    assert result["accepted"] == result["cancelled"] == result["final"] == 1
    assert result["unchanged"]
    expected = dict(project="Порт", volume="Том 6.1.docx", volume_index=1, release="выпуск 5",
                    revision="редакция 2", row_index=0, number="1.2")
    assert result["sent"] == [
        dict(expected, action="accept", decision_revision=0, comment="Сверено по заданию"),
        dict(expected, action="revoke", decision_revision=7, comment="Нужна повторная сверка")]


def test_stale_sheet_wrong_project_and_late_compare(tmp_path):
    result = run(tmp_path, """
    show(report());
    const copy=_el("returnCopy").onclick, oldPicker=_el("returnInput").onchange;
    _el("returnInput").files=[{name:"Файл.docx"}];
    show(report(true));await copy();await oldPicker();
    out.stale=[sent.length,uploads.length];
    let release,calls=0;
    _replies.corr_compare=()=>{calls++;return new Promise(r=>{release=r;});};
    const p=pick();await tick();await pick();
    P="Другой";corrView={project:P};show({...report(),project:P});
    release({report:report(true)});await p;
    out.calls=calls;out.current=window._releaseReport.project;
    _replies.corr_return=()=>new Promise(r=>{release=r;});
    const c=_el("returnCopy").onclick();await tick();P="Третий";release({path:"чужой.docx"});await c;
    out.opened=opened;
    """)
    assert result == {"stale": [0, 0], "calls": 1, "current": "Другой", "opened": []}


def test_unavailable_warning_and_no_match(tmp_path):
    result = run(tmp_path, """
    out.locked=[];
    for (const reason of ["stale","review_error","broken"]){
      const rep=report(true);
      if(reason==="broken")rep.volumes[1].returned.broken=true;else rep[reason]=true;
      show(rep);await _el("returnCopy").onclick();await pick();
      inspectChange(1,0);out.locked.push(!field("returnAccept") && !field("returnTarget"));field("closeReview").onclick();
    }
    const rep=report(true);
    rep.volumes[1].rows[0].comparison.match=false;
    show(rep);inspectChange(1,0);
    out.none=!field("returnAccept") && dlg.innerHTML.includes("Совпадение не подтверждено");
    field("closeReview").onclick();
    rep.volumes[1].returned.warning="Файл изменён";
    delete rep.volumes[1].rows[0].comparison;
    show(rep);
    out.warning=_el("returnSteps").innerHTML;
    await _el("returnCopy").onclick();await pick();
    out.actions=[sent.length,uploads.length];
    """)
    assert result["locked"] == [True, True, True] and result["none"]
    assert "Файл изменён" in result["warning"] and "returnOpen" not in result["warning"]
    assert result["actions"] == [1, 1]


def test_history_returns_an_independent_copy_of_the_selected_volume(tmp_path):
    result = run(tmp_path, """
    const data={id:"отдельная копия",at:"Вчера",name:"Архив.docx",current:false,changes:2,
      matches:1,accepted:1,comments:["<script>опасный текст</script>"]};
    _replies.corr_return=(url,opt)=>{
      const body=JSON.parse(opt.body);sent.push(body);
      return body.action==="history"?{items:[data,{...data,id:"недоступно",warning:"Файл утерян <архив>"}]}:
        {path:"Копия для просмотра.docx"};
    };
    const rep=report(), view=show(rep);
    _el("returnVolume").value="2";_el("returnVolume").onchange();
    await Promise.all([_el("returnHistory").onclick(),_el("returnHistory").onclick()]);
    out.history=historyList.innerHTML;
    await historyButtons[1].onclick();
    const open=historyButtons[0].onclick;
    await Promise.all([open(),open()]);
    await _el("returnHistory").onclick();
    await open();
    out.hidden=historyList.hidden;
    out.sent=sent;out.opened=opened;out.unchanged=view===window._releaseReport && !view.rows[1].r.comparison;
    """)
    assert "Предыдущая редакция" in result["history"] and "&lt;script&gt;" in result["history"]
    assert "<script>" not in result["history"]
    assert 'data-history-item="1" disabled' in result["history"]
    assert "Файл утерян &lt;архив&gt;" in result["history"]
    common = dict(project="Порт", release="выпуск 5", revision="", volume_index=2, volume="Том 6.2.docx")
    assert result["sent"] == [dict(common, action="history"),
                              dict(common, action="history_open", history_id="отдельная копия")]
    assert result["opened"] == ["Копия для просмотра.docx"] and result["hidden"] and result["unchanged"]


def test_slow_save_wrong_release_and_project_switch_do_not_replace_report(tmp_path):
    result = run(tmp_path, """
    let release;
    const view=show(report(true));inspectChange(1,0);
    type("returnComment","Заметка инженера");
    _replies.corr_return=()=>({report:{...report(true,true),review_release:"Другой выпуск"}});
    await field("returnAccept").onclick();
    out.wrong=view===window._releaseReport && dlg.open && field("returnComment").value==="Заметка инженера";
    _replies.corr_return=()=>new Promise(r=>{release=r;});
    const p=field("returnAccept").onclick();await tick();
    field("closeReview").onclick();out.busy=dlg.open && field("returnAccept").disabled;
    P="Другой";corrView={project:P};
    const other=show({...report(),project:P});
    release({report:report(true,true)});await p;
    out.same=window._releaseReport===other && !notices.length;
    """)
    assert result == {"wrong": True, "busy": True, "same": True}


def test_real_target_dialog_saves_new_task_and_clears_comparison(tmp_path):
    result = run(tmp_path, """
    chooseReturnTarget=targetDialog;
    const rep=report(true);
    _replies.corr_return=(url,opt)=>{
      const body=JSON.parse(opt.body);sent.push(body);
      if(body.action==="search")return {hits:[],next:0};
      const next=report();
      next.volumes[1].rows[0].target.after=body.after;
      return {report:next};
    };
    show(rep);inspectChange(1,0);field("returnTarget").onclick();await tick();
    out.original=field("targetAfter").value;
    type("targetAfter","Свежий текст");
    confirm=()=>false;await field("targetSave").onclick();out.kept=dlg.open && sent.length===1;
    confirm=()=>true;await field("targetSave").onclick();await tick();
    out.changed=!window._releaseReport.rows[0].r.comparison &&
      window._releaseReport.rows[0].r.target.after==="Свежий текст";
    out.sent=sent[1];
    """)
    assert result["original"] == "После выбора" and result["kept"] and result["changed"]
    assert result["sent"] == dict(project="Порт", release="выпуск 5", volume_index=1,
                                  volume="Том 6.1.docx", row_index=0, number="1.2",
                                  revision="редакция 2", action="target", index=8,
                                  before="До выбора", after="Свежий текст")


def test_wrong_volume_old_controls_and_missing_output(tmp_path):
    result = run(tmp_path, """
    const r=report(true);
    r.volumes[1].rows.push({...task,number:"2",mode:"insert",verified:true,
      comparison:{match:false,accepted:false,reason:"Автоматическая запись"}});
    const view=show(r), first=_el("returnCopy").onclick;
    out.manual=reviewFilter(view.rows,"undecided","1","").map(x=>x.n);
    out.auto=reviewFilter(view.rows,"verified","1","").map(x=>x.n);
    _el("returnVolume").value="2";_el("returnVolume").onchange();
    await first();
    _el("returnVolume").value="1";_el("returnVolume").onchange();
    await first();
    out.wrong=sent.length;
    _replies.corr_compare=()=>({report:{...r,volumes:[r.volumes[0],r.volumes[2],r.volumes[1]]}});
    await pick();out.mismatch=_el("returnMessage").textContent;
    show({...r,volumes:[r.volumes[0]]});
    out.absent=!_el("corrReport").innerHTML.includes("returnVolume");
    """)
    assert result["manual"] == ["1.2"] and result["auto"] == ["2"]
    assert result["wrong"] == 0 and result["absent"]
    assert "подтверждения" in result["mismatch"]
