"""Переходы между замечаниями и редакциями при задержках в настоящем JS страницы."""
import runpy
from pathlib import Path

import pytest

_run = runpy.run_path(str(Path(__file__).with_name("test_v063_d_ui.py")))["_run"]

_START = r"""
// Ожидание исчезновения уведомления не является частью проверки.
const displayToast=toast;
_el("toast")._t?.unref?.();
toast=(...args)=>{displayToast(...args);_el("toast")._t?.unref?.();};
P="Проект";
const first={number:"12",remark:"Первый вопрос",answer:"А",revision:"R1",status:"proposed",sources:[]};
const second={...first,number:"31",remark:"Второй вопрос",answer:"Другой ответ",revision:"S"};
const data={project:P,answers:[first,second],recovery:{scope:"obj",sheet:"list",items:[]}};
const selected=()=>window._ans?.[window._ansSel]?.number??null;
const q=_el("ansQuery"), f=_el("ansFilter"), field=_el("edAnswer");
const tick=()=>new Promise(r=>setTimeout(r,5));
const changes=[], snapshots=[];
_replies.answers=data;
_replies.answer_input=(url,opt)=>{
  const b=JSON.parse(opt.body);snapshots.push(b);
  return {date:"2000-01-01 12:00:00",etag:"etag"+snapshots.length,key:b.key};
};
_replies.answer_edit=(url,opt)=>{changes.push(JSON.parse(opt.body));return {saved_revision:"R2"};};
f.value="all"; field.value="А";
await renderAnswers("12");
"""


def test_latest_selection_and_query_win_even_during_second_request(tmp_path):
    out = _run(tmp_path, _START + r"""
      let release;
      _replies.ai_task=()=>new Promise(r=>release=r);
      const old=renderAnswers("12"); await tick();
      q.value="№31"; f.value="new"; filterAnswers(); showAns(1);
      document.activeElement=q; q.selectionStart=2; q.selectionEnd=3;
      q.setSelectionRange=(...args)=>{out.cursor=args.slice(0,2);};
      release({value:""}); await old;
      out.active=[selected(),q.value,f.value,_el("ansRow0").hidden,_el("ansRow1").hidden];
      field.value="Ещё набираю"; q.value="12"; f.value="all"; filterAnswers();
      out.dirty=[selected(),q.value,f.value,field.value,answerDirty()];
    """)
    assert out == {"active": ["31", "№31", "new", True, False], "cursor": [2, 3],
                   "dirty": ["31", "№31", "new", "Ещё набираю", True]}


def test_removed_by_filter_and_explicit_link(tmp_path):
    out = _run(tmp_path, _START + r"""
      q.value="12"; f.value="new"; filterAnswers();
      _replies.answers={...data,answers:[{...first,status:"rejected"},second]};
      await renderAnswers("12");
      out.drop=[selected(),q.value,f.value,_el("ansRow0").hidden,_el("ansDetail").textContent];
      window._requestedAnswer="31"; await renderAnswers();
      out.link=[selected(),q.value,f.value,_el("ansRow1").hidden];
    """)
    assert out["drop"][:4] == [None, "12", "new", True]
    assert "фильтру" in out["drop"][4]
    assert out["link"] == ["31", "", "all", False]


@pytest.mark.parametrize(("updated", "selected"), [
    ("{...data,answers:[second,first]}", "12"),
    ("{...data,answers:[second]}", None),
    ("{...data,answers:[first,first]}", None),
    ("{...data,answers:[{...first,remark:'Замена'}]}", None),
    ("{...data,recovery:{scope:'другой',sheet:'list'}}", None),
    ("{...data,recovery:{scope:'obj',sheet:'другая'}}", None),
])
def test_return_opens_only_same_question_and_list(tmp_path, updated, selected):
    out = _run(tmp_path, _START + "_replies.answers=" + updated + ";await renderAnswers();out.number=selected();")
    assert out["number"] == selected


def test_after_save_late_refresh_never_redirects_next_edit(tmp_path):
    out = _run(tmp_path, _START + r"""
      let release;
      _replies.answers=()=>new Promise(r=>release=r);
      field.value="Б";const save=saveAnsEdit();await tick();
      showAns(1);field.value="Для другого вопроса";
      const fresh={...data,answers:[{...first,answer:"Б",revision:"R2"},second]};
      release(fresh); await save;
      out.editor=[selected(),field.value,answerDirty()];
      _replies.answers=fresh; await saveAnsEdit();
      out.changes=changes.map(b=>[b.number,b.revision,b.fields.answer]);
    """)
    assert out["editor"] == ["31", "Для другого вопроса", True]
    assert out["changes"] == [["12", "R1", "Б"], ["31", "S", "Для другого вопроса"]]


def test_stale_card_cannot_approve_new_text_or_leave_other_editor_open(tmp_path):
    out = _run(tmp_path, _START + r"""
      let done;
      const s=window._inputSession;s.key="k";s.etag="e";
      _replies.answer_input=()=>new Promise(r=>done=r);
      field.value="Б";const pending=saveAnsEdit();await tick();
      await decideSel("accepted"); await decideAll("accepted");
      out.old=[window._ans[0].revision,window._inputSession.revision];
      showAns(1);
      let release;
      _replies.answers=()=>new Promise(r=>release=r);
      const reopening=showAns(0); await tick();
      out.waiting=[selected(),_el("ansDetail").textContent];
      await decideSel("accepted");await saveAnsEdit();
      done({});await pending;
      release({...data,answers:[{...first,answer:"Б",revision:"R2"},second]});await reopening;
      out.reopened=[selected(),window._ans[0].revision,window._ans[0].answer];
      out.decisions=_fetchLog.filter(x=>x.startsWith("/api/decide ")).length;
      out.saves=changes.length;
    """)
    assert out["old"] == ["R1", "R2"]
    assert out["waiting"][0] is None and "12" in out["waiting"][1]
    assert out["reopened"] == ["12", "R2", "Б"]
    assert out["decisions"] == 0 and out["saves"] == 1


