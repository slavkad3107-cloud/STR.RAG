"""Проверки настоящих обработчиков сверки без запроса к модели."""
import json

import pytest

from test_v074_reask_ui import _run


@pytest.mark.parametrize("query,expected", [
    ("№1", ["1"]), ("# 1", ["1"]), ("1", ["1"]), ("001", ["001"]), ("1.02", ["1.02"]),
    ("е32", ["Е32"]), ("E32", ["E32"]), ("№ E32", ["E32"]), ("№ 12/Б", ["№ 12/Б"]),
    ("12/б", ["№ 12/Б"]), ("12-а", ["12-А", "12-а"]), ("№А-07", ["А-07"]),
    ("2-1.11.14.25.01", ["2-1.11.14.25.01"]), ("3", ["3"]), ("31", ["31"]),
    ("31.2", ["31.2"]), ("п.3.5.2", ["31"]), ("№3.5.2", []), ("09-42", ["09-42"]),
    (" Том  4.1 ", ["31"]), ("первичная форма", ["31"]), ("перепроверить", ["31"]),
    ("№999", []), ("ответ по измерениям", ["3"])
])
def test_lookup(tmp_path, query, expected):
    _run(tmp_path, "const query=" + json.dumps(query) + ", expected=" + json.dumps(expected) + ";" + r"""
const rows=["1","001","1.02","Е32","E32","№ 12/Б","12-А","12-а","А-07","2-1.11.14.25.01",
            "3","30","31","31.2","09-42"].map(number=>({number}));
Object.assign(rows.find(r=>r.number==="31"),{text:"Том 4.1, п.3.5.2",
             before:"Первичная\nформа", manual_fields:[{text:"Перепроверить"}]});
Object.assign(rows.find(r=>r.number==="3"),{answer:"Ответ по измерениям E32, 12-а, № 999"});
const snap=JSON.stringify(rows);
const lookup=remarkLookup(query,rows);
assert.deepEqual(rows.filter(r=>lookup(r,r.text,r.before,r.answer,...(r.manual_fields||[]).map(f=>f.text)))
                     .map(r=>r.number),expected);
assert.equal(remarkLabel("№ 12/Б"),"№ 12/Б");
assert.equal(remarkLabel("001"),"№001");
assert.equal(JSON.stringify(rows),snap);
""")


_SETUP = r"""
document.body.append=document.body.appendChild;
dlg.close=v=>{dlg.returnValue=v;dlg.open=false;dlg.onclose()};
const approve=element("[data-consent]"), create=element("create"), start=element("start");
create.dataset.do="drafts";start.dataset.do="start";
dlg.querySelectorAll=k=>k==="[data-do]"?[create,start]:[];
const inp=element('input[type="search"]'), select=element("select"), table=element(".remRows");
const reveal=element("[data-show-risk]"), heading=element("summary");
table.querySelector=()=>heading;
heading.focus=()=>{};heading.scrollIntoView=()=>{};
const rows=[
 {number:"31",text:"Том 4.2",before:"Том 4.1",manual:true,answer:"",action:"change",status:"draft",
  manual_fields:[{title:"Не хватает",text:"Уточнить расход <b>топлива</b>"},{title:"Стало",text:""}]},
 {number:"65",text:"",before:"Прежнее замечание",manual:true,answer:"Письмо специалиста",action:"remove",status:"edited"},
 {number:"7",text:"Совпадает",before:"Совпадает",manual:false,answer:"Без правок",action:"keep",status:"accepted"},
 {number:"12",text:"Уточнить срок",before:"Уточнить срок",manual:false,action:"replace",status:"rejected"},
 {number:"55",text:"Новая запись",before:"",manual:false,action:"new"}
];
const review={project:"Пример",total:4,counts:{keep:1,change:1,remove:1,replace:1,new:1},
              rows,source:{name:"Список.xlsx",sha256:"112233"},draft_stamp:"доступен",archive:true};
const find=x=>{inp.value=x;inp.oninput()};
const filter=x=>{select.value=x;select.onchange()};
const agree=()=>{approve.checked=true;approve.onchange()};
"""


