"""Отдельный комплект. JS настоящей карточки в Node с изолированной моделью API."""
import runpy
from pathlib import Path


_BASE = runpy.run_path(str(Path(__file__).with_name("test_v066_issue_ui.py")))["run"]
_STAGE = r"""
const raw=[], asked=[], legacy=_replies.corr_issue;
confirm=text=>{asked.push(text);return allow;};
const empty={name:"",filename:"",size:0,sha256:"",verified:false,available:false,comment:"",reason:"Нужен файл"};
const first={slot:"1 + ? #",title:"Расчёт <1>",...empty};
const second={slot:"2",title:"Протоколы",...empty,name:"Лаборатория.PDF",size:200,
  filename:"Приложения/Лаборатория.PDF",sha256:"hash-2",available:true,reason:"Нужна проверка"};
const sources=[{file:"<источник>.pdf",loc:"Л. 3",text:"Цитата <текст>",verified:true,proof:"Страница 3",sha256:"hash-a"},
  {file:"Пояснения.docx",loc:"Т. 2",text:"Расход",verified:false,reason:"Нет <таблицы>",proof:"",sha256:""}];
Object.assign(row,{eligible:false,attachments:[first,second],sources});
function snapshot() {
  data.revision="r"+(Number(data.revision.slice(1))+1);
  row.complete=false;
  row.eligible=row.attachments.every(f=>f.available&&f.verified)&&sources.every(s=>s.verified);
  return clone(data);
}
_replies.corr_attachment=async(url,opt)=>{
  const q=Object.fromEntries(new URL(url,"http://localhost").searchParams.entries());
  raw.push({q,method:opt.method,body:opt.body});
  if(waitFor==="upload") await new Promise(resolve=>{release=resolve;});
  const f=row.attachments.find(f=>f.slot===q.slot);
  Object.assign(f,empty,{name:q.name,filename:"Приложения/"+q.name,available:true,
    reason:"Нужна проверка",size:opt.body.size,sha256:"new-"+data.revision});
  return snapshot();
};
_replies.corr_issue=async(url,opt)=>{
  const b=JSON.parse(opt.body);
  if(!b.action.startsWith("attachment_"))return legacy(url,opt);
  sent.push(b);
  if(b.action===waitFor) await new Promise(resolve=>{release=resolve;});
  const f=row.attachments.find(f=>f.slot===b.slot);
  if(b.action==="attachment_open")return {path:"Отдельная копия/"+f.name};
  if(b.action==="attachment_remove")Object.assign(f,empty);
  else Object.assign(f,{verified:b.action==="attachment_accept",comment:b.comment,reason:""});
  return snapshot();
};
const upload=(name,size=10,i=0)=>{
  const el=field("attachmentInput"+i);
  el.files=[{name,size}];el.value=name;
  return el.onchange();
};
const comment=(i=0)=>field("attachmentComment"+i);
const click=(k,i=0)=>field("attachment"+k+i).onclick();
const show=async()=>{await check();clickRow();};
const feedback=()=>field("issueFeedback").textContent;
"""


def run(tmp_path, js):
    return _BASE(tmp_path, _STAGE + js)


def test_sources_and_attachments_visible_before_eligibility_and_escaped(tmp_path):
    result = run(tmp_path, """
    Object.assign(second,{name:"<svg>.pdf",filename:"<script>",sha256:"<hash>",comment:"<img>",reason:"<ошибка>"});
    first.slot='"><script>';
    await check();
    out.counts=["sources","attachments"].map(k=>{choose(k);return rowButtons.length;});
    out.summary=_el("issueList").innerHTML.includes("Источники 1/2") &&
                _el("issueList").innerHTML.includes("Приложения 0/2");
    clickRow();
    const html=dlg.innerHTML;
    out.labels=["Первоисточники","&lt;источник&gt;.pdf","Л. 3","Цитата &lt;текст&gt;","Страница 3",
      "hash-a","Нет &lt;таблицы&gt;","в ZIP не входят","Расчёт &lt;1&gt;","&lt;svg&gt;.pdf",
      "&lt;script&gt;","&lt;hash&gt;","&lt;img&gt;","&lt;ошибка&gt;"].every(t=>html.includes(t));
    out.safe=!/<(script|img|svg)>/.test(html);
    out.buttons=!!field("attachmentUpload0") && !field("attachmentOpen0") &&
      !!field("attachmentAccept1") && !field("issueDecision");
    out.sent=sent;
    """)
    assert result["counts"] == [1, 1]
    assert all(result[k] for k in ("summary", "labels", "safe", "buttons"))
    assert result["sent"] == [{"project": "Порт", "action": "inspect"}]


