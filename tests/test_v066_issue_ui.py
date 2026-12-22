"""Проверка отдельного комплекта в Node. Выполняется JS страницы с тестовым транспортом и DOM."""
from pathlib import Path
import runpy


_NODE = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]

_STAGE = r"""
clearTimeout(_el("toast")._t);
P="Порт";
const sent=[], paths=[], prompts=[], guards=new Set(), tick=()=>new Promise(r=>setTimeout(r,5));
let dlg, rowButtons=[], historyButtons=[], allow=true, waitFor="";
toast=()=>{};
openPath=async path=>paths.push(path);
askEntry=async (...args)=>{prompts.push(args);return allow?"":null;};
window.addEventListener=(type,fn)=>{if(type==="beforeunload")guards.add(fn);};
window.removeEventListener=(type,fn)=>{if(type==="beforeunload")guards.delete(fn);};
document.body={appendChild(d){dlg=d;}};
const make=document.createElement;
document.createElement=tag=>{
  if(tag!=="dialog") return make(tag);
  const controls={};
  return {
    innerHTML:"",setAttribute(){},showModal(){this.open=true;},close(){this.open=false;},remove(){},
    querySelector(selector){
      const id=selector.slice(1);
      if(!this.innerHTML.includes('id="'+id+'"'))return null;
      return controls[id]??=make("input");
    }
  };
};
const field=id=>dlg.querySelector("#"+id), check=()=>_el("issueInspect").onclick();
const clickRow=(i=0)=>rowButtons[i].onclick();
const openHistory=(id=0)=>historyButtons.find(b=>b.dataset.issueOpen===String(id)).onclick();
const restore=(id=1)=>historyButtons.find(b=>b.dataset.issueRestore===String(id)).onclick();
const choose=mode=>{_el("issueFilter").value=mode;_el("issueFilter").onchange();};
const search=n=>{_el("issueNumber").value=n;_el("issueNumber").oninput();};
_el("issueList").querySelectorAll=()=>rowButtons=Array.from(_el("issueList").innerHTML.matchAll(/data-issue-row="(\d+)"/g),
  m=>({dataset:{issueRow:m[1]}}));
_el("issueHistory").querySelectorAll=()=>historyButtons=Array.from(_el("issueBody").innerHTML.matchAll(/data-issue-(open|restore)="(\d+)"/g),
  m=>({dataset:m[1]==="open"?{issueOpen:m[2]}:{issueRestore:m[2]}}));
const parts=[
  {token:"6.1",kind:"manual",filename:"Заменённый.docx",before:"Было в первом томе",after:"Вставлен абзац",
   proposed:"Полное предложение с продолжением",place:"Абзац 8",reason:"Найдено совпадение"},
  {token:"6.2",kind:"auto",filename:"Том 6.2.docx",before:"Старый текст",after:"Правка во втором томе",
   proposed:"Правка во втором томе",place:"Таблица 7",reason:"В файле"}];
const row={number:"1.2",remark:"Уточнить оба тома <требование>",answer:"Окончательный ответ",
  flags:["Проверить <числа>"],eligible:true,complete:false,comment:"",reason:"Проверьте все требования",parts};
let data={project:P,revision:"r1",ready:false,blocked:false,warnings:["Замечания <1>"],
  volumes:[{volume:"Том 6.1.docx",token:"6.1",source:"returned",filename:"Заменённый.docx",from_pdf:true},
    {volume:"Том 6.2.docx",token:"6.2",source:"original",filename:"Том 6.2.docx"},
    {volume:"Том 6.3.docx",token:"6.3",source:"missing",warning:"Нет исходника"}],
  answers:[row,{...row,number:"12",remark:"Открыто",parts:[{token:"6.3",kind:"open"}],eligible:false},
    {...row,number:"1",remark:"Готово",complete:true,comment:"Предыдущая проверка"}],
  history:[
    {id:"current",label:"Текущий архив",at:"Сегодня",ready:true,active:true,open_count:0,available:true,warning:"Устарел"},
    {id:"old",label:"Прошлый выпуск",at:"Вчера",ready:false,active:false,open_count:2,available:true,warning:"<ранее>"},
    {id:"lost",label:"Недоступный",available:false,active:false,warning:"Файл утерян"}]};
let release;
_replies.corr_list={volumes:[],source_revision:"source"};
_replies.corr_report={};
const clone=x=>JSON.parse(JSON.stringify(x));
_replies.corr_issue=async(url,opt)=>{
  const b=JSON.parse(opt.body);sent.push(b);
  if(b.action===waitFor) await new Promise(resolve=>{release=resolve;});
  if(b.action==="open")return {path:b.id+".папка"};
  if(b.action==="inspect")return clone(data);
  if(b.action==="approve"||b.action==="revoke"){
    const r=data.answers.find(a=>a.number===b.number);
    r.complete=b.action==="approve";r.comment=b.comment;
  }
  if(b.action==="restore")data.history.forEach(h=>h.active=h.id===b.id);
  data.revision="r"+(Number(data.revision.slice(1))+1);
  return {...clone(data),created:b.action==="build"?"new":undefined};
};
await renderExport();
"""