@pytest.mark.parametrize("query", ["№7", "№31", "№999", "новая запись", "расход", "письмо"])
def test_hidden_changes_clear_consent(tmp_path, query):
    _run(tmp_path, _SETUP + "const q="+json.dumps(query)+";" + r"""
const wait=reviewWindow(review,true);
assert.equal(start.disabled,true);
agree();
assert.equal(create.disabled,false);
find(q);
assert.equal(approve.checked,false);
assert.equal(approve.disabled,true);
assert.equal(start.disabled,true);
assert.equal(create.disabled,true);
assert.ok(!element(".remScope").hidden);
assert.equal(reveal.dataset.filter,"risk");
create.onclick();start.onclick();assert.equal(dlg.open,true);
reveal.onclick();
assert.equal(inp.value,"");assert.equal(select.value,"risk");
assert.equal(approve.disabled,false);
assert.equal(create.disabled,true);
assert.ok(table.innerHTML.includes("№31") && table.innerHTML.includes("№65") && table.innerHTML.includes("№12"));
assert.ok(!table.innerHTML.includes("№7"));
agree();start.onclick();assert.equal(await wait,"start");
""")


@pytest.mark.parametrize("choice", ["manual", "keep", "ask"])
def test_partial_filter_needs_full_review(tmp_path, choice):
    _run(tmp_path, _SETUP + "const category="+json.dumps(choice)+";" + r"""
const wait=reviewWindow(review,true);
agree();filter(category);assert.equal(start.disabled,true);
assert.equal(approve.checked,false);
filter("");assert.equal(start.disabled,true);
assert.equal(approve.disabled,false);
element("[data-back]").onclick();assert.equal(await wait,"");
""")


def test_manual_text_and_clear_are_visible_and_escaped(tmp_path):
    _run(tmp_path, _SETUP + r"""
const wait=reviewWindow(draftReview(review),true);
find("Уточнить расход");
assert.ok(table.innerHTML.includes("№31") && !table.innerHTML.includes("№65"));
assert.ok(table.innerHTML.includes("Ручная правка · Не хватает"));
assert.ok(table.innerHTML.includes("&lt;b&gt;топлива&lt;/b&gt;"));
assert.ok(table.innerHTML.includes("Поле оставлено пустым"));
assert.ok(table.innerHTML.includes('class="before"') && table.innerHTML.includes('class="added"'));
reveal.onclick();
assert.ok(!table.innerHTML.includes("№12"));
assert.equal(approve.disabled,false);
agree();create.onclick();
assert.equal(await wait,"drafts");
""")


def test_lookup_in_the_selection_window(tmp_path):
    _run(tmp_path, r"""
const list=element("[data-results]"), rr=[{},{}], marks=[{},{}];
list.querySelectorAll=k=>k==="[data-row]"?rr:k==="[data-mark]"?marks:[];
replies.missing_docs=()=>({selection:"yes",warnings:[],items:[
 {...item,number:"12-а",remark:"Другой вопрос"},
 {...item,number:"12",remark:"В описании упомянут 12-а"}]});
await openProjectSearch();
const input=element("[data-find]");
input.value="№12-А";input.oninput();
assert.deepEqual(rr.map(r=>r.hidden),[false,true]);
input.value="описании";input.oninput();
assert.deepEqual(rr.map(r=>r.hidden),[true,false]);
""")


def test_lookup_in_answer_text_preserves_numeric_years(tmp_path):
    _run(tmp_path, r"""
const rows=[{number:"1"},{number:"10"},{number:"11"}];
const lookup=q=>rows.filter(r=>remarkLookup(q,rows,{partialNumber:true,longNumbersAsText:true})
 (r,"Выпуск 2025 года")).map(r=>r.number);
assert.deepEqual(lookup("1"),["1"]);
assert.deepEqual(lookup("2025"),["1","10","11"]);
assert.deepEqual(lookup("№2025"),[]);
""")