def test_upload_exact_query_body_limits_and_supported_extensions(tmp_path):
    result = run(tmp_path, """
    await show();
    const max=64*1024*1024;
    for(const n of ["пусто","~$отчёт.docx","том.xlsm","набор.zip","снимок.png.exe"])await upload(n);
    await upload("нулевой.PDF",0);await upload("много.jpg",max+1);
    out.rejected=raw.length===0 && feedback().includes("64 МиБ") && !corrView.issue.stale;
    const picked=field("attachmentInput0");let clicked=0;picked.click=()=>clicked++;
    await click("Upload");await upload("А + Б & 20%.PdF",max);out.picked=clicked===1 && picked.value==="";
    out.first=raw[0];
    for(const ext of ["DOCX","xlsx","pNg","Jpg","Jpeg"])await upload("снимок."+ext);
    out.versions=raw.map(x=>x.q.revision);out.last=dlg.innerHTML.includes("снимок.Jpeg");
    """)
    assert result["rejected"] and result["picked"] and result["last"]
    assert result["first"] == dict(
        q=dict(project="Порт", number="1.2", revision="r1", slot="1 + ? #", name="А + Б & 20%.PdF"),
        method="POST", body=dict(name="А + Б & 20%.PdF", size=64 * 1024 * 1024))
    assert result["versions"] == ["r1", "r2", "r3", "r4", "r5", "r6"]


def test_accept_revoke_open_and_separate_answer_confirmation(tmp_path):
    result = run(tmp_path, """
    sources[1].verified=true;second.verified=true;
    await show();await upload("акт.pdf");
    await click("Open");out.paths=paths;
    comment().value="  ";await click("Accept");out.empty=feedback();
    comment().value="  Сверил акт  ";await click("Accept");
    out.separate=!!field("issueDecision") && !comment().value && !corrView.issue.data.answers[0].complete &&
      dlg.innerHTML.includes("Сверил акт") && !corrView.issue.data.ready;
    field("issueComment").value="Проверил замечание, приложения и оба тома";
    await field("issueDecision").onclick();clickRow();
    await click("Revoke");out.reason=feedback();
    comment().value="  Файл устарел  ";allow=false;await click("Revoke");
    allow=true;await click("Revoke");out.actions=sent.slice(1);
    out.reset=!field("issueDecision") && !!field("attachmentAccept0") && !comment().value;
    """)
    assert result["paths"] == ["Отдельная копия/акт.pdf"]
    assert "проверили" in result["empty"] and "причину" in result["reason"]
    assert result["separate"] and result["reset"]
    base = dict(project="Порт", number="1.2", slot="1 + ? #")
    assert result["actions"] == [
        dict(base, action="attachment_open", revision="r2"),
        dict(base, action="attachment_accept", comment="Сверил акт", revision="r2"),
        dict(project="Порт", number="1.2", action="approve", revision="r3",
             comment="Проверил замечание, приложения и оба тома"),
        dict(base, action="attachment_revoke", comment="Файл устарел", revision="r4")]