def run(tmp_path, js):
    return _NODE(tmp_path, _STAGE + js)


def test_lazy_inspection_summary_filters_and_full_text(tmp_path):
    result = run(tmp_path, """
    const screen=_el("tab4").innerHTML;
    out.lazy=sent.length===0 && screen.indexOf("doExport('deliverables')")<screen.indexOf("Отдельный комплект")
      && screen.indexOf("Отдельный комплект")<screen.indexOf('id="corrReport"');
    waitFor="inspect";
    const pending=check();await tick();await check();
    out.progress=_el("issueInspect").disabled && _el("issueInspect").textContent.includes("Проверяю");
    release();await pending;
    const html=_el("issueBody").innerHTML;
    out.summary=["Заменённый.docx","исходник PDF","Нет исходника","Замечания &lt;1&gt;","Только рабочая папка"]
      .every(t=>html.includes(t));
    out.counts=["all","open","eligible","confirmed"].map(m=>{choose(m);return rowButtons.length;});
    _el("issueReset").onclick();search("№ 1");out.exact=rowButtons.length;
    search("1.2");clickRow();
    out.card=["Уточнить оба тома &lt;требование&gt;","Проверить &lt;числа&gt;","Окончательный ответ",
      "Полное предложение с продолжением","Вставлен абзац","Правка во втором томе","Таблица 7","Абзац 8"]
      .every(t=>dlg.innerHTML.includes(t));
    out.approval=!!field("issueDecision") && dlg.innerHTML.includes("Подтвердить всё замечание");
    field("issueClose").onclick();search("12");clickRow();out.readonly=!field("issueDecision");
    out.sent=sent;
    """)
    assert result["sent"] == [{"project": "Порт", "action": "inspect"}]
    assert result["lazy"] and result["progress"] and result["summary"]
    assert result["counts"] == [3, 2, 1, 1] and result["exact"] == 1
    assert result["card"] and result["approval"] and result["readonly"]


def test_manual_approval_and_revocation_are_distinct_and_versioned(tmp_path):
    result = run(tmp_path, """
    await check();clickRow();
    const approve=field("issueDecision").onclick;
    field("issueComment").value="   ";await approve();
    out.required=field("issueFeedback").textContent;
    field("issueComment").value="  Сверены все требования в обоих томах  ";
    confirm=()=>false;field("issueClose").onclick();
    let warned=false;guards.forEach(fn=>fn({preventDefault(){warned=true;}}));
    out.kept=dlg.open && warned;
    waitFor="approve";const pending=approve();await tick();await approve();
    field("issueClose").onclick();
    out.busy=dlg.open && field("issueComment").readOnly;
    release();await pending;await approve();
    out.closed=!dlg.open && !guards.size;
    clickRow();
    out.approved=dlg.innerHTML.includes("Отозвать подтверждение") && dlg.innerHTML.includes("Сверены все требования");
    const revoke=field("issueDecision").onclick;
    await revoke();field("issueComment").value="Второй том изменился";await revoke();
    confirm=()=>true;await revoke();
    out.sent=sent;out.open=!corrView.issue.data.answers[0].complete;
    """)
    assert "комментарий" in result["required"]
    assert all(result[k] for k in ("kept", "busy", "closed", "approved", "open"))
    assert result["sent"][1:] == [
        dict(project="Порт", revision="r1", action="approve", number="1.2", comment="Сверены все требования в обоих томах"),
        dict(project="Порт", revision="r2", action="revoke", number="1.2", comment="Второй том изменился")]


def test_failed_decision_preserves_draft_on_retry(tmp_path):
    result = run(tmp_path, """
    await check();clickRow();field("issueComment").value="Черновик";
    _fail.corr_issue="Комплект изменён";await field("issueDecision").onclick();
    out.failed=dlg.open && field("issueFeedback").textContent==="Комплект изменён"
      && field("issueComment").value==="Черновик" && !field("issueRefresh").hidden;
    delete _fail.corr_issue;data.revision="r7";data.answers[0].answer="Актуальный ответ";
    await field("issueRefresh").onclick();
    out.saved=dlg.innerHTML.includes("Актуальный ответ") && field("issueComment").value==="Черновик";
    await field("issueDecision").onclick();out.last=sent.at(-1);
    """)
    assert result["failed"] and result["saved"]
    assert result["last"] == dict(project="Порт", revision="r7", action="approve", number="1.2", comment="Черновик")


