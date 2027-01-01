"""Сверка неподтверждённой нормы в карточке, независимая от размещения в томе."""

from pathlib import Path
import json
import shutil
import subprocess

import pytest

from app.gui import server
from pmoos.output import docx_writer


@pytest.mark.parametrize("project", ["", "Учебная трасса"])
def test_card_keeps_norms_separate_from_names(monkeypatch, project):
    calls = []

    def records(answer, project=""):
        calls.append((answer, project))
        return [
            dict(ent="СП 900001.2024", state="ai", kind="norm", fields=["edit_shall"]),
            dict(ent="АО «Школа»", state="confirmed", fields=["edit_shall"]),
        ]

    monkeypatch.setattr(docx_writer, "requisite_checks", records)
    answer = {"number": "7"}
    assert server._requisite_checks(answer, project=project) == [
        dict(ent="СП 900001.2024", state="ai", kind="norm"),
        dict(ent="АО «Школа»", state="confirmed"),
    ]
    assert calls == [(answer, project)]


def test_card_does_not_hide_unavailable_check(monkeypatch):
    def failed(*args, **kwargs):
        raise OSError("проверочный сбой")

    monkeypatch.setattr(docx_writer, "requisite_checks", failed)
    monkeypatch.setattr(server, "_log", lambda *_: None)
    [warning] = server._requisite_checks({"number": "7"}, "Учебная трасса")
    assert warning["state"] == "unavailable"
    assert "не завершена" in warning["ent"]


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки формы нужен Node")
def test_link_confirmation_requires_own_choice_and_can_be_revoked():
    html = (Path(__file__).resolve().parents[1] / "app/gui/index.html").read_text("utf8")
    src = html[html.index("function reqChecksHtml(") : html.index("function bMis(")]
    data = [
        dict(ent="Ошибка", state="unavailable"),
        dict(ent="п. 5.2 ГОСТ 900001-2024 <текст>", state="ai", kind="norm"),
        dict(ent="ГОСТ 900002-2024", state="confirmed", kind="norm"),
        dict(ent="СП 900003.2024", state="expert", kind="norm"),
        dict(ent="АО «Школа»", state="ai"),
    ]
    body = (
        """
const assert=require("node:assert/strict");
const esc=s=>s.replace(/</g,"&lt;").replace(/>/g,"&gt;");
const rows=reqChecksHtml({requisite_checks:"""
        + json.dumps(data)
        + """}).split("</div>");
assert(rows[0].includes("не завершена") && !rows[0].includes("button"));
assert(rows[1].includes('data-reqok="1"') && rows[1].includes("редакцию и пункт"));
assert(rows[1].includes("&lt;текст&gt;") && !rows[1].includes("<текст>"));
assert(rows[2].includes('data-requn="2"') && !rows[2].includes('data-reqok'));
assert(!rows[3].includes("button") && rows[3].includes("вручную"));
assert(rows[4].includes('data-reqok="4"') && rows[4].includes("реквизит верен"));
"""
    )
    subprocess.run([shutil.which("node"), "-e", src + body], check=True, timeout=10)


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки формы нужен Node")
@pytest.mark.parametrize("fail", [False, True])
def test_decision_invalidates_pending_read_and_unlocks(fail):
    html = (Path(__file__).resolve().parents[1] / "app/gui/index.html").read_text("utf8")
    src = html[html.index("async function saveAnswerDecision(") : html.index("async function renderAnswers(")]
    js = (
        src
        + r"""
const assert=require("node:assert/strict");
const window={_ansEpoch:4};
const fail="""
        + str(fail).lower()
        + r""";
(async()=>{
 const epoch=window._ansEpoch;
 let release;
 const action=saveAnswerDecision(()=>new Promise((resolve,reject)=>{
    assert(window._answerPosting);
    release=()=>fail?reject(new Error("отказ")):resolve("сохранено");
 }));
 assert.notEqual(window._ansEpoch,epoch);
 await assert.rejects(saveAnswerDecision(()=>{}),/сохранения/);
 release();
 if(fail)await assert.rejects(action,/отказ/);
 else assert.equal(await action,"сохранено");
 assert(!window._answerPosting && window._ansEpoch===epoch+1);
})().catch(err=>{console.error(err);process.exitCode=1});
"""
    )
    subprocess.run(["node", "-e", js], check=True, timeout=15)