def test_cancel_removal_or_replacement_and_no_reuse_of_wrong_draft(tmp_path):
    result = run(tmp_path, """
    await show();comment(1).value="Относится к лаборатории";
    await upload("Расчёт.pdf");comment().value="Только к расчёту";
    allow=false;await upload("Новый.docx");await click("Remove");field("issueClose").onclick();
    let warned=false;guards.forEach(fn=>fn({preventDefault(){warned=true;}}));
    out.cancel=warned&&dlg.open&&raw.length===1&&sent.length===1&&asked.length===3&&
      asked.slice(0,2).every(t=>t.includes("Черновик")) && comment().value==="Только к расчёту";
    allow=true;await upload("Новый.docx");
    out.replace=!comment().value && comment(1).value==="Относится к лаборатории";
    await click("Remove");out.last=sent.at(-1);
    out.safe=!comment() && comment(1).value==="Относится к лаборатории" && !!field("attachmentUpload0");
    field("issueClose").onclick();out.clean=!guards.size;
    """)
    assert all(result[k] for k in ("cancel", "replace", "safe", "clean"))
    assert result["last"] == dict(action="attachment_remove", project="Порт", revision="r3",
                                  number="1.2", slot="1 + ? #")


def test_changed_file_on_server_cannot_inherit_a_comment_after_refresh(tmp_path):
    result = run(tmp_path, """
    await show();comment(1).value="Проверил предыдущий документ";
    const old=field("attachmentAccept1").onclick;
    _fail.corr_issue="Комплект изменён";await old();
    out.failed=feedback()==="Комплект изменён" && !field("issueRefresh").hidden &&
      field("attachmentUpload1").disabled && field("attachmentOpen1").disabled;
    delete _fail.corr_issue;data.revision="r8";second.sha256="другая редакция";
    allow=false;await field("issueRefresh").onclick();await old();
    out.prompt=asked.length===1 && comment(1).value==="Проверил предыдущий документ" &&
      field("attachmentAccept1").disabled;
    allow=true;await field("issueRefresh").onclick();await old();
    out.clean=!comment(1).value && !field("attachmentAccept1").disabled;
    comment(1).value="Новая сверка";await click("Accept",1);
    out.decisions=sent.filter(b=>b.action==="attachment_accept");
    """)
    assert result["failed"] and result["prompt"] and result["clean"]
    assert result["decisions"] == [
        dict(action="attachment_accept", project="Порт", number="1.2", slot="2",
             revision="r8", comment="Новая сверка")]


def test_failed_raw_upload_can_refresh_before_eligibility_and_keep_other_drafts(tmp_path):
    result = run(tmp_path, """
    await show();comment(1).value="Сохранить до решения";
    _fail.corr_attachment="net";await upload("Расчёт.xlsx");
    out.failed=!field("issueDecision") && !field("issueRefresh").hidden && feedback().includes("перед повтором");
    delete _fail.corr_attachment;data.revision="r6";await field("issueRefresh").onclick();
    await upload("Расчёт.xlsx");out.rev=raw[0].q.revision;out.draft=comment(1).value;
    out.fresh=!corrView.issue.stale && !!field("attachmentAccept0");
    """)
    assert result == dict(failed=True, rev="r6", draft="Сохранить до решения", fresh=True)


def test_answer_draft_survives_temporary_ineligibility_until_separate_decision(tmp_path):
    result = run(tmp_path, """
    sources[1].verified=true;second.verified=true;
    await show();await upload("акт.pdf");comment().value="Первый акт";await click("Accept");
    field("issueComment").value="Общий комментарий";
    await upload("другой.pdf");
    out.pending=!field("issueDecision") && field("issueComment").value==="Общий комментарий" &&
      !comment().value && !corrView.issue.data.answers[0].complete;
    comment().value="Проверил другой акт";await click("Accept");
    out.enabled=!!field("issueDecision") && field("issueComment").value==="Общий комментарий" &&
      feedback().includes("Черновики");
    comment().value="Возможный отзыв";allow=false;await field("issueDecision").onclick();
    out.guarded=dlg.open && !sent.some(b=>b.action==="approve");
    """)
    assert result == dict(pending=True, enabled=True, guarded=True)