def test_next_input_is_bound_to_saved_revision_not_old_display(tmp_path):
    out = _run(tmp_path, _START + r"""
      let reply;
      _replies.answer_edit=()=>new Promise(r=>reply=r);
      field.value="Б";const pending=saveAnsEdit();await tick();
      showAns(1);await resetAnsEdit();
      out.waiting=[selected(),field.value];
      field.value="В";reply({saved_revision:"R2"});await pending;
      const snap=snapshots.at(-1).item;
      out.edit=[field.value,answerDirty(),snap.revision,snap.fields.answer];
      _replies.answer_edit=(u,o)=>{changes.push(JSON.parse(o.body));return {saved_revision:"R3"};};
      await saveAnsEdit();out.second=[changes[0].revision,changes[0].fields.answer];
    """)
    assert out == {"waiting": ["12", "Б"], "edit": ["В", True, "R2", "В"], "second": ["R2", "В"]}


def test_unknown_delivery_preserves_return_to_original_and_separate_copy(tmp_path):
    out = _run(tmp_path, _START + r"""
      let lost;
      _replies.answer_edit=()=>new Promise((r,reject)=>lost=reject);
      field.value="Б";const s=window._inputSession;
      captureInput(s,true);await s.tail;const saving=saveAnsEdit();await tick();
      field.value="А";captureInput(s,true);await s.tail;
      out.before=snapshots.at(-1).item?.fields;
      lost(new Error("Обрыв"));await saving;await s.tail;
      showAns(1);await decideSel("accepted");
      out.blocked=[selected(),answerDirty(),snapshots.at(-1).item?.fields];
      _replies.answers={...data,answers:[{...first,answer:"Б",revision:"R2"},second]};
      await resetAnsEdit();
      out.reloaded=[selected(),window._ans[0].answer,answerDirty()];
      out.discards=snapshots.filter(s=>s.action==="discard").length;
      out.posts=_fetchLog.filter(x=>x.startsWith("/api/decide ")).length;
    """)
    assert out == {"before": {"answer": "А"}, "blocked": ["12", True, {"answer": "А"}],
                   "reloaded": ["12", "Б", False], "discards": 0, "posts": 0}


def test_reset_does_not_make_cancelled_text_the_clean_version(tmp_path):
    out = _run(tmp_path, _START + r"""
      let release;
      _replies.answers=()=>new Promise(r=>release=r);
      field.value="Отменено";const pending=resetAnsEdit();await tick();
      out.before=[field.value,answerDirty()];
      field.value="Новый текст";release(data);await pending;
      out.after=[field.value,answerDirty()];
    """)
    assert out == {"before": ["А", False], "after": ["Новый текст", True]}


@pytest.mark.parametrize("lost", [True, False])
def test_no_recovery_does_not_promise_copy_or_lose_later_text(tmp_path, lost):
    out = _run(tmp_path, _START + "const lost=" + str(lost).lower() + ";" + r"""
      _replies.answers={...data,recovery:{warning:"Нет доступа"}};
      await renderAnswers("12");
      showAns(0);  // при потере привязки выбор требуется заново
      let reply;
      _replies.answer_edit=()=>new Promise((resolve,reject)=>reply=()=>lost?reject(Error("Сбой")):resolve({}));
      field.value="Б";const pending=saveAnsEdit();await tick();
      field.value="А";reply();await pending;
      showAns(1);out.blocked=[selected(),answerDirty()];
      window.confirm=message=>{out.warning=message;return false;};
      await resetAnsEdit();
      out.still=[selected(),field.value,answerDirty(),snapshots.length];
      window.confirm=()=>true;
      _replies.answers={...data,recovery:{warning:"Нет доступа"},answers:[{...first,answer:"Б",revision:"R2"},second]};
      await resetAnsEdit();out.fresh=[selected(),window._ans[0].revision,answerDirty()];
    """)
    assert out["blocked"] == ["12", True]
    assert "вручную" in out["warning"] and "останется отдельно" not in out["warning"]
    assert out["still"] == ["12", "А", True, 0]
    assert out["fresh"] == ["12", "R2", False]


def test_snapshot_spans_before_and_after_fields_in_same_volume(tmp_path):
    out = _run(tmp_path, _START + r"""
      const a={...first,volume_edits:{"6.2":{edit_was:"А",edit_shall:"Б"}}};
      _el("veWas0").value="А";_el("veShall0").value="Б";
      _replies.answers={...data,answers:[a,second]};await renderAnswers("12");
      _el("veWas0").value="Промежуточный текст";const sent=readAnswerFields(window._ans[0]);
      _el("veWas0").value="А";_el("veShall0").value="Конечный текст";
      out.diff=inputFields(window._ans[0],sent);
    """)
    assert out["diff"] == {"volume_edits": {"6.2": {"edit_was": "А", "edit_shall": "Конечный текст"}}}