def test_build_working_folder_requires_warning_and_ready_has_zip(tmp_path):
    result = run(tmp_path, """
    await check();allow=false;const old=_el("issueBuild").onclick;
    await old();out.warning=prompts[0][2];out.cancelled=sent.length;
    allow=true;waitFor="build";const job=old();await tick();await old();
    release();await job;await old();
    out.working=_el("issueMessage").textContent;
    waitFor="";data.ready=true;data.answers.forEach(a=>a.complete=true);
    await check();out.ready=_el("issueBody").innerHTML.includes("Собрать комплект с ZIP");
    await _el("issueBuild").onclick();out.done=_el("issueMessage").textContent;
    out.builds=sent.filter(b=>b.action==="build").map(b=>b.revision);
    """)
    assert result["cancelled"] == 1 and "ZIP" in result["warning"]
    assert "без ZIP" in result["working"] and result["ready"] and "с ZIP" in result["done"]
    assert result["builds"] == ["r1", "r2"]


def test_blocked_history_remains_accessible_and_restore_does_not_change_decisions(tmp_path):
    result = run(tmp_path, """
    data.blocked=true;await check();
    out.blocked=_el("issueBody").innerHTML.includes("Выпуск заблокирован");
    await _el("issueBuild").onclick();clickRow();
    out.readonly=!field("issueDecision");field("issueClose").onclick();
    await openHistory(2);await restore(2);
    await openHistory();allow=false;await restore();
    out.confirm=prompts[0][2];allow=true;await restore();
    out.sent=sent;out.paths=paths;
    out.same=JSON.stringify(corrView.issue.data.answers)===JSON.stringify(data.answers);
    out.selected=corrView.issue.data.history[1].active;
    """)
    assert result["blocked"] and result["readonly"] and result["same"] and result["selected"]
    assert "решения" in result["confirm"] and result["paths"] == ["current.папка"]
    assert result["sent"][1:] == [dict(project="Порт", revision="r1", action="open", id="current"),
                                  dict(project="Порт", revision="r1", action="restore", id="old")]


def test_word_change_invalidates_buttons_and_refreshes_history_on_demand(tmp_path):
    result = run(tmp_path, """
    await check();const old=_el("issueBuild").onclick, oldRow=rowButtons[0].onclick;
    renderCorrReport({project:P,volumes:[],review_release:"выпуск 2"});
    await old();oldRow();await _el("issueBuild").onclick();
    out.stale=!dlg && sent.length===1 && _el("issueBody").innerHTML.includes("Проверка устарела");
    data.revision="r9";data.blocked=true;
    await openHistory();
    out.actions=sent.map(b=>b.action);out.rev=sent.at(-1).revision;
    """)
    assert result == {"stale": True, "actions": ["inspect", "inspect", "open"], "rev": "r9"}


def test_late_old_project_does_not_open_folder_or_write_to_new_project(tmp_path):
    result = run(tmp_path, """
    await check();const oldInspect=_el("issueInspect").onclick;
    waitFor="open";const job=openHistory();await tick();
    P="Другой";await renderExport();_el("issueMessage").textContent="Другой объект";
    release();await job;await oldInspect();
    out.paths=paths;out.message=_el("issueMessage").textContent;out.empty=!corrView.issue.data;
    waitFor="inspect";const pending=check();await tick();
    P="Третий";await renderExport();release();await pending;
    out.stage2=!corrView.issue.data;out.sent=sent.map(b=>b.action);
    """)
    assert result == {"paths": [], "message": "Другой объект", "empty": True, "stage2": True,
                      "sent": ["inspect", "open", "inspect"]}


def test_changed_requirement_does_not_receive_a_stale_comment(tmp_path):
    result = run(tmp_path, """
    await check();clickRow();
    field("issueComment").value="Мой текст по исходному требованию";
    const old=field("issueDecision").onclick;
    renderCorrReport({project:P,volumes:[]});await old();
    data.answers[0].remark="Совсем другой вопрос под тем же номером";data.revision="r3";
    await field("issueRefresh").onclick();await old();
    out.safe=dlg.open && field("issueDecision").disabled &&
      field("issueComment").value==="Мой текст по исходному требованию";
    field("issueClose").onclick();clickRow();
    out.fresh=dlg.innerHTML.includes("Совсем другой вопрос") && !field("issueComment").value;
    out.actions=sent.map(b=>b.action);
    """)
    assert result == {"safe": True, "fresh": True, "actions": ["inspect", "inspect"]}


def test_new_volume_output_requires_another_check_and_ignores_outdated_response(tmp_path):
    result = run(tmp_path, """
    await check();
    _replies.corr_write={outputs:[],names:["Том"],report:{project:P,volumes:[]}};
    await corrWrite();
    out.stale=corrView.issue.stale && _el("issueBody").innerHTML.includes("Проверка устарела");
    waitFor="inspect";data.revision="r2";const task=check();await tick();
    renderCorrReport({project:P,volumes:[]});
    release();await task;
    out.rev=corrView.issue.data.revision;
    out.unlocked=!corrView.pending && !_el("issueInspect").disabled && !_el("corrReport").inert;
    waitFor="";await check();
    out.latest=corrView.issue.data.revision;
    """)
    assert result == {"stale": True, "rev": "r1", "unlocked": True, "latest": "r2"}