def test_unavailable_can_replace_or_detach_blocked_and_stale_are_read_only(tmp_path):
    result = run(tmp_path, """
    second.available=false;second.reason="Копия потеряна";await show();
    out.lost=!!field("attachmentUpload1") && !!field("attachmentRemove1") &&
      !field("attachmentOpen1") && !field("attachmentAccept1") && dlg.innerHTML.includes("Копия потеряна");
    const staleInput=field("attachmentInput0"), staleRemove=field("attachmentRemove1").onclick;
    staleInput.files=[{name:"a.pdf",size:5}];
    invalidateIssue();await staleInput.onchange();await staleRemove();
    out.stale=staleInput.disabled && field("attachmentRemove1").disabled &&
      !field("issueRefresh").hidden;
    data.blocked=true;await field("issueRefresh").onclick();await staleRemove();
    out.blocked=!field("attachmentUpload1") && !field("attachmentRemove1") && !field("issueDecision");
    out.actions=sent.map(b=>b.action);out.raw=raw.length;
    """)
    assert result == dict(lost=True, stale=True, blocked=True, actions=["inspect", "inspect"], raw=0)


def test_late_upload_ignored_after_word_change_and_double_click_cannot_resubmit(tmp_path):
    result = run(tmp_path, """
    await show();comment(1).value="Текст";waitFor="upload";
    const job=upload("Расчёт.xlsx");await tick();
    await upload("Дубликат.pdf");await click("Accept",1);field("issueClose").onclick();
    out.locked=comment(1).readOnly && field("attachmentUpload0").disabled && dlg.open;
    invalidateIssue();release();await job;
    out.stale=corrView.issue.stale && !field("issueRefresh").hidden &&
      corrView.issue.data.revision==="r1" && !field("attachmentAccept0") && !comment(1).readOnly;
    await field("issueRefresh").onclick();
    out.after=!!field("attachmentAccept0") && comment(1).value==="Текст";
    out.raw=raw.length;out.actions=sent.map(b=>b.action);
    """)
    assert result == dict(locked=True, stale=True, after=True, raw=1, actions=["inspect", "inspect"])


def test_late_open_and_old_actions_do_not_affect_another_project(tmp_path):
    result = run(tmp_path, """
    await show();waitFor="attachment_open";
    const job=click("Open",1);await tick();await click("Open",1);
    P="Другой";await renderExport();_el("issueMessage").textContent="Другой объект";
    release();await job;await upload("Нельзя.pdf");await click("Remove",1);
    field("issueClose").onclick();
    out.safe=!corrView.issue.data && !raw.length && !paths.length && !guards.size &&
      _el("issueMessage").textContent==="Другой объект";
    out.actions=sent.map(b=>b.action);
    """)
    assert result == dict(safe=True, actions=["inspect", "attachment_open"])


def test_missing_sources_and_open_error_are_visible_without_losing_drafts(tmp_path):
    result = run(tmp_path, """
    row.sources=[];await check();choose("sources");
    out.filter=rowButtons.length===1 && _el("issueList").innerHTML.includes("Нет источников");
    clickRow();comment(1).value="Проверяю";
    openPath=async(path,folder,onError)=>onError(new Error("Не найдено приложение."));
    await click("Open",1);
    out.msg=feedback();
    out.draft=comment(1).value==="Проверяю" && !corrView.issue.stale && !field("attachmentOpen1").disabled;
    """)
    assert result["filter"] and result["draft"]
    assert "Не найдено приложение" in result["msg"] and "Отдельная копия/Лаборатория.PDF" in result["msg"]


def test_wrong_upload_snapshot_does_not_discard_previous_comment(tmp_path):
    result = run(tmp_path, """
    await show();comment(1).value="Документ проверялся";
    _replies.corr_attachment=()=>clone(data);
    await upload("Замена.pdf",12,1);
    out.safe=corrView.issue.stale && !field("issueRefresh").hidden && field("attachmentUpload1").disabled &&
      comment(1).value==="Документ проверялся" && feedback().includes("не подтверждено");
    """)
    assert result["safe"]
