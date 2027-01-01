"""Перенос предварительного ответа. Старый ручной ввод остаётся доступен."""

import json
from pathlib import Path
import shutil
import subprocess
import pytest


def _ui(tmp_path, check):
    node = shutil.which("node")
    if not node:
        pytest.skip("Не установлен Node.js")
    root = Path(__file__).resolve().parents[1]
    code = (root / "app/gui/index.html").read_text(encoding="utf-8")
    start = code.index("async function protectReplyInput(")
    end = code.index("function beginInput(", start)
    stub = """
const window=globalThis,_els={},$=id=>_els[id]??={isConnected:true,focus(){}};
let P,captureInput;
const answerCurrent=a=>window._ans?.[window._ansSel]===a;
const toast=()=>{throw Error("Лишнее сообщение")};
globalThis.Event=class {};
"""
    test = tmp_path / "reply.js"
    test.write_text(
        stub
        + code[start:end]
        + "\n(async()=>{const out={};\n"
        + check
        + "\nconsole.log(JSON.stringify(out));})().catch(err=>{console.error(err);process.exitCode=1;});",
        encoding="utf-8",
    )
    job = subprocess.run([node, str(test)], capture_output=True, timeout=15, encoding="utf-8")
    assert job.returncode == 0, job.stderr
    return json.loads(job.stdout)


_STATE = r"""
P = "Учебный";
const a={number:"6",revision:"r",status:"draft",remark:"Уточнить состав техники."};
const manual="Моя первая строка.\nМой второй абзац.";
const text="Предварительная сверка.";
window._ans=[a];window._ansSel=0;window._ansFor=P;window._ansEpoch=17;
window._answerPosting=false;
const s=window._inputSession={a,project:P,revision:a.revision,v:0,key:"первая",etag:"исходная",savedVersion:0,tail:Promise.resolve()};
const input=$("edAnswer"), status=$("notice"), button=$("undo");
input.value=manual;
const editor={answer:input,previous:manual,session:s,epoch:17};
window._ansBase={answer:"Сохранённый вариант"};
let handler, inputs=0;
input.addEventListener=(_,f)=>{handler=f};
input.removeEventListener=(_,f)=>{if(handler===f)handler=null};
input.dispatchEvent=()=>{inputs++;if(handler)handler()};
"""


@pytest.mark.parametrize("reason", ["saved", "closed", "changed", "failed", "busy", "other", "noEdit"])
def test_check_previous_entry(tmp_path, reason):
    data = _ui(
        tmp_path,
        _STATE
        + "const reason="
        + json.dumps(reason)
        + ";"
        + r"""
    if(reason==="noEdit")window._ansBase.answer=manual;
    let calls=0;
    captureInput=(target,immediate)=>{
       if(target!==s||!immediate)throw Error("Нет записи текущего ввода");
       calls++;
       s.v++;
       s.tail=Promise.resolve().then(()=>{
         if(reason==="failed")return;
         s.savedVersion=s.v;
         if(reason==="busy")s.unconfirmed={};
         if(reason==="changed")s.v++;
         if(reason==="closed")s.closed=true;
       });
    };
    if(reason==="other")window._inputSession={};
    out.ok=await protectReplyInput(editor);
    out.key=s.key;out.calls=calls;
    """,
    )
    assert data == dict(
        ok=reason in ("saved", "noEdit"), key="первая", calls=int(reason not in ("other", "noEdit"))
    )


@pytest.mark.parametrize(
    "reason", ["within", "card", "later", "closed", "another", "epoch", "revision", "otherInput", "sameSaved"]
)
def test_return_exact_input_without_replacing_newer_changes(tmp_path, reason):
    data = _ui(
        tmp_path,
        _STATE
        + "const reason="
        + json.dumps(reason)
        + ";"
        + r"""
    if(reason==="sameSaved")window._ansBase.answer=manual;
    $("edMiss").value="Свой запрос";
    useReviewedReply(a,editor,text,button,status);
    out.separate=s.key===""&&s.etag==="";
    out.after=input.value;
    const direct=$("replyRestoreButton");
    if(reason==="closed")s.closed=true;
    if(reason==="another")window._inputSession={};
    if(reason==="epoch")window._ansEpoch++;
    if(reason==="revision")a.revision="next";
    if(reason==="otherInput")_els.edAnswer={...input};
    if(reason==="later"){
        input.value="Дальнейшие изменения";
        input.dispatchEvent();
    }
    if(reason==="card")direct.onclick();
    else button.onclick();
    out.final=input.value;
    out.missing=$("edMiss").value;
    out.disabled=button.hidden && $("replyRestore").hidden;
    out.inputs=inputs;
    """,
    )
    applied = reason in ("within", "card", "sameSaved")
    assert data["separate"] == (reason != "sameSaved")
    assert data["after"] == "Предварительная сверка."
    if applied:
        assert data["final"] == "Моя первая строка.\nМой второй абзац."
    elif reason == "later":
        assert data["final"] == "Дальнейшие изменения"
    else:
        assert data["final"] == data["after"]
    assert data["missing"] == "Свой запрос" and data["disabled"]
    assert data["inputs"] == 1 + int(applied or reason == "later")
