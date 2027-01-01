"""Клавиатура в списке замечаний. Реальные обработчики из формы без загрузки профиля."""

from pathlib import Path
import shutil
import subprocess

import pytest

HTML = Path(__file__).resolve().parents[1] / "app" / "gui" / "index.html"


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки обработчиков требуется Node")
def test_keyboard_opens_only_a_single_visible_answer():
    html = HTML.read_text(encoding="utf-8")
    src = html[html.index("function openSingleAnswer(") : html.index("function showAns(")]
    probe = r"""
const assert = require("node:assert/strict");
let chosen=[],focused=0,cancelled=0,window={},rows=[];
const $=id=>id==='edAnswer'?{focus(){focused++}}:rows.find(r=>r.id===id);
const document={querySelectorAll:s=>{
 assert.match(s,/:not\(\[hidden\]\)/);
 return rows.filter(r=>!r.hidden);
}};
function showAns(i){chosen.push(i); window._ansSel=i}
function enter(extra={}){openSingleAnswer({key:'Enter',preventDefault(){cancelled++},...extra})}
enter();
rows=[{id:'ansRow30'},{id:'ansRow53'}];
enter();
rows[1].hidden=true;
enter({key:' '});enter({isComposing:true});enter({repeat:true});
openAnswerFromList(53);
assert.deepEqual(chosen,[]);
enter();
assert.deepEqual(chosen,[30]);
assert.equal(cancelled,1);
assert.equal(focused,1);
rows[1].hidden=false;
openAnswerFromList(53);
assert.deepEqual(chosen,[30,53]);
assert.equal(focused,2);
"""
    subprocess.run([shutil.which("node"), "-e", src + probe], check=True, timeout=10)


def test_native_button_and_editor_names():
    html = HTML.read_text(encoding="utf-8")
    assert 'onkeydown="openSingleAnswer(event)"' in html
    assert 'aria-label="Открыть замечание №' in html
    assert 'aria-controls="ansDetail" onclick="event.stopPropagation();openAnswerFromList(' in html
    assert "fields[id]" in html
    for name in ("edAnswer", "edWas", "edShall", "edCorrection", "edMiss", "calcReview"):
        assert f'{name}:"' in html


@pytest.mark.skipif(not shutil.which("node"), reason="Для проверки обработчиков требуется Node")
def test_previous_close_event_never_confirms_or_cancels_the_next_dialog():
    html = HTML.read_text(encoding="utf-8")
    src = html[html.index("function askEntry(") : html.index("function modeName(")]
    probe = r"""
const assert = require("node:assert/strict");
const fields = {}, $ = id => fields[id] ||= {focus(){}, select(){}};
const box = $("entry"), queue = [];
box.showModal = () => { box.open = true; };
box.close = () => { box.open = false; queue.push(() => box.onclose?.()); };
(async()=>{
  const results = [];
  askEntry("first", null).then(v => results.push(["first", v]));
  $("entryBack").onclick();
  let deliver;
  askEntry("second", null, "", "ok", () => new Promise(r=>deliver=r)).then(v => results.push(["second", v]));
  const submit = $("entryForm").onsubmit({preventDefault(){}});
  queue.shift()();
  box.oncancel({preventDefault(){}});
  assert.equal(box.open, true);
  await Promise.resolve();
  assert.deepEqual(results, [["first", null]]);
  deliver("saved");
  await submit;
  queue.shift()();
  await Promise.resolve();
  assert.deepEqual(results, [["first", null], ["second", "saved"]]);
  const escape = askEntry("third", null);
  box.oncancel({preventDefault(){}});
  assert.equal(box.open, false);
  assert.equal(await escape, null);
})().catch(err=>{console.error(err);process.exitCode=1;});
"""
    subprocess.run([shutil.which("node"), "-e", src + probe], check=True, timeout=10)
